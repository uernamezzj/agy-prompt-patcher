# -*- coding: utf-8 -*-
"""Slot geometry inside the Go binary.

Antigravity stores its prompt fragments as plain printable-ASCII runs compiled
into ``language_server(.exe)`` via Go ``embed.FS`` / ``text/template``. A slot
is therefore a maximal run of bytes in ``0x20..0x7e``. We locate slots by an
*anchor* (a unique prefix of the original text) and then expand outwards to the
real run boundaries. No file offset, no exported catalogue, no hardcoded
version baseline is needed -- this is what makes the tool version-adaptive.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

PRINTABLE_MIN = 0x20
PRINTABLE_MAX = 0x7E
PAD_BYTE = 0x20
DEFAULT_MAX_SLOT = 8192  # guard against accidentally swallowing a protobuf blob

# Kept for compatibility with the legacy scanner's notion of a "prompt slot".
START = re.compile(
    rb"^(You are |You MUST|You should|You will|You have|You can |You'?re |"
    rb"Your (task|role|job|goal|primary|previous|understanding|objective)|"
    rb"IMPORTANT|Note:|## |When |If the |Follow these|Follow the|Use this|"
    rb"This tool|This action|This is|Set to true|Manage |Here (is|are)|"
    rb"Remember|Do not|Always |Never |NEVER |DO NOT |DON'T |CRITICAL|"
    rb"Keep in mind|Your goal|As a |Avoid |Prefer |Ensure |Make sure |"
    rb"\* |- |\d\. |\d\) )"
)
JUNK = (b"source.", b".proto", b"google3", b"protobuf", b"SELECT ", b"://", b".go ", b"func(")
RUN_RE = re.compile(rb"[\x20-\x7e]{40,4000}")


@dataclass(frozen=True)
class Slot:
    """A printable ASCII run identified in the binary."""

    offset: int
    length: int
    text: bytes

    @property
    def end(self) -> int:
        return self.offset + self.length


def is_printable(b: int) -> bool:
    return PRINTABLE_MIN <= b <= PRINTABLE_MAX


def run_start(data: bytes, pos: int, max_len: int = DEFAULT_MAX_SLOT) -> int:
    i = pos
    floor = max(0, pos - max_len)
    while i > floor and is_printable(data[i - 1]):
        i -= 1
    return i


def run_end(data: bytes, pos: int, max_len: int = DEFAULT_MAX_SLOT) -> int:
    i = pos
    ceil_ = min(len(data), pos + max_len)
    while i < ceil_ and is_printable(data[i]):
        i += 1
    return i


def slot_at(data: bytes, pos: int, max_len: int = DEFAULT_MAX_SLOT) -> Slot:
    """Expand from any byte inside a run to the full slot, trimming pad spaces."""
    if not (0 <= pos < len(data)):
        raise ValueError(f"position {pos} outside binary")
    start = run_start(data, pos, max_len)
    end = run_end(data, start, max_len)
    while end > start and data[end - 1] == PAD_BYTE:
        end -= 1
    if end - start > max_len:
        raise ValueError(f"slot at 0x{start:x} exceeds max_len={max_len}")
    return Slot(start, end - start, data[start:end])


def find_anchors(data: bytes, anchor: bytes, match_all: bool = False) -> list[int]:
    """Return every occurrence of ``anchor`` (or just the first)."""
    if not anchor:
        return []
    hits: list[int] = []
    pos = 0
    while True:
        i = data.find(anchor, pos)
        if i < 0:
            break
        hits.append(i)
        if not match_all:
            break
        pos = i + 1
        if len(hits) > 4096:  # sanity guard
            break
    return hits


def scan_slots(data: bytes) -> list[Slot]:
    """Enumerate prompt-like slots for reporting (read-only, best effort)."""
    found: list[Slot] = []
    seen: set[bytes] = set()
    for m in RUN_RE.finditer(data):
        s = m.group()
        if not _clean(s) or not START.match(s):
            continue
        stripped = s.rstrip()
        if stripped in seen:
            continue
        seen.add(stripped)
        found.append(Slot(m.start(), len(stripped), stripped))
    found.sort(key=lambda x: x.offset)
    return found


def _clean(s: bytes) -> bool:
    if not s:
        return False
    longest = max((len(x) for x in s.split(b" ")), default=0)
    return (s.count(b" ") / len(s) > 0.12) and longest <= 30 and not any(t in s for t in JUNK)
