@echo off
rem Fullscreen projector / TV player (no headset).
cd /d "%~dp0"
where pyw >nul 2>nul && (start "" pyw iolauncher.py --projector & goto :eof)
start "" pythonw iolauncher.py --projector
