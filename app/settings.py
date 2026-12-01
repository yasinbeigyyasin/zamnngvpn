"""User settings and WARP identity persistence."""

from __future__ import annotations

import json
import threading
from typing import Any, Dict

from .paths import data_dir

DEFAULT_PROFILE_URL = (
    "https://raw.githubusercontent.com/hiddify/hiddify-app/"
    "refs/heads/main/test.configs/warp"
)

_DEFAULTS: Dict[str, Any] = {
    "profile_url": DEFAULT_PROFILE_URL,
    "auto_connect": False,
    "selected_server_id": None,
    "log_level": "info",
}


class Store:
    """Tiny thread-safe JSON store backed by a file in the data directory."""

    def __init__(self, filename: str, defaults: Dict[str, Any]) -> None:
        self._path = data_dir() / filename
        self._defaults = defaults
        self._lock = threading.Lock()
        self._data: Dict[str, Any] = dict(defaults)
        self._load()

    def _load(self) -> None:
        try:
            if self._path.exists():
                loaded = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self._data.update(loaded)
        except (OSError, ValueError):
            # Corrupt file: keep defaults, will be rewritten on next save.
            pass

    def _save(self) -> None:
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._path)

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, self._defaults.get(key, default))

    def all(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._data)

    def update(self, values: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            for key, value in values.items():
                if key in self._defaults:
                    self._data[key] = value
            self._save()
            return dict(self._data)


settings = Store("settings.json", _DEFAULTS)

_IDENTITY_DEFAULTS: Dict[str, Any] = {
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

identity_store = Store("identity.json", _IDENTITY_DEFAULTS)
