#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""agy-prompt-patcher command line entry point.

Two layers, one tool:

    L0  content layer  -- plaintext UserRules (AGENTS.md), no length limit
        python agy_patcher.py scan
        python agy_patcher.py inject --yes
        python agy_patcher.py inject-restore --yes

    L3  binary layer   -- equal-length patch of language_server(.exe)
        python agy_patcher.py status / plan
        python agy_patcher.py apply --yes
        python agy_patcher.py restore --yes

    both
        python agy_patcher.py preflight          <- GO / NO-GO gate, run this first
        python agy_patcher.py auto --yes
        python agy_patcher.py doctor
        python agy_patcher.py gui

Every command is read-only unless it carries ``--yes``. Agent/automation callers
can rely on exit codes: 0 = success, 1 = failure, 2 = confirmation required.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agypatch import __version__  # noqa: E402
from agypatch.config import (  # noqa: E402
    RECIPES_DIR, discover_exe, discovery_report, is_install_dir, utf8_stdout,
)
from agypatch.engine import (AMBIGUOUS, APPLIED, MISSING, READY, apply_plan,  # noqa: E402
                             build_plan, restore)
from agypatch.recipes import RecipeError, load_recipes  # noqa: E402
from agypatch.backup import (find_baseline, list_backups, prune_backups,  # noqa: E402
                             read_pristine, sha256)
from agypatch import quick as quick_flow  # noqa: E402
from agypatch import undo as undo_flow  # noqa: E402
from agypatch.doctor import render as render_doctor, run_doctor  # noqa: E402
from agypatch import inject as l0  # noqa: E402
from agypatch.preflight import render as render_preflight, run_preflight  # noqa: E402
from agypatch.audit import render as render_audit, run_audit  # noqa: E402
from agypatch.drift import diagnose, render as render_drift  # noqa: E402

DEFAULT_RECIPES = RECIPES_DIR / "2.31.2.json"


def resolve_exe(explicit: str | None) -> Path:
    exe = discover_exe(explicit)
    if exe is None:
        print("[X] 找不到 language_server 二进制。")
        print("    用 --exe <路径> 指定，或设置环境变量 AGY_LANGUAGE_SERVER。")
        print()
        print("    已尝试的位置（存在且大于 10MB 的才会被选中）：")
        report = discovery_report()
        if not report:
            print("      （一个都没有。Antigravity 可能装在非默认目录，请用 --exe 指定。）")
        for p, size in report:
            tag = "安装目录" if is_install_dir(p) else "非安装目录"
            print(f"      - [{tag}] {p}  ({size:,} B)")
        sys.exit(2)
    if not explicit and not is_install_dir(exe):
        print(f"[!] 自动选中的不是 Antigravity 安装目录内的二进制：")
        print(f"    {exe}")
        print("    这可能是独立 CLI 版本，规则锚点未必齐全。")
        print("    如确认要打这个目标，请用 --exe 显式指定以跳过本提示。")
        print()
    return exe


def resolve_recipes(explicit: str | None) -> Path:
    p = Path(explicit) if explicit else DEFAULT_RECIPES
    if not p.is_file():
        print(f"[X] 找不到规则集：{p}")
        sys.exit(2)
    return p


def make_plan(args):
    exe = resolve_exe(args.exe)
    rp = resolve_recipes(args.recipes)
    try:
        rs = load_recipes(rp)
    except RecipeError as e:
        print(f"[X] 规则集错误：{e}")
        sys.exit(2)
    data = exe.read_bytes()
    return exe, data, rs, build_plan(exe, data, rs)


def cmd_status(args) -> int:
    exe, _data, rs, plan = make_plan(args)
    print("=" * 96)
    print(f"  agy-prompt-patcher {__version__} · 只读状态")
    print("=" * 96)
    print(f"  二进制   : {exe}")
    print(f"  产品版本 : {plan.product_version}")
    print(f"  大小     : {plan.exe_size} B  ({plan.exe_size/1024/1024:.1f} MB)")
    print(f"  SHA256   : {plan.exe_sha256[:32]}...")
    print(f"  扫描槽数 : {plan.slot_count}")
    print(f"  规则集   : {rs.name}  ({len(rs.recipes)} 条，启用 {len(rs.enabled)} 条)")
    if rs.source:
        print(f"  来源     : {rs.source}")
    print("-" * 96)
    counts = plan.counts()
    print("  状态汇总 : " + ("  ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "无"))
    print("-" * 96)
    print(f"  {'ID':<36}{'组':<16}{'状态':<11}{'偏移':>12}{'槽长':>7}  备注")
    for a in plan.actions:
        off = f"0x{a.offset:x}" if a.offset >= 0 else "-"
        ln = str(a.length) if a.length else "-"
        print(f"  {a.recipe_id:<36}{a.group:<16}{a.status:<11}{off:>12}{ln:>7}  {a.message[:48]}")
    print("-" * 96)
    print(f"  可写 {len(plan.ready)} · 已生效 {len(plan.applied)} · 阻断 {len(plan.blocking)}")
    if plan.blocking:
        print("  [!] 存在阻断项，apply 会拒绝执行。先修正规则集。")
    return 0


def cmd_quick(args) -> int:
    exe, data, rs, plan = make_plan(args)
    return quick_flow.run(
        exe, data, rs, plan,
        assume_yes=args.yes,
        from_factory=getattr(args, "from_factory", False),
    )


def cmd_undo(args) -> int:
    """One-click restore: L3 back to factory bytes, L0 matrix stripped."""
    # Unlike every other command this one still works when the binary cannot be
    # located -- the prompt-matrix channels are independent of the install tree.
    exe = discover_exe(args.exe)
    return undo_flow.run(
        exe,
        scope=args.scope,
        workspace=args.workspace,
        include_gemini=args.include_gemini,
        all_workspaces=args.all_workspaces,
        assume_yes=args.yes,
    )


def cmd_plan(args) -> int:
    _exe, _data, _rs, plan = make_plan(args)
    print("=" * 96)
    print("  补丁计划（纯预览，不写任何文件）")
    print("=" * 96)
    if not plan.ready:
        print("  没有 READY 条目。")
    for a in plan.ready:
        print(f"\n  [{a.recipe_id}]  {a.group} / {a.title}")
        print(f"    offset 0x{a.offset:x}   slot {a.length}B   mode {a.mode}")
        print(f"    - 原文: {a.short_original}")
        print(f"    + 新文: {a.short_new}")
        if a.mode == "replace":
            print(f"    填充空格: {a.length - len(a.new.rstrip(b' '))}B")
    print("\n" + "-" * 96)
    for a in plan.actions:
        if a.status != READY:
            tag = "" if a.status in (APPLIED, MISSING, AMBIGUOUS) else "  [阻断] "
            print(f"  {tag}{a.status:<11} {a.recipe_id:<36} {a.message[:52]}")
    print(f"\n  合计 READY {len(plan.ready)} / APPLIED {len(plan.applied)} / 阻断 {len(plan.blocking)}")
    return 0


def cmd_apply(args) -> int:
    exe, data, rs, plan = make_plan(args)
    if not args.yes:
        print("[X] 写操作必须显式加 --yes。先跑 `plan` 预览。")
        return 2
    result = apply_plan(exe, data, plan, confirm=True)
    for m in result.messages:
        print("  " + m)
    if result.ok:
        print(f"\n[✓] {result.written} 条补丁已写入并逐条读回校验通过。")
        print(f"    备份 ID: {result.backup_id}")
        print(f"    新 SHA256: {result.new_sha256[:32]}...")
        return 0
    return 1


def cmd_restore(args) -> int:
    exe = resolve_exe(args.exe)
    if not args.yes:
        print("[X] 还原必须显式加 --yes。")
        return 2
    backup_id = args.id
    if getattr(args, "factory", False):
        bl = find_baseline(exe)
        if bl is None:
            print("  [X] 本地没有出厂基线备份，无法还原到出厂状态。")
            print("      先在有基线备份的机器上导出，或从 GitHub Release 下载原始版。")
            return 1
        backup_id = bl.id
        print(f"  出厂基线：{bl.id}")
        print(f"  目标 sha：{bl.original_sha256[:16]}  （{bl.size:,} B）")
    ok, msg = restore(exe, backup_id, confirm=True, force=args.force)
    print(("  [✓] " if ok else "  [X] ") + msg)
    return 0 if ok else 1


def cmd_factory(args) -> int:
    """Inspect or export the untouched factory build kept in .agybak/."""
    exe = resolve_exe(args.exe)
    bl = find_baseline(exe)
    if bl is None:
        print("  [!] 没有找到出厂基线备份。")
        print("      说明这台机器第一次被打补丁时就不是已知的出厂构建，")
        print("      或者备份目录被清空过。")
        return 1
    print(f"  基线 ID  : {bl.id}")
    print(f"  创建时间 : {bl.created[:19]}")
    print(f"  大小     : {bl.size:,} B（{bl.size / 1024 / 1024:.1f} MB）")
    print(f"  sha256   : {bl.original_sha256}")
    print(f"  存储模式 : {bl.mode}")

    if not args.export:
        print("\n  加 --export <文件路径> 可导出一份副本（用于归档或上传 Release）。")
        return 0

    try:
        data = read_pristine(exe, bl)
    except (OSError, ValueError) as e:
        print(f"  [X] 导出失败：{e}")
        return 1
    out = Path(args.export).expanduser()
    if out.is_dir():
        out = out / f"{exe.stem}-{bl.original_sha256[:12]}{exe.suffix}"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    got = sha256(out.read_bytes())
    ok = got == bl.original_sha256
    print(f"\n  已导出 : {out}")
    print(f"  校验   : {'通过' if ok else '失败'}  {got[:16]}")
    return 0 if ok else 1


def cmd_backups(args) -> int:
    exe = resolve_exe(args.exe)
    items = list_backups(exe)
    if not items:
        print("  暂无备份。")
        return 0
    print(f"  {'ID':<34}{'创建时间':<22}{'占用':>10}{'补丁数':>8}  {'模式':<8}标记")
    for b in items:
        tag = "出厂基线（永不清理）" if b.is_baseline else ""
        print(f"  {b.id:<34}{b.created[:19]:<22}{b.stored_bytes:>10,}{b.patches:>8}  {b.mode:<8}{tag}")
    total = sum(b.stored_bytes for b in items)
    print(f"\n  合计 {len(items)} 份，占用 {total:,} B（{total / 1024 / 1024:.1f} MB）")
    bl = find_baseline(exe)
    if bl is None:
        print("  [!] 没有出厂基线备份 —— 当前状态无法还原到出厂。")
    else:
        print(f"  出厂基线：{bl.id}  sha256 {bl.original_sha256[:16]}")

    if args.prune:
        if not args.yes:
            print("\n  [X] prune 会删除旧备份，必须显式加 --yes。")
            return 2
        removed, freed = prune_backups(exe, keep=args.keep)
        if not removed:
            print(f"  无需清理（保留 {args.keep} 份）。")
            return 0
        print(f"  已删除 {len(removed)} 份旧备份，释放 {freed:,} B"
              f"（{freed / 1024 / 1024:.1f} MB）")
        print(f"  保留最新 {args.keep} 份：{', '.join(b.id for b in list_backups(exe))}")
    return 0


def cmd_recipes(args) -> int:
    files = sorted(RECIPES_DIR.glob("*.json"))
    if not files:
        print("  没有规则集文件。")
        return 0
    for p in files:
        try:
            rs = load_recipes(p)
            print(f"  {p.name:<24} name={rs.name:<12} min_version={rs.min_version or '-':<10} "
                  f"共 {len(rs.recipes)} 条 / 启用 {len(rs.enabled)} 条")
        except RecipeError as e:
            print(f"  {p.name:<24} [无效] {e}")
    return 0


def cmd_doctor(args) -> int:
    exe = resolve_exe(args.exe)
    rp = resolve_recipes(args.recipes)
    # Check every workspace the IDE actually opens, not just the cwd the CLI
    # happens to be launched from.
    try:
        statuses = l0.scan(all_workspaces=True)
    except Exception:
        statuses = []
    layers = run_doctor(exe, exe.read_bytes(), rp, l0_statuses=statuses)
    print(render_doctor(layers, as_json=args.json))
    return 0 if all(x.ok for x in layers) else 1


# --------------------------------------------------------------------------- L0 layer
def l0_kwargs(args) -> dict:
    return {
        "scope": getattr(args, "scope", "all"),
        "workspace": getattr(args, "workspace", None),
        "payload_name": getattr(args, "payload", None),
        "include_gemini": getattr(args, "include_gemini", False),
        "all_workspaces": getattr(args, "all_workspaces", False),
    }


def cmd_scan(args) -> int:
    statuses = l0.scan(**l0_kwargs(args))
    print(l0.render_scan(statuses, as_json=getattr(args, "json", False)))
    return 0 if all(s.budget_ok for s in statuses) else 1


def cmd_inject(args) -> int:
    kw = l0_kwargs(args)
    kw["position"] = getattr(args, "position", "append")
    rep = l0.inject(**kw, confirm=args.yes)
    print(l0.render_report(rep, dry_run=not args.yes))
    if not rep.ok:
        return 1
    return 0 if args.yes else 2


def cmd_inject_restore(args) -> int:
    kw = l0_kwargs(args)
    rep = l0.restore(
        scope=kw["scope"], workspace=kw["workspace"],
        include_gemini=kw["include_gemini"], all_workspaces=kw["all_workspaces"],
        confirm=args.yes,
    )
    print(l0.render_report(rep, dry_run=not args.yes))
    if not rep.ok:
        return 1
    return 0 if args.yes else 2


def cmd_auto(args) -> int:
    """One-shot silent deployment of both layers, with a strict exit-code contract."""
    if not args.yes:
        print("[X] auto 是写操作，必须显式加 --yes。")
        print("    先跑只读检查：scan / plan / doctor")
        return 2

    kw = l0_kwargs(args)
    kw["position"] = getattr(args, "position", "append")

    # ---- Pre-validate L0 and L3 BEFORE mutating anything on disk -----------
    dry_l0 = l0.inject(**kw, confirm=False)
    if not dry_l0.ok:
        print(l0.render_report(dry_l0, dry_run=True))
        print("[X] L0 预检失败，未改动任何文件。")
        return 1

    try:
        exe = resolve_exe(args.exe)
        rp = resolve_recipes(args.recipes)
        rs = load_recipes(rp)
    except RecipeError as e:
        print(f"[X] 规则集错误：{e}")
        return 1
    data = exe.read_bytes()
    plan = build_plan(exe, data, rs)
    missing = [a for a in plan.actions if a.status == MISSING]
    bl = find_baseline(exe)
    is_factory = sha256(data).lower() in quick_flow.factory_shas()
    needs_reset = bool(
        getattr(args, "from_factory", False)
        and bl is not None
        and not is_factory
        and (missing or plan.ready)
    )
    already_l3 = bool(not plan.ready and not needs_reset and plan.applied and not missing)

    if plan.blocking:
        print(f"[X] L3 存在 {len(plan.blocking)} 条阻断项，未改动任何文件。")
        return 1
    if not already_l3 and not plan.ready and not needs_reset:
        print("[X] L3 没有可写入的规则（可能规则集与当前版本不匹配），未改动任何文件。")
        return 1
    if not already_l3:
        from agypatch.config import running_processes
        procs = running_processes(exe)
        if procs:
            print("[X] Antigravity 还在运行，无法写入 L3 二进制，未改动任何文件：")
            print("    进程：" + ", ".join(procs))
            print("    请先完全退出 Antigravity（并检查任务管理器无 language_server 残留）后重试。")
            return 1

    # ---- L0: plaintext UserRules ------------------------------------------
    rep = l0.inject(**kw, confirm=True)
    print(l0.render_report(rep, dry_run=False))
    if not rep.ok:
        print("[X] L0 注入失败，已中止，未触碰二进制。")
        return 1

    # ---- L3: equal-length binary patch ------------------------------------
    print("-" * 92)
    print("  L3 二进制层")
    if already_l3:
        print("  [=] L3 二进制已处于当前规则集的最新部署状态，无需重写。")
        print(f"\n[✓] 双层部署已是最新状态：L0 本次写入 {rep.written} 通道 · L3 {len(plan.applied)} 条规则已生效。")
        return 0

    if needs_reset and bl is not None:
        ok, msg = restore(exe, bl.id, confirm=True)
        if not ok:
            print(f"  [X] 恢复出厂基线失败：{msg}")
            return 1
        data = exe.read_bytes()
        plan = build_plan(exe, data, rs)
    result = apply_plan(exe, data, plan, confirm=True)
    for m in result.messages:
        print("  " + m)
    if result.ok:
        print(f"\n[✓] 双层部署完成：L0 写入 {rep.written} 通道 · L3 写入 {result.written} 处补丁。")
        print("    请重启 Antigravity，按 docs/验证探针.md 跑运行时探针。")
        return 0
    print("\n[!] L0 已生效，L3 未写入（多为进程仍在运行或存在阻断项）。")
    print("    完全退出 Antigravity 后单独执行：python agy_patcher.py apply --yes")
    return 1


def cmd_preflight(args) -> int:
    """Single read-only GO / NO-GO gate. 0 = GO, 1 = NO-GO."""
    exe = resolve_exe(args.exe)
    rp = resolve_recipes(args.recipes)
    pf = run_preflight(exe, rp, **l0_kwargs(args))
    print(render_preflight(pf, as_json=getattr(args, "json", False)))
    return 0 if pf.go else 1


def cmd_audit(args) -> int:
    """Pre-delivery audit against a foreign binary. 0 = deliverable, 1 = no-go."""
    exe = resolve_exe(args.exe)
    rps = args.recipes or [str(DEFAULT_RECIPES)]
    res = run_audit(exe, rps, expect_sha=args.expect_sha,
                    allow_modified=args.allow_modified,
                    allow_running=args.allow_running)
    text = render_audit(res, as_json=getattr(args, "json", False))
    print(text)
    if getattr(args, "out", None):
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n", encoding="utf-8")
        print(f"\n报告已写入：{p}")
    return 0 if res.verdict != "NO-GO" else 1


def cmd_drift(args) -> int:
    """Explain why anchors stopped matching on a new build. Read-only."""
    exe = resolve_exe(args.exe)
    rps = args.recipes or [str(DEFAULT_RECIPES)]
    rows = diagnose(exe, rps, top=args.top, limit=args.limit)
    print(render_drift(rows, as_json=getattr(args, "json", False)))
    return 0 if not rows else 0


def cmd_gui(args) -> int:
    try:
        from agypatch.gui import launch
    except Exception as e:  # ImportError or _tkinter.TclError on headless hosts
        print(f"[X] 桌面界面不可用（无 tkinter 或无图形会话）：{e}")
        print("    请改用命令行：python agy_patcher.py status / plan / apply --yes")
        return 2
    launch(exe=args.exe, recipes=args.recipes)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="agy_patcher.py",
        description="Antigravity 提示词双层补丁工具 · L0 内容注入 + L3 等长二进制改写",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=("部署前: preflight        (只读 GO/NO-GO，退出码 0=GO 1=NO-GO)\n"
                "L0 内容层: scan / inject --yes / inject-restore --yes\n"
                "交付他人: audit（目标审核）/ drift（版本漂移定位），均只读\n"
                "L3 二进制层: status / plan / apply --yes / restore --yes / backups\n"
                "双层一键: auto --yes   (退出码 0=成功 1=失败 2=未确认)\n"
                "一键还原: undo --yes   (二进制回出厂 + 清除提示词注入)\n"
                "自检与界面: doctor / recipes / gui\n"
                "部署后验证: python agy_patcher.py doctor  →  docs/验证探针.md\n"
                "升级后先跑: python tools/gen_recipes.py --report-only"),
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command")

    def common(sp):
        sp.add_argument("--exe", help="language_server 路径（默认自动发现 / AGY_LANGUAGE_SERVER）")
        sp.add_argument("--recipes", help=f"规则集 JSON（默认 {DEFAULT_RECIPES.name}）")

    def l0_common(sp):
        sp.add_argument("--scope", choices=("all", "global", "project"), default="all",
                        help="注入范围（默认 all：全局 + 当前工作区）")
        sp.add_argument("--workspace", help="项目级通道的工作区根目录（默认当前目录）")
        sp.add_argument("--all-workspaces", action="store_true",
                        help="广播到 Antigravity 最近打开的所有工作区（从 storage.json 只读发现）")
        sp.add_argument("--payload", help=f"提示词矩阵文件（默认 payloads/{l0.DEFAULT_PAYLOAD}）")
        sp.add_argument("--include-gemini", action="store_true",
                        help="同时处理 ~/.gemini/GEMINI.md（仅当文件已存在）")

    l0_cmds = ("scan", "inject", "inject-restore", "auto", "preflight", "undo")
    for name, fn, helptext in (
        ("preflight", cmd_preflight, "部署前只读总闸：GO / NO-GO（退出码 0/1）"),
        ("scan", cmd_scan, "L0 只读雷达：通道存在性 / 注入状态 / 预算用量"),
        ("inject", cmd_inject, "L0 增量注入提示词矩阵（--yes 才写；用户原文零丢失）"),
        ("inject-restore", cmd_inject_restore, "L0 还原：剥离标记块或从永久备份恢复（--yes 才写）"),
        ("auto", cmd_auto, "双层一键静默部署（L0 注入 → L3 补丁；必须 --yes）"),
        ("status", cmd_status, "L3 只读总览：二进制信息 + 每条规则命中状态"),
        ("quick", cmd_quick, "一键装配：匹配数 / 匹配率 / 确认后自动备份写入"),
        ("undo", cmd_undo, "一键还原：二进制回到出厂 + 清除提示词注入（显示状态 → 确认）"),
        ("plan", cmd_plan, "L3 只读预览：逐条列出将要写入的原文/新文"),
        ("apply", cmd_apply, "L3 应用补丁（必须 --yes；自动备份 + 读回校验）"),
        ("restore", cmd_restore, "L3 从备份还原出厂字节（--factory 直接回出厂；必须 --yes）"),
        ("backups", cmd_backups, "列出 .agybak 里的备份，标注出厂基线"),
        ("factory", cmd_factory, "查看/导出未打补丁的出厂基线（--export 写副本）"),
        ("recipes", cmd_recipes, "列出可用规则集"),
        ("doctor", cmd_doctor, "六层只读自检：二进制/规则/计划/运行时/落地/L0"),
        ("gui", cmd_gui, "启动桌面 GUI"),
    ):
        sp = sub.add_parser(name, help=helptext)
        if name not in ("scan", "inject", "inject-restore"):
            common(sp)
        if name in l0_cmds:
            l0_common(sp)
        if name in ("apply", "quick", "inject", "inject-restore", "auto", "undo"):
            sp.add_argument("--yes", action="store_true", help="确认写入")
        if name in ("quick", "auto"):
            sp.add_argument("--from-factory", action="store_true",
                            help="若已有旧补丁残留且存在出厂基线，先还原出厂再重装新版规则")
        if name in ("inject", "auto"):
            sp.add_argument("--position", choices=("append", "prepend"), default="append",
                            help="矩阵块位置：append 追加到末尾（默认）/ prepend 前置到开头")
        if name == "restore":
            sp.add_argument("--yes", action="store_true", help="确认还原")
            sp.add_argument("--id", help="指定备份 ID（默认最新）")
            sp.add_argument("--factory", action="store_true", help="还原到出厂基线（忽略时间顺序）")
            sp.add_argument("--force", action="store_true", help="忽略 patched hash 不匹配")
        if name == "factory":
            sp.add_argument("--export", metavar="PATH", help="导出一份出厂二进制副本")
        if name == "backups":
            sp.add_argument("--prune", action="store_true",
                            help="清理旧备份，只保留最新 --keep 份（出厂基线永不清理）")
            sp.add_argument("--keep", type=int, default=1, help="保留份数（默认 1）")
            sp.add_argument("--yes", action="store_true", help="确认删除")
        if name in ("doctor", "scan", "preflight"):
            sp.add_argument("--json", action="store_true", help="输出 JSON 便于脚本消费")
        sp.set_defaults(func=fn)

    # ---- delivery-oriented commands (foreign target / new build) -----------
    for name, fn, helptext in (
        ("audit", cmd_audit, "交付前安全审核：目标是否出厂未改 / 锚点 / 字长 / 可写（0=可交付）"),
        ("drift", cmd_drift, "版本漂移诊断：锚点缺失时定位新位置并给出建议锚点"),
    ):
        sp = sub.add_parser(name, help=helptext)
        sp.add_argument("--exe", help="language_server 路径（默认自动发现）")
        sp.add_argument("--recipes", action="append",
                        help="规则集 JSON，可重复（默认两套都查）")
        sp.add_argument("--json", action="store_true", help="输出 JSON")
        if name == "audit":
            sp.add_argument("--expect-sha", help="期望的 SHA256 前缀（交付时锁定源安装包）")
            sp.add_argument("--allow-modified", action="store_true",
                            help="指纹/基线不符时只警告不阻断")
            sp.add_argument("--allow-running", action="store_true",
                            help="进程仍在运行时只警告（写入前仍需退出）")
            sp.add_argument("--out", help="把报告写入文件（.md 或 .json）")
        else:
            sp.add_argument("--top", type=int, default=3, help="每条规则给出几个候选位置")
            sp.add_argument("--limit", type=int, default=0, help="最多诊断几条规则（0=全部）")
        sp.set_defaults(func=fn)
    return p


def main() -> int:
    utf8_stdout()
    p = build_parser()
    args = p.parse_args()
    if not args.command:
        p.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
