@echo off
setlocal
set "MAEVE_PYTHON="
for /d %%D in ("%~dp0ai-toolkit\.uv\python\cpython-3.12.*-windows-x86_64-none") do (
    if not defined MAEVE_PYTHON if exist "%%~fD\python.exe" set "MAEVE_PYTHON=%%~fD\python.exe"
)
if not defined MAEVE_PYTHON (
    echo The bundled Python 3.12 executable could not be found.
    pause
    exit /b 1
)

if /i "%~1"=="--cli" (
    "%MAEVE_PYTHON%" -X utf8 -B "%~dp0maeve.py" %*
) else (
    "%MAEVE_PYTHON%" -X utf8 -B "%~dp0maeve.py" --gui %*
)
set "MAEVE_EXIT_CODE=%errorlevel%"
if not "%MAEVE_EXIT_CODE%"=="0" pause
exit /b %MAEVE_EXIT_CODE%
