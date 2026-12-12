@echo off
setlocal
set "BLENDER_USER_RESOURCES=%~dp0..\runtime\blender\user-5.2"
set "MAEVE_BLENDER=%~dp0..\runtime\blender\blender-5.2.4-windows-x64\blender.exe"
set "MAEVE_RIG=%~dp0..\assets\avatar\maeve-clean-underarm-corset.blend"

if not exist "%MAEVE_BLENDER%" (
    echo Portable Blender 5.2.4 was not found in runtime\blender.
    exit /b 1
)
if not exist "%MAEVE_RIG%" (
    echo The Maeve rig was not found in assets\avatar.
    exit /b 1
)
if /i "%~1"=="--version" (
    "%MAEVE_BLENDER%" --version
    exit /b
)
start "Maeve Blender" "%MAEVE_BLENDER%" --offline-mode --disable-autoexec "%MAEVE_RIG%" --python "%~dp0..\tools\maeve_blender_library.py"










