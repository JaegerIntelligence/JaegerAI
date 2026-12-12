# Start a new game from a ready-made template, so it begins playable instead of empty.
#
#   Unity:  -Engine unity  -Name SkyRunner [-Folder C:\MaeveAI\outputs\games\SkyRunner] [-Build]
#           A Unity 6 project with a third-person player (WASD, Space jumps, right mouse looks around), a follow
#           camera, pickups, patrolling hazards, score, timer, win/lose, R to restart, and glTFast for Blender
#           .glb models. The level is made by Assets\Editor\GameBuilder.cs (change BuildLevel). -Build also builds
#           the .exe into <Folder>Build.
#   Unreal: -Engine unreal -Name SkyRunner [-Template ThirdPerson|FirstPerson|TopDown] [-Folder ...] [-Build]
#           A copy of Unreal 5.8's own Blueprint template with its characters, input and level, ready to open.
#           -Build packages it into <Folder>Build (takes several minutes).
#
# Prints the project folder (and the game .exe with -Build) at the end. Fails with a message if a step fails.
param(
    [Parameter(Mandatory = $true)][ValidateSet('unity', 'unreal')][string]$Engine,
    [Parameter(Mandatory = $true)][string]$Name,
    [string]$Folder,
    [ValidateSet('ThirdPerson', 'FirstPerson', 'TopDown')][string]$Template = 'ThirdPerson',
    [switch]$Build
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$Name = ($Name -replace '[^A-Za-z0-9_]', '')
if (-not $Name) { throw 'Give the game a name made of letters and numbers.' }
if (-not $Folder) { $Folder = Join-Path $root "outputs\games\$Name" }
if (Test-Path (Join-Path $Folder '*')) { throw "$Folder already has files in it. Pick another name or folder." }

function Invoke-Tool([string]$exe, [string[]]$arguments, [string]$log, [string]$what) {
    $process = Start-Process -FilePath $exe -ArgumentList $arguments -Wait -PassThru -WindowStyle Hidden
    if ($process.ExitCode -ne 0) {
        $tail = if ($log -and (Test-Path $log)) { (Get-Content $log -Tail 25) -join "`n" } else { '' }
        throw "$what failed (exit code $($process.ExitCode)). See $log`n$tail"
    }
}

if ($Engine -eq 'unity') {
    $unity = Get-ChildItem 'C:\Program Files\Unity\Hub\Editor\*\Editor\Unity.exe' -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
    if (-not $unity) { throw 'Unity is not installed (no Unity.exe under C:\Program Files\Unity\Hub\Editor).' }
    $starter = Join-Path $root 'templates\unity-starter'

    Write-Host "Creating the Unity project (about 30 seconds)..."
    Invoke-Tool $unity @('-batchmode', '-quit', '-createProject', "`"$Folder`"", '-logFile', "`"$Folder-create.log`"") "$Folder-create.log" 'Creating the Unity project'

    $manifestPath = Join-Path $Folder 'Packages\manifest.json'
    $manifest = Get-Content $manifestPath -Raw | ConvertFrom-Json
    $manifest.dependencies | Add-Member -NotePropertyName 'com.unity.cloud.gltfast' -NotePropertyValue '6.21.0' -Force
    [IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 10))
    Copy-Item (Join-Path $starter 'Assets\*') (Join-Path $Folder 'Assets') -Recurse -Force

    Write-Host "Building the starter level (downloads glTFast the first time, about 1-2 minutes)..."
    $sceneLog = Join-Path $Folder 'scene.log'
    Invoke-Tool $unity @('-batchmode', '-projectPath', "`"$Folder`"", '-executeMethod', 'GameBuilder.BuildScene', '-logFile', "`"$sceneLog`"") $sceneLog 'Building the level'
    Write-Host "Unity project: $Folder"
    Write-Host "Change the level in $Folder\Assets\Editor\GameBuilder.cs (BuildLevel), then run GameBuilder.BuildScene again."

    if ($Build) {
        Write-Host "Building the game .exe (about 1-3 minutes)..."
        $buildLog = Join-Path $Folder 'build.log'
        Invoke-Tool $unity @('-batchmode', '-projectPath', "`"$Folder`"", '-executeMethod', 'BuildGame.Build', '-buildPath', "`"$Folder`Build`"", '-logFile', "`"$buildLog`"") $buildLog 'Building the game'
        $exe = Get-ChildItem "$($Folder)Build\*.exe" | Where-Object Name -ne 'UnityCrashHandler64.exe' | Select-Object -First 1
        Write-Host "Game: $($exe.FullName)"
    }
}
else {
    $ue = Get-ChildItem 'C:\Program Files\Epic Games\UE_*' -Directory -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | Select-Object -First 1
    if (-not $ue) { throw 'Unreal Engine is not installed (no C:\Program Files\Epic Games\UE_* folder).' }
    $source = Join-Path $ue.FullName "Templates\TP_$($Template)BP"
    if (-not (Test-Path $source)) { throw "Unreal's $Template template was not found at $source." }

    Write-Host "Copying Unreal's $Template template..."
    New-Item -ItemType Directory -Force $Folder | Out-Null
    Copy-Item (Join-Path $source '*') $Folder -Recurse -Force
    Rename-Item (Join-Path $Folder "TP_$($Template)BP.uproject") "$Name.uproject"
    Remove-Item (Join-Path $Folder 'Config\TemplateDefs.ini') -ErrorAction SilentlyContinue

    # The template's characters, input and level pieces live in shared content packs: copy those in too.
    $defs = Get-Content (Join-Path $source 'Config\TemplateDefs.ini')
    $packs = $defs | Where-Object { $_ -match '^SharedContentPacks=\(MountName="([^"]+)"' } | ForEach-Object { $Matches[1] }
    foreach ($pack in $packs) {
        $content = @('High', 'Standard') | ForEach-Object { Join-Path $ue.FullName "Templates\TemplateResources\$_\$pack\Content" } |
            Where-Object { Test-Path $_ } | Select-Object -First 1
        if (-not $content) { throw "The $pack content pack is missing from $($ue.FullName)\Templates\TemplateResources." }
        $target = Join-Path (Join-Path $Folder 'Content') $pack  # a pack named Characters is /Game/Characters/...
        New-Item -ItemType Directory -Force $target | Out-Null
        Copy-Item (Join-Path $content '*') $target -Recurse -Force
    }
    Write-Host "Unreal project: $Folder\$Name.uproject (content packs: $($packs -join ', '))"

    if ($Build) {
        Write-Host "Packaging the game (several minutes)..."
        $uat = Join-Path $ue.FullName 'Engine\Build\BatchFiles\RunUAT.bat'
        $log = Join-Path $Folder 'package.log'
        $arguments = "BuildCookRun `"-project=$Folder\$Name.uproject`" -platform=Win64 -clientconfig=Shipping -build -cook -stage -pak -archive `"-archivedirectory=$($Folder)Build`" -nop4 -utf8output -unattended"
        & cmd /c "`"$uat`" $arguments > `"$log`" 2>&1"
        if ($LASTEXITCODE -ne 0) { throw "Packaging failed (exit code $LASTEXITCODE). See $log" }
        $exe = Get-ChildItem "$($Folder)Build" -Recurse -Filter "$Name.exe" | Select-Object -First 1
        Write-Host "Game: $($exe.FullName)"
    }
}
