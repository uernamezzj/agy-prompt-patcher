# -*- coding: utf-8 -*-
r"""Generate docs/PATCH-DIFF-2.29.0.md from the real binary + recipe set.

Read-only. Every ORIGINAL / NEW pair in the generated document is read back
from the actual ``language_server`` on this machine, so the diff can never
drift from what ``apply --yes`` would really write.

Usage::

    python tools/gen_diff_doc.py
    python tools/gen_diff_doc.py --exe /path/to/exe --recipes recipes/2.29.0.json
    python tools/gen_diff_doc.py --out docs/PATCH-DIFF-3.0.0.md
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agypatch.config import discover_exe, utf8_stdout  # noqa: E402
from agypatch.engine import build_plan  # noqa: E402
from agypatch.recipes import RecipeSet, load_recipes  # noqa: E402

DEFAULT_RECIPES = ROOT / "recipes" / "2.29.0.json"
DEFAULT_OUT = ROOT / "docs" / "PATCH-DIFF-2.29.0.md"


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate a byte-accurate prompt diff document")
    ap.add_argument("--exe", help="language_server path (auto-discovered by default)")
    ap.add_argument("--recipes", default=str(DEFAULT_RECIPES))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    args = ap.parse_args()

    utf8_stdout()
    exe = Path(args.exe) if args.exe else discover_exe()
    if exe is None or not exe.is_file():
        print("[X] language_server binary not found. Pass --exe or set AGY_LANGUAGE_SERVER.")
        return 2
    data = exe.read_bytes()
    rs = load_recipes(args.recipes)
    plan = build_plan(exe, data, rs)

    L: list[str] = []
    def w(s: str = "") -> None:
        L.append(str(s))

    w("# 2.29.0 提示词变更清单（实测生成）")
    w()
    w("> 本文件由 `tools/gen_diff_doc.py` 从**当前真实 `language_server.exe`** 逐字节读出，")
    w("> 不是手写的规则描述。`ORIGINAL` 是 exe 里现存原文，`NEW` 是 `apply --yes` 会写入的完整字节。")
    w("> 所有 `NEW` 长度 == `ORIGINAL` 长度，不足部分用 `0x20` 空格补齐，文件大小恒定。")
    w()
    w("| 项 | 值 |")
    w("|---|---|")
    w("| 二进制 | `resources/bin/language_server.exe` |")
    w("| 大小 | %d B |" % len(data))
    w("| SHA256 | `%s` |" % plan.exe_sha256)
    w("| 产品版本 | %s |" % plan.product_version)
    w("| 可打印槽总数 | %d |" % plan.slot_count)
    w("| 规则条数 | %d（默认启用 %d / 关闭 %d） |" % (len(rs.recipes), len(rs.enabled), len(rs.recipes) - len(rs.enabled)))
    w("| 实际写入位置 | %d 处 |" % len(plan.ready))
    w("| 写入总字节 | %d B（占文件 %.6f%%） |" % (
        sum(a.length for a in plan.ready),
        100.0 * sum(a.length for a in plan.ready) / len(data)))
    w()

    groups: dict[str, list] = defaultdict(list)
    for a in plan.ready:
        groups[a.recipe_id].append(a)

    w("## 一、默认启用的改动（去重后 %d 条规则 → %d 个写入位置）" % (len(groups), len(plan.ready)))
    w()
    w("同一条规则可能因 `match_all` 命中多处，下表按规则聚合，偏移全部列出。")
    w()
    w("| # | 规则 ID | 分组 | 命中数 | 偏移 | 槽长 | 模式 |")
    w("|---|---|---|---|---|---|---|")
    for i, (rid, acts) in enumerate(groups.items(), 1):
        offs = ", ".join("`0x%x`" % a.offset for a in acts) if len(acts) <= 3 else (
            "`0x%x` … `%s`（共 %d 处，见附录）" % (acts[0].offset, hex(acts[-1].offset), len(acts)))
        w("| %d | `%s` | %s | %d | %s | %d B | %s |" % (
            i, rid, acts[0].group, len(acts), offs, acts[0].length, acts[0].mode))
    w()

    for i, (rid, acts) in enumerate(groups.items(), 1):
        a = acts[0]
        w("### %d. `%s` — %s" % (i, rid, a.title))
        w()
        w("**原文**（exe 中现存，%d B）：" % len(a.original))
        w()
        w("```text")
        w(a.original.decode("ascii", "replace"))
        w("```")
        w()
        body = a.new.rstrip(b" ")
        pad = len(a.new) - len(body)
        w("**写入**（%d B = %d B 正文 + %d 个 `0x20` 填充空格）：" % (len(a.new), len(body), pad))
        w()
        w("```text")
        w(body.decode("ascii", "replace"))
        w("```")
        w()
        if len(acts) > 1:
            w("命中的 %d 个偏移：" % len(acts))
            w()
            w("```")
            w(", ".join("0x%x" % x.offset for x in acts))
            w("```")
            w()

    w("## 二、默认关闭的规则（不会写入，仅作参考）")
    w()
    disabled = [r for r in rs.recipes if not r.enabled]
    allrs = RecipeSet(
        name=rs.name + " (all)", min_version=rs.min_version, description=rs.description,
        recipes=[replace(r, enabled=True) for r in rs.recipes], source=rs.source,
    )
    plan_all = build_plan(exe, data, allrs)
    by_id = {a.recipe_id: a for a in plan_all.actions}
    w("| 规则 ID | 模式 | 锚点状态 | 槽长 | 启用后写入 | 风险 |")
    w("|---|---|---|---|---|---|")
    for r in disabled:
        a = by_id.get(r.id)
        if a is None or a.offset < 0:
            w("| `%s` | %s | MISSING（锚点已消失） | — | 不写入 | 需重新定位 |" % (r.id, r.mode))
        else:
            w("| `%s` | %s | READY | %d B | %s | 见下方说明 |" % (
                r.id, r.mode, a.length, "整槽 `0x20` 空格" if r.mode == "blank" else "等长替换"))
    w()
    w("> **重要**：`mode=blank` 会把锚点所在的**整段可打印 ASCII run** 全部填成空格。")
    w("> 2.29.0 的 Go 二进制里，部分提示词与相邻字符串常量/其它提示词共用同一段连续 run，")
    w("> 因此启用前必须逐条核对附录 A 里的 ORIGINAL 全文，确认不会误伤非目标内容。")
    w("> 规则集中已排除锚点落在纯字符串常量池的规则（见 CHANGELOG 0.1.1）。")
    w()

    w("## 附录 A：默认关闭规则的槽原文")
    w()
    for r in disabled:
        a = by_id.get(r.id)
        w("#### `%s`" % r.id)
        w()
        if a is None or a.offset < 0:
            w("锚点在本版本中不存在：`%s`" % r.anchor)
        else:
            w("`0x%x` / %d B" % (a.offset, a.length))
            w()
            w("```text")
            w(a.original.decode("ascii", "replace"))
            w("```")
        w()

    w("## 附录 B：所有写入位置的完整偏移")
    w()
    w("```")
    for a in plan.ready:
        w("%-36s 0x%08x  %4d B  %s" % (a.recipe_id, a.offset, a.length, a.mode))
    w("```")
    w()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("WROTE", out, "lines", len(L))
    print("rules", len(groups), "actions", len(plan.ready), "disabled", len(disabled))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
