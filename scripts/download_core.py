#!/usr/bin/env python3
"""Download the sing-box core into ./core/ (used by CI and local dev).

Examples:
    python scripts/download_core.py                       # for this machine
    python scripts/download_core.py --platform windows-amd64
"""

from __future__ import annotations

import argparse
import io
import os
import stat
import sys
import urllib.request
import zipfile
from pathlib import Path

DEFAULT_VERSION = os.environ.get("SINGBOX_VERSION", "1.14.7")
REPO = "SagerNet/sing-box"


def platform_tag(requested: str | None) -> str:
    if requested:
        return requested
    import platform as pf

    machine = pf.machine().lower()
    arch = {"amd64": "amd64", "x86_64": "amd64", "arm64": "arm64", "aarch64": "arm64"}.get(
        machine, "amd64"
    )
    if os.name == "nt":
        return f"windows-{arch}"
    if sys.platform == "darwin":
        return f"darwin-{arch}"
    return f"linux-{arch}"


def download(url: str, timeout: float = 120.0) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "zamnvpn-build/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        return resp.read()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", default=DEFAULT_VERSION)
    parser.add_argument("--platform", default=None, help="e.g. windows-amd64")
    parser.add_argument("--out", default="core")
    args = parser.parse_args()

    plat = platform_tag(args.platform)
    version = args.version.lstrip("v")
    asset = f"sing-box-{version}-{plat}.zip"
    url = f"https://github.com/{REPO}/releases/download/v{version}/{asset}"
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    binary = "sing-box.exe" if plat.startswith("windows") else "sing-box"
    target = out_dir / binary
    print(f"downloading {url}")
    try:
        blob = download(url)
    except Exception as exc:  # noqa: BLE001 - surfaced to CI
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        member = None
        for name in zf.namelist():
            if name.endswith("/" + binary) or name == binary:
                member = name
                break
        if member is None:
            print(f"ERROR: {binary} not found in archive", file=sys.stderr)
            return 1
        data = zf.read(member)

    target.write_bytes(data)
    mode = target.stat().st_mode
    target.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"saved {target} ({len(data)} bytes)")

    # quick sanity check
    import subprocess

    try:
        out = subprocess.run(
            [str(target), "version"], capture_output=True, text=True, timeout=30
        )
        print((out.stdout or out.stderr).strip())
    except Exception as exc:  # noqa: BLE001
        print(f"warning: could not run core: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
