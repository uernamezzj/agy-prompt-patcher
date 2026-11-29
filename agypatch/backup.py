# -*- coding: utf-8 -*-
"""Backup store with a SHA256 manifest.

Backups live next to the binary in ``.agybak/``.

Two on-disk layouts are supported:

``ranges`` (default, new)
    Only the original bytes of the patched slots are stored, base64-encoded
    inside the manifest. Every patch this tool performs is an *equal-length*
    in-place replacement, so the pristine file can always be rebuilt by writing
    those bytes back at their recorded offsets. A full run costs a few tens of
    kilobytes instead of a 179 MB copy of the binary.

``full`` (legacy)
    A byte-for-byte copy in ``*.bin``. Still read correctly, so backups taken
    by older versions keep working.

Either way ``restore`` verifies the SHA256 of the bytes it is about to write, so
a rebuild that does not reproduce the original file is refused rather than
silently writing something wrong.
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import json
import os
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from .config import BACKUP_DIRNAME, PROJECT_ROOT

MODE_RANGES = "ranges"
MODE_FULL = "full"

BASELINE_FILE = PROJECT_ROOT / "data" / "baselines.json"


def factory_shas() -> set[str]:
    """SHA256 values of known untouched factory builds.

    Sourced from ``data/baselines.json``. A backup whose ``original_sha256`` is
    in this set captured the binary *before* anything was ever patched, so it is
    the permanent "restore to shipping state" anchor and must never be pruned.
    """
    try:
        obj = json.loads(BASELINE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    out: set[str] = set()
    for entry in obj.get("builds") or []:
        sha = str(entry.get("sha256") or "").strip().lower()
        if sha:
            out.add(sha)
    return out


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def backup_dir(exe: Path) -> Path:
    return exe.parent / BACKUP_DIRNAME


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


@dataclass
class BackupInfo:
    id: str
    bin_path: Path
    manifest_path: Path
    original_sha256: str
    size: int
    created: str
    patches: int
    patched_sha256: str = ""
    recipe_set: str = ""
    mode: str = MODE_FULL
    baseline: bool = False

    @property
    def is_baseline(self) -> bool:
        """True when this backup holds pre-first-patch bytes of a factory build."""
        return self.baseline or self.original_sha256.lower() in factory_shas()

    @property
    def exists(self) -> bool:
        if not self.manifest_path.is_file():
            return False
        return self.mode == MODE_RANGES or self.bin_path.is_file()

    @property
    def stored_bytes(self) -> int:
        """How much disk this backup actually occupies."""
        total = 0
        for p in (self.manifest_path, self.bin_path):
            try:
                if p.is_file():
                    total += p.stat().st_size
            except OSError:
                pass
        return total


def create_backup(exe: Path, data: bytes, patches: list[dict], recipe_set: str,
                  *, compact: bool = True, baseline: bool = False) -> BackupInfo:
    """Write the pristine bytes needed for a restore.

    ``patches`` entries should carry ``offset``/``length``/``original_b64`` so a
    compact ``ranges`` backup can be written. When any entry lacks the raw bytes
    we fall back to a full copy rather than storing something we cannot restore.

    ``baseline=True`` marks the backup as the shipping-state anchor: it is
    exempt from pruning and can always be restored regardless of what the binary
    looks like now. Callers set it when the bytes being captured are a known
    factory build (see :func:`factory_shas`).
    """
    d = backup_dir(exe)
    d.mkdir(parents=True, exist_ok=True)
    digest = sha256(data)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    base_bid = f"{stamp}-{digest[:12]}"
    bid = base_bid
    suffix = 2
    while (d / f"{bid}.bin").exists() or (d / f"{bid}.json").exists():
        bid = f"{base_bid}-{suffix}"
        suffix += 1
    bin_path = d / f"{bid}.bin"
    manifest_path = d / f"{bid}.json"

    ranges: list[dict] = []
    compact_ok = bool(compact and patches)
    if compact_ok:
        for p in patches:
            raw_b64 = p.get("original_b64")
            if not raw_b64:
                compact_ok = False
                break
            ranges.append({
                "recipe_id": str(p.get("recipe_id") or ""),
                "offset": int(p["offset"]),
                "length": int(p["length"]),
                "original_b64": str(raw_b64),
            })

    if compact_ok:
        mode = MODE_RANGES
        patch_count = len(ranges)
    else:
        mode = MODE_FULL
        patch_count = len(patches)
        tmp = bin_path.with_suffix(".bin.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, bin_path)

    manifest = {
        "schema": 2,
        "id": bid,
        "created": _dt.datetime.now().isoformat(timespec="seconds"),
        "exe_name": exe.name,
        "exe_dir": str(exe.parent),
        "size": len(data),
        "original_sha256": digest,
        "patched_sha256": "",
        "recipe_set": recipe_set,
        "mode": mode,
        "patch_count": patch_count,
        "baseline": bool(baseline),
        "patches": ranges if compact_ok else patches,
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return BackupInfo(
        id=bid, bin_path=bin_path, manifest_path=manifest_path,
        original_sha256=digest, size=len(data),
        created=manifest["created"], patches=patch_count,
        recipe_set=recipe_set, mode=mode, baseline=bool(baseline),
    )


def update_patched_hash(info: BackupInfo, patched_digest: str) -> None:
    """Record the post-patch hash so restore can detect external modifications."""
    try:
        obj = json.loads(info.manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    obj["patched_sha256"] = patched_digest
    info.manifest_path.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    info.patched_sha256 = patched_digest


def list_backups(exe: Path) -> list[BackupInfo]:
    d = backup_dir(exe)
    if not d.is_dir():
        return []
    factory = factory_shas()
    out: list[BackupInfo] = []
    for mp in sorted(d.glob("*.json"), reverse=True):
        bp = mp.with_suffix(".bin")
        try:
            obj = json.loads(mp.read_text(encoding="utf-8"))
            mode = str(obj.get("mode") or (MODE_FULL if bp.is_file() else MODE_RANGES))
            orig = str(obj.get("original_sha256") or "")
            out.append(BackupInfo(
                id=str(obj.get("id") or mp.stem),
                bin_path=bp,
                manifest_path=mp,
                original_sha256=orig,
                size=int(obj.get("size") or 0),
                created=str(obj.get("created") or ""),
                patches=int(obj.get("patch_count") or len(obj.get("patches") or [])),
                patched_sha256=str(obj.get("patched_sha256") or ""),
                recipe_set=str(obj.get("recipe_set") or ""),
                mode=mode,
                baseline=bool(obj.get("baseline")) or (bool(orig) and orig.lower() in factory),
            ))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    return out


def find_baseline(exe: Path) -> BackupInfo | None:
    """Newest backup that captured a factory (never-patched) build, if any."""
    for info in list_backups(exe):
        if info.is_baseline and info.exists:
            return info
    return None


def read_bin(info: BackupInfo) -> bytes:
    data = info.bin_path.read_bytes()
    if sha256(data) != info.original_sha256:
        raise ValueError("backup bytes failed SHA256 verification -- refusing to restore")
    return data


def _revert_ranges(data: bytes, obj: dict) -> bytes:
    buf = bytearray(data)
    for p in obj.get("patches") or []:
        try:
            off, ln = int(p["offset"]), int(p["length"])
            raw = _unb64(str(p["original_b64"]))
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(f"corrupt backup range: {e}")
        if len(raw) != ln:
            raise ValueError(f"corrupt backup range at 0x{off:x}: length mismatch")
        if off < 0 or off + ln > len(buf):
            raise ValueError(f"corrupt backup range at 0x{off:x}: out of bounds")
        buf[off:off + ln] = raw
    return bytes(buf)


def _unwind_ranges_chain(exe: Path, current: bytes, target: BackupInfo) -> bytes | None:
    """Walk incremental backups back to ``target.original_sha256`` when possible."""
    goal = target.original_sha256.lower()
    if not goal:
        return None
    cur_sha = sha256(current).lower()
    if cur_sha == goal:
        return current

    by_patched: dict[str, list[BackupInfo]] = {}
    for b in list_backups(exe):
        if b.exists and b.size == len(current) and b.patched_sha256:
            by_patched.setdefault(b.patched_sha256.lower(), []).append(b)

    q: deque[tuple[str, bytes]] = deque([(cur_sha, current)])
    seen = {cur_sha}
    while q:
        node_sha, state = q.popleft()
        for step in by_patched.get(node_sha, ()):
            try:
                if step.bin_path.is_file():
                    prev_bytes = read_bin(step)
                elif step.mode == MODE_RANGES:
                    obj = json.loads(step.manifest_path.read_text(encoding="utf-8"))
                    if len(state) != int(obj.get("size") or 0):
                        continue
                    prev_bytes = _revert_ranges(state, obj)
                    if sha256(prev_bytes).lower() != step.original_sha256.lower():
                        continue
                else:
                    continue
            except (OSError, ValueError, json.JSONDecodeError):
                continue

            prev_sha = sha256(prev_bytes).lower()
            if prev_sha == goal:
                return prev_bytes
            if prev_sha not in seen:
                seen.add(prev_sha)
                q.append((prev_sha, prev_bytes))
    return None


def read_pristine(exe: Path, info: BackupInfo) -> bytes:
    """Return the pre-patch bytes, rebuilding them from ranges when needed."""
    if info.bin_path.is_file():
        return read_bin(info)

    try:
        obj = json.loads(info.manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ValueError(f"backup manifest unreadable: {e}")

    if str(obj.get("mode") or "") != MODE_RANGES:
        raise ValueError("backup is incomplete (full copy expected but .bin is missing)")

    current = exe.read_bytes()
    if len(current) != int(obj.get("size") or 0):
        raise ValueError("binary size differs from the backup -- refusing to rebuild")

    data = _revert_ranges(current, obj)
    if sha256(data) == info.original_sha256:
        return data

    # Fallback: unwind multi-step incremental patches backed up since ``info``.
    unwound = _unwind_ranges_chain(exe, current, info)
    if unwound is not None and sha256(unwound) == info.original_sha256:
        return unwound

    raise ValueError("rebuilt bytes failed SHA256 verification -- the binary was modified "
                     "after patching, refusing to restore")


def prune_backups(exe: Path, keep: int = 1,
                  protect_baseline: bool = True) -> tuple[list[str], int]:
    """Delete all but the ``keep`` newest backups. Returns (removed ids, freed bytes).

    The factory baseline is never a pruning candidate: losing it would mean the
    machine can no longer be returned to its shipping state, and no other copy of
    those bytes exists locally.
    """
    backups = list_backups(exe)
    if protect_baseline:
        protected_ids: set[str] = set()
        seen_shas: set[str] = set()
        for b in backups:
            if b.is_baseline and b.exists:
                key = b.original_sha256.lower() or b.id
                if key not in seen_shas:
                    seen_shas.add(key)
                    protected_ids.add(b.id)
        candidates = [b for b in backups if b.id not in protected_ids]
    else:
        candidates = backups
    removed: list[str] = []
    freed = 0
    for info in candidates[max(keep, 0):]:
        for p in (info.bin_path, info.manifest_path):
            try:
                if p.is_file():
                    freed += p.stat().st_size
                    p.unlink()
            except OSError:
                continue
        removed.append(info.id)
    return removed, freed


def atomic_write(exe: Path, data: bytes) -> None:
    """Replace the binary atomically; never leaves a half-written file."""
    tmp = exe.with_name(exe.name + ".agy-tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, exe)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
