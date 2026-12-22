$ErrorActionPreference = 'Stop'
$taskName = 'PriorityFlow'
$scriptPath = Join-Path $PSScriptRoot 'start.bat'
$currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"`"$scriptPath`"`"" -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $currentUser
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Limited
$task = New-ScheduledTask -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description 'Starts the local PriorityFlow planner when this Windows user signs in.'
Register-ScheduledTask -TaskName $taskName -InputObject $task -Force | Out-Null
Write-Host 'PriorityFlow will start automatically when you sign in to Windows.'
