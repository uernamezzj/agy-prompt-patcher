# -*- coding: utf-8 -*-
"""Planning and applying equal-length prompt patches.

The engine is deliberately split in two halves:

* :func:`build_plan` is **pure and read-only**. It resolves every recipe
  against the current binary and returns a fully described plan.
* :func:`apply_plan` performs the only write path and refuses to run without
  ``confirm=True``. It backs up, patches, atomically replaces, and reads back
  to verify every single byte.
"""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .backup import (atomic_write, create_backup, factory_shas, find_baseline,
                     list_backups, read_pristine, sha256, update_patched_hash)
from .config import product_version, running_processes
from .recipes import Recipe, RecipeSet
from .slots import PAD_BYTE, find_anchors, scan_slots, slot_at

READY = "READY"
APPLIED = "APPLIED"
MISSING = "MISSING"
TOO_LONG = "TOO_LONG"
CONFLICT = "CONFLICT"
PLACEHOLDER = "PLACEHOLDER"
AMBIGUOUS = "AMBIGUOUS"
ERROR = "ERROR"

_BLOCKING = (TOO_LONG, CONFLICT, PLACEHOLDER, ERROR)
_PLACEHOLDER_RE = re.compile(rb"%\[?\d*\]?[A-Za-z%]")


@dataclass
class Action:
    recipe_id: str
    group: str
    title: str
    mode: str
    status: str
    offset: int = -1
    length: int = 0
    original: bytes = b""
    new: bytes = b""
    message: str = ""

    @property
    def short_original(self) -> str:
        return self.original[:72].decode("ascii", "replace")

    @property
    def short_new(self) -> str:
        return self.new.rstrip(b" ")[:72].decode("ascii", "replace")

    def as_backup_record(self) -> dict:
        """Lossless record: enough to rebuild the pristine bytes for this slot."""
        return {
            "recipe_id": self.recipe_id,
            "offset": self.offset,
            "length": self.length,
            "original_b64": base64.b64encode(self.original).decode("ascii"),
        }

    def as_manifest_entry(self) -> dict:
        return {
            "recipe_id": self.recipe_id,
            "offset": self.offset,
            "length": self.length,
            "original": self.original.decode("ascii", "replace"),
            "new": self.new.decode("ascii", "replace"),
        }


@dataclass
class Plan:
    exe: Path
    exe_size: int
    exe_sha256: str
    product_version: str
    recipe_set: str
    slot_count: int
    actions: list[Action] = field(default_factory=list)

    @property
    def ready(self) -> list[Action]:
        return [a for a in self.actions if a.status == READY]

    @property
    def applied(self) -> list[Action]:
        return [a for a in self.actions if a.status == APPLIED]

    @property
    def blocking(self) -> list[Action]:
        return [a for a in self.actions if a.status in _BLOCKING]

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for a in self.actions:
            out[a.status] = out.get(a.status, 0) + 1
        return out


@dataclass
class ApplyResult:
    ok: bool
    written: int
    backup_id: str = ""
    backup_bytes: int = 0
    backup_is_baseline: bool = False
    new_sha256: str = ""
    messages: list[str] = field(default_factory=list)


def _padded(repl: bytes, length: int) -> bytes:
    return repl + bytes([PAD_BYTE]) * (length - len(repl))


def _placeholder_mismatch(original: bytes, replacement: bytes) -> bool:
    """Go text/template verbs must survive an equal-length rewrite."""
    return sorted(_PLACEHOLDER_RE.findall(original)) != sorted(_PLACEHOLDER_RE.findall(replacement))


def _neutralised(data: bytes, recipe: Recipe) -> bool:
    """Head+tail fingerprint.

    A prefix-only probe misreports a *rewritten* recipe as already applied:
    the first 40 bytes can be identical while the payload changed. Comparing
    both ends catches stale patches in persisted/patched state.
    """
    if recipe.mode in ("replace", "raw") and recipe.replacement:
        repl = recipe.replacement_bytes.rstrip(b" ")
        head, tail = repl[:40], repl[-40:]
        return bool(head) and head in data and tail in data
    return False


def build_plan(exe: Path, data: bytes, rs: RecipeSet) -> Plan:
    """Resolve recipes against ``data``. Pure, never writes anything."""
    plan = Plan(
        exe=exe,
        exe_size=len(data),
        exe_sha256=sha256(data),
        product_version=product_version(exe),
        recipe_set=rs.name,
        slot_count=len(scan_slots(data)),
    )

    for r in rs.enabled:
        hits = find_anchors(data, r.anchor_bytes, r.match_all)
        if not hits:
            if _neutralised(data, r):
                plan.actions.append(Action(r.id, r.group, r.title, r.mode, APPLIED,
                                           message="anchor gone, replacement already present (idempotent)"))
            else:
                plan.actions.append(Action(r.id, r.group, r.title, r.mode, MISSING,
                                           message="anchor not found in this build -- recipe needs re-anchoring"))
            continue
        if len(hits) > 1 and not r.match_all:
            plan.actions.append(Action(r.id, r.group, r.title, r.mode, AMBIGUOUS,
                                       message=f"anchor appears {len(hits)} times; only the first is targeted"))

        targets = hits if r.match_all else hits[:1]
        for pos in targets:
            # ---- raw: overwrite exactly the anchor bytes, never expand to the
            # printable slot. Anchors inside packed Go constant pools MUST use
            # this mode -- a slot-wide replace would erase unrelated strings.
            if r.mode == "raw":
                length = len(r.anchor_bytes)
                repl = r.replacement_bytes
                if len(repl) > length:
                    plan.actions.append(Action(
                        r.id, r.group, r.title, r.mode, TOO_LONG,
                        offset=pos, length=length, original=data[pos:pos + length],
                        message=(f"replacement {len(repl)}B exceeds anchor {length}B "
                                 f"(shrink by {len(repl) - length}B)")))
                    continue
                new = _padded(repl, length)
                region = data[pos:pos + length]
                if region == new:
                    status, msg = APPLIED, "already written (idempotent)"
                elif _placeholder_mismatch(region, repl):
                    status, msg = PLACEHOLDER, "template verbs (%s/%d/%q ...) differ -- refusing to break rendering"
                else:
                    status, msg = READY, ""
                plan.actions.append(Action(
                    r.id, r.group, r.title, r.mode, status,
                    offset=pos, length=length, original=region, new=new, message=msg,
                ))
                continue

            try:
                slot = slot_at(data, pos)
            except ValueError as e:
                plan.actions.append(Action(r.id, r.group, r.title, r.mode, ERROR,
                                           offset=pos, message=str(e)))
                continue

            if r.mode == "blank":
                new = bytes([PAD_BYTE]) * slot.length
            else:
                repl = r.replacement_bytes
                if len(repl) > slot.length:
                    plan.actions.append(Action(
                        r.id, r.group, r.title, r.mode, TOO_LONG,
                        offset=slot.offset, length=slot.length, original=slot.text,
                        message=f"replacement {len(repl)}B exceeds slot {slot.length}B (shrink by {len(repl)-slot.length}B)"))
                    continue
                new = _padded(repl, slot.length)

            if data[slot.offset:slot.offset + slot.length] == new:
                status, msg = APPLIED, "already written (idempotent)"
            elif r.mode == "replace" and _placeholder_mismatch(slot.text, r.replacement_bytes):
                status, msg = PLACEHOLDER, "template verbs (%s/%d/%q ...) differ -- refusing to break rendering"
            else:
                status, msg = READY, ""

            plan.actions.append(Action(
                r.id, r.group, r.title, r.mode, status,
                offset=slot.offset, length=slot.length,
                original=slot.text, new=new, message=msg,
            ))

    _resolve_overlaps(plan)
    return plan


def _resolve_overlaps(plan: Plan) -> None:
    """Two recipes must never write the same byte range."""
    writeable = [a for a in plan.actions if a.status in (READY, APPLIED) and a.offset >= 0]
    for i, a in enumerate(writeable):
        for b in writeable[i + 1:]:
            a_end, b_end = a.offset + a.length, b.offset + b.length
            if a.offset < b_end and b.offset < a_end:
                for victim in (a, b):
                    if victim.status == READY:
                        victim.status = CONFLICT
                        victim.message = f"overlaps another recipe at 0x{min(a.offset, b.offset):x}"


def apply_plan(exe: Path, data: bytes, plan: Plan, *, confirm: bool = False) -> ApplyResult:
    """Apply a plan. Requires explicit confirmation; fully verified afterwards."""
    result = ApplyResult(ok=False, written=0)
    if not confirm:
        result.messages.append("refused: confirm=True is required for any write")
        return result
    if plan.exe_sha256 != sha256(data):
        result.messages.append("refused: binary changed since the plan was built (upgrade in progress?)")
        return result
    if plan.blocking:
        result.messages.append(f"refused: {len(plan.blocking)} blocking issue(s): "
                               + ", ".join(f"{a.recipe_id}={a.status}" for a in plan.blocking))
        return result
    if not plan.ready:
        result.messages.append("nothing to do: no READY patches")
        return result

    procs = running_processes(exe)
    if procs:
        result.messages.append("refused: backend still running -> " + ", ".join(procs))
        return result

    entries = [a.as_backup_record() for a in plan.ready]

    # Before touching anything, make sure a restore-to-shipping anchor survives.
    # Never rely on "we can always make one next time": once the binary is patched
    # the factory bytes are gone from this machine forever.
    is_factory = sha256(data).lower() in factory_shas()
    has_baseline = find_baseline(exe) is not None
    if not has_baseline and not is_factory:
        result.messages.append(
            "warning: no factory baseline exists and the current binary is not a known "
            "factory build -- nothing on this machine can restore the shipping state")

    try:
        info = create_backup(exe, data, entries, plan.recipe_set, baseline=is_factory)
    except (OSError, FileExistsError) as e:
        result.messages.append(f"refused: backup failed: {e}")
        return result
    result.backup_id = info.id
    result.backup_bytes = info.stored_bytes
    result.backup_is_baseline = info.is_baseline

    buf = bytearray(data)
    for a in plan.ready:
        buf[a.offset:a.offset + a.length] = a.new
    if len(buf) != len(data):
        result.messages.append("refused: patched size differs from original")
        return result

    try:
        atomic_write(exe, bytes(buf))
    except OSError as e:
        result.messages.append(f"write failed (file locked?): {e}")
        return result

    check = exe.read_bytes()
    if len(check) != len(data):
        result.messages.append("VERIFY FAILED: size changed")
        return result
    for a in plan.ready:
        if check[a.offset:a.offset + len(a.new)] != a.new:
            result.messages.append(f"VERIFY FAILED: {a.recipe_id} @0x{a.offset:x}")
            return result

    digest = sha256(check)
    update_patched_hash(info, digest)
    result.ok = True
    result.written = len(plan.ready)
    result.new_sha256 = digest
    result.messages.append(f"applied {result.written} patch(es); backup {info.id}")
    result.messages.append("restart Antigravity (or Reload Window) to take effect")
    return result


def restore(exe: Path, backup_id: str | None = None, *, confirm: bool = False,
            force: bool = False) -> tuple[bool, str]:
    """Restore pristine bytes from a verified backup manifest."""
    if not confirm:
        return False, "refused: confirm=True is required for restore"
    backups = list_backups(exe)
    if not backups:
        return False, "no backups found in .agybak/"
    info = next((b for b in backups if b.id == backup_id), None) if backup_id else backups[0]
    if info is None:
        return False, f"backup id not found: {backup_id}"
    if not info.exists:
        return False, "backup files missing (.json or .bin)"

    current = exe.read_bytes()
    # A baseline backup means "go back to the shipping build", not "undo that one
    # patch run", so a stale patched hash is expected and must not block it.
    # Safety still holds: read_pristine() verifies the bytes it produces against
    # original_sha256 before anything is written.
    if (info.patched_sha256 and sha256(current) != info.patched_sha256
            and not force and not info.is_baseline):
        return False, ("current binary does not match this backup's patched hash "
                       "(another patch or upgrade happened); use force=True to override")
    try:
        pristine = read_pristine(exe, info)
    except (OSError, ValueError) as e:
        return False, str(e)
    if len(pristine) != info.size:
        return False, "backup size mismatch"

    procs = running_processes(exe)
    if procs:
        return False, "backend still running -> " + ", ".join(procs)
    try:
        atomic_write(exe, pristine)
    except OSError as e:
        return False, f"restore write failed: {e}"
    return (sha256(exe.read_bytes()) == info.original_sha256,
            f"restored from {info.id} ({len(pristine)} bytes)")


def tool_version() -> str:
    return __version__
