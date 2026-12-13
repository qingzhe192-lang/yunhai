# DataMind AI 训练、验证与留出评测

## 数据与用途

基准默认生成 110,000 条合成零售订单，附带商品、客户维度表。同一随机种子可复现。数据和问题同时划分，训练集使用 2023 年订单，验证和留出评测共用独立的 2024–2025 年订单。三个集合的业务题族各自独立。

| 集合 | 问题数 | 用途 |
| --- | ---: | --- |
| 训练 | 10 | 用标准 SQL、结果和拒答示例调整提示词、少样本示例或规则 |
| 验证 | 6 | 检查指定表、聚合口径、多轮总结、只读边界，比较每次改动前后 |
| 测试 | 9 | 检查跨年同比、复购、跨表排行、样本阈值、空结果、拒答和口径澄清 |

训练案例使用中立 JSONL 格式，包含问题、意图及可计算题的 SQLite 标准答案，适合平台迭代或进一步转换为模型微调格式。评测脚本通过正常分析 API 运行内置引擎，只向平台提交题面和必要的会话上下文。所有带意图标签的题都单独核对意图。计算题要求每步 SQL 执行成功，且至少一步与标准结果匹配。按结果行、列顺序和数值核对，忽略 SQL 文本和结果别名。有排序要求的题同时检查行顺序。拒答和总结题检查状态及无 SQL 步骤。

另附 model_orders.csv、model_payments.csv 和 modeling_cases.json。3 个 DWD 场景检查空关联键、完全重复行、去空白、一对多膨胀、LEFT/INNER 行数、保留最新和预聚合金额。项目回归测试会自动导入这两张源表并核对结果。

## 生成与复测

在项目根目录打开 PowerShell，使用一个新的输出目录。

~~~powershell
cd backend
.\.venv\Scripts\python.exe -m tests.benchmark.generate_benchmark .\data\benchmark
.\.venv\Scripts\python.exe -m tests.benchmark.evaluate .\data\benchmark --split validation
.\.venv\Scripts\python.exe -m tests.benchmark.evaluate .\data\benchmark --split test
.\.venv\Scripts\python.exe -m pytest -q
~~~

评测 CLI 支持 --report 将逐题成绩保存为 UTF-8 JSON。未全部通过时返回退出码 1。评测与回归都使用临时平台数据库。手动使用平台时，上传同一分组的 orders、customers、products 三个 CSV。需要跨表分析时，在建模页用 customer_id 和 product_id 创建联合数据集。

本次只运行内置引擎。结果准确率与 SQL 执行率分别计分，图表和修复检查只统计有相应要求的题。本组评测题已用于开发回归。更换 --seed 可检查新订单数据上的一致性，评估新问题的泛化表现还需要独立题目。中文上传和建模回归见 tests/test_order_imports.py，覆盖渠道筛选、订单唯一性、关联类型与空基期等情况。
