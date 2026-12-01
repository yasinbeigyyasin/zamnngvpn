"""Filesystem locations for bundled resources and persistent user data."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import APP_NAME


def bundle_root() -> Path:
    """Directory that holds bundled resources (ui/, assets/, core/).

    Inside a PyInstaller onefile build this is the temporary extraction
    directory; in a source checkout it is the repository root.
    """
    if hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.parent


def resource(*parts: str) -> Path:
    return bundle_root().joinpath(*parts)


def data_dir() -> Path:
    """Persistent per-user data directory (settings, identity, core, logs)."""
    override = os.environ.get("ZAMNNGVPN_DATA_DIR")
    if override:
        path = Path(override)
    elif sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        path = Path(base) / APP_NAME if base else Path.home() / "AppData" / "Local" / APP_NAME
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        base = os.environ.get("XDG_DATA_HOME")
        path = (Path(base) if base else Path.home() / ".local" / "share") / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def run_dir() -> Path:
    path = data_dir() / "run"
    path.mkdir(parents=True, exist_ok=True)
    return path


def core_dir() -> Path:
    path = data_dir() / "core"
    path.mkdir(parents=True, exist_ok=True)
    return path


def core_binary_name() -> str:
    return "sing-box.exe" if sys.platform == "win32" else "sing-box"
