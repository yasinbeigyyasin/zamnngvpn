"""Windows integration: system proxy, autostart, admin check, IP trace."""

from __future__ import annotations

import logging
import os
import sys
import threading
from typing import Any

import requests

log = logging.getLogger("zamn.system")

TRACE_URL = "http://www.cloudflare.com/cdn-cgi/trace"
_PROXY_REFRESH = 39  # InternetSetOption(INTERNET_OPTION_SETTINGS_CHANGED)


def is_windows() -> bool:
    return os.name == "nt"


def is_admin() -> bool:
    if not is_windows():
        return os.geteuid() == 0 if hasattr(os, "geteuid") else False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


# --------------------------------------------------------------------------
# System proxy (Windows)
# --------------------------------------------------------------------------

_proxy_lock = threading.Lock()
_proxy_original: dict[str, Any] | None = None


def _inet_set_options() -> None:
    if not is_windows():
        return
    try:
        import ctypes

        ctypes.windll.wininet.InternetSetOptionW(0, _PROXY_REFRESH, 0, 0)
        ctypes.windll.wininet.InternetSetOptionW(0, 37, 0, 0)  # INTERNET_OPTION_REFRESH
    except Exception:
        pass


def set_system_proxy(host: str, port: int) -> bool:
    """Enable a Windows-wide proxy, remembering the previous values."""
    if not is_windows():
        return False
    import winreg

    global _proxy_original
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    with _proxy_lock:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_WRITE
            ) as key:
                original: dict[str, Any] = {}
                for name in ("ProxyEnable", "ProxyServer", "ProxyOverride"):
                    try:
                        original[name] = winreg.QueryValueEx(key, name)[0]
                    except OSError:
                        original[name] = None
                _proxy_original = original

                winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1)
                winreg.SetValueEx(
                    key, "ProxyServer", 0, winreg.REG_SZ, f"{host}:{port}"
                )
                current = original.get("ProxyOverride") or "localhost;127.*;<local>"
                if "127.0.0.1" not in current:
                    current = "127.0.0.1;" + current
                winreg.SetValueEx(key, "ProxyOverride", 0, winreg.REG_SZ, current)
            _inet_set_options()
            log.info("system proxy enabled -> %s:%s", host, port)
            return True
        except OSError:
            log.exception("failed to enable system proxy")
            return False


def clear_system_proxy() -> None:
    """Restore the system proxy to what it was before we touched it."""
    if not is_windows():
        return
    import winreg

    global _proxy_original
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    with _proxy_lock:
        original = _proxy_original
        _proxy_original = None
        if original is None:
            return
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_WRITE
            ) as key:
                enable = original.get("ProxyEnable")
                winreg.SetValueEx(
                    key,
                    "ProxyEnable",
                    0,
                    winreg.REG_DWORD,
                    int(enable) if enable is not None else 0,
                )
                if original.get("ProxyServer") is not None:
                    winreg.SetValueEx(
                        key, "ProxyServer", 0, winreg.REG_SZ, original["ProxyServer"]
                    )
                else:
                    try:
                        winreg.DeleteValue(key, "ProxyServer")
                    except OSError:
                        pass
                if original.get("ProxyOverride") is not None:
                    winreg.SetValueEx(
                        key,
                        "ProxyOverride",
                        0,
                        winreg.REG_SZ,
                        original["ProxyOverride"],
                    )
            _inet_set_options()
            log.info("system proxy restored")
        except OSError:
            log.exception("failed to restore system proxy")


# --------------------------------------------------------------------------
# Autostart
# --------------------------------------------------------------------------

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE = "ZamnVPN"


def get_autostart() -> bool:
    if not is_windows():
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            winreg.QueryValueEx(key, _RUN_VALUE)
            return True
    except OSError:
        return False


def set_autostart(enabled: bool) -> bool:
    if not is_windows():
        return False
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_READ | winreg.KEY_WRITE
        ) as key:
            if enabled:
                exe = sys.executable
                # frozen exe: re-launch ourselves; source: launch main.py
                if getattr(sys, "frozen", False):
                    cmd = f'"{exe}"'
                else:
                    cmd = f'"{exe}" "{os.path.abspath(sys.argv[0])}"'
                winreg.SetValueEx(key, _RUN_VALUE, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, _RUN_VALUE)
                except OSError:
                    pass
        return True
    except OSError:
        log.exception("failed to update autostart")
        return False


# --------------------------------------------------------------------------
# Connectivity trace (Cloudflare debug endpoint)
# --------------------------------------------------------------------------

def fetch_trace(proxy_url: str | None = None, timeout: float = 6.0) -> dict[str, str]:
    """Fetch http://www.cloudflare.com/cdn-cgi/trace.

    While the TUN is up every process' traffic is routed through the tunnel,
    so the reported ``ip=`` is the tunnel egress.  In system-proxy mode the
    request is explicitly sent through the local proxy.
    """
    proxies = None
    if proxy_url:
        proxies = {"http": proxy_url, "https": proxy_url}
    response = requests.get(TRACE_URL, timeout=timeout, proxies=proxies)
    response.raise_for_status()
    out: dict[str, str] = {}
    for line in response.text.splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            out[key.strip()] = value.strip()
    return out
