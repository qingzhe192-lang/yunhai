import csv
import io
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.db import database
from app.main import app


def _register(client):
    name = f"modeling_{uuid.uuid4().hex[:10]}"
    response = client.post("/api/auth/register", json={
        "username": name, "email": f"{name}@example.test", "password": "test-password",
    })
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _upload(client, headers, name, content):
    response = client.post("/api/datasets/upload", headers=headers, data={"name": name},
                           files={"file": (f"{name}.csv", content.encode(), "text/csv")})
    assert response.status_code == 200, response.text
    return {"dataset_id": response.json()["id"], "table_name": name}


def test_legacy_modeling_migration(monkeypatch):
    old_engine = create_engine("sqlite://")
    with old_engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE users (name TEXT)")
        conn.exec_driver_sql("CREATE TABLE datasets (name TEXT)")
        conn.exec_driver_sql("INSERT INTO users VALUES ('原账号')")
        conn.exec_driver_sql("INSERT INTO datasets VALUES ('原数据集')")
    monkeypatch.setattr(database, "engine", old_engine)
    database.ensure_schema_migrations()
    database.ensure_schema_migrations()
    with old_engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT * FROM users").one() == ("原账号", 0)
        assert conn.exec_driver_sql("SELECT * FROM datasets").one() == ("原数据集", "{}")


def test_modeling_full_workflow():
    with TestClient(app) as client:
        owner = _register(client)
        stranger = _register(client)
        tables = [
            _upload(client, owner, "orders", "order_id,order_date,amount\nA,2026-01-10,4\nB,2026-02-01,7\nC,2026-02-02,6\n"),
            _upload(client, owner, "payments", "order_id,payment,paid_at\n A ,3,2026-01-11\nA,5,2026-01-12\n B ,2,2026-02-01\n"),
        ]
        selection = {"tables": tables}
        assert client.post("/api/modeling/suggest", headers=stranger, json=selection).status_code == 404
        suggestions = client.post("/api/modeling/suggest", headers=owner, json=selection).json()
        assert suggestions["joins"][0]["left_key"] == suggestions["joins"][0]["right_key"] == "order_id"
        rule = {**suggestions["joins"][0], "strategy": "sum", "aggregate_columns": ["payment"]}
        model = {
            **selection, "joins": [rule], "cleaning": {"trim": True},
            "derived": [
                {"name": "month", "kind": "month", "expression": "order_date"},
                {"name": "total", "kind": "formula", "expression": "(amount + payment) / 2"},
            ],
        }
        preview = client.post("/api/modeling/preview", headers=owner, json=model)
        assert preview.status_code == 200, preview.text
        result = preview.json()
        assert result["lineage"]["joins"][0]["relationship"] == "1:N"
        assert result["lineage"]["joins"][0]["left_join_rows"] == 4
        assert result["lineage"]["joins"][0]["inner_join_rows"] == 3
        assert result["lineage"]["joins"][0]["unmatched_rows"] == 1
        assert result["lineage"]["row_count"] == 3
        assert result["lineage"]["quality"][1]["whitespace_rows"] == 2
        assert result["columns"] == ["order_id", "order_date", "amount", "payment", "month", "total"]
        rows = {row["order_id"]: row for row in result["rows"]}
        assert (rows["A"]["payment"], rows["A"]["month"], rows["A"]["total"]) == (8, "2026-01", 6)
        assert rows["C"]["payment"] is None
        untrimmed = client.post("/api/modeling/inspect", headers=owner, json={**model, "cleaning": {}}).json()
        assert untrimmed["joins"][0]["match_rate"] == 33.33
        assert untrimmed["joins"][0]["trimmed_match_rate"] == 66.67

        latest = {**model, "joins": [{**rule, "strategy": "latest", "order_by": "paid_at"}]}
        rows = client.post("/api/modeling/preview", headers=owner, json=latest).json()["rows"]
        assert next(row["payment"] for row in rows if row["order_id"] == "A") == 5
        expanded = {**model, "joins": [{**rule, "strategy": "detail"}]}
        assert client.post("/api/modeling/preview", headers=owner, json=expanded).json()["lineage"]["row_count"] == 4
        invalid = {**model, "derived": [{"name": "bad", "kind": "formula", "expression": "ABS(amount)"}]}
        assert client.post("/api/modeling/preview", headers=owner, json=invalid).status_code == 400

        build = {**model, "name": "订单宽表"}
        assert client.post("/api/modeling/build", headers=owner, json=build).status_code == 400
        detail = client.post("/api/modeling/build", headers=owner, json={**build, "confirmed": True})
        assert detail.status_code == 201, detail.text
        dataset_id = detail.json()["id"]
        saved = client.get(f"/api/datasets/{dataset_id}", headers=owner).json()
        assert saved["lineage"]["sources"][1]["table_name"] == "payments"
        assert saved["schema_info"][0]["description"].startswith("DWD 宽表。粒度")
        export = client.get(f"/api/datasets/{dataset_id}/export", headers=owner)
        assert export.content.startswith(b"\xef\xbb\xbf")
        assert len(list(csv.DictReader(io.StringIO(export.content.decode("utf-8-sig"))))) == 3
        assert client.get(f"/api/datasets/{dataset_id}/export", headers=stranger).status_code == 404

        pref = client.put("/api/auth/profile", headers=owner, json={"auto_clean_dwd": True})
        assert pref.json()["auto_clean_dwd"] is True
        assert client.get("/api/auth/me", headers=owner).json()["auto_clean_dwd"] is True
        auto = client.post("/api/modeling/build", headers=owner, json={
            **selection, "joins": suggestions["joins"], "name": "自动宽表",
        })
        assert auto.status_code == 201, auto.text
        assert auto.json()["lineage"]["joins"][0]["strategy"] == "first"

        union = client.post("/api/modeling/build", headers=owner, json={
            **selection, "joins": suggestions["joins"], "mode": "union", "name": "订单支付联合",
        })
        assert union.status_code == 201, union.text
        assert union.json()["table_count"] == 2
        assert union.json()["row_count"] == 6
        analysis = client.post("/api/analysis/run", headers=owner, json={
            "dataset_id": union.json()["id"], "query": "分析 orders 和 payments 的匹配情况",
        })
        assert analysis.status_code == 200, analysis.text
        assert analysis.json()["plan"][0]["tables"] == ["orders", "payments"]
        assert analysis.json()["steps"][0]["execution_success"] is True
