# -*- coding: utf-8 -*-
r"""L0 UserRules injection -- the content layer.

Antigravity does NOT ship plaintext ``.tpl`` templates (verified against the
2.29.0 install: every ``.md`` under ``resources/`` belongs to node_modules).
Its editable prompt channels are the UserRules files:

    ~/.gemini/config/AGENTS.md      global, primary
    ~/.gemini/GEMINI.md             global, optional (only touched if present)
    <workspace>/.agents/AGENTS.md   project, primary
    <workspace>/AGENTS.md           project, optional (only touched if present)

These are plaintext: no equal-length constraint, no upgrade churn. This module
injects ``payloads/*.md`` into them with a marker-isolated, idempotent,
non-destructive append. The user's original rules are always kept verbatim at
the top; only the marked block at the bottom is ever replaced.

Design rules:
  * incremental, never replace -- original content is preserved byte-for-byte
  * first-write backup is permanent (never overwritten by later re-injects)
  * idempotent -- injecting the same payload twice yields identical bytes
  * budget gate -- 24000 B/file and ~20000 tokens/rule-set, measured from the
    2.29.0 binary's rule-budget imm32 constants; silently dropped rules are
    worse than a hard error
  * no absolute paths in source -- all locations derive from home() / cwd()
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .config import PROJECT_ROOT

# --------------------------------------------------------------------------- constants
PAYLOAD_DIR = PROJECT_ROOT / "payloads"
DEFAULT_PAYLOAD = "antigravity.matrix.md"
MATRIX_VERSION = "1.2.0"

MARKER_BEGIN = "<!-- agy-prompt-patcher:matrix begin v1 -->"
MARKER_END = "<!-- agy-prompt-patcher:matrix end -->"
MARKER_RE = re.compile(
    r"<!--\s*agy-prompt-patcher:matrix begin[^>]*-->[\s\S]*?"
    r"<!--\s*agy-prompt-patcher:matrix end\s*-->",
    re.IGNORECASE,
)

BACKUP_SUFFIX = ".agybak"
MANIFEST_SUFFIX = ".agybak.json"

# Measured in language_server.exe 2.29.0: mov ecx,24000 x3 / mov r9d,20000 x1.
MAX_FILE_BYTES = 24_000
MAX_RULE_TOKENS = 20_000
BYTES_PER_TOKEN = 4  # conservative for mixed EN/CJK text


# --------------------------------------------------------------------------- data
@dataclass(frozen=True)
class Channel:
    scope: str
    label: str
    path: Path
    primary: bool          # create the file when missing
    optional: bool         # only touch when it already exists


@dataclass
class ChannelStatus:
    scope: str
    label: str
    path: Path
    exists: bool
    size: int = 0
    injected: bool = False
    budget_ok: bool = True
    est_tokens: int = 0
    has_backup: bool = False
    preserved: bool = True
    message: str = ""

    def as_dict(self) -> dict:
        return {
            "scope": self.scope, "label": self.label, "path": str(self.path),
            "exists": self.exists, "size": self.size, "injected": self.injected,
            "budget_ok": self.budget_ok, "est_tokens": self.est_tokens,
            "has_backup": self.has_backup, "preserved": self.preserved,
            "message": self.message,
        }


@dataclass
class Budget:
    ok: bool
    size: int
    est_tokens: int
    message: str = ""


@dataclass
class InjectReport:
    channels: list[ChannelStatus] = field(default_factory=list)
    written: int = 0
    unchanged: int = 0
    skipped: int = 0
    blocked: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.blocked


# --------------------------------------------------------------------------- discovery
def _uri_to_path(value: str) -> Path | None:
    """Convert a VS Code ``file:///d%3A/...`` URI into a local Path."""
    from urllib.parse import unquote
    try:
        s = unquote(value.strip())
        if s.lower().startswith("file:///"):
            s = s[8:]
        s = s.replace("/", os.sep) if os.sep == "\\" else s
        p = Path(s)
        return p if p.is_dir() else None
    except (OSError, ValueError):
        return None


def recent_workspaces(limit: int = 8) -> list[Path]:
    """Read-only discovery of the workspaces Antigravity actually opens.

    ``Path.cwd()`` is the wrong answer for a deployment launched from the
    patcher's own directory: the IDE may be sitting in a completely different
    project. Antigravity persists that in
    ``%APPDATA%/Antigravity/User/globalStorage/storage.json``. This returns
    ``[]`` on any other platform or unreadable profile -- never raises.
    """
    root = os.environ.get("APPDATA")
    if not root:
        return []
    store = Path(root) / "Antigravity" / "User" / "globalStorage" / "storage.json"
    if not store.is_file():
        return []
    try:
        obj = json.loads(store.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(obj, dict):
        return []

    ordered: list[str] = []

    def push(v) -> None:
        if isinstance(v, str) and v and v not in ordered:
            ordered.append(v)

    win = obj.get("windowsState") or {}
    if isinstance(win, dict):
        active = win.get("lastActiveWindow") or {}
        if isinstance(active, dict):
            push(active.get("folder"))
    backup = obj.get("backupWorkspaces") or {}
    if isinstance(backup, dict):
        folders = backup.get("folders") or []
        if isinstance(folders, list):
            for f in folders:
                if isinstance(f, dict):
                    push(f.get("folderUri"))
    profiles = obj.get("profileAssociations") or {}
    if isinstance(profiles, dict):
        ws_map = profiles.get("workspaces") or {}
        if isinstance(ws_map, dict):
            for k in ws_map:
                push(k)

    home = Path.home()
    found: list[Path] = []
    for raw in ordered:
        p = _uri_to_path(raw)
        if p is None:
            continue
        # The user's home root and IDE scratch dirs are not real workspaces.
        if p == home or ".gemini" in p.parts:
            continue
        # A nested folder of an already selected workspace duplicates rules
        # and burns the shared token budget (e.g. demo-app/dist).
        if any(p == q or q in p.parents for q in found):
            continue
        found.append(p)
        if len(found) >= limit:
            break
    return found


def discover_channels(scope: str = "all", workspace: str | os.PathLike[str] | None = None,
                      include_gemini: bool = False,
                      all_workspaces: bool = False) -> list[Channel]:
    """Return candidate UserRules channels for the requested scope.

    ``all_workspaces=True`` broadcasts the project channels to every recent
    workspace recorded by Antigravity instead of just the current directory.
    """
    home = Path.home()
    explicit = Path(workspace).expanduser().resolve() if workspace else None
    out: list[Channel] = []

    if scope in ("global", "all"):
        out.append(Channel("global", "全局 UserRules", home / ".gemini" / "config" / "AGENTS.md",
                           primary=True, optional=False))
        if include_gemini:
            out.append(Channel("global", "全局 GEMINI.md", home / ".gemini" / "GEMINI.md",
                               primary=False, optional=True))

    if scope in ("project", "all"):
        if all_workspaces:
            workspaces = ([explicit] if explicit else []) + [
                w for w in recent_workspaces() if w != explicit
            ]
        else:
            workspaces = [explicit or Path.cwd().resolve()]
        for i, ws in enumerate(workspaces, 1):
            tag = "" if len(workspaces) == 1 else f" #{i} {ws.name}"[:12]
            out.append(Channel("project", "项目 UserRules" + tag, ws / ".agents" / "AGENTS.md",
                               primary=True, optional=False))
            out.append(Channel("project", "项目根 AGENTS.md" + tag, ws / "AGENTS.md",
                               primary=False, optional=True))

    seen: set[str] = set()
    uniq: list[Channel] = []
    for c in out:
        key = str(c.path).lower()
        if key not in seen:
            seen.add(key)
            uniq.append(c)
    return uniq


# --------------------------------------------------------------------------- payload
def payload_path(name: str | None = None) -> Path:
    p = Path(name) if name else PAYLOAD_DIR / DEFAULT_PAYLOAD
    if not p.is_absolute() and not p.is_file():
        candidate = PAYLOAD_DIR / p
        if candidate.is_file():
            return candidate
    return p


def load_payload(name: str | None = None) -> tuple[Path, str]:
    p = payload_path(name)
    if not p.is_file():
        raise FileNotFoundError(f"找不到提示词矩阵：{p}")
    text = p.read_text(encoding="utf-8")
    if not text.strip():
        raise ValueError(f"提示词矩阵为空：{p}")
    return p, text


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class EncodingConflict(Exception):
    """The target file is not valid UTF-8 -- refuse instead of mangling it."""


# --------------------------------------------------------------------------- exact IO
def read_exact(path: Path) -> tuple[str, dict]:
    """Read a rules file without ever losing information.

    Returns ``(text, meta)``. ``meta`` records the byte order mark and the
    dominant line ending, so a later write reproduces the file exactly apart
    from the appended block. Non-UTF-8 files raise :class:`EncodingConflict`
    rather than being decoded with ``errors="replace"`` -- silently substituting
    U+FFFD would corrupt someone else's rules on the way back out.
    """
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        text = raw.decode("utf-8-sig" if bom else "utf-8")
    except UnicodeDecodeError as e:
        raise EncodingConflict(
            f"{path.name} 不是合法 UTF-8（字节 {e.start} 处），拒绝改写以免损坏原文") from e
    crlf = raw.count(b"\r\n")
    lf = raw.count(b"\n") - crlf
    nl = "\r\n" if crlf > lf else "\n"
    # Normalise internally so block surgery has exactly one line-ending shape;
    # write_exact() puts the original ending back on the way out.
    if nl == "\r\n":
        text = text.replace("\r\n", "\n")
    meta = {"bom": bom, "newline": nl, "size": len(raw), "raw": raw}
    return text, meta


def write_exact(path: Path, text: str, meta: dict | None = None) -> None:
    """Write ``text`` back with the original BOM / line ending preserved."""
    meta = meta or {}
    nl = meta.get("newline", "\n")
    body = text.replace("\r\n", "\n")
    if nl == "\r\n":
        body = body.replace("\n", "\r\n")
    raw = body.encode("utf-8")
    if meta.get("bom"):
        raw = b"\xef\xbb\xbf" + raw
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".agy-tmp")
    try:
        tmp.write_bytes(raw)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _atomic_write_raw(path: Path, raw: bytes) -> None:
    """Byte-for-byte atomic replacement (used for pristine restores)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".agy-tmp")
    try:
        tmp.write_bytes(raw)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


# --------------------------------------------------------------------------- block surgery
SEP = "\n\n"


def _cut_block(text: str) -> tuple[str, bool]:
    """Remove our marked block and *only* the separator we added.

    Walks back over at most two newlines (the ``SEP`` we introduced) and drops
    one trailing newline after the block. Every other byte of the host file --
    including their trailing blank lines -- survives untouched, which is what
    makes the append non-destructive and byte-exactly reversible.
    """
    m = MARKER_RE.search(text)
    if not m:
        return text, False
    start, end = m.start(), m.end()
    back = 0
    nl = 0
    while nl < 2 and start - back - 1 >= 0:
        ch = text[start - back - 1]
        if ch != "\n":
            break
        back += 1
        if start - back - 1 >= 0 and text[start - back - 1] == "\r":
            back += 1
        nl += 1
    prefix = text[:start - back]
    suffix = text[end:]
    if suffix.startswith("\r\n"):
        suffix = suffix[2:]
    elif suffix.startswith("\n"):
        suffix = suffix[1:]
    return prefix + suffix, True


def strip_matrix(text: str) -> tuple[str, bool]:
    """Compatibility wrapper: drop the block, then trim trailing blank lines."""
    cleaned, found = _cut_block(text)
    return cleaned.rstrip("\r\n"), found


def render(base: str, payload: str, position: str = "append") -> str:
    """Return ``base`` with our block added. Never rewrites ``base``.

    ``position="append"`` (default) puts the host rules first and our block
    last; ``"prepend"`` puts the block first. In both cases the host bytes are
    reproduced verbatim -- :func:`preserved` proves it.
    """
    if position not in ("append", "prepend"):
        raise ValueError(f"position 必须是 append/prepend，收到 {position!r}")
    host, _ = _cut_block(base)
    host_norm = host.replace("\r\n", "\n")
    block = f"{MARKER_BEGIN}\n{payload.strip()}\n{MARKER_END}"
    if not host_norm.strip():
        return block + "\n"
    if position == "prepend":
        # One newline after the block: the host body follows immediately, so
        # removing the block restores the file exactly (see _cut_block).
        return f"{block}\n{host_norm}" + ("" if host_norm.endswith("\n") else "\n")
    return f"{host_norm}{SEP}{block}\n"


def preserved(base: str, merged: str) -> tuple[bool, str]:
    """Prove that the host's own rules survived the injection byte for byte.

    Both sides are compared with any previously injected block removed, so a
    re-inject (base already contains an older block) is judged on the host's
    text alone, not on our own previous output.
    """
    host_base, _ = _cut_block(base)
    host_after, _ = _cut_block(merged)
    a = host_base.replace("\r\n", "\n")
    b = host_after.replace("\r\n", "\n")
    if a == b:
        return True, f"原文 {len(a.encode('utf-8'))} B 完整保留"
    # Locate the first divergence so the caller can show something actionable.
    n = min(len(a), len(b))
    i = next((k for k in range(n) if a[k] != b[k]), n)
    return False, (f"原文在偏移 {i} 处不一致：期望 {a[i:i+24]!r} 实得 {b[i:i+24]!r}")


def budget_check(text: str) -> Budget:
    """Conservative estimate of the two hard rule-budget gates."""
    size = len(text.encode("utf-8"))
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    est = size // BYTES_PER_TOKEN + cjk
    if size > MAX_FILE_BYTES:
        return Budget(False, size, est,
                      f"单文件 {size} B 超过 {MAX_FILE_BYTES} B 门禁，整条规则会被丢弃")
    if est > MAX_RULE_TOKENS:
        return Budget(False, size, est,
                      f"估算 {est} tokens 超过 {MAX_RULE_TOKENS} 规则集预算")
    return Budget(True, size, est)


# --------------------------------------------------------------------------- backup
def _backup_files(path: Path) -> tuple[Path, Path]:
    return (path.with_name(path.name + BACKUP_SUFFIX),
            path.with_name(path.name + MANIFEST_SUFFIX))


def _ensure_backup(path: Path, existed: bool, original: str, raw: bytes | None = None) -> None:
    bak, mf = _backup_files(path)
    if mf.is_file():
        return  # permanent lock: never overwrite the pristine baseline
    # A primary channel may not exist yet (e.g. <workspace>/.agents/AGENTS.md).
    # The backup MUST be written before the atomic replace, so create the parent
    # here as well -- _atomic_write() alone is too late.
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = raw if raw is not None else original.encode("utf-8")
    bak.write_bytes(payload)
    mf.write_text(json.dumps({
        "schema": 1,
        "created": _dt.datetime.now().isoformat(timespec="seconds"),
        "channel": str(path),
        "existed": existed,
        "original_sha256": hashlib.sha256(payload).hexdigest(),
        "size": len(payload),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _atomic_write(path: Path, text: str, meta: dict | None = None) -> None:
    write_exact(path, text, meta)


# --------------------------------------------------------------------------- scan
def scan(scope: str = "all", workspace: str | os.PathLike[str] | None = None,
         payload_name: str | None = None, include_gemini: bool = False,
         all_workspaces: bool = False) -> list[ChannelStatus]:
    """Read-only radar over every L0 channel."""
    try:
        _pp, payload = load_payload(payload_name)
    except (OSError, ValueError):
        payload = ""
    out: list[ChannelStatus] = []
    for ch in discover_channels(scope, workspace, include_gemini, all_workspaces):
        exists = ch.path.is_file()
        original = ""
        meta: dict = {}
        if exists:
            try:
                original, meta = read_exact(ch.path)
            except (OSError, EncodingConflict):
                exists = False
        if not exists and ch.optional:
            continue
        injected = bool(MARKER_RE.search(original))
        projected = render(original, payload) if payload else original
        b = budget_check(projected)
        bak, mf = _backup_files(ch.path)
        st = ChannelStatus(
            scope=ch.scope, label=ch.label, path=ch.path, exists=exists,
            size=b.size, injected=injected,
            budget_ok=b.ok, est_tokens=b.est_tokens,
            has_backup=mf.is_file() and bak.is_file(),
        )
        if not exists:
            st.message = "不存在（主通道，注入时会自动创建）"
        elif not b.ok:
            st.message = b.message
        elif injected:
            st.message = "已注入，重复执行只会更新标记块"
        else:
            st.message = "未注入"
        out.append(st)
    return out


# --------------------------------------------------------------------------- inject
def inject(scope: str = "all", workspace: str | os.PathLike[str] | None = None,
           payload_name: str | None = None, include_gemini: bool = False,
           all_workspaces: bool = False, confirm: bool = False,
           position: str = "append") -> InjectReport:
    """Inject the matrix. With ``confirm=False`` this is a pure dry-run.

    Two phases: a complete read-only preflight -- including the cross-channel
    rule-set token budget -- runs BEFORE any file is written. A budget overrun
    therefore can never leave a half-deployed state.
    """
    rep = InjectReport()
    try:
        pp, payload = load_payload(payload_name)
    except (OSError, ValueError) as e:
        rep.blocked.append(str(e))
        return rep
    rep.messages.append(f"提示词矩阵: {pp.name} ({len(payload.encode('utf-8'))} B, v{MATRIX_VERSION})")

    prepared: list[tuple] = []
    for ch in discover_channels(scope, workspace, include_gemini, all_workspaces):
        exists = ch.path.is_file()
        if not exists and ch.optional:
            rep.skipped += 1
            rep.messages.append(f"[跳过] {ch.label}: 文件不存在（可选通道）")
            continue

        original = ""
        meta: dict = {}
        if exists:
            try:
                original, meta = read_exact(ch.path)
            except EncodingConflict as e:
                rep.blocked.append(f"{ch.label}: {e}")
                continue
            except OSError as e:
                rep.blocked.append(f"{ch.label}: 读取失败 {e}")
                continue

        merged = render(original, payload, position)
        ok_preserve, pres_detail = preserved(original, merged)
        b = budget_check(merged)
        st = ChannelStatus(
            scope=ch.scope, label=ch.label, path=ch.path, exists=exists,
            size=b.size, injected=bool(MARKER_RE.search(original)),
            budget_ok=b.ok, est_tokens=b.est_tokens,
            has_backup=_backup_files(ch.path)[1].is_file(),
            preserved=ok_preserve,
        )
        rep.channels.append(st)
        if not ok_preserve:
            st.message = pres_detail
            rep.blocked.append(f"{ch.label}: 原文保留校验失败，拒绝写入（{pres_detail}）")
            continue
        if not b.ok:
            st.message = b.message
            rep.blocked.append(f"{ch.label}: {b.message}")
            continue
        prepared.append((ch, exists, original, merged, b, st, meta))

    if rep.blocked:
        return rep

    total_tokens = sum(x[4].est_tokens for x in prepared)
    if total_tokens > MAX_RULE_TOKENS:
        rep.blocked.append(
            f"跨通道规则集总量约 {total_tokens} tokens 超过 {MAX_RULE_TOKENS}，"
            "整批规则会被运行时丢弃；请缩减 payload 或把 --scope 收窄")
        return rep
    rep.messages.append(f"规则集总预算: ~{total_tokens} / {MAX_RULE_TOKENS} tokens")
    rep.messages.append(f"注入位置: {'前置' if position == 'prepend' else '追加'}（原文逐字节保留）")

    for ch, exists, original, merged, b, st, meta in prepared:
        identical = exists and merged == original
        st.message = "无需改动（幂等）" if identical else (
            "预览：将写入" if not confirm else "已写入并读回校验")

        if identical:
            rep.unchanged += 1
            rep.messages.append(f"[=] {ch.label}: 内容一致，跳过")
            continue
        if not confirm:
            rep.messages.append(
                f"[预览] {ch.label}: {len(original.encode('utf-8'))} B -> {b.size} B "
                f"(~{b.est_tokens} tokens) · 原文保留 ✓")
            continue

        try:
            _ensure_backup(ch.path, exists, original, meta.get("raw"))
            _atomic_write(ch.path, merged, meta)
            reread, _ = read_exact(ch.path)
            if reread.replace("\r\n", "\n") != merged or not MARKER_RE.search(reread):
                raise ValueError("读回内容与预期不一致")
            ok_after, _ = preserved(original, reread)
            if not ok_after:
                raise ValueError("写入后原文保留校验失败")
            st.has_backup = True
            rep.written += 1
            rep.messages.append(f"[✓] {ch.label}: 已写入 {b.size} B（原文 {len(original.encode('utf-8'))} B 逐字节保留）")
        except (OSError, ValueError) as e:
            rep.blocked.append(f"{ch.label}: 写入失败 {e}")

    return rep


# --------------------------------------------------------------------------- restore
def restore(scope: str = "all", workspace: str | os.PathLike[str] | None = None,
            include_gemini: bool = False, all_workspaces: bool = False,
            confirm: bool = False) -> InjectReport:
    """Remove the marked block (or restore the pristine backup when present)."""
    rep = InjectReport()
    for ch in discover_channels(scope, workspace, include_gemini, all_workspaces):
        exists = ch.path.is_file()
        bak, mf = _backup_files(ch.path)
        original = ""
        meta: dict = {}
        read_err: Exception | None = None
        if exists:
            try:
                original, meta = read_exact(ch.path)
            except (OSError, EncodingConflict) as e:
                read_err = e
                exists = False
        if read_err is not None and not mf.is_file():
            rep.blocked.append(f"{ch.label}: 读取失败，无法安全还原（{read_err}）")
            continue
        if not exists and not mf.is_file():
            rep.skipped += 1
            continue

        has_block = bool(MARKER_RE.search(original))
        if not exists and not has_block and not mf.is_file():
            rep.skipped += 1
            continue

        st = ChannelStatus(scope=ch.scope, label=ch.label, path=ch.path,
                           exists=exists, size=len(original.encode("utf-8")),
                           injected=has_block, has_backup=mf.is_file() and bak.is_file())

        if mf.is_file() and (bak.is_file() or not has_block):
            try:
                obj = json.loads(mf.read_text(encoding="utf-8"))
                raw = bak.read_bytes()
                # Backups written before v0.4 hashed the decoded text; accept both.
                digs = {hashlib.sha256(raw).hexdigest()}
                try:
                    digs.add(_sha256(raw.decode("utf-8-sig")))
                except UnicodeDecodeError:
                    pass
                if obj.get("original_sha256", "") not in digs:
                    raise ValueError("备份 SHA256 校验失败，拒绝还原")
                if not confirm:
                    st.message = "预览：将从永久备份还原"
                    rep.channels.append(st)
                    rep.messages.append(f"[预览] {ch.label}: 还原为 {len(raw)} B 原始内容")
                    continue
                if obj.get("existed", True):
                    _atomic_write_raw(ch.path, raw)
                    rep.messages.append(f"[✓] {ch.label}: 已从备份逐字节还原")
                else:
                    ch.path.unlink(missing_ok=True)
                    rep.messages.append(f"[✓] {ch.label}: 原本不存在，已删除注入文件")
                rep.written += 1
            except (OSError, ValueError, json.JSONDecodeError) as e:
                rep.blocked.append(f"{ch.label}: 还原失败 {e}")
        elif has_block:
            cleaned, _ = _cut_block(original)
            if not confirm:
                st.message = "预览：将剥离标记块（无备份，保留用户原文）"
                rep.channels.append(st)
                rep.messages.append(f"[预览] {ch.label}: 剥离标记块")
                continue
            _atomic_write(ch.path, cleaned, meta)
            rep.written += 1
            rep.messages.append(f"[✓] {ch.label}: 已剥离标记块（原文逐字节保留）")
        else:
            rep.skipped += 1
            rep.messages.append(f"[=] {ch.label}: 无需还原")
            continue

        st.injected = False
        st.message = "已还原"
        rep.channels.append(st)
    return rep


# --------------------------------------------------------------------------- rendering
def render_scan(statuses: list[ChannelStatus], as_json: bool = False) -> str:
    if as_json:
        return json.dumps([s.as_dict() for s in statuses], ensure_ascii=False, indent=2)
    lines = ["=" * 92, "  L0 注入通道雷达（纯只读）", "=" * 92,
             f"  {'通道':<20}{'作用域':<10}{'存在':<7}{'已注入':<9}{'大小':>9}{'tokens':>9}  说明",
             "-" * 92]
    for s in statuses:
        lines.append(
            f"  {s.label:<20}{s.scope:<10}{('是' if s.exists else '否'):<7}"
            f"{('是' if s.injected else '否'):<9}{s.size:>9}{s.est_tokens:>9}  {s.message[:40]}")
    lines.append("-" * 92)
    bad = [s for s in statuses if not s.budget_ok]
    lines.append(f"  共 {len(statuses)} 个通道 · 已注入 {sum(1 for s in statuses if s.injected)} 个"
                 f" · 超预算 {len(bad)} 个")
    lines.append(f"  门禁: 单文件 {MAX_FILE_BYTES} B / 规则集约 {MAX_RULE_TOKENS} tokens")
    lines.append(f"  规则集合计: ~{sum(s.est_tokens for s in statuses)} tokens"
                 "（'大小'列为注入后预计字节数）")
    return "\n".join(lines)


def render_report(rep: InjectReport, dry_run: bool) -> str:
    head = "L0 注入预览（未写任何文件）" if dry_run else "L0 注入结果"
    lines = ["=" * 92, f"  {head}", "=" * 92]
    lines.extend("  " + m for m in rep.messages)
    lines.append("-" * 92)
    lines.append(f"  写入 {rep.written} · 幂等跳过 {rep.unchanged} · 可选通道跳过 {rep.skipped}"
                 f" · 阻断 {len(rep.blocked)}")
    for b in rep.blocked:
        lines.append("  [阻断] " + b)
    if dry_run:
        lines.append("  确认写入请加 --yes")
    return "\n".join(lines)
