# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the ZamnngVPN Windows executable."""

import os

block_cipher = None

datas = [
    ("ui", "ui"),
    ("assets", "assets"),
]
# The GitHub Actions workflow downloads the sing-box core into core/ before
# building; when absent (local dev), the app downloads it on first connect.
if os.path.isdir("core"):
    for extra in ("sing-box.exe", "wintun.dll", "LICENSE"):
        if os.path.exists(os.path.join("core", extra)):
            datas.append((os.path.join("core", extra), "core"))

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="ZamnngVPN",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/icon.ico",
    # Require administrator: the sing-box TUN interface needs elevation.
    uac_admin=True,
)
