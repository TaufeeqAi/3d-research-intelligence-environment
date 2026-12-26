<#
.SYNOPSIS
  Schedules a daily backup on a Windows host (docs/operations/backup-and-restore.md, "Schedule").
.DESCRIPTION
  Registers a scheduled task that runs `docker compose run backup create` as the current user.
  Docker Desktop belongs to a signed-in user, so the task runs while that user is signed in, and
  makes up for a missed time at the next opportunity. Add -WhatIf to see what it would do.
.EXAMPLE
  ./Register-BackupTask.ps1 -EnvFile C:\ProgramData\research\backup.env -At 02:30
#>
[CmdletBinding(SupportsShouldProcess)]
param(
  # File with RESEARCH_BACKUP_RECIPIENTS, RESEARCH_BACKUP_HOST_DIR and the service passwords.
  [Parameter(Mandatory)][string]$EnvFile,
  [datetime]$At = '02:30',
  [string]$TaskName = 'Research backup'
)

$ErrorActionPreference = 'Stop'
$repository = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$settings = (Resolve-Path $EnvFile).Path
$docker = (Get-Command docker).Source
# --no-deps: a backup must not start a service that somebody stopped on purpose.
$arguments = "compose --env-file `"$settings`" --file infrastructure/compose.yaml " +
  'run --rm --no-TTY --no-deps backup create'

if ($PSCmdlet.ShouldProcess("$TaskName, daily at $($At.ToString('HH:mm'))", "docker $arguments")) {
  $action = New-ScheduledTaskAction -Execute $docker -Argument $arguments -WorkingDirectory $repository
  $trigger = New-ScheduledTaskTrigger -Daily -At $At
  $options = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 12) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
  Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $options `
    -Description 'Encrypted backup of the research environment' -Force | Out-Null
  Write-Output "Registered '$TaskName'. Try it now: Start-ScheduledTask -TaskName '$TaskName'"
}
