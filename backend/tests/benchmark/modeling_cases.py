"""Small cross-dataset fixtures with hand-checked DWD results."""

import csv
import json


def write_modeling_cases(output):
    tables = {
        "model_orders": [
            ["order_id", "order_date", "amount"],
            ["A", "2025-01-05", 40], ["B", "2025-01-07", 25], ["C", "2025-02-01", 10],
        ],
        "model_payments": [
            ["order_id", "payment", "paid_at"],
            [" A ", 10, "2025-01-06"], ["A", 15, "2025-01-08"], ["B", 25, "2025-01-07"],
            ["B", 25, "2025-01-07"], ["", 5, "2025-01-09"],
        ],
    }
    for name, rows in tables.items():
        with (output / f"{name}.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            csv.writer(stream).writerows(rows)

    cases = {
        "tables": list(tables),
        "cases": [
            {"name": "先清洗，再比较左关联与内关联", "join": {"strategy": "detail"},
             "cleaning": {"trim": True, "deduplicate": True, "drop_empty_keys": True},
             "quality": {"before": 5, "after": 3, "duplicate_rows": 1, "empty_key_rows": 1, "whitespace_rows": 1},
             "audit": {"relationship": "1:N", "matched_rows": 2, "left_join_rows": 4, "inner_join_rows": 3},
             "row_count": 4, "payments": {"A": [10, 15], "B": [25], "C": [None]}},
            {"name": "按支付日期保留每个订单的最新记录", "join": {"strategy": "latest", "order_by": "paid_at"},
             "cleaning": {"trim": True, "deduplicate": True},
             "row_count": 3, "payments": {"A": [15], "B": [25], "C": [None]}},
            {"name": "预聚合并剔除无支付订单", "join": {"strategy": "sum", "aggregate_columns": ["payment"], "kind": "inner"},
             "cleaning": {"trim": True, "deduplicate": True},
             "row_count": 2, "payments": {"A": [25], "B": [25]}},
        ],
    }
    (output / "modeling_cases.json").write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
