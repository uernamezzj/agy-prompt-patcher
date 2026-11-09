# -*- coding: utf-8 -*-
r"""Anchor drift diagnosis for a new / variant Antigravity build.

After an upgrade the patches stop applying for one of three reasons:

* the wording changed slightly      -> the anchor no longer matches byte-exactly
* the slot was re-laid-out          -> the anchor exists but is shorter/longer
* the whole section moved or was rewritten -> nothing local to salvage

``drift`` distinguishes them without writing anything. For every recipe whose
anchor is MISSING it runs a token-vote localiser over the binary, pulls the
surrounding printable string, scores the similarity, and proposes a candidate
anchor. That turns "it broke after the update" into a concrete diff you can
accept or reject.

Read-only: no file is ever modified.
"""
from __future__ import annotations

import bisect
import difflib
import json
from dataclasses import dataclass, field
from pathlib import Path

from .engine import AMBIGUOUS, MISSING, build_plan
from .recipes import RecipeSet, load_recipes
from .slots import run_end, run_start

MAX_HITS_PER_TOKEN = 240
MIN_TOKEN = 8
MAX_TOKENS = 6


@dataclass
class Candidate:
    offset: int
    similarity: float
    text: str
    token_hits: int
    suggestion: str = ""

    def as_dict(self) -> dict:
        return {"offset": hex(self.offset), "similarity": round(self.similarity, 3),
                "token_hits": self.token_hits, "text": self.text,
                "suggestion": self.suggestion}


@dataclass
class DriftRow:
    recipe_id: str
    anchor: str
    anchor_len: int
    hits: int
    status: str
    cause: str = ""
    candidates: list[Candidate] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"id": self.recipe_id, "anchor": self.anchor,
                "anchor_len": self.anchor_len, "hits": self.hits,
                "status": self.status, "cause": self.cause,
                "candidates": [c.as_dict() for c in self.candidates]}


# --------------------------------------------------------------------------- localiser
def _tokens(anchor: bytes) -> list[bytes]:
    """Pick a handful of distinctive tokens from the anchor.

    Long tokens are preferred (they rarely repeat in a 180 MB binary), but a
    short anchor like ``* NEVER solve captchas`` has almost none, so the length
    floor drops before falling back to synthetic shingles.
    """
    for floor in (MIN_TOKEN, 5, 4):
        parts, seen = [], set()
        for p in anchor.split(b" "):
            p = p.strip()
            if len(p) >= floor and p not in seen:
                seen.add(p)
                parts.append(p)
        if len(parts) >= 2:
            parts.sort(key=len, reverse=True)
            return parts[:MAX_TOKENS]
    # Very short anchors ("FORENSIC AUDITOR") need synthetic shingles instead.
    shingles, n = [], 16
    for i in range(0, max(1, len(anchor) - n + 1), n // 2):
        chunk = anchor[i:i + n]
        if len(chunk) >= MIN_TOKEN and chunk not in shingles:
            shingles.append(chunk)
    return shingles[:MAX_TOKENS] or [anchor]


def _occurrences(data: bytes, needle: bytes, cap: int = MAX_HITS_PER_TOKEN) -> list[int]:
    out, start = [], 0
    while len(out) < cap:
        p = data.find(needle, start)
        if p < 0:
            break
        out.append(p)
        start = p + 1
    return out


def _choose_tokens(anchor: bytes, data: bytes, want: int = 4) -> list[bytes]:
    """Keep the *rarest* tokens, not merely the longest.

    Common English words ("invoke", "action") appear thousands of times in a
    180 MB binary; letting them vote drowns the one distinctive token that
    actually points at the prompt slot.
    """
    cands = _tokens(anchor)
    scored: list[tuple[int, bytes]] = []
    for t in cands:
        n = len(_occurrences(data, t, cap=64))
        if n:
            scored.append((n, t))
    if not scored:
        return []
    scored.sort(key=lambda kv: kv[0])
    rare = [t for n, t in scored if n <= 48]
    return (rare or [t for _n, t in scored[:2]])[:want]


def locate(anchor: bytes, data: bytes, *, top: int = 3) -> list[Candidate]:
    """Find the most likely new home of ``anchor`` by token co-occurrence."""
    toks = _choose_tokens(anchor, data)
    if not toks:
        return []
    positions: list[tuple[bytes, list[int]]] = []
    for t in toks:
        pos = _occurrences(data, t)
        if pos:
            positions.append((t, pos))
    if not positions:
        return []

    # Every occurrence is a vote centre; the window must hold several tokens.
    span = len(anchor) + 96
    centres: dict[int, int] = {}
    for _tok, pos in positions:
        for p in pos:
            centres[p // 64] = centres.get(p // 64, 0) + 1
    ranked = sorted(centres.items(), key=lambda kv: kv[1], reverse=True)[: top * 4]

    found: list[Candidate] = []
    for bucket, _score in ranked:
        centre = bucket * 64
        lo, hi = max(0, centre - span), min(len(data), centre + span)
        inner = [t for t, pos in positions if any(lo <= p <= hi for p in pos)]
        if not inner:
            continue
        near = [p for _t, pos in positions for p in pos if lo <= p <= hi]
        if not near:
            continue
        start = run_start(data, min(near))
        end = run_end(data, max(near))
        raw = data[start:end][: max(64, len(anchor) * 4)]
        text = raw.decode("ascii", "replace")
        sug = _suggest(anchor, text)
        pos = text.find(sug) if sug else -1
        cand = Candidate(offset=start + max(0, pos),
                         similarity=_similarity(anchor, text),
                         text=text.strip(), token_hits=len(inner),
                         suggestion=sug)
        if all(abs(cand.offset - c.offset) > len(anchor) for c in found):
            found.append(cand)
        if len(found) >= top:
            break
    found.sort(key=lambda c: c.similarity, reverse=True)
    return found


def _similarity(anchor: bytes, text: str) -> float:
    """How much of the *anchor* survives inside the candidate text.

    ``SequenceMatcher.ratio()`` divides by both lengths, so comparing a 57 B
    anchor against a 300 B slot always scores ~0.2 even when the anchor is
    intact. Coverage -- matched bytes / anchor bytes -- is the number that
    actually answers "is this the same sentence?".
    """
    a = anchor.decode("ascii", "replace")
    if not a:
        return 0.0
    sm = difflib.SequenceMatcher(None, a, text)
    matched = sum(b.size for b in sm.get_matching_blocks())
    return min(1.0, matched / len(a))


def _suggest(anchor: bytes, text: str) -> str:
    """Propose a replacement anchor: the matched window, cut on a word boundary."""
    a = anchor.decode("ascii", "replace")
    if text.startswith(a):
        return a
    sm = difflib.SequenceMatcher(None, a, text)
    blocks = [b for b in sm.get_matching_blocks() if b.size >= 8]
    start = min((b.b for b in blocks), default=0)
    window = text[start:start + len(a)]
    if len(window) < len(a) or start + len(a) >= len(text) or text[start + len(a)] in " \t":
        return window.rstrip()
    i = window.rfind(" ")
    return window[:i].rstrip() if i >= 16 else window.rstrip()


def _cause(hits: int, cands: list[Candidate]) -> str:
    if not cands:
        return "整段重写或已删除：无任何 token 聚集，需重新抓槽"
    best = cands[0]
    if best.similarity >= 0.9:
        return "措辞微调：候选串与旧锚点几乎一致，直接改用 suggestion 即可"
    if best.similarity >= 0.6:
        return "措辞漂移：结构还在，需人工确认 suggestion 后再改规则集"
    if best.similarity >= 0.3:
        return "句序重排：同一段落的词仍在，但顺序/长度变了"
    return "低相似度：可能只是共享常见词，建议重新扫描槽位"


# --------------------------------------------------------------------------- main
def diagnose(exe: Path, recipe_paths: list[str | Path], *,
             top: int = 3, limit: int = 0) -> list[DriftRow]:
    data = exe.read_bytes()
    rs_all: list[RecipeSet] = []
    for rp in recipe_paths:
        rs_all.append(load_recipes(rp))
    plan_actions = []
    for rs in rs_all:
        plan_actions.extend(build_plan(exe, data, rs).actions)
    by_id = {a.recipe_id: a for a in plan_actions}

    rows: list[DriftRow] = []
    for rs in rs_all:
        for r in rs.enabled:
            a = by_id.get(r.id)
            if a is None or a.status not in (MISSING, AMBIGUOUS):
                continue
            anchor = r.anchor_bytes
            hits = len(_occurrences(data, anchor))
            cands = locate(anchor, data, top=top)
            rows.append(DriftRow(
                recipe_id=r.id, anchor=r.anchor, anchor_len=len(anchor),
                hits=hits, status=a.status,
                cause=_cause(hits, cands), candidates=cands,
            ))
            if limit and len(rows) >= limit:
                return rows
    return rows


def render(rows: list[DriftRow], *, as_json: bool = False) -> str:
    if as_json:
        return json.dumps([r.as_dict() for r in rows], ensure_ascii=False, indent=2)
    lines = ["=" * 100,
             "  锚点漂移诊断 drift（纯只读）",
             "=" * 100]
    if not rows:
        lines.append("  所有启用规则锚点均命中，无需重锚定。")
        lines.append("=" * 100)
        return "\n".join(lines)
    for r in rows:
        lines.append(f"  {r.recipe_id}  [{r.status}]  anchor {r.anchor_len} B · 整串命中 {r.hits}")
        lines.append(f"    锚点: {r.anchor[:96]}")
        lines.append(f"    归因: {r.cause}")
        for i, c in enumerate(r.candidates, 1):
            lines.append(f"    候选{i}  sim={c.similarity:.2f}  {c.offset:#x}  tokens={c.token_hits}")
            lines.append(f"          文本: {c.text[:150]}")
            if c.suggestion:
                lines.append(f"          建议锚点: {c.suggestion}")
        lines.append("-" * 100)
    lines.append("  下一步：确认 suggestion 后改规则集对应 anchor（及 replacement 长度），")
    lines.append("          再跑 `python agy_patcher.py audit` 复核字长与槽位。")
    return "\n".join(lines)
