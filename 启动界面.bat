@echo off
setlocal
cd /d "%~dp0"

rem ---- 1) prefer the packaged exe (no Python needed) ----
set "APP=%~dp0WavVolumeTool\WavVolumeTool.exe"
if not exist "%APP%" set "APP=%~dp0WavVolumeTool.exe"
if exist "%APP%" (
    start "" "%APP%" %*
    exit /b 0
)

rem ---- 2) fall back to the Python source ----
set "PY="
where py >nul 2>nul && set "PY=py -3"
if defined PY goto :run
where python >nul 2>nul && set "PY=python"
if defined PY goto :run

echo.
echo   WavVolumeTool.exe was not found, and Python is not installed.
echo   Put the WavVolumeTool folder next to this file, or install Python 3.9+.
echo.
pause
exit /b 1

:run
%PY% "%~dp0wav_gain_gui.py" %*
if errorlevel 1 (
    echo.
    echo   The GUI exited with an error. See the message above.
    pause
)
exit /b 0
