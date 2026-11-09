# -*- coding: utf-8 -*-
"""Backup store with a SHA256 manifest.

Backups live next to the binary in ``.agybak/``. Each backup consists of the
pristine bytes (``*.bin``) plus a JSON manifest describing the exact patch set,
so ``restore`` can verify that it is putting back the right bytes for the
right build instead of blindly copying an old file.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

from .config import BACKUP_DIRNAME


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def backup_dir(exe: Path) -> Path:
    return exe.parent / BACKUP_DIRNAME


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

    @property
    def exists(self) -> bool:
        return self.bin_path.is_file() and self.manifest_path.is_file()


def create_backup(exe: Path, data: bytes, patches: list[dict], recipe_set: str) -> BackupInfo:
    """Write pristine bytes + manifest. Never overwrites an existing backup."""
    d = backup_dir(exe)
    d.mkdir(parents=True, exist_ok=True)
    digest = sha256(data)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    bid = f"{stamp}-{digest[:12]}"
    bin_path = d / f"{bid}.bin"
    manifest_path = d / f"{bid}.json"

    if bin_path.exists():
        raise FileExistsError(f"backup already exists: {bin_path}")

    tmp = bin_path.with_suffix(".bin.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, bin_path)

    manifest = {
        "schema": 1,
        "id": bid,
        "created": _dt.datetime.now().isoformat(timespec="seconds"),
        "exe_name": exe.name,
        "exe_dir": str(exe.parent),
        "size": len(data),
        "original_sha256": digest,
        "patched_sha256": "",
        "recipe_set": recipe_set,
        "patches": patches,
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return BackupInfo(
        id=bid, bin_path=bin_path, manifest_path=manifest_path,
        original_sha256=digest, size=len(data),
        created=manifest["created"], patches=len(patches), recipe_set=recipe_set,
    )


def update_patched_hash(info: BackupInfo, patched_digest: str) -> None:
    """Record the post-patch hash so restore can detect external modifications."""
    try:
        obj = json.loads(info.manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    obj["patched_sha256"] = patched_digest
    info.manifest_path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    info.patched_sha256 = patched_digest


def list_backups(exe: Path) -> list[BackupInfo]:
    d = backup_dir(exe)
    if not d.is_dir():
        return []
    out: list[BackupInfo] = []
    for mp in sorted(d.glob("*.json"), reverse=True):
        bp = mp.with_suffix(".bin")
        try:
            obj = json.loads(mp.read_text(encoding="utf-8"))
            out.append(BackupInfo(
                id=str(obj.get("id") or mp.stem),
                bin_path=bp,
                manifest_path=mp,
                original_sha256=str(obj.get("original_sha256") or ""),
                size=int(obj.get("size") or 0),
                created=str(obj.get("created") or ""),
                patches=len(obj.get("patches") or []),
                patched_sha256=str(obj.get("patched_sha256") or ""),
                recipe_set=str(obj.get("recipe_set") or ""),
            ))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    return out


def read_bin(info: BackupInfo) -> bytes:
    data = info.bin_path.read_bytes()
    if sha256(data) != info.original_sha256:
        raise ValueError("backup bytes failed SHA256 verification -- refusing to restore")
    return data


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
