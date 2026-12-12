<#
Apply Maeve's Ollama speed settings ("ollama_env" in custom/settings.json or maeve_config.py) to the Ollama app:
saves them as user environment variables and restarts Ollama so they take effect. Same model and file.
Undo with:  powershell -NoProfile -ExecutionPolicy Bypass -File tools\set_ollama_speed.ps1 -Remove
#>
param([switch]$Remove)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "ai-toolkit\.uv\python\cpython-3.12.16-windows-x86_64-none\python.exe"
$json = & $python -c "import json, sys; sys.path.insert(0, r'$root'); import maeve_config; print(json.dumps(maeve_config.ollama_env()))"
$settings = $json | ConvertFrom-Json
foreach ($property in $settings.PSObject.Properties) {
    $value = if ($Remove) { $null } else { [string]$property.Value }
    [Environment]::SetEnvironmentVariable($property.Name, $value, "User")
    Write-Output ("{0} = {1}" -f $property.Name, $(if ($Remove) { "(removed)" } else { $value }))
}
$app = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama app.exe"
Get-Process | Where-Object { $_.ProcessName -in @("ollama app", "ollama", "llama-server") } | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
if (Test-Path $app) { Start-Process $app; Write-Output "Restarted Ollama." } else { Write-Output "Ollama app not found; Maeve will start Ollama with these settings herself." }
