# -*- coding: utf-8 -*-
"""Console-only, three-number assembly flow.

This is what the double-clickable launcher calls. It answers exactly three
questions and nothing else:

1. how many recipes matched and can be applied
2. what percentage of the rule set that is
3. apply everything now? (Y/n)

No window, no tables, no per-recipe listing -- ``status``/``plan`` still exist
for anyone who wants the detail.
"""
from __future__ import annotations

import sys

from . import engine as _engine
from .backup import factory_shas, find_baseline, list_backups
from .engine import APPLIED, MISSING, READY, Plan, apply_plan
from .recipes import RecipeSet

RULE = "=" * 64
THIN = "-" * 64


def _human(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


def _pct(part: int, whole: int) -> str:
    if whole <= 0:
        return "0%"
    value = part * 100.0 / whole
    if value >= 99.95:
        return "100%"
    return f"{value:.0f}%"


def estimate_backup_bytes(plan: Plan) -> int:
    """Rough size of a compact backup: the slot bytes, base64, plus JSON overhead."""
    payload = sum(len(a.original) for a in plan.ready)
    return int(payload * 4 / 3) + 1200


def render(plan: Plan, rs: RecipeSet, *, from_factory: bool = False) -> str:
    total = len(rs.enabled)
    ready = plan.ready
    applied = plan.applied
    missing = [a for a in plan.actions if a.status == MISSING]
    # A rule can own several slots (network bans repeat ~14 times), so count
    # rules for the percentage and slots for the work: "22 / 22, 41 slots".
    ok_rules = {a.recipe_id for a in plan.actions if a.status in (READY, APPLIED)}
    matched = len(ok_rules)

    lines = [
        RULE,
        "  Antigravity 提示词补丁 · 一键装配",
        RULE,
        f"  目标     {plan.exe}",
        f"  版本     {plan.product_version}          大小 {plan.exe_size / 1024 / 1024:.1f} MB",
        f"  规则集   {rs.name}（启用 {total} / 共 {len(rs.recipes)}）",
        THIN,
        f"  已匹配   {matched} / {total} 条      匹配率 {_pct(matched, total)}",
        f"  可执行   {len(ready)} 处",
        f"  已装配   {len(applied)} 条",
        f"  未匹配   {len({a.recipe_id for a in missing})} 条",
        THIN,
    ]
    if ready:
        lines.append(f"  备份     约 {_human(estimate_backup_bytes(plan))}"
                     "（只存被替换的字节，不复制整份 exe）")
    else:
        extra = [b for b in list_backups(plan.exe) if not b.is_baseline]
        if extra:
            lines.append(f"  备份     {len(extra)} 份，共 "
                         f"{_human(sum(b.stored_bytes for b in extra))}")

    # The factory build is the one thing that cannot be recreated later, so its
    # state is always reported before any write.
    bl = find_baseline(plan.exe)
    is_factory = plan.exe_sha256.lower() in factory_shas()
    if bl is not None:
        lines.append(f"  出厂版   已保留 {bl.id[:15]}…（{_human(bl.stored_bytes)}）永不清理")
    elif is_factory:
        lines.append("  出厂版   本次装配前自动建立并永久保留")
    else:
        lines.append("  出厂版   缺失（当前已非出厂构建，无法补建）")

    if from_factory and bl is not None and not is_factory and (missing or ready):
        lines.append(f"  重装     检测到旧补丁在位，确认后将先回出厂基线再重装全部 {total} 条规则")

    lines.append("  还原     python agy_patcher.py restore --factory --yes")
    lines.append(RULE)
    return "\n".join(lines)


def _ask(question: str) -> bool:
    """Y/n prompt. Non-interactive stdin defaults to no."""
    try:
        if not sys.stdin or not sys.stdin.isatty():
            print(f"  {question} > 非交互环境，跳过。加 --yes 可直接装配。")
            return False
    except (AttributeError, ValueError):
        return False
    try:
        answer = input(f"  {question} ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer in ("", "y", "yes", "是")


def run(exe, data, rs: RecipeSet, plan: Plan, *, assume_yes: bool = False,
        from_factory: bool = False) -> int:
    print(render(plan, rs, from_factory=from_factory))

    blocking = plan.blocking
    if blocking:
        print(f"  [X] {len(blocking)} 条规则无法安全写入：")
        for a in blocking[:5]:
            print(f"      {a.recipe_id}  {a.message[:70]}")
        if len(blocking) > 5:
            print(f"      ... 另有 {len(blocking) - 5} 条")
        print("      未改动任何字节。")
        return 1

    missing = [a for a in plan.actions if a.status == MISSING]
    bl = find_baseline(plan.exe)
    is_factory = plan.exe_sha256.lower() in factory_shas()
    needs_reset = bool(from_factory and bl is not None and not is_factory and (missing or plan.ready))

    if not plan.ready and not needs_reset:
        if plan.applied and not missing:
            print("  [OK] 已经装配完成，无需重复操作。")
            print("       如需还原：python agy_patcher.py restore --factory --yes")
            return 0
        print("  [X] 没有可写入的规则，可能规则集与当前版本不匹配。")
        print("      未改动任何字节。先跑 `python agy_patcher.py drift` 定位新锚点。")
        return 1

    procs = _engine.running_processes(plan.exe)
    if procs:
        print("  [!] Antigravity 还在运行，现在写入会被拒绝。")
        print(f"      进程：{', '.join(procs)}")
        print("      请先完全退出 Antigravity，并确认任务管理器里没有")
        print("      language_server.exe 残留，然后再运行一次。")
        print("      未改动任何字节。")
        return 1

    if not assume_yes and not _ask("是否现在一键装配？[Y/n]"):
        print("  已取消，未改动任何字节。")
        return 2

    if needs_reset and bl is not None:
        print(f"  先恢复出厂基线 {bl.id} ...")
        ok, msg = _engine.restore(exe, bl.id, confirm=True)
        if not ok:
            print(f"  [X] 恢复出厂基线失败：{msg}")
            return 1
        data = exe.read_bytes()
        plan = _engine.build_plan(exe, data, rs)
        if plan.blocking or not plan.ready:
            print("  [X] 恢复出厂基线后未能生成有效补丁计划，未继续写入。")
            return 1

    print("  装配中 ...")
    result = apply_plan(exe, data, plan, confirm=True)
    if not result.ok:
        for m in result.messages:
            print("  [X] " + m)
        return 1

    n_rules = len({a.recipe_id for a in plan.ready}) or result.written
    unit = (f"{result.written} 条" if n_rules == result.written
            else f"{n_rules} 条规则（{result.written} 处）")
    print(f"  [OK] {unit}已写入，逐条读回校验通过")
    print(f"       备份 {result.backup_id}（{_human(result.backup_bytes)}）")
    if result.backup_is_baseline:
        print("       这是出厂基线，已标记为永不清理")
    print("       重启 Antigravity 后生效")
    print("       如需还原：python agy_patcher.py restore --factory --yes")
    return 0
