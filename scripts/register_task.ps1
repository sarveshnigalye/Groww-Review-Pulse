<#
.SYNOPSIS
    Schedules the weekly pulse for Mondays at 09:00.

.DESCRIPTION
    Runs "python -m pulse run" as the current user, while that user is logged on.
    A run missed because the computer was off starts as soon as possible afterwards.
    Run "python -m pulse check" first: every line should say OK.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1
    powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -WhatIf
    powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Remove
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$At = '09:00',
    [switch]$Remove
)

$ErrorActionPreference = 'Stop'
$taskName = 'Groww Review Pulse'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'

if ($Remove) {
    if ($PSCmdlet.ShouldProcess($taskName, 'Remove scheduled task')) {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
        Write-Output "Removed: $taskName"
    }
    return
}

if (-not (Test-Path -LiteralPath $python)) {
    throw "Not found: $python. Create the virtual environment first (see README.md)."
}

$action = New-ScheduledTaskAction -Execute $python -Argument '-m pulse run' -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At $At
# The first run can take over 20 minutes because of the LLM rate limit.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

if ($PSCmdlet.ShouldProcess($taskName, "Schedule '$python -m pulse run' every Monday at $At")) {
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings `
        -Description 'Weekly Groww review pulse: Google Doc entry and Gmail draft' -Force | Out-Null
    Write-Output "Scheduled: $taskName, every Monday at $At. Logs are in $root\data\logs"
}
