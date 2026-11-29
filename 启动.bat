@echo off
rem ==========================================================================
rem  agy-prompt-patcher  ONE-CLICK DEPLOY -- double-click this file
rem
rem  1. Checks target binary / process lock and applies L3 patch (--from-factory
rem     resets older patches to factory baseline first) BEFORE editing L0
rem  2. Updates L0 UserRules across global + current + all recent workspaces
rem  3. Runs doctor + byte-exact deployment verification
rem
rem  ASCII ONLY, on purpose. cmd.exe mis-parses UTF-8 Chinese inside .bat
rem  files depending on the active code page: it swallows bytes at line
rem  boundaries and executes the fragments as commands. Every user-facing
rem  Chinese message therefore lives in the Python code, not here.
rem
rem  Edit only the CONFIG block below.
rem ==========================================================================
chcp 65001 >nul 2>&1
setlocal enableextensions
title Antigravity Prompt Patcher

rem ---------------------------- CONFIG --------------------------------------
rem PYTHON  : interpreter command. "auto" probes py -3, then python, python3.
rem           May carry args. Put quotes inside the value if the path has
rem           spaces, e.g. set "PYTHON="C:\Py 3\python.exe""
set "PYTHON=auto"
rem AGY_EXE : leave EMPTY for auto-discovery, or set the full path of
rem           language_server.exe when Antigravity is installed somewhere odd
set "AGY_EXE="
rem AGY_RECIPES : rule set file, relative to this folder
set "AGY_RECIPES=recipes\2.31.2.json"
rem --------------------------------------------------------------------------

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
    echo     If Python lives somewhere unusual, set PYTHON at the top of this file.
    pause
    exit /b 2
)

:have_python
echo [1/3] Checking target binary and applying L3 patch (%AGY_RECIPES%)...
%PYTHON% agy_patcher.py quick --from-factory --recipes "%AGY_RECIPES%" %*
set "RC=%errorlevel%"
if not "%RC%"=="0" (
    echo.
    pause
    endlocal & exit /b %RC%
)

echo.
echo [2/3] Updating L0 UserRules across all workspaces...
%PYTHON% agy_patcher.py inject --all-workspaces --workspace "%~dp0." --yes
set "RC=%errorlevel%"
if not "%RC%"=="0" (
    echo [X] L0 UserRules injection failed ^(exit %RC%^).
    pause
    endlocal & exit /b %RC%
)

echo.
echo [3/3] Running read-only verification...
set "FAIL=0"
%PYTHON% agy_patcher.py doctor --recipes "%AGY_RECIPES%"
if errorlevel 1 set "FAIL=1"
%PYTHON% tools\verify_deployment.py --workspace "%~dp0."
if errorlevel 1 set "FAIL=1"
echo.
if not "%FAIL%"=="0" echo [!] Verification reported warnings or failures ^(see above^).
pause
endlocal & exit /b %FAIL%
