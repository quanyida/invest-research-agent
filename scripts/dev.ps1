# 一键启动本地开发环境：依赖容器 -> Python 依赖 -> 数据库初始化 -> API Service、Agent API、Agent Worker 三个进程
# 用法：.\scripts\dev.ps1
# 可选：-SkipDocker（已有 PostgreSQL/Redis）、-SkipInstall（依赖已装好）、-Port 8080
param(
    [switch]$SkipDocker,
    [switch]$SkipInstall,
    [int]$Port = 8000
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

# Agent Worker 从 services/agent-service 启动，仍需能导入仓库根目录的 packages。
$pythonPaths = @($root, (Join-Path $root 'services\agent-service'))
if ($env:PYTHONPATH) { $pythonPaths += $env:PYTHONPATH }
$env:PYTHONPATH = $pythonPaths -join ';'

if (-not (Test-Path '.env')) {
    Copy-Item '.env.example' '.env'
    Write-Host '已从 .env.example 创建 .env；需要问答时请填写 LLM_API_KEY。'
}

if (-not $SkipDocker) {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw '未找到 docker。请安装 Docker Desktop，或自行启动 PostgreSQL 后加 -SkipDocker。'
    }
    Write-Host '启动 PostgreSQL / Redis …'
    docker compose up -d postgres redis
    if ($LASTEXITCODE -ne 0) {
        throw 'docker compose 启动失败，请确认 Docker Desktop 正在运行。'
    }
}

$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
        throw '未找到 python。请安装 Python 3.12 并加入 PATH。'
    }
    Write-Host '创建虚拟环境 .venv …'
    python -m venv .venv
}

if (-not $SkipInstall) {
    Write-Host '安装/校验 Python 依赖 …'
    & $python -m pip install --disable-pip-version-check -q -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw '依赖安装失败。' }
}

Write-Host '初始化数据库（可重复执行）…'
& $python scripts\bootstrap_db.py
if ($LASTEXITCODE -ne 0) { throw '数据库初始化失败。' }

$nacosAddr = if ($env:NACOS_SERVER_ADDR) { $env:NACOS_SERVER_ADDR } else { '127.0.0.1:8848' }
Write-Host "Nacos 能力源：$nacosAddr（不可用时自动使用本地快照）"

Write-Host ''
Write-Host "API 地址：http://127.0.0.1:$Port/ui/"
Write-Host 'Agent 内部 API：http://127.0.0.1:8001/internal/v1'
Write-Host '按 Ctrl+C 停止（API、Agent API、Agent Worker 三个进程）。'

if (-not $env:API_SERVICE_URL) { $env:API_SERVICE_URL = "http://127.0.0.1:$Port" }
if (-not $env:AGENT_SERVICE_URL) { $env:AGENT_SERVICE_URL = 'http://127.0.0.1:8001' }
$agentLog = Join-Path $env:TEMP 'invest-agent-service.out.log'
$agentErr = Join-Path $env:TEMP 'invest-agent-service.err.log'
$agent = Start-Process -FilePath $python -ArgumentList @(
    '-m', 'uvicorn', 'agent_service.main:app', '--app-dir', 'services/agent-service',
    '--host', '127.0.0.1', '--port', '8001'
) -WindowStyle Hidden -PassThru -RedirectStandardOutput $agentLog -RedirectStandardError $agentErr

$workerLog = Join-Path $env:TEMP 'invest-agent-worker.out.log'
$workerErr = Join-Path $env:TEMP 'invest-agent-worker.err.log'
$worker = Start-Process -FilePath $python -ArgumentList @(
    '-m', 'agent_service.worker_main'
) -WorkingDirectory (Join-Path $root 'services\agent-service') -WindowStyle Hidden -PassThru -RedirectStandardOutput $workerLog -RedirectStandardError $workerErr

try {
    Start-Sleep -Seconds 2
    if ($agent.HasExited) {
        Write-Host "Agent Service 启动失败，查看日志：$agentErr"
    }
    if ($worker.HasExited) {
        Write-Host "Agent Worker 启动失败，查看日志：$workerErr"
    }
    & $python -m uvicorn api_service.main:app --app-dir services/api-service --host 127.0.0.1 --port $Port
} finally {
    if ($agent -and -not $agent.HasExited) {
        $agent.Kill()
    }
    if ($worker -and -not $worker.HasExited) {
        $worker.Kill()
    }
}
