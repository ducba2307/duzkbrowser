"""Test package bootstrap: exposes repo root and src/* subpackages on sys.path."""

from __future__ import annotations

from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parent.parent
for _p in (
    _REPO_ROOT,
    _REPO_ROOT / "src" / "core",
    _REPO_ROOT / "src" / "automation",
    _REPO_ROOT / "src" / "server",
    _REPO_ROOT / "src" / "ui",
):
    _s = str(_p)
    if _s not in sys.path:
        sys.path.insert(0, _s)
