"""
Universal Windows Bluetooth Battery Reader (zero external dependency, ~4 ms via SetupAPI).

Reads DEVPKEY_Bluetooth_Battery ({104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2) directly from
Windows PnP Bluetooth devices (BTHENUM / BTHHFENUM / BTHLE / BTHLEDEVICE), providing
accurate system battery fallback for ANY Bluetooth earbud/headphone brand
(Xiaomi, Redmi, AirPods, Sony, Bose, Edifier, JBL, Marshall, Samsung, Huawei, etc.).
"""

from __future__ import annotations

import ctypes
import re
from ctypes import wintypes
from typing import Optional

_MAC_HEX_RE = re.compile(r"(?:&|DEV_|_)([0-9A-F]{12})(?:_|\\|$)", re.IGNORECASE)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _DEVPROPKEY(ctypes.Structure):
    _fields_ = [
        ("fmtid", _GUID),
        ("pid", wintypes.ULONG),
    ]


class _SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("ClassGuid", _GUID),
        ("DevInst", wintypes.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


# Windows 10 1809+ / Windows 11 Bluetooth HFP & BLE Battery PnP Property Key
_DEVPKEY_BLUETOOTH_BATTERY = _DEVPROPKEY(
    _GUID(
        0x104EA319,
        0x6EE2,
        0x4701,
        (ctypes.c_ubyte * 8)(0xBD, 0x47, 0x8D, 0xDB, 0xF4, 0x25, 0xBB, 0xE5),
    ),
    2,
)

_DIGCF_PRESENT = 0x00000002
_DIGCF_ALLCLASSES = 0x00000004
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_BT_ENUMERATORS = ("BTHENUM", "BTHHFENUM", "BTHLE", "BTHLEDEVICE")

_setupapi = None


def _get_setupapi():
    global _setupapi
    if _setupapi is not None:
        return _setupapi
    try:
        lib = ctypes.windll.setupapi
        lib.SetupDiGetClassDevsW.argtypes = [
            ctypes.c_void_p,
            wintypes.LPCWSTR,
            wintypes.HWND,
            wintypes.DWORD,
        ]
        lib.SetupDiGetClassDevsW.restype = ctypes.c_void_p

        lib.SetupDiEnumDeviceInfo.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_SP_DEVINFO_DATA),
        ]
        lib.SetupDiEnumDeviceInfo.restype = wintypes.BOOL

        lib.SetupDiGetDeviceInstanceIdW.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_SP_DEVINFO_DATA),
            wintypes.LPWSTR,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        lib.SetupDiGetDeviceInstanceIdW.restype = wintypes.BOOL

        lib.SetupDiGetDevicePropertyW.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_SP_DEVINFO_DATA),
            ctypes.POINTER(_DEVPROPKEY),
            ctypes.POINTER(wintypes.ULONG),
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            wintypes.DWORD,
        ]
        lib.SetupDiGetDevicePropertyW.restype = wintypes.BOOL

        lib.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
        lib.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL
        _setupapi = lib
    except Exception:
        _setupapi = False
    return _setupapi


def extract_mac_from_instance_id(instance_id: str) -> str:
    """Extract normalized AA:BB:CC:DD:EE:FF Bluetooth MAC from a Windows PnP InstanceId."""
    if not instance_id:
        return ""
    matches = _MAC_HEX_RE.findall(instance_id)
    for raw in reversed(matches):
        hex12 = raw.upper()
        if hex12 != "000000000000":
            return ":".join(hex12[i : i + 2] for i in range(0, 12, 2))
    return ""


def query_all_windows_bt_batteries() -> dict[str, int]:
    """Return {normalized_MAC: battery_0_to_100} for all present Windows Bluetooth devices reporting battery."""
    lib = _get_setupapi()
    if not lib:
        return {}

    results: dict[str, int] = {}
    iid_buf = ctypes.create_unicode_buffer(512)
    prop_type = wintypes.ULONG(0)
    bat_buf = (ctypes.c_ubyte * 4)()
    req_size = wintypes.DWORD(0)

    for enumerator in _BT_ENUMERATORS:
        handle = lib.SetupDiGetClassDevsW(None, enumerator, None, _DIGCF_PRESENT | _DIGCF_ALLCLASSES)
        if not handle or handle == _INVALID_HANDLE_VALUE:
            continue
        try:
            idx = 0
            dev = _SP_DEVINFO_DATA()
            dev.cbSize = ctypes.sizeof(dev)
            while lib.SetupDiEnumDeviceInfo(handle, idx, ctypes.byref(dev)):
                idx += 1
                prop_type.value = 0
                req_size.value = 0
                ok = lib.SetupDiGetDevicePropertyW(
                    handle,
                    ctypes.byref(dev),
                    ctypes.byref(_DEVPKEY_BLUETOOTH_BATTERY),
                    ctypes.byref(prop_type),
                    ctypes.byref(bat_buf),
                    4,
                    ctypes.byref(req_size),
                    0,
                )
                if not ok or req_size.value == 0:
                    continue
                level = int(bat_buf[0])
                if not (0 <= level <= 100):
                    continue
                if lib.SetupDiGetDeviceInstanceIdW(handle, ctypes.byref(dev), iid_buf, 512, None):
                    mac = extract_mac_from_instance_id(iid_buf.value)
                    if mac:
                        results[mac] = level
        except Exception:
            continue
        finally:
            lib.SetupDiDestroyDeviceInfoList(handle)

    return results


def query_device_battery(mac: str) -> Optional[int]:
    """Query Windows system Bluetooth battery level (0..100) for a specific Bluetooth MAC."""
    if not mac:
        return None
    cleaned = mac.replace("-", ":").strip().upper()
    if len(cleaned) == 12 and ":" not in cleaned:
        cleaned = ":".join(cleaned[i : i + 2] for i in range(0, 12, 2))
    return query_all_windows_bt_batteries().get(cleaned)
