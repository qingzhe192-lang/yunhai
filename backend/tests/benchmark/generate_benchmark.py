"""Generate a deterministic synthetic retail benchmark with gold SQL results."""

import argparse
import csv
import json
import random
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from app.db.seed_datasets import _build_ecommerce_db

from .cases import CASES
from .modeling_cases import write_modeling_cases


def _write_year_database(path, rows, customers, products):
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("""CREATE TABLE orders (
            order_id INTEGER PRIMARY KEY, order_date TEXT NOT NULL, order_month TEXT NOT NULL,
            customer_id INTEGER NOT NULL, product_id INTEGER NOT NULL, category TEXT NOT NULL,
            channel TEXT NOT NULL, quantity INTEGER NOT NULL, unit_price REAL NOT NULL,
            discount_rate REAL NOT NULL, revenue REAL NOT NULL, profit REAL NOT NULL,
            status TEXT NOT NULL)""")
        columns = tuple(rows[0])
        conn.executemany(
            f"INSERT INTO orders VALUES ({','.join('?' for _ in columns)})",
            ([row[column] for column in columns] for row in rows),
        )
        conn.execute("""CREATE TABLE products (
            product_id INTEGER PRIMARY KEY, product_name TEXT NOT NULL,
            category TEXT NOT NULL, brand TEXT NOT NULL, cost_price REAL NOT NULL,
            unit_price REAL NOT NULL)""")
        conn.executemany("INSERT INTO products VALUES (?,?,?,?,?,?)", products)
        conn.execute("""CREATE TABLE customers (
            customer_id INTEGER PRIMARY KEY, customer_name TEXT NOT NULL, city TEXT NOT NULL,
            region TEXT NOT NULL, member_level TEXT NOT NULL, register_date TEXT NOT NULL)""")
        conn.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?)", customers)
        for table, column in (
            ("orders", "order_month"), ("orders", "category"), ("orders", "customer_id"),
            ("orders", "product_id"), ("products", "product_id"), ("customers", "customer_id"),
        ):
            conn.execute(f"CREATE INDEX ix_{table}_{column} ON {table}({column})")


def generate(output: Path, order_count: int = 110000, seed: int = 42017) -> None:
    if not 60000 <= order_count <= 250000:
        raise ValueError("订单数量应介于 60,000 与 250,000 行")
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError(f"请选择空的输出目录：{output}")
    rng = random.Random(seed)
    with TemporaryDirectory() as directory:
        raw_db = Path(directory) / "source.db"
        _build_ecommerce_db(raw_db)
        with closing(sqlite3.connect(raw_db)) as conn:
            products = conn.execute("SELECT * FROM products ORDER BY product_id").fetchall()
            customers = [
                (*row[:-1], (date.fromisoformat(row[-1]) - timedelta(days=3 * 366)).isoformat())
                for row in conn.execute("SELECT * FROM customers ORDER BY customer_id")
            ]
            source_rows = conn.execute("SELECT * FROM orders ORDER BY order_id").fetchall()
        train_rows, test_rows = [], []
        for order_id in range(1, order_count + 1):
            source = source_rows[rng.randrange(len(source_rows))]
            _, source_date, source_month, customer, product, channel, _qty, unit_price, discount, _revenue, _profit, _status = source
            year = "2023" if order_id % 2 else ("2024" if order_id % 4 == 0 else "2025")
            month = f"{year}-{source_month[-2:]}"
            quantity = rng.choices([1, 2, 3, 4], weights=[65, 22, 9, 4])[0]
            promo = month.endswith("-06") or month.endswith("-11")
            base_rate = rng.uniform(0.12, 0.24) if promo else rng.uniform(0.0, 0.10)
            if month.endswith("-08") and channel == "抖音直播":
                base_rate = rng.uniform(0.28, 0.36)
            rate = round(base_rate, 2)
            revenue = round(unit_price * quantity * (1 - rate), 2)
            category = products[product - 1][2]
            cost = products[product - 1][4]
            profit = round(revenue - cost * quantity - revenue * 0.05, 2)
            if rng.random() < (0.19 if channel == "抖音直播" else 0.11):
                status = "已退货"
            elif rng.random() < 0.045:
                status = "已取消"
            else:
                status = "已完成"
            if status != "已完成":
                profit = round(-cost * 0.08, 2)
            row = {
                "order_id": order_id,
                "order_date": month[:4] + source_date[4:],
                "order_month": month,
                "customer_id": customer,
                "product_id": product,
                "category": category,
                "channel": channel,
                "quantity": quantity,
                "unit_price": unit_price,
                "discount_rate": rate,
                "revenue": revenue,
                "profit": profit,
                "status": status,
            }
            (train_rows if order_id % 2 else test_rows).append(row)
    training_db = output / "retail_training.sqlite3"
    test_db = output / "retail_holdout.sqlite3"
    _write_year_database(training_db, train_rows, customers, products)
    _write_year_database(test_db, test_rows, customers, products)
    manifest = {
        "seed": seed,
        "split_method": "订单按年份隔离，问题按业务题族隔离。验证集和测试集共用留出数据。",
        "datasets": {
            "training": {"path": training_db.name, "orders": len(train_rows), "years": [2023]},
            "holdout": {"path": test_db.name, "orders": len(test_rows), "years": [2024, 2025]},
        },
        "splits": {},
    }
    for split, cases in CASES.items():
        database = training_db if split == "training" else test_db
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as conn:
            cases_out = []
            for case_id, intent, prompt, sql, checks in cases:
                item = {"id": case_id, "intent": intent, "prompt": prompt, **checks}
                if sql:
                    cursor = conn.execute(sql)
                    item.update(gold_sql=sql, gold_columns=[col[0] for col in cursor.description],
                                gold_rows=cursor.fetchall())
                cases_out.append(item)
        (output / f"{split}.jsonl").write_text(
            "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in cases_out), encoding="utf-8"
        )
        manifest["splits"][split] = len(cases_out)

    for split, database in (("training", training_db), ("holdout", test_db)):
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as conn:
            for table in ("orders", "customers", "products"):
                cursor = conn.execute(f"SELECT * FROM {table}")
                with (output / f"{split}_{table}.csv").open("w", encoding="utf-8-sig", newline="") as stream:
                    writer = csv.writer(stream)
                    writer.writerow([column[0] for column in cursor.description])
                    writer.writerows(cursor)
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_modeling_cases(output)
    print(f"{order_count:,} orders and {sum(manifest['splits'].values())} analysis cases in {output}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rows", type=int, default=110000)
    parser.add_argument("--seed", type=int, default=42017)
    arguments = parser.parse_args()
    generate(arguments.output, arguments.rows, arguments.seed)


if __name__ == "__main__":
    main()
