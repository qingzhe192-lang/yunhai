"""Bind order metrics to physical columns and validated relationships in the selected snapshot."""

import re
from dataclasses import dataclass, field

from app.services.dwd_builder import identifier, join_value
from app.services.sql_executor import _execute_readonly_sqlite


ALIASES = {
    "order_id": ("订单号", "订单编号", "订单ID", "order_no"),
    "order_date": ("下单日期", "下单时间", "订单日期", "订单时间"),
    "order_month": ("订单月份", "下单月份", "订单月", "月份"),
    "status": ("订单状态", "状态", "order_status"),
    "revenue": ("销售额", "实付金额", "实付销售额", "营收", "sales_amount"),
    "profit": ("净利润", "利润", "订单净利润", "net_profit"),
    "quantity": ("销量", "商品件数", "购买数量"),
    "discount_rate": ("折扣率",),
    "customer_id": ("客户编号", "用户编号", "会员编号", "客户ID", "用户ID", "会员ID"),
    "product_id": ("商品编号", "商品ID", "产品编号", "产品ID"),
    "channel": ("渠道", "销售渠道", "下单渠道", "sales_channel"),
    "category": ("品类", "商品品类", "商品类别"),
    "region": ("大区", "地区", "客户大区", "客户地区"),
    "brand": ("品牌", "商品品牌"),
    "member_level": ("会员等级", "会员级别"),
    "city": ("城市", "客户城市"),
}
ORDER_FIELDS = {"order_id", "revenue", "status"}
NUMERIC_FIELDS = {"revenue", "profit", "quantity", "discount_rate"}
STATUS_VALUES = {
    "已完成": ("已完成", "完成", "completed"),
    "已取消": ("已取消", "取消", "cancelled", "canceled"),
    "已退货": ("已退货", "退货", "returned"),
}


def _token(name):
    return name.casefold().replace("_", "").removesuffix("元")


FIELD_NAMES = {_token(alias): key for key, aliases in ALIASES.items() for alias in (key, *aliases)}


@dataclass
class OrderTable:
    name: str
    fields: dict
    ambiguous: set = field(default_factory=set)
    integer_primary_key: str | None = None

    def column(self, key, alias="o"):
        return f"{alias}.{identifier(self.fields[key]['name'])}"

    def has_unique_key(self, name, db_path):
        if self.integer_primary_key == name:
            return True
        # Compare the same normalized values used by the join, including integer-like floats.
        column = f"o.{identifier(name)}"
        check = _execute_readonly_sqlite(
            db_path, f"SELECT COUNT(*) = COUNT(DISTINCT {join_value(column)}) AND "
            f"COUNT(*) = COUNT(NULLIF(TRIM({column}), '')) AS valid FROM {identifier(self.name)} o",
            query_timeout_sec=2,
        )
        return check["success"] and check["rows"][0]["valid"]

    def values(self, key, db_path, limit=256):
        result = _execute_readonly_sqlite(
            db_path, f"SELECT DISTINCT {self.column(key)} AS value FROM {identifier(self.name)} o LIMIT {limit + 1}",
            query_timeout_sec=2,
        )
        if not result["success"] or len(result["rows"]) > limit:
            return None
        return [row["value"] for row in result["rows"] if row["value"] is not None]


def bind_tables(schema):
    tables = []
    for table in schema:
        fields = {}
        ambiguous = set()
        for column in table["columns"]:
            key = FIELD_NAMES.get(_token(column["name"]))
            if not key:
                continue
            if key in fields:
                ambiguous.add(key)
            fields[key] = column
        primary = [c for c in table["columns"] if c.get("primary_key")]
        integer_pk = None
        if len(primary) == 1 and primary[0].get("type") == "INTEGER":
            integer_pk = primary[0]["name"]
        tables.append(OrderTable(table["table_name"], fields, ambiguous, integer_pk))
    return tables


def order_source(tables, question, lineage):
    candidates = [table for table in tables if ORDER_FIELDS <= table.fields.keys()]
    if lineage.get("mode") == "union":
        candidates = [t for t in candidates if t.name == lineage.get("table_name")]
    named = [table for table in candidates if re.search(
        rf"(?<![a-z0-9_]){re.escape(table.name)}(?![a-z0-9_])", question, re.IGNORECASE,
    )]
    selected = named or candidates
    return selected[0] if len(selected) == 1 else None


def check_source(table, lineage, db_path, measures, date_key, status_required):
    if table.ambiguous:
        return "多个字段对应同一业务含义，请确认使用哪一列（" + "、".join(sorted(table.ambiguous)) + "）。"
    if lineage.get("mode") == "dwd":
        sources = {col["name"]: (col.get("source") or {}).get("table") for col in lineage.get("columns", [])}
        required = ORDER_FIELDS | measures
        if lineage.get("expands_primary") or any(
            sources.get(table.fields[key]["name"]) != lineage.get("primary") for key in required if key in table.fields
        ):
            return "宽表中订单行可能重复或指标来自其他粒度。请先按订单号去重或预聚合，再计算订单指标。"
    if not table.has_unique_key(table.fields["order_id"]["name"], db_path):
        return "无法确认订单号唯一且非空。请确认每行代表订单还是商品明细，并指定去重或汇总方式。"
    invalid = []
    for key in measures & NUMERIC_FIELDS & table.fields.keys():
        column = table.column(key)
        invalid.append(f"typeof({column}) NOT IN ('integer', 'real', 'null')")
    if date_key:
        column = table.column(date_key)
        invalid.append(f"({column} IS NOT NULL AND (substr({column}, 1, 7) NOT GLOB "
                       f"'[0-9][0-9][0-9][0-9]-[0-9][0-9]' OR substr({column}, 6, 2) NOT BETWEEN '01' AND '12'))")
    if invalid:
        check = _execute_readonly_sqlite(db_path, f"SELECT 1 FROM {identifier(table.name)} o WHERE "
                                         + " OR ".join(invalid) + " LIMIT 1", query_timeout_sec=2)
        if not check["success"] or check["rows"]:
            return "请检查金额、件数及折扣列是否为数值，订单日期请使用 YYYY-MM 或 YYYY-MM-DD 格式。"
    if status_required:
        states = table.values("status", db_path)
        known = {value for aliases in STATUS_VALUES.values() for value in aliases}
        if states is None or not states or not any(str(s).strip().casefold() in known for s in states):
            return "请确认订单状态列中哪些取值代表已完成、已取消或已退货。"
    return None
