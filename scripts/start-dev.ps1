# AgentWorkbench 一键启动（Windows PowerShell）。
# 顺序：基础设施预热(可选 docker) → LLM 派生 → 后端 uvicorn(:8000) → 前端 vite(:5173) → 健康探测。
# 日志：logs/*.log。停止：scripts/stop-dev.ps1。
# -Containers 切换为全容器模式（单镜像 docker compose，前端构建产物由后端托管）。
param([switch]$Containers)
$ErrorActionPreference = 'Continue'
# 说明：保持 Continue 而非 Stop。PowerShell 5.1 会把 native 命令（docker/npm 等）
# 写到 stderr 的普通警告当成终止错误，导致脚本中断。真正的失败点下方用
# $LASTEXITCODE 显式检查 + throw 兜底，不依赖 EAP=Stop。
# 清理大小写重复的代理变量：本机若同时存在 HTTPS_PROXY 与 https_proxy，
# .NET 构造进程环境字典时会因大小写冲突让 Start-Process 抛"已添加项"异常。
foreach ($n in @('http_proxy','https_proxy','no_proxy','HTTP_PROXY','HTTPS_PROXY','NO_PROXY','ALL_PROXY','all_proxy')) {
  [Environment]::SetEnvironmentVariable($n, $null, 'Process')
}
$root = Split-Path -Parent $PSScriptRoot
$logs = Join-Path $root 'logs'
New-Item -ItemType Directory -Force -Path $logs | Out-Null

function Test-Ready([string] $url) {
  try {
    Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop | Out-Null
    return $true
  } catch {
    return $false
  }
}

# LLM 派生（可选）。显式设置 AW_LLM_* 时直接使用；未设置而其厂商密钥已在环境里时
# 按该厂商派生，免得每次手工导出。密钥只留在进程环境，不写入仓库与磁盘；两者都没有时
# 走 MockProvider 离线跑通链路（不调真实模型）。优先级：DASHSCOPE > DEEPSEEK。
# 必须放在 -Containers 分支之前：compose 只在 up 时插值 AW_LLM_*，return 之后再派生
# 会让全容器模式的容器拿到空配置（宿主机模式则继承了本进程环境）。
if ($null -eq $env:AW_LLM_API_KEY) {
  if ($env:DASHSCOPE_API_KEY) {
    if ($null -eq $env:AW_LLM_BASE_URL) { $env:AW_LLM_BASE_URL = 'https://dashscope.aliyuncs.com/compatible-mode/v1' }
    $env:AW_LLM_API_KEY = $env:DASHSCOPE_API_KEY
    if ($null -eq $env:AW_LLM_MODEL) { $env:AW_LLM_MODEL = 'qwen-plus' }
    if ($null -eq $env:AW_LLM_PROVIDER) { $env:AW_LLM_PROVIDER = 'openai' }
  } elseif ($env:DEEPSEEK_API_KEY) {
    if ($null -eq $env:AW_LLM_BASE_URL) { $env:AW_LLM_BASE_URL = 'https://api.deepseek.com/v1' }
    $env:AW_LLM_API_KEY = $env:DEEPSEEK_API_KEY
    if ($null -eq $env:AW_LLM_MODEL) { $env:AW_LLM_MODEL = 'deepseek-chat' }
    if ($null -eq $env:AW_LLM_PROVIDER) { $env:AW_LLM_PROVIDER = 'openai' }
  }
}

# 全容器模式——单镜像交付（HYG-03）：前端 npm build 产物由后端 FastAPI 托管，
# 一个容器提供 API + 看板，不依赖本机 Python venv / Node。
if ($Containers) {
  Write-Host '==> [1/2] -Containers：全容器模式，docker compose 起应用层'
  # Compose 绑定 0.0.0.0，必须携带 AW_API_KEY（C-G-001）；未配置时生成本次运行专用密钥。
  if (-not $env:AW_API_KEY) {
    $env:AW_API_KEY = 'awb-' + [guid]::NewGuid().ToString('N')
    Write-Host ('    未设置 AW_API_KEY，已生成本次运行专用密钥：{0}' -f $env:AW_API_KEY)
  }
  # 对外绑定默认拒绝无 LLM key 启动；离线演示需显式允许 mock（真实 key 存在时不设置）。
  if (-not $env:AW_LLM_API_KEY -and -not $env:AW_ALLOW_MOCK) {
    $env:AW_ALLOW_MOCK = 'true'
    Write-Host '    未配置 AW_LLM_API_KEY：已设置 AW_ALLOW_MOCK=true，容器使用离线 MockProvider'
  }
  docker compose -f (Join-Path $root 'ops/docker-compose.yml') up -d --build
  if ($LASTEXITCODE -ne 0) { throw 'docker compose up (app) failed — 请先启动 Docker Desktop' }
  Write-Host '==> [2/2] 等待容器后端就绪（/readyz）'
  $composeReady = $false
  foreach ($i in 1..45) {
    if (Test-Ready 'http://127.0.0.1:8000/readyz') { $composeReady = $true; break }
    Start-Sleep -Seconds 2
  }
  if ($composeReady) {
    Write-Host '    容器后端就绪'
    Write-Host '==> 看板 http://127.0.0.1:8000 （前端已由后端托管，无需单独 dev server）'
    Write-Host '==> API 密钥已设置；浏览器首次 401 时输入上面的 AW_API_KEY'
    return
  }
  docker compose -f (Join-Path $root 'ops/docker-compose.yml') ps
  docker compose -f (Join-Path $root 'ops/docker-compose.yml') logs --tail=80 app
  throw '容器模式未在 90s 内就绪（见上方 compose ps/logs）— exit 1'
}

# 先停掉上一次的服务：Windows 上运行中的 python/vite 会占用端口，直接重启会 Address in use。
Write-Host '==> [0/5] 停掉在跑的服务（避免端口占用）'
& (Join-Path $PSScriptRoot 'stop-dev.ps1') -Quiet

# 后端依赖：本地模式下走 uv 安装的 venv；缺 .venv 时提示先 make install。
$venvPy = Join-Path $root '.venv/Scripts/python.exe'
if (-not (Test-Path $venvPy)) {
  throw '未找到 .venv，请先在项目根执行：uv sync 或 make install（见 README.md）'
}

Write-Host '==> [1/5] 后端 uvicorn :8000'
$apiProc = Start-Process -FilePath $venvPy -WorkingDirectory $root `
  -ArgumentList '-m','uvicorn','--factory','agent_workbench.api.main:create_app','--host','127.0.0.1','--port','8000','--no-proxy-headers' `
  -RedirectStandardOutput (Join-Path $logs 'api.out.log') `
  -RedirectStandardError (Join-Path $logs 'api.err.log') -WindowStyle Hidden -PassThru
$apiProc.Id | Out-File -FilePath (Join-Path $logs 'api.pid') -Encoding ascii

# 沙箱镜像预热（可选）：与 app 使用同一 AW_SANDBOX_IMAGE；Compose 变量插值需要
# AW_API_KEY 存在，此处临时占位（只 up sandbox-image，不启动 app）。
Write-Host '==> [2/5] 沙箱镜像预热（可选，docker 不可用则跳过）'
$prevApiKey = $env:AW_API_KEY
$env:AW_API_KEY = 'warmup-placeholder'
docker compose -f (Join-Path $root 'ops/docker-compose.yml') --profile warmup up sandbox-image 2>$null | Out-Null
if ($null -eq $prevApiKey) { $env:AW_API_KEY = $null } else { $env:AW_API_KEY = $prevApiKey }
Write-Host '    sandbox image warmup skipped/done'

Write-Host '==> [3/5] 前端 vite :5173'
$feProc = Start-Process -FilePath 'cmd.exe' -WorkingDirectory (Join-Path $root 'frontend') `
  -ArgumentList '/c','npm','run','dev' `
  -RedirectStandardOutput (Join-Path $logs 'frontend.out.log') `
  -RedirectStandardError (Join-Path $logs 'frontend.err.log') -WindowStyle Hidden -PassThru
$feProc.Id | Out-File -FilePath (Join-Path $logs 'frontend.pid') -Encoding ascii

Write-Host '==> [4/5] 等待后端就绪'
# 探 /readyz（OBS-03）：依赖就绪 = DB 可写 + 总线 writer 存活，失败返回 503。
# Test-Ready 必须带 -UseBasicParsing：Windows PowerShell 5.1 默认走 IE DOM 解析，
# 非交互模式下一律抛错，探测会永远判不成就绪。
$readyTimer = [Diagnostics.Stopwatch]::StartNew()
$apiReady = $false
foreach ($i in 1..30) {
  if (Test-Ready 'http://127.0.0.1:8000/readyz') { $apiReady = $true; break }
  Start-Sleep -Seconds 2
}
if ($apiReady) {
  Write-Host ("    后端就绪（{0:N1}s）" -f $readyTimer.Elapsed.TotalSeconds)
} else {
  Get-Content (Join-Path $logs 'api.err.log') -Tail 50 -ErrorAction SilentlyContinue
  throw '后端未在 60s 内就绪（上方为 api.err.log 尾部）— exit 1'
}

Write-Host ''
Write-Host 'AgentWorkbench 已启动：'
Write-Host '  前端        http://127.0.0.1:5173'
Write-Host '  后端 API    http://127.0.0.1:8000'
if ($env:AW_LLM_API_KEY) {
  Write-Host ('  真实模型    {0}（{1}）' -f $env:AW_LLM_MODEL, $env:AW_LLM_PROVIDER)
} else {
  Write-Host '  模型        mock（未配置 AW_LLM_*，离线跑通链路）'
}
Write-Host '  停止        scripts/stop-dev.ps1'
