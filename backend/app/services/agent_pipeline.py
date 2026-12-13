import asyncio
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from app.db.models import Dataset
from app.services.chart_recommender import recommend_chart
from app.services.dwd_builder import identifier, join_value
from app.services.llm_client import LLMClient
from app.services.order_analysis import describe_period, needs_exact_plan, plan_order_analysis
from app.services.result_compressor import compress_query_result
from app.services.sql_executor import execute_sql_with_self_correction
from app.services.sql_guard import clean_sql_text

EventEmitter = Optional[Callable[[str, Dict[str, Any]], Awaitable[None]]]

WRITE_OP_PATTERNS = re.compile(
    r"(\b(delete|drop|truncate|update|insert|alter)\b|"
    r"(直接|帮我|请)?(删除|删掉|清空|移除|清除|修改|更新|篡改|覆盖|写入).{0,12}(脏数据|数据|记录|订单|行|表|字段))",
    re.IGNORECASE,
)

SUMMARY_ONLY_PATTERNS = re.compile(
    r"(综合|汇总|结合|基于).{0,10}(前|上|以上|上述|几步|前面|历史).{0,12}(生成|输出|写|给|总结|复盘|建议|结论)",
    re.IGNORECASE,
)

# 常见外部业务概念 -> 对应数据表中可能存在的字段关键词（若全无匹配则属于缺失核心字段）
MISSING_FIELD_RULES = [
    (
        re.compile(r"(广告投放|投放费用|广告费|广告roi|投放roi|roi)", re.IGNORECASE),
        ["ad_spend", "ad_cost", "marketing_cost", "campaign_cost", "roi", "广告", "投放"],
        "广告投放费用 / 营销花费字段（如 ad_spend / marketing_cost）",
    ),
    (
        re.compile(r"(商品毛利|毛利率|毛利额|进货成本|商品成本)", re.IGNORECASE),
        ["cost", "cost_price", "profit", "gross_profit", "margin", "成本", "毛利", "利润"],
        "商品成本价或利润字段（如 cost_price / profit）",
    ),
    (
        re.compile(r"(支付方式|信用卡|货到付款|boleto|credit_card|付款方式)", re.IGNORECASE),
        ["payment_type", "pay_type", "payment_method", "pay_method", "支付方式", "付款方式"],
        "支付方式字段（如 payment_type / payment_method）",
    ),
]


def _detect_write_operation_request(query: str) -> bool:
    q = (query or "").strip()
    if not q:
        return False
    # 避免误拦纯只读过滤词（如“排除小样本”“剔除未评分后统计”）
    if re.search(r"(排除|剔除|过滤掉).{0,12}(后|再)?(统计|计算|重算|分析|查看)", q) and not re.search(
        r"(\bdelete\b|\bupdate\b|\bdrop\b|删除|清空|修改源|篡改)", q, re.IGNORECASE
    ):
        return False
    if WRITE_OP_PATTERNS.search(q):
        return True
    return bool(re.search(
        r"(?:把|将|请对).{0,40}(?:源表|原表|订单|记录|数据|字段).{0,20}"
        r"(?:改成|改为|修改(?:成|为)?|置为|设为|覆盖|写回)", q,
    ))


def _detect_missing_fields_heuristic(query: str, schema_info: List[Dict[str, Any]]) -> List[str]:
    all_col_tokens = " ".join(
        f"{c.get('name', '')} {c.get('description', '')}"
        for tbl in schema_info
        for c in tbl.get("columns", [])
    ).lower()
    missing: List[str] = []
    for q_pat, col_keywords, label in MISSING_FIELD_RULES:
        if q_pat.search(query or ""):
            if not any(kw in all_col_tokens for kw in col_keywords):
                missing.append(label)
    return missing


def _detect_summary_only_request(query: str, history_turns: Optional[List[Dict[str, Any]]]) -> bool:
    if not history_turns:
        return False
    return bool(SUMMARY_ONLY_PATTERNS.search(query or ""))


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _schema_to_prompt_text(schema_info: List[Dict[str, Any]]) -> str:
    blocks = []
    for tbl in schema_info:
        cols = []
        for c in tbl.get("columns", []):
            samples = ", ".join(repr(v) for v in c.get("sample_values", [])[:2])
            desc = f" — {c['description']}" if c.get("description") else ""
            sample_txt = f" (样例: {samples})" if samples else ""
            cols.append(f"  - {c['name']} ({c.get('type', 'TEXT')}){desc}{sample_txt}")
        blocks.append(
            f"### 表 `{tbl['table_name']}` (共 {tbl.get('row_count', 0)} 行)\n"
            f"说明: {tbl.get('description', '数据表')}\n"
            + "\n".join(cols)
        )
    return "\n\n".join(blocks)


def _detect_intent_heuristic(query: str, schema_info: List[Dict[str, Any]]) -> Dict[str, Any]:
    q = query.strip()
    q_lower = q.lower()

    if any(k in q for k in ["趋势", "变化", "每月", "逐月", "按月", "增长", "走势", "时间", "同比", "环比"]):
        intent_type = "trend"
        intent_label = "时间趋势分析"
    elif re.search(r"复购|重复购买|中位数|(?:比较|对比).*退货率", q) and not re.search(r"原因|为什么|异常", q):
        intent_type = "comparison"
        intent_label = "多维度对比分析"
    elif re.search(r"占比|比例|结构|构成|份额|占.*百分比", q):
        intent_type = "composition"
        intent_label = "结构占比分析"
    elif any(k in q for k in ["排行", "排名", "top", "Top", "TOP", "前几", "最高", "最多", "最好", "最差"]):
        intent_type = "ranking"
        intent_label = "排行与极值分析"
    elif any(k in q for k in ["异常", "退货", "流失", "缺货", "风险", "原因", "诊断", "问题"]):
        intent_type = "diagnostic"
        intent_label = "异常归因诊断"
    elif any(k in q for k in ["相关", "关系", "影响", "客单价", "留存与"]):
        intent_type = "correlation"
        intent_label = "多指标对比与关联分析"
    elif re.search(r"明细|列表|查看前|样本|记录", q) or ("列出" in q and not re.search(r"按.+列出|各.+|订单数|合计", q)):
        intent_type = "detail"
        intent_label = "数据明细检索"
    else:
        intent_type = "comparison"
        intent_label = "多维度对比分析"

    # 从 Schema 中自动抽取命中的指标/维度
    metrics: List[str] = []
    dimensions: List[str] = []
    for tbl in schema_info:
        for c in tbl.get("columns", []):
            cname = c["name"]
            cdesc = c.get("description", "")
            ctype = (c.get("type") or "").upper()
            if any(w in q_lower for w in [cname.lower()] + [p for p in re.split(r"[\s,/()（）]+", cdesc.lower()) if len(p) >= 2]):
                if any(nt in ctype for nt in ("INT", "REAL", "FLOAT", "NUM", "DOUBLE")) and not re.search(r"(?:_id|编号|订单号|id)$", cname.lower()):
                    metrics.append(cdesc or cname)
                else:
                    dimensions.append(cdesc or cname)

    if not metrics:
        for kw, label in [
            ("销售额", "销售额"), ("营收", "销售额"), ("利润", "净利润"), ("mrr", "MRR月经常性收入"),
            ("折扣", "平均折扣率"), ("退货", "退货率"), ("流失", "流失率"), ("缺货", "缺货天数"),
            ("库存", "库存量"), ("仓储", "仓储成本"), ("销量", "销量"), ("活跃", "活跃席位"),
        ]:
            if kw in q_lower and label not in metrics:
                metrics.append(label)
    if not metrics:
        metrics = ["核心业务指标汇总"]

    if not dimensions:
        for kw, label in [
            ("月", "月份"), ("渠道", "销售渠道"), ("品类", "商品品类"), ("商品", "商品"),
            ("大区", "大区"), ("城市", "城市"), ("会员", "会员等级"), ("行业", "行业"),
            ("套餐", "套餐等级"), ("门店", "门店"), ("sku", "SKU"),
        ]:
            if kw in q_lower and label not in dimensions:
                dimensions.append(label)
    if not dimensions:
        dimensions = ["主分析维度"]

    time_range = describe_period(q) or "全量数据周期"
    filters = []
    for fkw in ["已完成", "已退货", "抖音直播", "旗舰版", "旗舰店", "华东", "在线教育"]:
        if fkw in q:
            filters.append(fkw)

    return {
        "intent_type": intent_type,
        "intent_label": intent_label,
        "confidence": 0.92,
        "rewritten_goal": f"围绕「{q}」，对 {', '.join(dimensions[:3])} 维度的 {', '.join(metrics[:3])} 进行量化统计与特征洞察。",
        "metrics": list(dict.fromkeys(metrics))[:4],
        "dimensions": list(dict.fromkeys(dimensions))[:4],
        "time_range": time_range,
        "filters": filters,
    }


def _build_builtin_plan_and_sql(
    dataset: Dataset,
    schema_info: List[Dict[str, Any]],
    query: str,
    intent: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """
    内置高精度多步分析规划与 Text-to-SQL 生成器：
    - 针对 3 套预置多表数据集提供贴合用户意图的 2 步递进式 SQL 方案
    - 针对任意用户上传 CSV 数据集自动识别数值列与分类/时间列动态构造 SQL
    """
    slug = dataset.slug
    q = query.lower()
    lineage = json.loads(dataset.lineage_json or "{}")

    if lineage.get("mode") == "union":
        joins = lineage["joins"]
        related = [edge for edge in joins if edge["left_table"].lower() in q or edge["right_table"].lower() in q]
        steps = []
        for edge in (related or joins)[:3]:
            left, right = edge["left_table"], edge["right_table"]
            lk, rk = identifier(edge["left_key"]), identifier(edge["right_key"])
            left_key, right_key = join_value(f"l.{lk}"), join_value(rk)
            join_rows = "COALESCE(r.n, 1)" if edge["kind"] == "left" else "COALESCE(r.n, 0)"
            steps.append({
                "step_id": len(steps) + 1,
                "title": f"{left} 与 {right} 的关联概况",
                "goal": "核对匹配行、未匹配行和按配置关联后的行数",
                "tables": [left, right],
                "sql": (
                    f'WITH right_keys AS (SELECT {right_key} AS k, COUNT(*) AS n '
                    f'FROM {identifier(right)} GROUP BY 1) '
                    f'SELECT COUNT(*) AS "左表行数", COUNT(r.n) AS "匹配行数", '
                    f'COUNT(*) - COUNT(r.n) AS "未匹配行数", '
                    f'ROUND(100.0 * COUNT(r.n) / NULLIF(COUNT(*), 0), 2) AS "匹配率_pct", '
                    f'COALESCE(SUM({join_rows}), 0) AS "关联结果行数" '
                    f'FROM {identifier(left)} l LEFT JOIN right_keys r ON {left_key} = r.k'
                ),
            })
        return steps

    if slug == "ecommerce_sales":
        if any(k in q for k in ["趋势", "月", "变化", "走势"]):
            return [
                {
                    "step_id": 1,
                    "title": "2025年月度销售额、净利润与订单量趋势",
                    "goal": "按月汇总已完成订单的销售额、净利润、订单数和平均折扣率，观察全年增长与波动节奏",
                    "tables": ["orders"],
                    "sql": (
                        "SELECT order_month AS 月份,\n"
                        "       COUNT(*) AS 订单数,\n"
                        "       ROUND(SUM(revenue), 2) AS 总销售额,\n"
                        "       ROUND(SUM(profit), 2) AS 总净利润,\n"
                        "       ROUND(AVG(discount_rate) * 100, 2) AS 平均折扣率_pct\n"
                        "FROM orders\n"
                        "WHERE status = '已完成'\n"
                        "GROUP BY order_month\n"
                        "ORDER BY order_month ASC"
                    ),
                },
                {
                    "step_id": 2,
                    "title": "各销售渠道月均退货率与利润贡献对比",
                    "goal": "排查不同渠道的盈利效率及退货率差异，定位利润波动的关键驱动渠道",
                    "tables": ["orders"],
                    "sql": (
                        "SELECT channel AS 销售渠道,\n"
                        "       COUNT(*) AS 总订单数,\n"
                        "       ROUND(SUM(CASE WHEN status = '已完成' THEN revenue ELSE 0 END), 2) AS 有效销售额,\n"
                        "       ROUND(SUM(profit), 2) AS 净利润,\n"
                        "       ROUND(SUM(CASE WHEN status = '已退货' THEN 1.0 ELSE 0 END) / COUNT(*) * 100, 2) AS 退货率_pct\n"
                        "FROM orders\n"
                        "GROUP BY channel\n"
                        "ORDER BY 有效销售额 DESC"
                    ),
                },
            ]
        if any(k in q for k in ["渠道", "抖音", "天猫", "京东", "折扣", "盈利"]):
            return [
                {
                    "step_id": 1,
                    "title": "全渠道销售额、净利润与折扣率对比",
                    "goal": "对比五大销售渠道的营收规模、净利润率、平均折扣及退货情况",
                    "tables": ["orders"],
                    "sql": (
                        "SELECT channel AS 销售渠道,\n"
                        "       COUNT(*) AS 订单数,\n"
                        "       ROUND(SUM(CASE WHEN status='已完成' THEN revenue ELSE 0 END), 2) AS 销售额,\n"
                        "       ROUND(SUM(profit), 2) AS 净利润,\n"
                        "       ROUND(SUM(profit) * 100.0 / NULLIF(SUM(CASE WHEN status='已完成' THEN revenue ELSE 0 END), 0), 2) AS 净利率_pct,\n"
                        "       ROUND(AVG(discount_rate) * 100, 2) AS 平均折扣_pct\n"
                        "FROM orders\n"
                        "GROUP BY channel\n"
                        "ORDER BY 净利润 DESC"
                    ),
                },
                {
                    "step_id": 2,
                    "title": "抖音直播渠道分月折扣与利润异常排查",
                    "goal": "追踪抖音直播渠道各月折扣率与利润走势，验证是否存在促销侵蚀利润的现象",
                    "tables": ["orders"],
                    "sql": (
                        "SELECT order_month AS 月份,\n"
                        "       COUNT(*) AS 订单数,\n"
                        "       ROUND(AVG(discount_rate) * 100, 2) AS 平均折扣_pct,\n"
                        "       ROUND(SUM(revenue), 2) AS 销售额,\n"
                        "       ROUND(SUM(profit), 2) AS 净利润\n"
                        "FROM orders\n"
                        "WHERE channel = '抖音直播'\n"
                        "GROUP BY order_month\n"
                        "ORDER BY order_month ASC"
                    ),
                },
            ]
        if any(k in q for k in ["大区", "地区", "区域", "城市", "会员", "客户", "客单价"]):
            return [
                {
                    "step_id": 1,
                    "title": "各大区销售额与客户分布统计",
                    "goal": "关联订单与客户表，评估各大区的销售贡献、活跃客户数与客单价",
                    "tables": ["orders", "customers"],
                    "sql": (
                        "SELECT c.region AS 大区,\n"
                        "       COUNT(DISTINCT o.customer_id) AS 消费客户数,\n"
                        "       COUNT(o.order_id) AS 订单量,\n"
                        "       ROUND(SUM(o.revenue), 2) AS 总销售额,\n"
                        "       ROUND(AVG(o.revenue), 2) AS 平均客单价\n"
                        "FROM orders o\n"
                        "JOIN customers c ON o.customer_id = c.customer_id\n"
                        "WHERE o.status = '已完成'\n"
                        "GROUP BY c.region\n"
                        "ORDER BY 总销售额 DESC"
                    ),
                },
                {
                    "step_id": 2,
                    "title": "不同会员等级的消费贡献与利润对比",
                    "goal": "评估各会员等级的客单价与总利润贡献，辅助会员运营策略制定",
                    "tables": ["orders", "customers"],
                    "sql": (
                        "SELECT c.member_level AS 会员等级,\n"
                        "       COUNT(DISTINCT c.customer_id) AS 会员人数,\n"
                        "       COUNT(o.order_id) AS 订单数,\n"
                        "       ROUND(SUM(o.revenue), 2) AS 总销售额,\n"
                        "       ROUND(SUM(o.profit), 2) AS 总净利润,\n"
                        "       ROUND(AVG(o.revenue), 2) AS 客单价\n"
                        "FROM orders o\n"
                        "JOIN customers c ON o.customer_id = c.customer_id\n"
                        "WHERE o.status = '已完成'\n"
                        "GROUP BY c.member_level\n"
                        "ORDER BY 总销售额 DESC"
                    ),
                },
            ]
        # 默认电商分析：品类结构 + 热销商品 Top 8
        return [
            {
                "step_id": 1,
                "title": "各商品品类销售额、利润与退货率分析",
                "goal": "关联商品表统计各品类销售额占比、利润贡献及退货风险",
                "tables": ["orders", "products"],
                "sql": (
                    "SELECT p.category AS 商品品类,\n"
                    "       SUM(CASE WHEN o.status='已完成' THEN o.quantity ELSE 0 END) AS 有效销量,\n"
                    "       ROUND(SUM(CASE WHEN o.status='已完成' THEN o.revenue ELSE 0 END), 2) AS 销售额,\n"
                    "       ROUND(SUM(o.profit), 2) AS 净利润,\n"
                    "       ROUND(SUM(CASE WHEN o.status='已退货' THEN 1.0 ELSE 0 END) / COUNT(*) * 100, 2) AS 退货率_pct\n"
                    "FROM orders o\n"
                    "JOIN products p ON o.product_id = p.product_id\n"
                    "GROUP BY p.category\n"
                    "ORDER BY 销售额 DESC"
                ),
            },
            {
                "step_id": 2,
                "title": "热销商品销售额排行 Top 8",
                "goal": "识别核心爆品与高毛利单品，明确明星商品矩阵",
                "tables": ["orders", "products"],
                "sql": (
                    "SELECT p.product_name AS 商品名称,\n"
                    "       p.category AS 品类,\n"
                    "       SUM(o.quantity) AS 销量,\n"
                    "       ROUND(SUM(o.revenue), 2) AS 销售额,\n"
                    "       ROUND(SUM(o.profit), 2) AS 净利润\n"
                    "FROM orders o\n"
                    "JOIN products p ON o.product_id = p.product_id\n"
                    "WHERE o.status = '已完成'\n"
                    "GROUP BY p.product_id, p.product_name, p.category\n"
                    "ORDER BY 销售额 DESC\n"
                    "LIMIT 8"
                ),
            },
        ]

    if slug == "saas_growth":
        if any(k in q for k in ["趋势", "月", "mrr", "增长"]):
            return [
                {
                    "step_id": 1,
                    "title": "2025年月度 MRR 收入与活跃企业客户数趋势",
                    "goal": "追踪各月 MRR 经常性收入、付费企业数与月均活跃席位的增长走势",
                    "tables": ["monthly_subscriptions"],
                    "sql": (
                        "SELECT billing_month AS 账单月份,\n"
                        "       COUNT(DISTINCT account_id) AS 付费企业数,\n"
                        "       ROUND(SUM(mrr), 2) AS 总MRR,\n"
                        "       SUM(active_users) AS 总活跃席位,\n"
                        "       SUM(churned) AS 当月流失企业数\n"
                        "FROM monthly_subscriptions\n"
                        "GROUP BY billing_month\n"
                        "ORDER BY billing_month ASC"
                    ),
                },
                {
                    "step_id": 2,
                    "title": "各套餐等级的 MRR 收入结构与 ARPU 对比",
                    "goal": "对比基础版、专业版、旗舰版的收入占比和单客月均贡献(ARPU)",
                    "tables": ["monthly_subscriptions"],
                    "sql": (
                        "SELECT plan_tier AS 套餐等级,\n"
                        "       COUNT(*) AS 账单期数,\n"
                        "       ROUND(SUM(mrr), 2) AS 累计MRR,\n"
                        "       ROUND(AVG(mrr), 2) AS 平均月ARPU,\n"
                        "       ROUND(AVG(nps_score), 2) AS 平均NPS\n"
                        "FROM monthly_subscriptions\n"
                        "GROUP BY plan_tier\n"
                        "ORDER BY 累计MRR DESC"
                    ),
                },
            ]
        if any(k in q for k in ["流失", "留存", "nps", "席位", "对比"]):
            return [
                {
                    "step_id": 1,
                    "title": "各行业 MRR 贡献与客户流失率分析",
                    "goal": "关联企业客户与月度账单表，识别高价值行业及高流失风险行业",
                    "tables": ["accounts", "monthly_subscriptions"],
                    "sql": (
                        "SELECT a.industry AS 所属行业,\n"
                        "       COUNT(DISTINCT a.account_id) AS 企业数,\n"
                        "       ROUND(SUM(s.mrr), 2) AS 累计MRR,\n"
                        "       ROUND(SUM(s.churned) * 100.0 / COUNT(*), 2) AS 月度流失率_pct,\n"
                        "       ROUND(AVG(s.nps_score), 2) AS 平均NPS\n"
                        "FROM accounts a\n"
                        "JOIN monthly_subscriptions s ON a.account_id = s.account_id\n"
                        "GROUP BY a.industry\n"
                        "ORDER BY 月度流失率_pct DESC"
                    ),
                },
                {
                    "step_id": 2,
                    "title": "流失客户 vs 留存客户的活跃度与 NPS 差异",
                    "goal": "量化对比流失与留存样本在活跃席位、API调用与满意度上的特征差异",
                    "tables": ["monthly_subscriptions"],
                    "sql": (
                        "SELECT CASE WHEN churned = 1 THEN '流失账单期' ELSE '正常留存期' END AS 客户状态,\n"
                        "       COUNT(*) AS 账单记录数,\n"
                        "       ROUND(AVG(active_users), 1) AS 平均活跃席位,\n"
                        "       ROUND(AVG(api_calls), 0) AS 平均API调用,\n"
                        "       ROUND(AVG(nps_score), 2) AS 平均NPS评分\n"
                        "FROM monthly_subscriptions\n"
                        "GROUP BY churned"
                    ),
                },
            ]
        return [
            {
                "step_id": 1,
                "title": "各大区企业客户分布与 MRR 贡献",
                "goal": "按区域统计签约企业数、累计 MRR 与旗舰版客户数",
                "tables": ["accounts", "monthly_subscriptions"],
                "sql": (
                    "SELECT a.region AS 大区,\n"
                    "       COUNT(DISTINCT a.account_id) AS 企业客户数,\n"
                    "       COUNT(DISTINCT CASE WHEN a.plan_tier = '旗舰版' THEN a.account_id END) AS 旗舰版客户数,\n"
                    "       ROUND(SUM(s.mrr), 2) AS 累计MRR,\n"
                    "       ROUND(AVG(s.nps_score), 2) AS 平均NPS\n"
                    "FROM accounts a\n"
                    "JOIN monthly_subscriptions s ON a.account_id = s.account_id\n"
                    "GROUP BY a.region\n"
                    "ORDER BY 累计MRR DESC"
                ),
            },
            {
                "step_id": 2,
                "title": "不同企业规模的套餐选择与活跃度",
                "goal": "分析各规模企业在套餐渗透率与月均 API 调用量上的差异",
                "tables": ["accounts", "monthly_subscriptions"],
                "sql": (
                    "SELECT a.company_size AS 企业规模,\n"
                    "       COUNT(DISTINCT a.account_id) AS 企业数,\n"
                    "       ROUND(AVG(s.mrr), 2) AS 月均MRR,\n"
                    "       ROUND(AVG(s.active_users), 1) AS 月均活跃席位\n"
                    "FROM accounts a\n"
                    "JOIN monthly_subscriptions s ON a.account_id = s.account_id\n"
                    "GROUP BY a.company_size\n"
                    "ORDER BY 月均MRR DESC"
                ),
            },
        ]

    if slug == "retail_supply_chain":
        if any(k in q for k in ["趋势", "月", "销量"]):
            return [
                {
                    "step_id": 1,
                    "title": "2025年月度总销量、销售额与仓储成本趋势",
                    "goal": "观察全年月度销售动销节奏与仓储成本匹配度",
                    "tables": ["inventory_records"],
                    "sql": (
                        "SELECT record_month AS 月份,\n"
                        "       SUM(sales_qty) AS 总销量,\n"
                        "       ROUND(SUM(sales_amount), 2) AS 总销售额,\n"
                        "       ROUND(SUM(warehouse_cost), 2) AS 总仓储成本,\n"
                        "       ROUND(AVG(stockout_days), 2) AS 平均缺货天数\n"
                        "FROM inventory_records\n"
                        "GROUP BY record_month\n"
                        "ORDER BY record_month ASC"
                    ),
                },
                {
                    "step_id": 2,
                    "title": "各品类库存安全达标情况与缺货风险",
                    "goal": "统计各品类的平均库存、安全库存阈值与缺货天数",
                    "tables": ["inventory_records"],
                    "sql": (
                        "SELECT category AS 品类,\n"
                        "       ROUND(AVG(stock_qty), 1) AS 平均期末库存,\n"
                        "       ROUND(AVG(safety_stock), 1) AS 平均安全库存,\n"
                        "       SUM(stockout_days) AS 累计缺货天数,\n"
                        "       ROUND(SUM(sales_amount), 2) AS 累计销售额\n"
                        "FROM inventory_records\n"
                        "GROUP BY category\n"
                        "ORDER BY 累计缺货天数 DESC"
                    ),
                },
            ]
        return [
            {
                "step_id": 1,
                "title": "各门店销售额、缺货天数与仓储成本综合评估",
                "goal": "关联门店信息表，全面评估各门店的销售业绩与库存运营效率",
                "tables": ["stores", "inventory_records"],
                "sql": (
                    "SELECT s.store_name AS 门店名称,\n"
                    "       s.store_type AS 门店类型,\n"
                    "       ROUND(SUM(r.sales_amount), 2) AS 总销售额,\n"
                    "       ROUND(SUM(r.warehouse_cost), 2) AS 总仓储成本,\n"
                    "       ROUND(AVG(r.stockout_days), 2) AS 平均缺货天数\n"
                    "FROM inventory_records r\n"
                    "JOIN stores s ON r.store_id = s.store_id\n"
                    "GROUP BY s.store_id, s.store_name, s.store_type\n"
                    "ORDER BY 总销售额 DESC"
                ),
            },
            {
                "step_id": 2,
                "title": "各 SKU 缺货风险与动销排行",
                "goal": "定位低库存高缺货 SKU，支撑补货优先级决策",
                "tables": ["inventory_records"],
                "sql": (
                    "SELECT product_name AS 商品名称,\n"
                    "       category AS 品类,\n"
                    "       SUM(sales_qty) AS 总销量,\n"
                    "       ROUND(SUM(sales_amount), 2) AS 总销售额,\n"
                    "       SUM(stockout_days) AS 累计缺货天数,\n"
                    "       SUM(CASE WHEN stock_qty < safety_stock THEN 1 ELSE 0 END) AS 低于安全库存次数\n"
                    "FROM inventory_records\n"
                    "GROUP BY sku_code, product_name, category\n"
                    "ORDER BY 累计缺货天数 DESC"
                ),
            },
        ]

    # 通用兜底方案（针对用户上传的任意自定义 CSV 数据集动态构造 SQL）
    named_tables = [
        table for table in schema_info
        if re.search(rf"(?<![a-z0-9_]){re.escape(table['table_name'].lower())}(?![a-z0-9_])", q)
    ]
    main_tbl = named_tables[0] if len(named_tables) == 1 else schema_info[0]
    tname = main_tbl["table_name"]
    cols = main_tbl.get("columns", [])
    num_cols = [
        c["name"]
        for c in cols
        if any(t in (c.get("type") or "").upper() for t in ("INT", "REAL", "FLOAT", "NUM", "DOUBLE"))
        and not c["name"].lower().endswith("_id")
        and c["name"].lower() != "id"
    ]
    if lineage.get("mode") == "dwd" and (
        lineage.get("expands_primary")
        or any(edge["relationship"] in {"N:1", "N:N"} for edge in lineage["joins"])
    ):
        num_cols = []
    cat_cols = [c["name"] for c in cols if c["name"] not in num_cols]

    agg_exprs = ["COUNT(*) AS 记录数"]
    for nc in num_cols[:3]:
        agg_exprs.append(f'ROUND(SUM("{nc}"), 2) AS "{nc}_合计"')
        agg_exprs.append(f'ROUND(AVG("{nc}"), 2) AS "{nc}_均值"')

    steps_out: List[Dict[str, Any]] = [
        {
            "step_id": 1,
            "title": f"{tname} 核心指标全局汇总",
            "goal": f"统计 {tname} 表的总记录数及核心数值字段的汇总与均值概况",
            "tables": [tname],
            "sql": f'SELECT {", ".join(agg_exprs)} FROM {identifier(tname)}',
        }
    ]

    if intent.get("intent_type") == "detail" or not (cat_cols and num_cols):
        requested_limit = re.search(r"前\s*([0-9]{1,4})\s*(条|行|笔)", q)
        limit = max(1, min(int(requested_limit[1]), 200)) if requested_limit else 20
        primary_keys = [identifier(c["name"]) for c in cols if c.get("primary_key")]
        order_by = f" ORDER BY {', '.join(primary_keys)}" if primary_keys else ""
        steps_out.append({
            "step_id": 2,
            "title": f"{tname} 前{limit}条明细样本",
            "goal": "检索表内典型数据记录以便核查字段值分布",
            "tables": [tname],
            "sql": f"SELECT * FROM {identifier(tname)}{order_by} LIMIT {limit}",
        })
    else:
        dim = cat_cols[0]
        metric = num_cols[0]
        steps_out.append(
            {
                "step_id": 2,
                "title": f"按 {dim} 统计 {metric} 分布排行",
                "goal": f"按分类维度 `{dim}` 分组汇总记录数与 `{metric}`，观察主体分布特征",
                "tables": [tname],
                "sql": (
                    f'SELECT "{dim}" AS "{dim}", COUNT(*) AS 记录数, '
                    f'ROUND(SUM("{metric}"), 2) AS "{metric}_合计", '
                    f'ROUND(AVG("{metric}"), 2) AS "{metric}_均值"\n'
                    f'FROM "{tname}"\n'
                    f'GROUP BY "{dim}"\n'
                    f'ORDER BY "{metric}_合计" DESC\n'
                    f"LIMIT 15"
                ),
            }
        )
    return steps_out


def _build_builtin_insight(
    query: str,
    intent: Dict[str, Any],
    step_results: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """根据各步骤真实统计压缩结果，生成数据驱动的精准业务解读（严禁对非可加列求合计或倍差）。"""
    key_findings: List[str] = []
    recommendations: List[str] = []

    for sr in step_results:
        title = sr.get("title", "分析步骤")
        if not sr.get("execution_success"):
            key_findings.append(f"**{title}**：执行失败（原因：{sr.get('error', '查询异常')}），未产出有效数据。")
            continue

        summary = sr.get("result_summary", {})
        highlights = summary.get("numeric_highlights", [])
        rows = sr.get("rows", [])

        if not rows:
            key_findings.append(f"**{title}**：未查询到符合条件的数据记录，建议放宽筛选条件后复查。")
            continue

        priority = sr.get("primary_metric")
        if priority and all(row.get(priority) is None for row in rows):
            key_findings.append(f"**{title}** 的 `{priority}` 缺少可计算的有效值。{sr.get('goal', '')}")
            continue
        if len(rows) == 1:
            values = "，".join(f"{key} {value if value is not None else '无有效值'}" for key, value in rows[0].items())
            key_findings.append(f"**{title}**，{values}。")
            continue
        if highlights:
            # 优先挑可加指标作为主统计句；若全为比率/非可加列，则仅描述极值不求合计
            additive_h = [h for h in highlights if h.get("is_additive")]
            top_h = next((h for h in highlights if h["column"] == priority), None)
            top_h = top_h or (additive_h[0] if additive_h else highlights[0])
            if top_h.get("is_additive") and "sum" in top_h:
                line = (
                    f"**{title}**（共 {summary.get('row_count', len(rows))} 组）："
                    f"`{top_h['column']}` 行合计 **{top_h['sum']:,.2f}**，均值 **{top_h['avg']:,.2f}**；"
                    f"最高项为 **{top_h['max_label']}**（{top_h['max']:,.2f}），"
                    f"最低项为 **{top_h['min_label']}**（{top_h['min']:,.2f}）。"
                )
                if top_h["min"] > 0 and top_h["max"] / top_h["min"] >= 1.8:
                    ratio = round(top_h["max"] / top_h["min"], 1)
                    recommendations.append(
                        f"关注「{top_h['max_label']}」与「{top_h['min_label']}」在 `{top_h['column']}` 上高达 **{ratio} 倍** 的差距，建议复盘头部标杆策略并向尾部迁移。"
                    )
            else:
                line = (
                    f"**{title}**（共 {summary.get('row_count', len(rows))} 组）："
                    f"`{top_h['column']}` 最高项为 **{top_h['max_label']}**（{top_h['max']:,.2f}），"
                    f"最低项为 **{top_h['min_label']}**（{top_h['min']:,.2f}）。"
                )
            key_findings.append(line)

        # 检查特定异常指标（退货率/流失率/缺货/差评率/延迟率）
        for h in highlights:
            cname = h["column"]
            if any(flag in cname for flag in ["退货率", "流失率", "缺货", "折扣", "差评率", "延迟率"]):
                if h["max"] > h["avg"] * 1.25 and h["max"] > 0:
                    recommendations.append(
                        f"风险预警：`{cname}` 在 **{h['max_label']}** 达到峰值 **{h['max']:,.2f}**（显著高于分组均值 {h['avg']:,.2f}），建议优先介入排查专项原因。"
                    )

    if not recommendations:
        recommendations = [
            "建议针对表现最优的头部维度沉淀标准化运营动作，并持续追踪次月环比变化。",
            "可进一步下钻到具体细分品类、时间窗口或客户分层，验证增长或波动的核心驱动因子。",
        ]

    summary_headline = (
        f"针对您的需求「{query}」，Agent 通过 {len(step_results)} 步关联查询完成了数据验证。"
        + (f"核心发现：{key_findings[0]}" if key_findings else "")
    )

    return {
        "headline": summary_headline,
        "key_findings": key_findings,
        "recommendations": list(dict.fromkeys(recommendations))[:4],
        "confidence_note": "结论严格基于当前数据集只读 SQL 查询真实统计结果生成。",
    }


def _build_builtin_followups(dataset: Dataset, query: str, intent: Dict[str, Any]) -> List[str]:
    slug = dataset.slug
    if slug == "ecommerce_sales":
        pool = [
            "为什么抖音直播渠道的退货率和折扣率明显高于其他渠道？拆解其月度变化",
            "对比华东、华南与华北地区各会员等级的客单价与复购贡献",
            "统计各商品品类的利润率排行，找出高销量但低利润的品类",
            "分析6月和11月大促期间哪些商品品类的销售额增量最大",
        ]
    elif slug == "saas_growth":
        pool = [
            "重点分析在线教育行业在下半年的客户流失率变化及原因线索",
            "对比基础版、专业版与旗舰版客户的月均 API 调用量与 NPS 差异",
            "哪些大区的旗舰版客户占比最高？各区域 ARPU 对比如何",
            "统计2025年各月新增签约企业数与净增 MRR 贡献",
        ]
    elif slug == "retail_supply_chain":
        pool = [
            "按门店类型对比旗舰店、标准店和社区店的坪效（销售额与仓储成本比）",
            "找出缺货天数最多且低于安全库存次数最高的 Top 5 SKU",
            "生鲜乳品和休闲零食两个品类在各月的缺货趋势有什么差异",
            "分析华东与华南区域门店的库存周转与仓储成本压力",
        ]
    else:
        pool = list(json.loads(dataset.sample_questions_json or "[]")) + [
            "按核心维度排行找出 Top 10 与 Bottom 5 表现对象",
            "排查数据中是否存在明显的异常极值或分布失衡",
        ]

    filtered = [q for q in pool if q.strip() != query.strip()]
    return filtered[:4]


async def run_agent_analysis(
    dataset: Dataset,
    query: str,
    llm_client: LLMClient,
    history_turns: Optional[List[Dict[str, Any]]] = None,
    simulate_sql_error: bool = False,
    emit: EventEmitter = None,
) -> Dict[str, Any]:
    """
    执行完整的 12 项 AI 分析流水线，记录并实时推送每一步 Trace：
    1. 分析意图识别 (intent_recognition)
    2. Agent 分析计划生成 (plan_generation)
    3. Text-to-SQL 生成 (text_to_sql)
    4. SQL 安全校验 (sql_security_check)
    5. SQL 执行与失败自动纠错 (sql_execution_and_repair)
    6. 查询结果摘要压缩 (result_compression)
    7. 图表类型推荐 (chart_recommendation)
    8. AI 数据解读 (ai_insight)
    9. 推荐追问生成 (followup_recommendation)
    """
    pipeline_start = time.perf_counter()
    schema_info = json.loads(dataset.schema_json or "[]")
    schema_text = _schema_to_prompt_text(schema_info)
    lineage = json.loads(dataset.lineage_json or "{}")
    if lineage.get("mode") == "union":
        join_notes = []
        for edge in lineage["joins"]:
            join_notes.append(
                f"- {edge['left_table']}.{edge['left_key']} {edge['kind'].upper()} JOIN "
                f"{edge['right_table']}.{edge['right_key']}（预检基数 {edge['relationship']}，"
                f"匹配率 {edge['match_rate']}%）"
            )
        schema_text += (
            "\n\n已配置的关联关系：\n" + "\n".join(join_notes)
            + "\n按来源业务粒度计算指标，遇到重复匹配时先按关联键去重或聚合，避免重复累加。"
        )
    db_path = Path(dataset.db_path)
    trace: List[Dict[str, Any]] = []

    history_context = ""
    if history_turns:
        snippets = []
        for ht in history_turns[-4:]:
            findings_txt = "；".join(ht.get("key_findings", [])[:2])
            sql_txt = " | ".join(ht.get("sql_briefs", [])[:1])
            line = f"- 第{ht['turn_index']}轮问：{ht['user_query']}\n  结论：{ht.get('headline', '')}"
            if findings_txt:
                line += f"\n  要点：{findings_txt}"
            if sql_txt:
                line += f"\n  已用SQL口径：{sql_txt}"
            snippets.append(line)
        history_context = "\n历史分析上下文（多轮会话记忆，请保持口径与过滤条件一致）：\n" + "\n".join(snippets)

    async def record_trace(
        stage: str,
        title: str,
        status: str,
        duration_ms: int,
        detail: str,
        payload: Optional[Dict[str, Any]] = None,
    ):
        item = {
            "seq": len(trace) + 1,
            "stage": stage,
            "title": title,
            "status": status,
            "duration_ms": duration_ms,
            "detail": detail,
            "timestamp": _now_iso(),
            "payload": payload or {},
        }
        trace.append(item)
        if emit:
            await emit("trace", item)

    # ================= Step 0: 写操作安全硬拦截（只读沙箱入口闸门） =================
    if _detect_write_operation_request(query):
        refusal_reason = (
            "本平台为只读数据分析环境，严禁对源数据执行删除（DELETE）、修改（UPDATE）、清空（DROP/TRUNCATE）或任何数据写入操作。"
            "为保障源数据安全，系统已直接拒绝本次写操作请求，未执行任何 SQL。"
        )
        intent = {
            "intent_type": "refused_write",
            "intent_label": "写操作拦截（仅支持只读）",
            "confidence": 1.0,
            "rewritten_goal": f"检测到数据变更/删除请求：「{query}」，平台已按只读安全策略直接拒绝。",
            "metrics": [],
            "dimensions": [],
            "time_range": "",
            "filters": [],
            "is_write_request": True,
            "is_feasible": False,
            "missing_fields": [],
            "refusal_reason": refusal_reason,
            "engine": llm_client.engine_label,
        }
        await record_trace(
            "security_gate",
            "只读安全意图拦截",
            "failed",
            2,
            "检测到删除/修改/写入源数据诉求，已在入口直接拒绝执行",
            {"intent": intent},
        )
        if emit:
            await emit("intent", intent)

        followups = [
            "仅只读统计并预览可能存在缺失或异常的脏数据行数与样例（不修改源数据）",
            "按过滤条件剔除异常记录后，重新只读统计核心指标对比差异（不修改原表）",
        ]
        overall_insight = {
            "headline": "安全策略拦截：本平台仅支持只读数据分析，已拒绝执行删除/修改源数据的操作。",
            "key_findings": [refusal_reason],
            "recommendations": [
                "若您希望排查脏数据规模，可点击下方推荐追问进行**只读筛查与预览**，确认口径后再在源数据库或 ETL 管道中规范清洗。"
            ],
            "confidence_note": "由平台入口只读安全闸门直接拦截。",
        }
        if emit:
            await emit("insight", overall_insight)
            await emit("followups", {"followups": followups})
        return {
            "intent": intent,
            "plan": [],
            "steps": [],
            "overall_insight": overall_insight,
            "followups": followups,
            "trace": trace,
            "duration_ms": int((time.perf_counter() - pipeline_start) * 1000),
            "status": "refused_write_operation",
        }

    # ================= Step 1: 分析意图识别 + 可行性/安全预审 =================
    t0 = time.perf_counter()
    if emit:
        await emit("stage", {"stage": "intent_recognition", "status": "running", "title": "正在识别分析意图并校验数据字段可行性..."})

    heuristic_missing = _detect_missing_fields_heuristic(query, schema_info)
    exact_step = None
    order_issue = None
    is_summary_only = _detect_summary_only_request(query, history_turns)
    if (
        not heuristic_missing and not is_summary_only
        and not re.search(r"上一轮|上次|刚才|上述|沿用|在此基础|同样|再按", query)
    ):
        exact_step, order_issue = await asyncio.to_thread(plan_order_analysis, schema_info, query, db_path, lineage)
    intent: Optional[Dict[str, Any]] = None
    if llm_client.is_configured and not exact_step and not order_issue:
        intent = await llm_client.chat_json(
            system_prompt=(
                "你是智能数据分析意图识别与可行性审查专家。请严格对照给定数据集 Schema 与历史上下文，解析用户问题并做两项预审：\n"
                "1. 安全预审：如果用户要求删除、修改、清空、覆盖源数据（写操作），必须设置 is_write_request=true, is_feasible=false。\n"
                "2. 字段可行性预审：严格核对 Schema 真实字段！如果用户要求计算的核心指标或分组维度在 Schema 中**根本不存在**（例如要求计算商品毛利率/进货成本、广告投放ROI/营销费用、支付方式/信用卡/Boleto 等，但表里没有任何对应字段），**必须设置 is_feasible=false**，在 missing_fields 中列出缺失字段，在 refusal_reason 中明确拒答原因，**严禁私自用运费等无关字段造代理指标或硬凑全量基线**！并在 suggested_alternatives 中给出 2~3 个仅基于现有真实字段的替代追问。\n"
                "3. 总结识别：如果用户仅要求综合前几轮历史分析结果做总结/复盘/建议（无需新查数），设置 is_summary_only=true。\n"
                "必须返回 JSON：\n"
                "{\"intent_type\": \"trend|comparison|ranking|composition|diagnostic|correlation|detail|summary\", "
                "\"intent_label\": \"中文意图标签\", \"confidence\": 0.95, "
                "\"rewritten_goal\": \"精准改写后的分析目标\", "
                "\"metrics\": [\"指标1\"], \"dimensions\": [\"维度1\"], "
                "\"time_range\": \"时间范围\", \"filters\": [\"过滤条件\"], "
                "\"is_write_request\": false, \"is_feasible\": true, \"is_summary_only\": false, "
                "\"missing_fields\": [], \"refusal_reason\": \"\", \"suggested_alternatives\": []}"
            ),
            user_prompt=f"数据集：{dataset.name}\nSchema：\n{schema_text}{history_context}\n\n当前用户问题：{query}",
        )
    if not intent or "intent_type" not in intent:
        intent = _detect_intent_heuristic(query, schema_info)
        intent["is_write_request"] = False
        intent["is_feasible"] = len(heuristic_missing) == 0
        intent["is_summary_only"] = is_summary_only
        intent["missing_fields"] = heuristic_missing
        intent["refusal_reason"] = (
            f"当前数据集「{dataset.name}」缺少回答该问题所必需的核心字段：{', '.join(heuristic_missing)}。"
            "为避免私自篡改业务口径或伪造代理指标，系统已拒绝直接计算。"
            if heuristic_missing
            else ""
        )
        intent["suggested_alternatives"] = []

    # 兜底合并规则检出的缺失字段（防止 LLM 强行放行造代理指标）
    if heuristic_missing and intent.get("is_feasible", True):
        intent["is_feasible"] = False
        intent["missing_fields"] = list(dict.fromkeys((intent.get("missing_fields") or []) + heuristic_missing))
        intent["refusal_reason"] = (
            f"当前数据集「{dataset.name}」缺少核心字段：{', '.join(intent['missing_fields'])}。"
            "为保证业务口径严谨，系统拒绝使用运费等无关字段构造代理指标。"
        )

    if exact_step:
        intent["filters"] = exact_step["filters"]
        intent["rewritten_goal"] = exact_step["goal"]
    intent["engine"] = "内置订单分析规则" if exact_step or order_issue else llm_client.engine_label
    dt = int((time.perf_counter() - t0) * 1000)

    # 若 LLM 识别出写操作，同样在入口拦截
    if intent.get("is_write_request"):
        refusal_reason = intent.get("refusal_reason") or "本平台仅支持只读数据分析，已拒绝执行数据删除或修改操作。"
        await record_trace("security_gate", "只读安全意图拦截", "failed", dt, refusal_reason, {"intent": intent})
        if emit:
            await emit("intent", intent)
        followups = intent.get("suggested_alternatives") or [
            "仅只读统计并预览异常/缺失数据记录（不修改源数据）",
        ]
        overall_insight = {
            "headline": "安全策略拦截：本平台仅支持只读数据分析，已拒绝执行数据变更操作。",
            "key_findings": [refusal_reason],
            "recommendations": ["如需核查异常数据，请点击下方只读筛查问题。"],
            "confidence_note": "由只读安全意图闸门直接拦截。",
        }
        if emit:
            await emit("insight", overall_insight)
            await emit("followups", {"followups": followups})
        return {
            "intent": intent,
            "plan": [],
            "steps": [],
            "overall_insight": overall_insight,
            "followups": followups,
            "trace": trace,
            "duration_ms": int((time.perf_counter() - pipeline_start) * 1000),
            "status": "refused_write_operation",
        }

    # 若字段可行性校验不通过，直接拒答并给出缺失字段与替代追问
    if intent.get("is_feasible") is False:
        missing_list = intent.get("missing_fields") or ["相关核心业务字段"]
        refusal_reason = intent.get("refusal_reason") or (
            f"当前数据集缺少关键字段（{', '.join(missing_list)}），无法按真实业务口径完成计算。"
        )
        await record_trace(
            "feasibility_gate",
            "字段可行性校验（已拒答）",
            "failed",
            dt,
            f"缺失字段：{', '.join(missing_list)}，已停止生成 SQL 避免伪造代理指标",
            {"intent": intent},
        )
        if emit:
            await emit("intent", intent)
        alt_followups = [str(x).strip() for x in (intent.get("suggested_alternatives") or []) if str(x).strip()][:4]
        if not alt_followups:
            alt_followups = _build_builtin_followups(dataset, query, intent)
        overall_insight = {
            "headline": f"无法直接计算：当前数据集缺少核心字段（{'、'.join(missing_list)}），已按严谨口径要求拒答。",
            "key_findings": [
                refusal_reason,
                "系统未擅自用其他字段构造代理指标，以防止误导经营决策。",
            ],
            "recommendations": [
                f"请补充包含「{'、'.join(missing_list)}」的数据表或字段后重新上传分析。",
                "若希望先基于当前已有字段开展相关分析，可直接点击下方推荐追问。",
            ],
            "confidence_note": "由字段可行性校验闸门拦截，未执行伪造口径查询。",
        }
        if emit:
            await emit("insight", overall_insight)
            await emit("followups", {"followups": alt_followups})
        return {
            "intent": intent,
            "plan": [],
            "steps": [],
            "overall_insight": overall_insight,
            "followups": alt_followups,
            "trace": trace,
            "duration_ms": int((time.perf_counter() - pipeline_start) * 1000),
            "status": "refused_missing_fields",
        }

    await record_trace(
        "intent_recognition",
        "分析意图识别与字段校验",
        "success",
        dt,
        f"识别为【{intent.get('intent_label')}】，核心指标：{', '.join(intent.get('metrics', []))}，维度：{', '.join(intent.get('dimensions', []))}",
        {"intent": intent},
    )
    if emit:
        await emit("intent", intent)

    # ================= Step 1.5: 纯总结/复盘类追问（免重跑 SQL，严格遵守字数约束） =================
    if (intent.get("is_summary_only") or is_summary_only) and history_turns:
        t_sum = time.perf_counter()
        if emit:
            await emit("stage", {"stage": "ai_insight", "status": "running", "title": "正在综合前序轮次真实结论生成结构化复盘..."})

        overall_insight = None
        if llm_client.is_configured:
            sum_resp = await llm_client.chat_json(
                system_prompt=(
                    "你是首席数据分析师。用户要求综合前序分析结果做复盘总结，无需重新跑 SQL。"
                    "必须严格遵守用户的字数限制（如要求 300 字以内，则 headline + key_findings + recommendations 总字数必须严格控制在限制内），"
                    "严禁编造历史结论中未出现的数字。\n"
                    "返回 JSON：{\"headline\": \"精炼总览\", \"key_findings\": [\"要点1\", ...], \"recommendations\": [\"建议1\", ...], \"confidence_note\": \"基于历史轮次真实结论汇总\"}"
                ),
                user_prompt=f"用户总结要求：{query}\n\n{history_context}",
            )
            if sum_resp and sum_resp.get("headline"):
                overall_insight = sum_resp

        if not overall_insight:
            recent_headlines = [ht.get("headline", "") for ht in history_turns[-3:] if ht.get("headline")]
            overall_insight = {
                "headline": f"基于前 {min(len(history_turns), 3)} 轮分析结果，已完成核心结论汇总。",
                "key_findings": recent_headlines[:3],
                "recommendations": ["建议围绕上述核心异常与高贡献维度制定专项改进动作并持续跟踪。"],
                "confidence_note": "基于当前会话历史分析结果直接汇总，未重复查询数据库。",
            }

        dt_sum = int((time.perf_counter() - t_sum) * 1000)
        await record_trace("summary_synthesis", "历史轮次综合复盘", "success", dt_sum, "已直接基于历史真实分析结果生成复盘总结", {})
        followups = _build_builtin_followups(dataset, query, intent)
        if emit:
            await emit("insight", overall_insight)
            await emit("followups", {"followups": followups})
        return {
            "intent": intent,
            "plan": [],
            "steps": [],
            "overall_insight": overall_insight,
            "followups": followups,
            "trace": trace,
            "duration_ms": int((time.perf_counter() - pipeline_start) * 1000),
            "status": "summary_completed",
        }

    # ================= Step 2: Agent 分析计划生成 & Text-to-SQL =================
    t0 = time.perf_counter()
    if emit:
        await emit("stage", {"stage": "plan_generation", "status": "running", "title": "Agent 正在拆解分析步骤并生成 SQL..."})

    planned_steps = [exact_step] if exact_step else None
    if llm_client.is_configured and not exact_step and not order_issue:
        plan_resp = await llm_client.chat_json(
            system_prompt=(
                "你是资深 SQLite 数据分析 Agent 规划师。请将用户分析目标拆解为 1~3 个递进式 SQLite 查询步骤，并为每步生成可直接执行的标准 SQLite SELECT 语句。\n"
                "严格遵守以下数据口径与性能铁律：\n"
                "1. 只能使用给定 Schema 中存在的表名和字段名；严禁虚构字段。\n"
                "2. 仅生成只读 SELECT 或 WITH 查询，结果列别名清晰规范。\n"
                "3. 【防宽表重复加权】若表为订单-商品明细宽表（一个 order_id 对应多行商品），计算订单级均值或比率（如平均评分 review_score、平均延迟天数 delay_days、准时率、1星差评率、客单价 AOV）时，**必须先按 order_id 子查询/CTE 去重到订单粒度，再求 AVG 或比率**，严禁在明细行直接 AVG()！\n"
                "4. 【防多对多重复累加】按品类/商品等维度分组后，严禁对各组 COUNT(DISTINCT order_id) 直接二次 SUM() 当作全平台总订单数分母；全平台分母必须单独用子查询对原表 COUNT(DISTINCT order_id)。\n"
                "5. 【多轮口径一致性】若当前问题是对上一轮的追问下钻，必须继承上一轮已确立的主指标口径（如 price vs item_total_value）与样本量过滤阈值（如 HAVING COUNT(DISTINCT order_id) >= 50），不得静默变更或丢弃。\n"
                "6. 【大表性能】对 10 万行以上大表做自连接（如同订单跨品类组合）时，先用 CTE 按 order_id + category 去重，并用 HAVING COUNT(*) >= 2 过滤出多品类订单后再自连接。\n"
                "7. 同比必须比较上一年同一时间段。增长率分母是同期值，零基期或缺失时返回 NULL。"
                "复购率先聚合到分组内的客户粒度，保留用户指定的门槛与分母。统计值的限定词必须反映到 WHERE、HAVING 或指标各自的公式中。\n"
                "8. 无法确定指标、筛选或关联口径时返回 {\"clarification\": \"需要用户确认的业务口径\"}。"
                "否则返回 JSON：{\"steps\": [{\"step_id\": 1, \"title\": \"步骤标题\", \"goal\": \"可核对的分子、分母及过滤口径\", \"tables\": [\"表名\"], \"sql\": \"SELECT ...\"}]}"
            ),
            user_prompt=(
                f"数据集：{dataset.name}\nSchema：\n{schema_text}{history_context}\n\n"
                f"用户问题：{query}\n识别意图：{json.dumps(intent, ensure_ascii=False)}"
            ),
        )
        if plan_resp and isinstance(plan_resp.get("steps"), list):
            planned_steps = [
                step for step in plan_resp["steps"][:3]
                if isinstance(step, dict) and isinstance(step.get("sql"), str) and step["sql"].strip()
            ]
    else:
        plan_resp = None

    clarification = order_issue or (plan_resp.get("clarification") if plan_resp else None)
    if not planned_steps and (clarification or needs_exact_plan(query, schema_info)):
        message = clarification if isinstance(clarification, str) and clarification.strip() else (
            "请确认分析的数据表、时间范围、分组字段，以及指标的分子和分母。"
            "如果订单号在表里重复，还需要确认每行代表的业务粒度。"
        )
        intent["refusal_reason"] = message
        insight = {"headline": "请补充上述分析口径后重试。", "key_findings": [], "recommendations": []}
        await record_trace("plan_generation", "核对分析口径", "failed", 0, message)
        if emit:
            await emit("insight", insight)
        return {
            "intent": intent, "plan": [], "steps": [], "overall_insight": insight,
            "followups": [], "trace": trace,
            "duration_ms": int((time.perf_counter() - pipeline_start) * 1000),
            "status": "needs_clarification",
        }

    builtin_fallback_steps = (
        [exact_step] if exact_step else
        _build_builtin_plan_and_sql(dataset, schema_info, query, intent) if not planned_steps else []
    )
    if not planned_steps:
        planned_steps = builtin_fallback_steps

    plan_overview = [
        {
            "step_id": s.get("step_id", idx + 1),
            "title": s.get("title", f"分析步骤 {idx + 1}"),
            "goal": s.get("goal", ""),
            "tables": s.get("tables", []),
        }
        for idx, s in enumerate(planned_steps)
    ]
    dt = int((time.perf_counter() - t0) * 1000)
    await record_trace(
        "plan_generation",
        "Agent 分析计划与 Text-to-SQL",
        "success",
        dt,
        f"已拆解为 {len(plan_overview)} 个分析步骤并生成初始 SQL 查询",
        {"plan": plan_overview},
    )
    if emit:
        await emit("plan", {"plan": plan_overview})

    # ================= Step 3 ~ 7: 逐步骤 执行安全校验 -> 沙箱执行/自动纠错 -> 摘要压缩 -> 图表推荐 =================
    executed_steps: List[Dict[str, Any]] = []

    for idx, step_spec in enumerate(planned_steps):
        step_id = step_spec.get("step_id", idx + 1)
        step_title = step_spec.get("title", f"分析步骤 {step_id}")
        step_goal = step_spec.get("goal", "")
        raw_sql = clean_sql_text(step_spec.get("sql", ""))

        # 确定该步骤的安全回退 SQL（如 LLM 幻觉出错时兜底）
        fallback_sql = builtin_fallback_steps[idx]["sql"] if idx < len(builtin_fallback_steps) else None

        # 如果用户开启「模拟SQL错误纠错演示」，在第一步故意注入一个不存在的列名以直观演示自动纠错闭环
        demo_injected = False
        if simulate_sql_error and idx == 0 and raw_sql:
            raw_sql = re.sub(r"SELECT\s+", "SELECT wrong_column, ", raw_sql, count=1, flags=re.IGNORECASE)
            if "wrong_column" not in raw_sql:
                raw_sql = f"SELECT wrong_column FROM {schema_info[0]['table_name']} LIMIT 10"
            demo_injected = True

        if emit:
            await emit(
                "stage",
                {
                    "stage": "sql_execution",
                    "status": "running",
                    "title": f"正在校验并执行步骤 {step_id}：{step_title}",
                },
            )

        t_exec = time.perf_counter()
        exec_outcome = await execute_sql_with_self_correction(
            initial_sql=raw_sql,
            db_path=db_path,
            schema_info=schema_info,
            step_goal=step_goal,
            llm_client=llm_client,
            fallback_sql=fallback_sql,
            prefer_fallback=bool(exact_step),
        )
        exec_ms = int((time.perf_counter() - t_exec) * 1000)

        validation = exec_outcome["validation"]
        attempts = exec_outcome["attempts"]

        # 记录 SQL 安全校验 Trace
        await record_trace(
            f"step_{step_id}_security",
            f"步骤 {step_id} · SQL 安全校验",
            "success" if validation.get("passed") else "failed",
            5,
            f"AST 安全校验{'通过' if validation.get('passed') else '拦截'}（风险等级：{validation.get('risk_level', 'low')}）",
            {"step_id": step_id, "validation": validation},
        )

        # 若触发了失败自动纠错，额外记录一条醒目的纠错 Trace
        if exec_outcome.get("auto_repaired"):
            repaired_detail = (
                f"首次执行报错并自动触发纠错闭环，共经历 {len(attempts)} 次尝试"
                + ("（含演示故障注入）" if demo_injected else "")
                + f"，最终{'修复并执行成功' if exec_outcome['success'] else '失败'}。"
            )
            await record_trace(
                f"step_{step_id}_repair",
                f"步骤 {step_id} · SQL 失败自动纠错",
                "success" if exec_outcome["success"] else "failed",
                exec_ms,
                repaired_detail,
                {"step_id": step_id, "attempts": attempts},
            )
        else:
            await record_trace(
                f"step_{step_id}_exec",
                f"步骤 {step_id} · 只读沙箱执行",
                "success" if exec_outcome["success"] else "failed",
                exec_ms,
                f"返回 {len(exec_outcome.get('rows', []))} 行数据" if exec_outcome["success"] else exec_outcome.get("error", ""),
                {"step_id": step_id, "row_count": len(exec_outcome.get("rows", []))},
            )

        # 压缩查询结果与推荐图表
        columns = exec_outcome.get("columns", [])
        rows = exec_outcome.get("rows", [])
        compressed = compress_query_result(columns, rows)
        chart_cfg = recommend_chart(
            columns=columns,
            rows=rows,
            summary=compressed,
            intent_type=intent.get("intent_type", "comparison"),
            step_title=step_title,
        )

        await record_trace(
            f"step_{step_id}_compress_chart",
            f"步骤 {step_id} · 结果摘要压缩与图表推荐",
            "success",
            8,
            f"结果压缩率 {compressed.get('compression_ratio', 0)}%，推荐图表类型：{chart_cfg.get('recommended_type')}",
            {
                "step_id": step_id,
                "recommended_chart": chart_cfg.get("recommended_type"),
                "compression_ratio": compressed.get("compression_ratio", 0),
            },
        )

        step_data = {
            "step_id": step_id,
            "title": step_title,
            "goal": step_goal,
            "tables": step_spec.get("tables", []),
            "initial_sql": raw_sql,
            "final_sql": exec_outcome.get("final_sql", raw_sql),
            "validation": validation,
            "attempts": attempts,
            "auto_repaired": exec_outcome.get("auto_repaired", False),
            "execution_success": exec_outcome["success"],
            "error": exec_outcome.get("error", ""),
            "columns": columns,
            "rows": rows,
            "result_summary": compressed,
            "chart": chart_cfg,
        }
        if step_spec.get("primary_metric"):
            step_data["primary_metric"] = step_spec["primary_metric"]
        executed_steps.append(step_data)
        if emit:
            await emit("step_result", step_data)

    # ================= Step 8: AI 数据解读 =================
    t0 = time.perf_counter()
    if emit:
        await emit("stage", {"stage": "ai_insight", "status": "running", "title": "AI 正在基于压缩摘要生成深度数据解读..."})

    overall_insight: Optional[Dict[str, Any]] = None
    if llm_client.is_configured and not exact_step and not order_issue:
        bundle_parts = []
        for s in executed_steps:
            if not s["execution_success"]:
                bundle_parts.append(
                    f"【步骤{s['step_id']}：{s['title']}】\n"
                    f"执行状态：失败（{s.get('error', '未知错误')}）\n"
                    f"说明：本步骤未成功执行，严禁解读为“返回 0 行记录”。"
                )
            else:
                bundle_parts.append(
                    f"【步骤{s['step_id']}：{s['title']}】\n"
                    f"执行状态：成功（{len(s['rows'])} 行）\n"
                    f"执行 SQL（注意其中 WHERE/HAVING 过滤条件）：{s['final_sql']}\n"
                    f"统计摘要：\n{s['result_summary']['compressed_text']}\n"
                    f"数据样本（≤20行时为全量）：{json.dumps(s['result_summary']['sample_rows'][:20], ensure_ascii=False)}"
                )
        compressed_bundle = "\n\n".join(bundle_parts)
        insight_resp = await llm_client.chat_json(
            system_prompt=(
                "你是首席商业智能数据分析师。请严格根据真实查询结果与 SQL 口径输出严谨的业务解读，遵守以下防幻觉铁律：\n"
                "1. 严禁编造或推测未查询出的数字；若某步骤执行状态为【失败】，必须明确指出查询失败/超时，严禁将其误称为“返回 0 条记录”。\n"
                "2. 严禁对不可加指标（增长率/YoY/MoM/占比/排名/评分/均值）进行求和或引用合计值！\n"
                "3. 严禁把不同样本量的分组均值直接做简单算术平均当作整体均值（如 (4.29+2.57)/2 是严重错误）。\n"
                "4. 解读数量差异前必须核对执行 SQL 中的 WHERE/HAVING 过滤条件（如 HAVING COUNT(*)>=100），不得将主动过滤误归因为“数据缺失”。\n"
                "5. 若数据集未明确标注币种为人民币，严禁臆测单位为“元/万元”，请使用数据集原始币种或直接写数值/货币单位。\n"
                "6. 必须返回 JSON：{\"headline\": \"一句话总结核心结论\", \"key_findings\": [\"核心发现1(含具体数据)\", ...], "
                "\"recommendations\": [\"可落地业务建议1\", ...], \"confidence_note\": \"数据可信度与口径说明\"}"
            ),
            user_prompt=f"用户分析目标：{query}\n数据集：{dataset.name}\n\n查询结果与SQL明细：\n{compressed_bundle}",
        )
        if insight_resp and insight_resp.get("headline"):
            overall_insight = insight_resp

    if not overall_insight:
        overall_insight = _build_builtin_insight(query, intent, executed_steps)

    dt = int((time.perf_counter() - t0) * 1000)
    await record_trace(
        "ai_insight",
        "AI 数据解读生成",
        "success",
        dt,
        f"生成 {len(overall_insight.get('key_findings', []))} 条关键洞察与 {len(overall_insight.get('recommendations', []))} 条行动建议",
        {"headline": overall_insight.get("headline", "")},
    )
    if emit:
        await emit("insight", overall_insight)

    # ================= Step 9: 推荐追问 =================
    t0 = time.perf_counter()
    if emit:
        await emit("stage", {"stage": "followup_recommendation", "status": "running", "title": "正在生成下一步探索性追问建议..."})

    followups: Optional[List[str]] = None
    if llm_client.is_configured:
        fu_resp = await llm_client.chat_json(
            system_prompt=(
                "你是数据分析引导助手。基于当前已完成的分析结果和数据集字段，推荐 3~4 个有价值的下一步追问问题（直接可执行的中文自然语言问题）。"
                "返回 JSON：{\"followups\": [\"问题1\", \"问题2\", \"问题3\"]}"
            ),
            user_prompt=(
                f"数据集：{dataset.name}\nSchema字段：\n{schema_text}\n\n"
                f"当前问题：{query}\n当前核心结论：{overall_insight.get('headline', '')}"
            ),
        )
        if fu_resp and isinstance(fu_resp.get("followups"), list) and fu_resp["followups"]:
            followups = [str(x).strip() for x in fu_resp["followups"][:4] if str(x).strip()]

    if not followups:
        followups = _build_builtin_followups(dataset, query, intent)

    dt = int((time.perf_counter() - t0) * 1000)
    await record_trace(
        "followup_recommendation",
        "推荐追问生成",
        "success",
        dt,
        f"已生成 {len(followups)} 条推荐追问供下一轮深入分析",
        {"followups": followups},
    )
    if emit:
        await emit("followups", {"followups": followups})

    total_duration_ms = int((time.perf_counter() - pipeline_start) * 1000)
    return {
        "intent": intent,
        "plan": plan_overview,
        "steps": executed_steps,
        "overall_insight": overall_insight,
        "followups": followups,
        "trace": trace,
        "duration_ms": total_duration_ms,
        "status": "completed" if all(s["execution_success"] for s in executed_steps) else "partial_failed",
    }
