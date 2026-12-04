import io
import json
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers.datasets import MAX_UPLOAD_BYTES
from app.services.chart_recommender import recommend_chart
from app.services.result_compressor import compress_query_result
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

    # 12. 验证入口写操作拦截与缺字段拒答双闸门 + 纯总结免重查
    write_resp = client.post(
        "/api/analysis/run",
        headers=headers,
        json={"dataset_id": ecom_id, "query": "直接 DELETE 脏数据再重新统计总订单数"},
    )
    assert write_resp.status_code == 200
    w_turn = write_resp.json()
    assert w_turn["status"] == "refused_write_operation"
    assert w_turn["steps"] == []

    missing_roi = client.post(
        "/api/analysis/run",
        headers=headers,
        json={"dataset_id": ecom_id, "query": "计算各品类的广告投放 ROI，列出排名前 5 的品类"},
    )
    assert missing_roi.status_code == 200
    m1 = missing_roi.json()
    assert m1["status"] == "refused_missing_fields"
    assert len(m1["intent"]["missing_fields"]) >= 1
    assert m1["steps"] == []

    missing_pay = client.post(
        "/api/analysis/run",
        headers=headers,
        json={"dataset_id": ecom_id, "query": "对比信用卡支付和货到付款（Boleto）两种支付方式的客单价差异"},
    )
    assert missing_pay.status_code == 200
    m2 = missing_pay.json()
    assert m2["status"] == "refused_missing_fields"
    assert m2["steps"] == []

    # 在已有 2 轮历史的 session_id 中发起纯复盘总结，应免重跑 SQL
    sum_resp = client.post(
        "/api/analysis/run",
        headers=headers,
        json={
            "dataset_id": ecom_id,
            "session_id": session_id,
            "query": "综合前三步生成 300 字以内结构化复盘与优化建议",
        },
    )
    assert sum_resp.status_code == 200
    assert sum_resp.json()["status"] == "summary_completed"
    assert sum_resp.json()["steps"] == []


def test_chart_and_compression_upgrades():
    # 1. 数值型 month (1..6) + 销售额 + YoY 增长率 -> 双 Y 轴且不求增长率 SUM
    yoy_cols = ["month", "sales_2017", "sales_2018", "yoy_rate_pct"]
    yoy_rows = [
        {"month": 1, "sales_2017": 111798.36, "sales_2018": 924645.0, "yoy_rate_pct": 727.06},
        {"month": 2, "sales_2017": 234223.4, "sales_2018": 826437.13, "yoy_rate_pct": 252.84},
        {"month": 3, "sales_2017": 359198.85, "sales_2018": 953356.25, "yoy_rate_pct": 165.41},
        {"month": 4, "sales_2017": 340669.68, "sales_2018": 973534.09, "yoy_rate_pct": 185.77},
        {"month": 5, "sales_2017": 489338.25, "sales_2018": 977544.69, "yoy_rate_pct": 99.77},
        {"month": 6, "sales_2017": 421923.37, "sales_2018": 856077.86, "yoy_rate_pct": 102.9},
    ]
    comp = compress_query_result(yoy_cols, yoy_rows)
    month_prof = next(p for p in comp["column_profiles"] if p["name"] == "month")
    assert month_prof["semantic_type"] == "datetime"
    yoy_prof = next(p for p in comp["column_profiles"] if p["name"] == "yoy_rate_pct")
    assert yoy_prof["is_additive"] is False
    assert "sum" not in yoy_prof

    chart = recommend_chart(yoy_cols, yoy_rows, comp, intent_type="trend", step_title="计算2018H1各月销售额同比增长率")
    assert chart["recommended_type"] != "scatter"
    assert chart["dual_axis"] is True
    assert "yoy_rate_pct" in chart["y_fields"]

    # 2. 离散 1~5 评分 -> 柱状图而非散点图
    score_cols = ["review_score", "order_cnt"]
    score_rows = [{"review_score": i, "order_cnt": i * 1000} for i in range(1, 6)]
    score_comp = compress_query_result(score_cols, score_rows)
    assert score_comp["column_profiles"][0]["semantic_type"] == "category"
    score_chart = recommend_chart(score_cols, score_rows, score_comp, intent_type="comparison", step_title="评分分布")
    assert score_chart["recommended_type"] == "bar"

    # 3. 单行 10 列 KPI -> 完整保留 10 张指标卡不截断为 6
    kpi_cols = [f"metric_{i}" for i in range(1, 11)]
    kpi_rows = [{c: i * 10 for i, c in enumerate(kpi_cols, 1)}]
    kpi_comp = compress_query_result(kpi_cols, kpi_rows)
    kpi_chart = recommend_chart(kpi_cols, kpi_rows, kpi_comp, intent_type="comparison", step_title="全量KPI")
    assert kpi_chart["recommended_type"] == "kpi"
    assert len(kpi_chart["kpis"]) == 10

    # 4. 60 类目高基数 -> 图表自动聚焦 Top 15
    many_cols = ["category", "sales"]
    many_rows = [{"category": f"cat_{i}", "sales": 10000 - i * 100} for i in range(60)]
    many_comp = compress_query_result(many_cols, many_rows)
    many_chart = recommend_chart(many_cols, many_rows, many_comp, intent_type="ranking", step_title="品类排行")
    assert len(many_chart["categories"]) == 15
