@echo off
chcp 65001 >nul
:: One-click Windows native build wrapper -> windows\build_windows.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_windows.ps1"
if errorLevel 1 pause
