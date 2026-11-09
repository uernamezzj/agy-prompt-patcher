@echo off
rem ==========================================================================
rem  Launcher only -- ASCII on purpose.
rem  cmd.exe mis-parses UTF-8 Chinese inside .bat files depending on the
rem  active code page, so every message lives in push-github.ps1 instead.
rem  Edit the config block at the top of that .ps1, not here.
rem ==========================================================================
chcp 65001 >nul 2>&1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0push-github.ps1"
echo.
pause
