@echo off
setlocal
rem Maeve on your phone: starts her private phone server and opens the PC page (QR code, PIN, Tailscale).
set "MAEVE_PHONE_PYTHON="
for /d %%D in ("%~dp0ai-toolkit\.uv\python\cpython-3.12.*-windows-x86_64-none") do (
    if not defined MAEVE_PHONE_PYTHON if exist "%%~fD\pythonw.exe" set "MAEVE_PHONE_PYTHON=%%~fD\pythonw.exe"
)
if not defined MAEVE_PHONE_PYTHON (
    echo The bundled Windows Python launcher could not be found.
    pause
    exit /b 1
)
start "" "%MAEVE_PHONE_PYTHON%" -X utf8 -B "%~dp0maeve_phone.py" --open
