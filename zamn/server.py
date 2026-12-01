"""Flask application: REST API + static UI, plus the connection state machine."""

from __future__ import annotations

import json
import logging
import os
import random
import threading
import time
from pathlib import Path
from typing import Any

import requests
from flask import Flask, jsonify, request, send_from_directory

from zamn import __version__
from zamn.paths import (
    logs_dir,
    profile_cache_path,
    resource_dir,
    settings_path,
)
from zamn.profile_parser import Profile, parse_profile_text, supported_profiles
from zamn import singbox
from zamn import warp
from zamn.stats import TrafficStats, ping_clash
from zamn import system

log = logging.getLogger("zamn.server")

DEFAULT_CONFIG_URL = (
    "https://raw.githubusercontent.com/hiddify/hiddify-app/"
    "refs/heads/main/test.configs/warp"
)

DEFAULT_SETTINGS: dict[str, Any] = {
    "mode": "tun",              # "tun" | "proxy"
    "autostart": False,
    "config_url": DEFAULT_CONFIG_URL,
    "mixed_port": singbox.MIXED_PORT_DEFAULT,
    "selected_profile_id": None,
    "log_level": "info",
}

DEMO = os.environ.get("ZAMN_DEMO", "") not in ("", "0", "false")

CLASH = f"127.0.0.1:{singbox.CLASH_API_PORT}"


def _load_settings() -> dict[str, Any]:
    settings = dict(DEFAULT_SETTINGS)
    try:
        stored = json.loads(settings_path().read_text(encoding="utf-8"))
        settings.update({k: v for k, v in stored.items() if k in DEFAULT_SETTINGS})
    except (OSError, ValueError):
        pass
    return settings


def _save_settings(settings: dict[str, Any]) -> None:
    settings_path().write_text(json.dumps(settings, indent=2), encoding="utf-8")


class AppState:
    """Shared state + connect/disconnect orchestration."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.op_lock = threading.Lock()
        self.state = "disconnected"       # disconnected|connecting|connected|disconnecting|error
        self.error = ""
        self.profile_id: str | None = None
        self.connected_at: float = 0.0
        self.ip_info: dict[str, str] = {}
        self.settings = _load_settings()

        self.meta: dict[str, Any] = {}
        self.profiles: list[Profile] = []
        self.profile_source = "bundled"
        self.profile_updated_at: float = 0.0
        self.profile_error = ""

        self.stats = TrafficStats(CLASH)
        self._intentional_stop = False
        self._core_version = ""
        self._threads: list[threading.Thread] = []

    # ------------------------------------------------------------------
    # Profiles
    # ------------------------------------------------------------------
    def bundled_text(self) -> str:
        path = resource_dir() / "zamn" / "assets" / "bundled_profile.txt"
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            return ""

    def warm_core_info(self) -> None:
        """Resolve the core version once, off the request path."""

        def work() -> None:
            try:
                self._core_version = singbox.core_version()
            except Exception:
                self._core_version = ""

        threading.Thread(target=work, name="core-version", daemon=True).start()

    def load_profiles_initial(self) -> None:
        text = ""
        source = "bundled"
        updated = 0.0
        cache = profile_cache_path()
        try:
            text = cache.read_text(encoding="utf-8")
            source = "cache"
            meta_side = cache.with_suffix(".meta.json")
            try:
                updated = float(
                    json.loads(meta_side.read_text(encoding="utf-8")).get("fetched_at", 0)
                )
            except (OSError, ValueError):
                updated = 0.0
        except OSError:
            pass
        if not text:
            text = self.bundled_text()
            source = "bundled"
        self._apply_profile_text(text, source, updated)
        # kick off an async refresh on startup
        threading.Thread(
            target=self.refresh_profiles, name="profile-refresh", daemon=True
        ).start()

    def _apply_profile_text(
        self, text: str, source: str, updated: float
    ) -> None:
        try:
            meta, profiles = parse_profile_text(text)
        except Exception as exc:
            log.exception("profile parse failed")
            self.profile_error = str(exc)
            return
        with self.lock:
            self.meta = meta
            self.profiles = profiles
            self.profile_source = source
            self.profile_updated_at = updated
            self.profile_error = ""

    def refresh_profiles(self) -> dict[str, Any]:
        url = (self.settings.get("config_url") or DEFAULT_CONFIG_URL).strip()
        try:
            resp = requests.get(
                url,
                timeout=12,
                headers={"User-Agent": f"ZamnVPN/{__version__}"},
            )
            resp.raise_for_status()
            text = resp.text
        except requests.RequestException as exc:
            message = f"config download failed: {exc}"
            log.warning(message)
            with self.lock:
                self.profile_error = message
            return {"ok": False, "error": message}

        now = time.time()
        cache = profile_cache_path()
        try:
            cache.write_text(text, encoding="utf-8")
            cache.with_suffix(".meta.json").write_text(
                json.dumps({"fetched_at": now, "url": url}), encoding="utf-8"
            )
        except OSError:
            pass
        self._apply_profile_text(text, "remote", now)
        log.info("profiles refreshed from %s (%d bytes)", url, len(text))
        return {"ok": True, "count": len(self.profiles)}

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        with self.lock:
            running = singbox.manager.running
            state = self.state
            if state == "connected" and not DEMO and not running:
                state = "error"
            duration = (
                time.time() - self.connected_at if self.state == "connected" else 0
            )
            return {
                "state": state,
                "error": self.error,
                "profile_id": self.profile_id,
                "duration": duration,
                "traffic": self.stats.snapshot(),
                "ip": self.ip_info,
                "core": {
                    "running": running,
                    "pid": singbox.manager.pid,
                    "path": str(singbox.resolve_core() or ""),
                    "available": singbox.resolve_core() is not None,
                    "version": getattr(self, "_core_version", ""),
                },
                "mode": self.settings.get("mode", "tun"),
                "profiles": {
                    "count": len(self.profiles),
                    "supported": len(supported_profiles(self.profiles)),
                    "source": self.profile_source,
                    "updated_at": self.profile_updated_at,
                    "error": self.profile_error,
                    "title": self.meta.get("title", ""),
                },
                "demo": DEMO,
                "version": __version__,
                "admin": system.is_admin(),
            }

    def profile_list(self) -> dict[str, Any]:
        with self.lock:
            return {
                "meta": self.meta,
                "source": self.profile_source,
                "updated_at": self.profile_updated_at,
                "error": self.profile_error,
                "profiles": [p.to_dict() for p in self.profiles],
                "selected": self.settings.get("selected_profile_id"),
            }

    def _selected_profile(self, profile_id: str | None) -> Profile:
        usable = supported_profiles(self.profiles)
        if not usable:
            raise singbox.ConnectError("no supported profiles available")
        wanted = profile_id or self.settings.get("selected_profile_id")
        profile = next((p for p in usable if p.id == wanted), None)
        return profile or usable[0]

    def connect(self, profile_id: str | None = None) -> None:
        if not self.op_lock.acquire(blocking=False):
            raise singbox.ConnectError("another operation is in progress")
        try:
            with self.lock:
                if self.state in ("connecting", "disconnecting"):
                    raise singbox.ConnectError(f"busy ({self.state})")
                self.state = "connecting"
                self.error = ""

            if not self.profiles:
                self.load_profiles_initial()
            profile = self._selected_profile(profile_id)
            with self.lock:
                self.profile_id = profile.id
            self.settings["selected_profile_id"] = profile.id
            _save_settings(self.settings)

            if DEMO:
                time.sleep(1.4)
                with self.lock:
                    self.state = "connected"
                    self.connected_at = time.time()
                    self.ip_info = {
                        "ip": "104.28.194.112",
                        "loc": "US",
                        "colo": "ATL",
                        "warp": "on",
                        "http": "HTTP/2",
                    }
                self.stats.reset()   # totals/duration only; rates come from _start_demo_rates
                self._start_demo_rates()
                return

            account = warp.get_account()
            config, _ = singbox.build_singbox_config(
                self.profiles,
                account,
                mode=self.settings.get("mode", "tun"),
                selected_id=profile.id,
                mixed_port=int(self.settings.get("mixed_port", 2080)),
                log_level=self.settings.get("log_level", "info"),
            )
            singbox.manager.on_exit = self._on_core_exit
            singbox.manager.start(config)

            # wait for the clash API to come up
            deadline = time.time() + 12
            while time.time() < deadline:
                if not singbox.manager.running:
                    raise singbox.ConnectError(
                        singbox.manager.last_error or "core exited during startup"
                    )
                if ping_clash(CLASH):
                    break
                time.sleep(0.25)
            else:
                raise singbox.ConnectError("core control API did not come up")

            if self.settings.get("mode") == "proxy":
                ok = system.set_system_proxy(
                    "127.0.0.1", int(self.settings.get("mixed_port", 2080))
                )
                if not ok:
                    log.warning("system proxy could not be enabled")

            self.stats.start()
            with self.lock:
                self.state = "connected"
                self.connected_at = time.time()
                self.error = ""
                # first IP read (best effort, through the fresh tunnel)
                try:
                    proxy_url = None
                    if self.settings.get("mode") == "proxy":
                        proxy_url = (
                            f"http://127.0.0.1:{self.settings.get('mixed_port', 2080)}"
                        )
                    self.ip_info = system.fetch_trace(proxy_url=proxy_url, timeout=8)
                except Exception:
                    self.ip_info = {}
            self._start_ip_poller()
            log.info("connected with profile %s (%s)", profile.id, profile.name)
        except Exception as exc:
            message = str(exc)
            log.error("connect failed: %s", message)
            self._teardown()
            with self.lock:
                self.state = "error"
                self.error = message
            raise
        finally:
            self.op_lock.release()

    def disconnect(self) -> None:
        if not self.op_lock.acquire(blocking=False):
            raise singbox.ConnectError("another operation is in progress")
        try:
            with self.lock:
                if self.state not in ("connected", "error", "connecting"):
                    self.state = "disconnected"
                    return
                self.state = "disconnecting"
            self._teardown()
            with self.lock:
                self.state = "disconnected"
                self.error = ""
                self.ip_info = {}
            log.info("disconnected")
        finally:
            self.op_lock.release()

    def _teardown(self) -> None:
        self._intentional_stop = True
        try:
            self.stats.stop()
        except Exception:
            pass
        if self.settings.get("mode") == "proxy":
            system.clear_system_proxy()
        try:
            singbox.manager.stop()
        except Exception:
            log.exception("core stop failed")
        self._intentional_stop = False

    def _on_core_exit(self, reason: str) -> None:
        if self._intentional_stop:
            return
        with self.lock:
            if self.state in ("connected", "connecting"):
                self.state = "error"
                self.error = reason
        if self.settings.get("mode") == "proxy":
            system.clear_system_proxy()
        self.stats.stop()

    # ------------------------------------------------------------------
    # Background helpers
    # ------------------------------------------------------------------
    def _start_ip_poller(self) -> None:
        def loop() -> None:
            while True:
                time.sleep(15)
                with self.lock:
                    if self.state != "connected":
                        return
                try:
                    proxy_url = None
                    if self.settings.get("mode") == "proxy":
                        proxy_url = (
                            f"http://127.0.0.1:{self.settings.get('mixed_port', 2080)}"
                        )
                    trace = system.fetch_trace(proxy_url=proxy_url, timeout=6)
                    with self.lock:
                        if self.state == "connected":
                            self.ip_info = trace
                except Exception:
                    pass

        thread = threading.Thread(target=loop, name="ip-poller", daemon=True)
        thread.start()
        self._threads.append(thread)

    def _start_demo_rates(self) -> None:
        def loop() -> None:
            while True:
                time.sleep(1)
                with self.lock:
                    if self.state != "connected" or not DEMO:
                        return
                # simulated rates
                with self.lock:
                    base = random.uniform(0.4e6, 6.5e6)
                    self.stats.rate_down = base
                    self.stats.rate_up = base * random.uniform(0.05, 0.3)
                    self.stats.total_down += int(self.stats.rate_down)
                    self.stats.total_up += int(self.stats.rate_up)

        thread = threading.Thread(target=loop, name="demo-rates", daemon=True)
        thread.start()

    def apply_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        mode_changed = False
        with self.lock:
            for key in (
                "mode",
                "autostart",
                "config_url",
                "mixed_port",
                "log_level",
                "selected_profile_id",
            ):
                if key in patch and patch[key] != self.settings.get(key):
                    if key == "mode" and patch[key] not in ("tun", "proxy"):
                        continue
                    self.settings[key] = patch[key]
                    if key == "mode":
                        mode_changed = True
            _save_settings(self.settings)
        if "autostart" in patch:
            system.set_autostart(bool(self.settings.get("autostart")))
        if mode_changed and self.state == "connected":
            # mode changes need a fresh core instance
            try:
                pid = self.profile_id
                self.disconnect()
                self.connect(pid)
            except Exception as exc:
                log.warning("reconnect after mode change failed: %s", exc)
        return dict(self.settings)


STATE = AppState()


# --------------------------------------------------------------------------
# HTTP routes
# --------------------------------------------------------------------------

def create_app() -> Flask:
    static_dir = resource_dir() / "static"
    app = Flask(
        __name__,
        static_folder=str(static_dir),
        static_url_path="/static",
    )
    app.config["JSON_SORT_KEYS"] = False

    @app.get("/")
    def index():
        return send_from_directory(static_dir, "index.html")

    @app.get("/api/ping")
    def ping():
        return jsonify({"ok": True, "app": "zamnvpn", "version": __version__})

    @app.get("/api/status")
    def status():
        return jsonify(STATE.status())

    @app.get("/api/profiles")
    def profiles():
        return jsonify(STATE.profile_list())

    @app.post("/api/profiles/refresh")
    def refresh():
        result = STATE.refresh_profiles()
        code = 200 if result.get("ok") else 502
        return jsonify(result), code

    @app.post("/api/connect")
    def connect():
        payload = request.get_json(silent=True) or {}
        profile_id = payload.get("profile_id")
        threading.Thread(
            target=_run_connect, args=(profile_id,), daemon=True
        ).start()
        return jsonify({"ok": True, "state": "connecting"})

    @app.post("/api/disconnect")
    def disconnect():
        threading.Thread(target=_run_disconnect, daemon=True).start()
        return jsonify({"ok": True, "state": "disconnecting"})

    @app.get("/api/settings")
    def get_settings():
        return jsonify(dict(STATE.settings))

    @app.post("/api/settings")
    def post_settings():
        payload = request.get_json(silent=True) or {}
        updated = STATE.apply_settings(payload)
        return jsonify(updated)

    @app.post("/api/warp/reset")
    def warp_reset():
        was_connected = STATE.state == "connected"
        if was_connected:
            try:
                STATE.disconnect()
            except Exception:
                pass
        warp.forget_account()
        try:
            warp.get_account()
            return jsonify({"ok": True})
        except warp.WarpRegistrationError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 502

    @app.get("/api/log")
    def get_log():
        app_log = []
        try:
            app_log = (
                (logs_dir() / "app.log")
                .read_text(encoding="utf-8", errors="replace")
                .splitlines()[-60:]
            )
        except OSError:
            pass
        return jsonify(
            {
                "core": singbox.manager.log_tail(80),
                "app": app_log,
                "error": singbox.manager.last_error,
            }
        )

    return app


def _run_connect(profile_id: str | None) -> None:
    try:
        STATE.connect(profile_id)
    except Exception:
        pass  # already recorded in state


def _run_disconnect() -> None:
    try:
        STATE.disconnect()
    except Exception:
        pass


def find_port(preferred: int = 8787, span: int = 15) -> int:
    import socket

    for port in range(preferred, preferred + span):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                # plain bind test: SO_REUSEADDR would silently steal an
                # occupied port on Windows.
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("no free local port found")


def existing_instance(port: int) -> bool:
    try:
        resp = requests.get(
            f"http://127.0.0.1:{port}/api/ping", timeout=1.0
        )
        return resp.status_code == 200 and "zamnvpn" in resp.text
    except requests.RequestException:
        return False
