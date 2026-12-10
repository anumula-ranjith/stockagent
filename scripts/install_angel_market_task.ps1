$ErrorActionPreference = 'Stop'
$taskName = 'QUANTORA Angel One Market Data'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'The project virtual environment is missing.' }
$action = New-ScheduledTaskAction -Execute $python -Argument '-m scripts.refresh_angel_market' -WorkingDirectory $root
$ist = [TimeZoneInfo]::FindSystemTimeZoneById('India Standard Time')
$nowIst = [TimeZoneInfo]::ConvertTimeFromUtc([datetime]::UtcNow, $ist)
$first = $nowIst.Date.AddHours(16)
if ($first -le $nowIst) { $first = $first.AddDays(1) }
$trigger = New-ScheduledTaskTrigger -Daily -At $first
$trigger.StartBoundary = ([datetimeoffset]::new([datetime]::SpecifyKind($first, 'Unspecified'), $ist.BaseUtcOffset)).ToString('yyyy-MM-ddTHH:mm:sszzz')
# Recheck delayed exchange closes and missed starts until the end of the day.
$trigger.Repetition = (New-ScheduledTaskTrigger -Once -At $first -RepetitionInterval (New-TimeSpan -Minutes 15) -RepetitionDuration (New-TimeSpan -Hours 8)).Repetition
$settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -MultipleInstances IgnoreNew `
    -RestartCount 4 -RestartInterval (New-TimeSpan -Minutes 2) -ExecutionTimeLimit (New-TimeSpan -Minutes 10) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$account = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$description = 'Capture NSE cash quotes at 16:00 IST on trading days. Credentials are loaded from the project environment at execution.'
$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing) {
    # Keep the existing logon mode and credentials when changing the schedule.
    $service = New-Object -ComObject 'Schedule.Service'
    $service.Connect()
    $folder = $service.GetFolder($existing.TaskPath)
    $definition = $folder.GetTask($taskName).Definition
    $daily = $definition.Triggers.Item(1)
    $daily.StartBoundary = $trigger.StartBoundary
    $daily.Repetition.Interval = 'PT15M'
    $daily.Repetition.Duration = 'PT8H'
    $definition.RegistrationInfo.Description = $description
    $folder.RegisterTaskDefinition($taskName, $definition, 4, $definition.Principal.UserId, $null,
        $definition.Principal.LogonType, $null) | Out-Null
} else {
try {
    $principal = New-ScheduledTaskPrincipal -UserId $account -LogonType S4U -RunLevel Limited
    Register-ScheduledTask -TaskName $taskName -Description $description -Action $action -Trigger $trigger `
        -Settings $settings -Principal $principal -Force | Out-Null
} catch [Microsoft.Management.Infrastructure.CimException] {
    if ($_.CategoryInfo.Category -ne 'PermissionDenied') { throw }
    # Windows can restrict background logon registration to administrators.
    $principal = New-ScheduledTaskPrincipal -UserId $account -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $taskName -Description $description -Action $action -Trigger $trigger `
        -Settings $settings -Principal $principal -Force | Out-Null
}
}
Get-ScheduledTask -TaskName $taskName | Format-Table TaskName, State, @{n='Logon';e={$_.Principal.LogonType}}
Get-ScheduledTaskInfo -TaskName $taskName | Select-Object NextRunTime
