# -*- coding: utf-8 -*-
"""Installation discovery and environment configuration.

Design rule: no absolute paths are baked into the source. Every location is
derived from environment variables or well-known relative install layouts,
and can always be overridden with ``--exe`` / ``AGY_LANGUAGE_SERVER``.
"""
from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from pathlib import Path

# --------------------------------------------------------------------------- paths
PROJECT_ROOT = Path(__file__).resolve().parent.parent
RECIPES_DIR = PROJECT_ROOT / "recipes"
BACKUP_DIRNAME = ".agybak"
ENV_EXE = "AGY_LANGUAGE_SERVER"

# Names of the Go backend that actually embeds the system prompts.
BACKEND_NAMES = (
    "language_server.exe",
    "language_server_windows_x64.exe",
    "language_server",
    "language_server_macos_arm",
    "agy.exe",
    "agy",
)


def _rel(p: str) -> Path | None:
    """Expand a path that may contain environment variables."""
    try:
        return Path(os.path.expandvars(p)).expanduser()
    except (ValueError, RuntimeError):
        return None


def candidate_paths() -> list[Path]:
    """Return plausible backend locations, most likely first."""
    out: list[Path] = []
    explicit = os.environ.get(ENV_EXE)
    if explicit:
        out.append(Path(explicit).expanduser())

    home = Path.home()
    system = platform.system()

    if system == "Windows":
        bases = [
            _rel(r"%LOCALAPPDATA%\Programs\antigravity"),
            _rel(r"%LOCALAPPDATA%\Programs\Antigravity IDE") / "_",
            _rel(r"%PROGRAMFILES%\Antigravity"),
            _rel(r"%PROGRAMFILES(X86)%\Antigravity"),
        ]
        subdirs = [
            Path("resources") / "bin",
            Path("resources") / "app" / "extensions" / "antigravity" / "bin",
            Path("resources") / "app" / "bin",
            Path("bin"),
        ]
        for base in bases:
            if base is None:
                continue
            for sub in subdirs:
                for name in BACKEND_NAMES:
                    out.append(base / sub / name)
        out.append(home / ".gemini" / "bin" / "agy.exe")
    elif system == "Darwin":
        base = Path("/Applications/Antigravity.app/Contents/Resources")
        for sub in (Path("bin"), Path("app") / "bin", Path("app") / "extensions" / "antigravity" / "bin"):
            for name in BACKEND_NAMES:
                out.append(base / sub / name)
        out.append(home / ".gemini" / "bin" / "agy")
        out.append(home / ".local" / "bin" / "agy")
    else:
        for base in (Path("/opt/antigravity"), Path("/usr/share/antigravity"), Path("/usr/lib/antigravity")):
            for sub in (Path("resources") / "bin", Path("bin")):
                for name in BACKEND_NAMES:
                    out.append(base / sub / name)
        out.append(home / ".gemini" / "bin" / "agy")
        out.append(home / ".local" / "bin" / "agy")

    for item in os.environ.get("PATH", "").split(os.pathsep):
        if item:
            out.append(Path(item) / ("agy.exe" if system == "Windows" else "agy"))

    seen: set[str] = set()
    unique: list[Path] = []
    for p in out:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


MIN_BACKEND_BYTES = 10_000_000


def discover_exe(explicit: str | os.PathLike[str] | None = None) -> Path | None:
    """Resolve the backend binary. ``explicit`` always wins."""
    if explicit:
        p = Path(explicit).expanduser()
        return p if p.is_file() else None
    for p in candidate_paths():
        try:
            if p.is_file() and p.stat().st_size > MIN_BACKEND_BYTES:
                return p.resolve()
        except OSError:
            continue
    return None


def discovery_report() -> list[tuple[Path, int]]:
    """Every candidate that exists and is big enough, in resolution order.

    Used by the UI to show *why* a path was picked, and to warn when the hit
    came from ``PATH`` rather than a real Antigravity install directory.
    """
    out: list[tuple[Path, int]] = []
    for p in candidate_paths():
        try:
            if p.is_file():
                size = p.stat().st_size
                if size > MIN_BACKEND_BYTES:
                    out.append((p.resolve(), size))
        except OSError:
            continue
    return out


def is_install_dir(p: Path) -> bool:
    """True when ``p`` sits inside an Antigravity install tree.

    A stray ``agy.exe`` on ``PATH`` is a *different* product (the standalone
    CLI). Patching it silently would apply a partial rule set, so the caller
    is expected to surface a warning instead of treating it as a normal hit.
    """
    low = str(p).lower().replace("/", "\\")
    markers = ("\\programs\\antigravity\\", "\\programs\\antigravity ide\\",
               "\\antigravity\\resources\\", "/applications/antigravity.app/")
    return any(m in low for m in markers)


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

    for host in (exe.parent.parent.parent / "Antigravity.exe",
                 exe.parent.parent / "Antigravity.exe"):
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
