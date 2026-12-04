import json
import re
import statistics
from collections import Counter
from typing import Any, Dict, List

TIME_COL_PATTERNS = re.compile(r"(date|month|year|day|time|quarter|week|日期|月份|时间)", re.IGNORECASE)
DATE_VAL_PATTERN = re.compile(r"^\d{4}[-/]\d{2}([-/]\d{2})?$")


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def infer_column_type(col_name: str, values: List[Any]) -> str:
    non_null = [v for v in values if v is not None and v != ""]
    if not non_null:
        return "category"
    if all(_is_number(v) for v in non_null):
        if TIME_COL_PATTERNS.search(col_name) and all(1900 <= v <= 2100 for v in non_null):
            return "datetime"
        return "numeric"
    if TIME_COL_PATTERNS.search(col_name) or all(isinstance(v, str) and DATE_VAL_PATTERN.match(v.strip()) for v in non_null[:10]):
        return "datetime"
    return "category"


def compress_query_result(columns: List[str], rows: List[Dict[str, Any]], max_sample_rows: int = 10) -> Dict[str, Any]:
    """
    查询结果摘要压缩器：
    - 统计行列规模与列语义类型
    - 对数值列计算 sum / avg / min / max / median 以及极值对应的主维度标签
    - 对分类/时间列统计基数与 Top 分布
    - 对超长结果集采样（头+尾）并计算压缩率，供 LLM 解读与前端展示
    """
    row_count = len(rows)
    col_count = len(columns)

    if row_count == 0:
        return {
            "row_count": 0,
            "col_count": col_count,
            "column_profiles": [],
            "numeric_highlights": [],
            "sample_rows": [],
            "compressed_text": "查询返回 0 条记录，未匹配到符合条件的数据。",
            "original_chars": 0,
            "compressed_chars": 24,
            "compression_ratio": 0.0,
        }

    col_profiles: List[Dict[str, Any]] = []
    label_col = None

    for col in columns:
        vals = [r.get(col) for r in rows]
        ctype = infer_column_type(col, vals)
        non_null = [v for v in vals if v is not None and v != ""]
        null_rate = round((row_count - len(non_null)) / row_count * 100, 1)

        profile: Dict[str, Any] = {
            "name": col,
            "semantic_type": ctype,
            "null_rate": null_rate,
            "distinct_count": len(set(str(v) for v in non_null)),
        }

        if ctype in ("datetime", "category") and label_col is None:
            label_col = col

        if ctype == "numeric" and non_null:
            nums = [float(v) for v in non_null]
            profile.update(
                {
                    "sum": round(sum(nums), 2),
                    "avg": round(sum(nums) / len(nums), 2),
                    "min": round(min(nums), 2),
                    "max": round(max(nums), 2),
                    "median": round(statistics.median(nums), 2),
                }
            )
        elif non_null:
            top_items = Counter(str(v) for v in non_null).most_common(5)
            profile["top_values"] = [{"value": k, "count": v} for k, v in top_items]

        col_profiles.append(profile)

    # 提取关键数值列的高光极值
    numeric_highlights: List[Dict[str, Any]] = []
    for p in col_profiles:
        if p["semantic_type"] != "numeric":
            continue
        col = p["name"]
        valid_rows = [r for r in rows if _is_number(r.get(col))]
        if not valid_rows:
            continue
        max_row = max(valid_rows, key=lambda r: float(r[col]))
        min_row = min(valid_rows, key=lambda r: float(r[col]))
        numeric_highlights.append(
            {
                "column": col,
                "sum": p["sum"],
                "avg": p["avg"],
                "max": p["max"],
                "max_label": str(max_row.get(label_col)) if label_col else f"第{rows.index(max_row)+1}行",
                "min": p["min"],
                "min_label": str(min_row.get(label_col)) if label_col else f"第{rows.index(min_row)+1}行",
            }
        )

    # 采样压缩：小表全留，大表取前6 + 后4
    if row_count <= max_sample_rows:
        sample_rows = rows
    else:
        head_n = max_sample_rows - 4
        sample_rows = rows[:head_n] + rows[-4:]

    # 生成紧凑自然语言摘要供下游 LLM 使用
    lines = [f"共 {row_count} 行 × {col_count} 列（字段: {', '.join(columns)}）。"]
    for h in numeric_highlights[:5]:
        lines.append(
            f"- 指标 `{h['column']}`: 合计 {h['sum']:,.2f}，均值 {h['avg']:,.2f}，"
            f"最高 {h['max']:,.2f}（{h['max_label']}），最低 {h['min']:,.2f}（{h['min_label']}）。"
        )
    if row_count > max_sample_rows:
        lines.append(f"已从 {row_count} 行压缩抽取 {len(sample_rows)} 条代表性样本（含首尾区间）。")

    compressed_text = "\n".join(lines)
    original_chars = len(json.dumps(rows, ensure_ascii=False))
    compressed_chars = len(compressed_text) + len(json.dumps(sample_rows, ensure_ascii=False))
    ratio = round(max(0.0, (1 - compressed_chars / max(original_chars, 1)) * 100), 1) if row_count > max_sample_rows else 0.0

    return {
        "row_count": row_count,
        "col_count": col_count,
        "column_profiles": col_profiles,
        "numeric_highlights": numeric_highlights,
        "sample_rows": sample_rows,
        "compressed_text": compressed_text,
        "original_chars": original_chars,
        "compressed_chars": compressed_chars,
        "compression_ratio": ratio,
    }
