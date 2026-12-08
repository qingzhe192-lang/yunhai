import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import sqlglot
from sqlglot import exp

from app.schemas.modeling import CleaningRules, JoinRule, ModelingConfig, OutputColumn


class ModelingError(ValueError):
    pass


def identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def column_type(declared: str) -> str:
    declared = declared.upper()
    if "INT" in declared:
        return "INTEGER"
    if any(term in declared for term in ("REAL", "FLOA", "DOUB", "DEC", "NUM")):
        return "REAL"
    if declared in {"BOOLEAN", "BOOL"}:
        return "INTEGER"
    return "TEXT"


@dataclass
class SourceTable:
    dataset_id: int
    dataset_name: str
    db_path: Path
    schema: dict
    index: int

    @property
    def name(self) -> str:
        return self.schema["table_name"]

    @property
    def columns(self) -> dict:
        return {c["name"]: c for c in self.schema["columns"]}

    def field(self, column: str) -> str:
        try:
            position = list(self.columns).index(column)
        except ValueError:
            raise ModelingError(f"字段 {column or '（未选择）'} 不存在于 {self.name} 表") from None
        return f"t{self.index}_c{position}"

    @property
    def fields(self) -> list[str]:
        return [f"t{self.index}_c{position}" for position in range(len(self.columns))]

    @property
    def raw(self) -> str:
        return f"raw_{self.index}"

    @property
    def clean(self) -> str:
        return f"clean_{self.index}"


def _stage(conn: sqlite3.Connection, sources: list[SourceTable]) -> None:
    for table in sources:
        conn.execute("ATTACH DATABASE ? AS source", (table.db_path.resolve().as_uri() + "?mode=ro",))
        try:
            columns = ", ".join(
                f"{identifier(name)} AS {field}"
                for name, field in zip(table.columns, table.fields)
            )
            conn.execute(f"CREATE TABLE {table.raw} AS SELECT {columns} FROM source.{identifier(table.name)}")
        finally:
            conn.execute("DETACH DATABASE source")


def _field_names(name: str) -> str:
    return re.sub(r"[\W_]+", "", name.casefold())


def join_value(field: str) -> str:
    # Join text and numeric IDs across CSV/Excel imports while preserving leading zeroes.
    return (
        f"(CASE WHEN typeof({field}) = 'real' AND {field} = CAST({field} AS INTEGER) "
        f"THEN CAST(CAST({field} AS INTEGER) AS TEXT) ELSE NULLIF(CAST({field} AS TEXT), '') END)"
    )


def suggest_joins(conn: sqlite3.Connection, sources: list[SourceTable], primary: int) -> list[dict]:
    _stage(conn, sources)
    candidates = {}
    for table in sources:
        ranked = sorted(
            table.columns,
            key=lambda name: not (table.columns[name].get("primary_key") or name.lower().endswith("id")),
        )[:24]
        candidates[table.index] = {
            name: {row[0] for row in conn.execute(
                f"SELECT {join_value(table.field(name))} FROM {table.raw} LIMIT 600"
            ) if row[0] is not None}
            for name in ranked
        }

    attached = [primary]
    remaining = set(range(len(sources))) - {primary}
    suggestions = []
    while remaining:
        best = (0.0, attached[0], min(remaining), "", "")
        for left in attached:
            for right in sorted(remaining):
                for lk, lv in candidates[left].items():
                    for rk, rv in candidates[right].items():
                        if not lv or not rv:
                            continue
                        overlap = len(lv & rv) / min(len(lv), len(rv))
                        same = _field_names(lk) == _field_names(rk)
                        key_like = all(
                            name.lower().endswith(("id", "key", "code")) or table.columns[name].get("primary_key")
                            for name, table in ((lk, sources[left]), (rk, sources[right]))
                        )
                        if not same and (not key_like or overlap < 0.15):
                            continue
                        score = overlap * 3 + int(same) + int(key_like)
                        if not overlap and not key_like:
                            continue
                        if score > best[0]:
                            best = (score, left, right, lk, rk)
        _, left, right, lk, rk = best
        suggestions.append(JoinRule(left=left, right=right, left_key=lk, right_key=rk).model_dump())
        attached.append(right)
        remaining.remove(right)
    return suggestions


def _validate_joins(config: ModelingConfig, sources: list[SourceTable]) -> dict[int, set[str]]:
    attached = {config.primary}
    keys = {i: set() for i in range(len(sources))}
    for rule in config.joins:
        if rule.left not in attached or rule.right not in keys or rule.right in attached:
            raise ModelingError("请按执行顺序为每张从表指定一张已接入的左表")
        sources[rule.left].field(rule.left_key)
        sources[rule.right].field(rule.right_key)
        keys[rule.left].add(rule.left_key)
        keys[rule.right].add(rule.right_key)
        attached.add(rule.right)
    if len(attached) != len(sources):
        raise ModelingError("请为每张从表配置关联键")
    return keys


def _clean(conn: sqlite3.Connection, table: SourceTable, keys: set[str], rules: CleaningRules) -> dict:
    fields = ", ".join(table.fields)
    before = conn.execute(f"SELECT COUNT(*) FROM {table.raw}").fetchone()[0]
    unique = conn.execute(f"SELECT COUNT(*) FROM (SELECT DISTINCT {fields} FROM {table.raw})").fetchone()[0]
    blanks = [f"NULLIF(TRIM(CAST({table.field(key)} AS TEXT), char(9,10,13,32)), '') IS NULL" for key in sorted(keys)]
    empty_keys = " OR ".join(blanks) or "0"
    trimmed = {f: f"TRIM({f}, char(9,10,13,32))" for f in table.fields}
    space_checks = [f"(typeof({f}) = 'text' AND {f} COLLATE BINARY <> {trimmed[f]})" for f in table.fields]
    missing_checks = [f"NULLIF({trimmed[f]}, '') IS NULL" for f in table.fields]
    count_exprs = [empty_keys, " OR ".join(space_checks), " OR ".join(missing_checks)]
    counts = ", ".join(f"COALESCE(SUM({expr}), 0)" for expr in (f"({c})" for c in count_exprs))
    key_rows, whitespace_rows, missing_rows = conn.execute(f"SELECT {counts} FROM {table.raw}").fetchone()

    expressions = []
    for (column, meta), field in zip(table.columns.items(), table.fields):
        value = field
        if rules.trim:
            value = f"CASE WHEN typeof({field}) = 'text' THEN NULLIF({trimmed[field]}, '') ELSE {field} END"
        if column not in keys:
            if rules.fill_text and column_type(meta["type"]) == "TEXT":
                value = f"CASE WHEN NULLIF({trimmed[field]}, '') IS NULL THEN '未知' ELSE {value} END"
            if rules.fill_numeric and column_type(meta["type"]) in {"INTEGER", "REAL"}:
                value = f"CASE WHEN NULLIF({trimmed[field]}, '') IS NULL THEN 0 ELSE {value} END"
        expressions.append(f"{value} AS {field}")
    projection = ", ".join(expressions)
    where = f" WHERE NOT ({empty_keys})" if rules.drop_empty_keys else ""
    raw_rows = f"SELECT {fields} FROM {table.raw}{where} ORDER BY rowid"
    if rules.deduplicate:
        raw_rows = f"SELECT DISTINCT {fields} FROM {table.raw}{where} ORDER BY rowid"
    conn.execute(f"CREATE TABLE {table.clean} AS SELECT {projection} FROM ({raw_rows})")
    after = conn.execute(f"SELECT COUNT(*) FROM {table.clean}").fetchone()[0]
    return {
        "table": table.index, "before": before, "after": after,
        "duplicate_rows": before - unique, "empty_key_rows": key_rows,
        "whitespace_rows": whitespace_rows, "missing_rows": missing_rows,
    }


def _join_counts(conn: sqlite3.Connection, left: str, right: str, lk: str, rk: str, trim_keys: bool = False) -> dict:
    left_value, right_value = join_value(lk), join_value(rk)
    if trim_keys:
        left_value = f"NULLIF(TRIM({left_value}, char(9,10,13,32)), '')"
        right_value = f"NULLIF(TRIM({right_value}, char(9,10,13,32)), '')"
    stats = conn.execute(
        f"""WITH l AS (SELECT {left_value} k, COUNT(*) n FROM {left} GROUP BY 1),
                r AS (SELECT {right_value} k, COUNT(*) n FROM {right} GROUP BY 1)
            SELECT COALESCE(SUM(l.n), 0),
                   COALESCE(SUM(CASE WHEN r.n IS NOT NULL THEN l.n ELSE 0 END), 0),
                   COALESCE(SUM(l.n * COALESCE(r.n, 1)), 0),
                   COALESCE(SUM(l.n * COALESCE(r.n, 0)), 0),
                   COALESCE(MAX(CASE WHEN r.n IS NOT NULL THEN l.n ELSE 0 END), 0),
                   COALESCE(MAX(r.n), 0)
            FROM l LEFT JOIN r ON l.k = r.k"""
    ).fetchone()
    total, matched, left_rows, inner_rows, left_max, right_max = stats
    return {
        "left_rows": total, "matched_rows": matched, "unmatched_rows": total - matched,
        "match_rate": round(100 * matched / total, 2) if total else 0,
        "left_join_rows": left_rows, "inner_join_rows": inner_rows,
        "expansion": round(left_rows / total, 3) if total else 0,
        "relationship": f"{'N' if left_max > 1 else '1'}:{'N' if right_max > 1 else '1'}" if matched else "无匹配",
        "recommended_strategy": "first" if right_max > 1 else "detail",
    }


def _prepare_right(conn: sqlite3.Connection, table: SourceTable, rule: JoinRule, strategy: str, keys: set[str]) -> str:
    if strategy == "detail":
        return table.clean
    result = f"right_{table.index}"
    key = table.field(rule.right_key)
    key_value = join_value(key)
    fields = ", ".join(table.fields)
    if strategy in {"first", "latest"}:
        order = f"{table.field(rule.order_by)} DESC, " if strategy == "latest" else ""
        conn.execute(
            f"CREATE TABLE {result} AS SELECT {fields} FROM (SELECT {fields}, "
            f"ROW_NUMBER() OVER (PARTITION BY {key_value} ORDER BY {order}rowid) AS rank "
            f"FROM {table.clean}) WHERE rank = 1"
        )
    else:
        if keys - {rule.right_key}:
            raise ModelingError(f"{table.name} 还需用另一个键关联下游表，请改用去重或保留明细")
        numeric = {name for name, meta in table.columns.items() if column_type(meta["type"]) != "TEXT"}
        selected = set(rule.aggregate_columns)
        if not selected or selected - (numeric - {rule.right_key}):
            raise ModelingError(f"请为 {table.name} 选择参与预聚合的数值字段")
        expressions = []
        for column, field in zip(table.columns, table.fields):
            if field == key:
                value = f"MIN({field})"
            elif column in selected:
                value = f"{strategy.upper()}(CASE WHEN typeof({field}) IN ('integer','real') THEN CAST({field} AS REAL) END)"
            else:
                value = "NULL"
            expressions.append(f"{value} AS {field}")
        conn.execute(f"CREATE TABLE {result} AS SELECT {', '.join(expressions)} FROM {table.clean} GROUP BY {key_value}")
    return result


def _unique_name(name: str, used: set[str]) -> str:
    candidate = name
    suffix = 2
    while candidate.casefold() in used:
        candidate = f"{name}_{suffix}"
        suffix += 1
    used.add(candidate.casefold())
    return candidate


def _formula(expression: str, columns: dict[str, str]) -> str:
    try:
        parsed = sqlglot.parse(expression, read="sqlite")
    except sqlglot.errors.SqlglotError as exc:
        raise ModelingError("计算表达式语法有误") from exc
    if len(parsed) != 1:
        raise ModelingError("请输入一个计算表达式")

    def compile_node(node):
        if isinstance(node, exp.Column) and not node.table and not node.db and not node.catalog and not node.is_star:
            name = node.name
            if columns.get(name) not in {"INTEGER", "REAL"}:
                raise ModelingError(f"计算字段只能引用已选的数值列：{name}")
            quoted = identifier(name)
            return f"(CASE WHEN typeof({quoted}) IN ('integer','real') THEN CAST({quoted} AS REAL) END)"
        if isinstance(node, exp.Literal) and not node.is_string and re.fullmatch(r"[0-9.]+(?:[eE][+-]?\d+)?", node.this):
            return node.this
        if isinstance(node, exp.Paren):
            return f"({compile_node(node.this)})"
        if isinstance(node, exp.Neg):
            return f"(-{compile_node(node.this)})"
        for node_type, op in ((exp.Add, "+"), (exp.Sub, "-"), (exp.Mul, "*"), (exp.Div, "/"), (exp.Mod, "%")):
            if isinstance(node, node_type):
                return f"({compile_node(node.this)} {op} {compile_node(node.expression)})"
        raise ModelingError("计算字段仅支持数字、数值列名、括号和四则运算")

    return compile_node(parsed[0])


def _output(config: ModelingConfig, sources: list[SourceTable], audits: list[dict]) -> list[dict]:
    ordered = [config.primary] + [rule.right for rule in config.joins]
    right_rules = {rule.right: (rule, audit["strategy"]) for rule, audit in zip(config.joins, audits)}
    if config.columns is None:
        config_columns = [
            OutputColumn(table=i, column=name)
            for i in ordered for name in sources[i].columns
            if i not in right_rules or name != right_rules[i][0].right_key
        ]
    else:
        config_columns = config.columns
    if not config_columns:
        raise ModelingError("请至少保留一个输出字段")
    used = set()
    included = set()
    output = []
    for item in config_columns:
        if item.table >= len(sources):
            raise ModelingError("输出字段所属的数据表未被选择")
        table = sources[item.table]
        field = table.field(item.column)
        if field in included:
            raise ModelingError(f"重复选择字段 {table.name}.{item.column}")
        included.add(field)
        meta = table.columns[item.column]
        right_rule = right_rules.get(item.table)
        dtype = column_type(meta["type"])
        description = item.description if item.description is not None else meta.get("description", "")
        if right_rule and right_rule[1] in {"sum", "avg"} and item.column != right_rule[0].right_key:
            if item.column not in right_rule[0].aggregate_columns:
                # Values that lack an aggregation rule have no defined value at this grain.
                continue
            dtype = "REAL"
            description = f"{'求和' if right_rule[1] == 'sum' else '均值'}预聚合。{description}"
        name = _unique_name(item.column, used)
        output.append({"name": name, "type": dtype, "description": description, "expression": field,
                       "source": {"table": item.table, "column": item.column}})
    if not output:
        raise ModelingError("当前预聚合设置下没有可输出的字段")
    return output


def _derived_output(config: ModelingConfig, output: list[dict]) -> list[dict]:
    column_types = {item["name"]: item["type"] for item in output}
    names = {name.casefold() for name in column_types}
    derived = []
    for item in config.derived:
        name = item.name.strip()
        if not re.fullmatch(r"[^\W\d]\w*", name) or name.casefold() in names:
            raise ModelingError(f"派生字段名无效或已存在：{name}")
        names.add(name.casefold())
        source = item.expression.strip()
        if item.kind == "month":
            if source not in column_types:
                raise ModelingError(f"月份字段来源不在输出列中：{source}")
            expression = f"strftime('%Y-%m', {identifier(source)})"
            dtype = "TEXT"
        else:
            expression = _formula(source, column_types)
            dtype = "REAL"
        derived.append({"name": name, "type": dtype, "description": item.description, "expression": expression,
                        "derived": item.model_dump()})
    return derived


def _create_table(conn: sqlite3.Connection, target: str, columns: list[dict], select: str) -> None:
    definitions = ", ".join(f"{identifier(c['name'])} {c['type']}" for c in columns)
    conn.execute(f"CREATE TABLE {target} ({definitions})")
    conn.execute(f"INSERT INTO {target} {select}")


def _index(conn: sqlite3.Connection, table: str, columns: list[str]) -> None:
    for index, column in enumerate(dict.fromkeys(columns)):
        conn.execute(f"CREATE INDEX output.{identifier(f'idx_{table}_{index}')} ON {identifier(table)} ({identifier(column)})")


def run_model(
    conn: sqlite3.Connection, sources: list[SourceTable], config: ModelingConfig,
    cleaning: CleaningRules, table_name: str = "", output_path: Path | None = None,
) -> dict:
    keys = _validate_joins(config, sources)
    _stage(conn, sources)
    quality = [_clean(conn, table, keys[table.index], cleaning) for table in sources]
    primary = sources[config.primary]
    current = primary.clean
    audits = []
    if output_path:
        conn.execute("ATTACH DATABASE ? AS output", (str(output_path),))
    lineage = {
        "mode": config.mode, "primary": config.primary,
        "sources": [{"dataset_id": t.dataset_id, "dataset_name": t.dataset_name, "table_name": t.name} for t in sources],
        "quality": quality, "joins": audits,
    }
    if config.mode == "union":
        # Preserve independent source tables and keep the configured joins as dataset metadata.
        used = set()
        names = {i: _unique_name(sources[i].name, used) for i in [config.primary] + [r.right for r in config.joins]}
        for rule in config.joins:
            left, right = sources[rule.left], sources[rule.right]
            counts = _join_counts(conn, left.clean, right.clean, left.field(rule.left_key), right.field(rule.right_key))
            audits.append({**rule.model_dump(), **counts, "strategy": "detail",
                           "left_table": names[rule.left], "right_table": names[rule.right]})
        descriptions = {}
        column_descriptions = {}
        for source in sources:
            name = names[source.index]
            description = source.schema.get("description", "")
            descriptions[name] = description
            column_descriptions[name] = {n: c.get("description", "") for n, c in source.columns.items()}
            if output_path:
                columns = [{"name": n, "type": column_type(c["type"])} for n, c in source.columns.items()]
                _create_table(conn, f"output.{identifier(name)}", columns, f"SELECT {', '.join(source.fields)} FROM {source.raw}")
                _index(conn, name, sorted(keys[source.index]))
            lineage["sources"][source.index]["output_table"] = name
        lineage["grain"] = "各表保留来源表粒度，按已配置关联键查询。"
        lineage["row_count"] = sum(item["before"] for item in quality)
        lineage["table_name"] = names[config.primary]
        rows = conn.execute(f"SELECT {', '.join(primary.fields)} FROM {primary.raw} LIMIT 20").fetchall()
        preview = {"columns": list(primary.columns), "rows": [dict(zip(primary.columns, row)) for row in rows]}
        return {"lineage": lineage, "descriptions": descriptions, "column_descriptions": column_descriptions,
                "preview": preview, "output_columns": []}

    lineage["cleaning"] = cleaning.model_dump()
    main_rows = quality[primary.index]["after"]
    output_rows = main_rows
    for i, rule in enumerate(config.joins):
        left, right = sources[rule.left], sources[rule.right]
        lk, rk = left.field(rule.left_key), right.field(rule.right_key)
        counts = _join_counts(conn, current, right.clean, lk, rk)
        if not cleaning.trim and (quality[rule.left]["whitespace_rows"] or quality[rule.right]["whitespace_rows"]):
            normalized = _join_counts(conn, current, right.clean, lk, rk, trim_keys=True)
            if normalized["matched_rows"] > counts["matched_rows"]:
                counts["trimmed_match_rate"] = normalized["match_rate"]
        strategy = counts["recommended_strategy"] if rule.strategy == "auto" else rule.strategy
        ready_right = _prepare_right(conn, right, rule, strategy, keys[rule.right])
        output_rows = counts["inner_join_rows"] if rule.kind == "inner" else counts["left_join_rows"]
        if strategy != "detail":
            output_rows = counts["matched_rows"] if rule.kind == "inner" else counts["left_rows"]
        result = f"joined_{i}"
        join = "LEFT JOIN" if rule.kind == "left" else "INNER JOIN"
        conn.execute(f"CREATE INDEX ix_{i} ON {ready_right} ({join_value(rk)})")
        join_sql = (
            f"SELECT l.*, r.* FROM {current} l {join} {ready_right} r "
            f"ON {join_value(f'l.{lk}')} = {join_value(f'r.{rk}')}"
        )
        if i == len(config.joins) - 1:
            conn.execute(f"CREATE VIEW {result} AS {join_sql}")
        else:
            conn.execute(f"CREATE TABLE {result} AS {join_sql}")
        if i > 0 and i < len(config.joins) - 1:
            conn.execute(f"DROP TABLE {current}")
        current = result
        audits.append({**rule.model_dump(), **counts, "strategy": strategy, "output_rows": output_rows})

    output = _output(config, sources, audits)
    derived = _derived_output(config, output)
    projection = ", ".join(f"{c['expression']} AS {identifier(c['name'])}" for c in output)
    values = f"SELECT {projection} FROM {current}"
    if derived:
        computed = ", ".join(f"{c['expression']} AS {identifier(c['name'])}" for c in derived)
        values = f"SELECT base.*, {computed} FROM ({values}) base"
    columns = output + derived
    names = [c["name"] for c in columns]
    lineage["row_count"] = output_rows
    lineage["table_name"] = table_name
    grain = config.grain.strip()
    expands = any(a["strategy"] == "detail" and a["relationship"] in {"1:N", "N:N"} for a in audits)
    if expands:
        grain = grain or f"关联后为明细粒度，{primary.name} 原始行可能重复。"
    else:
        grain = grain or f"每行对应 {primary.name} 经清洗并通过关联条件的一条来源记录。"
    lineage["grain"] = grain
    lineage["expands_primary"] = expands
    lineage["columns"] = [{k: v for k, v in column.items() if k != "expression"} for column in columns]
    description = f"DWD 宽表。粒度：{grain}"
    if expands:
        description += f" 计算 {primary.name} 级指标时，应按其实际业务键恢复主表粒度。"
    if any(a["relationship"] in {"N:1", "N:N"} for a in audits):
        description += " 右表字段可能在多行重复，汇总前需按指标所属业务粒度去重。"
    if output_path:
        _create_table(conn, f"output.{identifier(table_name)}", columns, values)
        important = [
            c["name"] for c in output
            if c["source"]["column"] in keys[c["source"]["table"]]
            or re.search(r"id$|date|month|time|category|status", c["name"], re.I)
        ]
        _index(conn, table_name, important[:8])
    rows = conn.execute(f"{values} LIMIT 20").fetchall()
    return {
        "lineage": lineage,
        "descriptions": {table_name: description},
        "column_descriptions": {table_name: {c["name"]: c["description"] for c in columns}},
        "preview": {"columns": names, "rows": [dict(zip(names, row)) for row in rows]},
        "output_columns": lineage["columns"],
    }
