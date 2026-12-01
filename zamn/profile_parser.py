"""Parser for Hiddify-style subscription profiles.

The upstream profile (https://raw.githubusercontent.com/hiddify/hiddify-app/
refs/heads/main/test.configs/warp) is a plain-text file with:

  * ``//key: value`` header comments (profile-title, update interval, ...),
  * ``#`` / ``//`` commented-out entries (ignored, like Hiddify does),
  * share links, one per line, where a chain is written as::

        warp://A1@host:port#name -> warp://A2@auto?ifp=..#name2

Chain semantics follow hiddify's ray2sing converter: iterating the hops from
last to first, hop *i* dials through hop *i+1* (``hop[i].detour = hop[i+1]``).
So the FIRST hop of the line is the entry point for user traffic (the "exit
hop" in hiddify's terminology) and the LAST hop dials the physical network.
"""

from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

SUPPORTED_SCHEMES = ("warp", "psiphon")

_HEADER_RE = re.compile(r"^//\s*([a-zA-Z0-9-]+)\s*:\s*(.*)$")


@dataclass
class WarpHop:
    """One ``warp://`` link inside a (possibly chained) profile entry."""

    key_id: str = ""          # userinfo, e.g. "A1" (unique id placeholder)
    host: str = ""            # endpoint host or "auto"
    port: int | None = None   # endpoint port (None when absent)
    params: dict[str, str] = field(default_factory=dict)
    name: str = ""            # decoded URI fragment (display name)

    @property
    def is_auto(self) -> bool:
        return self.host.lower() in ("", "auto", "auto4", "auto6", "default", "random")

    @property
    def display_endpoint(self) -> str:
        if self.is_auto:
            return "auto"
        if self.port:
            return f"{self.host}:{self.port}"
        return self.host


@dataclass
class Profile:
    """A single selectable entry parsed from the subscription."""

    id: str
    name: str
    kind: str                      # "warp" | "psiphon" | other scheme
    raw: str
    supported: bool
    hops: list[WarpHop] = field(default_factory=list)
    unsupported_reason: str = ""

    @property
    def is_chain(self) -> bool:
        return len(self.hops) > 1

    @property
    def hop_names(self) -> list[str]:
        return [h.name or h.display_endpoint for h in self.hops]

    @property
    def params(self) -> dict[str, str]:
        """Merged params of every hop (later hops win), for display."""
        merged: dict[str, str] = {}
        for hop in self.hops:
            merged.update(hop.params)
        return merged

    def to_dict(self) -> dict[str, Any]:
        # asdict() only serialises dataclass fields, so expose the computed
        # properties the UI needs explicitly.
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "raw": self.raw,
            "supported": self.supported,
            "unsupported_reason": self.unsupported_reason,
            "is_chain": self.is_chain,
            "hops": [
                {
                    "key_id": hop.key_id,
                    "host": hop.host,
                    "port": hop.port,
                    "params": hop.params,
                    "name": hop.name,
                    "is_auto": hop.is_auto,
                    "display_endpoint": hop.display_endpoint,
                }
                for hop in self.hops
            ],
        }


def _decode_title(value: str) -> str:
    value = value.strip()
    if value.lower().startswith("base64:"):
        try:
            return base64.b64decode(value[7:]).decode("utf-8", "replace").strip()
        except Exception:
            return value[7:]
    return value


def _parse_subscription_userinfo(value: str) -> dict[str, int]:
    info: dict[str, int] = {}
    for part in value.split(";"):
        if "=" not in part:
            continue
        key, _, raw = part.partition("=")
        try:
            info[key.strip()] = int(raw.strip())
        except ValueError:
            pass
    return info


def parse_headers(text: str) -> dict[str, Any]:
    """Parse ``//key: value`` header comments at the top of the profile."""
    meta: dict[str, Any] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            if meta:
                # blank line after headers -> stop scanning headers only if we
                # already collected some; entries may follow.
                continue
            continue
        match = _HEADER_RE.match(stripped)
        if not match:
            continue
        key, value = match.group(1), match.group(2)
        if key == "profile-title":
            meta["title"] = _decode_title(value)
        elif key == "profile-update-interval":
            try:
                meta["update_interval_hours"] = int(value.strip())
            except ValueError:
                pass
        elif key == "subscription-userinfo":
            meta["subscription_userinfo"] = _parse_subscription_userinfo(value)
        elif key in ("support-url", "profile-web-page-url"):
            meta[key] = value.strip()
        else:
            meta[key] = value.strip()
    return meta


def _stable_id(kind: str, raw: str) -> str:
    digest = hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:8]
    return f"{kind[:1]}{digest}"


def parse_warp_hop(link: str) -> WarpHop:
    parts = urlsplit(link.strip())
    try:
        port = parts.port
    except ValueError:
        port = None
    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    name = unquote(parts.fragment or "")
    return WarpHop(
        key_id=unquote(parts.username or ""),
        host=parts.hostname or "",
        port=port,
        params=params,
        name=name.strip(),
    )


def parse_entry(line: str) -> Profile:
    """Parse one active (non-comment) profile line, chain support included."""
    raw = line.strip()
    chain_parts = [p.strip() for p in raw.split(" -> ") if p.strip()]
    first = chain_parts[0]
    scheme = urlsplit(first).scheme.lower()

    hops: list[WarpHop] = []
    supported = True
    reason = ""

    if scheme == "warp":
        try:
            hops = [parse_warp_hop(part) for part in chain_parts]
        except Exception as exc:  # malformed URI
            supported = False
            reason = f"malformed warp link: {exc}"
            hops = []
    else:
        supported = False
        if scheme == "psiphon":
            reason = "Psiphon core is not bundled in this build"
        elif scheme:
            reason = f"unsupported protocol: {scheme}://"
        else:
            reason = "not a recognised share link"

    # Display name follows Hiddify: the fragment of the FIRST hop.
    name = ""
    if hops:
        name = hops[0].name or hops[0].display_endpoint
    else:
        name = unquote(urlsplit(first).fragment) or scheme or "entry"

    kind = scheme or "unknown"
    return Profile(
        id=_stable_id(kind, raw),
        name=name,
        kind=kind,
        raw=raw,
        supported=supported,
        hops=hops,
        unsupported_reason=reason,
    )


def parse_profile_text(text: str) -> tuple[dict[str, Any], list[Profile]]:
    """Return ``(meta, profiles)`` for a subscription's text body."""
    meta = parse_headers(text)
    profiles: list[Profile] = []
    seen: set[str] = set()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("//"):
            continue
        profile = parse_entry(stripped)
        if profile.id in seen:
            continue
        seen.add(profile.id)
        profiles.append(profile)
    return meta, profiles


def supported_profiles(profiles: list[Profile]) -> list[Profile]:
    return [p for p in profiles if p.supported and p.kind == "warp" and p.hops]
