#!/usr/bin/env bash
# ==========================================================================
#  agy-prompt-patcher 启动脚本（Linux / macOS）
#  所有可配置项集中在下面这一段
# ==========================================================================
PYTHON="${PYTHON:-python3}"                  # Python 解释器
AGY_EXE="${AGY_EXE:-}"                       # 留空=自动发现
AGY_RECIPES="${AGY_RECIPES:-recipes/2.29.0.json}"
AGY_MODE="${AGY_MODE:-status}"               # status=只读 / gui=桌面界面
# ==========================================================================

cd "$(dirname "$0")/.." || exit 1
[ -n "$AGY_EXE" ] && export AGY_LANGUAGE_SERVER="$AGY_EXE"

echo "[*] 工作目录: $PWD"
if [ "$AGY_MODE" = "gui" ]; then
    exec "$PYTHON" agy_patcher.py gui --recipes "$AGY_RECIPES"
else
    "$PYTHON" agy_patcher.py status --recipes "$AGY_RECIPES"
fi
