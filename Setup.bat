@echo off
rem One-time setup: installs the Python libraries IOlauncher needs.
cd /d "%~dp0"
where py >nul 2>nul || (echo Python was not found. Install Python 3.10+ from https://www.python.org/downloads/ and tick "Add Python to PATH", then run this again. & pause & exit /b 1)
echo Installing the libraries IOlauncher needs...
py -m pip install --upgrade pip
py -m pip install -r requirements.txt
echo.
set /p TOOLS=Also install the extras for the motion generator tools (scipy, matplotlib)? [y/N] 
if /i "%TOOLS%"=="y" py -m pip install -r requirements-tools.txt
echo.
py settings.py
echo.
echo Done. Double-click IOlauncher.bat to start.
pause
