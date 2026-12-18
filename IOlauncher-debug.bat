@echo off
rem Same app, with a console window so you can read error messages.
cd /d "%~dp0"
py iolauncher.py %* || python iolauncher.py %*
pause
