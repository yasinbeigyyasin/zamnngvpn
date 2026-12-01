"""Localhost HTTP server: serves the HTML/CSS/JS UI and the JSON API."""

from __future__ import annotations

import json
import mimetypes
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict
from urllib.parse import urlparse

from .paths import resource

MAX_BODY = 1 << 20  # 1 MiB

# Methods the UI is allowed to call. Every one must be a Backend method
# taking plain JSON-serialisable arguments.
ALLOWED_METHODS = {
    "get_state",
    "get_logs",
    "get_settings",
    "save_settings",
    "refresh_servers",
    "connect",
    "disconnect",
    "reset_warp",
}


class APIServer:
    def __init__(self, backend: Any) -> None:
        self.backend = backend
        self.ui_dir = resource("ui")
        self.assets_dir = resource("assets")
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port = 0

    @property
    def port(self) -> int:
        return self._port

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._port}/"

    def start(self) -> None:
        handler = _make_handler(self)
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()


def _make_handler(server: APIServer) -> type:
    class Handler(BaseHTTPRequestHandler):
        server_version = "ZamnngVPN"

        # ----------------------------------------------------------- helpers

        def log_message(self, fmt: str, *args: Any) -> None:  # quiet
            pass

        def _send_json(self, code: int, payload: Dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, path: Path) -> None:
            try:
                data = path.read_bytes()
            except OSError:
                self._send_json(404, {"ok": False, "error": "not found"})
                return
            ctype, _ = mimetypes.guess_type(str(path))
            self.send_response(200)
            self.send_header("Content-Type", ctype or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _same_origin_ok(self) -> bool:
            """Reject requests that did not come from our own UI page."""
            host = (self.headers.get("Host") or "").lower()
            if not (host.startswith("127.0.0.1:") or host.startswith("localhost:")):
                return False
            origin = self.headers.get("Origin")
            if origin:
                parsed = urlparse(origin)
                if parsed.hostname not in ("127.0.0.1", "localhost"):
                    return False
                if parsed.port != server.port:
                    return False
            return True

        # ---------------------------------------------------------- dispatch

        def do_GET(self) -> None:  # noqa: N802
            if not self._same_origin_ok():
                self._send_json(403, {"ok": False, "error": "forbidden"})
                return
            parsed = urlparse(self.path)
            raw_path = parsed.path

            if raw_path in ("/", "/index.html"):
                self._send_file(server.ui_dir / "index.html")
                return

            if raw_path.startswith("/assets/"):
                rel = raw_path[len("/assets/"):]
                target = (server.assets_dir / rel).resolve()
                if str(target).startswith(str(server.assets_dir.resolve())) and target.is_file():
                    self._send_file(target)
                else:
                    self._send_json(404, {"ok": False, "error": "not found"})
                return

            # Everything else (css/js) lives under ui/
            rel = raw_path.lstrip("/")
            target = (server.ui_dir / rel).resolve()
            if str(target).startswith(str(server.ui_dir.resolve())) and target.is_file():
                self._send_file(target)
            else:
                self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._same_origin_ok():
                self._send_json(403, {"ok": False, "error": "forbidden"})
                return
            parsed = urlparse(self.path)
            if not parsed.path.startswith("/api/"):
                self._send_json(404, {"ok": False, "error": "not found"})
                return
            method = parsed.path[len("/api/"):]
            if method not in ALLOWED_METHODS:
                self._send_json(404, {"ok": False, "error": f"unknown method: {method}"})
                return

            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length < 0 or length > MAX_BODY:
                self._send_json(413, {"ok": False, "error": "body too large"})
                return
            raw = self.rfile.read(length) if length else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except (ValueError, UnicodeDecodeError):
                self._send_json(400, {"ok": False, "error": "invalid JSON body"})
                return
            if not isinstance(payload, dict):
                self._send_json(400, {"ok": False, "error": "JSON object expected"})
                return
            args = payload.get("args") or []
            if not isinstance(args, list):
                self._send_json(400, {"ok": False, "error": "args must be a list"})
                return

            func: Callable[..., Any] = getattr(server.backend, method)
            try:
                result = func(*args)
            except TypeError as exc:
                self._send_json(400, {"ok": False, "error": f"bad arguments: {exc}"})
                return
            except Exception as exc:  # noqa: BLE001 — never crash the UI
                self._send_json(500, {"ok": False, "error": str(exc)})
                return
            if isinstance(result, dict) and "ok" in result:
                self._send_json(200, result)
            else:
                self._send_json(200, {"ok": True, "data": result})

    return Handler
