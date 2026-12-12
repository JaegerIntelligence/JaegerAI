@echo off
setlocal
set "MAEVE_HUB_PYTHON="
for /d %%D in ("%~dp0ai-toolkit\.uv\python\cpython-3.12.*-windows-x86_64-none") do (
    if not defined MAEVE_HUB_PYTHON if exist "%%~fD\pythonw.exe" set "MAEVE_HUB_PYTHON=%%~fD\pythonw.exe"
)
if not defined MAEVE_HUB_PYTHON (
    echo The bundled Windows Python launcher could not be found.
    pause
    exit /b 1
)
start "" "%MAEVE_HUB_PYTHON%" -X utf8 -B "%~dp0maeve_hub.py"
