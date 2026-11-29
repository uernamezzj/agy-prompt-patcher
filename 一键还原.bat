@echo off
rem ==========================================================================
rem  agy-prompt-patcher  ONE-CLICK RESTORE  -- double-click this file
rem
rem  Puts Antigravity back to the way it shipped:
rem    L3  rebuilds language_server.exe from the permanent factory backup
rem    L0  strips the injected prompt matrix from every AGENTS.md channel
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
title Antigravity Prompt Patcher - Restore

rem ---------------------------- CONFIG --------------------------------------
rem PYTHON  : interpreter command. "auto" probes py -3, then python, python3.
rem           May carry args. Put quotes inside the value if the path has
rem           spaces, e.g. set "PYTHON="C:\Py 3\python.exe""
set "PYTHON=auto"
rem AGY_EXE : leave EMPTY for auto-discovery, or set the full path of
rem           language_server.exe when Antigravity is installed somewhere odd
set "AGY_EXE="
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
rem Include both this project folder and every workspace Antigravity has
rem opened, plus optional ~/.gemini/GEMINI.md if injected.
%PYTHON% agy_patcher.py undo --workspace "%~dp0." --all-workspaces --include-gemini %*
set "RC=%errorlevel%"
echo.
pause
endlocal & exit /b %RC%
