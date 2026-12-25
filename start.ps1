<#
.SYNOPSIS
    EduCode 面向课程作业的 AI 代码评审系统 — Windows PowerShell 一键启动入口

.DESCRIPTION
    自动定位 Python 3.11+（优先使用 backend\.venv\Scripts\python.exe），
    调用跨平台启动编排器 scripts\start_dev.py 一键完成：
    Docker / PostgreSQL 16 / educode-sandbox:alpine / Alembic 迁移 / 种子题库 / FastAPI (8000) / Vite (5173) 启动。

.EXAMPLE
    .\start.ps1
    .\start.ps1 --no-reload --no-seed
    .\start.ps1 --down
#>

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$StartScript = Join-Path $RepoRoot "scripts\start_dev.py"
$VenvPython = Join-Path $RepoRoot "backend\.venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $StartScript)) {
    Write-Error "未找到启动编排脚本: $StartScript"
    exit 1
}

if (Test-Path -LiteralPath $VenvPython) {
    & $VenvPython $StartScript @args
    exit $LASTEXITCODE
}

if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3 $StartScript @args
    exit $LASTEXITCODE
}

if (Get-Command python -ErrorAction SilentlyContinue) {
    & python $StartScript @args
    exit $LASTEXITCODE
}

Write-Error "未检测到 Python 3.11+，请先安装 Python 并将其加入系统 PATH。"
exit 1
