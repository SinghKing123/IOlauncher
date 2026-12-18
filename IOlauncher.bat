@echo off
rem IOlauncher - opens the control app (and the VR page when you start a ride).
cd /d "%~dp0"
where pyw >nul 2>nul && (start "" pyw iolauncher.py %* & goto :eof)
where pythonw >nul 2>nul && (start "" pythonw iolauncher.py %* & goto :eof)
echo Python was not found. Install Python 3.10+ from python.org (tick "Add Python to PATH"), then run Setup.bat.
pause
