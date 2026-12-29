"""
Windows Kernel Bluetooth HCI / L2CAP Event Watcher (pure ctypes, zero admin required).

Hooks directly into Windows bthport.sys radio handles via BluetoothFindFirstRadio +
RegisterDeviceNotificationW (DBT_DEVTYP_HANDLE -> WM_DEVICECHANGE / DBT_CUSTOMEVENT),
receiving GUID_BLUETOOTH_HCI_EVENT and GUID_BLUETOOTH_L2CAP_EVENT at the exact
millisecond the Bluetooth hardware establishes or drops a Classic ACL / A2DP / RFCOMM
connection — bypassing WinRT BluetoothDevice.ConnectionStatusChanged's 2-5s debounce lag.

PnP & Power safety:
- Registers GUID_BTHPORT_DEVICE_INTERFACE for radio arrival/removal tracking.
- Immediately unregisters & closes all bthport.sys radio handles upon DBT_DEVICEQUERYREMOVE,
  DBT_DEVICEREMOVEPENDING, DBT_DEVICEREMOVECOMPLETE, and PBT_APMSUSPEND so Windows PnP,
  driver resets, sleep/resume, and bthserv restarts are NEVER blocked.
- Automatically re-attaches via a debounced timer once the Bluetooth radio arrives or resumes.
"""

from __future__ import annotations

import ctypes
import struct
import threading
import uuid
from ctypes import wintypes
from typing import Callable, Optional

WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_TIMER = 0x0113
WM_POWERBROADCAST = 0x0218
WM_DEVICECHANGE = 0x0219

DBT_DEVICEARRIVAL = 0x8000
DBT_DEVICEQUERYREMOVE = 0x8001
DBT_DEVICEQUERYREMOVEFAILED = 0x8002
DBT_DEVICEREMOVEPENDING = 0x8003
DBT_DEVICEREMOVECOMPLETE = 0x8004
DBT_CUSTOMEVENT = 0x8006

DBT_DEVTYP_DEVICEINTERFACE = 0x00000005
DBT_DEVTYP_HANDLE = 0x00000006
DEVICE_NOTIFY_WINDOW_HANDLE = 0x00000000

PBT_APMSUSPEND = 0x0004
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMRESUMEAUTOMATIC = 0x0012

TIMER_REATTACH_ID = 1001

HCI_CONNECTION_TYPE_ACL = 1
HCI_CONNECTION_TYPE_SCO = 2
HCI_CONNECTION_TYPE_LE = 3

# Microsoft Windows SDK bthdef.h official GUIDs (Windows little-endian GUID bytes_le layout)
GUID_BTHPORT_DEVICE_INTERFACE_UUID = uuid.UUID("0850302A-B344-4FDA-9BE9-90576B8D46F0")
GUID_BLUETOOTH_HCI_EVENT_BYTES = uuid.UUID("FC240062-1541-49BE-B463-84C4DCD7BF7F").bytes_le
GUID_BLUETOOTH_L2CAP_EVENT_BYTES = uuid.UUID("7EAE4030-B709-4AA8-AC55-E953829C9DAA").bytes_le

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid_from_uuid(u: uuid.UUID) -> _GUID:
    g = _GUID()
    ctypes.memmove(ctypes.byref(g), u.bytes_le, 16)
    return g


class _BLUETOOTH_FIND_RADIO_PARAMS(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD)]


class _DEV_BROADCAST_HDR(ctypes.Structure):
    _fields_ = [
        ("dbch_size", wintypes.DWORD),
        ("dbch_devicetype", wintypes.DWORD),
        ("dbch_reserved", wintypes.DWORD),
    ]


class _DEV_BROADCAST_DEVICEINTERFACE_W(ctypes.Structure):
    _fields_ = [
        ("dbcc_size", wintypes.DWORD),
        ("dbcc_devicetype", wintypes.DWORD),
        ("dbcc_reserved", wintypes.DWORD),
        ("dbcc_classguid", _GUID),
        ("dbcc_name", wintypes.WCHAR * 1),
    ]


class _DEV_BROADCAST_HANDLE(ctypes.Structure):
    _fields_ = [
        ("dbch_size", wintypes.DWORD),
        ("dbch_devicetype", wintypes.DWORD),
        ("dbch_reserved", wintypes.DWORD),
        ("dbch_handle", wintypes.HANDLE),
        ("dbch_hdevnotify", wintypes.HANDLE),
        ("dbch_eventguid", _GUID),
        ("dbch_nameoffset", wintypes.LONG),
        ("dbch_data", ctypes.c_ubyte * 1),
    ]


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


def _int_to_mac(addr_int: int) -> str:
    raw = f"{int(addr_int) & 0xFFFFFFFFFFFF:012X}"
    return ":".join(raw[i : i + 2] for i in range(0, 12, 2))


def parse_hci_event_payload(data: bytes) -> Optional[tuple[str, int, bool]]:
    """Parse BTH_HCI_EVENT_INFO bytes -> (normalized_MAC, connection_type, connected)."""
    if not data or len(data) < 10:
        return None
    addr_u64, conn_type, connected = struct.unpack_from("<QBB", data, 0)
    if addr_u64 == 0:
        return None
    return _int_to_mac(addr_u64), int(conn_type), bool(connected)


def parse_l2cap_event_payload(data: bytes) -> Optional[tuple[str, int, bool, bool]]:
    """Parse BTH_L2CAP_EVENT_INFO bytes -> (normalized_MAC, psm, connected, initiated)."""
    if not data or len(data) < 12:
        return None
    addr_u64, psm, connected, initiated = struct.unpack_from("<QHBB", data, 0)
    if addr_u64 == 0:
        return None
    return _int_to_mac(addr_u64), int(psm), bool(connected), bool(initiated)


class KernelBluetoothHciWatcher:
    """Listens directly to bthport.sys HCI & L2CAP hardware link events on a background message thread."""

    def __init__(
        self,
        on_hci_event: Callable[[str, int, bool], None],
        on_l2cap_event: Optional[Callable[[str, int, bool], None]] = None,
        on_radio_change: Optional[Callable[[bool], None]] = None,
    ):
        self.on_hci_event = on_hci_event
        self.on_l2cap_event = on_l2cap_event
        self.on_radio_change = on_radio_change
        self._thread: Optional[threading.Thread] = None
        self._hwnd: int = 0
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._active = False
        self._error = ""
        self._wndproc_ref = None  # prevent GC of ctypes callback
        self._radio_count = 0

    @property
    def active(self) -> bool:
        return self._active

    @property
    def radio_count(self) -> int:
        return self._radio_count

    @property
    def error(self) -> str:
        return self._error

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._ready.clear()
        self._thread = threading.Thread(target=self._run_loop, name="KernelBthHciWatch", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def stop(self) -> None:
        self._stop.set()
        hwnd = self._hwnd
        if hwnd:
            try:
                ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass

    def _dispatch_custom_event(self, lparam: int) -> None:
        if not lparam:
            return
        hdr = ctypes.cast(lparam, ctypes.POINTER(_DEV_BROADCAST_HANDLE)).contents
        if hdr.dbch_devicetype != DBT_DEVTYP_HANDLE:
            return
        data_offset = _DEV_BROADCAST_HANDLE.dbch_data.offset
        payload_len = int(hdr.dbch_size) - data_offset
        if payload_len < 10:
            return

        guid_bytes = bytes(ctypes.string_at(ctypes.addressof(hdr.dbch_eventguid), 16))
        payload = ctypes.string_at(lparam + data_offset, min(payload_len, 64))

        if guid_bytes == GUID_BLUETOOTH_HCI_EVENT_BYTES:
            parsed = parse_hci_event_payload(payload)
            if parsed is not None:
                mac, conn_type, connected = parsed
                threading.Thread(
                    target=self._safe_hci_cb,
                    args=(mac, conn_type, connected),
                    daemon=True,
                ).start()
        elif guid_bytes == GUID_BLUETOOTH_L2CAP_EVENT_BYTES and self.on_l2cap_event is not None:
            parsed = parse_l2cap_event_payload(payload)
            if parsed is not None:
                mac, psm, connected, _ = parsed
                threading.Thread(
                    target=self._safe_l2cap_cb,
                    args=(mac, psm, connected),
                    daemon=True,
                ).start()

    def _safe_hci_cb(self, mac: str, conn_type: int, connected: bool) -> None:
        try:
            self.on_hci_event(mac, conn_type, connected)
        except Exception:
            pass

    def _safe_l2cap_cb(self, mac: str, psm: int, connected: bool) -> None:
        try:
            if self.on_l2cap_event is not None:
                self.on_l2cap_event(mac, psm, connected)
        except Exception:
            pass

    def _notify_radio_change(self, available: bool) -> None:
        if self.on_radio_change is None:
            return
        threading.Thread(
            target=self._safe_radio_cb,
            args=(bool(available),),
            daemon=True,
        ).start()

    def _safe_radio_cb(self, available: bool) -> None:
        try:
            if self.on_radio_change is not None:
                self.on_radio_change(available)
        except Exception:
            pass

    @staticmethod
    def _handle_pnp_lifecycle_event(
        wparam: int,
        dev_type: Optional[int],
        handle_val: int,
        notify_val: int,
        release_single: Callable[[int, int], bool],
        release_all: Callable[[], bool],
        schedule_reattach: Callable[[int], None],
        notify_down: Callable[[], None],
    ) -> int:
        """Process WM_DEVICECHANGE PnP removal/arrival messages; always returns 1 (TRUE) to never veto PnP."""
        if wparam in (DBT_DEVICEQUERYREMOVE, DBT_DEVICEREMOVEPENDING, DBT_DEVICEREMOVECOMPLETE):
            released = False
            if dev_type == DBT_DEVTYP_HANDLE and handle_val:
                released = release_single(handle_val, notify_val)
            else:
                released = release_all()
            if released:
                notify_down()
            return 1
        if wparam == DBT_DEVICEQUERYREMOVEFAILED:
            schedule_reattach(1200)
            return 1
        if wparam == DBT_DEVICEARRIVAL:
            if dev_type == DBT_DEVTYP_DEVICEINTERFACE or dev_type is None:
                schedule_reattach(1500)
            return 1
        return 1

    @staticmethod
    def _handle_power_event(
        wparam: int,
        release_all: Callable[[], bool],
        schedule_reattach: Callable[[int], None],
        notify_down: Callable[[], None],
    ) -> int:
        """Release bthport.sys handles before OS sleep/standby and re-attach after resume."""
        if wparam == PBT_APMSUSPEND:
            if release_all():
                notify_down()
            return 1
        if wparam in (PBT_APMRESUMEAUTOMATIC, PBT_APMRESUMESUSPEND):
            schedule_reattach(2000)
            return 1
        return 1

    def _run_loop(self) -> None:
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        try:
            bth = ctypes.WinDLL("BluetoothAPIs.dll")
        except Exception as e:
            self._error = str(e)
            self._ready.set()
            return

        k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k32.GetModuleHandleW.restype = wintypes.HMODULE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL

        bth.BluetoothFindFirstRadio.argtypes = [
            ctypes.POINTER(_BLUETOOTH_FIND_RADIO_PARAMS),
            ctypes.POINTER(wintypes.HANDLE),
        ]
        bth.BluetoothFindFirstRadio.restype = wintypes.HANDLE
        bth.BluetoothFindNextRadio.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.HANDLE)]
        bth.BluetoothFindNextRadio.restype = wintypes.BOOL
        bth.BluetoothFindRadioClose.argtypes = [wintypes.HANDLE]
        bth.BluetoothFindRadioClose.restype = wintypes.BOOL

        u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u32.DefWindowProcW.restype = LRESULT
        u32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
        u32.RegisterClassExW.restype = wintypes.ATOM
        u32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        u32.UnregisterClassW.restype = wintypes.BOOL
        u32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        u32.CreateWindowExW.restype = wintypes.HWND
        u32.DestroyWindow.argtypes = [wintypes.HWND]
        u32.DestroyWindow.restype = wintypes.BOOL
        u32.RegisterDeviceNotificationW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        u32.RegisterDeviceNotificationW.restype = wintypes.HANDLE
        u32.UnregisterDeviceNotification.argtypes = [wintypes.HANDLE]
        u32.UnregisterDeviceNotification.restype = wintypes.BOOL
        u32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
        u32.SetTimer.restype = ctypes.c_size_t
        u32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
        u32.KillTimer.restype = wintypes.BOOL
        u32.GetMessageW.argtypes = [ctypes.POINTER(_MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        u32.GetMessageW.restype = wintypes.BOOL
        u32.TranslateMessage.argtypes = [ctypes.POINTER(_MSG)]
        u32.DispatchMessageW.argtypes = [ctypes.POINTER(_MSG)]
        u32.DispatchMessageW.restype = LRESULT
        u32.PostQuitMessage.argtypes = [ctypes.c_int]

        # h_radio_int -> h_notify_int (only mutated on this Win32 message thread)
        radio_handles: dict[int, int] = {}
        iface_notify: int = 0
        reattach_retries = 0
        hwnd_box = [0]

        def release_single_radio(hr_val: int, fallback_notify: int = 0) -> bool:
            hn_val = radio_handles.pop(hr_val, None)
            if hn_val is None:
                if fallback_notify:
                    try:
                        u32.UnregisterDeviceNotification(wintypes.HANDLE(fallback_notify))
                    except Exception:
                        pass
                return False
            if hn_val:
                try:
                    u32.UnregisterDeviceNotification(wintypes.HANDLE(hn_val))
                except Exception:
                    pass
            try:
                k32.CloseHandle(wintypes.HANDLE(hr_val))
            except Exception:
                pass
            self._radio_count = len(radio_handles)
            self._active = self._radio_count > 0
            return True

        def release_all_radios() -> bool:
            if not radio_handles:
                self._radio_count = 0
                self._active = False
                return False
            items = list(radio_handles.items())
            radio_handles.clear()
            for hr_val, hn_val in items:
                if hn_val:
                    try:
                        u32.UnregisterDeviceNotification(wintypes.HANDLE(hn_val))
                    except Exception:
                        pass
                try:
                    k32.CloseHandle(wintypes.HANDLE(hr_val))
                except Exception:
                    pass
            self._radio_count = 0
            self._active = False
            return True

        def attach_radios() -> int:
            hwnd_cur = hwnd_box[0]
            if not hwnd_cur or radio_handles:
                return len(radio_handles)
            params = _BLUETOOTH_FIND_RADIO_PARAMS(ctypes.sizeof(_BLUETOOTH_FIND_RADIO_PARAMS))
            h_radio = wintypes.HANDLE()
            h_find = bth.BluetoothFindFirstRadio(ctypes.byref(params), ctypes.byref(h_radio))
            if h_find:
                try:
                    while True:
                        if h_radio.value:
                            hr_int = int(h_radio.value)
                            dbh = _DEV_BROADCAST_HANDLE()
                            dbh.dbch_size = ctypes.sizeof(_DEV_BROADCAST_HANDLE)
                            dbh.dbch_devicetype = DBT_DEVTYP_HANDLE
                            dbh.dbch_handle = h_radio
                            hn = u32.RegisterDeviceNotificationW(
                                wintypes.HWND(hwnd_cur),
                                ctypes.byref(dbh),
                                DEVICE_NOTIFY_WINDOW_HANDLE,
                            )
                            if hn:
                                radio_handles[hr_int] = int(hn)
                            else:
                                # Never leak an unregistered radio handle!
                                try:
                                    k32.CloseHandle(h_radio)
                                except Exception:
                                    pass
                        h_radio = wintypes.HANDLE()
                        if not bth.BluetoothFindNextRadio(h_find, ctypes.byref(h_radio)):
                            break
                finally:
                    bth.BluetoothFindRadioClose(h_find)

            self._radio_count = len(radio_handles)
            self._active = self._radio_count > 0
            if self._active:
                self._error = ""
            else:
                self._error = "Waiting for Bluetooth radio"
            return self._radio_count

        def schedule_reattach(delay_ms: int) -> None:
            nonlocal reattach_retries
            reattach_retries = 0
            hwnd_cur = hwnd_box[0]
            if hwnd_cur and not self._stop.is_set():
                u32.SetTimer(wintypes.HWND(hwnd_cur), TIMER_REATTACH_ID, int(delay_ms), None)

        def wndproc(hwnd, msg, wparam, lparam):
            nonlocal reattach_retries
            if msg == WM_DEVICECHANGE:
                wp = int(wparam)
                if wp == DBT_CUSTOMEVENT:
                    try:
                        self._dispatch_custom_event(int(lparam))
                    except Exception:
                        pass
                    return 1
                if wp in (
                    DBT_DEVICEQUERYREMOVE,
                    DBT_DEVICEREMOVEPENDING,
                    DBT_DEVICEREMOVECOMPLETE,
                    DBT_DEVICEQUERYREMOVEFAILED,
                    DBT_DEVICEARRIVAL,
                ):
                    dev_type: Optional[int] = None
                    h_val = 0
                    hn_val = 0
                    if lparam:
                        try:
                            hdr = ctypes.cast(lparam, ctypes.POINTER(_DEV_BROADCAST_HDR)).contents
                            dev_type = int(hdr.dbch_devicetype)
                            if dev_type == DBT_DEVTYP_HANDLE:
                                h_hdr = ctypes.cast(lparam, ctypes.POINTER(_DEV_BROADCAST_HANDLE)).contents
                                h_val = int(h_hdr.dbch_handle or 0)
                                hn_val = int(h_hdr.dbch_hdevnotify or 0)
                        except Exception:
                            pass
                    return self._handle_pnp_lifecycle_event(
                        wp,
                        dev_type,
                        h_val,
                        hn_val,
                        release_single_radio,
                        release_all_radios,
                        schedule_reattach,
                        lambda: self._notify_radio_change(False),
                    )
                return 1

            if msg == WM_POWERBROADCAST:
                return self._handle_power_event(
                    int(wparam),
                    release_all_radios,
                    schedule_reattach,
                    lambda: self._notify_radio_change(False),
                )

            if msg == WM_TIMER and int(wparam) == TIMER_REATTACH_ID:
                u32.KillTimer(hwnd, TIMER_REATTACH_ID)
                if not self._stop.is_set() and not radio_handles:
                    cnt = attach_radios()
                    if cnt > 0:
                        reattach_retries = 0
                        self._notify_radio_change(True)
                    elif reattach_retries < 2:
                        reattach_retries += 1
                        u32.SetTimer(hwnd, TIMER_REATTACH_ID, 2500, None)
                return 0

            if msg == WM_CLOSE:
                u32.KillTimer(hwnd, TIMER_REATTACH_ID)
                release_all_radios()
                u32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                u32.PostQuitMessage(0)
                return 0
            return u32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(wndproc)
        hinst = k32.GetModuleHandleW(None)
        class_name = f"FreeBudsKernelBthWatch_{threading.get_ident()}"

        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = class_name

        atom = u32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            self._error = "RegisterClassExW failed"
            self._ready.set()
            return

        # Must be a hidden top-level window (hwndParent=0), NOT HWND_MESSAGE, to receive WM_DEVICECHANGE!
        hwnd = u32.CreateWindowExW(0, class_name, class_name, 0, 0, 0, 0, 0, None, None, hinst, None)
        if not hwnd:
            u32.UnregisterClassW(class_name, hinst)
            self._error = "CreateWindowExW failed"
            self._ready.set()
            return

        self._hwnd = int(hwnd)
        hwnd_box[0] = int(hwnd)

        try:
            # Register lightweight interface arrival/removal listener (holds ZERO radio handles)
            dbi = _DEV_BROADCAST_DEVICEINTERFACE_W()
            dbi.dbcc_size = ctypes.sizeof(_DEV_BROADCAST_DEVICEINTERFACE_W)
            dbi.dbcc_devicetype = DBT_DEVTYP_DEVICEINTERFACE
            dbi.dbcc_classguid = _guid_from_uuid(GUID_BTHPORT_DEVICE_INTERFACE_UUID)
            hn_iface = u32.RegisterDeviceNotificationW(
                hwnd,
                ctypes.byref(dbi),
                DEVICE_NOTIFY_WINDOW_HANDLE,
            )
            if hn_iface:
                iface_notify = int(hn_iface)

            attach_radios()
            self._ready.set()

            if not self._active and not iface_notify:
                u32.DestroyWindow(hwnd)
                return

            msg = _MSG()
            while not self._stop.is_set():
                ret = u32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                u32.TranslateMessage(ctypes.byref(msg))
                u32.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:
            self._error = str(e)
            self._ready.set()
        finally:
            self._active = False
            self._radio_count = 0
            self._hwnd = 0
            hwnd_box[0] = 0
            try:
                u32.KillTimer(hwnd, TIMER_REATTACH_ID)
            except Exception:
                pass
            release_all_radios()
            if iface_notify:
                try:
                    u32.UnregisterDeviceNotification(wintypes.HANDLE(iface_notify))
                except Exception:
                    pass
            try:
                u32.UnregisterClassW(class_name, hinst)
            except Exception:
                pass
