# Lets Maeve run her scheduled jobs (custom/schedules.json) even while her chat window is closed.
# Registers one Windows Task Scheduler task, "Maeve scheduled jobs", that checks every 15 minutes while you are
# signed in and runs any job that is due. Jobs themselves are still turned on and off in custom/schedules.json.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File C:\MaeveAI\tools\register_schedules.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File C:\MaeveAI\tools\register_schedules.ps1 -Remove
param([switch]$Remove)

$name = 'Maeve scheduled jobs'
$root = Split-Path -Parent $PSScriptRoot
if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed the '$name' task."
    exit 0
}
$python = Get-ChildItem -Path "$root\ai-toolkit\.uv\python\cpython-3.12.*-windows-x86_64-none\pythonw.exe" -File |
    Select-Object -First 1 -ExpandProperty FullName
if (-not $python) { throw 'The bundled Python 3.12 (pythonw.exe) could not be found.' }

$action = New-ScheduledTaskAction -Execute $python -Argument "-X utf8 -B `"$root\maeve_schedules.py`" due" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 15)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 6)
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Description 'Runs Maeve''s due scheduled jobs (C:\MaeveAI\custom\schedules.json).' -Force | Out-Null
Write-Host "Registered '$name'. It checks every 15 minutes while you are signed in. Undo with -Remove."
