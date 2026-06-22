@echo off
rem ---------------------------------------------------------------------------
rem  EZ-Scanner launcher  -  double-click to open the scanner
rem ---------------------------------------------------------------------------
cd /d "%~dp0"

where pythonw >nul 2>&1
if %errorlevel%==0 (
    start "" pythonw "EZ_Scanner.pyw"
    exit /b
)
where python >nul 2>&1
if %errorlevel%==0 (
    start "" python "EZ_Scanner.pyw"
    exit /b
)
py -3 --version >nul 2>&1
if %errorlevel%==0 (
    start "" py -3 "EZ_Scanner.pyw"
    exit /b
)

echo.
echo  Python 3 was not found on your PATH.
echo  Install it from https://www.python.org/downloads/  (tick "Add to PATH"),
echo  then run this file again. The audio engine (ffmpeg) installs automatically.
echo.
pause
