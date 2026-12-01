"""Write a sample sing-box config so CI can validate it with `sing-box check`.

Usage:  python scripts/gen_sample_config.py [output-path]
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("ZAMNNGVPN_DATA_DIR", tempfile.mkdtemp(prefix="zamnng-gen-"))

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from app.engine import build_singbox_config  # noqa: E402
from app.profile import parse_profile  # noqa: E402

FAKE_IDENTITY = {
    "device_id": "ci-device",
    "private_key": "4G3b0mQ0kR7v9cL2xJ8pW5tY1nF6hD3sQaZbCeUgViO=",
    "address_v4": "172.16.0.2",
    "address_v6": "2606:4700:110:8f72::",
    "peer_public_key": "bmXOC+F1FxEMF9dyiK2H5/1SUtzH0JuVo51h2wPfgyo=",
    "endpoint": "engage.cloudflareclient.com:2408",
    "client_id": "AQID",
    "license": "ci-license",
}


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("sample-config.json")
    fixture = (REPO_ROOT / "tests" / "fixtures" / "warp").read_text(encoding="utf-8")
    profile = parse_profile(fixture)
    warp = next(s for s in profile.servers if s.supported)
    config = build_singbox_config(warp, FAKE_IDENTITY)
    out.write_text(json.dumps(config, indent=2), encoding="utf-8")
    print(f"wrote {out} (server: {warp.name} -> {warp.endpoint})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
