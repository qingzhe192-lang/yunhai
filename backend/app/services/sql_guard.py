import re
from typing import Any, Dict, List, Set

import sqlglot
from sqlglot import exp

from app.core.config import settings

FORBIDDEN_KEYWORDS = {
    "DROP", "DELETE", "UPDATE", "INSERT", "ALTER", "CREATE", "REPLACE",
    "TRUNCATE", "ATTACH", "DETACH", "PRAGMA", "VACUUM", "REINDEX", "GRANT", "REVOKE",
}

FORBIDDEN_TABLES = {
    "sqlite_master", "sqlite_schema", "sqlite_temp_master", "sqlite_temp_schema",
    "users", "analysis_sessions", "analysis_turns", "analysis_reports",
}

FORBIDDEN_FUNCTIONS = {"load_extension", "randomblob", "zeroblob"}


def clean_sql_text(raw_sql: str) -> str:
    text = (raw_sql or "").strip()
    m = re.search(r"```(?:sql)?\s*(.*?)```", text, flags=re.IGNORECASE | re.DOTALL)
    if m:
        text = m.group(1).strip()
    return text.rstrip(";").strip()


def validate_and_secure_sql(
    raw_sql: str,
    allowed_tables: Set[str],
    default_limit: int = None,
    max_limit: int = None,
) -> Dict[str, Any]:
    """
    基于 sqlglot AST 的 SQL 安全校验器：
    1. 禁止多语句注入
    2. 仅允许只读 SELECT / UNION 查询
    3. 拦截 DML/DDL/系统指令及敏感表/函数
    4. 校验表名必须在当前数据集白名单内
    5. 自动补齐或限制 LIMIT 行数
    """
    default_limit = default_limit or settings.SQL_DEFAULT_LIMIT
    max_limit = max_limit or settings.SQL_MAX_LIMIT
    cleaned = clean_sql_text(raw_sql)

    checks: List[Dict[str, Any]] = []
    warnings: List[str] = []

    if not cleaned:
        return {
            "passed": False,
            "risk_level": "high",
            "original_sql": raw_sql,
            "safe_sql": "",
            "blocked_reason": "SQL 内容为空",
            "auto_limited": False,
            "checks": [{"rule": "非空校验", "passed": False, "detail": "未生成有效 SQL 语句"}],
            "warnings": [],
        }

    # 1. 语法与多语句解析
    try:
        statements = [s for s in sqlglot.parse(cleaned, read="sqlite") if s is not None]
    except Exception as exc:
        return {
            "passed": False,
            "risk_level": "medium",
            "original_sql": cleaned,
            "safe_sql": cleaned,
            "blocked_reason": f"SQL 语法解析失败: {exc}",
            "auto_limited": False,
            "checks": [{"rule": "AST语法解析", "passed": False, "detail": str(exc)}],
            "warnings": [],
        }

    if len(statements) != 1:
        return {
            "passed": False,
            "risk_level": "high",
            "original_sql": cleaned,
            "safe_sql": cleaned,
            "blocked_reason": f"禁止执行多条 SQL 语句（检测到 {len(statements)} 条），防止分号注入",
            "auto_limited": False,
            "checks": [{"rule": "单语句限制", "passed": False, "detail": f"检测到 {len(statements)} 条语句"}],
            "warnings": [],
        }
    checks.append({"rule": "单语句与语法解析", "passed": True, "detail": "AST 解析通过，仅包含单条查询"})

    ast = statements[0]

    # 2. 只读节点检查
    allowed_root = (exp.Select, exp.Union)
    if not isinstance(ast, allowed_root):
        return {
            "passed": False,
            "risk_level": "high",
            "original_sql": cleaned,
            "safe_sql": cleaned,
            "blocked_reason": f"仅允许只读 SELECT 查询，已拦截语句类型: {ast.__class__.__name__}",
            "auto_limited": False,
            "checks": checks + [{"rule": "只读查询校验", "passed": False, "detail": f"非法节点 {ast.__class__.__name__}"}],
            "warnings": [],
        }

    # 检查 AST 内部是否嵌套写操作或命令
    forbidden_node_types = (exp.Drop, exp.Delete, exp.Update, exp.Insert, exp.Alter, exp.Create, exp.Command)
    for node in ast.walk():
        if isinstance(node, forbidden_node_types):
            return {
                "passed": False,
                "risk_level": "high",
                "original_sql": cleaned,
                "safe_sql": cleaned,
                "blocked_reason": f"检测到危险操作节点: {node.__class__.__name__}",
                "auto_limited": False,
                "checks": checks + [{"rule": "只读查询校验", "passed": False, "detail": f"拦截 {node.__class__.__name__}"}],
                "warnings": [],
            }

    # 补充正则关键字护栏（剔除字符串常量后检查）
    sql_no_strings = re.sub(r"'[^']*'|\"[^\"]*\"", " ", cleaned)
    upper_tokens = set(re.findall(r"\b[A-Z_]+\b", sql_no_strings.upper()))
    hit_kw = upper_tokens.intersection(FORBIDDEN_KEYWORDS)
    if hit_kw:
        return {
            "passed": False,
            "risk_level": "high",
            "original_sql": cleaned,
            "safe_sql": cleaned,
            "blocked_reason": f"检测到禁止的高危关键字: {', '.join(sorted(hit_kw))}",
            "auto_limited": False,
            "checks": checks + [{"rule": "高危关键字过滤", "passed": False, "detail": ", ".join(sorted(hit_kw))}],
            "warnings": [],
        }
    checks.append({"rule": "只读与高危关键字校验", "passed": True, "detail": "未包含任何写入/DDL/系统指令"})

    # 3. 函数黑名单校验
    for func in ast.find_all(exp.Anonymous, exp.Func):
        fname = (func.name or "").lower()
        if fname in FORBIDDEN_FUNCTIONS:
            return {
                "passed": False,
                "risk_level": "high",
                "original_sql": cleaned,
                "safe_sql": cleaned,
                "blocked_reason": f"禁止调用高危函数: {fname}",
                "auto_limited": False,
                "checks": checks + [{"rule": "危险函数拦截", "passed": False, "detail": fname}],
                "warnings": [],
            }

    # 4. 表白名单与系统表隔离校验
    cte_names = {cte.alias_or_name.lower() for cte in ast.find_all(exp.CTE) if cte.alias_or_name}
    allowed_lower = {t.lower() for t in allowed_tables}
    referenced_tables = []
    for tbl in ast.find_all(exp.Table):
        tname = (tbl.name or "").strip()
        if not tname:
            continue
        tlower = tname.lower()
        if tlower in cte_names:
            continue
        referenced_tables.append(tname)
        if tlower in FORBIDDEN_TABLES or tlower.startswith("sqlite_"):
            return {
                "passed": False,
                "risk_level": "high",
                "original_sql": cleaned,
                "safe_sql": cleaned,
                "blocked_reason": f"禁止访问系统表或受保护表: {tname}",
                "auto_limited": False,
                "checks": checks + [{"rule": "表级隔离校验", "passed": False, "detail": f"受保护表 {tname}"}],
                "warnings": [],
            }
        if allowed_lower and tlower not in allowed_lower:
            return {
                "passed": False,
                "risk_level": "medium",
                "original_sql": cleaned,
                "safe_sql": cleaned,
                "blocked_reason": f"引用的表 `{tname}` 不在当前数据集白名单中（允许的表: {', '.join(sorted(allowed_tables))}）",
                "auto_limited": False,
                "checks": checks + [{"rule": "数据集表白名单", "passed": False, "detail": f"未知表 {tname}"}],
                "warnings": [],
            }
    checks.append(
        {
            "rule": "数据集表白名单",
            "passed": True,
            "detail": f"引用表校验通过: {', '.join(dict.fromkeys(referenced_tables)) or '无外部表'}",
        }
    )

    # 5. LIMIT 自动注入与上限控制
    auto_limited = False
    limit_expr = ast.args.get("limit")
    if limit_expr is None:
        ast = ast.limit(default_limit)
        auto_limited = True
        warnings.append(f"查询未指定 LIMIT，已自动追加 LIMIT {default_limit} 以防止大结果集内存溢出")
        checks.append({"rule": "行数保护(LIMIT)", "passed": True, "detail": f"已自动追加 LIMIT {default_limit}"})
    else:
        try:
            limit_val = int(limit_expr.expression.name)
            if limit_val > max_limit:
                ast = ast.limit(max_limit)
                auto_limited = True
                warnings.append(f"原 LIMIT {limit_val} 超过安全上限，已自动调整为 LIMIT {max_limit}")
                checks.append({"rule": "行数保护(LIMIT)", "passed": True, "detail": f"已钳制至 LIMIT {max_limit}"})
            else:
                checks.append({"rule": "行数保护(LIMIT)", "passed": True, "detail": f"LIMIT {limit_val} 符合安全范围"})
        except Exception:
            checks.append({"rule": "行数保护(LIMIT)", "passed": True, "detail": "已包含 LIMIT 子句"})

    safe_sql = ast.sql(dialect="sqlite", pretty=True)
    return {
        "passed": True,
        "risk_level": "low",
        "original_sql": cleaned,
        "safe_sql": safe_sql,
        "blocked_reason": "",
        "auto_limited": auto_limited,
        "checks": checks,
        "warnings": warnings,
    }
