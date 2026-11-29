#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""Independent, read-only deployment verification.

``doctor`` asks the patcher's own planner whether each recipe looks applied.
This script does NOT use the planner at all. It takes the backup manifest as an
independent witness and proves, byte by byte, that:

  1. the pristine copy matches its recorded SHA256;
  2. the live binary matches the recorded post-patch SHA256;
  3. every gap BETWEEN declared patch ranges is byte-identical to pristine
     (so nothing outside the 33 slots was touched);
  4. every declared patch range in the live binary equals the recorded ``new``
     bytes, and the same range in pristine equals the recorded ``original``;
  5. file size is unchanged;
  6. each L0 channel carries exactly one marker block, the user's original
     rules are preserved verbatim, the full payload is present, and the
     permanent backup exists with a matching SHA256.

Run after ``auto --yes``::

    python tools/verify_deployment.py            # human-readable
    python tools/verify_deployment.py --json     # machine-readable

Exit code: 0 = all checks pass, 1 = discrepancy found.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agypatch import inject as l0  # noqa: E402
from agypatch.backup import list_backups, read_pristine  # noqa: E402
from agypatch.config import discover_exe  # noqa: E402


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_of_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def verify_binary(exe: Path) -> dict:
    out: dict = {"path": str(exe), "checks": [], "patches": 0, "diff_bytes": 0,
                 "untouched_bytes": 0, "ok": True}

    def add(name: str, ok: bool, detail: str) -> None:
        out["checks"].append({"name": name, "ok": ok, "detail": detail})
        if not ok:
            out["ok"] = False

    backups = list_backups(exe)
    if not backups:
        add("备份存在", False, "没有找到 .agybak 备份，无法独立校验")
        return out
    info = backups[0]
    manifest = json.loads(info.manifest_path.read_text(encoding="utf-8"))
    try:
        pristine = info.bin_path.read_bytes() if info.bin_path.is_file() else read_pristine(exe, info)
    except (OSError, ValueError) as e:
        add("出厂备份可读", False, str(e))
        return out
    live = exe.read_bytes()
    patches = manifest.get("patches") or []

    add("出厂备份 SHA256", _sha(pristine) == info.original_sha256,
        f"{info.original_sha256[:16]}... / {len(pristine)} B")
    add("文件大小不变", len(live) == len(pristine) == manifest.get("size"),
        f"pristine {len(pristine)} B == live {len(live)} B")
    add("patched SHA256 记录", info.patched_sha256 == _sha(live),
        f"manifest {info.patched_sha256[:16]}... vs live {_sha(live)[:16]}...")

    # ---- sort patch ranges, detect overlap, then compare every gap ----------
    def _decode_patch(p: dict):
        orig = (base64.b64decode(p["original_b64"].encode("ascii"))
                if "original_b64" in p else p["original"].encode("ascii"))
        new = p["new"].encode("ascii") if "new" in p else None
        return (int(p["offset"]), int(p["length"]), orig, new, str(p.get("recipe_id") or ""))

    ranges = sorted(_decode_patch(p) for p in patches)
    overlap = any(ranges[i][0] + ranges[i][1] > ranges[i + 1][0]
                  for i in range(len(ranges) - 1))
    add("补丁区间互不重叠", not overlap, f"{len(ranges)} 个区间")

    bad_gap = None
    cursor = 0
    untouched = 0
    for off, length, _orig, _new, _rid in ranges:
        if off > cursor:
            gap = live[cursor:off]
            if gap != pristine[cursor:off]:
                bad_gap = (cursor, off)
                break
            untouched += len(gap)
        cursor = off + length
    if cursor < len(live) and bad_gap is None:
        if live[cursor:] != pristine[cursor:]:
            bad_gap = (cursor, len(live))
        else:
            untouched += len(live) - cursor
    add("非补丁区域零改动", bad_gap is None,
        "全部一致" if bad_gap is None else f"发现越界差异 {bad_gap}")

    bad_patch = []
    diff_bytes = 0
    for off, length, orig, new, rid in ranges:
        live_slice = live[off:off + length]
        if new is not None:
            if length != len(new):
                bad_patch.append(f"{rid}: 长度 {length} != new {len(new)}")
                continue
            if pristine[off:off + length] != orig:
                bad_patch.append(f"{rid}@0x{off:x}: pristine 与记录原文不符")
            if live_slice != new:
                bad_patch.append(f"{rid}@0x{off:x}: live 与记录新文不符")
            diff_bytes += sum(a != b for a, b in zip(orig, new))
        else:
            if len(orig) != length:
                bad_patch.append(f"{rid}: 长度 {length} != orig {len(orig)}")
                continue
            if pristine[off:off + length] != orig:
                bad_patch.append(f"{rid}@0x{off:x}: pristine 与记录原文不符")
            if live_slice == orig:
                bad_patch.append(f"{rid}@0x{off:x}: live 区间仍为原文")
            diff_bytes += sum(a != b for a, b in zip(orig, live_slice))
    add("补丁区间逐字节读回", not bad_patch,
        "全部匹配" if not bad_patch else "; ".join(bad_patch[:4]))

    out.update({
        "patches": len(ranges), "diff_bytes": diff_bytes,
        "untouched_bytes": untouched,
        "original_sha256": info.original_sha256,
        "patched_sha256": _sha(live),
        "backup_id": info.id,
    })
    return out


def verify_l0(workspace: str | os.PathLike[str] | None = None) -> dict:
    out: dict = {"channels": [], "ok": True}
    try:
        _pp, payload = l0.load_payload()
    except (OSError, ValueError) as e:
        out["ok"] = False
        out["error"] = str(e)
        return out
    body = payload.strip()
    # Broadcast mode: verify every workspace the IDE actually opens, not just
    # the directory this script happens to live in.
    for st in l0.scan(workspace=workspace, all_workspaces=True):
        ch: dict = {"label": st.label, "path": str(st.path), "checks": []}
        path = st.path

        def add(name: str, ok: bool, detail: str) -> None:
            ch["checks"].append({"name": name, "ok": ok, "detail": detail})
            if not ok:
                out["ok"] = False

        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        add("文件存在", path.is_file(), f"{len(text.encode('utf-8'))} B")
        blocks = len(l0.MARKER_RE.findall(text))
        add("标记块唯一", blocks == 1, f"blocks={blocks}")
        add("完整矩阵已送达", body in text,
            f"payload {len(body)} B")
        bak, mf = l0._backup_files(path)
        if mf.is_file():
            manifest = json.loads(mf.read_text(encoding="utf-8"))
            raw_bak = bak.read_bytes() if bak.is_file() else b""
            pristine = raw_bak.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
            cleaned, had = l0.strip_matrix(text)
            orig_sha = manifest.get("original_sha256")
            sha_ok = _sha(raw_bak) == orig_sha or sha_of_text(pristine) == orig_sha
            add("出厂备份 SHA256", sha_ok,
                str(orig_sha or "")[:16] + "...")
            add("用户原文逐字保留", had and cleaned.rstrip() == pristine.rstrip(),
                f"原始 {len(raw_bak)} B")
        else:
            add("永久备份存在", False, "缺少 .agybak / manifest")
        out["channels"].append(ch)
    return out


def render(result: dict, as_json: bool = False) -> str:
    if as_json:
        return json.dumps(result, ensure_ascii=False, indent=2)
    b, z = result["binary"], result["l0"]
    lines = ["=" * 92, "  独立部署校验（只读 · 不依赖补丁引擎的判定）", "=" * 92,
             f"  目标: {b['path']}", f"  备份: {b.get('backup_id', '-')}",
             "-" * 92, "  [L3 二进制]"]
    for c in b["checks"]:
        lines.append(f"    {'OK  ' if c['ok'] else 'FAIL'}  {c['name']:<22} {c['detail']}")
    if b.get("patches"):
        lines.append(f"    补丁 {b['patches']} 处 / 差异字节 {b['diff_bytes']} B / "
                     f"未改动 {b['untouched_bytes']} B（其余全部逐字节一致）")
    lines.append("-" * 92)
    lines.append("  [L0 内容层]")
    for ch in z.get("channels", []):
        lines.append(f"    {ch['label']}  {ch['path']}")
        for c in ch["checks"]:
            lines.append(f"      {'OK  ' if c['ok'] else 'FAIL'}  {c['name']:<20} {c['detail']}")
    lines.append("-" * 92)
    ok = b["ok"] and z["ok"]
    lines.append("  判定：" + ("全部通过 —— 部署字节完整、无越界改动、用户原文零丢失"
                              if ok else "存在差异，见上方 FAIL"))
    lines.append("  退出码：" + ("0" if ok else "1"))
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Independent read-only deployment verifier")
    ap.add_argument("--exe", help="language_server 路径（默认自动发现）")
    ap.add_argument("--workspace",
                    help="项目级 UserRules 的工作区（默认本仓库根目录）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()

    exe = discover_exe(args.exe)
    if exe is None:
        print("[X] 找不到 language_server 二进制；用 --exe 指定。")
        return 1
    result = {"binary": verify_binary(exe), "l0": verify_l0(args.workspace)}
    result["ok"] = result["binary"]["ok"] and result["l0"]["ok"]
    print(render(result, as_json=args.json))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
