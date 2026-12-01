"""Fetch and parse Hiddify-style profile files (warp://, psiphon:// links)."""

from __future__ import annotations

import base64
import hashlib
import re
import urllib.parse
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import requests

DEFAULT_PROFILE_URL = (
    "https://raw.githubusercontent.com/hiddify/hiddify-app/"
    "refs/heads/main/test.configs/warp"
)

_URI_RE = re.compile(r"(?:warp|psiphon)://[^\s#]+(?:#[^\s>]*)?")


@dataclass
class Server:
    id: str
    type: str  # "warp" | "psiphon"
    name: str
    host: Optional[str]  # None / "auto" means "use the default WARP endpoint"
    port: Optional[int]
    raw: str
    chained: bool = False
    supported: bool = True
    endpoint: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Profile:
    title: str = ""
    update_interval: Optional[int] = None
    support_url: str = ""
    web_page_url: str = ""
    servers: List[Server] = field(default_factory=list)
    meta: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "update_interval": self.update_interval,
            "support_url": self.support_url,
            "web_page_url": self.web_page_url,
            "meta": self.meta,
            "servers": [s.to_dict() for s in self.servers],
        }


def _decode_meta_value(value: str) -> str:
    value = value.strip()
    if value.lower().startswith("base64:"):
        try:
            return base64.b64decode(value[7:]).decode("utf-8", errors="replace").strip()
        except Exception:
            return value
    return value


def _split_endpoint(host: Optional[str], port: Optional[int]) -> str:
    if not host:
        return "auto"
    if port:
        return f"{host}:{port}"
    return host


def _parse_uri(uri: str, chained: bool) -> Optional[Server]:
    try:
        parts = urllib.parse.urlsplit(uri)
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in ("warp", "psiphon"):
        return None

    host = parts.hostname
    try:
        port = parts.port
    except ValueError:
        port = None

    name = urllib.parse.unquote(parts.fragment or "").strip()
    if not name:
        name = host if host and host != "auto" else scheme.upper()
    if scheme == "psiphon":
        name = name if name not in ("auto", "") else "Psiphon (auto)"

    server_id = hashlib.sha1(uri.encode("utf-8")).hexdigest()[:12]
    return Server(
        id=server_id,
        type=scheme,
        name=name,
        host=host,
        port=port,
        raw=uri,
        chained=chained,
        supported=(scheme == "warp"),
        endpoint=_split_endpoint(host, port),
    )


def parse_profile(text: str) -> Profile:
    profile = Profile()
    seen = set()

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if line.startswith("//"):
            body = line[2:].strip()
            if ":" in body:
                key, _, value = body.partition(":")
                key = key.strip()
                value = value.strip()
                profile.meta[key] = _decode_meta_value(value)
                if key == "profile-title":
                    profile.title = profile.meta[key]
                elif key == "profile-update-interval":
                    try:
                        profile.update_interval = int(value)
                    except ValueError:
                        pass
                elif key == "support-url":
                    profile.support_url = value
                elif key == "profile-web-page-url":
                    profile.web_page_url = value
            continue

        if line.startswith("#"):
            # Commented-out (disabled) entry.
            continue

        uris = _URI_RE.findall(line)
        if not uris:
            continue

        chained = len(uris) > 1
        # For chained profiles ("hop1 -> hop2") we connect to the entry hop;
        # that alone still gives a working WARP tunnel.
        server = _parse_uri(uris[0], chained=chained)
        if server is None or server.id in seen:
            continue
        seen.add(server.id)
        profile.servers.append(server)

    if not profile.title:
        profile.title = "VPN profile"
    return profile


def fetch_profile(url: str, timeout: float = 20.0) -> str:
    resp = requests.get(
        url,
        timeout=timeout,
        headers={"User-Agent": "ZamnngVPN/0.1", "Accept": "*/*"},
    )
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or resp.encoding or "utf-8"
    return resp.text


def fetch_and_parse(url: str) -> Tuple[Profile, str]:
    text = fetch_profile(url)
    return parse_profile(text), text
