<#
Play-test a Windows game: start it in a window, optionally hold some keys, save screenshots of its window, close it.
Maeve uses this to check games she builds; look at the saved pictures with look_at_image.

  powershell -NoProfile -ExecutionPolicy Bypass -File tools\game_playtest.ps1 -Exe "C:\path\Game.exe" `
      -Keys "W:1500,D:800,SPACE:200" -Out "C:\MaeveAI\outputs\playtest"

Keys: comma-separated KEY:milliseconds held in order (letters, digits, SPACE, ENTER, ESC, LEFT, RIGHT, UP, DOWN,
SHIFT, R ...). A screenshot is saved at the start and after each key.
#>
param(
    [Parameter(Mandatory = $true)][string]$Exe,
    [string]$Keys = "",
    [string]$Out = "C:\MaeveAI\outputs\playtest",
    [int]$StartupSeconds = 10,
    [string]$Arguments = ""
)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Drawing
Add-Type @'
using System; using System.Runtime.InteropServices;
public static class PlaytestWin {
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    [DllImport("user32.dll")] public static extern uint MapVirtualKey(uint code, uint type);
    public struct RECT { public int L, T, R, B; }
}
'@

$named = @{ SPACE = 0x20; ENTER = 0x0D; ESC = 0x1B; LEFT = 0x25; UP = 0x26; RIGHT = 0x27; DOWN = 0x28; SHIFT = 0x10;
            CTRL = 0x11; TAB = 0x09 }
function Get-KeyCode([string]$name) {
    $name = $name.Trim().ToUpper()
    if ($named.ContainsKey($name)) { return [byte]$named[$name] }
    if ($name.Length -eq 1) { return [byte][char]$name }
    throw "Unknown key: $name"
}

$windowArgs = if ($Exe -match "Unity|_Data" -or (Test-Path ((Split-Path $Exe) + "\" + [IO.Path]::GetFileNameWithoutExtension($Exe) + "_Data"))) {
    "-screen-fullscreen 0 -screen-width 1280 -screen-height 720"
} else { "-windowed -ResX=1280 -ResY=720" }
New-Item -ItemType Directory -Force $Out | Out-Null
$process = Start-Process $Exe -ArgumentList "$windowArgs $Arguments".Trim() -PassThru
try {
    Start-Sleep -Seconds $StartupSeconds
    $window = [IntPtr]::Zero
    foreach ($attempt in 1..20) {
        $candidates = @($process) + @(Get-Process | Where-Object { $_.Path -and $_.Path -like ((Split-Path $Exe) + "*") })
        foreach ($candidate in $candidates) { $candidate.Refresh(); if ($candidate.MainWindowHandle -ne 0) { $window = $candidate.MainWindowHandle; break } }
        if ($window -ne [IntPtr]::Zero) { break }
        Start-Sleep -Milliseconds 500
    }
    if ($window -eq [IntPtr]::Zero) { throw "The game did not open a window (it may have crashed; check its log)." }

    $shot = 0
    function Save-Shot {
        [PlaytestWin]::SetForegroundWindow($window) | Out-Null
        Start-Sleep -Milliseconds 300
        $rect = New-Object PlaytestWin+RECT
        [PlaytestWin]::GetWindowRect($window, [ref]$rect) | Out-Null
        $bitmap = New-Object System.Drawing.Bitmap ($rect.R - $rect.L), ($rect.B - $rect.T)
        [System.Drawing.Graphics]::FromImage($bitmap).CopyFromScreen($rect.L, $rect.T, 0, 0, $bitmap.Size)
        $path = Join-Path $Out ("shot{0:D2}.png" -f $script:shot)
        $bitmap.Save($path); $bitmap.Dispose()
        $script:shot++
        Write-Output "Saved $path"
    }

    Save-Shot
    foreach ($step in ($Keys -split "," | Where-Object { $_.Trim() })) {
        $name, $ms = $step.Split(":")
        $code = Get-KeyCode $name
        $scan = [byte][PlaytestWin]::MapVirtualKey($code, 0)
        [PlaytestWin]::SetForegroundWindow($window) | Out-Null
        [PlaytestWin]::keybd_event($code, $scan, 0, [UIntPtr]::Zero)
        Start-Sleep -Milliseconds ([int]($(if ($ms) { $ms } else { 200 })))
        [PlaytestWin]::keybd_event($code, $scan, 2, [UIntPtr]::Zero)
        Save-Shot
    }
    Write-Output "Game was still running at the end of the test."
} finally {
    Get-Process | Where-Object { $_.Path -and $_.Path -like ((Split-Path $Exe) + "*") } | Stop-Process -Force -ErrorAction SilentlyContinue
}
