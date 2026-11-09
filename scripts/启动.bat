@echo off
rem ==========================================================================
rem  agy-prompt-patcher  launcher (double-click on Windows)
rem
rem  ASCII ONLY -- on purpose. cmd.exe mis-parses UTF-8 Chinese inside .bat
rem  files depending on the active code page, which silently swallows the
rem  first bytes of the following line and breaks option parsing.
rem  All user-facing Chinese messages live in the Python code instead.
rem
rem  Edit only the CONFIG block below.
rem ==========================================================================
chcp 65001 >nul 2>&1
setlocal enableextensions

rem ---------------------------- CONFIG --------------------------------------
rem PYTHON  : interpreter command. May carry args. Leave as "auto" to probe
rem           py -3, then python, then python3. Put quotes inside the value if
rem           the path has spaces, e.g. set "PYTHON="C:\Py 3\python.exe""
set "PYTHON=auto"
rem AGY_EXE : leave EMPTY for auto-discovery, or set a full language_server path
set "AGY_EXE="
rem AGY_RECIPES : rule set, relative to the repo root
set "AGY_RECIPES=recipes\2.29.0.json"
rem AGY_MODE : gui = desktop window / status = read-only console listing
set "AGY_MODE=gui"
rem --------------------------------------------------------------------------

cd /d "%~dp0.."
if errorlevel 1 (
    echo [X] Cannot enter the repo root: %~dp0..
    pause
    exit /b 2
)

if not "%AGY_EXE%"=="" set "AGY_LANGUAGE_SERVER=%AGY_EXE%"

rem -- resolve the interpreter -----------------------------------------------
if /I not "%PYTHON%"=="auto" goto have_python

set "PYTHON="
for %%C in ("py -3" "python" "python3") do (
    if not defined PYTHON (
        %%~C -c "import sys; sys.exit(0 if sys.version_info>=(3,9) else 1)" >nul 2>&1
        if not errorlevel 1 set "PYTHON=%%~C"
    )
)
if not defined PYTHON (
    echo [X] No Python 3.9+ found ^(tried: py -3, python, python3^).
    echo     Install Python 3.9 or newer, then run this file again.
    echo     If Python lives somewhere unusual, set PYTHON at the top of this file.
    pause
    exit /b 2
)

:have_python
echo [*] Working dir : %CD%
echo [*] Interpreter : %PYTHON%
echo.

rem -- pick a mode that this interpreter can actually run ---------------------
%PYTHON% -c "import tkinter" >nul 2>&1
if errorlevel 1 (
    echo [!] This Python has no tkinter, so the desktop UI is unavailable.
    echo     Falling back to console mode. For the GUI, install tkinter or
    echo     point PYTHON at an interpreter that ships it.
    echo.
    set "AGY_MODE=status"
)

if /I "%AGY_MODE%"=="gui" (
    %PYTHON% agy_patcher.py gui --recipes "%AGY_RECIPES%"
    goto done
)

%PYTHON% agy_patcher.py status --recipes "%AGY_RECIPES%"
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" (
    echo [X] Run failed with exit code %RC%.
    echo     If the binary was not found, set AGY_EXE at the top of this file
    echo     to the full path of language_server.exe.
)
pause

:done
endlocal
