@echo off
rem Stock Paste USD uninstaller (Windows). Stocks are not deleted.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1"
pause
