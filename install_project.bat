@echo off
rem Stock Paste USD - per-project setup for Unity / Unreal Engine.
rem Usage: drag a Unity or Unreal project folder onto this file, or run:  install_project.bat "C:\path\to\project"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_project.ps1" %*
pause
