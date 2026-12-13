"""Hand-computed checks through the same upload, modeling and analysis routes as the UI."""

import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.test_modeling import _register, _upload
from tests.test_order_accuracy import _run


ORDERS = """订单编号,订单状态,下单日期,销售额,净利润,客户编号,渠道,品类,商品编号
1,已完成,2024-02-28,10,2,11,商场,零食,101
2,已完成,2025-02-01,30,4,11,商场,零食,101
3,已完成,2025-02-28,60,8,11,商场,家居,102
4,已退货,2025-02-01,99,-3,12,直营,零食,101
5,已完成,2025-02-08,15,1,13,直营,零食,101
6,已取消,2025-02-27,80,0,11,商场,家居,102
7,已完成,2025-03-01,50,2,12,网店,家居,102
"""


@pytest.fixture(scope="module")
def retail():
    with TestClient(app) as client:
        headers = _register(client)
        orders = _upload(client, headers, "retail", ORDERS)
        yield client, headers, orders


@pytest.mark.parametrize("question, expected", [
    ("2025年2月已完成订单的销售额、订单数和客单价是多少？",
     [{"销售额": 105, "订单数": 3, "客单价": 35}]),
    ("2025年2月按渠道统计已完成订单的销售额和净利润",
     [{"channel": "商场", "销售额": 90, "净利润": 12}, {"channel": "直营", "销售额": 15, "净利润": 1}]),
    ("只看直营渠道，2025年2月的订单数和退货率是多少？", [{"订单数": 2, "退货率_pct": 50}]),
    ("渠道为网店，按品类汇总已完成订单销售额", [{"category": "家居", "销售额": 50}]),
    ("2025年2月已完成订单的复购率是多少？", [{"客户数": 2, "复购率_pct": 50}]),
    ("按月统计2025年已完成订单数", [{"order_month": "2025-02", "订单数": 3}, {"order_month": "2025-03", "订单数": 1}]),
    ("2025年已完成订单销售额最高的前2个商品编号", [{"product_id": 102, "销售额": 110}, {"product_id": 101, "销售额": 45}]),
    ("2025年已退货订单的销售额合计", [{"销售额": 99}]),
    ("2025年2月已完成订单销售额中位数", [{"中位数": 30}]),
])
def test_uploaded_metrics(retail, question, expected):
    client, headers, orders = retail
    turn = _run(client, headers, orders["dataset_id"], question)
    assert turn["status"] == "completed", turn["intent"]
    assert len(turn["steps"]) == 1
    step = turn["steps"][0]
    assert step["rows"] == expected
    assert "product_id" not in {h["column"] for h in step["result_summary"]["numeric_highlights"]}
    if "2025年2月" in question:
        assert turn["intent"]["time_range"] == "2025年2月"


@pytest.mark.parametrize("mode, kind", [("dwd", "left"), ("union", "left"), ("union", "inner")])
def test_modeled_orders_respect_join(retail, mode, kind):
    client, headers, orders = retail
    customers = _upload(client, headers, "members", "会员编号,客户大区\n11,华东\n12,华南\n")
    response = client.post("/api/modeling/build", headers=headers, json={
        "mode": mode, "name": "会员订单", "confirmed": True, "tables": [orders, customers],
        "joins": [{"kind": kind, "left": 0, "right": 1, "left_key": "客户编号", "right_key": "会员编号"}],
    })
    response.raise_for_status()
    result = _run(client, headers, response.json()["id"], "按客户大区汇总2025年已完成订单销售额")
    assert result["status"] == "completed", result["intent"]
    sales = {row["region"]: row["销售额"] for row in result["steps"][0]["rows"]}
    expected = {"华东": 90, "华南": 50}
    if kind == "left":
        expected[None] = 15
    assert sales == expected


@pytest.mark.parametrize("mode", ["dwd", "union"])
def test_duplicate_dimension_does_not_multiply_orders(retail, mode):
    client, headers, orders = retail
    customers = _upload(client, headers, "dup", "会员编号,客户大区\n11,华东\n11,华北\n")
    response = client.post("/api/modeling/build", headers=headers, json={
        "mode": mode, "name": "重复关联", "confirmed": True, "tables": [orders, customers],
        "joins": [{"left": 0, "right": 1, "left_key": "客户编号", "right_key": "会员编号", "strategy": "detail"}],
    })
    response.raise_for_status()
    result = _run(client, headers, response.json()["id"], "按大区计算已完成订单客单价")
    assert result["status"] == "needs_clarification" and not result["steps"]


@pytest.mark.parametrize("question", ["渠道为未知门店，汇总销售额", "比较商场和直营渠道的订单数", "按渠道统计2025年13月销售额"])
def test_unresolved_filters_do_not_return_unfiltered_totals(retail, question):
    client, headers, orders = retail
    turn = _run(client, headers, orders["dataset_id"], question)
    assert turn["status"] == "needs_clarification" and not turn["steps"]


def test_preserve_filter_and_metric_scope(retail):
    client, headers, orders = retail
    for query in ("汇总2025年2月1日销售额", "只看未知渠道的销售额", "不含取消订单的销售额", "2025年净利润率",
                  "2025年销售额和订单数同比", "按仓库汇总2025年销售额"):
        result = _run(client, headers, orders["dataset_id"], query)
        assert result["status"] == "needs_clarification", query
        assert not result["steps"]

    for name, bad_rows in [
        ("repeated", ORDERS + "1,已完成,2025-01-01,15,0,99,商场,家居,103\n"),
        ("dirty", ORDERS.replace(",30,4,", ",未核对,4,")),
        ("bad_date", ORDERS.replace("2025-02-28", "2025/02/28")),
        ("unknown_state", ORDERS.replace("已完成", "1").replace("已退货", "2").replace("已取消", "3")),
    ]:
        table = _upload(client, headers, name, bad_rows)
        result = _run(client, headers, table["dataset_id"], "按渠道统计2025年已完成订单销售额")
        assert result["status"] == "needs_clarification" and not result["steps"], name


def test_mixed_columns_and_undefined_yoy(retail):
    client, headers, _ = retail
    orders = _upload(client, headers, "shop", "OrderID,订单状态,order_date,销售额（元）,渠道,折扣率\n"
                     "1,COMPLETED,2024-12-15,0,线下,0.125\n2,completed,2025-12-31,55,线下,0.175\n"
                     "3,returned,2025-12-01,45,线上,0.15\n4,completed,2025-01-01,30,线上,0.11\n")
    result = _run(client, headers, orders["dataset_id"], "2025年已完成订单销售额同比增长率是多少？")
    assert result["steps"][0]["rows"] == [{"上年销售额": 0, "本年销售额": 85, "同比_pct": None}]
    assert "缺少可计算" in result["overall_insight"]["headline"]
    result = _run(client, headers, orders["dataset_id"], "按渠道汇总已完成订单销售额、平均折扣率")
    assert result["steps"][0]["rows"] == [
        {"channel": "线上", "销售额": 30, "平均折扣率": 0.11},
        {"channel": "线下", "销售额": 55, "平均折扣率": 0.15},
    ]


def test_unambiguous_fields_and_filters(retail):
    client, headers, _ = retail
    table = _upload(client, headers, "ambiguous", "订单号,订单状态,销售额,实付金额\n100,已完成,9,8\n")
    result = _run(client, headers, table["dataset_id"], "已完成订单销售额合计")
    assert result["status"] == "needs_clarification" and not result["steps"]
    table = _upload(client, headers, "shops", "订单号,订单状态,销售额,渠道\n100,完成,9,O'Brien\n101,完成,8,分店\n")
    result = _run(client, headers, table["dataset_id"], "只看O'Brien渠道，销售额是多少？")
    assert result["steps"][0]["rows"] == [{"销售额": 9}]


def test_value_filters_and_multiple_measures(retail):
    client, headers, orders = retail
    for query, expected in [
        ("2025年家居已完成订单销售额", [{"销售额": 110}]),
        ("2025年家居品类已完成订单销售额", [{"销售额": 110}]),
        ("只看直营渠道，品类为零食，统计已完成订单数", [{"订单数": 1}]),
        ("2025年2月各渠道已完成订单销售额及客单价", [
            {"channel": "商场", "销售额": 90, "客单价": 45}, {"channel": "直营", "销售额": 15, "客单价": 15}]),
    ]:
        turn = _run(client, headers, orders["dataset_id"], query)
        assert turn["status"] == "completed", turn["intent"]
        assert turn["steps"][0]["rows"] == expected
    for query in ("渠道为直营二店，销售额是多少？", "2025年2月复购率和净利润分别是多少？", "按渠道统计销售额大于100的订单数"):
        turn = _run(client, headers, orders["dataset_id"], query)
        assert turn["status"] == "needs_clarification", query


def test_streamed_order_answer(retail):
    client, headers, orders = retail
    response = client.post("/api/analysis/stream", headers=headers, json={
        "dataset_id": orders["dataset_id"], "query": "渠道为网店，统计2025年3月已完成订单销售额",
    })
    response.raise_for_status()
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    turn = events[-1]["turn"]
    assert turn["steps"][0]["rows"] == [{"销售额": 50}]
    assert "50" in turn["overall_insight"]["headline"]
    assert "网店" in turn["plan"][0]["goal"]
