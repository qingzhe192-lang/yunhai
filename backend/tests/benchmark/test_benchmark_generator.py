import json
import sqlite3
from contextlib import closing

from fastapi.testclient import TestClient

from app.main import app

from .evaluate import _score
from .generate_benchmark import generate
from .modeling_cases import write_modeling_cases


def test_benchmark_splits_are_independent_and_answers_match_gold(tmp_path):
    generate(tmp_path, 60000, seed=71)
    splits = {
        name: [json.loads(line) for line in (tmp_path / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]
        for name in ("training", "validation", "test")
    }
    ids = [{item["id"] for item in items} for items in splits.values()]
    assert ids[0].isdisjoint(ids[1]) and ids[1].isdisjoint(ids[2]) and ids[0].isdisjoint(ids[2])
    assert sum(len(items) for items in splits.values()) == 25
    for partition, database in (("training", "retail_training.sqlite3"),
                                 ("validation", "retail_holdout.sqlite3"),
                                 ("test", "retail_holdout.sqlite3")):
        with closing(sqlite3.connect(tmp_path / database)) as conn:
            assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 30000
            assert not conn.execute(
                "SELECT 1 FROM orders JOIN customers USING(customer_id) WHERE order_date < register_date LIMIT 1"
            ).fetchone()
            years = {row[0][:4] for row in conn.execute("SELECT DISTINCT order_month FROM orders")}
            assert years == ({"2023"} if partition == "training" else {"2024", "2025"})
            for item in splits[partition]:
                if "gold_sql" in item:
                    cursor = conn.execute(item["gold_sql"])
                    assert [column[0] for column in cursor.description] == item["gold_columns"]
                    assert cursor.fetchall() == [tuple(row) for row in item["gold_rows"]]
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["splits"] == {name: len(items) for name, items in splits.items()}


def test_modeling_cases_check_data_quality_and_business_values(tmp_path):
    write_modeling_cases(tmp_path)
    cases = json.loads((tmp_path / "modeling_cases.json").read_text(encoding="utf-8"))
    with TestClient(app) as client:
        auth = client.post("/api/auth/login", json={"username": "demo", "password": "demo123456"})
        auth.raise_for_status()
        headers = {"Authorization": f"Bearer {auth.json()['access_token']}"}
        tables = []
        for name in cases["tables"]:
            filename = f"{name}.csv"
            upload = client.post("/api/datasets/upload", headers=headers, data={"name": name},
                                 files={"file": (filename, (tmp_path / filename).read_bytes(), "text/csv")})
            upload.raise_for_status()
            tables.append({"dataset_id": upload.json()["id"], "table_name": name})
        for case in cases["cases"]:
            rule = {"left": 0, "right": 1, "left_key": "order_id", "right_key": "order_id", **case["join"]}
            preview = client.post("/api/modeling/preview", headers=headers,
                                  json={"tables": tables, "joins": [rule], "cleaning": case["cleaning"]})
            preview.raise_for_status()
            result = preview.json()
            lineage = result["lineage"]
            assert lineage["row_count"] == case["row_count"], case["name"]
            for key, value in case.get("quality", {}).items():
                assert lineage["quality"][1][key] == value, case["name"]
            for key, value in case.get("audit", {}).items():
                assert lineage["joins"][0][key] == value, case["name"]
            payments = {}
            for row in result["rows"]:
                payments.setdefault(row["order_id"], []).append(row["payment"])
            assert payments == case["payments"], case["name"]


def test_score_checks_intent_all_steps_and_metric_precision():
    case = {"id": "ratio", "intent": "comparison", "gold_columns": ["avg_discount"], "gold_rows": [[0.1245]]}
    step = {"execution_success": True, "columns": ["折扣率"], "rows": [{"折扣率": 0.1245}]}
    response = {"status": "completed", "intent": {"intent_type": "comparison"}, "steps": [step]}
    assert _score(response, case, 0)["passed"]
    incorrect = _score({**response, "intent": {"intent_type": "detail"}}, case, 0)
    assert incorrect["result_pass"] and not incorrect["intent_pass"] and not incorrect["passed"]
    partial = _score({**response, "steps": [step, {"execution_success": False}]}, case, 0)
    assert partial["result_pass"] and not partial["sql_pass"] and not partial["passed"]
    rounded = {**step, "rows": [{"折扣率": 0.12}]}
    assert not _score({**response, "steps": [rounded]}, case, 0)["passed"]
