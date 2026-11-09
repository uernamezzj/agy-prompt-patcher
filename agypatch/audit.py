# -*- coding: utf-8 -*-
r"""Pre-delivery audit for *someone else's* Antigravity install.

The deployment question is not "does the patch work on my machine" but:

1. is this binary the untouched factory build (so a full replacement is safe)?
2. does every anchor still exist, exactly once, in a slot long enough?
3. is anything already patched -- by us, or by a third party?
4. can we write it at all, and can we roll back if the user says no?

Everything here is read-only. The verdict is one of:

    GO       all hard checks pass, nothing modified
    GO-WARN  deliverable, but something deserves a human look
    NO-GO    do not write; the binary is unknown, altered, or locked

Exit-code contract for the CLI: GO/GO-WARN -> 0, NO-GO -> 1.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .config import PROJECT_ROOT, product_version, running_processes
from .engine import (AMBIGUOUS, APPLIED, CONFLICT, MISSING, PLACEHOLDER, READY,
                     TOO_LONG, build_plan)
from .recipes import RecipeError, RecipeSet, load_recipes
from .slots import find_anchors, slot_at

GO = "GO"
GO_WARN = "GO-WARN"
NO_GO = "NO-GO"

BASELINE_FILE = PROJECT_ROOT / "data" / "baselines.json"


@dataclass(frozen=True)
class Check:
    key: str
    label: str
    ok: bool
    detail: str
    blocking: bool = True
    value: object = None

    def as_dict(self) -> dict:
        return {"key": self.key, "label": self.label, "ok": self.ok,
                "detail": self.detail, "blocking": self.blocking,
                "value": self.value}


@dataclass
class Row:
    recipe_id: str
    group: str
    mode: str
    status: str
    hits: int = 0
    anchor_len: int = 0
    repl_len: int = 0
    slot_len: int = 0
    slack: int = 0
    padding: int = 0
    offset: int = -1
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "id": self.recipe_id, "group": self.group, "mode": self.mode,
            "status": self.status, "hits": self.hits,
            "anchor_len": self.anchor_len, "repl_len": self.repl_len,
            "slot_len": self.slot_len, "slack": self.slack,
            "padding": self.padding, "offset": hex(self.offset) if self.offset >= 0 else None,
            "note": self.note,
        }


@dataclass
class AuditResult:
    exe: Path
    size: int
    sha256: str
    version: str
    recipe_sets: list[str] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    rows: list[Row] = field(default_factory=list)

    @property
    def blockers(self) -> list[Check]:
        return [c for c in self.checks if c.blocking and not c.ok]

    @property
    def warns(self) -> list[Check]:
        return [c for c in self.checks if not c.blocking and not c.ok]

    @property
    def verdict(self) -> str:
        if self.blockers:
            return NO_GO
        return GO_WARN if self.warns else GO

    def as_dict(self) -> dict:
        return {
            "verdict": self.verdict,
            "exe": str(self.exe),
            "size": self.size,
            "sha256": self.sha256,
            "version": self.version,
            "recipe_sets": self.recipe_sets,
            "blockers": [c.key for c in self.blockers],
            "warnings": [c.key for c in self.warns],
            "checks": [c.as_dict() for c in self.checks],
            "rows": [r.as_dict() for r in self.rows],
        }


# --------------------------------------------------------------------------- baselines
def load_baselines() -> dict:
    if not BASELINE_FILE.is_file():
        return {}
    try:
        return json.loads(BASELINE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _match_baseline(sha: str, size: int, version: str) -> dict | None:
    table = load_baselines()
    for entry in table.get("builds", []):
        if entry.get("size") and entry["size"] != size:
            continue
        if entry.get("sha256", "").lower() == sha.lower():
            return entry
    return None


# --------------------------------------------------------------------------- geometry
def _geometry(rs: RecipeSet, plan, data: bytes) -> list[Row]:
    """Per-recipe bytes: anchor length, slot length, slack, padding needed."""
    by_id = {a.recipe_id: a for a in plan.actions}
    rows: list[Row] = []
    for r in rs.enabled:
        a = by_id.get(r.id)
        if a is None:
            continue
        anchor = r.anchor_bytes
        repl = r.replacement_bytes
        hits = find_anchors(data, anchor, r.match_all)
        slot_len = 0
        if hits:
            slot_len = max(slot_at(data, p).length for p in hits)
        row = Row(
            recipe_id=r.id, group=r.group, mode=r.mode, status=a.status,
            hits=len(hits), anchor_len=len(anchor), repl_len=len(repl),
            slot_len=slot_len, offset=a.offset,
        )
        if r.mode == "raw":
            row.slack = len(anchor) - len(repl)
            row.padding = max(0, len(anchor) - len(repl))
            row.note = "raw：只覆盖锚点长度，不扩到整槽"
        elif slot_len:
            row.slack = slot_len - len(repl)
            row.padding = max(0, slot_len - len(repl))
            row.note = "整槽等长：不足部分补 0x20"
        if row.status == APPLIED:
            row.note = "已生效：锚点已被替换，文件长度不变"
        elif row.status == MISSING:
            row.note = "锚点未命中 —— 版本漂移或他方改写，见 drift"
        elif row.status == AMBIGUOUS:
            row.note = "锚点不唯一且未开 match_all"
        elif row.status == CONFLICT:
            row.note = "与其他规则写入区间重叠"
        elif row.status == PLACEHOLDER:
            row.note = "模板动词（%s/%d/%v）不一致，写入会破坏渲染"
        elif row.status == TOO_LONG:
            row.note = "替换文本超出可用长度"
        rows.append(row)
    return rows


# --------------------------------------------------------------------------- main
def run_audit(exe: Path, recipe_paths: list[str | Path], *,
              expect_sha: str | None = None,
              allow_modified: bool = False,
              allow_running: bool = False) -> AuditResult:
    checks: list[Check] = []
    try:
        data = exe.read_bytes()
    except OSError as e:
        return AuditResult(
            exe=exe, size=0, sha256="", version="",
            checks=[Check("binary", "目标二进制", False, f"读取失败：{e}")],
        )

    sha = hashlib.sha256(data).hexdigest()
    ver = product_version(exe)
    res = AuditResult(exe=exe, size=len(data), sha256=sha, version=ver)

    # ---- [1] identity ------------------------------------------------------
    checks.append(Check(
        "identity", "目标指纹", True,
        f"{exe.name} · {len(data)} B · v{ver or '未知'} · sha256 {sha[:16]}…",
        value={"path": str(exe), "size": len(data), "sha256": sha, "version": ver},
    ))

    # ---- [2] provenance: factory build or already altered? -----------------
    rs_all: list[RecipeSet] = []
    plan = None
    for rp in recipe_paths:
        try:
            rs = load_recipes(rp)
        except (RecipeError, OSError, ValueError) as e:
            checks.append(Check("recipes", "规则集", False, f"{Path(rp).name} 加载失败：{e}"))
            continue
        rs_all.append(rs)
        if plan is None:
            plan = build_plan(exe, data, rs)
        else:
            plan.actions.extend(build_plan(exe, data, rs).actions)
    if plan is None:
        return res

    res.recipe_sets = [r.name for r in rs_all]

    applied = len(plan.applied)
    ready = len(plan.ready)
    missing = [a for a in plan.actions if a.status == MISSING]
    ambiguous = [a for a in plan.actions if a.status == AMBIGUOUS]
    conflict = [a for a in plan.actions if a.status == CONFLICT]
    enabled_n = sum(len(r.enabled) for r in rs_all)
    total_slots = sum(1 for r in rs_all for _ in r.enabled)

    base = _match_baseline(sha, len(data), ver)
    if expect_sha:
        want = expect_sha.strip().lower()
        hit = sha.lower().startswith(want)
        checks.append(Check(
            "expect_sha", "期望指纹比对", hit,
            (f"匹配 --expect-sha {want[:16]}…" if hit
             else f"不匹配：目标 {sha[:16]}… ≠ 期望 {want[:16]}…"),
            blocking=not allow_modified,
        ))
    elif base:
        checks.append(Check(
            "provenance", "出厂基线", True,
            f"命中已登记基线：{base.get('label', 'factory')}（未被他方改动）",
            value=base,
        ))
    elif applied and applied == enabled_n:
        checks.append(Check(
            "provenance", "出厂基线", True,
            f"未登记基线，但 {applied}/{enabled_n} 条已是本工具的写入结果（幂等重投）",
        ))
    elif missing:
        checks.append(Check(
            "provenance", "出厂基线", allow_modified,
            (f"未登记基线且 {len(missing)} 条锚点缺失：可能已被他方改动或版本不同"
             + ("（--allow-modified 已放行）" if allow_modified else "；确认后加 --allow-modified")),
            blocking=not allow_modified,
        ))
    else:
        checks.append(Check(
            "provenance", "出厂基线", True,
            "未登记基线，但全部锚点结构完好（外观为干净出厂构建）",
            blocking=False,
        ))

    # ---- [3] anchor coverage ----------------------------------------------
    ok_anchor = not missing and not ambiguous
    detail = (f"{enabled_n} 条启用 · READY {ready} · APPLIED {applied} · "
              f"MISSING {len(missing)} · AMBIGUOUS {len(ambiguous)} · CONFLICT {len(conflict)}")
    if missing:
        detail += " · 缺失：" + ", ".join(a.recipe_id for a in missing[:6])
    checks.append(Check("anchors", "锚点覆盖", ok_anchor, detail,
                        blocking=False,
                        value={"ready": ready, "applied": applied,
                               "missing": [a.recipe_id for a in missing],
                               "ambiguous": [a.recipe_id for a in ambiguous],
                               "conflict": [a.recipe_id for a in conflict]}))

    # ---- [4] geometry: does every replacement fit? ------------------------
    rows: list[Row] = []
    for rs in rs_all:
        rows.extend(_geometry(rs, plan, data))
    res.rows = rows
    # Only recipes that are about to be written have a measurable slot: once a
    # patch is APPLIED its anchor is gone by definition. Judging those would
    # report "does not fit" for a binary that is already correct.
    measurable = [r for r in rows if r.status == READY]
    bad_geo = [r for r in rows if r.status in (TOO_LONG, PLACEHOLDER)]
    fits = not bad_geo and all(
        r.repl_len <= (r.anchor_len if r.mode == "raw" else (r.slot_len or r.anchor_len))
        for r in measurable)
    if measurable:
        geo_detail = (f"{len(measurable)} 条待写入已测量 · 最长替换 "
                      f"{max(r.repl_len for r in measurable)} B · 最小余量 "
                      f"{min(r.slack for r in measurable)} B · 需补空格共 "
                      f"{sum(r.padding for r in measurable)} B")
    else:
        geo_detail = (f"{len(rows)} 条规则已全部生效，等长写入未改变文件大小"
                      f"（{len(data)} B 保持不变）")
    if bad_geo:
        geo_detail += " · 放不下：" + ", ".join(r.recipe_id for r in bad_geo)
    checks.append(Check(
        "geometry", "字长与槽位", fits, geo_detail,
        value={"rows": len(rows), "measurable": len(measurable),
               "too_long": [r.recipe_id for r in bad_geo]},
    ))

    # ---- [5] template verbs ------------------------------------------------
    ph = [a for a in plan.actions if a.status == PLACEHOLDER]
    checks.append(Check(
        "template", "模板动词", not ph,
        ("无 %s/%d/%v 冲突" if not ph else
         "动词不一致：" + ", ".join(a.recipe_id for a in ph)),
        value=[a.recipe_id for a in ph],
    ))

    # ---- [6] write access + disk ------------------------------------------
    writable = os.access(exe, os.W_OK) and os.access(exe.parent, os.W_OK)
    try:
        free = shutil.disk_usage(exe.parent).free
    except OSError:
        free = 0
    need = len(data) * 2
    checks.append(Check(
        "write", "写权限与磁盘", writable and free >= need,
        (f"可写 {writable} · 剩余 {free / 2**30:.1f} GiB · 需要 ≥ {need / 2**30:.1f} GiB"
         "（原文件 + 备份）"),
        value={"writable": writable, "free": free, "need": need},
    ))

    # ---- [7] runtime -------------------------------------------------------
    procs = running_processes(exe)
    checks.append(Check(
        "runtime", "运行时占用", (not procs) or allow_running,
        ("无相关进程" if not procs else
         "仍在运行：" + ", ".join(procs) + " —— 写入前需完全退出"),
        blocking=not allow_running, value=procs,
    ))

    # ---- [8] scope lock ----------------------------------------------------
    leaked = [r.id for rs in rs_all for r in rs.excluded if r.enabled]
    checks.append(Check(
        "scope", "范围锁", not leaked,
        ("范围外条目全部禁用" if not leaked else "越界启用：" + ", ".join(leaked)),
        blocking=False, value=leaked,
    ))

    res.checks = checks
    return res


# --------------------------------------------------------------------------- render
def render(res: AuditResult, *, as_json: bool = False) -> str:
    if as_json:
        return json.dumps(res.as_dict(), ensure_ascii=False, indent=2)
    badge = {GO: "[GO]    ", GO_WARN: "[GO-WARN]", NO_GO: "[NO-GO] "}
    lines = ["=" * 100,
             "  交付前安全审核 audit（纯只读，不写任何文件）",
             "=" * 100,
             f"  目标 : {res.exe}",
             f"  版本 : {res.version or '未知'} · {res.size} B · sha256 {res.sha256[:32]}…",
             f"  规则 : {', '.join(res.recipe_sets) or '无'}",
             "-" * 100]
    for c in res.checks:
        tag = "[OK]   " if c.ok else ("[BLOCK]" if c.blocking else "[WARN] ")
        lines.append(f"  {tag} {c.label:<12} {c.detail}")
    lines.append("-" * 100)
    if res.rows:
        lines.append(f"  {'规则':<34}{'模式':<8}{'状态':<11}{'命中':>4}{'锚点':>6}{'替换':>6}{'槽长':>7}{'余量':>6}")
        for r in res.rows:
            lines.append(f"  {r.recipe_id:<34}{r.mode:<8}{r.status:<11}{r.hits:>4}"
                         f"{r.anchor_len:>6}{r.repl_len:>6}{r.slot_len:>7}{r.slack:>6}")
        notes = [r for r in res.rows if r.note and r.status != APPLIED and r.status != READY]
        if notes:
            lines.append("-" * 100)
            for r in notes:
                lines.append(f"  · {r.recipe_id}: {r.note}")
    lines.append("-" * 100)
    lines.append(f"  判定 : {badge[res.verdict]}{res.verdict}")
    if res.verdict == NO_GO:
        for c in res.blockers:
            lines.append(f"    ✗ {c.label}: {c.detail}")
        lines.append("  退出码 1 —— 不要写入。先确认源安装包是否官方构建。")
    elif res.verdict == GO_WARN:
        for c in res.warns:
            lines.append(f"    ! {c.label}: {c.detail}")
        lines.append("  退出码 0 —— 可交付，但上面这些项请人工确认。")
    else:
        lines.append("  退出码 0 —— 可执行 `python agy_patcher.py apply --yes`")
    return "\n".join(lines)
