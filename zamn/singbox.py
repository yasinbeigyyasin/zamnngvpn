"""sing-box config generation and process management.

Config targets sing-box v1.14.x schema:

  * WireGuard lives in ``endpoints`` (the legacy wireguard *outbound* was
    removed), and endpoints accept ``detour`` through ``DialerOptions`` —
    that is how warp-in-warp chains are built (hop i dials through hop i+1).
  * DNS uses the new transport formats (``{"type": "udp", ...}``) with a
    ``detour`` so resolution happens inside the tunnel.
  * Route rules use rule actions (``hijack-dns``, ``route``).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from zamn.paths import (
    core_binary_name,
    core_dir,
    generated_config_path,
    is_frozen,
    logs_dir,
    resource_dir,
)
from zamn.profile_parser import Profile, WarpHop
from zamn.warp import WarpAccount

log = logging.getLogger("zamn.singbox")

CLASH_API_PORT = 9097
MIXED_PORT_DEFAULT = 2080
WIREGUARD_OVERHEAD_V4 = 60   # IPv4 20 + UDP 8 + WireGuard 32
WIREGUARD_OVERHEAD_V6 = 80
NETWORK_MTU = 1500
DEFAULT_HOP_MTU = 1280       # hiddify's warp:// default MTU
WARP_PUBLIC_KEY_DEFAULT = "bmXOC+F1FxEMF9dyiK2H5/1SUtzH0JuVo51h2wPfgyo="


class CoreMissingError(RuntimeError):
    pass


class ConnectError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# Core binary resolution
# --------------------------------------------------------------------------

def _candidate_core_paths() -> list[Path]:
    paths: list[Path] = []
    env = os.environ.get("ZAMN_CORE")
    if env:
        paths.append(Path(env))
    name = core_binary_name()
    # extracted copy in the data directory (frozen installs)
    paths.append(core_dir() / name)
    # bundled inside the frozen executable
    if is_frozen():
        paths.append(resource_dir() / "core" / name)
    # development checkout: ./core/
    repo_root = Path(__file__).resolve().parent.parent
    paths.append(repo_root / "core" / name)
    which = shutil.which("sing-box") or shutil.which("sing-box.exe")
    if which:
        paths.append(Path(which))
    return paths


def resolve_core() -> Path | None:
    for path in _candidate_core_paths():
        if path.is_file():
            return path
    return None


def ensure_core_extracted() -> Path:
    """Return the core binary, extracting it from the frozen bundle if needed."""
    name = core_binary_name()
    target = core_dir() / name
    if target.is_file():
        return target
    if is_frozen():
        bundled = resource_dir() / "core" / name
        if bundled.is_file():
            data = bundled.read_bytes()
            tmp = target.with_suffix(".tmp")
            tmp.write_bytes(data)
            try:
                os.replace(tmp, target)
            except OSError:
                tmp.replace(target)
            try:
                target.chmod(0o755)
            except OSError:
                pass
            return target
    resolved = resolve_core()
    if resolved:
        return resolved
    raise CoreMissingError(
        "sing-box core not found. Run scripts/download_core.py or install the "
        "packaged build which bundles it."
    )


def core_version(core_path: Path | None = None) -> str:
    path = core_path or resolve_core()
    if not path:
        return ""
    try:
        out = subprocess.run(
            [str(path), "version"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        text = (out.stdout or out.stderr or "").strip()
        for token in text.split():
            if token.startswith("sing-box version"):
                return token.split()[-1]
        return text.splitlines()[0] if text else ""
    except Exception:
        return ""


# --------------------------------------------------------------------------
# Config generation
# --------------------------------------------------------------------------

def _hop_endpoint(hop: WarpHop, account: WarpAccount) -> tuple[str, int]:
    """Peer address/port for a hop: profile value wins, else the account's."""
    if hop.is_auto:
        return account.default_endpoint
    host = hop.host
    port = hop.port or account.peer_port
    return host, port


def _overhead_for(host: str) -> int:
    import ipaddress

    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return WIREGUARD_OVERHEAD_V4
    return WIREGUARD_OVERHEAD_V6 if addr.version == 6 else WIREGUARD_OVERHEAD_V4


def _fit_chain_mtu(
    hops: list[WarpHop], mtus: list[int], account: WarpAccount
) -> list[int]:
    """Replicates hiddify-core's fitWireGuardInWireGuard MTU rules.

    hop[i] dials through hop[i+1]; the last hop (detour == "") is the
    physical "first hop", earlier hops are "exit hops".
    """
    n = len(hops)
    mtus = list(mtus)
    if n == 1:
        return mtus
    for i in range(n - 1):            # exit hops (all but the last)
        exit_idx = i
        first_idx = i + 1
        exit_host, _ = _hop_endpoint(hops[exit_idx], account)
        first_host, _ = _hop_endpoint(hops[first_idx], account)
        exit_overhead = max(WIREGUARD_OVERHEAD_V4, _overhead_for(exit_host))
        first_overhead = max(WIREGUARD_OVERHEAD_V4, _overhead_for(first_host))
        # physical first hop gets the most its own packets allow
        mtus[first_idx] = max(mtus[first_idx], NETWORK_MTU - first_overhead)
        if mtus[exit_idx] + exit_overhead > mtus[first_idx]:
            mtus[exit_idx] = max(576, mtus[first_idx] - exit_overhead)
    return mtus


def build_singbox_config(
    profiles: list[Profile],
    account: WarpAccount,
    *,
    mode: str = "tun",
    selected_id: str | None = None,
    mixed_port: int = MIXED_PORT_DEFAULT,
    clash_port: int = CLASH_API_PORT,
    log_level: str = "info",
) -> tuple[dict[str, Any], str]:
    """Build the sing-box JSON config.

    Returns ``(config, final_tag)`` where ``final_tag`` is the entry endpoint
    of the selected profile.
    """
    from zamn.profile_parser import supported_profiles

    usable = supported_profiles(profiles)
    if not usable:
        raise ConnectError("no supported profiles in the subscription")
    if not account.private_key or not account.peer_public_key:
        raise ConnectError("WARP account is incomplete (re-register required)")
    if not account.addresses:
        raise ConnectError("WARP account has no interface addresses")

    selected = next((p for p in usable if p.id == selected_id), None) or usable[0]

    endpoints: list[dict[str, Any]] = []
    min_mtu = DEFAULT_HOP_MTU

    for profile in usable:
        hops = profile.hops
        n = len(hops)
        tags = [f"warp-{profile.id}-{i}" for i in range(n)]
        mtus: list[int] = []
        for hop in hops:
            try:
                mtus.append(max(576, int(hop.params.get("mtu", DEFAULT_HOP_MTU))))
            except ValueError:
                mtus.append(DEFAULT_HOP_MTU)
        mtus = _fit_chain_mtu(hops, mtus, account)

        # Build from the physical hop backwards so detours can reference tags.
        for i in range(n - 1, -1, -1):
            hop = hops[i]
            host, port = _hop_endpoint(hop, account)
            peer: dict[str, Any] = {
                "address": host,
                "port": port,
                "public_key": account.peer_public_key or WARP_PUBLIC_KEY_DEFAULT,
                "persistent_keepalive_interval": 25,
            }
            reserved = account.reserved
            if reserved:
                peer["reserved"] = reserved
            endpoint: dict[str, Any] = {
                "type": "wireguard",
                "tag": tags[i],
                "private_key": account.private_key,
                "address": account.addresses,
                "mtu": mtus[i],
                "peers": [peer],
                "udp_timeout": "5m",
            }
            if i < n - 1:
                endpoint["detour"] = tags[i + 1]
            endpoints.append(endpoint)
            min_mtu = min(min_mtu, mtus[i])

    final_tag = f"warp-{selected.id}-0"

    inbounds: list[dict[str, Any]] = [
        {
            "type": "mixed",
            "tag": "mixed-in",
            "listen": "127.0.0.1",
            "listen_port": mixed_port,
        }
    ]
    if mode == "tun":
        inbounds.insert(
            0,
            {
                "type": "tun",
                "tag": "tun-in",
                "interface_name": "ZamnVPN",
                "address": ["172.19.0.1/30", "fdfe:dcba:9876::1/126"],
                "mtu": min_mtu,
                "auto_route": True,
                "strict_route": True,
                "udp_timeout": "5m",
            },
        )

    config: dict[str, Any] = {
        "log": {
            "level": log_level,
            "timestamp": True,
        },
        "experimental": {
            "clash_api": {
                "external_controller": f"127.0.0.1:{clash_port}",
                "secret": "",
            }
        },
        "dns": {
            "servers": [
                {
                    "type": "udp",
                    "tag": "dns-tunnel",
                    "server": "1.1.1.1",
                    "server_port": 53,
                    "detour": final_tag,
                }
            ],
            "final": "dns-tunnel",
            "strategy": "prefer_ipv4",
        },
        "inbounds": inbounds,
        "outbounds": [
            {"type": "direct", "tag": "direct"},
        ],
        "endpoints": endpoints,
        "route": {
            "rules": [
                {"protocol": "dns", "action": "hijack-dns"},
                {"ip_is_private": True, "action": "route", "outbound": "direct"},
            ],
            "auto_detect_interface": True,
            "final": final_tag,
        },
    }
    return config, final_tag


def write_config(config: dict[str, Any], path: Path | None = None) -> Path:
    path = path or generated_config_path()
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return path


# --------------------------------------------------------------------------
# Process management
# --------------------------------------------------------------------------

class SingBoxManager:
    """Owns the sing-box child process."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self._generation = 0            # bumped on every start/stop
        self._lock = threading.Lock()
        self._log_path = logs_dir() / "sing-box.log"
        self._watcher: threading.Thread | None = None
        self.last_error: str = ""
        self.on_exit: Any = None  # callback(reason: str)

    # -- state ------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def pid(self) -> int | None:
        if self.running and self._proc:
            return self._proc.pid
        return None

    def log_tail(self, lines: int = 80) -> list[str]:
        try:
            content = self._log_path.read_text(encoding="utf-8", errors="replace")
            return content.splitlines()[-lines:]
        except OSError:
            return []

    # -- lifecycle --------------------------------------------------------
    def start(self, config: dict[str, Any]) -> None:
        with self._lock:
            if self.running:
                self._stop_locked()
            core = ensure_core_extracted()
            config_path = write_config(config)
            cmd = [str(core), "run", "-c", str(config_path)]
            env = dict(os.environ)
            env.setdefault("GOTOOLCHAIN", "local")
            creationflags = 0
            if os.name == "nt":
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            stdout = open(self._log_path, "ab", buffering=0)
            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(core.parent),
                    stdout=stdout,
                    stderr=subprocess.STDOUT,
                    env=env,
                    creationflags=creationflags,
                )
            finally:
                stdout.close()
            self._generation += 1
            self._proc = proc
            self.last_error = ""
            log.info("sing-box started (pid=%s): %s", proc.pid, core)
            if self._watcher is None or not self._watcher.is_alive():
                self._watcher = threading.Thread(
                    target=self._watch_loop, name="singbox-watch", daemon=True
                )
                self._watcher.start()

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        proc = self._proc
        if proc is None:
            return
        # invalidate any watcher decisions about this process
        self._generation += 1
        self._proc = None
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    pass
        log.info("sing-box stopped")

    def _watch_loop(self) -> None:
        """Single daemon thread: reports unexpected exits of the current proc."""
        while True:
            proc = self._proc
            if proc is None:
                time.sleep(0.4)
                continue
            gen = self._generation
            try:
                code = proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                continue
            if gen != self._generation or self._proc is not proc:
                continue  # superseded by stop()/start()
            self._proc = None
            tail = " | ".join(self.log_tail(6))
            if code == 0 or code is None:
                reason = "core exited"
            else:
                reason = f"core exited with code {code}"
            self.last_error = tail or reason
            log.warning("%s: %s", reason, tail)
            callback = self.on_exit
            if callback:
                try:
                    callback(reason)
                except Exception:
                    log.exception("on_exit callback failed")


manager = SingBoxManager()


def check_config(config: dict[str, Any]) -> str:
    """Run ``sing-box check`` against a config (used by smoke tests/CI)."""
    core = resolve_core()
    if not core:
        raise CoreMissingError("core not available")
    path = write_config(config, generated_config_path().with_name("check-config.json"))
    result = subprocess.run(
        [str(core), "check", "-c", str(path)],
        capture_output=True,
        text=True,
        timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    output = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0:
        raise ConnectError(f"sing-box check failed: {output.strip()}")
    return output.strip()
