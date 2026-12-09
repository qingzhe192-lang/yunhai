# DataMind AI — 智能数据分析平台

基于 **FastAPI + React + TypeScript + Tailwind CSS + ECharts + sqlglot** 构建的透明可控 AI Agent 数据分析平台。

## 已实现核心功能矩阵

### 一、12 项 AI 核心能力链路
1. **分析意图识别**：识别分析类型（趋势/对比/排行/占比/诊断/关联/明细）、指标、维度、时间范围与过滤条件，输出精准改写目标。
2. **Agent 分析计划生成**：结合多表 Schema 与历史上下文拆解为 1~3 个递进式分析步骤。
3. **Text-to-SQL**：逐步骤生成标准只读 SQLite SQL 查询（支持外部 OpenAI 兼容模型 + 内置高精度分析引擎）。
4. **SQL 安全校验**：基于 `sqlglot` AST 解析，拦截 DML/DDL/系统表与分号多语句注入，校验数据集表白名单并自动注入 `LIMIT` 防溢出。
5. **SQL 执行失败自动纠错**：在只读 SQLite (`?mode=ro`) 沙箱执行，若失败自动携带报错日志与 Schema 修复重写并重试（最多 3 次），前端完整呈现历次尝试轨迹。
6. **查询结果摘要压缩**：自动统计行列规模、数值列求和/均值/极值/中位数及代表性样本行，压缩上下文体积。
7. **图表类型推荐**：综合时间/分类/数值列特征与意图语义推荐最佳图表（折线/面积/柱状/条形/饼图/散点/KPI卡），支持前端一键切换。
8. **AI 数据解读**：基于压缩统计结果输出业务核心结论、量化发现与可落地建议。
9. **推荐追问**：生成 3~4 条探索性追问，点击可填入输入框或一键直发下一轮。
10. **多轮会话归档**：支持同一专题多轮追问上下文记忆，以及新建、重命名、归档/恢复、删除会话。
11. **Agent 执行步骤追踪**：全程 SSE 实时推送每个 Stage 的执行状态、耗时(ms)与结构化详情。
12. **分析报告生成**：将多轮分析结论、内嵌图表与 SQL 审计附录一键汇总为结构化报告，支持历史查看与 Markdown 导出。

### 二、用户端业务模块
- **认证与账号中心**：注册、登录（JWT）、个人资料编辑、自定义 LLM API 配置（支持 OpenAI / DeepSeek / 通义千问等）、修改密码。
- **数据集中心**：预置 3 套多表业务数据集（电商全渠道销售、SaaS 增长与留存、零售供应链与库存），支持 Schema 预览、样本浏览及上传 `.csv` 自动建表。
- **体验账号**：用户名 `demo`，密码 `demo123456`

## 训练与评测

使用合成订单、参考 SQL 和 DWD 标准结果衡量分析链路的正确性。[训练集、验证集和留出测试说明](backend/tests/benchmark/README.md)

## 快速启动

### 方式一：Windows 一键自动安装并启动（推荐）
从 GitHub 下载 ZIP 解压或 `git clone` 后，**直接双击项目根目录的 `start.bat`**（或在 PowerShell 运行 `.\start.ps1`）：
- 首次运行会自动检测并创建 `backend\.venv`、安装 Python 依赖与前端 `node_modules`；
- 自动启动后端（`8000`）和前端（`5173`）服务，并自动打开浏览器 `http://localhost:5173`。

> 前置环境要求：本机已安装 **Python 3.10+** 与 **Node.js 18+**。

### 方式二：手动命令行启动
```powershell
# 1. 首次安装后端依赖并启动 (http://127.0.0.1:8000)
cd backend
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000

# 2. 新开终端安装前端依赖并启动 (http://localhost:5173)
cd frontend
npm install
npm run dev
```
