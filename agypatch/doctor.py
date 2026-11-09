# -*- coding: utf-8 -*-
"""Layered, read-only self-check.

Modelled on the DeepSeek Harness ecosystem's `selfcheck` / `status` / `probe`
commands: a patch that reports "applied" but never reached the running model is
the single most common silent failure. So verification is split into six
independent layers and each one reports its own evidence. Layers 1-5 cover the
L3 binary patch; layer 6 covers the L0 UserRules content injection.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .backup import list_backups
from .config import product_version, running_processes
from .engine import build_plan
from .recipes import load_recipes
from .slots import scan_slots


@dataclass
class Layer:
    name: str
    ok: bool
    detail: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"layer": self.name, "ok": self.ok, **self.detail}


def _layer_binary(exe: Path, data: bytes) -> Layer:
    return Layer("binary", True, {
        "path": str(exe),
        "size": len(data),
        "sha256": __import__("hashlib").sha256(data).hexdigest()[:16],
        "product_version": product_version(exe),
        "printable_slots": len(scan_slots(data)),
    })


def _layer_recipes(rs) -> Layer:
    problems = [p for r in rs.recipes for p in r.validate()]
    return Layer("recipes", not problems, {
        "name": rs.name,
        "total": len(rs.recipes),
        "enabled": len(rs.enabled),
        "disabled": len(rs.recipes) - len(rs.enabled),
        "problems": problems,
    })


def _layer_plan(plan) -> Layer:
    counts = plan.counts()
    blocking = [a.recipe_id + "=" + a.status for a in plan.blocking]
    missing = [a.recipe_id for a in plan.actions if a.status == "MISSING"]
    return Layer("plan", not plan.blocking, {
        "counts": counts,
        "blocking": blocking,
        "missing_anchors": missing,
        "bytes_to_write": sum(a.length for a in plan.ready),
    })


def _layer_runtime(exe: Path, data: bytes) -> Layer:
    procs = running_processes(exe)
    backups = list_backups(exe)
    # writable? check without touching the file
    try:
        import os
        writable = os.access(str(exe), os.W_OK)
    except OSError:
        writable = False
    return Layer("runtime", not procs, {
        "running_processes": procs,
        "apply_blocked_by_process": bool(procs),
        "writable": writable,
        "backups": [{"id": b.id, "exists": b.exists} for b in backups],
    })


def _layer_delivery(exe: Path, data: bytes, plan) -> Layer:
    """Fingerprint check: has each enabled recipe actually landed in the binary?

    Only the head prefix is not enough -- a rewritten recipe with the same first
    bytes would be misreported as applied. Compare a head AND a tail fingerprint,
    the same trick used to detect stale prompt kernels in persisted sessions.
    """
    rows = []
    for a in plan.actions:
        if a.status == "APPLIED":
            rows.append({"id": a.recipe_id, "state": "applied", "evidence": "idempotent / fingerprint match"})
        elif a.status == "READY":
            repl = a.new.rstrip(b" ")
            # Short / raw payloads: compare the whole body. A 40B head+tail
            # split would collapse to the same probe twice and could report a
            # partial rewrite as present.
            if len(repl) < 80 or a.mode == "raw":
                present = bool(repl) and repl in data
            else:
                head, tail = repl[:40], repl[-40:]
                present = bool(head and head in data and tail in data)
            rows.append({
                "id": a.recipe_id,
                "state": "not-deployed" if not present else "fingerprint-partial",
                "evidence": "head/tail fingerprint absent" if not present
                            else "head+tail present but slot bytes differ",
            })
        else:
            rows.append({"id": a.recipe_id, "state": a.status.lower(), "evidence": a.message})
    landed = sum(1 for r in rows if r["state"] == "applied")
    total = sum(1 for r in rows if r["state"] in ("applied", "not-deployed", "fingerprint-partial"))
    return Layer("delivery", landed == total, {
        "landed": landed,
        "expected": total,
        "rows": rows,
    })


def _scan_l0():
    """Separated out so tests can mock the user's real UserRules files."""
    from . import inject
    return inject.scan()


def _layer_l0(statuses) -> Layer:
    injected = sum(1 for s in statuses if s.injected)
    over = [s.label for s in statuses if not s.budget_ok]
    total = len(statuses)
    ok = total > 0 and injected == total and not over
    return Layer("l0", ok, {
        "channels": [s.as_dict() for s in statuses],
        "injected": injected,
        "total": total,
        "over_budget": over,
        "hint": ("全部通道已注入" if ok else
                 "运行 `python agy_patcher.py inject --yes` 补齐 L0 内容层"),
    })


def run_doctor(exe: Path, data: bytes, recipe_path: str | Path,
               l0_statuses=None) -> list[Layer]:
    rs = load_recipes(recipe_path)
    plan = build_plan(exe, data, rs)
    if l0_statuses is None:
        try:
            l0_statuses = _scan_l0()
        except Exception:
            l0_statuses = []
    return [
        _layer_binary(exe, data),
        _layer_recipes(rs),
        _layer_plan(plan),
        _layer_runtime(exe, data),
        _layer_delivery(exe, data, plan),
        _layer_l0(l0_statuses),
    ]


def render(layers: list[Layer], *, as_json: bool = False) -> str:
    if as_json:
        return json.dumps([x.as_dict() for x in layers], ensure_ascii=False, indent=2)
    out = ["===== agy-prompt-patcher doctor (read-only) =====", ""]
    labels = {
        "binary": "[1] 二进制",
        "recipes": "[2] 规则集",
        "plan": "[3] 补丁计划",
        "runtime": "[4] 运行时 / 备份",
        "delivery": "[5] 落地验证（是否真的写进 exe）",
        "l0": "[6] L0 内容层（UserRules 注入状态）",
    }
    for layer in layers:
        mark = "OK  " if layer.ok else "WARN"
        out.append("%s %s" % (mark, labels.get(layer.name, layer.name)))
        for k, v in layer.detail.items():
            if k in ("rows", "channels"):
                continue
            out.append("       %-24s %s" % (k + ":", v))
        if "rows" in layer.detail:
            out.append("       rows:")
            for r in layer.detail["rows"]:
                out.append("         - %-36s %-20s %s" % (r["id"], r["state"], r["evidence"]))
        if "channels" in layer.detail:
            out.append("       channels:")
            for c in layer.detail["channels"]:
                out.append("         - %-20s %-8s %s" % (
                    c["label"], "已注入" if c["injected"] else "未注入", c["message"][:44]))
        out.append("")
    out.append("判定：%s" % ("全部 %d 层通过" % len(layers) if all(x.ok for x in layers)
                            else "存在 WARN，见上方"))
    return "\n".join(out)
