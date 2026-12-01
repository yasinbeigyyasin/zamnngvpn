# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: builds the single-file ZamnVPN.exe (Windows).

Run:  pyinstaller build.spec --noconfirm --clean
"""

import os
from pathlib import Path

ROOT = Path(SPECPATH)

datas = [
    (str(ROOT / "static"), "static"),
    (str(ROOT / "assets" / "icon.png"), "assets"),
    (str(ROOT / "zamn" / "assets" / "bundled_profile.txt"), "zamn/assets"),
]
# Bundle the sing-box core when it has been downloaded (CI does this).
core_dir = ROOT / "core"
if core_dir.is_dir() and any(core_dir.iterdir()):
    datas.append((str(core_dir), "core"))

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "pystray._win32",
        "pystray._base",
        "pystray._util",
        "PIL._tkinter_finder",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="ZamnVPN",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "assets" / "icon.ico"),
    version=str(ROOT / "version_info.txt"),
    uac_admin=True,
)
