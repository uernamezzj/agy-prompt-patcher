@echo off
rem ==========================================================================
rem  agy-prompt-patcher  ENHANCED DEPLOY -- double-click this file
rem
rem  1. Updates L0 UserRules across global + all active workspaces
rem  2. Resets to factory baseline (if older patch present) and applies the
rem     enhanced 2.31.2 ruleset (including MonitorsConfig BLOCK -> LOG)
rem  3. Runs doctor + byte-exact deployment verification
rem
rem  ASCII ONLY, on purpose. cmd.exe mis-parses UTF-8 Chinese inside .bat
rem  files depending on the active code page. All Chinese messages live in
rem  the Python code.
rem ==========================================================================
chcp 65001 >nul 2>&1
setlocal enableextensions
title Antigravity Prompt Patcher - Enhanced Deploy

set "PYTHON=auto"
set "AGY_EXE="
set "AGY_RECIPES=recipes\2.31.2.json"

cd /d "%~dp0"
if errorlevel 1 (
    echo [X] Cannot enter the project folder: %~dp0
    pause
    exit /b 2
)

if not "%AGY_EXE%"=="" set "AGY_LANGUAGE_SERVER=%AGY_EXE%"

if /I not "%PYTHON%"=="auto" goto have_python

set "PYTHON="
for %%C in ("py -3" "python" "python3") do (
    if not defined PYTHON (
        %%~C -c "import sys; sys.exit(0 if sys.version_info>=(3,9) else 1)" >nul 2>&1
        if not errorlevel 1 set "PYTHON=%%~C"
    )
)
if not defined PYTHON (
    echo [X] Python 3.9 or newer was not found ^(tried: py -3, python, python3^).
    echo     Install it from https://www.python.org/downloads/windows/
    echo     and tick "Add python.exe to PATH", then run this file again.
    pause
    exit /b 2
)

:have_python
echo [1/3] Updating L0 UserRules across all workspaces...
%PYTHON% agy_patcher.py inject --all-workspaces --workspace "%~dp0." --yes
if errorlevel 1 (
    echo [X] L0 UserRules injection failed.
    pause
    exit /b 1
)

echo.
echo [2/3] Applying enhanced L3 binary patch (%AGY_RECIPES%)...
%PYTHON% agy_patcher.py quick --from-factory --recipes "%AGY_RECIPES%" %*
if errorlevel 1 (
    echo.
    pause
    exit /b %errorlevel%
)

echo.
echo [3/3] Running read-only verification...
%PYTHON% agy_patcher.py doctor --recipes "%AGY_RECIPES%"
%PYTHON% tools\verify_deployment.py
echo.
pause
endlocal
