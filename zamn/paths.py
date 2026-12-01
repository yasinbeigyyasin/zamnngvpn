"""Filesystem locations for the app (works both from source and frozen exe)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from zamn import APP_ID


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_dir() -> Path:
    """Bundled read-only resources (static UI, bundled profile)."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    """Writable per-user data directory."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        path = Path(base) / APP_ID
    else:
        path = Path.home() / ".local" / "share" / "zamnvpn"
    path.mkdir(parents=True, exist_ok=True)
    return path


def core_dir() -> Path:
    path = data_dir() / "core"
    path.mkdir(parents=True, exist_ok=True)
    return path


def logs_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def settings_path() -> Path:
    return data_dir() / "settings.json"


def warp_account_path() -> Path:
    return data_dir() / "warp_account.json"


def profile_cache_path() -> Path:
    return data_dir() / "profile_cache.txt"


def generated_config_path() -> Path:
    return data_dir() / "singbox-config.json"


def core_binary_name() -> str:
    return "sing-box.exe" if os.name == "nt" else "sing-box"
