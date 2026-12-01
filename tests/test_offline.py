"""Offline tests: profile parsing, sing-box config generation, HTTP API.

Run with:  python -m unittest discover -s tests -v
These never touch the network.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

# Run against a temporary data directory so tests never touch real user data.
os.environ["ZAMNNGVPN_DATA_DIR"] = tempfile.mkdtemp(prefix="zamnng-test-")

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from app.profile import parse_profile  # noqa: E402
from app.engine import build_singbox_config, split_host_port  # noqa: E402
from app.warp import generate_keypair  # noqa: E402

FIXTURE = (REPO_ROOT / "tests" / "fixtures" / "warp").read_text(encoding="utf-8")

# A real 32-byte X25519 key so `sing-box check` accepts the generated config.
_FAKE_PRIVATE_KEY, _ = generate_keypair()

FAKE_IDENTITY = {
    "device_id": "test-device",
    "private_key": _FAKE_PRIVATE_KEY,
    "address_v4": "172.16.0.2",
    "address_v6": "2606:4700:110:8f72::",
    "peer_public_key": "bmXOC+F1FxEMF9dyiK2H5/1SUtzH0JuVo51h2wPfgyo=",
    "endpoint": "engage.cloudflareclient.com:2408",
    "client_id": "AQID",  # base64 of [1, 2, 3]
    "license": "test-license",
}


class TestProfileParser(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = parse_profile(FIXTURE)

    def test_title_decoded(self) -> None:
        self.assertIn("Warp", self.profile.title)
        self.assertIn("Psiphon", self.profile.title)

    def test_update_interval(self) -> None:
        self.assertEqual(self.profile.update_interval, 24)

    def test_active_entries_only(self) -> None:
        # 1 psiphon + 2 warp chains; all commented entries must be ignored.
        self.assertEqual(len(self.profile.servers), 3)
        types = [s.type for s in self.profile.servers]
        self.assertEqual(types, ["psiphon", "warp", "warp"])

    def test_psiphon_unsupported(self) -> None:
        psiphon = self.profile.servers[0]
        self.assertFalse(psiphon.supported)
        self.assertEqual(psiphon.host, "auto")

    def test_warp_explicit_endpoint(self) -> None:
        warp = self.profile.servers[1]
        self.assertTrue(warp.supported)
        self.assertTrue(warp.chained)
        self.assertEqual(warp.host, "188.114.97.170")
        self.assertEqual(warp.port, 894)
        self.assertEqual(warp.endpoint, "188.114.97.170:894")
        self.assertEqual(warp.name, "warp_in_warp")

    def test_warp_auto_endpoint(self) -> None:
        warp = self.profile.servers[2]
        self.assertTrue(warp.supported)
        self.assertTrue(warp.chained)
        self.assertEqual(warp.host, "auto")
        self.assertIsNone(warp.port)
        self.assertEqual(warp.name, "WarpInWarp✅")

    def test_ids_unique(self) -> None:
        ids = [s.id for s in self.profile.servers]
        self.assertEqual(len(ids), len(set(ids)))


class TestSingboxConfig(unittest.TestCase):
    def test_explicit_endpoint(self) -> None:
        profile = parse_profile(FIXTURE)
        warp = profile.servers[1]
        conf = build_singbox_config(warp, FAKE_IDENTITY)

        wg = conf["endpoints"][0]
        self.assertEqual(wg["type"], "wireguard")
        self.assertEqual(wg["private_key"], FAKE_IDENTITY["private_key"])
        self.assertIn("172.16.0.2/32", wg["address"])
        self.assertIn("2606:4700:110:8f72::/128", wg["address"])

        peer = wg["peers"][0]
        self.assertEqual(peer["address"], "188.114.97.170")
        self.assertEqual(peer["port"], 894)
        self.assertEqual(peer["public_key"], FAKE_IDENTITY["peer_public_key"])
        self.assertIn("0.0.0.0/0", peer["allowed_ips"])
        # reserved comes from the registration client_id ([1, 2, 3])
        self.assertEqual(peer["reserved"], [1, 2, 3])

        tun = conf["inbounds"][0]
        self.assertEqual(tun["type"], "tun")
        self.assertTrue(tun["auto_route"])
        self.assertTrue(tun["strict_route"])
        self.assertEqual(conf["route"]["final"], "warp")
        self.assertEqual(conf["dns"]["servers"][0]["detour"], "warp")

    def test_auto_endpoint_uses_identity(self) -> None:
        profile = parse_profile(FIXTURE)
        warp = profile.servers[2]
        conf = build_singbox_config(warp, FAKE_IDENTITY)
        peer = conf["endpoints"][0]["peers"][0]
        self.assertEqual(peer["address"], "engage.cloudflareclient.com")
        self.assertEqual(peer["port"], 2408)

    def test_split_host_port(self) -> None:
        self.assertEqual(split_host_port("1.2.3.4:894"), ("1.2.3.4", 894))
        self.assertEqual(split_host_port("engage.cloudflareclient.com"), ("engage.cloudflareclient.com", 2408))
        self.assertEqual(split_host_port("[2606:4700::1]:2408"), ("2606:4700::1", 2408))

    def test_serialisable(self) -> None:
        profile = parse_profile(FIXTURE)
        conf = build_singbox_config(profile.servers[1], FAKE_IDENTITY)
        json.dumps(conf)  # must not raise


class TestWarpKeys(unittest.TestCase):
    def test_keypair_format(self) -> None:
        priv, pub = generate_keypair()
        import base64

        for key in (priv, pub):
            raw = base64.b64decode(key)
            self.assertEqual(len(raw), 32)
        self.assertNotEqual(priv, pub)

    def test_warp_peer_key_is_valid_32_byte_base64(self) -> None:
        # Regression: an off-by-one typo here made `sing-box check` fail in CI.
        import base64

        from app.warp import WARP_PEER_PUBLIC_KEY

        self.assertEqual(len(WARP_PEER_PUBLIC_KEY), 44)
        self.assertEqual(len(base64.b64decode(WARP_PEER_PUBLIC_KEY, validate=True)), 32)

    def test_reserved_from_client_id(self) -> None:
        from app.warp import client_id_to_reserved

        self.assertEqual(client_id_to_reserved("AQID"), [1, 2, 3])
        self.assertIsNone(client_id_to_reserved(None))
        self.assertIsNone(client_id_to_reserved("not-valid!!"))


class TestHttpApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from app.api import Backend
        from app.server import APIServer

        cls.backend = Backend()
        cls.server = APIServer(cls.backend)
        cls.server.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.stop()

    def _post(self, path: str, payload: dict | None = None, origin_ok: bool = True):
        url = f"http://127.0.0.1:{self.server.port}{path}"
        data = json.dumps(payload if payload is not None else {}).encode()
        req = urllib.request.Request(
            url, data=data, headers={"Content-Type": "application/json"}
        )
        if not origin_ok:
            req.add_header("Origin", "https://evil.example")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            body = exc.read().decode()
            try:
                return exc.code, json.loads(body)
            except ValueError:
                return exc.code, {"raw": body}

    def _get(self, path: str):
        url = f"http://127.0.0.1:{self.server.port}{path}"
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status, resp.read()

    def test_serves_index(self) -> None:
        status, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"ZamnngVPN", body)

    def test_serves_css_and_js(self) -> None:
        status, body = self._get("/css/style.css")
        self.assertEqual(status, 200)
        self.assertIn(b"--accent", body)
        status, body = self._get("/js/app.js")
        self.assertEqual(status, 200)
        self.assertIn(b"get_state", body)

    def test_get_state(self) -> None:
        status, res = self._post("/api/get_state", {})
        self.assertEqual(status, 200)
        self.assertTrue(res.get("ok", True))
        payload = res.get("data", res)
        self.assertIn("status", payload)
        self.assertIn("servers", payload)

    def test_get_logs(self) -> None:
        status, res = self._post("/api/get_logs", {})
        self.assertEqual(status, 200)
        self.assertIsInstance(res.get("data"), list)

    def test_settings_roundtrip(self) -> None:
        status, res = self._post("/api/save_settings", {"args": [{"auto_connect": False}]})
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])
        status, res = self._post("/api/get_settings", {})
        self.assertEqual(status, 200)
        self.assertIn("profile_url", res["data"])

    def test_connect_without_servers_fails_gracefully(self) -> None:
        status, res = self._post("/api/connect", {"args": []})
        self.assertEqual(status, 200)
        self.assertFalse(res["ok"])
        self.assertIn("error", res)

    def test_unknown_method(self) -> None:
        status, res = self._post("/api/not_a_method", {})
        self.assertEqual(status, 404)
        self.assertFalse(res["ok"])

    def test_rejects_foreign_origin(self) -> None:
        status, res = self._post("/api/get_state", {}, origin_ok=False)
        self.assertEqual(status, 403)

    def test_parse_via_backend(self) -> None:
        result = self.backend.parse_text(FIXTURE)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["servers"]), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
