import re
from typing import Any, Dict, List

from app.services.result_compressor import is_rank_column

RATE_OR_SCORE_PATTERN = re.compile(
    r"(rate|pct|percent|ratio|yoy|mom|qoq|share|margin|roi|score|rating|"
    r"占比|比重|比例|增长率|增速|环比|同比|率|评分|毛利率|得分)",
    re.IGNORECASE,
)

ID_DETAIL_PATTERN = re.compile(r"(order_id|customer_id|user_id|seller_id|product_id|sub_id|record_id)", re.IGNORECASE)


def _is_rate_or_score(col_name: str) -> bool:
    return bool(RATE_OR_SCORE_PATTERN.search(col_name or ""))


def _is_monotonic_time_series(values: List[Any]) -> bool:
    if len(values) < 2:
        return True
    try:
        nums = [float(v) for v in values]
        inc = all(nums[i] <= nums[i + 1] for i in range(len(nums) - 1))
        dec = all(nums[i] >= nums[i + 1] for i in range(len(nums) - 1))
        return inc or dec
    except (TypeError, ValueError):
        strs = [str(v) for v in values]
        inc = all(strs[i] <= strs[i + 1] for i in range(len(strs) - 1))
        dec = all(strs[i] >= strs[i + 1] for i in range(len(strs) - 1))
        return inc or dec


def recommend_chart(
    columns: List[str],
    rows: List[Dict[str, Any]],
    summary: Dict[str, Any],
    intent_type: str = "comparison",
    step_title: str = "",
) -> Dict[str, Any]:
    """
    升级版图表推荐引擎：
    - KPI 单行结果不截断为 6 列（支持最多 16 列完整展示）
    - 自动剔除排名/序号列与主键 ID 列
    - 识别无序明细表（含 order_id/customer_id 且时间乱序）默认推荐 table
    - 高基数类目 (>15 项) 图表自动聚焦展示 Top 15，避免条形/柱状图拥挤
    - 优先纳入同比/环比/增长率等目标列，并在量纲悬殊或绝对值+比率并存时自动启用双 Y 轴
    """
    if not rows or not columns:
        return {
            "recommended_type": "table",
            "title": step_title or "查询结果",
            "reason": "当前查询无返回数据或无可视化数值列，采用表格展示。",
            "alternatives": ["table"],
            "x_field": None,
            "y_fields": [],
            "categories": [],
            "series": [],
        }

    profiles = summary.get("column_profiles", [])
    time_cols = [p["name"] for p in profiles if p["semantic_type"] == "datetime"]
    cat_cols = [p["name"] for p in profiles if p["semantic_type"] == "category"]
    num_cols = [p["name"] for p in profiles if p["semantic_type"] == "numeric"]

    # 排除主键 ID 与排名/序号列
    metric_cols = [
        c
        for c in num_cols
        if not c.lower().endswith("_id")
        and c.lower() != "id"
        and not is_rank_column(c)
    ] or [c for c in num_cols if not is_rank_column(c)] or num_cols

    # 情况 1: 单行统计结果 -> KPI 指标卡（解除 6 列硬截断，支持展示全部指标）
    if len(rows) == 1 and (metric_cols or len(columns) > 0):
        kpi_cols = [c for c in columns if not c.lower().endswith("_id") and c.lower() != "id"][:16]
        kpi_items = [{"label": c, "value": rows[0].get(c)} for c in kpi_cols]
        numeric_kpis = [item for item in kpi_items if isinstance(item["value"], (int, float))]
        return {
            "recommended_type": "kpi",
            "title": step_title or "核心指标概览",
            "reason": f"结果为单行汇总数据，完整展示全部 {len(kpi_items)} 个核心指标卡片。",
            "alternatives": ["kpi", "bar", "table"] if numeric_kpis else ["kpi", "table"],
            "x_field": None,
            "y_fields": [item["label"] for item in numeric_kpis],
            "kpis": kpi_items,
            "categories": [item["label"] for item in numeric_kpis],
            "series": [{"name": "指标值", "data": [item["value"] for item in numeric_kpis]}],
        }

    # 情况 2: 没有数值列 -> 表格
    if not metric_cols:
        return {
            "recommended_type": "table",
            "title": step_title or "数据明细表",
            "reason": "结果集中不包含可度量数值字段，建议直接以数据表格查看。",
            "alternatives": ["table"],
            "x_field": columns[0],
            "y_fields": [],
            "categories": [],
            "series": [],
        }

    # 情况 3: 识别明细行表（如包含 order_id / customer_id 且行数较多、时间无序）-> 默认推荐表格
    has_detail_id = any(ID_DETAIL_PATTERN.search(c) for c in columns)
    if has_detail_id and len(rows) >= 15:
        if not time_cols or not _is_monotonic_time_series([r.get(time_cols[0]) for r in rows]):
            return {
                "recommended_type": "table",
                "title": step_title or "数据明细表",
                "reason": f"结果包含个体明细标识字段（共 {len(rows)} 行），适合以数据表格查看明细记录。",
                "alternatives": ["table"],
                "x_field": columns[0],
                "y_fields": metric_cols[:3],
                "categories": [],
                "series": [],
            }

    # 情况 4: 无分类/时间列但有多个数值列 -> 散点图或柱状图
    if not time_cols and not cat_cols:
        if len(metric_cols) >= 2:
            x_col, y_col = metric_cols[0], metric_cols[1]
            points = [[r.get(x_col), r.get(y_col)] for r in rows[:200]]
            return {
                "recommended_type": "scatter",
                "title": step_title or f"{x_col} 与 {y_col} 相关性分布",
                "reason": f"包含两个连续数值变量 `{x_col}` 与 `{y_col}`，推荐散点图观察分布与相关性。",
                "alternatives": ["scatter", "line", "table"],
                "x_field": x_col,
                "y_fields": [y_col],
                "categories": [str(i + 1) for i in range(len(points))],
                "series": [{"name": f"{x_col} vs {y_col}", "data": points}],
            }
        return {
            "recommended_type": "bar",
            "title": step_title or f"{metric_cols[0]} 分布",
            "reason": "包含单数值列，采用柱状图展示数值分布。",
            "alternatives": ["bar", "line", "table"],
            "x_field": "序号",
            "y_fields": [metric_cols[0]],
            "categories": [f"#{i + 1}" for i in range(len(rows[:30]))],
            "series": [{"name": metric_cols[0], "data": [r.get(metric_cols[0]) for r in rows[:30]]}],
        }

    # 判断是否高基数非时间分类图，超过 15 项时图表聚焦前 15 项（表格仍保留全量）
    is_time_x = bool(time_cols) and _is_monotonic_time_series([r.get(time_cols[0]) for r in rows])
    display_rows = rows
    truncated_note = ""
    if not is_time_x and len(rows) > 15:
        display_rows = rows[:15]
        truncated_note = f"（共 {len(rows)} 项，图表聚焦展示前 15 项，完整明细请切至结果表格）"

    # 构造 X 轴标签
    if is_time_x:
        x_field = time_cols[0]
        if cat_cols and len(set(str(r.get(x_field)) for r in display_rows)) < len(display_rows):
            categories = [f"{r.get(x_field)} · {r.get(cat_cols[0])}" for r in display_rows]
        else:
            categories = [str(r.get(x_field)) for r in display_rows]
    else:
        x_field = cat_cols[0] if cat_cols else time_cols[0]
        if len(cat_cols) >= 2 and len(set(str(r.get(x_field)) for r in display_rows)) < len(display_rows):
            categories = [f"{r.get(cat_cols[0])} / {r.get(cat_cols[1])}" for r in display_rows]
        else:
            categories = [str(r.get(x_field)) for r in display_rows]

    # 智能选列：优先确保同比/环比/增长率/占比列被选入，并最多选 3 个主指标
    rate_metrics = [m for m in metric_cols if _is_rate_or_score(m)]
    abs_metrics = [m for m in metric_cols if not _is_rate_or_score(m)]

    title_wants_rate = bool(
        re.search(r"(同比|环比|增长率|yoy|mom|占比|比例|差评率|延迟率|留存率|复购率|评分|roi)", step_title or "", re.IGNORECASE)
    )

    if rate_metrics and abs_metrics:
        if title_wants_rate:
            selected_metrics = abs_metrics[:2] + rate_metrics[:1]
        else:
            selected_metrics = abs_metrics[:2] + rate_metrics[:1]
    elif rate_metrics:
        selected_metrics = rate_metrics[:3]
    else:
        selected_metrics = abs_metrics[:3]

    # 检测是否需要双 Y 轴：存在绝对值+比率/评分，或各列最大量纲相差 >= 15 倍
    def _col_max_abs(col_name: str) -> float:
        vals = [abs(float(r.get(col_name) or 0)) for r in display_rows]
        return max(vals) if vals else 0.0

    dual_axis = False
    y_axis_names: List[str] = []
    series: List[Dict[str, Any]] = []

    if len(selected_metrics) >= 2:
        has_both_types = any(_is_rate_or_score(m) for m in selected_metrics) and any(
            not _is_rate_or_score(m) for m in selected_metrics
        )
        max_scales = [_col_max_abs(m) for m in selected_metrics]
        positive_scales = [s for s in max_scales if s > 0]
        scale_gap = (max(positive_scales) / min(positive_scales)) if len(positive_scales) >= 2 else 1.0

        if has_both_types or scale_gap >= 15.0:
            dual_axis = True
            # 绝对值/大刻度放左轴(0)，比率/小刻度放右轴(1)
            right_cols = [m for m in selected_metrics if _is_rate_or_score(m)]
            if not right_cols:
                threshold = max(positive_scales) / 10.0
                right_cols = [m for m in selected_metrics if _col_max_abs(m) <= threshold]
            left_cols = [m for m in selected_metrics if m not in right_cols]
            if not left_cols:
                left_cols = [selected_metrics[0]]
                right_cols = selected_metrics[1:]

            y_axis_names = [left_cols[0], right_cols[0]]
            for m in selected_metrics:
                is_right = m in right_cols
                series.append(
                    {
                        "name": m,
                        "data": [round(float(r.get(m)), 2) if r.get(m) is not None else None for r in display_rows],
                        "yAxisIndex": 1 if is_right else 0,
                        "seriesType": "line" if is_right else "bar",
                    }
                )

    if not series:
        for m in selected_metrics:
            series.append(
                {
                    "name": m,
                    "data": [round(float(r.get(m)), 2) if r.get(m) is not None else None for r in display_rows],
                }
            )

    # 决策规则选择最佳图表类型
    row_n = len(display_rows)
    max_label_len = max((len(c) for c in categories), default=0)

    if dual_axis:
        chart_type = "line" if (is_time_x and len(selected_metrics) == 2 and not any(s.get("seriesType") == "bar" for s in series)) else "bar"
        reason = (
            f"检测到多指标量纲差异较大（左轴 `{y_axis_names[0]}` + 右轴 `{y_axis_names[1]}`），"
            f"已自动启用双 Y 轴组合图，防止增长率/比率/评分被压扁{truncated_note}。"
        )
        alternatives = ["bar", "line", "horizontal_bar", "table"]
    elif is_time_x and (intent_type == "trend" or row_n >= 4):
        chart_type = "area" if len(selected_metrics) == 1 and row_n >= 6 else "line"
        reason = f"检测到时间序列维度 `{x_field}`（{row_n} 个时间点），最适合用{'面积折线图' if chart_type == 'area' else '折线图'}展现趋势演变。"
        alternatives = ["line", "area", "bar", "table"]
    elif intent_type in ("composition", "proportion") and len(selected_metrics) == 1 and 2 <= row_n <= 8:
        chart_type = "pie"
        reason = f"属于构成占比分析，且 `{x_field}` 包含 {row_n} 个分类，适合环形饼图直观呈现份额结构。"
        alternatives = ["pie", "bar", "horizontal_bar", "table"]
    elif intent_type == "ranking" or (max_label_len >= 8 and row_n <= 15):
        chart_type = "horizontal_bar"
        reason = f"属于排行对比或类别名称较长（{row_n} 项），水平条形图更利于清晰阅读排名差异{truncated_note}。"
        alternatives = ["horizontal_bar", "bar", "pie" if len(selected_metrics) == 1 and row_n <= 10 else "line", "table"]
    else:
        chart_type = "bar"
        reason = f"按 `{x_field}` 对比 {len(selected_metrics)} 个核心指标（共 {row_n} 项），柱状图最清晰直观{truncated_note}。"
        alternatives = ["bar", "horizontal_bar", "line", "pie" if len(selected_metrics) == 1 and row_n <= 10 else "area", "table"]

    return {
        "recommended_type": chart_type,
        "title": step_title or f"按 {x_field} 分析 {', '.join(selected_metrics)}",
        "reason": reason,
        "alternatives": list(dict.fromkeys(alternatives)),
        "x_field": x_field,
        "y_fields": selected_metrics,
        "dual_axis": dual_axis,
        "y_axis_names": y_axis_names,
        "categories": categories,
        "series": series,
    }
