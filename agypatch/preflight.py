# -*- coding: utf-8 -*-
r"""Single-shot deployment preflight (read-only GO / NO-GO gate).

``doctor`` answers "what is the current state across six layers"; ``preflight``
answers a narrower, actionable question: "can I run ``auto --yes`` right now?"
It consolidates every hard precondition into one verdict and one exit code, so
an agent or a CI job can decide without parsing six different commands.

Exit contract: 0 = GO, 1 = NO-GO. Nothing here writes to any file.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from . import inject as l0
from .backup import list_backups
from .config import running_processes
from .engine import build_plan
from .recipes import RecipeError, load_recipes


@dataclass(frozen=True)
class Check:
    key: str
    label: str
    ok: bool
    detail: str
    blocking: bool = True       # a False here -> NO-GO
    value: object = None

    def as_dict(self) -> dict:
        return {
            "key": self.key, "label": self.label, "ok": self.ok,
            "detail": self.detail, "blocking": self.blocking, "value": self.value,
        }


@dataclass
class Preflight:
    checks: list[Check]

    @property
    def go(self) -> bool:
        return all(c.ok for c in self.checks if c.blocking)

    @property
    def blockers(self) -> list[Check]:
        return [c for c in self.checks if c.blocking and not c.ok]

    def as_dict(self) -> dict:
        return {
            "go": self.go,
            "blockers": [c.key for c in self.blockers],
            "checks": [c.as_dict() for c in self.checks],
        }


def run_preflight(exe: Path, recipe_path: str | Path, *,
                  scope: str = "all", workspace: str | os.PathLike[str] | None = None,
                  payload_name: str | None = None,
                  include_gemini: bool = False,
                  all_workspaces: bool = False) -> Preflight:
    checks: list[Check] = []

    # ---- [1] target binary -------------------------------------------------
    try:
        data = exe.read_bytes()
        checks.append(Check(
            "binary", "二进制", True,
            f"{exe.name} · {len(data)} B · {exe.parent}",
            value={"path": str(exe), "size": len(data)},
        ))
    except OSError as e:
        checks.append(Check("binary", "二进制", False, f"读取失败：{e}", value=None))
        return Preflight(checks)

    # ---- [2] L3 patch plan -------------------------------------------------
    try:
        rs = load_recipes(recipe_path)
        plan = build_plan(exe, data, rs)
        ready, blocked = len(plan.ready), len(plan.blocking)
        # An already-deployed binary has READY=0 / APPLIED=N. That is a GO
        # (idempotent re-run), not a failure -- only real blockers matter.
        ok = blocked == 0 and (ready > 0 or len(plan.applied) > 0)
        checks.append(Check(
            "l3_plan", "L3 补丁计划", ok,
            (f"{plan.product_version} · {plan.slot_count} 槽 · READY {ready} · "
             f"APPLIED {len(plan.applied)} · 阻断 {blocked} · "
             f"将写入 {sum(a.length for a in plan.ready)} B"),
            value={"version": plan.product_version, "slots": plan.slot_count,
                   "ready": ready, "applied": len(plan.applied), "blocking": blocked},
        ))
    except (RecipeError, OSError, ValueError) as e:
        checks.append(Check("l3_plan", "L3 补丁计划", False, f"构建失败：{e}", value=None))

    # ---- [3] L0 payload ----------------------------------------------------
    try:
        pp, payload = l0.load_payload(payload_name)
        size = len(payload.encode("utf-8"))
        checks.append(Check(
            "l0_payload", "L0 提示词矩阵", size > 0,
            f"{pp.name} · {size} B · v{l0.MATRIX_VERSION}",
            value={"path": str(pp), "size": size},
        ))
    except (OSError, ValueError) as e:
        payload = ""
        checks.append(Check("l0_payload", "L0 提示词矩阵", False, str(e), value=None))

    # ---- [4] L0 channels + dual budget gate -------------------------------
    statuses = l0.scan(scope, workspace, payload_name, include_gemini, all_workspaces)
    total_tokens = sum(s.est_tokens for s in statuses)
    bad = [s for s in statuses if not s.budget_ok]
    budget_ok = bool(statuses) and not bad and total_tokens <= l0.MAX_RULE_TOKENS
    biggest = max((s.size for s in statuses), default=0)
    detail = (f"{len(statuses)} 通道 · 合计 ~{total_tokens}/{l0.MAX_RULE_TOKENS} tokens"
              f" · 注入后最大单文件 {biggest}/{l0.MAX_FILE_BYTES} B")
    if bad:
        detail += " · 超预算通道：" + ", ".join(s.label for s in bad)
    checks.append(Check(
        "l0_budget", "L0 预算门禁", budget_ok, detail,
        value={"channels": len(statuses), "total_tokens": total_tokens,
               "max_file_bytes": biggest, "over_budget": [s.label for s in bad]},
    ))

    # ---- [2b] single-model scope lock (informational) ----------------------
    try:
        locked = load_recipes(recipe_path)
        # Tolerate lightweight stand-ins used by unit tests / callers that
        # inject a pre-built object instead of a real RecipeSet.
        out_of_scope = list(getattr(locked, "excluded", []) or [])
        leaked = [r.id for r in out_of_scope if r.enabled]
        ids_txt = ", ".join(r.id for r in out_of_scope) or "无"
        checks.append(Check(
            "scope_lock", "单模型范围锁", not leaked,
            (f"目标 gemini-3.8-flash-* · 原厂端点不变 · 范围外 {len(out_of_scope)} 条"
             f"（{ids_txt}） · 加载期强制禁用"
             + (f" · 泄漏：{', '.join(leaked)}" if leaked else "")),
            blocking=False,
            value={"excluded": [r.id for r in out_of_scope], "leaked": leaked},
        ))
    except (RecipeError, OSError) as e:
        checks.append(Check("scope_lock", "单模型范围锁", True,
                            f"检查跳过：{e}", blocking=False))

    # ---- [5] write access / backup baseline (informational) ---------------
    try:
        writable = os.access(exe, os.W_OK) and os.access(exe.parent, os.W_OK)
        backups = list_backups(exe)
        checks.append(Check(
            "backup", "备份与写权限", True,
            (f"目录可写 {writable} · 现有备份 {len(backups)} 份"
             " · 首次 apply 会自动封存原版"),
            blocking=False,
            value={"dir_writable": writable, "backups": len(backups)},
        ))
    except OSError as e:
        checks.append(Check("backup", "备份与写权限", True, f"检查跳过：{e}", blocking=False))

    # ---- [6] process guard -- the only condition the user controls --------
    procs = running_processes(exe)
    checks.append(Check(
        "processes", "运行时占用", not procs,
        ("无相关进程，可安全写入" if not procs else
         "仍在运行：" + ", ".join(procs) + " —— 需完全退出（含托盘/后台）"),
        value=procs,
    ))

    return Preflight(checks)


def render(pf: Preflight, *, as_json: bool = False) -> str:
    if as_json:
        return json.dumps(pf.as_dict(), ensure_ascii=False, indent=2)
    lines = ["=" * 92, "  部署前检查 preflight（纯只读，不写任何文件）", "=" * 92]
    for c in pf.checks:
        tag = "[OK]  " if c.ok else ("[BLOCK]" if c.blocking else "[WARN] ")
        lines.append(f"  {tag}{c.label:<14} {c.detail}")
    lines.append("-" * 92)
    if pf.go:
        lines.append("  判定：GO —— 全部硬性前置条件满足，可执行 `python agy_patcher.py auto --yes`")
        lines.append("  退出码：0")
    else:
        lines.append("  判定：NO-GO —— 存在 " + str(len(pf.blockers)) + " 项阻断：")
        for c in pf.blockers:
            lines.append(f"    · {c.label}: {c.detail}")
        lines.append("  退出码：1（不要执行写入命令）")
    return "\n".join(lines)
