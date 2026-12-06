@echo off
setlocal
title KG Pha 2
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-kg-dashboard.ps1" -Phase 2 %*
set "KG_EXIT=%ERRORLEVEL%"
if not "%KG_EXIT%"=="0" pause
exit /b %KG_EXIT%
