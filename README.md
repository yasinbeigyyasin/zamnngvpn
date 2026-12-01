# Zamn VPN 🛡️

[![Build Windows EXE](https://github.com/yasinbeigyyasin/zamnngvpn/actions/workflows/build.yml/badge.svg)](https://github.com/yasinbeigyyasin/zamnngvpn/actions/workflows/build.yml)
[![Latest release](https://img.shields.io/github/v/release/yasinbeigyyasin/zamnngvpn?label=download)](https://github.com/yasinbeigyyasin/zamnngvpn/releases/latest)

A **Windows VPN client** written in **Python** with an **HTML/CSS/JS** interface, powered by the
[sing-box](https://github.com/SagerNet/sing-box) core and the WARP/Psiphon test subscription from
[hiddify-app](https://raw.githubusercontent.com/hiddify/hiddify-app/refs/heads/main/test.configs/warp).

**⬇ Download [`ZamnVPN.exe`](https://github.com/yasinbeigyyasin/zamnngvpn/releases/latest)**
— built automatically by **GitHub Actions** on every push (and attached to each `v*` release).

---

## Features

- **Modern web UI** — dark dashboard with a power button, live speed/total counters, public IP +
  WARP badge, profile cards, settings and a log viewer. Served locally by Flask, no internet
  required for the UI itself.
- **Uses the Hiddify WARP config** — the profile from
  `test.configs/warp` is downloaded, parsed and turned into real tunnels:
  - `warp://` share links (including `->` **chains** with hiddify's exact semantics:
    hop *i* dials through hop *i+1*, the first hop is the traffic entry point)
  - commented-out entries are ignored, `psiphon://` entries are listed but marked unsupported
    (the Psiphon core is not bundled).
- **Cloudflare WARP registration built in** — a fresh X25519 device is registered with
  Cloudflare's client API (wgcf-compatible: `reserved` = first 3 bytes of `client_id`), cached
  per user, re-registerable from the UI.
- **Two modes**
  - **TUN (full device)** — system-wide VPN with `auto_route` + `strict_route`, DNS hijacked
    into the tunnel (administrator rights requested via the exe manifest).
  - **System proxy** — local HTTP/SOCKS5 (`mixed` inbound) + Windows proxy registry.
- **Warp-in-Warp MTU fitting** — replicates hiddify-core's `fitWireGuardInWireGuard` rules so
  nested WireGuard tunnels actually pass traffic (physical hop raised to 1440, exit hop fitted).
- **Live stats** — traffic is read from sing-box's clash API (`/traffic`) and integrated into
  session totals.
- **System tray** — close the window and keep running in the tray (Windows).
- **Autostart with Windows** — one toggle in Settings (HKCU `Run` key).

## Repository layout

```
main.py                  entry point (--smoke, --no-browser, --no-tray, --port)
zamn/
  profile_parser.py      Hiddify subscription parser (headers, comments, warp:// chains)
  warp.py                Cloudflare WARP device registration
  singbox.py             sing-box v1.14 config builder + process manager
  server.py              Flask REST API + connection state machine
  system.py              Windows proxy/autostart/admin + Cloudflare trace
  stats.py               clash-API traffic accumulator
  tray.py                pystray system tray
  assets/bundled_profile.txt   offline fallback copy of the upstream config
static/                  index.html · style.css · app.js · icon.png
assets/                  icon.png · icon.ico (exe icon)
scripts/download_core.py downloads sing-box for the build machine
build.spec               PyInstaller spec (single-file ZamnVPN.exe, uac_admin)
version_info.txt         Windows version resource
tests/                   parser + config-builder tests (no network needed)
.github/workflows/build.yml   GitHub Actions: test → build → artifact/release
```

## How it works

```
UI (HTML/CSS/JS)  ←fetch→  Flask API (127.0.0.1:8787)
                              │
                              ├─ parse subscription (warp:// chains)
                              ├─ register WARP device (Cloudflare API)
                              ├─ build sing-box JSON (endpoints + detours + TUN)
                              └─ spawn/monitor sing-box.exe
                                       │
                                       ├─ clash API 127.0.0.1:9097  → live stats
                                       └─ TUN adapter / local mixed proxy → internet
```

Generated config highlights (sing-box **1.14** schema):

- WireGuard lives in **`endpoints`** (the legacy wireguard outbound was removed upstream);
  `detour` on an endpoint is how the warp-in-warp chain is expressed.
- DNS uses the **new transport format** (`{"type": "udp", "detour": "<entry>"}`) so resolution
  happens inside the tunnel, with `hijack-dns` for captured queries.
- Route rules use rule **actions** (`route`, `hijack-dns`), `auto_detect_interface` is on so the
  core binds the physical interface and cannot loop.

## Build the .exe with GitHub Actions

The workflow [`.github/workflows/build.yml`](.github/workflows/build.yml) runs on every push:

1. **test** (ubuntu): parser tests, config-builder tests, offline smoke check.
2. **build** (windows-latest):
   - downloads **sing-box `v1.14.7`** (`scripts/download_core.py`),
   - runs `python main.py --smoke`, which validates the generated config with the **real
     `sing-box check`**,
   - builds `dist/ZamnVPN.exe` with **PyInstaller** (single file, windowed, `uac_admin`
     manifest → requests elevation for TUN mode),
   - runs the packaged exe's own `--smoke` test,
   - uploads the exe as an artifact and attaches it to a **GitHub Release** when you push a
     tag like `v1.0.0`.

Manual dispatch is available too (*Actions → Build Windows EXE → Run workflow*).

## Build locally (Windows)

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt pyinstaller
python scripts/download_core.py --platform windows-amd64   # puts sing-box.exe in .\core\
python main.py --smoke                                     # validates against the real core
pyinstaller build.spec --noconfirm
# → dist\ZamnVPN.exe
```

## Run from source (dev)

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
python scripts/download_core.py        # optional: real connectivity needs the core
python main.py --no-tray               # opens http://127.0.0.1:8787
ZAMN_DEMO=1 python main.py             # UI demo mode (no core, simulated traffic)
```

## Tests

```bash
python tests/test_parser.py     # subscription parsing (bundled profile)
python tests/test_config.py     # sing-box config structure, chain detours, MTU fit
python main.py --smoke          # offline end-to-end self check
```

## API (local only)

| Method | Path                    | Purpose                                   |
|--------|-------------------------|-------------------------------------------|
| GET    | `/api/status`           | state, traffic, IP, core, profile summary  |
| GET    | `/api/profiles`         | parsed subscription entries               |
| POST   | `/api/profiles/refresh` | re-download the subscription              |
| POST   | `/api/connect`          | connect (async, body: `profile_id?`)      |
| POST   | `/api/disconnect`       | disconnect                                |
| GET    | `/api/settings`         | settings                                  |
| POST   | `/api/settings`         | update mode / autostart / config URL      |
| POST   | `/api/warp/reset`       | re-register the WARP device               |
| GET    | `/api/log`              | app + sing-box log tails                  |

## Notes & limitations

- **Psiphon** links in the subscription are shown as *unsupported* — only the WARP profiles
  connect in this build.
- TUN mode needs administrator rights; the exe requests elevation through its manifest.
- The WARP registration talks to `api.cloudflareclient.com` (same contract as wgcf); the device
  record is stored in `%LOCALAPPDATA%\ZamnVPN\warp_account.json`.
- This project is for educational/personal use; review the code before running it elevated.

## License

Use and modify freely for personal projects.
