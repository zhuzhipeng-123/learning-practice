param(
    [ValidateSet('Start', 'Stop', 'Status')][string]$Action = 'Start',
    [ValidateRange(1024, 65535)][int]$Port = 8000,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
$projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
# Old project entrypoints may be a junction to the relocated directory.
$projectRootItem = Get-Item -LiteralPath $projectRoot
if ($projectRootItem.LinkType -eq 'Junction') {
    $projectRoot = [IO.Path]::GetFullPath(@($projectRootItem.Target)[0])
}
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$serviceUrl = "http://127.0.0.1:$Port/"
$logRoot = Join-Path $projectRoot '.runtime'

function Get-PortOwners {
    # Some Windows TCP providers return state 0 for a live listener. A process
    # owning a zero-remote endpoint still occupies the port; do not start over it.
    @(Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue | Where-Object {
        $_.OwningProcess -gt 0 -and ($_.State -eq 'Listen' -or
            ((-not $_.State -or [int]$_.State -eq 0) -and $_.RemotePort -eq 0))
    })
}

function Get-LocalService {
    $listeners = @(Get-PortOwners)
    if (-not $listeners.Count) { return $null }
    $server = Get-CimInstance Win32_Process -Filter "ProcessId=$($listeners[0].OwningProcess)"
    $parent = Get-CimInstance Win32_Process -Filter "ProcessId=$($server.ParentProcessId)"
    $expectedArguments = "-B -m uvicorn app.main:app --host 127.0.0.1 --port $Port"
    $expectedCommand = '"' + $pythonPath + '" ' + $expectedArguments
    $unquotedCommand = $pythonPath + ' ' + $expectedArguments
    $owner = @($server, $parent) | Where-Object {
        $_ -and $_.CommandLine -and
        ($_.CommandLine.Trim().Equals($expectedCommand, [StringComparison]::OrdinalIgnoreCase) -or
         $_.CommandLine.Trim().Equals($unquotedCommand, [StringComparison]::OrdinalIgnoreCase))
    } | Select-Object -First 1
    if (-not $owner -or -not $server.CommandLine.Trim().EndsWith(' ' + $expectedArguments, [StringComparison]::OrdinalIgnoreCase)) {
        throw "端口 $Port 被其他程序占用，未停止或更改该程序。请先关闭占用程序，再启动。"
    }
    return $server
}

function Test-Healthy {
    try {
        $health = Invoke-RestMethod ($serviceUrl + 'health') -TimeoutSec 2
        if ($health.status -ne 'ok') { return $false }
        if ($health.PSObject.Properties['service']) {
            return $health.service -is [string] -and $health.service -ceq 'learning-practice'
        }
        return $health.phase -eq 'P0-P6 foundation'
    } catch { return $false }
}

function Write-ServiceEvent($event, $details) {
    [IO.Directory]::CreateDirectory($logRoot) | Out-Null
    $entry = @{ time = [DateTime]::UtcNow.ToString('o'); event = $event; caller_pid = $PID }
    foreach ($key in $details.Keys) { $entry[$key] = $details[$key] }
    $entry | ConvertTo-Json -Compress | Add-Content -LiteralPath (Join-Path $logRoot "server-$Port-events.jsonl") -Encoding UTF8
}

$digest = [Security.Cryptography.SHA256]::Create()
$scope = ([BitConverter]::ToString($digest.ComputeHash([Text.Encoding]::UTF8.GetBytes($projectRoot)))).Replace('-', '').Substring(0, 16)
$digest.Dispose()
$mutex = [Threading.Mutex]::new($false, "Local\LearningPractice-$scope-$Port")
$locked = $false
try {
    $locked = $mutex.WaitOne(0)
    if (-not $locked) { Write-Host '启动或停止操作正在进行，请稍后再试。'; exit 0 }
    $existing = Get-LocalService
    if ($Action -eq 'Stop') {
        if ($existing) {
            Write-ServiceEvent 'stop_requested' @{ server_pid = $existing.ProcessId }
            Stop-Process -Id $existing.ProcessId -ErrorAction Stop
            for ($i = 0; $i -lt 30; $i++) {
                if (-not (Get-PortOwners)) { break }
                Start-Sleep -Milliseconds 200
            }
            if (Get-PortOwners) {
                throw '服务尚未释放端口，请稍后再次停止。'
            }
        }
        Write-Host '学习服务已停止，已保存的学习记录保留。'
        exit 0
    }
    if ($Action -eq 'Status') {
        if ($existing -and (Test-Healthy)) { Write-Host "正在运行：$serviceUrl"; exit 0 }
        throw '服务未启动或需要重启。请双击“打开学习练习.cmd”；若提示版本更新，查看 README.html 的维护说明。'
    }
    if (-not $existing) {
        if (-not (Test-Path -LiteralPath $pythonPath)) {
            throw '未找到项目 Python 环境。请按 README.html 的首次安装说明执行 uv sync --dev。'
        }
        [IO.Directory]::CreateDirectory($logRoot) | Out-Null
        Write-Host '正在启动学习服务，请稍候……'
        # WMI creates the host outside the caller's job/console lifetime. Pass the
        # environment in memory so data overrides and secrets never enter argv/files.
        $environment = [string[]]@(Get-ChildItem Env: | ForEach-Object { "$($_.Name)=$($_.Value)" })
        $startup = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{
            ShowWindow = [uint16]0
            CreateFlags = [uint32]0x08000400
            EnvironmentVariables = $environment
        }
        $hostPath = Join-Path $projectRoot 'scripts\service_host.py'
        if (-not (Test-Path -LiteralPath $hostPath)) { throw '服务监控脚本缺失，请恢复 scripts/service_host.py。' }
        $created = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
            CommandLine = "`"$pythonPath`" -B `"$hostPath`" --port $Port"
            CurrentDirectory = $projectRoot
            ProcessStartupInformation = $startup
        }
        if ($created.ReturnValue -ne 0) {
            throw "Windows未能独立启动服务（错误码 $($created.ReturnValue)）；未退回依附终端的启动方式。"
        }
        Write-ServiceEvent 'host_created' @{ process_pid = $created.ProcessId }
        for ($i = 0; $i -lt 60; $i++) {
            if (Test-Healthy) { break }
            Start-Sleep -Milliseconds 250
        }
    }
    if (-not (Test-Healthy)) {
        throw "服务尚未就绪或代码已更新。请查看 README.html 的维护说明。错误日志：$logRoot\server-$Port-error.log"
    }
    # Recheck ownership after startup, before opening a page on this port.
    $null = Get-LocalService
    Write-Host "学习服务已启动：$serviceUrl"
    if (-not $NoBrowser) { Start-Process $serviceUrl }
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
