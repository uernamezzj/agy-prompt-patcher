# -*- coding: utf-8 -*-
"""Guard the Windows launcher against the bug that once made it unrunnable.

cmd.exe mis-parses UTF-8 Chinese inside .bat files: it swallows bytes at line
boundaries and tries to execute the fragments, so the launcher silently did
nothing on a clean checkout. Two invariants prevent a regression:

* the file must be pure ASCII (all Chinese output comes from Python)
* line endings must be CRLF (``.gitattributes`` enforces this on checkout and
  in the GitHub ZIP export, but a stray commit can still break it)

Exit code 0 = fine, 1 = broken.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAUNCHERS = [ROOT / "启动.bat", ROOT / "一键还原.bat",
             ROOT / "一键增强部署.bat", ROOT / "scripts" / "推送GitHub.bat"]


def check(path: Path) -> list[str]:
    problems: list[str] = []
    if not path.is_file():
        return [f"missing launcher: {path.relative_to(ROOT)}"]
    raw = path.read_bytes()
    if not raw:
        return [f"{path.name}: file is empty"]

    bad = [i for i, b in enumerate(raw) if b > 0x7F]
    if bad:
        line = raw[:bad[0]].count(b"\n") + 1
        problems.append(
            f"{path.name}: {len(bad)} non-ASCII byte(s), first at line {line}. "
            "cmd.exe mis-parses these -- keep the launcher ASCII and print Chinese from Python."
        )

    if b"\r\n" not in raw:
        problems.append(f"{path.name}: no CRLF line endings")
    bare = raw.count(b"\n") - raw.count(b"\r\n")
    if bare:
        problems.append(f"{path.name}: {bare} bare LF line ending(s); convert the file to CRLF")

    if not raw.startswith(b"@echo off"):
        problems.append(f"{path.name}: does not start with '@echo off'")
    return problems


def main() -> int:
    problems: list[str] = []
    for p in LAUNCHERS:
        problems.extend(check(p))

    if problems:
        print("[X] launcher check failed:")
        for p in problems:
            print("    " + p)
        return 1

    for p in LAUNCHERS:
        print(f"[OK] {p.relative_to(ROOT)}: ASCII, CRLF, {p.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
