"""Cloudflare WARP device registration (used to build WireGuard configs)."""

from __future__ import annotations

import base64
import datetime as _dt
import secrets
from typing import Any, Dict

import requests
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
)
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    PrivateFormat,
    PublicFormat,
    NoEncryption,
)

from .settings import identity_store

API_BASE = "https://api.cloudflareclient.com/v0a2158"
HEADERS = {
    "User-Agent": "okhttp/3.12.1",
    "CF-Client-Version": "a-6.10-2158",
    "Content-Type": "application/json; charset=UTF-8",
    "Accept": "application/json",
}

# Cloudflare's well-known WARP peer public key (constant for all devices).
WARP_PEER_PUBLIC_KEY = "bmXOC+F1FxEMF9dyiK2H5/1SUtzH0JuVo51h2wPfgyo="
DEFAULT_WARP_ENDPOINT = "engage.cloudflareclient.com:2408"


def client_id_to_reserved(client_id: str | None) -> list[int] | None:
    """Decode the registration's client_id (base64) into WireGuard reserved bytes."""
    if not client_id:
        return None
    try:
        raw = base64.b64decode(client_id)
    except Exception:
        return None
    if len(raw) == 3:
        return list(raw)
    return None


def _clamp_private(raw: bytearray) -> bytes:
    """Apply WireGuard's clamping so keys match `wg genkey` semantics."""
    raw[0] &= 248
    raw[31] &= 127
    raw[31] |= 64
    return bytes(raw)


def generate_keypair() -> tuple[str, str]:
    """Return (private_key_b64, public_key_b64) — standard base64, 32 bytes."""
    raw = bytearray(secrets.token_bytes(32))
    private_bytes = _clamp_private(raw)
    private = X25519PrivateKey.from_private_bytes(private_bytes)
    private_b64 = base64.b64encode(
        private.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    ).decode()
    public_b64 = base64.b64encode(
        private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    ).decode()
    return private_b64, public_b64


def _timestamp() -> str:
    now = _dt.datetime.now(_dt.timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def _endpoint_with_port(endpoint: str) -> str:
    host = endpoint
    port = ""
    if endpoint.startswith("["):  # IPv6 literal
        return endpoint if ":" in endpoint.split("]")[-1] else f"{endpoint}:2408"
    if endpoint.count(":") == 1:
        host, _, port = endpoint.partition(":")
    if not port:
        return f"{host}:2408"
    return endpoint


def register(timeout: float = 25.0) -> Dict[str, Any]:
    """Register a fresh WARP device and return a reusable identity dict."""
    private_key, public_key = generate_keypair()
    body = {
        "key": public_key,
        "install_id": "",
        "fcm_token": "",
        "tos": _timestamp(),
        "model": "PC",
        "type": "Android",
        "locale": "en_US",
        "name": f"zamnng-{secrets.token_hex(4)}",
        "serial_number": secrets.token_hex(8),
    }
    resp = requests.post(
        f"{API_BASE}/reg", json=body, headers=HEADERS, timeout=timeout
    )
    resp.raise_for_status()
    data = resp.json()

    config = data.get("config") or {}
    addresses = (config.get("interface") or {}).get("addresses") or {}
    peers = config.get("peers") or []
    peer = peers[0] if peers else {}
    peer_endpoint = ((peer.get("endpoint") or {}).get("v4")) or DEFAULT_WARP_ENDPOINT

    identity: Dict[str, Any] = {
        "device_id": data.get("id"),
        "private_key": private_key,
        "address_v4": addresses.get("v4"),
        "address_v6": addresses.get("v6"),
        "peer_public_key": peer.get("public_key") or WARP_PEER_PUBLIC_KEY,
        "endpoint": _endpoint_with_port(peer_endpoint),
        # client_id base64 → WireGuard `reserved` bytes used by WARP handshakes.
        "client_id": config.get("client_id"),
        "license": (data.get("account") or {}).get("license"),
        "created_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
    }
    if not identity["address_v4"] or not identity["private_key"]:
        raise RuntimeError("Cloudflare WARP registration returned an incomplete identity")
    identity_store.update(identity)
    return identity


def load_identity() -> Dict[str, Any]:
    data = identity_store.all()
    if data.get("private_key") and data.get("address_v4"):
        return data
    return {}


def ensure_identity(force_new: bool = False) -> Dict[str, Any]:
    if not force_new:
        existing = load_identity()
        if existing:
            return existing
    return register()


def reset_identity() -> None:
    identity_store.update(
        {
            "device_id": None,
            "private_key": None,
            "address_v4": None,
            "address_v6": None,
            "peer_public_key": None,
            "endpoint": None,
            "client_id": None,
            "license": None,
            "created_at": None,
        }
    )
