# Example Windows Task Scheduler installer for `tg-tool bot answer` once a minute.
# Run in PowerShell: .\schedulers\windows-answer.ps1 -Storage C:\private\my-telegram -TgTool C:\path\venv\Scripts\tg-tool.exe
param(
  [Parameter(Mandatory=$true)][string]$Storage,
  [Parameter(Mandatory=$true)][string]$TgTool,
  [switch]$Remove
)
$Name = "tg-tool bot answer"
if ($Remove) {
  Unregister-ScheduledTask -TaskName $Name -Confirm:$false -ErrorAction SilentlyContinue
  Write-Output "Task removed: $Name"
  exit 0
}
if (!(Test-Path "$Storage\tg-tool.yaml")) { throw "No tg-tool.yaml in $Storage" }
if (!(Test-Path $TgTool)) { throw "No tg-tool command at $TgTool" }
$Action = New-ScheduledTaskAction -Execute $TgTool -Argument "bot answer" -WorkingDirectory $Storage
$Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
  -RepetitionInterval (New-TimeSpan -Minutes 1)
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $Name -Action $Action -Trigger $Trigger -Settings $Settings `
  -Description "Answer configured tg-tool bot commands" -Force | Out-Null
Write-Output "Task installed: $Name"
