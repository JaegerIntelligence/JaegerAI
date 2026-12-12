@echo off
setlocal
rem Maeve Tales on its own, without Maeve's chat window (it's also the Tales button in Maeve's header).
set "MAEVE_PYTHON="
for /d %%D in ("%~dp0..\ai-toolkit\.uv\python\cpython-3.12.*-windows-x86_64-none") do (
    if not defined MAEVE_PYTHON if exist "%%~fD\python.exe" set "MAEVE_PYTHON=%%~fD\python.exe"
)
if not defined MAEVE_PYTHON (
    echo The bundled Python 3.12 executable could not be found.
    pause
    exit /b 1
)
cd /d "%~dp0.."
start "Maeve Tales" /min "%MAEVE_PYTHON%" -X utf8 -B "%~dp0..\maeve_tales.py"
