# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the receiver, shared by all platforms.

    pyinstaller packaging/receiver.spec

Produces a single self-contained executable so end users need no Python, no pip
and no venv. Run from the repository root.

PyInstaller cannot cross-compile: a Windows .exe must be built on Windows, a
macOS binary on macOS. `.github/workflows/release.yml` does both on CI.
"""

import os
import sys

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = os.path.abspath(os.getcwd())
RECEIVER = os.path.join(ROOT, "receiver")

# `receiver.py` does a plain `import backends`, which resolves because the
# script's own directory leads sys.path. PyInstaller needs telling explicitly.
hidden = collect_submodules("zeroconf") + ["backends"]
binaries = []
datas = []

if sys.platform == "win32":
    # vgamepad ships ViGEmClient.dll as package data; without collect_all the
    # exe builds fine and then fails at runtime with a missing DLL.
    vg_datas, vg_binaries, vg_hidden = collect_all("vgamepad")
    datas += vg_datas
    binaries += vg_binaries
    hidden += vg_hidden
elif sys.platform == "darwin":
    hidden += ["macos_input"]
elif sys.platform.startswith("linux"):
    hidden += collect_submodules("evdev")

# BLE transport is optional at runtime but must be bundled when present.
try:
    hidden += collect_submodules("bleak")
except Exception:
    pass

a = Analysis(
    [os.path.join(RECEIVER, "receiver.py")],
    pathex=[RECEIVER],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    # Nothing here draws a window; excluding the GUI stacks keeps the binary
    # from ballooning by tens of megabytes.
    excludes=["tkinter", "matplotlib", "numpy", "PIL", "PySide6", "PyQt5"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="btgc-receiver",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(ROOT, "packaging", "icon.ico")
    if os.path.exists(os.path.join(ROOT, "packaging", "icon.ico"))
    else None,
)
