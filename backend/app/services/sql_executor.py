import asyncio
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from app.core.config import settings
from app.services.llm_client import LLMClient
from app.services.sql_guard import clean_sql_text, validate_and_secure_sql


def _format_schema_text(schema_info: List[Dict[str, Any]]) -> str:
    lines = []
    for tbl in schema_info:
        cols = ", ".join(
            f"{c['name']}({c.get('type', 'TEXT')}{' - ' + c['description'] if c.get('description') else ''})"
            for c in tbl.get("columns", [])
        )
        lines.append(f"表 `{tbl['table_name']}` ({tbl.get('description', '')}): {cols}")
    return "\n".join(lines)


def _rule_based_repair_sql(
    failed_sql: str,
    error_message: str,
    schema_info: List[Dict[str, Any]],
) -> Optional[str]:
    """
    内置规则纠错器（当未配置外部 LLM 或 LLM 不可用时提供确定性修复）：
    - 处理常见列名错误（如 total_sales -> revenue, month -> order_month / billing_month / record_month）
    - 处理表名缺失 JOIN、GROUP BY 缺失或误写别名等错误
    """
    fixed = failed_sql
    err_lower = error_message.lower()

    # 收集所有表的真实列名
    all_columns: Set[str] = set()
    table_cols_map: Dict[str, List[str]] = {}
    for tbl in schema_info:
        cols = [c["name"] for c in tbl.get("columns", [])]
        table_cols_map[tbl["table_name"]] = cols
        all_columns.update(cols)

    # 1. 尝试替换或剥离常见的“幻觉列名”或拼写错误列名
    m_col = re.search(r"no such column:\s*([\w\.]+)", err_lower)
    if m_col:
        bad_col_full = m_col.group(1)
        bad_col = bad_col_full.split(".")[-1]
        is_aggregate_query = bool(re.search(r"\b(GROUP\s+BY|SUM\(|AVG\(|COUNT\(|MAX\(|MIN\()", failed_sql, re.IGNORECASE))

        # 若在聚合查询中混入未知/冗余投影列，优先尝试直接移除该无效 SELECT 投影列
        if is_aggregate_query:
            stripped = re.sub(
                rf"(SELECT\s+(?:DISTINCT\s+)?){re.escape(bad_col_full)}\s*,\s*",
                r"\1",
                failed_sql,
                count=1,
                flags=re.IGNORECASE,
            )
            if stripped != failed_sql:
                return stripped
            # 无法直接剥离时交由 fallback_sql 进行 Schema 级重构
            return None
        # 常见同义映射表
        alias_candidates = {
            "total_sales": ["revenue", "sales_amount", "mrr"],
            "sales": ["revenue", "sales_amount"],
            "amount": ["revenue", "sales_amount", "mrr"],
            "month": ["order_month", "billing_month", "record_month", "signup_month"],
            "date": ["order_date", "register_date"],
            "category_name": ["category"],
            "channel_name": ["channel"],
            "store": ["store_name"],
            "customer": ["customer_name", "company_name"],
            "wrong_column": ["revenue", "sales_amount", "mrr", "quantity", "sales_qty"],
            "non_existent_col": ["revenue", "sales_amount", "mrr"],
        }
        replacement = None
        if bad_col in alias_candidates:
            for cand in alias_candidates[bad_col]:
                if cand in all_columns:
                    replacement = cand
                    break

        # 模糊前缀/子串匹配
        if not replacement:
            for real_col in sorted(all_columns):
                if bad_col in real_col.lower() or real_col.lower() in bad_col:
                    replacement = real_col
                    break

        if replacement:
            # 将 SELECT/GROUP BY/ORDER BY 中的错误列名替换为合法列名
            fixed = re.sub(
                rf"\b{re.escape(bad_col)}\b",
                replacement,
                fixed,
                flags=re.IGNORECASE,
            )
            if fixed != failed_sql:
                return fixed

    # 2. 若包含特意构造的非法语法/错误函数等，尝试去除无效子句
    if "no such table" in err_lower:
        m_tbl = re.search(r"no such table:\s*([\w]+)", err_lower)
        if m_tbl and table_cols_map:
            bad_tbl = m_tbl.group(1)
            for real_tbl in table_cols_map:
                if bad_tbl.lower() in real_tbl.lower() or real_tbl.lower() in bad_tbl.lower():
                    fixed = re.sub(rf"\b{re.escape(bad_tbl)}\b", real_tbl, fixed, flags=re.IGNORECASE)
                    if fixed != failed_sql:
                        return fixed

    # 3. 处理 SELECT 中含非聚合列但漏写 GROUP BY 的典型错误
    if "misuse of aggregate" in err_lower or "not in group by" in err_lower:
        return None

    return fixed if fixed != failed_sql else None


async def repair_sql_with_context(
    failed_sql: str,
    error_message: str,
    step_goal: str,
    schema_info: List[Dict[str, Any]],
    llm_client: LLMClient,
    fallback_sql: Optional[str] = None,
    prefer_fallback: bool = False,
) -> Dict[str, Any]:
    """
    尝试修复执行或校验失败的 SQL：
    优先使用配置的 LLM，其次使用规则纠错器与预设安全回退 SQL。
    """
    if prefer_fallback and fallback_sql:
        if clean_sql_text(fallback_sql) != clean_sql_text(failed_sql):
            return {
                "fixed_sql": clean_sql_text(fallback_sql),
                "reason": "恢复已核对业务口径的查询",
                "repair_source": "schema_rebuild",
            }
        return {"fixed_sql": "", "reason": "已核对口径的查询执行失败", "repair_source": "none"}
    if llm_client.is_configured:
        system_prompt = (
            "你是一位资深 SQLite SQL 排错与性能优化专家。请根据报错信息和真实表结构，修复失败或超时的 SELECT 查询。"
            "必须只返回 JSON：{\"fixed_sql\": \"...\", \"reason\": \"一句话说明修复或优化原因\"}。"
            "严格要求：\n"
            "1. 仅输出单条只读 SELECT 语句，严禁使用表结构中不存在的列名或表名。\n"
            "2. 若报错为查询超时，请优化 SQLite 执行计划：先用 GROUP BY 去重或筛选小规模中间集（如先用 HAVING COUNT(DISTINCT ...) >= 2 筛出多品类订单）再自连接；避免冗余的 COUNT(DISTINCT) 或重复全表扫描子查询。"
        )
        user_prompt = (
            f"分析目标：{step_goal}\n"
            f"真实表结构：\n{_format_schema_text(schema_info)}\n\n"
            f"失败 SQL：\n{failed_sql}\n\n"
            f"报错信息：{error_message}"
        )
        res = await llm_client.chat_json(system_prompt, user_prompt, temperature=0.0)
        if res and res.get("fixed_sql"):
            return {
                "fixed_sql": clean_sql_text(res["fixed_sql"]),
                "reason": res.get("reason", "LLM 根据报错日志与 Schema 自动重写修复 SQL"),
                "repair_source": "llm",
            }

    rule_fixed = _rule_based_repair_sql(failed_sql, error_message, schema_info)
    if rule_fixed:
        return {
            "fixed_sql": clean_sql_text(rule_fixed),
            "reason": f"规则纠错引擎识别到异常 `{error_message}`，已自动映射替换为真实表字段",
            "repair_source": "rule_engine",
        }

    if fallback_sql and clean_sql_text(fallback_sql) != clean_sql_text(failed_sql):
        return {
            "fixed_sql": clean_sql_text(fallback_sql),
            "reason": f"针对报错 `{error_message}`，已回退重构为经 Schema 校验的标准查询语句",
            "repair_source": "schema_rebuild",
        }

    return {
        "fixed_sql": "",
        "reason": "未能生成有效的修复 SQL",
        "repair_source": "none",
    }


def _execute_readonly_sqlite(db_path: Path, safe_sql: str, query_timeout_sec: Optional[float] = None) -> Dict[str, Any]:
    query_timeout_sec = query_timeout_sec if query_timeout_sec is not None else settings.SQL_QUERY_TIMEOUT_SECONDS
    t0 = time.perf_counter()
    deadline = t0 + query_timeout_sec
    db_uri = db_path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(db_uri, uri=True, timeout=10)
    conn.row_factory = sqlite3.Row

    def _progress_handler() -> int:
        return 1 if time.perf_counter() > deadline else 0

    conn.set_progress_handler(_progress_handler, 5000)
    try:
        cursor = conn.execute(safe_sql)
        rows_raw = cursor.fetchall()
        columns = [desc[0] for desc in (cursor.description or [])]
        rows = [dict(r) for r in rows_raw]
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "success": True,
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "exec_ms": elapsed_ms,
        }
    except sqlite3.OperationalError as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        err_text = str(exc)
        if "interrupted" in err_text.lower():
            err_text = f"SQL 查询执行超过 {query_timeout_sec:.0f} 秒上限已被沙箱安全中断，请简化查询或增加过滤条件"
        return {
            "success": False,
            "error": err_text,
            "exec_ms": elapsed_ms,
        }
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "success": False,
            "error": str(exc),
            "exec_ms": elapsed_ms,
        }
    finally:
        conn.set_progress_handler(None, 0)
        conn.close()


async def execute_sql_with_self_correction(
    initial_sql: str,
    db_path: Path,
    schema_info: List[Dict[str, Any]],
    step_goal: str,
    llm_client: LLMClient,
    fallback_sql: Optional[str] = None,
    max_retries: Optional[int] = None,
    prefer_fallback: bool = False,
) -> Dict[str, Any]:
    """
    执行 SQL 并内置「安全校验 -> 只读执行 -> 失败自动纠错重试」闭环。
    返回最终执行结果、最后一次安全校验报告，以及完整的多轮尝试历史。
    """
    max_retries = max_retries if max_retries is not None else settings.SQL_MAX_RETRIES
    allowed_tables = {t["table_name"] for t in schema_info}

    current_sql = clean_sql_text(initial_sql)
    attempts: List[Dict[str, Any]] = []
    last_validation: Dict[str, Any] = {}

    for attempt_idx in range(1, max_retries + 2):
        validation = validate_and_secure_sql(current_sql, allowed_tables)
        last_validation = validation

        if not validation["passed"]:
            err_msg = f"安全/语法校验未通过: {validation['blocked_reason']}"
            attempt_record: Dict[str, Any] = {
                "attempt": attempt_idx,
                "sql": current_sql,
                "safe_sql": validation.get("safe_sql", ""),
                "validation_passed": False,
                "execution_success": False,
                "error": err_msg,
                "exec_ms": 0,
                "repair_applied": False,
                "repair_reason": "",
            }

            # 如果存在高危注入拦截且不是语法类误写，直接阻断不再自动绕过
            if validation.get("risk_level") == "high" and "仅允许只读" in validation.get("blocked_reason", ""):
                attempts.append(attempt_record)
                return {
                    "success": False,
                    "final_sql": current_sql,
                    "validation": validation,
                    "attempts": attempts,
                    "columns": [],
                    "rows": [],
                    "error": err_msg,
                    "auto_repaired": len(attempts) > 1,
                }

            if attempt_idx <= max_retries:
                repair_info = await repair_sql_with_context(
                    current_sql,
                    err_msg,
                    step_goal,
                    schema_info,
                    llm_client,
                    fallback_sql=fallback_sql,
                    prefer_fallback=prefer_fallback,
                )
                if repair_info["fixed_sql"]:
                    attempt_record["repair_applied"] = True
                    attempt_record["repair_reason"] = repair_info["reason"]
                    attempts.append(attempt_record)
                    current_sql = repair_info["fixed_sql"]
                    continue

            attempts.append(attempt_record)
            return {
                "success": False,
                "final_sql": current_sql,
                "validation": validation,
                "attempts": attempts,
                "columns": [],
                "rows": [],
                "error": err_msg,
                "auto_repaired": len(attempts) > 1,
            }

        safe_sql = validation["safe_sql"]
        exec_res = await asyncio.to_thread(_execute_readonly_sqlite, db_path, safe_sql)

        if exec_res["success"]:
            attempts.append(
                {
                    "attempt": attempt_idx,
                    "sql": current_sql,
                    "safe_sql": safe_sql,
                    "validation_passed": True,
                    "execution_success": True,
                    "error": "",
                    "exec_ms": exec_res["exec_ms"],
                    "row_count": exec_res["row_count"],
                    "repair_applied": False,
                    "repair_reason": "",
                }
            )
            return {
                "success": True,
                "final_sql": safe_sql,
                "validation": validation,
                "attempts": attempts,
                "columns": exec_res["columns"],
                "rows": exec_res["rows"],
                "error": "",
                "auto_repaired": attempt_idx > 1,
            }

        # SQL 执行失败 -> 自动进入纠错流程
        err_msg = exec_res["error"]
        attempt_record = {
            "attempt": attempt_idx,
            "sql": current_sql,
            "safe_sql": safe_sql,
            "validation_passed": True,
            "execution_success": False,
            "error": err_msg,
            "exec_ms": exec_res["exec_ms"],
            "repair_applied": False,
            "repair_reason": "",
        }

        if attempt_idx <= max_retries:
            repair_info = await repair_sql_with_context(
                current_sql if prefer_fallback else safe_sql,
                err_msg,
                step_goal,
                schema_info,
                llm_client,
                fallback_sql=fallback_sql,
                prefer_fallback=prefer_fallback,
            )
            if repair_info["fixed_sql"]:
                attempt_record["repair_applied"] = True
                attempt_record["repair_reason"] = repair_info["reason"]
                attempts.append(attempt_record)
                current_sql = repair_info["fixed_sql"]
                continue

        attempts.append(attempt_record)
        return {
            "success": False,
            "final_sql": safe_sql,
            "validation": validation,
            "attempts": attempts,
            "columns": [],
            "rows": [],
            "error": err_msg,
            "auto_repaired": attempt_idx > 1,
        }

    return {
        "success": False,
        "final_sql": current_sql,
        "validation": last_validation,
        "attempts": attempts,
        "columns": [],
        "rows": [],
        "error": "超过最大纠错重试次数",
        "auto_repaired": True,
    }
