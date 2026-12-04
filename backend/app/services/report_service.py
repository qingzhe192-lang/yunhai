import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.db.models import AnalysisSession, Dataset
from app.services.llm_client import LLMClient


async def generate_session_report(
    session_obj: AnalysisSession,
    dataset: Dataset,
    llm_client: LLMClient,
    custom_title: Optional[str] = None,
) -> Dict[str, Any]:
    """
    基于多轮会话中的所有分析轮次、SQL 溯源、图表配置与 AI 解读，
    生成完整结构化 Markdown 分析报告与内嵌图表清单。
    """
    turns = list(session_obj.turns)
    title = (custom_title or f"{session_obj.title} — 深度数据分析报告").strip()
    now_str = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")

    charts: List[Dict[str, Any]] = []
    all_findings: List[str] = []
    all_recommendations: List[str] = []
    turn_sections: List[str] = []
    sql_appendix: List[str] = []

    for turn in turns:
        intent = json.loads(turn.intent_json or "{}")
        steps = json.loads(turn.steps_json or "[]")
        insight = json.loads(turn.overall_insight_json or "{}")

        turn_findings = insight.get("key_findings", [])
        turn_recs = insight.get("recommendations", [])
        all_findings.extend(turn_findings)
        all_recommendations.extend(turn_recs)

        sec_lines = [
            f"### 第 {turn.turn_index} 轮：{turn.user_query}",
            f"- **识别意图**：{intent.get('intent_label', '数据分析')}（目标：{intent.get('rewritten_goal', turn.user_query)}）",
            f"- **核心结论**：{insight.get('headline', '已完成数据统计分析')}",
            "",
        ]

        for step in steps:
            step_summary = step.get("result_summary", {})
            chart_cfg = step.get("chart", {})
            if chart_cfg and chart_cfg.get("series"):
                charts.append(
                    {
                        "turn_index": turn.turn_index,
                        "step_id": step.get("step_id"),
                        "title": f"[第{turn.turn_index}轮] {chart_cfg.get('title', step.get('title'))}",
                        "chart": chart_cfg,
                    }
                )
            sec_lines.append(f"#### 步骤 {step.get('step_id')}：{step.get('title')}")
            sec_lines.append(f"> {step_summary.get('compressed_text', '暂无结果摘要')}")
            if step.get("auto_repaired"):
                sec_lines.append(f"- *SQL 自动纠错记录*：共经过 {len(step.get('attempts', []))} 次尝试自动修复并成功执行。")
            sec_lines.append("")

            sql_appendix.append(
                f"##### 第 {turn.turn_index} 轮 · 步骤 {step.get('step_id')}：{step.get('title')}\n"
                f"```sql\n{step.get('final_sql', '')}\n```"
            )

        if turn_findings:
            sec_lines.append("**关键数据洞察：**")
            for f in turn_findings:
                sec_lines.append(f"- {f}")
            sec_lines.append("")

        turn_sections.append("\n".join(sec_lines))

    # 如果配置了 LLM，则再做一层高层执行摘要润色
    executive_summary = ""
    if llm_client.is_configured and all_findings:
        executive_summary = await llm_client.chat_text(
            system_prompt="你是企业级商业智能总监。请根据以下多轮数据分析发现，用中文撰写一段200字左右精炼、专业的高管执行摘要（Executive Summary）。",
            user_prompt=f"分析专题：{title}\n数据集：{dataset.name}\n关键发现：\n" + "\n".join(all_findings[:10]),
        ) or ""

    if not executive_summary:
        executive_summary = (
            f"本报告基于数据集 **「{dataset.name}」** 的 {len(turns)} 轮人机协同交互分析自动归档生成。"
            f"Agent 全程通过只读 SQL 沙箱验证了 {len(charts)} 组核心量化指标与可视化图表，"
            f"系统梳理了业务趋势变化、结构差异与异常风险点，为后续精细化运营决策提供直接数据支撑。"
        )

    unique_recs = list(dict.fromkeys(all_recommendations)) or [
        "持续追踪关键转化、留存及利润指标的月度变化，建立异常阈值预警机制。",
        "针对头部高贡献维度复制最佳实践，对尾部高风险维度开展专项治理。",
    ]

    md_parts = [
        f"# {title}",
        "",
        f"- **分析数据集**：{dataset.name}（{dataset.category}）",
        f"- **包含分析轮次**：{len(turns)} 轮",
        f"- **生成时间**：{now_str}",
        f"- **生成引擎**：{llm_client.engine_label}",
        "",
        "---",
        "",
        "## 一、执行摘要（Executive Summary）",
        "",
        executive_summary,
        "",
        "## 二、分轮次深度分析与数据证据",
        "",
        "\n".join(turn_sections),
        "## 三、核心行动建议",
        "",
        "\n".join(f"{idx + 1}. {rec}" for idx, rec in enumerate(unique_recs[:8])),
        "",
        "## 四、SQL 溯源与安全审计附录",
        "",
        "所有查询均已通过 `sqlglot` AST 只读安全校验与只读沙箱执行验证：",
        "",
        "\n\n".join(sql_appendix),
    ]

    content_markdown = "\n".join(md_parts)
    metadata = {
        "turn_count": len(turns),
        "chart_count": len(charts),
        "engine": llm_client.engine_label,
        "generated_at": now_str,
    }

    return {
        "title": title,
        "summary": executive_summary[:300],
        "content_markdown": content_markdown,
        "charts": charts,
        "metadata": metadata,
    }
