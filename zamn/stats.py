"""Live traffic statistics from sing-box's clash API."""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

import requests

log = logging.getLogger("zamn.stats")


class TrafficStats:
    """Polls ``GET /traffic`` on the clash API and accumulates totals."""

    def __init__(self, controller: str, secret: str = "") -> None:
        self._base = f"http://{controller}"
        self._secret = secret
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.rate_up = 0.0
        self.rate_down = 0.0
        self.total_up = 0
        self.total_down = 0
        self.started_at = 0.0

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._secret}"} if self._secret else {}

    def reset(self) -> None:
        with self._lock:
            self.rate_up = 0.0
            self.rate_down = 0.0
            self.total_up = 0
            self.total_down = 0
            self.started_at = time.time()

    def start(self) -> None:
        self.stop()
        self.reset()
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="traffic-stats", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=3)
        self._thread = None
        with self._lock:
            self.rate_up = 0.0
            self.rate_down = 0.0

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            duration = time.time() - self.started_at if self.started_at else 0
            return {
                "up": self.rate_up,
                "down": self.rate_down,
                "total_up": self.total_up,
                "total_down": self.total_down,
                "duration": duration,
            }

    def _loop(self) -> None:
        session = requests.Session()
        while not self._stop.is_set():
            line = None
            try:
                with session.get(
                    f"{self._base}/traffic",
                    headers=self._headers(),
                    stream=True,
                    timeout=(2, 3),
                ) as resp:
                    if resp.status_code != 200:
                        time.sleep(1.5)
                        continue
                    for chunk in resp.iter_lines(decode_unicode=True):
                        if chunk:
                            line = chunk
                            break
            except requests.RequestException:
                time.sleep(1.5)
                continue
            if not line:
                time.sleep(0.5)
                continue
            try:
                data = json.loads(line)
                up = float(data.get("up", 0))
                down = float(data.get("down", 0))
            except (ValueError, TypeError):
                continue
            with self._lock:
                self.rate_up = up
                self.rate_down = down
                # /traffic emits roughly one sample per second
                self.total_up += int(up)
                self.total_down += int(down)
            # keep the cadence near 1s
            self._stop.wait(1.0)


def clash_request(
    controller: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    secret: str = "",
    timeout: float = 4.0,
) -> Any:
    url = f"http://{controller}{path}"
    headers = {"Authorization": f"Bearer {secret}"} if secret else {}
    resp = requests.request(
        method, url, json=payload, headers=headers, timeout=timeout
    )
    resp.raise_for_status()
    if not resp.content:
        return None
    try:
        return resp.json()
    except ValueError:
        return resp.text


def ping_clash(controller: str, secret: str = "", timeout: float = 1.0) -> bool:
    try:
        clash_request(controller, "/version", secret=secret, timeout=timeout)
        return True
    except requests.RequestException:
        return False


def switch_proxy(controller: str, tag: str, secret: str = "") -> bool:
    """Move the (selector) outbound ``proxy`` to ``tag`` via the clash API."""
    try:
        clash_request(
            controller,
            "/proxies/proxy",
            method="PUT",
            payload={"name": tag},
            secret=secret,
        )
        return True
    except requests.RequestException:
        return False
