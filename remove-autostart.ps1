$ErrorActionPreference = 'Stop'
Unregister-ScheduledTask -TaskName 'PriorityFlow' -Confirm:$false -ErrorAction SilentlyContinue
Write-Host 'PriorityFlow automatic startup has been removed.'
