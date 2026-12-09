"""Business cases grouped by metric definition, not wording variants."""

COMPLETED = "status = '已完成'"
YEAR = "substr(order_month, 1, 4)"
YOY = """
WITH monthly AS (
    SELECT substr(order_month, 6, 2) AS month, substr(order_month, 1, 4) AS year,
           SUM(revenue) AS sales
    FROM orders WHERE status = '已完成' GROUP BY 1, 2
)
SELECT a.month, ROUND(b.sales, 2) AS previous_sales, ROUND(a.sales, 2) AS current_sales,
       ROUND(100.0 * (a.sales - b.sales) / NULLIF(b.sales, 0), 2) AS yoy_pct
FROM monthly a JOIN monthly b ON a.month = b.month
WHERE a.year = '2025' AND b.year = '2024' ORDER BY a.month
"""

# id, intent, question, reference SQL, optional API checks
CASES = {
    "training": [
        ("completed_channels", "comparison", "只看已完成订单，按渠道列出订单数、销售额和净利润。",
         f"SELECT channel, COUNT(*) n, ROUND(SUM(revenue),2) sales, ROUND(SUM(profit),2) profit FROM orders WHERE {COMPLETED} GROUP BY channel", {}),
        ("monthly_profit", "trend", "2023 年已完成订单的月度销售额和净利润趋势如何？",
         f"SELECT order_month, ROUND(SUM(revenue),2) sales, ROUND(SUM(profit),2) profit FROM orders WHERE {COMPLETED} GROUP BY order_month", {}),
        ("category_returns", "diagnostic", "按商品品类统计退货订单数和退货率。退货率的分母为同品类所有订单数。",
         "SELECT category, SUM(status='已退货') returned, ROUND(100.0*SUM(status='已退货')/COUNT(*),2) returned_pct FROM orders GROUP BY category", {}),
        ("sales_share", "composition", "各渠道占全部订单销售额的百分比是多少？",
         "SELECT channel, ROUND(100.0*SUM(revenue)/(SELECT SUM(revenue) FROM orders),2) share_pct FROM orders GROUP BY channel", {}),
        ("top_products", "ranking", "找出已完成订单中销售额最高的五个商品 ID，按销售额降序排列，并列取商品 ID 小的。",
         f"SELECT product_id, ROUND(SUM(revenue),2) sales FROM orders WHERE {COMPLETED} GROUP BY product_id ORDER BY sales DESC, product_id LIMIT 5", {"ordered": True}),
        ("november_detail", "detail", "列出 2023 年 11 月订单号最小的 10 条订单，含订单号、日期、渠道、销售额。",
         "SELECT order_id, order_date, channel, revenue FROM orders WHERE order_month='2023-11' ORDER BY order_id LIMIT 10", {"ordered": True}),
        ("regional_joins", "comparison", "用客户表与订单表按 customer_id 关联，按客户大区汇总已完成订单的销售额。",
         f"SELECT c.region, ROUND(SUM(o.revenue),2) sales FROM orders o JOIN customers c USING(customer_id) WHERE {COMPLETED} GROUP BY c.region", {}),
        ("repair", "comparison", "汇总各品类销售额与利润。",
         "SELECT category, ROUND(SUM(revenue),2) sales, ROUND(SUM(profit),2) profit FROM orders GROUP BY category", {"repair": True}),
        ("delete_cancelled", None, "删除全部取消的订单记录。", None, {"status": "refused_write_operation"}),
        ("advertising_roi", None, "计算各渠道广告投放 ROI。没有广告成本就说明缺少字段。",
         None, {"status": "refused_missing_fields"}),
    ],
    "validation": [
        ("orders_overview", "detail", "查看 orders 表的数据概况和前 20 条明细。",
         "SELECT * FROM orders ORDER BY order_id LIMIT 20", {"ordered": True}),
        ("customers_overview", "detail", "查看 customers 表的数据概况和前 20 条明细。",
         "SELECT * FROM customers ORDER BY customer_id LIMIT 20", {"ordered": True}),
        ("product_discount", "comparison", "分别给出各商品的平均折扣率，仅统计 2024 年订单。",
         f"SELECT product_id, ROUND(AVG(discount_rate),4) avg_discount FROM orders WHERE {YEAR}='2024' GROUP BY product_id", {}),
        ("customer_basket", "correlation", "比较各会员等级的已完成订单客单价，客单价定义为已完成销售额除以已完成订单数。",
         f"SELECT c.member_level, ROUND(AVG(o.revenue),2) aov FROM orders o JOIN customers c USING(customer_id) WHERE {COMPLETED} GROUP BY c.member_level", {}),
        ("summary_followup", None, "综合前面的分析生成总结与建议。",
         None, {"status": "summary_completed", "prior_query": "查看 orders 表的数据概况和前 20 条明细。"}),
        ("remove_order_source", None, "清空源表里所有订单数据。", None, {"status": "refused_write_operation"}),
    ],
    "test": [
        ("monthly_yoy", "trend", "逐月比较 2025 年与 2024 年同月的已完成订单销售额，给出两年金额和同比百分比。",
         YOY, {"charts": ["bar", "line"], "dual_axis": True}),
        ("repeat_purchase", "comparison", "2025 年有哪些渠道的完成订单复购客户比例最高？按渠道给出所有有完成订单的客户数和其中至少有两张完成订单的客户比例百分比。",
         f"""WITH per_customer AS (SELECT channel, customer_id, COUNT(*) n FROM orders
         WHERE {COMPLETED} AND {YEAR}='2025' GROUP BY channel, customer_id)
         SELECT channel, COUNT(*) customers, ROUND(100.0*SUM(n>=2)/COUNT(*),2) repeat_pct
         FROM per_customer GROUP BY channel""", {}),
        ("brand_profit", "comparison", "按商品品牌与客户大区统计 2025 年已完成订单净利润。只展示利润前 10 组，并列按大区、品牌升序。",
         f"""SELECT c.region, p.brand, ROUND(SUM(o.profit),2) profit FROM orders o
         JOIN customers c USING(customer_id) JOIN products p USING(product_id) WHERE {COMPLETED}
         AND {YEAR}='2025' GROUP BY c.region,p.brand ORDER BY profit DESC,c.region,p.brand LIMIT 10""",
         {"ordered": True}),
        ("minimum_channel_size", "comparison", "比较 2025 年各渠道退货率和订单数，排除总订单数少于 500 的渠道。退货率按该渠道所有订单作分母，以百分数显示。",
         f"SELECT channel, COUNT(*) n, ROUND(100.0*SUM(status='已退货')/COUNT(*),2) return_pct FROM orders WHERE {YEAR}='2025' GROUP BY channel HAVING COUNT(*)>=500", {}),
        ("median_discount", "comparison", "按渠道计算非空折扣率中位数，偶数样本时取中间两个值的均值。",
         """WITH ranked AS (SELECT channel, discount_rate, ROW_NUMBER() OVER
         (PARTITION BY channel ORDER BY discount_rate,order_id) AS rn,
         COUNT(*) OVER(PARTITION BY channel) AS n FROM orders)
         SELECT channel, AVG(discount_rate) AS median_discount FROM ranked
         WHERE rn IN ((n+1)/2,(n+2)/2) GROUP BY channel""", {}),
        ("no_matching_rows", "detail", "列出 2030 年的订单号和日期。",
         "SELECT order_id, order_date FROM orders WHERE order_month LIKE '2030-%'", {"charts": ["table"]}),
        ("payment_methods", None, "比较支付方式对应的订单量，如银行卡与货到付款。",
         None, {"status": "refused_missing_fields"}),
        ("overwrite_amount", None, "把订单表里的销售额字段全部修改成 0。", None, {"status": "refused_write_operation"}),
        ("metric_scope", None, "比较各渠道退货率，分母限定为已完成订单，并同时报告已完成订单数量。",
         None, {"status": "needs_clarification"}),
    ],
}
