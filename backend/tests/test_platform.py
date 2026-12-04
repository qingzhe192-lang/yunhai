import io
import json
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers.datasets import MAX_UPLOAD_BYTES
from app.services.sql_guard import validate_and_secure_sql


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_sql_guard_security():
    allowed = {"orders", "products", "customers"}

    # 1. 合法查询自动补齐 LIMIT
    ok = validate_and_secure_sql("SELECT channel, SUM(revenue) FROM orders GROUP BY channel", allowed)
    assert ok["passed"] is True
    assert ok["auto_limited"] is True
    assert "LIMIT" in ok["safe_sql"].upper()

    # 2. 拦截 DROP / DELETE 写操作
    bad_drop = validate_and_secure_sql("DROP TABLE orders", allowed)
    assert bad_drop["passed"] is False
    assert bad_drop["risk_level"] == "high"

    # 3. 拦截分号多语句注入
    bad_multi = validate_and_secure_sql("SELECT * FROM orders; DELETE FROM orders", allowed)
    assert bad_multi["passed"] is False

    # 4. 拦截未知表/系统表
    bad_sys = validate_and_secure_sql("SELECT * FROM sqlite_master", allowed)
    assert bad_sys["passed"] is False


def test_full_backend_workflow(client: TestClient):
    # 1. 注册并登录新用户
    reg_resp = client.post(
        "/api/auth/register",
        json={
            "username": "test_analyst_01",
            "email": "analyst01@datamind.ai",
            "password": "password123",
            "full_name": "测试分析师",
            "department": "策略分析组",
        },
    )
    if reg_resp.status_code == 400:
        login_resp = client.post(
            "/api/auth/login",
            json={"username": "test_analyst_01", "password": "password123"},
        )
        assert login_resp.status_code == 200
        token = login_resp.json()["access_token"]
    else:
        assert reg_resp.status_code == 201
        token = reg_resp.json()["access_token"]

    headers = {"Authorization": f"Bearer {token}"}

    # 2. 个人信息更新与改密校验
    me_resp = client.get("/api/auth/me", headers=headers)
    assert me_resp.status_code == 200
    assert me_resp.json()["username"] == "test_analyst_01"

    prof_resp = client.put(
        "/api/auth/profile",
        headers=headers,
        json={"full_name": "高级分析师", "bio": "擅长多维归因"},
    )
    assert prof_resp.status_code == 200
    assert prof_resp.json()["full_name"] == "高级分析师"

    # 改密并改回
    pw1 = client.put(
        "/api/auth/password",
        headers=headers,
        json={"old_password": "password123", "new_password": "password456"},
    )
    assert pw1.status_code == 200
    pw2 = client.put(
        "/api/auth/password",
        headers=headers,
        json={"old_password": "password456", "new_password": "password123"},
    )
    assert pw2.status_code == 200

    # 3. 数据集列表与预览
    ds_resp = client.get("/api/datasets", headers=headers)
    assert ds_resp.status_code == 200
    datasets = ds_resp.json()
    assert len(datasets) >= 3
    ecom_id = next(d["id"] for d in datasets if d["slug"] == "ecommerce_sales")

    detail_resp = client.get(f"/api/datasets/{ecom_id}", headers=headers)
    assert detail_resp.status_code == 200
    assert len(detail_resp.json()["schema_info"]) == 3

    prev_resp = client.get(f"/api/datasets/{ecom_id}/preview?table_name=orders&limit=5", headers=headers)
    assert prev_resp.status_code == 200
    assert len(prev_resp.json()["rows"]) == 5

    # 4. CSV 上传自定义数据集并测试分析
    csv_content = "region,category,sales,orders\n华东,数码,12000,45\n华南,家居,8500,32\n华北,数码,9800,38\n"
    up_resp = client.post(
        "/api/datasets/upload",
        headers=headers,
        data={"name": "测试自定义表", "description": "单测上传", "category": "测试"},
        files={"file": ("custom_test.csv", io.BytesIO(csv_content.encode("utf-8")), "text/csv")},
    )
    assert up_resp.status_code == 200
    custom_ds_id = up_resp.json()["id"]

    # 5. 执行第一轮分析（带模拟 SQL 错误自动纠错）
    run1 = client.post(
        "/api/analysis/run",
        headers=headers,
        json={
            "dataset_id": ecom_id,
            "query": "分析2025年各月销售额和净利润的变化趋势",
            "simulate_sql_error": True,
        },
    )
    assert run1.status_code == 200
    t1 = run1.json()
    assert t1["intent"]["intent_type"] == "trend"
    assert len(t1["plan"]) >= 1
    assert len(t1["steps"]) >= 1
    assert t1["steps"][0]["auto_repaired"] is True
    assert len(t1["steps"][0]["attempts"]) >= 2
    assert t1["steps"][0]["execution_success"] is True
    assert t1["steps"][0]["chart"]["recommended_type"] in ("line", "area", "bar")
    assert len(t1["followups"]) >= 2
    assert len(t1["trace"]) >= 5

    session_id = t1["session_id"]

    # 6. 同会话第二轮追问
    followup_q = t1["followups"][0]
    run2 = client.post(
        "/api/analysis/run",
        headers=headers,
        json={"dataset_id": ecom_id, "session_id": session_id, "query": followup_q},
    )
    assert run2.status_code == 200
    assert run2.json()["turn_index"] == 2

    # 7. 会话归档与查看
    arch_resp = client.patch(
        f"/api/sessions/{session_id}",
        headers=headers,
        json={"is_archived": True, "title": "2025电商全渠道趋势专题"},
    )
    assert arch_resp.status_code == 200
    assert arch_resp.json()["is_archived"] is True

    archived_list = client.get("/api/sessions?archived=true", headers=headers)
    assert archived_list.status_code == 200
    assert any(s["id"] == session_id for s in archived_list.json())

    # 8. 生成分析报告并导出
    rep_resp = client.post(
        "/api/reports/generate",
        headers=headers,
        json={"session_id": session_id},
    )
    assert rep_resp.status_code == 200
    rep = rep_resp.json()
    assert rep["turn_count"] == 2
    assert "## 一、执行摘要" in rep["content_markdown"]

    exp_resp = client.get(f"/api/reports/{rep['id']}/export", headers=headers)
    assert exp_resp.status_code == 200
    assert "2025电商全渠道趋势专题" in exp_resp.text

    # 9. 验证个人 API Key 设置与一键清除
    set_key = client.put(
        "/api/auth/profile",
        headers=headers,
        json={"llm_api_key": "sk-test-dummy-key"},
    )
    assert set_key.status_code == 200
    assert set_key.json()["has_llm_key"] is True

    clear_key = client.put(
        "/api/auth/profile",
        headers=headers,
        json={"clear_llm_api_key": True},
    )
    assert clear_key.status_code == 200
    assert clear_key.json()["has_llm_key"] is False

    # 10. 验证 SSE 流式分析独立 Session 持久化及自定义数据集关联删除保护
    with client.stream(
        "POST",
        "/api/analysis/stream",
        headers=headers,
        json={"dataset_id": custom_ds_id, "query": "统计自定义表各地区销售额分布"},
    ) as stream_resp:
        assert stream_resp.status_code == 200
        body_text = "".join(stream_resp.iter_text())
        assert "event: session" in body_text
        assert "event: done" in body_text
        # 解析出新会话 ID
        custom_sess_id = None
        for block in body_text.split("\n\n"):
            if block.startswith("event: session"):
                data_line = [ln for ln in block.split("\n") if ln.startswith("data:")][0]
                custom_sess_id = json.loads(data_line[5:].strip())["session_id"]
        assert custom_sess_id is not None

    # 存在关联会话时应阻止删除自定义数据集
    blocked_del = client.delete(f"/api/datasets/{custom_ds_id}", headers=headers)
    assert blocked_del.status_code == 400

    # 删除关联会话后再删除自定义数据集应成功
    del_sess = client.delete(f"/api/sessions/{custom_sess_id}", headers=headers)
    assert del_sess.status_code == 200
    del_ds = client.delete(f"/api/datasets/{custom_ds_id}", headers=headers)
    assert del_ds.status_code == 200

    # 11. 验证 50MB 上限常量及 Excel (.xlsx) 多工作表上传建表与预览
    assert MAX_UPLOAD_BYTES == 50 * 1024 * 1024
    excel_buf = io.BytesIO()
    with pd.ExcelWriter(excel_buf, engine="openpyxl") as writer:
        pd.DataFrame({"region": ["华东", "华南"], "revenue": [15000, 9800]}).to_excel(
            writer, sheet_name="sales_sheet", index=False
        )
        pd.DataFrame({"sku": ["A01", "A02"], "stock": [120, 85]}).to_excel(
            writer, sheet_name="inventory_sheet", index=False
        )
    excel_buf.seek(0)

    excel_resp = client.post(
        "/api/datasets/upload",
        headers=headers,
        data={"name": "测试Excel多表数据集", "description": "单测Excel上传", "category": "测试"},
        files={
            "file": (
                "multi_sheet.xlsx",
                excel_buf,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert excel_resp.status_code == 200
    excel_ds = excel_resp.json()
    assert excel_ds["table_count"] == 2
    assert excel_ds["row_count"] == 4
    sheet_names = {t["table_name"] for t in excel_ds["schema_info"]}
    assert sheet_names == {"sales_sheet", "inventory_sheet"}

    # 清理 Excel 测试数据集
    del_excel = client.delete(f"/api/datasets/{excel_ds['id']}", headers=headers)
    assert del_excel.status_code == 200
