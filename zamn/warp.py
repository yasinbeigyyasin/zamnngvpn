"""Cloudflare WARP device registration (wgcf-compatible).

Registers a fresh X25519 key pair with Cloudflare's client API and stores the
resulting device record locally.  The WireGuard ``reserved`` field is the
first three bytes of the base64-decoded ``config.client_id`` (same rule as
wgcf / hiddify-core).
"""

from __future__ import annotations

import base64
import json
import logging
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from zamn.paths import warp_account_path

log = logging.getLogger("zamn.warp")

API_BASE = "https://api.cloudflareclient.com/v0a5641"
HEADERS = {
    "User-Agent": "1.1.1.1/6.38.9-5641 (Android 16.0.0)",
    "CF-Client-Version": "a-6.38.9-5641",
    "Content-Type": "application/json; charset=UTF-8",
    "Accept": "application/json",
}

DEFAULT_PEER_PORT = 2408


class WarpRegistrationError(RuntimeError):
    pass


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _b64_nopad(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64_decode(value: str) -> bytes:
    value = value.strip()
    value += "=" * (-len(value) % 4)
    return base64.b64decode(value)


@dataclass
class WarpAccount:
    private_key: str                 # base64(32) WireGuard private key
    public_key: str                  # base64(32) public key sent to Cloudflare
    device_id: str = ""
    token: str = ""
    license: str = ""
    account_id: str = ""
    client_id: str = ""              # base64, source of the reserved bytes
    peer_public_key: str = ""
    peer_host: str = ""              # IPv4/hostname of the default peer
    peer_v6: str = ""
    peer_port: int = DEFAULT_PEER_PORT
    address_v4: str = "172.16.0.2"
    address_v6: str = ""
    mtu: int = 1280
    tunnel_type: str = "wireguard"
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def reserved(self) -> list[int]:
        """WireGuard reserved tag: first 3 bytes of decoded client_id."""
        if not self.client_id:
            return []
        try:
            raw = _b64_decode(self.client_id)
        except Exception:
            return []
        return list(raw[:3]) if len(raw) >= 3 else []

    @property
    def addresses(self) -> list[str]:
        out = []
        if self.address_v4:
            out.append(f"{self.address_v4}/32")
        if self.address_v6:
            out.append(f"{self.address_v6}/128")
        return out

    @property
    def default_endpoint(self) -> tuple[str, int]:
        host = self.peer_host or "162.159.192.1"
        return host, self.peer_port or DEFAULT_PEER_PORT

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WarpAccount":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})


def _new_keypair() -> tuple[str, str]:
    private = X25519PrivateKey.generate_private()
    priv_bytes = private.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )
    pub_bytes = private.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )
    return _b64(priv_bytes), _b64(pub_bytes)


def register_new(timeout: float = 20.0) -> WarpAccount:
    """POST a new device registration to Cloudflare's client API."""
    private_key, public_key = _new_keypair()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = {
        "key": public_key,
        "install_id": "",
        "fcm_token": "",
        "locale": "en_US",
        "serial_number": "",
        "model": "PC",
        "tos": now,
        "os_version": "16.0.0",
        "key_type": "curve25519",
        "tunnel_type": "wireguard",
    }
    url = f"{API_BASE}/reg"
    log.info("registering WARP device at %s", url)
    try:
        response = requests.post(url, headers=HEADERS, json=payload, timeout=timeout)
    except requests.RequestException as exc:
        raise WarpRegistrationError(f"cannot reach Cloudflare WARP API: {exc}") from exc
    if response.status_code >= 400:
        raise WarpRegistrationError(
            f"WARP API rejected registration: HTTP {response.status_code} {response.text[:300]}"
        )
    try:
        data = response.json()
    except ValueError as exc:
        raise WarpRegistrationError("WARP API returned invalid JSON") from exc

    config = data.get("config") or {}
    addresses = (config.get("interface") or {}).get("addresses") or {}
    peers = config.get("peers") or []
    peer = peers[0] if peers else {}
    endpoint = peer.get("endpoint") or {}

    peer_host = endpoint.get("host") or ""
    if not peer_host:
        peer_host = (endpoint.get("v4") or "").split("%")[0]
        if ":" in peer_host and peer_host.count(":") == 1:  # v4 with :port
            peer_host = peer_host.split(":")[0]
    peer_port = DEFAULT_PEER_PORT
    ports = endpoint.get("ports") or []
    if ports:
        try:
            peer_port = int(ports[0])
        except (TypeError, ValueError):
            peer_port = DEFAULT_PEER_PORT
    elif endpoint.get("port"):
        try:
            peer_port = int(endpoint["port"])
        except (TypeError, ValueError):
            peer_port = DEFAULT_PEER_PORT

    peer_v6 = endpoint.get("v6") or ""
    if peer_v6.startswith("["):
        peer_v6 = peer_v6.strip("[]")

    account = WarpAccount(
        private_key=private_key,
        public_key=public_key,
        device_id=data.get("id") or "",
        token=data.get("token") or "",
        license=(data.get("account") or {}).get("license") or data.get("license") or "",
        account_id=(data.get("account") or {}).get("id") or "",
        client_id=config.get("client_id") or "",
        peer_public_key=peer.get("public_key") or "",
        peer_host=peer_host,
        peer_v6=peer_v6,
        peer_port=peer_port,
        address_v4=addresses.get("v4") or "172.16.0.2",
        address_v6=(addresses.get("v6") or "").split("/")[0],
        mtu=int(config.get("mtu") or 1280),
        tunnel_type=data.get("tunnel_type") or "wireguard",
    )
    if not account.peer_public_key:
        raise WarpRegistrationError("WARP API response is missing the peer public key")
    return account


def load_account(path: Path | None = None) -> WarpAccount | None:
    path = path or warp_account_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        account = WarpAccount.from_dict(data)
        if account.private_key and account.peer_public_key:
            return account
    except (OSError, ValueError, TypeError):
        pass
    return None


def save_account(account: WarpAccount, path: Path | None = None) -> None:
    path = path or warp_account_path()
    path.write_text(json.dumps(account.to_dict(), indent=2), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def get_account(force_register: bool = False, path: Path | None = None) -> WarpAccount:
    """Return the cached account, registering a new one when needed."""
    if not force_register:
        existing = load_account(path)
        if existing:
            return existing
    account = register_new()
    save_account(account, path)
    return account


def forget_account(path: Path | None = None) -> bool:
    path = path or warp_account_path()
    try:
        path.unlink()
        return True
    except OSError:
        return False
