"""ZamnngVPN entry point: starts the local API server and opens the UI."""

from __future__ import annotations

import sys
import threading


def main() -> int:
    from app.api import Backend
    from app.server import APIServer

    backend = Backend()
    server = APIServer(backend)
    server.start()
    backend.start()
    url = server.url
    print(f"ZamnngVPN UI at {url}")

    exit_code = 0
    try:
        import webview  # type: ignore

        webview.create_window(
            "ZamnngVPN",
            url,
            width=1120,
            height=740,
            min_size=(940, 620),
            background_color="#0b0f1a",
        )
        webview.start(debug=False)
    except Exception as exc:  # noqa: BLE001 — webview unavailable → browser fallback
        print(f"Window unavailable ({exc}); opening the default browser instead.")
        try:
            import webbrowser

            webbrowser.open(url)
            threading.Event().wait()
        except KeyboardInterrupt:
            exit_code = 0
    finally:
        backend.shutdown()
        server.stop()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
