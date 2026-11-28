# -*- coding: utf-8 -*-
"""agy-prompt-patcher: two-layer prompt patcher for Antigravity.

L0 (content) lives in :mod:`agypatch.inject` and writes plaintext UserRules.
L3 (binary) lives in :mod:`agypatch.engine` and applies equal-length rewrites
to the embedded Go prompts. Both write paths require an explicit confirmation
flag; importing this package never touches any file.
"""
from __future__ import annotations

__version__ = "0.4.1"
__all__ = ["__version__"]
