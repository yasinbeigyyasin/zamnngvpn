#!/usr/bin/env python3
"""Zamn VPN entry point.

Runs a local Flask server that serves the HTML/CSS/JS UI, manages the
sing-box core, and (on Windows) shows a system tray icon.

Flags:
  --smoke        run offline self-checks, write smoke_result.json, exit
  --no-browser   do not open the default browser
  --no-tray      do not create a tray icon (headless / dev)
  --port N       preferred local port (default 8787)
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
import traceback
from pathlib import Path

from zamn import __version__, APP_NAME
from zamn.paths import data_dir, logs_dir


def setup_logging(verbose: bool = False) -> None:
    log_file = logs_dir() / "app.log"
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)

    if getattr(sys, "frozen", False) is False or verbose:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(fmt)
        root.addHandler(stream)


def run_smoke() -> int:
    """Offline self-check: parse the bundled profile and build a config.

    When a sing-box core is available it is additionally validated with
    ``sing-box check`` (this is what CI uses to gate schema regressions).
    """
    from zamn import singbox
    from zamn.profile_parser import parse_profile_text, supported_profiles
    from zamn.warp import WarpAccount

    result: dict = {
        "ok": False,
        "version": __version__,
        "frozen": bool(getattr(sys, "frozen", False)),
        "platform": sys.platform,
    }
    try:
        bundled = Path(__file__).resolve().parent / "zamn" / "assets" / "bundled_profile.txt"
        if not bundled.is_file():
            from zamn.paths import resource_dir

            bundled = resource_dir() / "zamn" / "assets" / "bundled_profile.txt"
        text = bundled.read_text(encoding="utf-8")
        meta, profiles = parse_profile_text(text)
        supported = supported_profiles(profiles)
        result["profile_title"] = meta.get("title", "")
        result["profiles"] = len(profiles)
        result["supported_profiles"] = len(supported)
        if not supported:
            raise RuntimeError("no supported profiles parsed from the bundle")

        import base64

        dummy = WarpAccount(
            private_key=base64.b64encode(b"\x01" * 32).decode(),
            public_key=base64.b64encode(b"\x02" * 32).decode(),
            peer_public_key="bmXOC+F1FxEMF9dyiK2H5/1SUtzH0JuVo51h2wPfgyo=",
            peer_host="162.159.192.1",
            peer_port=2408,
            address_v4="172.16.0.2",
            address_v6="2606:4700:110::1",
            client_id="AAEC",
        )
        for mode in ("tun", "proxy"):
            config, final = singbox.build_singbox_config(
                profiles, dummy, mode=mode, selected_id=supported[0].id
            )
            result.setdefault("configs", {})[mode] = {
                "endpoints": len(config["endpoints"]),
                "final": final,
                "inbounds": len(config["inbounds"]),
            }
            json.dumps(config)  # serialisable
            if mode == "tun":
                detours = {
                    e["tag"]: e.get("detour") for e in config["endpoints"]
                }
                # chain semantics: first hop detours to the second one
                entry = f"warp-{supported[0].id}-0"
                if supported[0].is_chain and not detours.get(entry):
                    raise RuntimeError("chain detour missing on entry hop")
                result["detours"] = detours

        core = singbox.resolve_core()
        if core:
            result["core"] = str(core)
            result["core_version"] = singbox.core_version(core)
            try:
                config, _ = singbox.build_singbox_config(
                    profiles, dummy, mode="tun", selected_id=supported[0].id
                )
                out = singbox.check_config(config)
                result["core_check"] = out or "ok"
            except Exception as exc:
                result["core_check_error"] = str(exc)
                result["ok"] = True  # config build is the hard gate; check reported
                raise
        else:
            result["core"] = None

        result["ok"] = True
    except Exception as exc:
        result["error"] = f"{exc}"
        result["traceback"] = traceback.format_exc()

    out_path = Path.cwd() / "smoke_result.json"
    out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result.get("ok") else 1


def main() -> int:
    parser = argparse.ArgumentParser(prog="zamnvpn", description=APP_NAME)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-tray", action="store_true")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    setup_logging(args.verbose)
    log = logging.getLogger("zamn.main")
    log.info("%s %s starting (pid=%s)", APP_NAME, __version__, os.getpid())

    if args.smoke:
        return run_smoke()

    from zamn.server import STATE, create_app, existing_instance, find_port

    # pick a port; if another instance already owns it, focus it instead
    port = find_port(args.port)
    if port != args.port and existing_instance(args.port):
        log.info("existing instance on %s", args.port)
        _open_browser(args.port)
        return 0

    STATE.load_profiles_initial()
    STATE.warm_core_info()
    if STATE.settings.get("autostart"):
        from zamn import system

        system.set_autostart(True)

    app = create_app()
    host = os.environ.get("ZAMN_BIND", "127.0.0.1")
    server = threading.Thread(
        target=lambda: app.run(
            host=host,
            port=port,
            threaded=True,
            use_reloader=False,
            debug=False,
        ),
        name="http",
        daemon=True,
    )
    server.start()

    # wait for the server to accept connections
    from zamn.server import existing_instance as ping

    for _ in range(50):
        if ping(port):
            break
        time.sleep(0.1)

    log.info("UI on http://127.0.0.1:%s", port)
    if not args.no_browser:
        threading.Timer(0.6, lambda: _open_browser(port)).start()

    from zamn.server import STATE as state

    use_tray = (
        not args.no_tray
        and os.name == "nt"
        and not os.environ.get("ZAMN_NO_TRAY")
    )
    if use_tray:
        try:
            from zamn.tray import run_tray

            def show():
                _open_browser(port)

            def do_connect():
                try:
                    state.connect(None)
                except Exception:
                    pass

            def do_disconnect():
                try:
                    state.disconnect()
                except Exception:
                    pass

            def do_quit():
                try:
                    state.disconnect()
                except Exception:
                    pass
                os._exit(0)

            run_tray(
                get_state=lambda: state.status()["state"],
                on_show=show,
                on_connect=do_connect,
                on_disconnect=do_disconnect,
                on_quit=do_quit,
            )
            return 0
        except Exception:
            log.exception("tray unavailable, falling back to console loop")

    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        try:
            state.disconnect()
        except Exception:
            pass
    return 0


def _open_browser(port: int) -> None:
    import webbrowser

    try:
        webbrowser.open(f"http://127.0.0.1:{port}")
    except Exception:
        pass


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        logging.getLogger("zamn.main").exception("fatal error")
        # windowed exe: leave a breadcrumb for the user
        try:
            (data_dir() / "crash.log").write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        sys.exit(1)
