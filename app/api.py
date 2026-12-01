"""Backend facade exposed to the UI over the local HTTP API."""

from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional

from . import warp as warp_mod
from .engine import Engine
from .profile import DEFAULT_PROFILE_URL, Profile, Server, fetch_and_parse, parse_profile
from .settings import settings


class Backend:
    def __init__(self) -> None:
        self.engine = Engine()
        self.profile: Optional[Profile] = None
        self.profile_url: str = settings.get("profile_url") or DEFAULT_PROFILE_URL
        self.profile_error: Optional[str] = None
        self.profile_fetched_at: Optional[str] = None
        self._profile_lock = threading.Lock()

    # ------------------------------------------------------------- lifecycle

    def start(self) -> None:
        threading.Thread(target=self._initial_load, daemon=True).start()

    def _initial_load(self) -> None:
        try:
            self.refresh_servers()
        except Exception as exc:  # noqa: BLE001
            self.profile_error = str(exc)
            self.engine.log(f"profile fetch failed: {exc}")
        if settings.get("auto_connect"):
            server = self._selected_or_first()
            if server is not None:
                self.engine.connect(server)

    def shutdown(self) -> None:
        try:
            self.engine.disconnect()
        except Exception:
            pass

    # --------------------------------------------------------------- profile

    def refresh_servers(self, url: Optional[str] = None) -> Dict[str, Any]:
        target = (url or self.profile_url or DEFAULT_PROFILE_URL).strip()
        with self._profile_lock:
            try:
                profile, _text = fetch_and_parse(target)
            except Exception as exc:  # noqa: BLE001
                self.profile_error = f"Failed to fetch profile: {exc}"
                self.engine.log(self.profile_error)
                return {
                    "ok": False,
                    "error": self.profile_error,
                    "servers": self._servers_list(),
                }
            self.profile = profile
            self.profile_url = target
            self.profile_error = None
            from datetime import datetime, timezone

            self.profile_fetched_at = datetime.now(timezone.utc).isoformat()
            if target != settings.get("profile_url"):
                settings.update({"profile_url": target})
            self.engine.log(f"Loaded {len(profile.servers)} server(s) from profile")
            return {
                "ok": True,
                "profile": profile.to_dict(),
                "servers": self._servers_list(),
            }

    def parse_text(self, text: str) -> Dict[str, Any]:
        """Parse a raw profile body (used by tests / manual paste)."""
        profile = parse_profile(text)
        with self._profile_lock:
            self.profile = profile
        return {"ok": True, "profile": profile.to_dict(), "servers": self._servers_list()}

    def _servers_list(self) -> List[Dict[str, Any]]:
        if not self.profile:
            return []
        return [s.to_dict() for s in self.profile.servers]

    def _find_server(self, server_id: str) -> Optional[Server]:
        if not self.profile:
            return None
        for server in self.profile.servers:
            if server.id == server_id:
                return server
        return None

    def _selected_or_first(self) -> Optional[Server]:
        if not self.profile or not self.profile.servers:
            return None
        selected_id = settings.get("selected_server_id")
        if selected_id:
            server = self._find_server(selected_id)
            if server is not None and server.supported:
                return server
        for server in self.profile.servers:
            if server.supported:
                return server
        return None

    # ---------------------------------------------------------------- engine

    def connect(self, server_id: Optional[str] = None) -> Dict[str, Any]:
        server: Optional[Server] = None
        if server_id:
            server = self._find_server(server_id)
            if server is None:
                return {"ok": False, "error": "Unknown server id"}
            if not server.supported:
                return {"ok": False, "error": "This protocol is not supported yet"}
            settings.update({"selected_server_id": server_id})
        else:
            server = self._selected_or_first()
            if server is None:
                return {"ok": False, "error": "No servers available — refresh the profile"}
        return self.engine.connect(server)

    def disconnect(self) -> Dict[str, Any]:
        return self.engine.disconnect()

    # --------------------------------------------------------------- settings

    def get_settings(self) -> Dict[str, Any]:
        data = settings.all()
        data.pop("log_level", None)
        identity = warp_mod.load_identity()
        data["warp_registered"] = bool(identity)
        data["warp_device_id"] = identity.get("device_id")
        data["warp_address"] = identity.get("address_v4")
        data["warp_created_at"] = identity.get("created_at")
        return data

    def save_settings(self, values: Dict[str, Any]) -> Dict[str, Any]:
        clean: Dict[str, Any] = {}
        if "profile_url" in values and isinstance(values["profile_url"], str):
            url = values["profile_url"].strip()
            if url:
                clean["profile_url"] = url
        if "auto_connect" in values:
            clean["auto_connect"] = bool(values["auto_connect"])
        if "selected_server_id" in values:
            clean["selected_server_id"] = values["selected_server_id"]
        settings.update(clean)
        if "profile_url" in clean:
            self.profile_url = clean["profile_url"]
        return {"ok": True, "settings": self.get_settings()}

    def reset_warp(self) -> Dict[str, Any]:
        warp_mod.reset_identity()
        self.engine.log("WARP identity reset — will re-register on next connect")
        return {"ok": True, "settings": self.get_settings()}

    # ----------------------------------------------------------------- state

    def get_state(self) -> Dict[str, Any]:
        state = self.engine.state()
        state["servers"] = self._servers_list()
        state["selected_server_id"] = settings.get("selected_server_id")
        state["profile"] = (
            {
                "title": self.profile.title,
                "update_interval": self.profile.update_interval,
                "support_url": self.profile.support_url,
                "web_page_url": self.profile.web_page_url,
            }
            if self.profile
            else None
        )
        state["profile_url"] = self.profile_url
        state["profile_error"] = self.profile_error
        state["profile_fetched_at"] = self.profile_fetched_at
        state["settings"] = {
            "auto_connect": bool(settings.get("auto_connect")),
            "selected_server_id": settings.get("selected_server_id"),
        }
        return state

    def get_logs(self) -> List[str]:
        return self.engine.get_logs()
