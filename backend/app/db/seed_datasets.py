import json
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from app.core.config import DATASETS_DIR
from app.core.security import hash_password
from app.db.models import Dataset, User


def inspect_sqlite_schema(db_path: Path, table_descriptions: Dict[str, str] = None, col_descriptions: Dict[str, Dict[str, str]] = None) -> tuple[List[Dict[str, Any]], int]:
    """扫描 SQLite 数据库并提取完整表结构、列类型、样例值及总行数。"""
    table_descriptions = table_descriptions or {}
    col_descriptions = col_descriptions or {}
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    tables = [
        row["name"]
        for row in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]

    schema_list: List[Dict[str, Any]] = []
    total_rows = 0

    for tbl in tables:
        cnt = cur.execute(f'SELECT COUNT(*) AS c FROM "{tbl}"').fetchone()["c"]
        total_rows += cnt
        cols_info = cur.execute(f'PRAGMA table_info("{tbl}")').fetchall()
        sample_rows = [dict(r) for r in cur.execute(f'SELECT * FROM "{tbl}" LIMIT 3').fetchall()]
        columns = []
        for c in cols_info:
            col_name = c["name"]
            samples = [r.get(col_name) for r in sample_rows if r.get(col_name) is not None][:3]
            columns.append(
                {
                    "name": col_name,
                    "type": c["type"] or "TEXT",
                    "primary_key": bool(c["pk"]),
                    "description": col_descriptions.get(tbl, {}).get(col_name, ""),
                    "sample_values": samples,
                }
            )
        schema_list.append(
            {
                "table_name": tbl,
                "description": table_descriptions.get(tbl, ""),
                "row_count": cnt,
                "columns": columns,
            }
        )

    conn.close()
    return schema_list, total_rows


def _build_ecommerce_db(db_path: Path) -> tuple[List[Dict[str, Any]], int]:
    if db_path.exists():
        db_path.unlink()
    rng = random.Random(202601)
    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE products (
            product_id INTEGER PRIMARY KEY,
            product_name TEXT NOT NULL,
            category TEXT NOT NULL,
            brand TEXT NOT NULL,
            cost_price REAL NOT NULL,
            unit_price REAL NOT NULL
        );

        CREATE TABLE customers (
            customer_id INTEGER PRIMARY KEY,
            customer_name TEXT NOT NULL,
            city TEXT NOT NULL,
            region TEXT NOT NULL,
            member_level TEXT NOT NULL,
            register_date TEXT NOT NULL
        );

        CREATE TABLE orders (
            order_id INTEGER PRIMARY KEY,
            order_date TEXT NOT NULL,
            order_month TEXT NOT NULL,
            customer_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            channel TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            unit_price REAL NOT NULL,
            discount_rate REAL NOT NULL,
            revenue REAL NOT NULL,
            profit REAL NOT NULL,
            status TEXT NOT NULL
        );
        """
    )

    products_data = [
        (1, "星耀 Pro 无线降噪耳机", "数码影音", "声浪科技", 420.0, 899.0),
        (2, "极光 4K 护眼显示器", "电脑办公", "视界智造", 1280.0, 2299.0),
        (3, "云朵轻音空气净化器", "智能家居", "净界生活", 650.0, 1399.0),
        (4, "轻羽超薄机械键盘", "电脑办公", "键客工坊", 210.0, 499.0),
        (5, "智控变频扫拖机器人", "智能家居", "净界生活", 1600.0, 2999.0),
        (6, "钛金运动智能手表", "数码影音", "声浪科技", 680.0, 1499.0),
        (7, "恒温手冲咖啡机", "品质厨电", "醇香实验室", 490.0, 1099.0),
        (8, "全自动破壁料理机", "品质厨电", "醇香实验室", 340.0, 769.0),
        (9, "便携高速固态硬盘 2TB", "电脑办公", "视界智造", 460.0, 929.0),
        (10, "全景云台智能摄像头", "智能家居", "安护科技", 145.0, 329.0),
        (11, "旗舰折叠蓝牙音箱", "数码影音", "声浪科技", 260.0, 599.0),
        (12, "零重力护腰人体工学椅", "家居办公", "舒坐优品", 920.0, 1899.0),
    ]
    cur.executemany("INSERT INTO products VALUES (?,?,?,?,?,?)", products_data)

    region_cities = [
        ("华东", ["上海", "杭州", "南京", "苏州"]),
        ("华南", ["深圳", "广州", "佛山"]),
        ("华北", ["北京", "天津", "青岛"]),
        ("西南", ["成都", "重庆"]),
        ("华中", ["武汉", "长沙"]),
    ]
    member_levels = ["普通会员", "银卡会员", "金卡会员", "黑金会员"]
    level_weights = [0.42, 0.28, 0.20, 0.10]

    customers_data = []
    for cid in range(1, 221):
        region, cities = rng.choices(region_cities, weights=[0.34, 0.24, 0.20, 0.12, 0.10])[0]
        city = rng.choice(cities)
        level = rng.choices(member_levels, weights=level_weights)[0]
        reg_day = date(2024, 1, 1) + timedelta(days=rng.randint(0, 620))
        customers_data.append((cid, f"客户_{cid:03d}", city, region, level, reg_day.isoformat()))
    cur.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?)", customers_data)

    channels = ["官方App", "微信小程序", "天猫旗舰店", "抖音直播", "京东自营"]
    channel_weights = [0.27, 0.22, 0.23, 0.16, 0.12]
    month_seasonality = {
        1: 0.92, 2: 0.80, 3: 0.96, 4: 1.00, 5: 1.08, 6: 1.38,
        7: 1.02, 8: 1.05, 9: 1.12, 10: 1.18, 11: 1.62, 12: 1.34,
    }

    orders_data = []
    oid = 1
    for month in range(1, 13):
        base_orders = int(170 * month_seasonality[month])
        for _ in range(base_orders):
            day = rng.randint(1, 28)
            order_dt = date(2025, month, day)
            order_month = f"2025-{month:02d}"
            cid = rng.randint(1, 220)
            prod = rng.choice(products_data)
            pid, _, _, _, cost_price, unit_price = prod
            channel = rng.choices(channels, weights=channel_weights)[0]
            qty = rng.choices([1, 2, 3, 4], weights=[0.65, 0.22, 0.09, 0.04])[0]

            # 大促及直播渠道更高折扣
            if month in (6, 11):
                discount = round(rng.uniform(0.12, 0.24), 2)
            elif channel == "抖音直播":
                discount = round(rng.uniform(0.10, 0.22), 2)
            else:
                discount = round(rng.uniform(0.0, 0.10), 2)

            # 8月抖音直播发生异常高折扣促销导致利润偏低，便于AI异常发现
            if month == 8 and channel == "抖音直播":
                discount = round(rng.uniform(0.28, 0.36), 2)

            revenue = round(unit_price * qty * (1 - discount), 2)
            profit = round(revenue - cost_price * qty - revenue * 0.05, 2)
            status_weights = [0.89, 0.06, 0.05] if channel != "抖音直播" else [0.81, 0.13, 0.06]
            status = rng.choices(["已完成", "已退货", "已取消"], weights=status_weights)[0]
            if status != "已完成":
                profit = round(-cost_price * 0.08, 2)

            orders_data.append(
                (oid, order_dt.isoformat(), order_month, cid, pid, channel, qty, unit_price, discount, revenue, profit, status)
            )
            oid += 1

    cur.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", orders_data)
    conn.commit()
    conn.close()

    table_desc = {
        "products": "商品主数据表，记录商品品类、品牌、成本价与销售单价",
        "customers": "客户档案表，记录客户所在城市、大区与会员等级",
        "orders": "订单销售明细表，记录2025年全渠道订单金额、折扣、利润及状态",
    }
    col_desc = {
        "products": {
            "product_id": "商品ID", "product_name": "商品名称", "category": "商品品类",
            "brand": "品牌", "cost_price": "单位成本(元)", "unit_price": "标价(元)",
        },
        "customers": {
            "customer_id": "客户ID", "customer_name": "客户名称", "city": "城市",
            "region": "所属大区", "member_level": "会员等级", "register_date": "注册日期",
        },
        "orders": {
            "order_id": "订单ID", "order_date": "下单日期", "order_month": "下单月份(YYYY-MM)",
            "customer_id": "客户ID", "product_id": "商品ID", "channel": "销售渠道",
            "quantity": "购买数量", "unit_price": "商品单价", "discount_rate": "折扣率",
            "revenue": "实付销售额(元)", "profit": "订单净利润(元)", "status": "订单状态(已完成/已退货/已取消)",
        },
    }
    return inspect_sqlite_schema(db_path, table_desc, col_desc)


def _build_saas_db(db_path: Path) -> tuple[List[Dict[str, Any]], int]:
    if db_path.exists():
        db_path.unlink()
    rng = random.Random(202602)
    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE accounts (
            account_id INTEGER PRIMARY KEY,
            company_name TEXT NOT NULL,
            industry TEXT NOT NULL,
            company_size TEXT NOT NULL,
            plan_tier TEXT NOT NULL,
            signup_month TEXT NOT NULL,
            region TEXT NOT NULL
        );

        CREATE TABLE monthly_subscriptions (
            sub_id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL,
            billing_month TEXT NOT NULL,
            plan_tier TEXT NOT NULL,
            mrr REAL NOT NULL,
            active_users INTEGER NOT NULL,
            api_calls INTEGER NOT NULL,
            nps_score INTEGER NOT NULL,
            churned INTEGER NOT NULL
        );
        """
    )

    industries = ["互联网科技", "金融服务", "智能制造", "新零售", "医疗健康", "在线教育"]
    sizes = ["初创(<50人)", "成长(50-200人)", "中大型(200-1000人)", "大型企业(1000+人)"]
    tiers = ["基础版", "专业版", "旗舰版"]
    tier_mrr = {"基础版": 1200.0, "专业版": 4800.0, "旗舰版": 14500.0}
    regions = ["华东", "华北", "华南", "西南"]

    accounts_data = []
    for aid in range(1, 161):
        industry = rng.choice(industries)
        size = rng.choices(sizes, weights=[0.30, 0.35, 0.23, 0.12])[0]
        if size == "大型企业(1000+人)":
            tier = rng.choices(tiers, weights=[0.05, 0.30, 0.65])[0]
        elif size == "中大型(200-1000人)":
            tier = rng.choices(tiers, weights=[0.15, 0.55, 0.30])[0]
        else:
            tier = rng.choices(tiers, weights=[0.52, 0.38, 0.10])[0]
        signup_m = rng.randint(1, 9)
        region = rng.choices(regions, weights=[0.38, 0.28, 0.22, 0.12])[0]
        accounts_data.append((aid, f"{industry[:2]}智联企业_{aid:03d}", industry, size, tier, f"2025-{signup_m:02d}", region))
    cur.executemany("INSERT INTO accounts VALUES (?,?,?,?,?,?,?)", accounts_data)

    subs_data = []
    sid = 1
    for acc in accounts_data:
        aid, _, industry, _, tier, signup_month, _ = acc
        start_m = int(signup_month.split("-")[1])
        active = True
        for m in range(start_m, 13):
            if not active:
                break
            base_mrr = tier_mrr[tier] * rng.uniform(0.95, 1.18)
            # 随月份自然增购
            mrr = round(base_mrr * (1 + (m - start_m) * 0.025), 2)
            active_users = int(rng.randint(8, 35) * (1 if tier == "基础版" else 3 if tier == "专业版" else 8))
            api_calls = active_users * rng.randint(180, 650)
            churn_prob = 0.055 if tier == "基础版" else 0.028 if tier == "专业版" else 0.012
            if industry == "在线教育" and m >= 9:
                churn_prob += 0.05
            churned = 1 if (m > start_m and rng.random() < churn_prob) else 0
            nps = rng.randint(4, 6) if churned else rng.randint(7, 10)
            subs_data.append((sid, aid, f"2025-{m:02d}", tier, mrr, active_users, api_calls, nps, churned))
            sid += 1
            if churned:
                active = False

    cur.executemany("INSERT INTO monthly_subscriptions VALUES (?,?,?,?,?,?,?,?,?)", subs_data)
    conn.commit()
    conn.close()

    table_desc = {
        "accounts": "SaaS 企业客户主表，记录行业、规模、版本等级与注册月份",
        "monthly_subscriptions": "月度订阅与活跃账单表，记录MRR月经常性收入、活跃人数、API调用量与流失标记",
    }
    col_desc = {
        "accounts": {
            "account_id": "企业客户ID", "company_name": "企业名称", "industry": "所属行业",
            "company_size": "企业规模", "plan_tier": "订阅套餐等级", "signup_month": "签约月份", "region": "大区",
        },
        "monthly_subscriptions": {
            "sub_id": "账单ID", "account_id": "企业客户ID", "billing_month": "账单月份(YYYY-MM)",
            "plan_tier": "当月套餐", "mrr": "月经常性收入MRR(元)", "active_users": "月活跃席位数",
            "api_calls": "月API调用次数", "nps_score": "客户NPS评分(1-10)", "churned": "是否当月流失(1=流失,0=留存)",
        },
    }
    return inspect_sqlite_schema(db_path, table_desc, col_desc)


def _build_supply_chain_db(db_path: Path) -> tuple[List[Dict[str, Any]], int]:
    if db_path.exists():
        db_path.unlink()
    rng = random.Random(202603)
    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE stores (
            store_id INTEGER PRIMARY KEY,
            store_name TEXT NOT NULL,
            city TEXT NOT NULL,
            region TEXT NOT NULL,
            store_type TEXT NOT NULL
        );

        CREATE TABLE inventory_records (
            record_id INTEGER PRIMARY KEY,
            record_month TEXT NOT NULL,
            store_id INTEGER NOT NULL,
            sku_code TEXT NOT NULL,
            product_name TEXT NOT NULL,
            category TEXT NOT NULL,
            stock_qty INTEGER NOT NULL,
            safety_stock INTEGER NOT NULL,
            sales_qty INTEGER NOT NULL,
            sales_amount REAL NOT NULL,
            stockout_days INTEGER NOT NULL,
            warehouse_cost REAL NOT NULL
        );
        """
    )

    stores_data = [
        (1, "上海静安旗舰店", "上海", "华东", "旗舰店"),
        (2, "杭州西湖中心店", "杭州", "华东", "标准店"),
        (3, "北京国贸旗舰店", "北京", "华北", "旗舰店"),
        (4, "深圳福田体验店", "深圳", "华南", "旗舰店"),
        (5, "广州天河标准店", "广州", "华南", "标准店"),
        (6, "成都春熙路店", "成都", "西南", "标准店"),
        (7, "武汉光谷精选店", "武汉", "华中", "社区店"),
        (8, "南京新街口店", "南京", "华东", "社区店"),
    ]
    cur.executemany("INSERT INTO stores VALUES (?,?,?,?,?)", stores_data)

    skus = [
        ("SKU-101", "有机冷萃拿铁礼盒", "饮品酒水", 128.0),
        ("SKU-102", "高端坚果每日组合", "休闲零食", 89.0),
        ("SKU-103", "天然植物洗衣凝珠", "个护日化", 68.0),
        ("SKU-104", "低温鲜萃果汁 1L", "生鲜乳品", 32.0),
        ("SKU-105", "手工艺陶瓷保温杯", "家居百货", 159.0),
        ("SKU-106", "低糖高蛋白燕麦片", "休闲零食", 56.0),
        ("SKU-107", "氨基酸温和洁面乳", "个护日化", 95.0),
        ("SKU-108", "进口全脂巴氏鲜奶", "生鲜乳品", 45.0),
    ]

    records = []
    rid = 1
    for m in range(1, 13):
        month_str = f"2025-{m:02d}"
        for st in stores_data:
            sid, _, _, _, st_type = st
            scale = 1.45 if st_type == "旗舰店" else 1.0 if st_type == "标准店" else 0.72
            for sku_code, pname, cat, price in skus:
                safety = int(rng.randint(60, 120) * scale)
                stock = int(safety * rng.uniform(0.55, 2.1))
                sales_qty = int(rng.randint(55, 190) * scale * (1.25 if m in (6, 11, 12) else 1.0))
                stockout = rng.randint(2, 9) if stock < safety else rng.choices([0, 1], weights=[0.88, 0.12])[0]
                sales_amt = round(sales_qty * price, 2)
                wh_cost = round(stock * price * 0.038, 2)
                records.append((rid, month_str, sid, sku_code, pname, cat, stock, safety, sales_qty, sales_amt, stockout, wh_cost))
                rid += 1

    cur.executemany("INSERT INTO inventory_records VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", records)
    conn.commit()
    conn.close()

    table_desc = {
        "stores": "零售门店基础信息表",
        "inventory_records": "门店月度SKU库存、销售、缺货天数与仓储成本流水表",
    }
    col_desc = {
        "stores": {
            "store_id": "门店ID", "store_name": "门店名称", "city": "城市",
            "region": "大区", "store_type": "门店类型(旗舰店/标准店/社区店)",
        },
        "inventory_records": {
            "record_id": "记录ID", "record_month": "月份(YYYY-MM)", "store_id": "门店ID",
            "sku_code": "SKU编码", "product_name": "商品名称", "category": "品类",
            "stock_qty": "期末库存件数", "safety_stock": "安全库存阈值", "sales_qty": "月销量(件)",
            "sales_amount": "月销售额(元)", "stockout_days": "当月缺货天数", "warehouse_cost": "月仓储成本(元)",
        },
    }
    return inspect_sqlite_schema(db_path, table_desc, col_desc)


def seed_initial_data(db: Session) -> None:
    """初始化默认体验账号与3套预置数据集（幂等）。"""
    demo_user = db.query(User).filter(User.username == "demo").first()
    if not demo_user:
        demo_user = User(
            username="demo",
            email="demo@datamind.ai",
            password_hash=hash_password("demo123456"),
            full_name="林知行",
            department="商业智能与数据分析部",
            bio="专注于电商增长与经营指标洞察的数据分析师。",
        )
        db.add(demo_user)
        db.commit()

    builtin_specs = [
        {
            "slug": "ecommerce_sales",
            "name": "电商全渠道销售数据集",
            "category": "电商零售",
            "description": "涵盖2025年全年商品、客户、多渠道订单销售与利润数据，适合做月度趋势、渠道对比、品类盈利能力及退货异常分析。",
            "builder": _build_ecommerce_db,
            "sample_questions": [
                "分析2025年各月销售额和净利润的变化趋势，并找出表现突出的月份",
                "对比各销售渠道的销售额、净利润和平均折扣率，看哪个渠道盈利能力最强",
                "统计各商品品类的销售额占比和退货率，找出Top 5热销商品",
                "分析各大区不同会员等级的消费贡献与客单价差异",
            ],
        },
        {
            "slug": "saas_growth",
            "name": "SaaS 产品增长与留存数据集",
            "category": "SaaS运营",
            "description": "包含160家企业客户档案及2025年月度订阅MRR、活跃席位、API调用量与客户流失数据，适合订阅增长与流失归因分析。",
            "builder": _build_saas_db,
            "sample_questions": [
                "分析2025年各月MRR收入和活跃企业客户数的增长趋势",
                "对比不同行业和套餐等级的MRR贡献与平均流失率",
                "查看流失客户与留存客户在活跃席位和NPS评分上的差异",
                "按大区统计企业客户分布与旗舰版客户占比",
            ],
        },
        {
            "slug": "retail_supply_chain",
            "name": "零售供应链与库存数据集",
            "category": "供应链管理",
            "description": "涵盖8家区域门店与核心SKU的月度库存、安全库存、销量、缺货天数和仓储成本数据，适合库存健康度与缺货诊断。",
            "builder": _build_supply_chain_db,
            "sample_questions": [
                "分析各门店的月度总销售额、平均缺货天数和仓储成本",
                "找出缺货天数最多和库存低于安全库存风险最高的商品品类",
                "对比不同门店类型（旗舰店/标准店/社区店）的销售额与库存效率",
                "查看2025年各月总销量和仓储成本的变化趋势",
            ],
        },
    ]

    for spec in builtin_specs:
        existing = db.query(Dataset).filter(Dataset.slug == spec["slug"]).first()
        db_file = DATASETS_DIR / f"{spec['slug']}.db"
        if existing and db_file.exists():
            continue

        schema_list, total_rows = spec["builder"](db_file)
        if existing:
            existing.db_path = str(db_file)
            existing.schema_json = json.dumps(schema_list, ensure_ascii=False)
            existing.row_count = total_rows
            existing.table_count = len(schema_list)
        else:
            ds = Dataset(
                name=spec["name"],
                slug=spec["slug"],
                description=spec["description"],
                category=spec["category"],
                db_path=str(db_file),
                schema_json=json.dumps(schema_list, ensure_ascii=False),
                sample_questions_json=json.dumps(spec["sample_questions"], ensure_ascii=False),
                row_count=total_rows,
                table_count=len(schema_list),
                is_builtin=True,
                owner_id=None,
            )
            db.add(ds)
    db.commit()
