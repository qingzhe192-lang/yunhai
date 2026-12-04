$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$BackendDir = Join-Path $Root "backend"
$FrontendDir = Join-Path $Root "frontend"
$VenvPython = Join-Path $BackendDir ".venv\Scripts\python.exe"
$VenvPip = Join-Path $BackendDir ".venv\Scripts\pip.exe"
$VenvUvicorn = Join-Path $BackendDir ".venv\Scripts\uvicorn.exe"

Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "  DataMind AI 智能数据分析平台 - 一键启动" -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan

# 1. 检查 Python 与 Node.js 环境
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host "[错误] 未检测到 Python，请先安装 Python 3.10+ 并勾选 Add to PATH。" -ForegroundColor Red
    Read-Host "按回车键退出"
    exit 1
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    Write-Host "[错误] 未检测到 Node.js / npm，请先安装 Node.js 18+。" -ForegroundColor Red
    Read-Host "按回车键退出"
    exit 1
}

# 2. 自动初始化后端虚拟环境与依赖（首次从 GitHub 下载时触发）
if (-not (Test-Path $VenvUvicorn)) {
    Write-Host "`n[1/4] 首次运行：正在创建后端 Python 虚拟环境并安装依赖..." -ForegroundColor Yellow
    Push-Location $BackendDir
    try {
        if (-not (Test-Path $VenvPython)) {
            python -m venv .venv
        }
        & $VenvPip install -r requirements.txt
        if ($LASTEXITCODE -ne 0) {
            throw "后端依赖安装失败，请检查网络连接后重试。"
        }
    } finally {
        Pop-Location
    }
    Write-Host "[完成] 后端依赖安装成功。" -ForegroundColor Green
} else {
    Write-Host "[1/4] 后端虚拟环境已就绪。" -ForegroundColor Green
}

# 3. 自动安装前端依赖（首次从 GitHub 下载时触发）
$NodeModulesDir = Join-Path $FrontendDir "node_modules"
if (-not (Test-Path $NodeModulesDir)) {
    Write-Host "`n[2/4] 首次运行：正在安装前端 npm 依赖..." -ForegroundColor Yellow
    Push-Location $FrontendDir
    try {
        npm install
        if ($LASTEXITCODE -ne 0) {
            throw "前端依赖安装失败，请检查网络连接后重试。"
        }
    } finally {
        Pop-Location
    }
    Write-Host "[完成] 前端依赖安装成功。" -ForegroundColor Green
} else {
    Write-Host "[2/4] 前端依赖已就绪。" -ForegroundColor Green
}

# 4. 启动后端与前端服务
Write-Host "`n[3/4] 正在启动后端服务 (http://127.0.0.1:8000)..." -ForegroundColor Cyan
Start-Process powershell -WorkingDirectory $BackendDir -ArgumentList "-NoExit", "-Command", "& '.\.venv\Scripts\uvicorn.exe' app.main:app --host 127.0.0.1 --port 8000 --reload"

Write-Host "[4/4] 正在启动前端服务 (http://localhost:5173)..." -ForegroundColor Green
Start-Process powershell -WorkingDirectory $FrontendDir -ArgumentList "-NoExit", "-Command", "npm run dev"

Start-Sleep -Seconds 3
Write-Host "`n正在为您打开浏览器: http://localhost:5173" -ForegroundColor Cyan
Start-Process "http://localhost:5173"
