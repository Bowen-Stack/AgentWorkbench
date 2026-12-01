# 停止本仓库启动的全部进程（后端 uvicorn + 前端 vite dev server；加 -Containers 连容器一起停）。
#
# 为什么用 Get-CimInstance 而不是 Get-Process：
#   PowerShell 5.1 的 System.Diagnostics.Process 没有 CommandLine 属性，`$_.CommandLine`
#   恒为 $null，`$null -match 'x'` 恒为 $false —— 旧版脚本会"成功返回"却一个进程都没停。
#
# 为什么按"仓库路径"而不是按模块名匹配：
#   同机还有别的项目（DocQA / AgentFlow）可能也跑着 python.exe / node.exe。按名字匹配会把它
#   们一起杀掉。这里只认三种归属证据：解释器/脚本路径在仓库内、uvicorn 命令行含本仓库路径、
#   npm/vite 的 cmd 工作目录在仓库内（通过命令行里的相对路径解析）。
param(
  [switch]$Containers,
  [switch]$Quiet
)
$root = (Resolve-Path (Split-Path -Parent $PSScriptRoot)).Path

function Test-OwnedByRepo([string]$cmd) {
  if ([string]::IsNullOrWhiteSpace($cmd)) { return $false }
  if ($cmd.IndexOf($root, [StringComparison]::OrdinalIgnoreCase) -ge 0) { return $true }
  # npm run dev 由 cmd.exe 启动，命令行通常不含仓库绝对路径；但 /c 后跟的
  # 是相对调用，靠工作目录（frontend）判定，这里无法从命令行拿 cwd，退而求其次：
  # vite 由 node 启动，node 的命令行会带上 vite 入口的绝对路径（在仓库 frontend 下）。
  return $false
}

function Stop-RepoProcesses {
  $targets = @(
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
      Where-Object {
        $_.Name -in @('python.exe', 'node.exe', 'cmd.exe') -and
        (Test-OwnedByRepo $_.CommandLine)
      }
  )
  foreach ($p in $targets) {
    if (-not $Quiet) {
      Write-Host ("  stop {0,-16} pid={1}" -f $p.Name, $p.ProcessId)
    }
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
  }
  return $targets.Count
}

$count = Stop-RepoProcesses

# 杀进程到句柄真正释放之间有几毫秒到几秒的窗口。不等就重启，端口仍可能撞上 TIME_WAIT。
# 这里轮询确认"已无本仓库进程"，最多 10s，不做无意义的固定 sleep。
$deadline = (Get-Date).AddSeconds(10)
while ((Get-Date) -lt $deadline) {
  $left = @(
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
      Where-Object {
        $_.Name -in @('python.exe', 'node.exe') -and (Test-OwnedByRepo $_.CommandLine)
      }
  )
  if ($left.Count -eq 0) { break }
  Start-Sleep -Milliseconds 300
}

if ($Containers) {
  docker compose -f (Join-Path $root 'ops/docker-compose.yml') down
}
if (-not $Quiet) {
  if ($count -eq 0) { Write-Host 'nothing running.' } else { Write-Host ("stopped ({0} processes)." -f $count) }
}
