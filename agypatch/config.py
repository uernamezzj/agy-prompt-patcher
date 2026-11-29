# -*- coding: utf-8 -*-
"""Installation discovery and environment configuration.

Design rule: no absolute paths are baked into the source. Every location is
derived from environment variables or well-known relative install layouts,
and can always be overridden with ``--exe`` / ``AGY_LANGUAGE_SERVER``.
"""
from __future__ import annotations

import ctypes
import json
import os
import platform
import re
import subprocess
import sys
from collections import deque
from pathlib import Path

# --------------------------------------------------------------------------- paths
PROJECT_ROOT = Path(__file__).resolve().parent.parent
RECIPES_DIR = PROJECT_ROOT / "recipes"
BACKUP_DIRNAME = ".agybak"
ENV_EXE = "AGY_LANGUAGE_SERVER"
ENV_SKIP_DRIVE_SCAN = "AGY_SKIP_DRIVE_SCAN"

# Names of the Go backend that actually embeds the system prompts.
BACKEND_NAMES = (
    "language_server.exe",
    "language_server_windows_x64.exe",
    "language_server_windows_arm64.exe",
    "language_server",
    "language_server_macos_arm",
    "agy.exe",
    "agy",
)

# Backends worth hunting across all drives/folders on Windows. Standalone
# ``agy.exe`` is excluded here so a CLI binary on PATH never beats or poses
# as a full Antigravity installation during whole-disk search.
WINDOWS_INSTALL_BACKENDS = (
    "language_server.exe",
    "language_server_windows_x64.exe",
    "language_server_windows_arm64.exe",
)

# Directories skipped during whole-drive fallback crawl (OS component stores,
# recycle bins, VCS/package caches). Custom install folders on any drive are
# still walked completely.
_SKIP_SCAN_DIRS = frozenset({
    "$recycle.bin",
    "system volume information",
    "$winreagent",
    "$sysreset",
    "recovery",
    "config.msi",
    "winsxs",
    "servicing",
    "driverstore",
    "assembly",
    "installer",
    "$patchcache$",
    "softwaredistribution",
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    ".pnpm-store",
    "npm-cache",
    "_cacache",
    ".npm",
    ".cache",
    ".gradle",
    ".m2",
    ".cargo",
    ".rustup",
    "site-packages",
    "code cache",
    "gpucache",
    "dawncache",
    "grshadercache",
    "shadercache",
    "indexeddb",
    "service worker",
    "cachestorage",
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
    ".mypy_cache",
    BACKUP_DIRNAME,
})

_BACKEND_SUBDIRS = (
    Path("resources") / "bin",
    Path("resources") / "app" / "extensions" / "antigravity" / "bin",
    Path("resources") / "app" / "bin",
    Path("bin"),
    Path("."),
)

_WIN_EXE_RE = re.compile(r'([A-Za-z]:\\[^"\r\n*?<>|]+?\.exe)', re.IGNORECASE)
_WIN_DIR_RE = re.compile(r'^"?([A-Za-z]:\\[^"\r\n*?<>|]+)"?$')


def _rel(p: str) -> Path | None:
    """Expand a path that may contain environment variables."""
    try:
        return Path(os.path.expandvars(p)).expanduser()
    except (ValueError, RuntimeError):
        return None


def _dedup_paths(paths: list[Path]) -> list[Path]:
    seen: set[str] = set()
    unique: list[Path] = []
    for p in paths:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def _extract_install_bases(raw: str) -> list[Path]:
    """Derive Antigravity root directories from a registry command/icon/path string."""
    text = (raw or "").strip()
    if not text:
        return []
    out: list[Path] = []
    # Strip trailing icon index such as ",0" before parsing plain dir strings.
    cleaned = re.sub(r",\s*-?\d+\s*$", "", text).strip().strip('"')
    for m in _WIN_EXE_RE.finditer(text):
        exe_p = Path(m.group(1))
        name_low = exe_p.name.lower()
        parent = exe_p.parent
        out.append(parent)
        # If the binary sits under resources/bin or _/, also probe its ancestors.
        if parent.name in ("_", "bin"):
            out.append(parent.parent)
        if parent.name.lower() == "bin" and parent.parent.name.lower() == "resources":
            out.append(parent.parent.parent)
        if name_low.startswith("language_server"):
            out.append(parent)
    m_dir = _WIN_DIR_RE.match(cleaned)
    if m_dir and not cleaned.lower().endswith(".exe"):
        out.append(Path(m_dir.group(1)))
    return out


def _expand_bases_to_candidates(bases: list[Path]) -> list[Path]:
    """Expand install root dirs (and optional '_' subdirs) into backend file paths."""
    expanded: list[Path] = []
    for base in _dedup_paths(bases):
        for root in (base, base / "_"):
            for sub in _BACKEND_SUBDIRS:
                for name in BACKEND_NAMES:
                    expanded.append(root / sub / name)
    return expanded


def _running_install_candidates() -> tuple[list[Path], list[Path]]:
    """Return ``(direct_backend_exes, install_bases)`` from live Windows processes."""
    if platform.system() != "Windows":
        return [], []
    direct: list[Path] = []
    bases: list[Path] = []
    try:
        from ctypes import wintypes

        TH32CS_SNAPPROCESS = 0x00000002
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        INVALID_HANDLE = wintypes.HANDLE(-1).value

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        k32.Process32FirstW.restype = wintypes.BOOL
        k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        k32.Process32NextW.restype = wintypes.BOOL
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
        ]
        k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap == INVALID_HANDLE:
            return [], []
        try:
            pe = PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            ok = k32.Process32FirstW(snap, ctypes.byref(pe))
            while ok:
                exe_name = pe.szExeFile.lower()
                if exe_name.startswith("language_server") or "antigravity" in exe_name or exe_name == "agy.exe":
                    hproc = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pe.th32ProcessID)
                    if hproc:
                        try:
                            buf = ctypes.create_unicode_buffer(1024)
                            sz = wintypes.DWORD(len(buf))
                            if k32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(sz)):
                                img = Path(buf.value)
                                if exe_name in WINDOWS_INSTALL_BACKENDS:
                                    direct.append(img)
                                elif "antigravity" in exe_name:
                                    bases.extend(_extract_install_bases(str(img)))
                        finally:
                            k32.CloseHandle(hproc)
                ok = k32.Process32NextW(snap, ctypes.byref(pe))
        finally:
            k32.CloseHandle(snap)
    except Exception:
        return [], []
    return _dedup_paths(direct), _dedup_paths(bases)


def _registry_install_bases() -> list[Path]:
    """Query Windows Registry uninstall/protocol/App Paths for Antigravity dirs."""
    if platform.system() != "Windows":
        return []
    try:
        import winreg
    except ImportError:
        return []

    bases: list[Path] = []
    wow_flags = [0]
    if hasattr(winreg, "KEY_WOW64_64KEY"):
        wow_flags.append(winreg.KEY_WOW64_64KEY)
    if hasattr(winreg, "KEY_WOW64_32KEY"):
        wow_flags.append(winreg.KEY_WOW64_32KEY)

    def _read_str(key, name: str) -> str:
        try:
            val, _ = winreg.QueryValueEx(key, name)
            return val if isinstance(val, str) else ""
        except OSError:
            return ""

    hives = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)

    # 1. Add/Remove Programs Uninstall entries
    uninstall_sub = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in hives:
        for flag in wow_flags:
            try:
                root = winreg.OpenKey(hive, uninstall_sub, 0, winreg.KEY_READ | flag)
            except OSError:
                continue
            try:
                i = 0
                while True:
                    try:
                        subname = winreg.EnumKey(root, i)
                    except OSError:
                        break
                    i += 1
                    try:
                        sk = winreg.OpenKey(root, subname, 0, winreg.KEY_READ | flag)
                    except OSError:
                        continue
                    try:
                        vals = {
                            k: _read_str(sk, k)
                            for k in ("DisplayName", "Publisher", "InstallLocation",
                                      "DisplayIcon", "UninstallString", "QuietUninstallString")
                        }
                        joined = " ".join(vals.values()).lower() + " " + subname.lower()
                        if "antigravity" in joined:
                            for k in ("InstallLocation", "DisplayIcon",
                                      "UninstallString", "QuietUninstallString"):
                                bases.extend(_extract_install_bases(vals[k]))
                    finally:
                        winreg.CloseKey(sk)
            finally:
                winreg.CloseKey(root)

    # 2. Protocol handlers and App Paths
    direct_keys = (
        (winreg.HKEY_CURRENT_USER, r"Software\Classes\antigravity\shell\open\command"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Classes\antigravity\shell\open\command"),
        (winreg.HKEY_CURRENT_USER, r"Software\Classes\Applications\Antigravity.exe\shell\open\command"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Classes\Applications\Antigravity.exe\shell\open\command"),
        (winreg.HKEY_CURRENT_USER, r"Software\Classes\Applications\Antigravity IDE.exe\shell\open\command"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Classes\Applications\Antigravity IDE.exe\shell\open\command"),
    )
    for hive, sub in direct_keys:
        for flag in wow_flags:
            try:
                with winreg.OpenKey(hive, sub, 0, winreg.KEY_READ | flag) as sk:
                    bases.extend(_extract_install_bases(_read_str(sk, "")))
            except OSError:
                continue

    for app_name in ("Antigravity.exe", "Antigravity IDE.exe"):
        sub = rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{app_name}"
        for hive in hives:
            for flag in wow_flags:
                try:
                    with winreg.OpenKey(hive, sub, 0, winreg.KEY_READ | flag) as sk:
                        bases.extend(_extract_install_bases(_read_str(sk, "")))
                        bases.extend(_extract_install_bases(_read_str(sk, "Path")))
                except OSError:
                    continue

    return _dedup_paths(bases)


def _shortcut_install_bases() -> list[Path]:
    """Inspect Windows Start Menu / Desktop Antigravity *.lnk shortcuts without COM."""
    if platform.system() != "Windows":
        return []
    roots = [
        _rel(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"),
        _rel(r"%PROGRAMDATA%\Microsoft\Windows\Start Menu\Programs"),
        _rel(r"%USERPROFILE%\Desktop"),
        _rel(r"%PUBLIC%\Desktop"),
    ]
    bases: list[Path] = []
    exe_re_ascii = re.compile(rb'([A-Za-z]:\\[^"\x00-\x1f*?<>|]+?\.exe)', re.IGNORECASE)
    for root in roots:
        if root is None or not root.is_dir():
            continue
        try:
            for lnk in root.rglob("*.lnk"):
                if "antigravity" not in lnk.name.lower():
                    continue
                try:
                    raw = lnk.read_bytes()
                except OSError:
                    continue
                for m in exe_re_ascii.finditer(raw):
                    s = m.group(1).decode("mbcs", errors="ignore")
                    if "antigravity" in s.lower() or "language_server" in s.lower():
                        bases.extend(_extract_install_bases(s))
                for m in _WIN_EXE_RE.finditer(raw.decode("utf-16-le", errors="ignore")):
                    s = m.group(1)
                    if "antigravity" in s.lower() or "language_server" in s.lower():
                        bases.extend(_extract_install_bases(s))
        except OSError:
            continue
    return _dedup_paths(bases)


def _standard_windows_bases() -> list[Path]:
    bases = [
        _rel(r"%LOCALAPPDATA%\Programs\antigravity"),
        _rel(r"%LOCALAPPDATA%\Programs\Antigravity IDE"),
        _rel(r"%PROGRAMFILES%\Antigravity"),
        _rel(r"%PROGRAMFILES%\Antigravity IDE"),
        _rel(r"%PROGRAMFILES(X86)%\Antigravity"),
        _rel(r"%PROGRAMFILES(X86)%\Antigravity IDE"),
        _rel(r"%LOCALAPPDATA%\antigravity"),
        _rel(r"%LOCALAPPDATA%\Antigravity IDE"),
    ]
    return [b for b in bases if b is not None]


def _windows_drives() -> list[Path]:
    """Enumerate all mounted fixed/ramdisk/removable Windows drives (C:\\, D:\\, ...)."""
    if platform.system() != "Windows":
        return []
    fixed: list[Path] = []
    removable: list[Path] = []
    try:
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        buf_len = k32.GetLogicalDriveStringsW(0, None)
        if not buf_len:
            return []
        buf = ctypes.create_unicode_buffer(buf_len + 1)
        k32.GetLogicalDriveStringsW(buf_len + 1, buf)
        full = ctypes.wstring_at(buf, buf_len)
        DRIVE_REMOVABLE = 2
        DRIVE_FIXED = 3
        DRIVE_RAMDISK = 6
        for part in full.split("\x00"):
            if not part:
                continue
            dtype = k32.GetDriveTypeW(part)
            if dtype in (DRIVE_FIXED, DRIVE_RAMDISK):
                fixed.append(Path(part))
            elif dtype == DRIVE_REMOVABLE:
                removable.append(Path(part))
    except Exception:
        for letter in "CDEFGHIJKLMNOPQRSTUVWXYZAB":
            p = Path(f"{letter}:\\")
            if p.exists():
                fixed.append(p)
    return fixed + removable


def _is_reparse_point(entry: os.DirEntry[str]) -> bool:
    """Avoid NTFS junctions/symlinks during full-drive walks to prevent loops."""
    try:
        if entry.is_symlink():
            return True
        is_junc = getattr(entry, "is_junction", None)
        if callable(is_junc):
            return bool(is_junc())
        st = entry.stat(follow_symlinks=False)
        attrs = getattr(st, "st_file_attributes", 0)
        return bool(attrs & 0x0400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except OSError:
        return True


def _probe_host_dir(base: Path) -> list[Path]:
    """Quickly check standard relative subdirs once an Antigravity host exe is seen."""
    found: list[Path] = []
    for cand in _expand_bases_to_candidates([base]):
        if cand.name.lower() not in WINDOWS_INSTALL_BACKENDS:
            continue
        try:
            if cand.is_file() and cand.stat().st_size > MIN_BACKEND_BYTES:
                found.append(cand.resolve())
        except OSError:
            continue
    return found


def _scan_all_drives(
    roots: list[Path] | None = None,
    *,
    early_stop: bool = False,
) -> list[Path]:
    """Breadth-first walk across all mounted drives/folders for ``language_server*.exe``.

    Using BFS across every drive simultaneously prevents a huge cache tree on
    ``C:\\`` from starving apps installed on ``D:\\`` / ``E:\\``. When a host
    executable (``Antigravity*.exe``) is encountered, its subdirs are probed in
    O(1); with ``early_stop=True`` the scan returns immediately on the first
    confirmed install-tree hit.
    """
    drive_roots = roots if roots is not None else _windows_drives()
    targets = set(WINDOWS_INSTALL_BACKENDS)
    host_names = {"antigravity.exe", "antigravity ide.exe"}
    win_root = os.environ.get("SystemRoot", "").lower() if roots is None else ""
    hits: list[Path] = []
    queue: deque[Path] = deque(drive_roots)
    while queue:
        cur = queue.popleft()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    name_low = entry.name.lower()
                    if name_low in targets:
                        try:
                            if entry.is_file(follow_symlinks=False):
                                p = Path(entry.path)
                                if p.stat().st_size > MIN_BACKEND_BYTES:
                                    res = p.resolve()
                                    hits.append(res)
                                    if early_stop and is_install_dir(res):
                                        return _dedup_paths(hits)
                        except OSError:
                            continue
                    elif name_low in host_names:
                        try:
                            if entry.is_file(follow_symlinks=False):
                                quick_hits = _probe_host_dir(cur)
                                if quick_hits:
                                    hits.extend(quick_hits)
                                    if early_stop and any(is_install_dir(h) for h in quick_hits):
                                        return _dedup_paths(hits)
                        except OSError:
                            continue
                    elif name_low not in _SKIP_SCAN_DIRS:
                        if win_root and entry.path.lower() == win_root:
                            continue
                        try:
                            if entry.is_dir(follow_symlinks=False) and not _is_reparse_point(entry):
                                queue.append(Path(entry.path))
                        except OSError:
                            continue
        except OSError:
            continue

    hits = _dedup_paths([p.resolve() for p in hits])
    # Rank real Antigravity install trees ahead of stray copies, then shallowest.
    hits.sort(key=lambda p: (0 if is_install_dir(p) else 1, len(p.parts), str(p).lower()))
    return hits


def _tier1_candidates() -> tuple[list[Path], list[Path]]:
    """Return ``(install_candidates, cli_fallback_candidates)`` without disk crawl."""
    install: list[Path] = []
    explicit = os.environ.get(ENV_EXE)
    if explicit:
        install.append(Path(explicit).expanduser())

    home = Path.home()
    system = platform.system()

    if system == "Windows":
        direct_procs, proc_bases = _running_install_candidates()
        install.extend(direct_procs)
        bases = (
            proc_bases
            + _registry_install_bases()
            + _shortcut_install_bases()
            + _standard_windows_bases()
        )
        install.extend(_expand_bases_to_candidates(bases))
        cli_fallback = [home / ".gemini" / "bin" / "agy.exe"]
    elif system == "Darwin":
        base = Path("/Applications/Antigravity.app/Contents/Resources")
        for sub in (Path("bin"), Path("app") / "bin", Path("app") / "extensions" / "antigravity" / "bin"):
            for name in BACKEND_NAMES:
                install.append(base / sub / name)
        cli_fallback = [
            home / ".gemini" / "bin" / "agy",
            home / ".local" / "bin" / "agy",
        ]
    else:
        for base in (Path("/opt/antigravity"), Path("/usr/share/antigravity"), Path("/usr/lib/antigravity")):
            for sub in (Path("resources") / "bin", Path("bin")):
                for name in BACKEND_NAMES:
                    install.append(base / sub / name)
        cli_fallback = [
            home / ".gemini" / "bin" / "agy",
            home / ".local" / "bin" / "agy",
        ]

    for item in os.environ.get("PATH", "").split(os.pathsep):
        if item:
            cli_fallback.append(Path(item) / ("agy.exe" if system == "Windows" else "agy"))

    return _dedup_paths(install), _dedup_paths(cli_fallback)


def candidate_paths(*, include_all_drives: bool = False) -> list[Path]:
    """Return plausible backend locations, most likely first."""
    install, cli_fallback = _tier1_candidates()
    if include_all_drives:
        install = _dedup_paths(install + _scan_all_drives())
    return _dedup_paths(install + cli_fallback)


MIN_BACKEND_BYTES = 10_000_000


def _first_existing(paths: list[Path], *, require_install_dir: bool = False) -> Path | None:
    for p in paths:
        try:
            if p.is_file() and p.stat().st_size > MIN_BACKEND_BYTES:
                resolved = p.resolve()
                if require_install_dir and not is_install_dir(resolved):
                    continue
                return resolved
        except OSError:
            continue
    return None


def discover_exe(
    explicit: str | os.PathLike[str] | None = None,
    *,
    search_all_drives: bool | None = None,
) -> Path | None:
    """Resolve the backend binary. ``explicit`` always wins.

    Resolution order:
    1. Explicit ``--exe`` / ``AGY_LANGUAGE_SERVER``
    2. Tier-1 fast probes (live processes, Windows Registry, shortcuts, std dirs)
    3. Whole-system scan across all mounted drives & folders when Tier-1 misses
    4. Standalone CLI fallback (``~/.gemini/bin`` and ``PATH``)
    """
    if explicit:
        p = Path(explicit).expanduser()
        return p if p.is_file() else None

    env_explicit = os.environ.get(ENV_EXE)
    if env_explicit:
        hit = _first_existing([Path(env_explicit).expanduser()])
        if hit is not None:
            return hit

    install, cli_fallback = _tier1_candidates()
    hit = _first_existing(install, require_install_dir=True)
    if hit is not None:
        return hit

    # Direct process/registry language_server*.exe still beats a whole-disk crawl,
    # while standalone agy.exe waits until after all-drive discovery.
    ls_candidates = [p for p in install if p.name.lower().startswith("language_server")]
    non_strict = _first_existing(ls_candidates, require_install_dir=False)
    if non_strict is not None:
        return non_strict

    do_scan = (os.environ.get(ENV_SKIP_DRIVE_SCAN) != "1"
               if search_all_drives is None else search_all_drives)
    if do_scan:
        drive_hits = _scan_all_drives(early_stop=True)
        hit = _first_existing(drive_hits, require_install_dir=True)
        if hit is not None:
            return hit
        if drive_hits:
            return drive_hits[0]

    return _first_existing(install + cli_fallback, require_install_dir=False)


def discovery_report(*, search_all_drives: bool | None = None) -> list[tuple[Path, int]]:
    """Every candidate that exists and is big enough, in resolution order.

    Used by the UI to show *why* a path was picked, and to warn when the hit
    came from ``PATH`` rather than a real Antigravity install directory.
    """
    install, cli_fallback = _tier1_candidates()
    has_install = _first_existing(install, require_install_dir=True) is not None
    do_scan = (
        (not has_install and os.environ.get(ENV_SKIP_DRIVE_SCAN) != "1")
        if search_all_drives is None else search_all_drives
    )
    ordered = install + (_scan_all_drives() if do_scan else []) + cli_fallback
    out: list[tuple[Path, int]] = []
    seen: set[str] = set()
    for p in ordered:
        try:
            if p.is_file():
                size = p.stat().st_size
                if size > MIN_BACKEND_BYTES:
                    resolved = p.resolve()
                    key = str(resolved).lower()
                    if key not in seen:
                        seen.add(key)
                        out.append((resolved, size))
        except OSError:
            continue
    return out


def is_install_dir(p: Path) -> bool:
    """True when ``p`` sits inside an Antigravity install tree.

    A stray ``agy.exe`` on ``PATH`` is a *different* product (the standalone
    CLI). Patching it silently would apply a partial rule set, so the caller
    is expected to surface a warning instead of treating it as a normal hit.
    Custom installation folders on any drive are recognized via neighbouring
    host executables / ``product.json`` as well as well-known path markers.
    """
    low = str(p).lower().replace("/", "\\")
    markers = ("\\programs\\antigravity\\", "\\programs\\antigravity ide\\",
               "\\antigravity\\resources\\", "/applications/antigravity.app/")
    if any(m in low for m in markers):
        return True

    if p.name.lower() in ("agy.exe", "agy") and "antigravity" not in low:
        return False
    checks = (
        p.parent.parent / "app" / "product.json",
        p.parent.parent / "product.json",
        p.parent.parent / "Antigravity.exe",
        p.parent.parent / "Antigravity IDE.exe",
        p.parent.parent.parent / "Antigravity.exe",
        p.parent.parent.parent / "Antigravity IDE.exe",
        p.parent.parent.parent.parent / "app" / "product.json",
        p.parent.parent.parent.parent / "Antigravity.exe",
        p.parent.parent.parent.parent / "Antigravity IDE.exe",
    )
    return any(c.is_file() for c in checks)


def _pe_file_version(path: Path) -> str | None:
    """Read VS_FIXEDFILEINFO from a Windows PE using only ctypes (no pywin32)."""
    if platform.system() != "Windows":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class VS_FIXEDFILEINFO(ctypes.Structure):
            _fields_ = [
                ("dwSignature", wintypes.DWORD), ("dwStrucVersion", wintypes.DWORD),
                ("dwFileVersionMS", wintypes.DWORD), ("dwFileVersionLS", wintypes.DWORD),
                ("dwProductVersionMS", wintypes.DWORD), ("dwProductVersionLS", wintypes.DWORD),
                ("dwFileFlagsMask", wintypes.DWORD), ("dwFileFlags", wintypes.DWORD),
                ("dwFileOS", wintypes.DWORD), ("dwFileType", wintypes.DWORD),
                ("dwFileSubtype", wintypes.DWORD), ("dwFileDateMS", wintypes.DWORD),
                ("dwFileDateLS", wintypes.DWORD),
            ]

        ver = ctypes.windll.version  # type: ignore[attr-defined]
        ver.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        ver.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        ver.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                           wintypes.DWORD, ctypes.c_void_p]
        ver.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR,
                                       ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.POINTER(wintypes.UINT)]

        dummy = wintypes.DWORD()
        size = ver.GetFileVersionInfoSizeW(str(path), ctypes.byref(dummy))
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(str(path), 0, size, buf):
            return None
        ptr, length = ctypes.c_void_p(), wintypes.UINT(0)
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return None
        info = ctypes.cast(ptr, ctypes.POINTER(VS_FIXEDFILEINFO)).contents
        ms, ls = info.dwProductVersionMS, info.dwProductVersionLS
        return f"{ms >> 16 & 0xffff}.{ms & 0xffff}.{ls >> 16 & 0xffff}"
    except Exception:
        return None


def product_version(exe: Path) -> str:
    """Best-effort product version: product.json, then the host PE's version resource."""
    candidates = [
        exe.parent.parent / "app" / "product.json",
        exe.parent.parent.parent.parent / "app" / "product.json",
        exe.parent.parent / "product.json",
        exe.parent / "product.json",
        exe.parent.parent.parent / "product.json",
    ]
    for p in candidates:
        try:
            if p.is_file():
                obj = json.loads(p.read_text(encoding="utf-8"))
                for key in ("version", "antigravityVersion", "productVersion"):
                    if isinstance(obj.get(key), str):
                        return obj[key]
        except (OSError, ValueError):
            continue

    for host in (
        exe.parent.parent.parent / "Antigravity.exe",
        exe.parent.parent / "Antigravity.exe",
        exe.parent.parent.parent / "Antigravity IDE.exe",
        exe.parent.parent / "Antigravity IDE.exe",
        exe.parent.parent.parent.parent / "Antigravity.exe",
        exe.parent.parent.parent.parent / "Antigravity IDE.exe",
    ):
        if host.is_file():
            v = _pe_file_version(host)
            if v:
                return v
    return "unknown"


# --------------------------------------------------------------------------- process guard
def running_processes(exe: Path) -> list[str]:
    """Return names of processes that may hold a lock on the backend.

    A copy or a backup (``*.bin`` in ``.agybak``) can never be locked by the
    running app, so only real backend file names are worth a process scan --
    otherwise an audit of a factory snapshot reports a false blocker.
    """
    stem = exe.name.lower()
    if not any(stem.startswith(n) for n in BACKEND_NAMES):
        return []
    names = ("language_server", "antigravity", "agy")
    found: list[str] = []
    try:
        if platform.system() == "Windows":
            raw = subprocess.run(
                ["tasklist", "/fo", "csv", "/nh"],
                capture_output=True, timeout=10, check=False,
            ).stdout
            text = raw.decode("utf-8", "ignore") + raw.decode("gbk", "ignore")
            for line in text.splitlines():
                low = line.lower()
                if any(n in low for n in names):
                    found.append(line.split(",")[0].strip('"'))
        else:
            raw = subprocess.run(
                ["ps", "-eo", "comm"], capture_output=True, timeout=10, check=False
            ).stdout.decode("utf-8", "ignore")
            for line in raw.splitlines():
                low = line.strip().lower()
                if any(n in low for n in names):
                    found.append(line.strip())
    except (OSError, subprocess.SubprocessError):
        return []
    return sorted(set(found))


def utf8_stdout() -> None:
    """Keep Chinese output readable on Windows consoles."""
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    if platform.system() == "Windows":
        try:
            os.system("chcp 65001 >nul 2>&1")
        except OSError:
            pass
