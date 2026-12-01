# ZamnngVPN

[![Build Windows EXE](https://github.com/yasinbeigyyasin/zamnngvpn/actions/workflows/build-windows.yml/badge.svg)](https://github.com/yasinbeigyyasin/zamnngvpn/actions/workflows/build-windows.yml)

A Windows VPN application written in **Python** with an **HTML / CSS / JS** user
interface. It consumes the Hiddify WARP profile

```
https://raw.githubusercontent.com/hiddify/hiddify-app/refs/heads/main/test.configs/warp
```

parses the `warp://` servers inside it, registers a Cloudflare WARP identity,
and tunnels all system traffic through the [sing-box](https://github.com/SagerNet/sing-box)
core (WireGuard / WARP over a TUN interface).

The Windows `.exe` is built automatically by **GitHub Actions**.

## Features

- 🖥️ Native desktop window (pywebview / WebView2) with a dark HTML/CSS/JS UI
- 📄 Fetches & parses the Hiddify profile above — title, metadata and every
  active `warp://` entry (disabled `#` lines are ignored)
- 🔗 understands chained entries (`hop1 -> hop2`) and connects through the
  entry hop
- ☁️ One-click Cloudflare WARP device registration (stored locally, reused
  between sessions)
- 🛡️ Full-tunnel TUN mode via sing-box with `auto_route` + `strict_route`
  (no DNS leaks on Windows), DNS resolved through the tunnel
- 📡 Live status: connection state, public IP, uptime, engine logs
- ⚙️ Settings: profile URL, auto-connect, WARP identity reset
- 📦 Single self-contained `ZamnngVPN.exe` (admin manifest, bundled UI + core)

> **Notes**
> - The `psiphon://auto/` entry of the profile is listed but disabled —
>   Psiphon requires a separate core that is not part of this build.
> - Chained `warp-in-warp` profiles connect through their first hop (a normal
>   WARP tunnel); full nested chaining is not implemented.
> - Not affiliated with Cloudflare, Hiddify, or sing-box.

## Requirements

- Windows 10/11 x64 (WebView2 runtime — preinstalled on Windows 11)
- Administrator privileges on launch (required to create the TUN interface)

## Download

**[⬇ ZamnngVPN.exe (v0.1.0, 43 MB)](https://github.com/yasinbeigyyasin/zamnngvpn/releases/download/v0.1.0/ZamnngVPN.exe)**

Or grab the newest build from *Actions → Build Windows EXE* → artifacts.

## Run from source

```bash
pip install -r requirements.txt
python main.py
```

On first connect the app downloads the sing-box core automatically (it is
bundled into the `.exe` by CI). Data lives in `%LOCALAPPDATA%\ZamnngVPN`.

## Tests

```bash
python -m unittest discover -s tests -v
```

The suite is fully offline: profile parsing, sing-box config generation,
WARP key format, and the local HTTP API.

## Build the .exe (GitHub Actions)

Push to the repository (or run the **Build Windows EXE** workflow manually).
The workflow:

1. runs the offline test suite on Linux
2. downloads `sing-box` **v1.14.7** (Windows x64) into `core/`
3. validates a generated config with `sing-box check`
4. packages everything with PyInstaller into `ZamnngVPN.exe`
   (`uac_admin` manifest → the exe requests elevation automatically)
5. uploads the executable as a build artifact; tag pushes (`v*`)
   additionally attach it to a GitHub Release

Local equivalent:

```bash
pip install -r requirements.txt pyinstaller
# optional: place sing-box.exe + wintun.dll into ./core/ first
pyinstaller build.spec --noconfirm
```

## Architecture

```
main.py                 entry point: HTTP server + pywebview window
app/
  api.py                Backend facade (settings, profile, engine)
  server.py             localhost JSON API + static file server (UI)
  profile.py            fetch/parse Hiddify profile (warp://, psiphon://)
  warp.py               Cloudflare WARP registration (X25519 keys)
  engine.py             sing-box config builder + process manager
  settings.py           persisted settings & WARP identity
  paths.py              bundled resources / data directory
ui/                     index.html + css/style.css + js/app.js
assets/                 icon.png / icon.ico
scripts/                sample config generator (CI validation)
.github/workflows/      build-windows.yml → test, build, artifact, release
```

The UI talks to Python over a JSON API on `http://127.0.0.1:<random-port>/`
(same-origin only; foreign origins are rejected).

## License

MIT — see [LICENSE](LICENSE).
