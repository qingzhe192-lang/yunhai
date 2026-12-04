from typing import Any, Dict, List


def recommend_chart(
    columns: List[str],
    rows: List[Dict[str, Any]],
    summary: Dict[str, Any],
    intent_type: str = "comparison",
    step_title: str = "",
) -> Dict[str, Any]:
    """
    结合数据特征（时间列/分类列/数值列、基数、行数）与分析意图，推荐最优图表类型并输出 ECharts 结构化配置。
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

    # 排除像 id 这类无汇总意义的数值列作为主指标
    metric_cols = [c for c in num_cols if not c.lower().endswith("_id") and c.lower() != "id"] or num_cols

    # 情况 1: 单行统计结果 -> KPI 卡片
    if len(rows) == 1 and metric_cols:
        kpi_items = [{"label": c, "value": rows[0].get(c)} for c in metric_cols[:6]]
        return {
            "recommended_type": "kpi",
            "title": step_title or "核心指标概览",
            "reason": f"结果为单行汇总数据，包含 {len(kpi_items)} 个核心指标，最适合用 KPI 指标卡直观展示。",
            "alternatives": ["kpi", "bar", "table"],
            "x_field": None,
            "y_fields": metric_cols[:6],
            "kpis": kpi_items,
            "categories": [item["label"] for item in kpi_items],
            "series": [{"name": "指标值", "data": [item["value"] for item in kpi_items]}],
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

    # 情况 3: 无分类/时间列但有多个数值列 -> 散点图或柱状图
    if not time_cols and not cat_cols:
        if len(metric_cols) >= 2:
            x_col, y_col = metric_cols[0], metric_cols[1]
            points = [[r.get(x_col), r.get(y_col)] for r in rows[:200]]
            return {
                "recommended_type": "scatter",
                "title": step_title or f"{x_col} 与 {y_col} 相关性分布",
                "reason": f"包含两个数值变量 `{x_col}` 与 `{y_col}`，推荐散点图观察分布与相关性。",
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

    # 构造 X 轴与多维度拼接标签（如果存在 2 个分类列，拼合展示避免覆盖）
    if time_cols:
        x_field = time_cols[0]
        if cat_cols and len(set(str(r.get(x_field)) for r in rows)) < len(rows):
            categories = [f"{r.get(x_field)} · {r.get(cat_cols[0])}" for r in rows]
        else:
            categories = [str(r.get(x_field)) for r in rows]
    else:
        x_field = cat_cols[0]
        if len(cat_cols) >= 2 and len(set(str(r.get(x_field)) for r in rows)) < len(rows):
            categories = [f"{r.get(cat_cols[0])} / {r.get(cat_cols[1])}" for r in rows]
        else:
            categories = [str(r.get(x_field)) for r in rows]

    # 限制展示指标数量（最多前3个主指标避免图表拥挤）
    selected_metrics = metric_cols[:3]
    series = [
        {
            "name": m,
            "data": [round(float(r.get(m) or 0), 2) for r in rows],
        }
        for m in selected_metrics
    ]

    # 决策规则选择最佳图表类型
    row_n = len(rows)
    max_label_len = max((len(c) for c in categories), default=0)

    if time_cols and (intent_type == "trend" or row_n >= 4):
        chart_type = "area" if len(selected_metrics) == 1 and row_n >= 6 else "line"
        reason = f"检测到时间序列维度 `{x_field}`（{row_n} 个时间点），最适合用{'面积折线图' if chart_type == 'area' else '折线图'}展现趋势演变。"
        alternatives = ["line", "area", "bar", "table"]
    elif intent_type in ("composition", "proportion") and len(selected_metrics) == 1 and 2 <= row_n <= 8:
        chart_type = "pie"
        reason = f"属于构成占比分析，且 `{x_field}` 包含 {row_n} 个分类，适合环形饼图直观呈现份额结构。"
        alternatives = ["pie", "bar", "horizontal_bar", "table"]
    elif intent_type == "ranking" or (max_label_len >= 8 and row_n <= 15):
        chart_type = "horizontal_bar"
        reason = f"属于排行对比或类别名称较长（{row_n} 项），水平条形图更利于清晰阅读排名差异。"
        alternatives = ["horizontal_bar", "bar", "pie", "table"]
    elif intent_type == "correlation" and len(selected_metrics) >= 2:
        chart_type = "bar"
        reason = f"同时对比 {len(selected_metrics)} 个关键指标在各 `{x_field}` 上的表现，推荐分组柱状图。"
        alternatives = ["bar", "line", "horizontal_bar", "table"]
    else:
        chart_type = "bar"
        reason = f"按 `{x_field}` 对比 {len(selected_metrics)} 个核心指标（共 {row_n} 项），柱状图最清晰直观。"
        alternatives = ["bar", "horizontal_bar", "line", "pie" if row_n <= 10 else "area", "table"]

    return {
        "recommended_type": chart_type,
        "title": step_title or f"按 {x_field} 分析 {', '.join(selected_metrics)}",
        "reason": reason,
        "alternatives": list(dict.fromkeys(alternatives)),
        "x_field": x_field,
        "y_fields": selected_metrics,
        "categories": categories,
        "series": series,
    }
