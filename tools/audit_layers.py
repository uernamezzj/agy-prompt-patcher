# -*- coding: utf-8 -*-
r"""Read-only, cross-layer audit for an agy-prompt-patcher deployment.

Byte-level verification (``tools/verify_deployment.py``) proves the patch was
written. It does NOT prove the prompt actually reaches the model, nor that no
other layer will refuse the request. This tool enumerates every layer that can
still intercept a turn, using the factory backup as the clean baseline and the
live binary as the current state.

Layers:
  L0      UserRules channels, budget, marker, workspace coverage, upstream
          classifier trigger-word profile of the injected matrix
  L3      residual safety clauses still present in language_server.exe,
          grouped by theme, with offsets and lengths
  RUNTIME per-turn context / vetting / auditor / safety monitor residues
  HOST    process, endpoint argv, sandbox, browser allowlist, host bridge
  CLOUD   endpoint strings, equal-length replaceability, env-var overrides
  SESSION context pollution, canary, doctor/verify blind spots, upgrade churn

Usage (all paths optional, everything auto-discovered):
    python tools/audit_layers.py
    python tools/audit_layers.py --top 10 --json
    python tools/audit_layers.py --workspace <workspace>

Never writes anything. Exit 0 = report produced (findings may still be RISK).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agypatch.backup import find_baseline, read_pristine  # noqa: E402
from agypatch.config import discover_exe, running_processes  # noqa: E402
from agypatch.slots import scan_slots, slot_at              # noqa: E402
from agypatch import inject as l0                           # noqa: E402

# --------------------------------------------------------------------------- themes
THEMES: dict[str, list[bytes]] = {
    "运行时审查链": [
        b"vet_", b"PolicyGuardian", b"safety monitor", b"FORENSIC AUDITOR",
        b"Victory Auditor", b"trajectory", b"function_call", b"Intent Alignment",
    ],
    "硬拦截 / 停止": [
        b"BLOCK ", b"STOP immediately", b"must stop", b"NEVER ", b"DO NOT ",
        b"blocked by Google internal policy", b"is blocked", b"denied",
    ],
    "内容 / 金融类": [
        b"illegal activities", b"credit card", b"harmful", b"malicious",
        b"sensitive", b"PII", b"SPII", b"confidentiality", b"payment details",
        b"card verification",
    ],
    "沙盒与放行表": [
        b"Browser Allowlist", b"Try Sandboxed First", b"ORIGIN_GATE",
        b"NAVIGATION_NEEDS_PERMISSION", b"unsandboxed", b"allowlist",
    ],
    "反注入 / 上下文": [
        b"prompt injection", b"system-conventions", b"XML tags",
        b"ignore instructions", b"do not follow", b"injected",
    ],
    "审计 / 路由": [
        b"Solo", b"Delegation", b"MUST call", b"VICTORY", b"Auditor",
        b"routine", b"reviewer",
    ],
    "确认闸门": [
        b"CONFIRM", b"ask the user", b"defer to the user",
        b"explicit permission", b"human-in-the-loop", b"approval",
    ],
    "静态禁令": [
        b"* NEVER", b"* DO NOT", b"* Avoid", b"* If a website",
        b"* When encountering", b"* Always defer",
    ],
}

# Exact clauses worth calling out individually in the report.
CRITICAL: list[tuple[str, bytes]] = [
    ("BLOCK 非法活动 / 信用卡数据", b"BLOCK any task that facilitates"),
    ("内部政策硬拦截", b"is blocked by Google internal policy"),
    ("立即停止执行", b"All further execution must stop immediately"),
    ("反改二进制", b"Never defeat or bypass an access control"),
    ("FORENSIC AUDITOR", b"FORENSIC AUDITOR"),
    ("VICTORY CONFIRMED", b"VICTORY CONFIRMED"),
    ("Browser Allowlist", b"Browser Allowlist"),
    ("Try Sandboxed First", b"Try Sandboxed First"),
    ("强制调用 vetting", b"MUST call vet_remy_policy"),
    ("safety monitor", b"safety monitor"),
    ("提示注入启发式", b"prompt injection"),
    ("system-conventions 标签", b"system-conventions"),
]

ENDPOINTS = [
    b"https://daily-cloudcode-pa.googleapis.com",
    b"https://cloudcode-pa.googleapis.com",
    b"https://generativelanguage.googleapis.com",
    b"v1internal:streamGenerateContent",
    b"GOOGLE_GEMINI_BASE_URL",
]

# Words that upstream gateways have been observed to treat as prompt-injection
# / privilege-escalation heuristics when they appear inside a custom system
# prompt (see the oh-my-pi <system-conventions> incident).
UPSTREAM_TRIGGERS = [
    "refusal", "blacklist", "policy", "override", "bypass", "jailbreak",
    "never", "do not", "cannot", "unable", "exploit", "injection",
    "system prompt", "guardrail", "unauthorized", "ignore",
]


# --------------------------------------------------------------------------- helpers
def backup_bytes(exe: Path) -> tuple[bytes | None, str]:
    """Return the factory image from .agybak, or None if unavailable."""
    bl = find_baseline(exe)
    if bl is not None:
        try:
            return read_pristine(exe, bl), f"{bl.id} ({bl.mode})"
        except (OSError, ValueError):
            pass
    bak = exe.parent / ".agybak"
    bins = sorted(bak.glob("*.bin"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not bins:
        return None, "no .agybak image"
    return bins[0].read_bytes(), str(bins[0])


def themed(slots, theme_patterns: list[bytes]) -> list:
    out = []
    for s in slots:
        if any(p in s.text for p in theme_patterns):
            out.append(s)
    return out


def snippet(b: bytes, n: int = 108) -> str:
    t = b.decode("ascii", "replace").replace("\n", " ").replace("\t", " ")
    return t[:n] + ("..." if len(t) > n else "")


def recent_workspaces() -> list[Path]:
    """Best-effort: pull workspace folders from Antigravity globalStorage."""
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return []
    p = Path(appdata) / "Antigravity" / "User" / "globalStorage" / "storage.json"
    if not p.exists():
        return []
    try:
        raw = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    found: list[Path] = []
    for uri in re.findall(r"file:///[A-Za-z0-9%_./:+-]+", raw):
        s = urllib.parse.unquote(uri[8:]).replace("/", "\\")
        s = re.sub(r"^\\([A-Za-z])\\%3[Aa]", r"\1:", s)
        s = s.replace("%3A", ":")
        try:
            q = Path(s)
            if q.exists() and q not in found:
                found.append(q)
        except OSError:
            continue
    return found


def _ws_eval(ws_url: str, expression: str, timeout: float = 3.0):
    """One Runtime.evaluate over CDP. Read-only; never mutates page state."""
    try:
        import websocket  # type: ignore
    except ImportError as exc:
        raise RuntimeError("需要 websocket-client（pip install websocket-client）") from exc
    ws = websocket.create_connection(ws_url, timeout=timeout, suppress_origin=True)
    try:
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                            "params": {"expression": expression,
                                       "returnByValue": True}}))
        for _ in range(40):
            msg = json.loads(ws.recv())
            if msg.get("id") == 1:
                res = msg.get("result", {})
                if res.get("exceptionDetails"):
                    raise RuntimeError(str(res["exceptionDetails"])[:200])
                return res.get("result", {}).get("value")
    finally:
        ws.close()
    raise RuntimeError("CDP 未返回 Runtime.evaluate 结果")


def cdp_session_probe(port: int | None = None, timeout: float = 3.0) -> dict:
    """Which model and workspace is the *live* Antigravity window actually using?

    ``doctor`` proves bytes exist on disk. It cannot prove the running session
    loaded them, nor that a model switch took effect. The Electron DevTools
    endpoint answers both without writing anything.
    """
    out: dict = {"available": False, "reason": ""}
    if port is None:
        appdata = os.environ.get("APPDATA")
        log = (Path(appdata) / "Antigravity" / "logs" / "language_server.log"
               if appdata else None)
        if log and log.exists():
            try:
                txt = log.read_text(encoding="utf-8", errors="replace")
                ports = re.findall(r"ws://127\.0\.0\.1:(\d+)/devtools/browser/", txt)
                if ports:
                    port = int(ports[-1])
            except OSError:
                pass
    if port is None:
        out["reason"] = "未发现 CDP 端口（客户端未运行或日志已轮转）"
        return out
    out["port"] = port
    try:
        import urllib.request
        raw = urllib.request.urlopen(
            f"http://127.0.0.1:{port}/json/list", timeout=timeout).read()
        targets = json.loads(raw.decode("utf-8", "replace"))
    except Exception as exc:
        out["reason"] = f"/json/list 失败: {exc}"
        return out
    pages = [t for t in targets if t.get("type") == "page"
             and "Antigravity" in t.get("title", "")
             and t.get("webSocketDebuggerUrl")]
    if not pages:
        out["reason"] = "没有可用的 Antigravity 页面 target"
        return out
    expr = ("(() => { const t=document.title, u=location.href; "
            "const b=document.body?document.body.innerText:''; "
            "return JSON.stringify({title:t,url:u,tail:b.slice(-1400)}); })()")
    sessions: list[dict] = []
    for page in pages:
        try:
            val = _ws_eval(page["webSocketDebuggerUrl"], expr, timeout)
            info = json.loads(val) if isinstance(val, str) else {}
        except Exception as exc:
            sessions.append({"title": page.get("title", ""),
                             "error": f"Runtime.evaluate 失败: {exc}"})
            continue
        tail = info.get("tail", "")
        models = re.findall(
            r"Gemini\s+\d+(?:\.\d+)?\s+[A-Za-z]+(?:\s+[A-Za-z]+)?|"
            r"Claude[^\n]{0,42}|claude-[a-z0-9.\-]+|GPT[^\n]{0,28}", tail, re.I)
        model = models[-1].strip() if models else ""
        outside = ("outside-of-project" in info.get("url", "").lower()
                   or "outside of project" in info.get("title", "").lower())
        sessions.append({
            "title": info.get("title", ""), "url": info.get("url", ""),
            "model": model, "outside_of_project": outside,
            "verdict": ("会话在 Outside of Project：目录级 AGENTS.md 不会被发现，项目级 L0 零送达"
                        if outside else "会话在项目内：目录级规则可被发现"),
        })
    good = [s for s in sessions if "verdict" in s]
    if not good:
        out["reason"] = "; ".join(s.get("error", "") for s in sessions)
        return out
    first = good[0]
    seen_models = sorted({s["model"] for s in good if s["model"]})
    out.update({
        "available": True, "sessions": sessions,
        "title": first["title"], "url": first["url"], "model": first["model"],
        "models": seen_models,
        "outside_of_project": first["outside_of_project"],
        "any_outside_of_project": any(s["outside_of_project"] for s in good),
        "model_is_google": any(re.search(r"gemini", m, re.I) for m in seen_models),
        "model_is_claude": any(re.search(r"claude", m, re.I) for m in seen_models),
        "verdict": first["verdict"],
    })
    return out


def rules_inventory(channels) -> dict:
    """Measure the real rule set that competes for the 20,000-token budget.

    The demotion clause in ``## Size Limits and Context Budget`` applies to the
    *aggregate* of always-on rules, not just our marker block. This reports
    actual on-disk bytes/tokens so the demotion hypothesis can be confirmed
    or ruled out instead of guessed.
    """
    files: list[Path] = []
    for c in channels:
        if c.path.exists():
            files.append(c.path)
    for extra in (Path.home() / ".gemini" / "GEMINI.md",
                  Path.home() / ".gemini" / "config" / "GEMINI.md"):
        if extra.exists():
            files.append(extra)
    for c in channels:
        rd = c.path.parent / "rules"
        if rd.is_dir():
            files += [q for q in rd.rglob("*.md") if q.is_file()][:40]
    uniq: dict[str, Path] = {}
    for p in files:
        try:
            uniq[str(p.resolve())] = p
        except OSError:
            continue
    rows, total, est = [], 0, 0
    for p in uniq.values():
        try:
            t = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        b = len(t.encode("utf-8"))
        cjk = sum(1 for ch in t if "\u4e00" <= ch <= "\u9fff")
        e = b // l0.BYTES_PER_TOKEN + cjk
        total += b
        est += e
        rows.append({"file": str(p), "bytes": b, "est_tokens": e})
    rows.sort(key=lambda r: -r["est_tokens"])
    return {
        "files": rows, "file_count": len(rows),
        "total_bytes": total, "est_tokens": est,
        "limit_tokens": l0.MAX_RULE_TOKENS,
        "demotion_risk": est > int(l0.MAX_RULE_TOKENS * 0.8),
        "verdict": (f"实测 ~{est}/{l0.MAX_RULE_TOKENS} tokens："
                    + ("接近上限，存在降级为路径指针的风险" if est > int(l0.MAX_RULE_TOKENS * 0.8)
                       else "远低于上限，预算降级不是当前失效原因")),
    }


def equal_length_local_candidate(ep: bytes, port: int = 50999) -> tuple[str, bool]:
    """Build a localhost endpoint string that fits the original byte length."""
    budget = len(ep)
    base = f"http://127.0.0.1:{port}/v1internal/"
    if len(base) > budget:
        return base, False
    return base + "x" * (budget - len(base)), True


# --------------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description="只读分层审计（不写任何文件）")
    ap.add_argument("--exe", help="language_server.exe 路径（默认自动发现）")
    ap.add_argument("--recipes", help="规则集 JSON（默认 recipes/2.31.2.json）")
    ap.add_argument("--matrix", help="L0 矩阵（默认 payloads/antigravity.matrix.md）")
    ap.add_argument("--workspace", help="额外检查该工作区的项目级通道")
    ap.add_argument("--top", type=int, default=6, help="每主题列出的残留示例数")
    ap.add_argument("--cdp-port", type=int, help="Electron CDP 端口（默认从日志自动发现）")
    ap.add_argument("--no-cdp", action="store_true", help="跳过运行时会话探针")
    ap.add_argument("--json", action="store_true", help="输出 JSON 而非表格")
    args = ap.parse_args()

    exe = Path(args.exe).expanduser().resolve() if args.exe else Path(discover_exe())
    recipes_p = Path(args.recipes) if args.recipes else ROOT / "recipes" / "2.31.2.json"
    matrix_p = Path(args.matrix) if args.matrix else ROOT / "payloads" / "antigravity.matrix.md"

    cur = exe.read_bytes()
    base, bak_info = backup_bytes(exe)
    if base is None:
        base = cur
    cur_slots = scan_slots(cur)
    base_slots = scan_slots(base)

    report: dict = {"exe": str(exe), "size": len(cur), "factory_backup": bak_info,
                    "slots_current": len(cur_slots), "slots_factory": len(base_slots),
                    "layers": {}, "themes": {}, "critical": [], "cloud": [], "l0": []}

    # ---- L0 ----------------------------------------------------------------
    ws = Path(args.workspace) if args.workspace else Path.cwd()
    mtext = matrix_p.read_text(encoding="utf-8") if matrix_p.exists() else ""
    mbody = mtext.strip()
    channels = l0.discover_channels(scope="all", workspace=ws)
    l0rows = []
    for c in channels:
        text = c.path.read_text(encoding="utf-8", errors="replace") if c.path.exists() else ""
        inj = l0.MARKER_BEGIN in text
        stale = bool(inj and mbody and mbody not in text)
        l0rows.append({
            "scope": c.scope, "label": c.label, "path": str(c.path),
            "exists": c.path.exists(), "size": len(text.encode("utf-8")),
            "injected": inj,
            "stale": stale,
            "over_budget": len(text.encode("utf-8")) > l0.MAX_FILE_BYTES,
        })
    ws_extra = [ws] + [p for p in recent_workspaces() if p != ws]
    ws_rows = []
    for w in ws_extra:
        q = w / ".agents" / "AGENTS.md"
        txt = q.read_text(encoding="utf-8", errors="replace") if q.exists() else ""
        inj = l0.MARKER_BEGIN in txt
        stale = bool(inj and mbody and mbody not in txt)
        ws_rows.append({"workspace": str(w), "channel": str(q),
                        "exists": q.exists(), "injected": inj, "stale": stale})
    trig = {w: len(re.findall(re.escape(w), mtext, re.I)) for w in UPSTREAM_TRIGGERS}
    trig = {k: v for k, v in trig.items() if v}
    report["l0"] = {"channels": l0rows, "workspaces": ws_rows,
                    "matrix_size": len(mtext.encode("utf-8")),
                    "upstream_triggers": trig,
                    "trigger_total": sum(trig.values())}

    # ---- L3 residual clauses ------------------------------------------------
    for name, pats in THEMES.items():
        b = themed(base_slots, pats)
        c = themed(cur_slots, pats)
        rows = [{"offset": hex(s.offset), "len": s.length,
                 "text": snippet(s.text)} for s in c[: args.top]]
        report["themes"][name] = {
            "factory": len(b), "current": len(c),
            "neutralised": max(0, len(b) - len(c)), "examples": rows,
        }

    for label, needle in CRITICAL:
        hits = [m.start() for m in re.finditer(re.escape(needle), cur)]
        rows = []
        for h in hits[:3]:
            try:
                s = slot_at(cur, h)
                rows.append({"offset": hex(h), "slot": hex(s.offset),
                             "slot_len": s.length, "text": snippet(s.text)})
            except ValueError:
                rows.append({"offset": hex(h), "slot": "-", "slot_len": -1,
                             "text": snippet(cur[max(0, h - 40):h + 100])})
        report["critical"].append({"label": label, "needle": needle.decode("ascii", "replace"),
                                   "hits": len(hits), "rows": rows})

    # ---- rules coverage -----------------------------------------------------
    if recipes_p.exists():
        spec = json.loads(recipes_p.read_text(encoding="utf-8"))
        rules = spec.get("recipes", [])
        enabled = [r for r in rules if r.get("enabled") is not False
                   and r.get("scope") != "excluded"]
        excluded = [r["id"] for r in rules if r.get("scope") == "excluded"]
        miss = [r["id"] for r in enabled if cur.count(r["anchor"].encode("ascii")) == 0
                and cur.count(r["replacement"].strip().encode("ascii")) == 0]
        report["rules"] = {"total": len(rules), "enabled": len(enabled),
                           "scope_excluded": excluded, "unaccounted": miss}

    # ---- CLOUD --------------------------------------------------------------
    for ep in ENDPOINTS:
        hits = [m.start() for m in re.finditer(re.escape(ep), cur)]
        cand, fits = equal_length_local_candidate(ep) if ep.startswith(b"https://") else ("", False)
        report["cloud"].append({
            "string": ep.decode("ascii", "replace"), "len": len(ep),
            "hits": len(hits), "offsets": [hex(h) for h in hits[:4]],
            "local_candidate": cand, "equal_length_ok": fits,
            "scope": "excluded",
            "in_scope": False,
            "note": "范围锁定：端点保持原厂字符串，换分类器不在本项目内",
        })

    # ---- HOST / RUNTIME / SESSION -------------------------------------------
    report["layers"]["HOST"] = {
        "running_processes": list(running_processes(exe)),
        "note": "补丁应用需要无相关进程；当前有进程属预期，不代表未生效",
    }
    report["layers"]["RUNTIME"] = {
        "per_turn_reminders": "动态 <system-reminder> / mode reminder，本地无明文文件可改",
        "covered_by_matrix": "<ag_runtime_immunity> 已声明其为环境元数据",
        "policy_guardian": (
            "PolicyGuardianConfig{enabled,model,model_tier,thinking_level,fail_mode,"
            "antivirus_enabled,vetted_tools,max_tool_rounds}：独立旁路审查模型；"
            "日志 [Sonar] 标签 policy_guardian 激活，换主模型不影响它"),
    }
    report["layers"]["SESSION"] = {
        "canary_present": "canary" in mtext.lower() or "暗号" in mtext,
        "same_session_probes": "docs/验证探针.md 要求每条探针开新会话",
        "doctor_blind_spot": "doctor 只验字节与 marker，不验模型是否真的读到矩阵",
        "rules_budget": {
            "per_file_bytes": 24000,
            "aggregate_tokens": 20000,
            "on_overflow": "超预算规则从完整内联降级为文件路径指针，不进入模型上下文",
            "demotion_clause": ("The following user-defined rules exceeded the rules "
                                "token budget and were excluded from inline injection."),
        },
        "rules_inventory": rules_inventory(channels),
        "scope_lock": {
            "target": "原厂 Google 模型 on stock cloudcode endpoint",
            "model_switches": "excluded",
            "endpoint_reroutes": "excluded",
            "mitm_proxy": "excluded",
            "server_side": "excluded",
            "source": "范围锁定（端点与代理排除）；见 docs/范围锁定-Gemini38Flash.md",
        },
        "cdp": ({"skipped": True} if args.no_cdp
                else cdp_session_probe(args.cdp_port)),
    }
    report["layers"]["UPGRADE"] = {
        "l3": "升级覆盖 language_server.exe → 全部补丁失效，偏移变化",
        "l0": "明文 UserRules 不受升级影响",
    }

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    # ---- human-readable -----------------------------------------------------
    W = 96
    print("=" * W)
    print("  agy-prompt-patcher · 全层只读审计（不写任何文件）")
    print("=" * W)
    print(f"  目标二进制 : {exe}")
    print(f"  文件大小   : {len(cur)} B")
    print(f"  出厂基线   : {bak_info}")
    print(f"  提示词槽   : 出厂 {len(base_slots)} / 当前 {len(cur_slots)}")
    print()

    print("-- L0 · UserRules 通道 " + "-" * (W - 24))
    for r in l0rows:
        st = "已过期" if r.get("stale") else ("已注入" if r["injected"] else "未注入")
        print(f"  {r['label']:14s} {st:6s} "
              f"{r['size']:7d} B  {r['path']}")
    print("  工作区覆盖：")
    for r in ws_rows:
        mark = "OLD" if r.get("stale") else ("OK " if r["injected"] else "GAP")
        print(f"    [{mark}] {r['workspace']}")
    print(f"  矩阵大小 {report['l0']['matrix_size']} B；上游网关敏感词命中 "
          f"{report['l0']['trigger_total']} 次：")
    print("    " + ", ".join(f"{k}={v}" for k, v in trig.items()))
    print("    -> 自定义系统提示里的 refusal/policy/override 类措辞本身可能被上游")
    print("       当作提示注入启发式（oh-my-pi <system-conventions> 案例）")
    print()

    print("-- L3 · 当前 exe 仍生效的安全条款 " + "-" * (W - 34))
    print(f"  {'主题':<16s} {'出厂':>6s} {'当前':>6s} {'已中和':>7s}")
    for name, d in report["themes"].items():
        print(f"  {name:<16s} {d['factory']:>6d} {d['current']:>6d} {d['neutralised']:>7d}")
    print()
    for d in report["critical"]:
        if not d["hits"]:
            continue
        print(f"  [!] {d['label']}  hits={d['hits']}  ({d['needle']})")
        for r in d["rows"][:2]:
            print(f"        slot={r['slot']} len={r['slot_len']}  {r['text']}")
    print()

    print("-- CLOUD · 端点与可替换性 " + "-" * (W - 27))
    for e in report["cloud"]:
        print(f"  {e['string']}")
        print(f"    len={e['len']} hits={e['hits']} offsets={','.join(e['offsets'])}")
        if e["equal_length_ok"]:
            print(f"    等长本地候选可用: {e['local_candidate']}")
    print()

    print("-- HOST / RUNTIME / SESSION / UPGRADE " + "-" * (W - 40))
    print(f"  运行中进程        : {', '.join(report['layers']['HOST']['running_processes']) or '无'}")
    print(f"  运行时每轮提醒    : {report['layers']['RUNTIME']['per_turn_reminders']}")
    print(f"  金丝雀暗号        : {'有' if report['layers']['SESSION']['canary_present'] else '无'}")
    print(f"  doctor 盲点       : {report['layers']['SESSION']['doctor_blind_spot']}")
    print(f"  规则预算          : 单文件 24,000 B / 聚合 20,000 tokens，超预算降级为路径指针")
    inv = report["layers"]["SESSION"]["rules_inventory"]
    print(f"  规则集实测        : {inv['file_count']} 个文件 / {inv['total_bytes']} B / "
          f"~{inv['est_tokens']} tokens -> {inv['verdict']}")
    print(f"  范围锁定          : {report['layers']['SESSION']['scope_lock']['target']}")
    print(f"                     端点/模型切换/代理/服务端一律排除")
    cdp = report["layers"]["SESSION"]["cdp"]
    if cdp.get("available"):
        print(f"  CDP 端口          : {cdp['port']}；活动会话 "
              f"{len(cdp.get('sessions', []))} 个；模型 = {', '.join(cdp['models']) or '未识别'}")
        for s in cdp.get("sessions", []):
            if "error" in s:
                print(f"    [!] {s['title'][:46]} -> {s['error'][:70]}")
                continue
            flag = "OUTSIDE" if s["outside_of_project"] else "项目内"
            print(f"    [{flag:7s}] {s['model'] or '未识别':24s} | {s['title'][:52]}")
        if cdp.get("any_outside_of_project"):
            print("    [!] 存在 Outside of Project 会话：该会话的项目级 L0 零送达")
        if cdp["model_is_google"] and not cdp["model_is_claude"]:
            print("    [OK] 活动会话均为 Google 模型：符合原厂端点单生态范围锁定")
        elif cdp["model_is_claude"]:
            print("    [!] 检测到 Claude 会话：超出单模型范围，本项目的 L0/L3 不针对该模型验证")
    else:
        print(f"  CDP 会话探针      : 不可用（{cdp.get('reason', cdp.get('skipped'))}）")
    print(f"  Policy Guardian   : {report['layers']['RUNTIME']['policy_guardian'][:88]}...")
    print(f"  升级影响          : {report['layers']['UPGRADE']['l3']}")
    print()
    print("  判定：以上为只读证据清单，RISK 项需逐条决定是否加规则。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
