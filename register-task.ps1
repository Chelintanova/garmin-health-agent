[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidatePattern('^\d{4}-\d{2}-\d{2}$')]
    [string] $StartDate = [DateTimeOffset]::UtcNow.ToOffset([TimeSpan]::FromHours(3)).ToString('yyyy-MM-dd')
)

$ErrorActionPreference = 'Stop'
$taskName = 'GarminHealthAgent'
$project = $PSScriptRoot
$python = Join-Path $project '.venv\Scripts\python.exe'
$agent = Join-Path $project 'agent.py'
if (!(Test-Path -LiteralPath $python) -or !(Test-Path -LiteralPath $agent)) {
    throw 'Project Python or agent.py is missing.'
}
$null = [datetime]::ParseExact($StartDate, 'yyyy-MM-dd', [Globalization.CultureInfo]::InvariantCulture)
if ((Get-TimeZone).Id -ne 'Russian Standard Time') {
    throw 'Windows must use the Moscow time zone (Russian Standard Time) for these local-time triggers.'
}
if (!$PSCmdlet.ShouldProcess($taskName, 'Register Windows scheduled task for 12:00 and 20:00 Moscow time')) {
    return
}
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$arguments = '"{0}" --start-date {1}' -f $agent, $StartDate
$action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $project
$triggers = @(
    New-ScheduledTaskTrigger -Daily -At ([datetime]::Today.AddHours(12))
    New-ScheduledTaskTrigger -Daily -At ([datetime]::Today.AddHours(20))
    New-ScheduledTaskTrigger -AtLogOn -User $user
)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 15) `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $triggers `
    -Principal $principal -Settings $settings -Description 'Collect Garmin data and recover missed Moscow slots.'
