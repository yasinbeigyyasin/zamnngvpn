#!/usr/bin/env python3
"""Parser tests — run with: python tests/test_parser.py"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from zamn.profile_parser import (  # noqa: E402
    parse_entry,
    parse_profile_text,
    supported_profiles,
)

BUNDLED = ROOT / "zamn" / "assets" / "bundled_profile.txt"


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def test_bundled_profile() -> None:
    text = BUNDLED.read_text(encoding="utf-8")
    meta, profiles = parse_profile_text(text)

    check("title" in meta, "profile title header missing")
    check("Warp" in meta["title"] or "warp" in meta["title"].lower(),
          f"unexpected title: {meta['title']!r}")
    check(meta.get("update_interval_hours") == 24, "update interval not parsed")
    check("subscription_userinfo" in meta, "subscription-userinfo not parsed")
    check(meta.get("support-url") == "https://t.me/hiddify", "support url not parsed")

    # psiphon entry + two active warp chains
    check(len(profiles) == 3, f"expected 3 entries, got {len(profiles)}: {profiles}")

    kinds = [p.kind for p in profiles]
    check(kinds[0] == "psiphon", f"first entry should be psiphon, got {kinds}")
    warp = supported_profiles(profiles)
    check(len(warp) == 2, f"expected 2 supported warp profiles, got {len(warp)}")

    first = warp[0]
    check(first.is_chain, "first warp profile should be a chain")
    check(len(first.hops) == 2, "first chain should have 2 hops")
    check(first.hops[0].key_id == "A1", f"hop0 key_id={first.hops[0].key_id}")
    check(first.hops[1].key_id == "A2", f"hop1 key_id={first.hops[1].key_id}")
    check(first.hops[0].host == "188.114.97.170", "hop0 host")
    check(first.hops[0].port == 894, "hop0 port")
    check(first.hops[0].name == "warp_in_warp", f"hop0 name={first.hops[0].name}")
    check(first.hops[1].params.get("ifpm") == "m4", "hop1 ifpm param")
    check(first.name == "warp_in_warp", "profile name should be first hop fragment")

    second = warp[1]
    check(second.is_chain and len(second.hops) == 2, "second profile chain")
    check(second.hops[0].is_auto, "second profile hop0 should be auto")
    check(second.hops[1].is_auto, "second profile hop1 should be auto")
    check(second.hops[0].name.startswith("WarpInWarp"), f"name={second.hops[0].name}")

    psiphon = profiles[0]
    check(not psiphon.supported, "psiphon must be unsupported")
    check("Psiphon" in psiphon.unsupported_reason, "psiphon reason")


def test_commented_entries_ignored() -> None:
    text = "#warp://auto#commented\n//header: x\nwarp://A@1.2.3.4:2408#live\n"
    _, profiles = parse_profile_text(text)
    check(len(profiles) == 1, f"commented entry leaked: {profiles}")
    check(profiles[0].name == "live", "live entry name")


def test_chain_semantics_three_hops() -> None:
    entry = parse_entry(
        "warp://A@1.1.1.1:1#one -> warp://B@2.2.2.2:2#two -> warp://auto#three"
    )
    check(len(entry.hops) == 3, "3 hops expected")
    check(entry.hops[0].host == "1.1.1.1", "hop0")
    check(entry.hops[2].is_auto, "hop2 auto")
    # entry point for user traffic is hop0 (it detours to hop1)
    check(entry.name == "one", "display name = first hop fragment")


def test_unsupported_scheme() -> None:
    entry = parse_entry("vless://uuid@example.com:443#tls")
    check(not entry.supported, "vless should be unsupported here")
    check("unsupported" in entry.unsupported_reason, entry.unsupported_reason)


def main() -> int:
    tests = [
        test_bundled_profile,
        test_commented_entries_ignored,
        test_chain_semantics_three_hops,
        test_unsupported_scheme,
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
