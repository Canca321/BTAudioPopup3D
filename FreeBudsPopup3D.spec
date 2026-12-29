# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import winsdk
from PyInstaller.utils.hooks import collect_all

datas = [
    ("web", "web"),
    ("app.ico", "."),
]
binaries = []
hiddenimports = [
    "winsdk",
    "winsdk.system",
    "winsdk._winrt",
    "winsdk.windows.devices.bluetooth",
    "winsdk.windows.devices.bluetooth.advertisement",
    "winsdk.windows.devices.bluetooth.genericattributeprofile",
    "winsdk.windows.devices.bluetooth.rfcomm",
    "winsdk.windows.devices.enumeration",
    "winsdk.windows.storage.streams",
    "winsdk.windows.foundation",
    "winsdk.windows.foundation.collections",
    "winsdk.windows.networking",
    "winsdk.windows.applicationmodel.background",
    "pystray._win32",
    "PIL._tkinter_finder",
    "bth_hci_watcher",
    "xiaomi_ble",
    "windows_battery",
    "huawei_spp",
    "device_monitor",
    "motion",
    "user_media",
    "win32_window",
    "config_manager",
]

# winsdk is a PEP 420 namespace package (winsdk.__file__ is None); bundle _winrt.pyd explicitly
ws_root = Path(list(winsdk.__path__)[0])
winrt_pyd = ws_root / "_winrt.pyd"
if winrt_pyd.exists():
    binaries.append((str(winrt_pyd), "winsdk"))

for pkg in ("webview", "pythonnet", "clr_loader"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

excludes = [
    "cv2",
    "numpy",
    "scipy",
    "matplotlib",
    "pandas",
    "torch",
    "torchvision",
    "torchaudio",
    "tensorflow",
    "sklearn",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "tkinter",
    "wx",
    "gi",
    "gtk",
    "IPython",
    "jupyter",
    "pytest",
    "unittest",
]

a = Analysis(
    ["app.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="FreeBudsPopup3D",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="app.ico",
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="FreeBudsPopup3D",
)
