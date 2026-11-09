@echo off
chcp 65001 >nul 2>&1
setlocal
rem ==========================================================================
rem  agy-prompt-patcher  启动脚本（Windows 双击）
rem  所有可配置项集中在下面这一段，改完保存即可，不用动其它文件
rem ==========================================================================
set "PYTHON=py -3"                           :: Python 命令，可带参数；路径含空格请把引号写进值里
set "AGY_EXE="                               :: 留空=自动发现；或填 language_server.exe 完整路径
set "AGY_RECIPES=recipes\2.29.0.json"        :: 规则集（相对仓库根目录）
set "AGY_MODE=gui"                           :: gui=桌面界面 / status=只读命令行
rem ==========================================================================

cd /d "%~dp0.."
if not "%AGY_EXE%"=="" set "AGY_LANGUAGE_SERVER=%AGY_EXE%"

echo [*] 工作目录: %CD%
echo [*] 解释器  : %PYTHON%

rem 无 tkinter 时自动降级，避免双击后白屏无输出
%PYTHON% -c "import tkinter" >nul 2>&1
if errorlevel 1 (
    echo [!] 当前解释器没有 tkinter，自动降级为只读命令行模式。
    echo     如需桌面界面，把上方 PYTHON 改成带 tkinter 的解释器（例如官方 CPython）。
    set "AGY_MODE=status"
)

if /I "%AGY_MODE%"=="gui" (
    %PYTHON% agy_patcher.py gui --recipes "%AGY_RECIPES%"
) else (
    %PYTHON% agy_patcher.py status --recipes "%AGY_RECIPES%"
    echo.
    pause
)
if errorlevel 1 (
    echo.
    echo [X] 运行失败，请确认 Python 3.9+ 与上方 PYTHON 配置正确。
    pause
)
endlocal
