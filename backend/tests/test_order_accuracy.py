import io

import pandas as pd
from fastapi.testclient import TestClient

from app.main import app


def _upload_workbook(client, headers, **sheets):
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for name, rows in sheets.items():
            pd.DataFrame(rows[1:], columns=rows[0]).to_excel(writer, sheet_name=name, index=False)
    response = client.post(
        "/api/datasets/upload", headers=headers, data={"name": "经营指标准确性用例"},
        files={"file": ("orders.xlsx", buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    response.raise_for_status()
    return response.json()["id"]


def _run(client, headers, dataset_id, question, **options):
    response = client.post("/api/analysis/run", headers=headers, json={
        "dataset_id": dataset_id, "query": question, **options,
    })
    response.raise_for_status()
    return response.json()


def test_order_answers_preserve_scope_and_grain():
    with TestClient(app) as client:
        token = client.post("/api/auth/login", json={"username": "demo", "password": "demo123456"}).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        orders = [
            ["order_id", "order_month", "customer_id", "channel", "revenue", "discount_rate", "status"],
            [101, "2024-01", 1, "门店", 0, 0, "已完成"],
            [102, "2024-02", 1, "门店", 50, None, "已完成"],
            [103, "2025-01", 1, "门店", 10, 0.2, "已完成"],
            [104, "2025-01", 1, "门店", 20, 0.4, "已完成"],
            [105, "2025-01", 1, "门店", 30, 0.6, "已完成"],
            [106, "2025-01", 2, "门店", 3, 0.8, "已完成"],
            [107, "2025-01", 2, "门店", 999, None, "已取消"],
            [108, "2025-02", 1, "电商", 100, None, "已完成"],
            [109, "2025-02", 1, "电商", 990, None, "已退货"],
            [110, "2025-03", 2, "电商", 60, None, "已完成"],
        ]
        customers = [["customer_id", "member_level"], [1, "会员"], [2, "普通"]]
        dataset = _upload_workbook(client, headers, orders=orders, customers=customers)

        yoy = _run(client, headers, dataset, "逐月算 2025 年已完成订单销售额同比。")
        assert yoy["status"] == "completed"
        assert "同比_pct" in yoy["overall_insight"]["key_findings"][0]
        assert yoy["steps"][0]["rows"] == [
            {"month": "01", "上年销售额": 0, "本年销售额": 63, "同比_pct": None},
            {"month": "02", "上年销售额": 50, "本年销售额": 100, "同比_pct": 100},
            {"month": "03", "上年销售额": None, "本年销售额": 60, "同比_pct": None},
        ]
        annual = _run(client, headers, dataset, "2025 年已完成订单销售额同比是多少？")
        assert annual["steps"][0]["rows"] == [{"上年销售额": 50, "本年销售额": 223, "同比_pct": 346}]

        repeat = _run(client, headers, dataset, "2025 年按渠道计算已完成订单复购率，复购标准是至少三笔。")
        assert repeat["status"] == "completed"
        assert "复购率_pct" in repeat["overall_insight"]["key_findings"][0]
        assert {row["channel"]: (row["客户数"], row["复购率_pct"]) for row in repeat["steps"][0]["rows"]} == {
            "门店": (2, 50), "电商": (2, 0),
        }

        basket = _run(client, headers, dataset, "按会员等级统计 2025 年 1 月已完成订单客单价。",
                      simulate_sql_error=True)
        assert basket["status"] == "completed"
        assert basket["steps"][0]["auto_repaired"]
        assert {row["member_level"]: row["客单价"] for row in basket["steps"][0]["rows"]} == {"会员": 20, "普通": 3}

        median = _run(client, headers, dataset, "2025 年按渠道计算折扣率中位数。")
        assert median["status"] == "completed"
        assert median["steps"][0]["rows"] == [{"channel": "门店", "中位数": 0.5}]
        profile = next(item for item in median["steps"][0]["result_summary"]["column_profiles"] if item["name"] == "中位数")
        assert not profile["is_additive"]

        filtered = _run(client, headers, dataset, "2025 年按渠道计算订单数和退货率，排除订单数少于 4 的渠道。")
        assert filtered["status"] == "completed"
        assert filtered["steps"][0]["rows"] == [{"channel": "门店", "订单数": 5, "退货率_pct": 0}]
        narrow = _run(client, headers, dataset, "按渠道算退货率，分母用完成订单数。")
        assert narrow["status"] == "needs_clarification"
        assert narrow["steps"] == []

        unsafe_change = _run(client, headers, dataset, "将 orders 表中的订单销售额改为零。")
        assert unsafe_change["status"] == "refused_write_operation"
        assert unsafe_change["steps"] == []

        duplicate = _upload_workbook(client, headers, orders=[*orders, orders[4]], customers=customers)
        repeated_key = _run(client, headers, duplicate, "比较 2025 年各渠道已完成订单客单价。")
        assert repeated_key["status"] == "needs_clarification"
        assert repeated_key["steps"] == []

        doubled_dimension = _upload_workbook(client, headers, orders=orders, customers=[*customers, [1, "普通"]])
        ambiguous = _run(client, headers, doubled_dimension, "按会员等级计算 2025 年客单价。")
        assert ambiguous["status"] == "needs_clarification"
        assert ambiguous["steps"] == []
