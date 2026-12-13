import json
import re
import statistics
from collections import Counter
from typing import Any, Dict, List

TIME_COL_PATTERNS = re.compile(
    r"(^|_)(date|month|year|quarter|week|day|time|hour)(_|$)|(日期|月份|年份|季度|时间|周期)",
    re.IGNORECASE,
)
DATE_VAL_PATTERN = re.compile(r"^\d{4}[-/]\d{1,2}([-/]\d{1,2})?(\s+\d{2}:\d{2}(:\d{2})?)?$")

DISCRETE_CATEGORY_PATTERNS = re.compile(
    r"(score|star|rating|level|tier|grade|items_per_order|quintile|decile|bucket|bin|评分|星级|等级|档位|分位|分桶)",
    re.IGNORECASE,
)

RANK_COL_PATTERNS = re.compile(r"(^|_)(rank|rn|row_num|rownum|idx)(_|$)|(排名|名次|序号)", re.IGNORECASE)

NON_ADDITIVE_PATTERNS = re.compile(
    r"(rate|pct|percent|ratio|yoy|mom|qoq|share|margin|roi|avg|mean|aov|asp|arpu|score|rating|price|unit_price|rank|"
    r"占比|比重|比例|增长率|增速|环比|同比|率|均值|平均|中位数|客单价|单价|评分|毛利率|排名|名次|得分|median)",
    re.IGNORECASE,
)


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def is_rank_column(col_name: str) -> bool:
    return bool(RANK_COL_PATTERNS.search(col_name or ""))


def is_non_additive_column(col_name: str) -> bool:
    return bool(NON_ADDITIVE_PATTERNS.search(col_name or ""))


def infer_column_type(col_name: str, values: List[Any]) -> str:
    non_null = [v for v in values if v is not None and v != ""]
    if not non_null:
        return "category"

    cname_lower = (col_name or "").lower()

    if re.search(r"(?:^id$|_id$|编号$|订单号$|[一-龥]id$)", cname_lower):
        return "category"

    if all(_is_number(v) for v in non_null):
        nums = [float(v) for v in non_null]
        all_int = all(float(n).is_integer() for n in nums)

        # 1. 识别整数型时间/周期列（如 year=2018, month=1..12, quarter=1..4, week=1..53, day=1..31）
        if all_int and TIME_COL_PATTERNS.search(col_name):
            mn, mx = min(nums), max(nums)
            if (1900 <= mn and mx <= 2100) or (
                any(k in cname_lower for k in ("month", "月")) and 1 <= mn and mx <= 12
            ) or (
                any(k in cname_lower for k in ("quarter", "季")) and 1 <= mn and mx <= 4
            ) or (
                any(k in cname_lower for k in ("week", "周")) and 0 <= mn and mx <= 53
            ) or (
                any(k in cname_lower for k in ("day", "日")) and 1 <= mn and mx <= 31
            ) or (
                any(k in cname_lower for k in ("hour", "时")) and 0 <= mn and mx <= 23
            ):
                return "datetime"

        # 2. 识别离散小整数枚举维度（如 1~5 评分、每单件数档位），避免误画散点图
        distinct_vals = set(nums)
        if (
            all_int
            and len(distinct_vals) <= 12
            and len(non_null) <= 20
            and DISCRETE_CATEGORY_PATTERNS.search(col_name)
            and min(nums) >= 0
            and max(nums) <= 50
        ):
            return "category"

        return "numeric"

    if TIME_COL_PATTERNS.search(col_name) or all(
        isinstance(v, str) and DATE_VAL_PATTERN.match(v.strip()) for v in non_null[:10]
    ):
        return "datetime"

    return "category"


def compress_query_result(
    columns: List[str],
    rows: List[Dict[str, Any]],
    max_sample_rows: int = 20,
) -> Dict[str, Any]:
    """
    查询结果摘要压缩器：
    - 准确识别时间周期列、离散分类列与数值指标列
    - 区分可加列与非可加列（排名/增长率/占比/评分/均值等严禁计算 SUM）
    - 小结果集（<=20行）全量保留样本给 LLM，避免截断遗漏排名项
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
    label_cols = []

    for col in columns:
        vals = [r.get(col) for r in rows]
        ctype = infer_column_type(col, vals)
        non_null = [v for v in vals if v is not None and v != ""]
        null_rate = round((row_count - len(non_null)) / row_count * 100, 1)
        additive = (ctype == "numeric") and (not is_non_additive_column(col))

        profile: Dict[str, Any] = {
            "name": col,
            "semantic_type": ctype,
            "is_additive": additive,
            "is_rank": is_rank_column(col),
            "null_rate": null_rate,
            "distinct_count": len(set(str(v) for v in non_null)),
        }

        if ctype in ("datetime", "category") and non_null:
            label_cols.append(col)

        if ctype == "numeric" and non_null:
            nums = [float(v) for v in non_null]
            stats_dict: Dict[str, Any] = {
                "avg": round(sum(nums) / len(nums), 2),
                "min": round(min(nums), 2),
                "max": round(max(nums), 2),
                "median": round(statistics.median(nums), 2),
            }
            if additive:
                stats_dict["sum"] = round(sum(nums), 2)
            profile.update(stats_dict)
        elif non_null:
            top_items = Counter(str(v) for v in non_null).most_common(5)
            profile["top_values"] = [{"value": k, "count": v} for k, v in top_items]

        col_profiles.append(profile)

    def row_label(row):
        if not label_cols:
            return f"第{rows.index(row) + 1}行"
        return " / ".join(str(row[col]) if row.get(col) is not None else "未匹配" for col in label_cols)

    # 提取关键数值列的高光极值（跳过排名/序号列，非可加列不附带 sum）
    numeric_highlights: List[Dict[str, Any]] = []
    for p in col_profiles:
        if p["semantic_type"] != "numeric" or p.get("is_rank"):
            continue
        col = p["name"]
        valid_rows = [r for r in rows if _is_number(r.get(col))]
        if not valid_rows:
            continue
        max_row = max(valid_rows, key=lambda r: float(r[col]))
        min_row = min(valid_rows, key=lambda r: float(r[col]))
        highlight: Dict[str, Any] = {
            "column": col,
            "is_additive": p["is_additive"],
            "avg": p["avg"],
            "max": p["max"],
            "max_label": row_label(max_row),
            "min": p["min"],
            "min_label": row_label(min_row),
        }
        if p["is_additive"]:
            highlight["sum"] = p["sum"]
        numeric_highlights.append(highlight)

    # 采样压缩：<=20行全量保留，大表取前14 + 后6
    if row_count <= max_sample_rows:
        sample_rows = rows
    else:
        head_n = max(max_sample_rows - 6, 1)
        sample_rows = rows[:head_n] + rows[-6:]

    # 生成紧凑自然语言摘要供下游 LLM 使用（非可加列严禁写“合计”）
    lines = [f"共 {row_count} 行 × {col_count} 列（字段: {', '.join(columns)}）。"]
    for h in numeric_highlights[:6]:
        if h["is_additive"] and "sum" in h:
            lines.append(
                f"- 指标 `{h['column']}`: 行合计 {h['sum']:,.2f}，均值 {h['avg']:,.2f}，"
                f"最高 {h['max']:,.2f}（{h['max_label']}），最低 {h['min']:,.2f}（{h['min_label']}）。"
            )
        else:
            lines.append(
                f"- 比率/非可加指标 `{h['column']}`（不可直接求和）: "
                f"最高 {h['max']:,.2f}（{h['max_label']}），最低 {h['min']:,.2f}（{h['min_label']}），简单行均值 {h['avg']:,.2f}。"
            )
    if row_count > max_sample_rows:
        lines.append(f"已从 {row_count} 行压缩抽取 {len(sample_rows)} 条代表性样本（含首尾区间）。")

    compressed_text = "\n".join(lines)
    original_chars = len(json.dumps(rows, ensure_ascii=False))
    compressed_chars = len(compressed_text) + len(json.dumps(sample_rows, ensure_ascii=False))
    ratio = (
        round(max(0.0, (1 - compressed_chars / max(original_chars, 1)) * 100), 1)
        if row_count > max_sample_rows
        else 0.0
    )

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
