#!/usr/bin/env python3
"""sing-box config builder tests — run with: python tests/test_config.py"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from zamn.profile_parser import parse_profile_text, supported_profiles  # noqa: E402
from zamn.singbox import build_singbox_config  # noqa: E402
from zamn.warp import WarpAccount  # noqa: E402

BUNDLED = ROOT / "zamn" / "assets" / "bundled_profile.txt"


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def dummy_account() -> WarpAccount:
    import base64

    return WarpAccount(
        private_key=base64.b64encode(b"\x01" * 32).decode(),
        public_key=base64.b64encode(b"\x02" * 32).decode(),
        peer_public_key="bmXOC+F1FxEMF9dyiK2H5/1SUtzH0JuVo51h2wPfgyo=",
        peer_host="162.159.192.1",
        peer_port=2408,
        address_v4="172.16.0.2",
        address_v6="2606:4700:110::abcd",
        client_id="AAEC",           # -> reserved [0, 1, 2]
        mtu=1280,
    )


def load_profiles():
    text = BUNDLED.read_text(encoding="utf-8")
    _, profiles = parse_profile_text(text)
    return profiles, supported_profiles(profiles)


def test_tun_config_structure() -> None:
    profiles, usable = load_profiles()
    config, final = build_singbox_config(
        profiles, dummy_account(), mode="tun", selected_id=usable[0].id
    )
    json.dumps(config)  # serialisable

    # 2 chains x 2 hops
    check(len(config["endpoints"]) == 4, f"endpoints={len(config['endpoints'])}")

    tags = {e["tag"]: e for e in config["endpoints"]}
    entry = f"warp-{usable[0].id}-0"
    second = f"warp-{usable[0].id}-1"
    check(final == entry, f"final should be the entry hop, got {final}")
    check(entry in tags and second in tags, "chain tags missing")
    # chain semantics: entry detours to the second hop, second dials direct
    check(tags[entry].get("detour") == second, "entry hop must detour to hop 1")
    check("detour" not in tags[second], "physical hop must dial direct")

    # reserved bytes from client_id
    check(tags[entry]["peers"][0].get("reserved") == [0, 1, 2], "reserved bytes")
    check(
        tags[entry]["peers"][0]["address"] == "188.114.97.170",
        "pinned profile keeps its endpoint",
    )
    # the second profile uses auto hops -> account endpoint
    auto_entry = tags[f"warp-{usable[1].id}-0"]["peers"][0]
    check(auto_entry["address"] == "162.159.192.1", "auto hop uses account endpoint")
    check(auto_entry["port"] == 2408, "auto hop port")
    check(tags[entry]["private_key"] == dummy_account().private_key, "private key")

    # hiddify MTU fit: physical hop raised to 1440, exit hop stays 1280
    check(tags[second]["mtu"] >= 1440, f"physical mtu={tags[second]['mtu']}")
    check(tags[entry]["mtu"] == 1280, f"exit mtu={tags[entry]['mtu']}")

    # inbounds / route
    inbound_types = [i["type"] for i in config["inbounds"]]
    check("tun" in inbound_types and "mixed" in inbound_types, inbound_types)
    tun = next(i for i in config["inbounds"] if i["type"] == "tun")
    check(tun["auto_route"] is True and tun["strict_route"] is True, "tun routing flags")
    check(config["route"]["final"] == entry, "route final")
    check(config["route"]["auto_detect_interface"] is True, "auto_detect_interface")
    rules = config["route"]["rules"]
    check(any(r.get("action") == "hijack-dns" for r in rules), "dns hijack rule")
    check(any(r.get("ip_is_private") for r in rules), "private ip rule")

    # dns detours into the tunnel
    server = config["dns"]["servers"][0]
    check(server["type"] == "udp" and server["detour"] == entry, "dns detour")
    check(config["dns"]["final"] == server["tag"], "dns final")

    # clash api for stats
    check("clash_api" in config["experimental"], "clash api missing")


def test_proxy_mode_has_no_tun() -> None:
    profiles, usable = load_profiles()
    config, _ = build_singbox_config(
        profiles, dummy_account(), mode="proxy", selected_id=usable[0].id
    )
    types = [i["type"] for i in config["inbounds"]]
    check("tun" not in types, "proxy mode must not create a tun inbound")
    check(types == ["mixed"], types)


def test_specific_hop_endpoint() -> None:
    profiles, usable = load_profiles()
    config, _ = build_singbox_config(
        profiles, dummy_account(), mode="tun", selected_id=usable[0].id
    )
    # first chain pins 188.114.97.170:894 on both hops
    pinned = [
        e for e in config["endpoints"]
        if e["peers"][0]["address"] == "188.114.97.170"
    ]
    check(len(pinned) == 2, f"pinned endpoints={len(pinned)}")
    check(all(e["peers"][0]["port"] == 894 for e in pinned), "pinned port")


def test_second_profile_selection() -> None:
    profiles, usable = load_profiles()
    config, final = build_singbox_config(
        profiles, dummy_account(), mode="tun", selected_id=usable[1].id
    )
    check(final == f"warp-{usable[1].id}-0", f"final={final}")
    check(config["route"]["final"] == final, "route final follows selection")
    # both profiles still present so switching is possible
    check(len(config["endpoints"]) == 4, "both chains present")


def test_error_when_no_profiles() -> None:
    account = dummy_account()
    try:
        build_singbox_config([], account, mode="tun")
    except Exception as exc:
        check("no supported profiles" in str(exc), str(exc))
        return
    raise AssertionError("expected ConnectError for empty profile list")


def main() -> int:
    tests = [
        test_tun_config_structure,
        test_proxy_mode_has_no_tun,
        test_specific_hop_endpoint,
        test_second_profile_selection,
        test_error_when_no_profiles,
    ]
    failed = 0
    for test in tests:
        try:
            test()
            print(f"PASS {test.__name__}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL {test.__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
