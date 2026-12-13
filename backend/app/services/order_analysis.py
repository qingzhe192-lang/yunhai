"""Deterministic SQLite plans for common questions on order-grain datasets."""

import re
from dataclasses import dataclass, field
from pathlib import Path

from app.services.dwd_builder import identifier, join_value
from app.services.order_schema import (
    ORDER_FIELDS, STATUS_VALUES, OrderTable, bind_tables, check_source, order_source,
)

DIMENSIONS = {
    "channel": r"渠道|\bchannel\b",
    "category": r"品类|\bcategory\b",
    "product_id": r"商品(?:\s*id|编号)?|\bproduct_id\b",
    "region": r"大区|地区|区域|\bregion\b",
    "brand": r"品牌|\bbrand\b",
    "member_level": r"会员等级|\bmember_level\b",
    "city": r"城市|\bcity\b",
    "order_month": r"逐月|每月|各月|月度|按月|分月|同月|月份|\border_month\b",
}
FIELDS = {
    "order_id": r"订单号|订单编号|订单id|\border_id\b",
    "order_date": r"下单日期|下单时间|日期|\border_date\b",
    "revenue": r"销售额|实付金额|营收|\brevenue\b",
    "profit": r"(?:净)?利润|\bprofit\b",
    "quantity": r"销量|商品件数|\bquantity\b",
    "discount_rate": r"折扣(?:率)?|\bdiscount_rate\b",
}

COMPLETED = r"已完成(?:的)?(?:订单)?|(?<!未)完成订单|订单(?:状态)?(?:为|是)已完成"
RANK_LIMIT = r"(?:top\s*|前|最高的|最低的|最多的|最少的)\s*([1-9]\d{0,2}|[一二两三四五六七八九十])\s*(?:个|组|名|项|(?=[，。？、\s]|$))"
DETAIL_LIMIT = r"(?:前\s*|最小的\s*|最大的\s*)([1-9]\d{0,2})\s*(?:条|行|笔)"


@dataclass
class OrderQuery:
    table: OrderTable
    time_field: str | None
    db_path: Path
    lineage: dict
    joins: dict = field(default_factory=dict)
    predicates: list[str] = field(default_factory=list)
    scope: list[str] = field(default_factory=list)

    def status_is(self, value):
        states = ", ".join(f"'{state}'" for state in STATUS_VALUES[value])
        return f"LOWER(TRIM({self.table.column('status')})) IN ({states})"

    def build(self, title, goal, projection, suffix=""):
        source = f"FROM {identifier(self.table.name)} o"
        relations = " ".join(join for _, join in self.joins.values())
        where = f" WHERE {' AND '.join(self.predicates)}" if self.predicates else ""
        return {
            "step_id": 1, "title": title, "goal": "。".join(filter(None, (goal.rstrip("。"), *self.scope))),
            "tables": [self.table.name, *(table for table, _ in self.joins.values())],
            "sql": f"SELECT {', '.join(projection)} {source} {relations}{where}{suffix}",
        }


def _dimension_column(plan, tables, key):
    foreign = "customer_id" if key in {"member_level", "region", "city"} else "product_id"
    source = plan.table
    if foreign not in source.fields:
        return None
    candidates = []
    for table in tables:
        if table is source or key not in table.fields or key in table.ambiguous:
            continue
        if plan.lineage.get("mode") == "union":
            for edge in plan.lineage["joins"]:
                if (edge["left_table"] == source.name and edge["right_table"] == table.name
                        and edge["left_key"] == source.fields[foreign]["name"]):
                    candidates.append((table, edge["kind"], edge["right_key"]))
        elif foreign in table.fields and foreign not in table.ambiguous and "order_id" not in table.fields:
            candidates.append((table, "inner", table.fields[foreign]["name"]))
    if len(candidates) != 1:
        return None
    table, kind, right_key = candidates[0]
    if table.name not in plan.joins:
        if not table.has_unique_key(right_key, plan.db_path):
            return None
        alias = f"d{len(plan.joins)}"
        left = source.column(foreign)
        right = f"{alias}.{identifier(right_key)}"
        # Preserve SQLite's indexed equality join for columns of the same affinity.
        right_type = next((c.get("type") for c in table.fields.values() if c["name"] == right_key), None)
        if right_type != source.fields[foreign].get("type") or right_type not in {"TEXT", "INTEGER"}:
            left, right = join_value(left), join_value(right)
        join_type = "LEFT" if kind == "left" else "INNER"
        join = f"{join_type} JOIN {identifier(table.name)} AS {alias} ON {left} = {right}"
        plan.joins[table.name] = (table.name, join)
        plan.scope.append(f"按 {source.fields[foreign]['name']} 与 {table.name}.{right_key} 做{('左' if kind == 'left' else '内')}连接")
    alias = f"d{list(plan.joins).index(table.name)}"
    return table.column(key, alias)


def _date_scopes(question):
    dates = re.findall(r"(?<!\d)(20\d{2})(?!\d)\s*(?:年\s*(\d{1,2})\s*月|[-/](\d{1,2})(?!\d)|年|(?=\b))", question)
    return list(dict.fromkeys((year, cjk or iso) for year, cjk, iso in dates))


def _date_filter(column, year, month):
    if not month:
        return f"{column} >= '{year}-01' AND {column} < '{int(year)+1}-01'"
    value = int(month)
    following = f"{int(year) + int(value == 12):04d}-{value % 12 + 1:02d}"
    return f"{column} >= '{year}-{value:02d}' AND {column} < '{following}'"


def _dimensions(plan, schema, text):
    matches = [(re.search(pattern, text), key) for key, pattern in DIMENSIONS.items()]
    matches = [(match.start(), key) for match, key in matches if match]
    # "商品品牌" and "商品品类" describe a dimension, not an additional product ID.
    if any(key in {"brand", "category"} for _, key in matches) and not re.search(
        r"商品\s*(?:id|编号)|\bproduct_id\b", text
    ):
        matches = [(position, key) for position, key in matches if key != "product_id"]
    result = {}
    for _, key in sorted(matches):
        if key == "order_month":
            if not plan.time_field:
                return None
            result[key] = f"substr({plan.table.column(plan.time_field)}, 1, 7)"
        elif key in plan.table.fields:
            result[key] = plan.table.column(key)
        else:
            result[key] = _dimension_column(plan, schema, key)
            if not result[key]:
                return None
    return result


def _yoy(plan, scopes, dimensions, question):
    if (not plan.time_field or any(month for _, month in scopes)
            or set(dimensions) - {"order_month"} or not re.search(FIELDS["revenue"], question)
            or any(re.search(FIELDS[column], question) for column in ("profit", "quantity", "discount_rate"))
            or len(scopes) not in {1, 2}):
        return None
    current = max(int(year) for year, _ in scopes)
    previous = current - 1
    if len(scopes) == 2 and min(int(year) for year, _ in scopes) != previous:
        return None
    date_col = plan.table.column(plan.time_field)
    plan.predicates.append(f"{date_col} >= '{previous}-01' AND {date_col} < '{current + 1}-01'")
    # Preserve a missing period as NULL and leave zero-base growth undefined.
    previous_sum = f"SUM(CASE WHEN {date_col} < '{current}-01' THEN {plan.table.column('revenue')} END)"
    current_sum = f"SUM(CASE WHEN {date_col} >= '{current}-01' THEN {plan.table.column('revenue')} END)"
    growth = "100.0 * (current_sales - previous_sales) / NULLIF(previous_sales, 0)"
    month = f"substr({date_col}, 6, 2)"
    monthly = "order_month" in dimensions
    totals = plan.build("", "", [
        *([f"{month} AS month"] if monthly else []),
        f"{previous_sum} AS previous_sales", f"{current_sum} AS current_sales",
    ], f" GROUP BY {month}" if monthly else "")["sql"]
    display = "month, " if monthly else ""
    order = " ORDER BY month" if monthly else ""
    return {
        "step_id": 1, "title": "销售额同比",
        "goal": f"比较 {previous} 和 {current} " + ("同月" if monthly else "全年") +
                "销售额。缺少基期或基期为零时，同比增长率为空。"
                + "。".join(plan.scope),
        "tables": [plan.table.name],
        "primary_metric": "同比_pct",
        "sql": f"WITH period_totals AS ({totals}) SELECT {display}ROUND(previous_sales, 2) AS 上年销售额, "
               f"ROUND(current_sales, 2) AS 本年销售额, ROUND({growth}, 2) AS 同比_pct FROM period_totals{order}",
    }


def _repeat(plan, dimensions, question):
    if "customer_id" not in plan.table.fields:
        return None
    threshold = re.search(r"(?:至少|不少于)\s*(?:有)?\s*([1-9]\d{0,8}|两|二|三)\s*(?:张|笔|单|次)", question)
    raw = threshold[1] if threshold else "2"
    count = {"两": 2, "二": 2, "三": 3}.get(raw, raw)
    if not threshold and re.search(r"(至少|不少于|超过|大于)", question):
        return None
    if "最低" in question or "最少" in question:
        return None
    customer = plan.table.column("customer_id")
    plan.predicates.append(f"NULLIF(TRIM({customer}), '') IS NOT NULL")
    keys = [identifier(key) for key in dimensions]
    inner = plan.build("", "", [*(f"{expr} AS {identifier(k)}" for k, expr in dimensions.items()),
                                 "COUNT(*) AS orders_per_customer"],
                       f" GROUP BY {', '.join([*dimensions.values(), customer])}")
    group = f" GROUP BY {', '.join(keys)}" if keys else ""
    order = " ORDER BY 复购率_pct DESC, " + ", ".join(keys) if keys and re.search(r"最高|排行|排名", question) else ""
    projection = ", ".join([*keys, "COUNT(*) AS 客户数"])
    return {**inner, "title": "客户复购率", "primary_metric": "复购率_pct",
            "goal": f"按非空客户编号聚合。分母为有订单的客户数，分子为至少有 {count} 张订单的客户数。"
                    + "。".join(plan.scope),
            "sql": f"WITH per_customer AS ({inner['sql']}) SELECT {projection}, "
                   f"ROUND(100.0 * SUM(orders_per_customer >= {count}) / NULLIF(COUNT(*), 0), 2) AS 复购率_pct "
                   f"FROM per_customer{group}{order}"}


def _median(plan, dimensions, measures):
    if len(measures) != 1:
        return None
    measure = measures[0]
    target = plan.table.column(measure)
    plan.predicates.append(f"{target} IS NOT NULL")
    keys = [identifier(key) for key in dimensions]
    partition = f"PARTITION BY {', '.join(dimensions.values())}" if keys else ""
    inner = plan.build("", "", [*(f"{expr} AS {identifier(key)}" for key, expr in dimensions.items()),
                                 f"{target} AS metric_value", f"ROW_NUMBER() OVER ({partition} ORDER BY {target}) AS rn",
                                 f"COUNT(*) OVER ({partition}) AS sample_count"])
    return {**inner, "title": "中位数", "primary_metric": "中位数", "goal": "对非空样本排序，偶数样本取中间两值的平均。"
            + "。".join(plan.scope),
            "sql": f"WITH ranked AS ({inner['sql']}) SELECT {', '.join([*keys, 'AVG(metric_value) AS 中位数'])} "
                   "FROM ranked WHERE rn IN ((sample_count + 1) / 2, (sample_count + 2) / 2)"
                   + (f" GROUP BY {', '.join(keys)}" if keys else "")}


def _aggregates(plan, dimensions, measures, question):
    metrics = []
    count = re.search(r"订单(?:总)?(?:数|量|单数)|订单总量", question)
    returns = re.search(r"退货率|退货(?:订单)?(?:数|量|单数)", question)
    average = re.search(r"平均|均值", question.replace("平均客单价", "客单价"))
    average_all = re.search(r"(?:均|分别)取平均|都求平均", question)
    average_fields = {key for key in measures if re.search(
        rf"(?:平均(?:每单)?\s*(?:{FIELDS[key]})|(?:{FIELDS[key]})\s*(?:均值|平均值))", question,
    )}
    if average and len(measures) > 1 and not (average_fields or average_all):
        return None
    share = re.search(r"占.*百分比|占比|份额", question)
    if share and (not dimensions or "revenue" not in measures or re.search(r"订单量占比|订单数占比", question)):
        return None
    if returns:
        if re.search(r"退货率.{0,20}(完成订单|支付订单|发货订单).{0,8}分母", question):
            return None
        refunded = f"SUM(CASE WHEN {plan.status_is('已退货')} THEN 1 ELSE 0 END)"
        if re.search(r"退货(?:订单)?(?:数|量|单数)", question):
            metrics.append((returns.start(), "退货订单数", refunded))
        if "退货率" in question:
            metrics.append((returns.start(), "退货率_pct", f"ROUND(100.0 * {refunded} / NULLIF(COUNT(*), 0), 2)"))
    if count and not re.search(r"退货$", question[:count.start()]):
        metrics.append((count.start(), "订单数", "COUNT(*)"))
    if "客单价" in question:
        # SUM / COUNT treats the order count as the denominator even if amount values are missing.
        revenue = plan.table.column("revenue")
        metrics.append((question.index("客单价"), "客单价", f"ROUND(1.0 * SUM({revenue}) / NULLIF(COUNT(*), 0), 2)"))
        plan.scope.append("客单价为销售额合计除以订单数")
        if definition := re.search(r"定义为|是指|计算公式", question):
            metrics = [item for item in metrics if item[1] != "订单数" or item[0] < definition.start()]
            measures = [name for name in measures if re.search(FIELDS[name], question[:definition.start()])]
    for measure in measures:
        match = re.search(FIELDS[measure], question)
        sort_position = match.start()
        target = plan.table.column(measure)
        labels = {"profit": "净利润", "discount_rate": "折扣率", "revenue": "销售额", "quantity": "销量"}
        if share and measure == "revenue":
            denominator = f"SUM(SUM({target})) OVER ()"
            metrics.append((sort_position, "销售额占比_pct",
                            f"ROUND(100.0 * SUM({target}) / NULLIF({denominator}, 0), 2)"))
        elif measure == "discount_rate" or measure in average_fields or average_all or (average and len(measures) == 1):
            metrics.append((sort_position, "平均" + labels[measure], f"ROUND(AVG({target}), {4 if measure == 'discount_rate' else 2})"))
        else:
            metrics.append((sort_position, labels[measure], f"ROUND(SUM({target}), 2)"))
    if not metrics:
        return None
    group_by = f" GROUP BY {', '.join(dimensions.values())}" if dimensions else ""
    min_size = re.search(r"订单(?:数|量)(?:少于|不足|不低于|不少于|至少)\s*([1-9]\d{0,8})", question)
    if min_size:
        if not dimensions or share:
            return None
        if re.search(r"(?<!不)少于|不足", min_size[0]) and not re.search(r"排除|剔除|过滤掉", question):
            return None
        group_by += f" HAVING COUNT(*) >= {int(min_size[1])}"
        plan.scope.append(f"每组至少 {int(min_size[1])} 张订单")
    ranked = re.search(RANK_LIMIT, question)
    if ranked:
        number = "一二三四五六七八九十".find(ranked[1].replace("两", "二")) + 1 if not ranked[1].isdigit() else int(ranked[1])
        if not dimensions or not number:
            return None
        order = "ASC" if re.search(r"最低|最少|最小|从低到高", question) else "DESC"
        sort_metrics = [(name, expr) for _, name, expr in sorted(metrics) if name not in {"订单数", "退货订单数"}]
        if not sort_metrics:
            sort_metrics = [(metrics[0][1], metrics[0][2])]
        tie_break = re.search(r"(?:并列|相同)(?:时)?(?:再)?按([^。，；]+)", question)
        sort_dimensions = dimensions
        if tie_break:
            positions = {key: re.search(DIMENSIONS[key], tie_break[1]) for key in dimensions}
            if any(positions.values()):
                if "降序" in tie_break[1]:
                    return None
                sort_dimensions = dict(sorted(dimensions.items(), key=lambda item: (
                    positions[item[0]].start() if positions[item[0]] else len(tie_break[1])
                )))
        group_by += f" ORDER BY {identifier(sort_metrics[0][0])} {order}, " + ", ".join(
            f"{expr} ASC" for expr in sort_dimensions.values()
        ) + f" LIMIT {number}"
    elif "order_month" in dimensions:
        group_by += " ORDER BY " + dimensions["order_month"]
    # For grouped rankings, display dimensions in the same stable order used for ties.
    display_dimensions = sort_dimensions if ranked else dimensions
    projections = [
        *(f"{expr} AS {identifier(key)}" for key, expr in display_dimensions.items()),
        *(f"{expr} AS {identifier(label)}" for _, label, expr in sorted(
            metrics, key=lambda item: (item[1].endswith("_pct"), item[0])
        )),
    ]
    goal = "按 " + "、".join(dimensions) + " 分组" if dimensions else "汇总符合筛选条件的订单"
    if returns:
        goal += "。退货率分母为同组的全部订单数"
    primary = next((label for _, label, _ in metrics if label.endswith("_pct") or label == "客单价"), None)
    return {**plan.build("订单指标分析", goal, projections, group_by), "primary_metric": primary}


def describe_period(question):
    dates = _date_scopes(question)
    return "、".join(year + "年" + (f"{int(month)}月" if month else "") for year, month in dates)


def _value_filter(plan, question, key, label):
    """Consume a complete, unambiguous filter before identifying grouping dimensions."""
    prefix = rf"{label}\s*(?:为|是|等于|=)\s*"
    explicit = re.search(prefix + rf"|(?:仅看|只看|仅限)[^，。；、]{{1,12}}{label}", question)
    if key not in plan.table.fields:
        return None if explicit else question
    values = plan.table.values(key, plan.db_path)
    if values is None:
        return None
    found = []
    for value in values:
        if not isinstance(value, str) or not value.strip():
            continue
        name = re.escape(value.casefold())
        if value.isascii():
            name = rf"(?<![a-z0-9_]){name}(?![a-z0-9_])"
        quoted = rf"[‘“'\"]?{name}[’”'\"]?"
        boundary = r"(?=$|[\s，。；、,？?]|的|按|在|仅|只|共|有|统计|汇总|计算|订单|销售额|净利润|已完成|20\d\d年)"
        match = re.search(rf"(?:{prefix}{quoted}{boundary}|{quoted}{label})", question)
        if not match and not explicit:
            match = re.search(rf"{quoted}{boundary}", question)
        if match:
            found.append((value, match))
        elif re.search(name, question):
            return None
    if not found:
        return None if explicit else question
    if len(found) != 1:
        return None
    value, match = found[0]
    literal = value.replace("'", "''")
    plan.predicates.append(f"{plan.table.column(key)} = '{literal}'")
    plan.scope.append(f"{label}限定为{value}")
    return question[:match.start()] + question[match.end():]


def plan_order_analysis(schema, question, db_path, lineage):
    """Return a verified plan, or a concrete reason to ask for clarification."""
    tables = bind_tables(schema)
    if not any(ORDER_FIELDS <= t.fields.keys() for t in tables):
        return None, None
    question = question.casefold()
    if not re.search(
        r"销售额|实付金额|营收|订单(?:总)?(?:数|量)|客单价|退货|取消订单|利润|销量|折扣|复购|"
        r"同比|环比|中位数|退款率|占比|转化率|留存率|订单号|订单编号|已完成|仅统计|只统计|"
        r"20\d{2}\s*年.{0,30}订单|\b(?:revenue|profit|quantity|discount_rate|median|yoy)\b", question,
    ):
        return None, None
    table = order_source(tables, question, lineage)
    if not table:
        return None, "请明确要分析的订单表。联合数据集需要以订单表作为主表。"
    time_field = next((k for k in ("order_month", "order_date") if k in table.fields), None)
    plan = OrderQuery(table, time_field, db_path, lineage)
    scopes = _date_scopes(question)
    measures = {key for key, pattern in FIELDS.items() if re.search(pattern, question)}
    if "客单价" in question:
        measures.add("revenue")
    date_key = time_field if scopes or re.search(DIMENSIONS["order_month"], question) else None
    reason = check_source(table, lineage, db_path, measures, date_key,
                          re.search(r"完成|取消|退货|复购", question))
    if reason:
        return None, reason
    for key, label in (("channel", "渠道"), ("category", "品类")):
        question = _value_filter(plan, question, key, label)
        if question is None:
            return None, f"请指定表中一个完整的{label}名称，或明确要求按全部{label}分组。"
    step = _compile_order_plan(plan, tables, question, scopes)
    if step:
        step["filters"] = plan.scope
    return step, None


def _compile_order_plan(plan, schema, question, scopes):
    if any(month and not 1 <= int(month) <= 12 for _, month in scopes):
        return None
    if re.search(
        r"[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}\s*日|季度|近[一二三四五六七八九十\d]+|"
        r"环比|截至|之前|之后|以外|上半年|下半年|旺季|本月|上月|今年|去年|\d+\s*月\s*(?:至|到|-)",
        question,
    ):
        return None
    # Exclusion terms must have a supported meaning before applying time or status restrictions.
    if re.search(r"排除|剔除|不含|不包括|除了", question) and not re.search(r"订单(?:数|量)(?:少于|不足)", question):
        return None
    completing = bool(re.search(COMPLETED, question))
    if re.search(r"未完成|待支付|已发货|未付款|仅取消|仅退货|不含|不包括|(?:渠道|品类)\s*(?:为|是|等于|=)", question):
        return None
    cancelled = bool(re.search(r"已取消|取消(?:的)?订单", question))
    returned = bool(re.search(r"已退货|退货(?:的)?订单(?!数|量)", question))
    if sum((completing, cancelled, returned)) > 1 or ("退货率" in question and (completing or cancelled or returned)):
        return None
    if completing or cancelled or returned:
        state = "已完成" if completing else "已取消" if cancelled else "已退货"
        plan.predicates.append(plan.status_is(state))
        plan.scope.append(f"只统计{state}订单")
    if re.search(r"(?:品类|品牌|城市|地区|大区|会员等级|订单号|订单编号)\s*(?:为|是|等于|=)|"
                 r"(?:大于|小于|高于|(?<!不)低于|超过|[<>])\s*\d|利润率|环比|(?<!同比)增长率", question):
        return None
    if re.search(r"同比|\byoy\b", question):
        if re.search(r"客单价|订单数|订单量|退货率|中位数|复购|平均|占比", question):
            return None
        dimensions = _dimensions(plan, schema, question)
        return _yoy(plan, scopes, dimensions, question) if dimensions is not None else None
    if scopes:
        if len(scopes) != 1 or not plan.time_field:
            return None
        plan.predicates.append(_date_filter(plan.table.column(plan.time_field), *scopes[0]))
        year, month = scopes[0]
        plan.scope.append(f"订单日期限定在 {year} 年" + (f" {int(month)} 月" if month else ""))
    elif re.search(r"\d{1,2}\s*月|(?<![按逐各分每])月份为", question):
        return None

    if re.search(r"列出|明细|前\s*\d+\s*(?:条|行|笔)", question) and not re.search(
        r"汇总|按.{0,20}统计|订单数|退货率|平均|中位数|前\s*\d+\s*组|"
        r"按.{0,20}(?:列出|给出)|最低|最高|排行", question
    ):
        explicit_other = any(table.name != plan.table.name and re.search(
            rf"\b{re.escape(table.name)}\b", question
        ) for table in schema)
        if explicit_other or (not scopes and not plan.predicates):
            return None
        fields = [(m.start(), name) for name, pattern in {**FIELDS, "channel": DIMENSIONS["channel"]}.items()
                  if (m := re.search(pattern, question))]
        if any(name not in plan.table.fields for _, name in fields):
            return None
        selected = [plan.table.column(name) for _, name in sorted(fields)] or ["o.*"]
        limit = re.search(DETAIL_LIMIT, question)
        direction = "DESC" if "最大" in question else "ASC"
        return plan.build("按条件查询订单明细", "按指定日期和订单状态筛选，再按订单号排序。",
                          selected, f" ORDER BY {plan.table.column('order_id')} {direction} LIMIT {int(limit[1]) if limit else 200}")

    # Prefer named grouping dimensions over terms appearing in the metric definition.
    groupings = re.findall(r"按([^，。；]{1,30}?)(?:统计|汇总|比较|核算|计算|给出|列出|查看|分组|[，。；]|$)", question)
    grouping = next((
        part for part in groupings if any(re.search(pattern, part) for pattern in DIMENSIONS.values())
        and not re.search(r"升序|降序|排列|排序", part)
    ), question)
    dimensions = _dimensions(plan, schema, grouping)
    if dimensions is None or re.search(r"(?:各|每个|分别|按|分)(?:平台|仓库|门店|支付|省份|省市|国家|广告|活动)", question):
        return None
    if not dimensions and re.search(r"按|各|每个|排名|排行|趋势|最高|最低", question):
        return None
    if not dimensions and any(re.search(pattern, question) for pattern in DIMENSIONS.values()):
        return None
    measures = [name for name in ("revenue", "profit", "quantity", "discount_rate") if re.search(FIELDS[name], question)]
    if re.search(r"毛利|退款率|最大值|最小值|分位数|转化率|预估|预测|加权|留存率|环比", question):
        return None
    if set(measures) - plan.table.fields.keys():
        return None
    if re.search(r"复购|重复购买", question):
        if measures or re.search(r"取消|退货|客单价|中位数", question):
            return None
        if not completing:
            plan.predicates.append(plan.status_is("已完成"))
            plan.scope.append("只统计已完成订单")
        return _repeat(plan, dimensions, question)
    if re.search(r"中位数|\bmedian\b", question):
        if re.search(r"客单价|订单数|退货率|占比", question):
            return None
        return _median(plan, dimensions, measures)
    return _aggregates(plan, dimensions, measures, question)


def needs_exact_plan(question, schema):
    """Guard unsupported business requests against an unrelated overview."""
    if not any(ORDER_FIELDS <= t.fields.keys() for t in bind_tables(schema)):
        return False
    return bool(re.search(
        r"销售额|实付金额|营收|订单(?:总)?(?:数|量)|净?利润|销量|折扣率|已完成|已取消|已退货|"
        r"同比|环比|复购|客单价|中位数|退货率|退款率|占比|分母|转化率|留存率|"
        r"仅统计|只统计|少于\s*\d|不少于\s*\d|^按.{1,24}(?:统计|计算|汇总)|"
        r"上月|本月|今年|去年|上半年|下半年|截至|渠道(?:为|是|等于)|"
        r"20\d{2}\s*年.{0,30}(?:订单|折扣)", question,
    ))
