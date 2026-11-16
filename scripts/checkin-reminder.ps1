param([ValidateSet('Install','Status','Inspect','Remove')][string]$Action = 'Status', [ValidatePattern('^([01][0-9]|2[0-3]):[0-5][0-9]$')][string]$Time)
$ErrorActionPreference = 'Stop'
$checkinRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
# Old project entrypoints may be a junction to the relocated directory.
$checkinRootItem = Get-Item -LiteralPath $checkinRoot
if ($checkinRootItem.LinkType -eq 'Junction') {
    $checkinRoot = [IO.Path]::GetFullPath(@($checkinRootItem.Target)[0])
}
$checkinHash = [Security.Cryptography.SHA256]::Create()
$checkinScope = [BitConverter]::ToString($checkinHash.ComputeHash([Text.Encoding]::UTF8.GetBytes($checkinRoot))).Replace('-','').Substring(0,16)
$checkinHash.Dispose()
$checkinName = "LearningPractice-Checkin-$checkinScope"
if ($Action -eq 'Status') {
    Get-ScheduledTask -TaskName $checkinName -ErrorAction SilentlyContinue | Select-Object TaskName,State
    exit 0
}
if ($Action -eq 'Remove') {
    Unregister-ScheduledTask -TaskName $checkinName -Confirm:$false
    exit 0
}
$checkinPython = Join-Path $checkinRoot '.venv\Scripts\pythonw.exe'
$checkinScript = Join-Path $checkinRoot 'scripts\daily_checkin.py'
if ($Action -eq 'Inspect') {
    $task = Get-ScheduledTask -TaskPath '\' | Where-Object TaskName -eq $checkinName
    if (-not $task) {
        '{"state":"missing"}'
        exit 0
    }
    if ($task.State -eq 'Disabled' -or -not $task.Settings.Enabled) {
        '{"state":"disabled"}'
        exit 0
    }
    $triggers = @($task.Triggers | Where-Object Enabled)
    if ($task.Actions.Execute -ne $checkinPython -or $task.Actions.Arguments -ne "-B `"$checkinScript`" --remind" -or
        -not (Test-Path -LiteralPath $checkinPython) -or -not (Test-Path -LiteralPath $checkinScript) -or
        $triggers.Count -ne 1 -or $triggers[0].CimClass.CimClassName -ne 'MSFT_TaskDailyTrigger' -or
        $triggers[0].DaysInterval -ne 1) {
        '{"state":"mismatch"}'
        exit 0
    }
    $at = [DateTimeOffset]::Parse($triggers[0].StartBoundary).ToLocalTime().ToString('HH:mm')
    $next = (Get-ScheduledTaskInfo -InputObject $task).NextRunTime
    $nextText = if ($next.Year -ge 2000) { ([DateTimeOffset]$next).ToString('o') } else { $null }
    @{state='enabled'; time=$at; next_run=$nextText} | ConvertTo-Json -Compress
    exit 0
}
if (-not (Test-Path -LiteralPath $checkinPython) -or -not (Test-Path -LiteralPath $checkinScript)) { throw '项目环境或每日评分脚本缺失' }
$checkinExisting = Get-ScheduledTask -TaskName $checkinName -ErrorAction SilentlyContinue
if ($checkinExisting -and ($checkinExisting.Actions.Execute -ne $checkinPython -or $checkinExisting.Actions.Arguments -ne "-B `"$checkinScript`" --remind")) { throw '同名计划任务的执行目标不一致，未覆盖' }
$checkinUser = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$checkinPrincipal = New-ScheduledTaskPrincipal -UserId $checkinUser -LogonType Interactive -RunLevel Limited
if (-not $Time) {
    $checkinConsole = Join-Path $checkinRoot '.venv\Scripts\python.exe'
    $Time = (& $checkinConsole -B $checkinScript --reminder-time).Trim()
    if ($LASTEXITCODE -ne 0 -or $Time -notmatch '^([01][0-9]|2[0-3]):[0-5][0-9]$') { throw '无法读取提醒时间' }
}
$checkinTrigger = New-ScheduledTaskTrigger -Daily -At $Time
$checkinSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances Parallel -ExecutionTimeLimit ([TimeSpan]::Zero)
$checkinExecute = New-ScheduledTaskAction -Execute $checkinPython -Argument "-B `"$checkinScript`" --remind" -WorkingDirectory $checkinRoot
Register-ScheduledTask -TaskName $checkinName -Action $checkinExecute -Trigger $checkinTrigger -Settings $checkinSettings -Principal $checkinPrincipal -Description "每天$Time 用独立小窗口记录运动、学习和生活评分；不依赖Codex或网页服务。" -Force | Select-Object TaskName,State
