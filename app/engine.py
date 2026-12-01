"""VPN engine: locates/downloads the sing-box core, builds configs, runs it."""

from __future__ import annotations

import ipaddress
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import threading
import time
import zipfile
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from . import APP_NAME, __version__
from .paths import bundle_root, core_binary_name, core_dir, data_dir, resource, run_dir
from .profile import Server
from .settings import settings
from . import warp as warp_mod

SINGBOX_VERSION = "1.14.7"

_STATUS_LOCK = threading.Lock()


def _release_asset() -> Optional[str]:
    system = platform.system().lower()
    machine = platform.machine().lower()
    if system == "windows":
        arch = {"amd64": "amd64", "x86_64": "amd64", "arm64": "arm64", "aarch64": "arm64"}.get(machine)
        if arch is None:
            return None
        return f"sing-box-{SINGBOX_VERSION}-windows-{arch}.zip"
    if system == "linux":
        arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(machine)
        if arch is None:
            return None
        return f"sing-box-{SINGBOX_VERSION}-linux-{arch}.tar.gz"
    return None


def _download_core(dest: Path) -> Path:
    asset = _release_asset()
    if asset is None:
        raise RuntimeError(f"Unsupported platform for core download: {platform.system()} {platform.machine()}")
    url = f"https://github.com/SagerNet/sing-box/releases/download/v{SINGBOX_VERSION}/{asset}"
    dest.mkdir(parents=True, exist_ok=True)
    archive_path = dest / asset
    with requests.get(url, stream=True, timeout=120) as resp:
        resp.raise_for_status()
        with open(archive_path, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=1 << 16):
                if chunk:
                    fh.write(chunk)

    binary = dest / core_binary_name()
    if asset.endswith(".zip"):
        with zipfile.ZipFile(archive_path) as zf:
            zf.extractall(dest)
    else:
        import tarfile

        with tarfile.open(archive_path, "r:gz") as tf:
            tf.extractall(dest)
    archive_path.unlink(missing_ok=True)

    # Archives nest files in a top-level folder; flatten them.
    if not binary.exists():
        for candidate in dest.rglob(core_binary_name()):
            if candidate.is_file():
                shutil.move(str(candidate), str(binary))
                break
        for extra in ("wintun.dll", "LICENSE"):
            for candidate in dest.rglob(extra):
                if candidate.is_file() and candidate.parent != dest:
                    shutil.move(str(candidate), str(dest / extra))
    if not binary.exists():
        raise RuntimeError("Core download succeeded but the sing-box binary was not found")
    if sys.platform != "win32":
        binary.chmod(0o755)
    return binary


def ensure_core(log=None) -> Dict[str, str]:
    """Return {'path': ..., 'source': 'bundled'|'downloaded'} for the core binary."""
    name = core_binary_name()

    bundled = resource("core") / name
    if bundled.exists():
        return {"path": str(bundled), "source": "bundled"}

    cached = core_dir() / name
    if cached.exists():
        return {"path": str(cached), "source": "downloaded"}

    if log:
        log(f"sing-box core not bundled — downloading v{SINGBOX_VERSION} ...")
    path = _download_core(core_dir())
    if log:
        log(f"core ready at {path}")
    return {"path": str(path), "source": "downloaded"}


def split_host_port(endpoint: str, default_port: int = 2408) -> tuple[str, int]:
    endpoint = endpoint.strip()
    if endpoint.startswith("["):
        host, _, rest = endpoint[1:].partition("]")
        port_s = rest.lstrip(":")
        return host, int(port_s) if port_s.isdigit() else default_port
    if endpoint.count(":") == 1:
        host, _, port_s = endpoint.partition(":")
        return host, int(port_s) if port_s.isdigit() else default_port
    return endpoint, default_port


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def resolve_endpoint_host(host: str) -> str:
    """Resolve a hostname to an IP so the core never needs DNS at startup.

    Falls back to the original hostname if resolution fails; sing-box can
    still resolve it itself via its default domain resolver.
    """
    if _is_ip(host):
        return host
    try:
        infos = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_DGRAM)
        if infos:
            return infos[0][4][0]
    except OSError:
        pass
    return host


def build_singbox_config(server: Server, identity: Dict[str, Any], log_level: str = "info") -> Dict[str, Any]:
    """Translate a parsed warp:// entry + WARP identity into a sing-box config.

    Uses the modern sing-box WireGuard *endpoint* (since 1.11; the old
    wireguard outbound is deprecated) plus a TUN inbound in auto-route mode.
    """
    if server.type != "warp":
        raise ValueError(f"Server type '{server.type}' is not supported by this build")

    if server.host and server.host != "auto":
        host = server.host
        port = server.port or 2408
    else:
        host, port = split_host_port(identity.get("endpoint") or warp_mod.DEFAULT_WARP_ENDPOINT)

    addresses = [f"{identity['address_v4']}/32"]
    if identity.get("address_v6"):
        addresses.append(f"{identity['address_v6']}/128")

    return {
        "log": {"level": log_level, "timestamp": True},
        "dns": {
            "servers": [
                {
                    "type": "udp",
                    "tag": "warp-dns",
                    "server": "1.1.1.1",
                    # Send DNS through the tunnel (strict_route on Windows
                    # blocks port 53 leaving via other interfaces).
                    "detour": "warp",
                }
            ]
        },
        "inbounds": [
            {
                "type": "tun",
                "tag": "tun-in",
                "address": ["10.7.0.1/30", "fdfe:dcba:9876::1/126"],
                "auto_route": True,
                "strict_route": True,
                "dns_mode": "hijack",
                "mtu": 1280,
            }
        ],
        "endpoints": [
            {
                "type": "wireguard",
                "tag": "warp",
                "mtu": 1280,
                "address": addresses,
                "private_key": identity["private_key"],
                "peers": [
                    {
                        "address": host,
                        "port": port,
                        "public_key": identity.get("peer_public_key")
                        or warp_mod.WARP_PEER_PUBLIC_KEY,
                        "allowed_ips": ["0.0.0.0/0", "::/0"],
                        "persistent_keepalive_interval": 25,
                        **(
                            {"reserved": reserved}
                            if (reserved := warp_mod.client_id_to_reserved(identity.get("client_id")))
                            else {}
                        ),
                    }
                ],
            }
        ],
        "outbounds": [{"type": "direct", "tag": "direct"}],
        "route": {"auto_detect_interface": True, "final": "warp"},
    }


class Engine:
    """Manages the sing-box process and overall connection state."""

    def __init__(self) -> None:
        self.status = "disconnected"  # disconnected | connecting | connected | error
        self.error: Optional[str] = None
        self.logs: deque[str] = deque(maxlen=500)
        self.proc: Optional[subprocess.Popen] = None
        self.started_at: Optional[float] = None
        self.connected_since: Optional[datetime] = None
        self.public_ip: Optional[str] = None
        self.current_server: Optional[Dict[str, Any]] = None
        self.core_info: Dict[str, str] = {"path": "", "source": ""}
        self._op_lock = threading.Lock()
        self._monitor_thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------ utils

    def log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.logs.append(f"[{stamp}] {message}")

    def get_logs(self) -> List[str]:
        return list(self.logs)

    def _set(self, **kwargs: Any) -> None:
        with _STATUS_LOCK:
            for key, value in kwargs.items():
                setattr(self, key, value)

    # ------------------------------------------------------------- core / ip

    def core_status(self) -> Dict[str, str]:
        info = dict(self.core_info)
        if not info.get("path"):
            name = core_binary_name()
            if (resource("core") / name).exists():
                info = {"path": str(resource("core") / name), "source": "bundled"}
            elif (core_dir() / name).exists():
                info = {"path": str(core_dir() / name), "source": "downloaded"}
        return info

    def _detect_public_ip(self) -> None:
        for url in (
            "https://www.cloudflare.com/cdn-cgi/trace",
            "https://api.ipify.org?format=json",
        ):
            try:
                resp = requests.get(url, timeout=6)
                if resp.ok:
                    if "ip=" in resp.text:
                        ip = dict(
                            line.split("=", 1) for line in resp.text.splitlines() if "=" in line
                        ).get("ip")
                    else:
                        ip = resp.json().get("ip")
                    if ip:
                        self._set(public_ip=ip)
                        return
            except Exception:
                continue

    # ---------------------------------------------------------------- connect

    def connect(self, server: Optional[Server] = None) -> Dict[str, Any]:
        with self._op_lock:
            if self.status in ("connecting", "connected"):
                return {"ok": False, "error": "Already " + self.status}
            self._set(status="connecting", error=None, public_ip=None)
        thread = threading.Thread(target=self._run_connect, args=(server,), daemon=True)
        thread.start()
        return {"ok": True}

    def _fail(self, message: str) -> None:
        self.log(f"ERROR: {message}")
        self._set(status="error", error=message)

    def _run_connect(self, server: Optional[Server]) -> None:
        try:
            if server is None:
                self._fail("No server selected")
                return

            self.log(f"Connecting to {server.name} ({server.endpoint}) ...")

            core = ensure_core(log=self.log)
            self._set(core_info=core)

            if server.type == "warp":
                self.log("Preparing WARP identity ...")
                identity = warp_mod.ensure_identity()
                self.log(f"WARP device ready ({identity.get('address_v4')})")
                config = build_singbox_config(
                    server, identity, log_level=settings.get("log_level") or "info"
                )
                peer = config["endpoints"][0]["peers"][0]
                resolved = resolve_endpoint_host(str(peer["address"]))
                if resolved != peer["address"]:
                    self.log(f"Endpoint {peer['address']} → {resolved}")
                    peer["address"] = resolved
            else:
                self._fail(f"Unsupported server type: {server.type}")
                return

            config_path = run_dir() / "config.json"
            config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")

            creationflags = 0
            if sys.platform == "win32":
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self.log(f"Starting core: {core['path']}")
            proc = subprocess.Popen(
                [core["path"], "run", "-c", str(config_path)],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creationflags,
            )
            self._set(proc=proc)

            reader = threading.Thread(
                target=self._read_logs, args=(proc,), daemon=True
            )
            reader.start()

            # Give the core a moment: if it dies immediately, surface its output.
            time.sleep(2.0)
            code = proc.poll()
            if code is not None:
                tail = " | ".join(list(self.logs)[-6:])
                self._fail(f"Core exited with code {code}. {tail}")
                self._set(proc=None)
                return

            self._set(
                status="connected",
                error=None,
                started_at=time.time(),
                connected_since=datetime.now(timezone.utc),
                current_server=server.to_dict(),
            )
            self.log(f"Connected via {server.name}")
            self._monitor_thread = threading.Thread(
                target=self._monitor, args=(proc,), daemon=True
            )
            self._monitor_thread.start()
            threading.Thread(target=self._detect_public_ip, daemon=True).start()
        except Exception as exc:  # noqa: BLE001 — surface everything to the UI
            self._fail(str(exc))

    def _read_logs(self, proc: subprocess.Popen) -> None:
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                line = line.rstrip()
                if line:
                    self.logs.append(line)
        except Exception:
            pass

    def _monitor(self, proc: subprocess.Popen) -> None:
        while True:
            code = proc.poll()
            if code is not None:
                with _STATUS_LOCK:
                    if self.status in ("connected", "connecting"):
                        self.status = "error"
                        self.error = f"Core exited unexpectedly (code {code})"
                        self.logs.append(f"[engine] core exited unexpectedly ({code})")
                        self.proc = None
                return
            time.sleep(1.0)

    def disconnect(self) -> Dict[str, Any]:
        with self._op_lock:
            proc = self.proc
            with _STATUS_LOCK:
                was_active = self.status in ("connected", "connecting", "error")
                self.status = "disconnected"
                self.error = None
                self.started_at = None
                self.connected_since = None
                self.public_ip = None
                self.current_server = None
                self.proc = None
            if proc is not None and proc.poll() is None:
                self.log("Disconnecting ...")
                try:
                    if sys.platform == "win32":
                        subprocess.run(
                            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                            capture_output=True,
                            timeout=10,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        )
                    else:
                        proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                except Exception as exc:  # noqa: BLE001
                    self.log(f"cleanup warning: {exc}")
                self.log("Disconnected")
            elif was_active:
                self.log("Disconnected")
            return {"ok": True}

    # ------------------------------------------------------------------ state

    def state(self) -> Dict[str, Any]:
        with _STATUS_LOCK:
            status = self.status
            error = self.error
            started_at = self.started_at
            connected_since = self.connected_since
            public_ip = self.public_ip
            current_server = dict(self.current_server) if self.current_server else None
        uptime = int(time.time() - started_at) if started_at and status == "connected" else 0
        return {
            "status": status,
            "error": error,
            "uptime_s": uptime,
            "connected_at": connected_since.isoformat() if connected_since else None,
            "public_ip": public_ip,
            "current_server": current_server,
            "core": self.core_status(),
            "app": {"name": APP_NAME, "version": __version__},
            "data_dir": str(data_dir()),
        }
