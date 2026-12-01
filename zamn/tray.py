"""System tray icon (Windows).  Imported lazily so headless/dev runs work."""

from __future__ import annotations

import logging
import threading
from typing import Callable

log = logging.getLogger("zamn.tray")


def _load_icon_image():
    from PIL import Image

    from zamn.paths import resource_dir

    for candidate in (
        resource_dir() / "assets" / "icon.png",
        resource_dir() / "static" / "icon.png",
    ):
        if candidate.is_file():
            return Image.open(candidate)
    # last resort: a generated solid square
    image = Image.new("RGBA", (64, 64), (13, 18, 32, 255))
    return image


def run_tray(
    *,
    get_state: Callable[[], str],
    on_show: Callable[[], None],
    on_connect: Callable[[], None],
    on_disconnect: Callable[[], None],
    on_quit: Callable[[], None],
) -> None:
    """Block on the tray event loop (must run on the main thread on Windows)."""
    import pystray
    from pystray import Menu, MenuItem

    image = _load_icon_image()

    def connect_item():
        return MenuItem(
            "Connect",
            lambda: threading.Thread(target=on_connect, daemon=True).start(),
            enabled=lambda: get_state() in ("disconnected", "error"),
            default=True,
        )

    def disconnect_item():
        return MenuItem(
            "Disconnect",
            lambda: threading.Thread(target=on_disconnect, daemon=True).start(),
            enabled=lambda: get_state() in ("connected", "connecting"),
        )

    def state_item():
        return MenuItem(
            lambda: f"Status: {get_state()}",
            None,
            enabled=False,
        )

    menu = Menu(
        state_item(),
        MenuItem("Open Zamn VPN", lambda: on_show(), default=False),
        connect_item(),
        disconnect_item(),
        Menu.SEPARATOR,
        MenuItem("Quit", lambda: on_quit()),
    )

    icon = pystray.Icon("zamnvpn", image, "Zamn VPN", menu)
    icon.run()
