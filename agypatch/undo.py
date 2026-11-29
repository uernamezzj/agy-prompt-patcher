# -*- coding: utf-8 -*-
"""Console-only restore flow: put Antigravity back the way it shipped.

The double-clickable ``一键还原.bat`` calls this. Both layers are reverted in
one pass:

* **L3 binary** -- bytes are rebuilt from the permanent factory baseline
  backup, then the SHA256 of what was written is checked against the manifest.
* **L0 prompt matrix** -- the marked block is stripped from every channel
  (or the pristine file is restored when a permanent backup exists).

Nothing is written until an explicit ``Y`` is given. The binary step is skipped
when it already holds shipping bytes, and the factory backup is never deleted,
so the operation can be repeated any number of times.
"""
from __future__ import annotations

import sys

from . import engine as _engine
from . import inject as l0
from .backup import find_baseline, sha256

RULE = "=" * 64
THIN = "-" * 64


def _human(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


def _ask(question: str) -> bool:
    """Y/n prompt. Non-interactive stdin defaults to no (never write blind)."""
    try:
        if not sys.stdin or not sys.stdin.isatty():
            print(f"  {question} > 非交互环境，跳过。加 --yes 可直接还原。")
            return False
    except (AttributeError, ValueError):
        return False
    try:
        answer = input(f"  {question} ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer in ("", "y", "yes", "是")


def render(exe, bl, current_sha: str, injected: list) -> str:
    lines = [RULE, "  Antigravity 提示词补丁 · 一键还原", RULE]

    if exe is None:
        lines.append("  二进制   未找到 language_server（跳过 L3，只还原提示词）")
    else:
        lines.append(f"  二进制   {exe}")
        if bl is None:
            lines.append("  L3 状态  没有出厂基线备份 —— 二进制层无法还原")
        elif current_sha and current_sha == bl.original_sha256.lower():
            lines.append("  L3 状态  已经是出厂状态，无需改动")
        else:
            lines.append(f"  L3 状态  已装配（sha {current_sha[:12]}…）")
            lines.append(f"  还原到   出厂基线 {bl.id}")
            lines.append(f"           备份占用 {_human(bl.stored_bytes)}"
                         f"，原文件 {_human(bl.size)}")

    if injected:
        lines.append(f"  L0 提示词  {len(injected)} 个通道已注入，将一并清除")
        for st in injected[:6]:
            lines.append(f"           {st.label}")
        if len(injected) > 6:
            lines.append(f"           ... 另有 {len(injected) - 6} 个")
    else:
        lines.append("  L0 提示词  未注入，无需处理")

    lines.append(THIN)
    lines.append("  出厂备份永远不会被删除，随时可以重新装配")
    lines.append(RULE)
    return "\n".join(lines)


def run(exe, *, scope: str = "all", workspace=None, include_gemini: bool = False,
        all_workspaces: bool = False, assume_yes: bool = False) -> int:
    """Return 0 = restored (or nothing to do), 1 = failed, 2 = not confirmed."""
    bl = find_baseline(exe) if exe is not None else None

    current_sha = ""
    if exe is not None:
        try:
            current_sha = sha256(exe.read_bytes())
        except OSError:
            exe = None
            bl = None

    already = bool(bl and current_sha and current_sha == bl.original_sha256.lower())

    try:
        statuses = l0.scan(scope=scope, workspace=workspace,
                           include_gemini=include_gemini,
                           all_workspaces=all_workspaces)
    except (OSError, ValueError) as e:
        print(f"  [!] 提示词通道扫描失败：{e}")
        statuses = []
    injected = [s for s in statuses if s.injected]

    print(render(exe, bl, current_sha, injected))

    if already and not injected:
        print("  [OK] 当前就是出厂状态，未改动任何字节。")
        return 0

    if bl is None and not already and not injected:
        print("  [X] 没有可还原的内容：二进制不是出厂构建且缺基线备份，提示词也未注入。")
        print("      从 GitHub Release 下载原始版覆盖，或用 --exe 指定正确的二进制。")
        return 1

    if not assume_yes and not _ask("是否现在还原？[Y/n]"):
        print("  已取消，未改动任何字节。")
        return 2

    rc = 0

    # ---- L3: rebuild the binary from the permanent factory backup ----------
    if exe is not None and bl is not None and not already:
        procs = _engine.running_processes(exe)
        if procs:
            print("  [!] Antigravity 还在运行，二进制被占用。")
            print(f"      进程：{', '.join(procs)}")
            print("      请先完全退出 Antigravity，并确认任务管理器里没有")
            print("      language_server.exe 残留，然后再运行一次。")
            print("      未改动任何字节。")
            return 1
        print("  还原二进制中 ...")
        ok, msg = _engine.restore(exe, bl.id, confirm=True)
        if ok:
            print(f"  [OK] 二进制已回到出厂状态（{bl.original_sha256[:12]}…）")
        else:
            print(f"  [X] 二进制还原失败：{msg}")
            rc = 1
    elif already:
        print("  [=] 二进制已是出厂状态，跳过")

    # ---- L0: strip the prompt matrix --------------------------------------
    if injected:
        rep = l0.restore(scope=scope, workspace=workspace,
                         include_gemini=include_gemini,
                         all_workspaces=all_workspaces, confirm=True)
        if rep.ok:
            print(f"  [OK] 提示词已还原 {rep.written} 个通道")
        else:
            print(f"  [X] 提示词还原有 {len(rep.blocked)} 个通道失败")
            for m in rep.blocked[:5]:
                print("      " + m)
            rc = 1
    else:
        print("  [=] 提示词未注入，跳过")

    if rc == 0:
        print()
        if exe is not None and bl is None and not already:
            print("  部分完成：已清除 L0 提示词；L3 二进制因缺少出厂基线备份未还原。")
        else:
            print("  完成。重启 Antigravity 后生效。")
        print("  想再装配：双击 启动.bat")
    return rc
