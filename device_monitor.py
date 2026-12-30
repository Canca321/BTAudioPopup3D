"""
Multi-brand Windows Bluetooth, Huawei FreeBuds SPP, Xiaomi Fast Connect BLE (0xFD2D / 0x038F),
and Universal Windows System Battery (DEVPKEY_Bluetooth_Battery) monitor.

Supports seamless multi-earbud coexistence ("连哪副弹哪副"):
  - Huawei / Honor earbuds -> Native RFCOMM/SPP (L/R/Case + per-side charging + ANC + in-ear + dual-connect)
                              with Windows Universal Battery fallback
  - Xiaomi / Redmi earbuds -> Native BLE Fast Connect 0xFD2D (instant lid-open popup + L/R/Case + per-side charging)
                              + Windows Universal Battery fallback while connected
  - Any other Bluetooth audio device (AirPods, Sony, Bose, Edifier, JBL, Marshall, etc.) ->
                              Instant OS connect popup + Windows Universal System Battery
"""

from __future__ import annotations

import asyncio
import copy
import json
import threading
import time
from collections import deque
from typing import Callable, Optional

from bth_hci_watcher import HCI_CONNECTION_TYPE_ACL, KernelBluetoothHciWatcher
from huawei_spp import HuaweiSppClient
from windows_battery import query_device_battery
from xiaomi_ble import (
    XIAOMI_COMPANY_ID,
    XIAOMI_FAST_CONNECT_UUID16,
    extract_service_data_16,
    parse_xiaomi_fast_connect,
)

HUAWEI_COMPANY_ID = 0x027D
HONOR_COMPANY_ID = 0x0642

KNOWN_HUAWEI_KEYWORDS = ("FREEBUDS", "FREECLIP", "FREELACE", "HUAWEI", "HONOR EARBUDS")
KNOWN_XIAOMI_KEYWORDS = ("REDMI BUDS", "REDMI AIRDOTS", "XIAOMI BUDS", "XIAOMI AIR", "XIAOMI OPENWEAR", "MI TRUE", "FLIPBUDS", "XIAOMI 开放式", "XIAOMI 骨传导", "XIAOMI 真无线")
KNOWN_AUDIO_KEYWORDS = (
    *KNOWN_HUAWEI_KEYWORDS,
    *KNOWN_XIAOMI_KEYWORDS,
    "AIRPODS",
    "BUDS",
    "PODS",
    "EARBUDS",
    "HEADSET",
    "HEADPHONE",
    "WH-1000",
    "WF-1000",
    "LINKBUDS",
    "BOSE",
    "BEATS",
    "EDIFIER",
    "MARSHALL",
    "JBL",
    "SENNHEISER",
    "OPPO ENCO",
    "VIVO TWS",
    "ONEPLUS BUDS",
    "QCY",
    "ANKER",
    "SOUNDCORE",
    "MOONDROP",
    "水月雨",
    "耳机",
)

# Bluetooth ClassOfDevice Major Class 4 == AUDIO_VIDEO
BT_MAJOR_CLASS_AUDIO_VIDEO = 4


def _mac_to_int(mac: str) -> Optional[int]:
    if not mac:
        return None
    cleaned = mac.replace(":", "").replace("-", "").strip()
    if len(cleaned) != 12:
        return None
    try:
        return int(cleaned, 16)
    except ValueError:
        return None


def _int_to_mac(addr_int: int) -> str:
    raw = f"{addr_int:012X}"
    return ":".join(raw[i : i + 2] for i in range(0, 12, 2))


def _normalize_mac(mac: str) -> str:
    val = _mac_to_int(mac)
    return _int_to_mac(val) if val is not None else ""


def detect_device_brand(name: str) -> str:
    upper = (name or "").upper()
    if any(k in upper for k in KNOWN_HUAWEI_KEYWORDS):
        return "huawei"
    if any(k in upper for k in KNOWN_XIAOMI_KEYWORDS):
        return "xiaomi"
    return "generic"


def is_audio_device_candidate(name: str, major_class: Optional[int] = None) -> bool:
    if major_class == BT_MAJOR_CLASS_AUDIO_VIDEO:
        return True
    upper = (name or "").upper()
    return any(k in upper for k in KNOWN_AUDIO_KEYWORDS)


def _empty_battery() -> dict:
    return {
        "left": None,
        "right": None,
        "case": None,
        "global": None,
        "left_charging": False,
        "right_charging": False,
        "case_charging": False,
        "buds_charging": False,
        "is_charging": False,
    }


def _valid_pct(val) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and 0 <= val <= 100


async def _enumerate_paired_bluetooth_devices_async() -> list[dict]:
    from winsdk.windows.devices.bluetooth import BluetoothConnectionStatus, BluetoothDevice
    from winsdk.windows.devices.enumeration import DeviceInformation, DeviceInformationKind

    out: list[dict] = []
    selector = BluetoothDevice.get_device_selector_from_pairing_state(True)
    try:
        infos = await DeviceInformation.find_all_async(selector, [], DeviceInformationKind.DEVICE)
    except TypeError:
        infos = await DeviceInformation.find_all_async(selector)
    for info in infos:
        try:
            dev = await BluetoothDevice.from_id_async(info.id)
            if dev is None:
                continue
            mac = _int_to_mac(int(dev.bluetooth_address))
            name = dev.name or info.name or mac
            connected = dev.connection_status == BluetoothConnectionStatus.CONNECTED
            major = None
            try:
                major = int(dev.class_of_device.major_class)
            except Exception:
                pass
            brand = detect_device_brand(name)
            is_audio = is_audio_device_candidate(name, major)
            out.append(
                {
                    "name": name,
                    "address": mac,
                    "connected": connected,
                    "brand": brand,
                    "is_huawei": brand == "huawei",
                    "is_xiaomi": brand == "xiaomi",
                    "is_audio": is_audio,
                }
            )
            try:
                dev.close()
            except Exception:
                pass
        except Exception:
            continue

    brand_rank = {"huawei": 0, "xiaomi": 1, "generic": 2}
    out.sort(key=lambda d: (not d["is_audio"], brand_rank.get(d["brand"], 2), not d["connected"], d["name"].lower()))
    return out


class DeviceMonitor:
    """Multi-device Windows Bluetooth + Huawei SPP + Xiaomi BLE + Windows Universal Battery monitor."""

    def __init__(
        self,
        get_config: Callable[[], dict],
        on_trigger: Callable[[str, dict], None],
        on_state_update: Callable[[dict], None],
        on_close: Optional[Callable[[str], None]] = None,
        popup_active: Optional[Callable[[], bool]] = None,
    ):
        self.get_config = get_config
        self.on_trigger = on_trigger
        self.on_state_update = on_state_update
        self.on_close = on_close or (lambda reason: None)
        self.popup_active = popup_active or (lambda: False)

        self._stop_event = threading.Event()
        self._wake_worker = threading.Event()
        self._burst_event = threading.Event()
        self._lock = threading.RLock()

        self._os_bt_thread: Optional[threading.Thread] = None
        self._telemetry_thread: Optional[threading.Thread] = None
        self._burst_thread: Optional[threading.Thread] = None
        self._ble_watcher = None
        self._ble_available = False
        self._ble_error = ""

        dev_cfg = (self.get_config() or {}).get("device", {})
        init_name = dev_cfg.get("name") or "HUAWEI FreeBuds 7i"
        init_mac = _normalize_mac(dev_cfg.get("address", ""))
        init_brand = detect_device_brand(init_name)

        self.snapshot: dict = {
            "standalone": True,
            "brand": init_brand,
            "battery_source": "",
            "battery_available": False,
            "anc_supported": False,
            "spp_connected": False,
            "os_connected": False,
            "connected": False,
            "device_name": init_name,
            "mac": init_mac,
            "battery": _empty_battery(),
            "anc": {
                "mode": None,
                "level": None,
                "options": ["cancellation", "normal", "awareness"],
            },
            "in_ear": None,
            "software_ver": "",
            "dual_connect": [],
            "trigger_reason": "",
            "updated_at": 0,
        }

        self._spp = HuaweiSppClient(
            on_battery=self._on_spp_battery,
            on_anc=self._on_spp_anc,
            on_in_ear=self._on_spp_in_ear,
            on_info=self._on_spp_info,
            on_dual_connect=self._on_spp_dual_connect,
            on_disconnect=self._on_spp_disconnect,
        )

        # Edge-trigger & lid-close state
        self._prev_spp_connected = False
        self._prev_case_battery: Optional[int] = None
        self._prev_is_charging: Optional[bool] = None
        self._case_sampled = False
        self._last_trigger_ts = float("-inf")
        self._last_connect_trigger_ts = float("-inf")
        self._last_closed_ts = float("-inf")
        self._last_xiaomi_ble_bat_ts = 0.0
        self._spp_connect_after = 0.0

        # Active BLE burst tracking (for lid-close dismiss when matched BLE burst ends)
        self._burst_addr: Optional[str] = None
        self._burst_count = 0
        self._burst_last_ts = 0.0

        self._paired_devices: list[dict] = []
        self._watched_audio_meta: dict[str, tuple[str, str]] = {}
        if init_mac:
            self._watched_audio_meta[init_mac] = (init_name, init_brand)
        self._ble_devices: dict[str, dict] = {}
        self._os_conn_states: dict[str, bool] = {}
        self._timing_events: deque[dict] = deque(maxlen=40)
        self._radio_rescan_needed = False
        self._spp_reset_backoff = False
        self._hci_watcher = KernelBluetoothHciWatcher(
            on_hci_event=self._on_kernel_hci_event,
            on_l2cap_event=self._on_kernel_l2cap_event,
            on_radio_change=self._on_radio_change,
        )

    def _log_event(self, kind: str, detail: str = "") -> None:
        self._timing_events.append(
            {
                "t": round(time.time(), 3),
                "mono_ms": round(time.monotonic() * 1000, 1),
                "kind": kind,
                "detail": detail,
            }
        )

    def get_timing_diagnostics(self) -> dict:
        with self._lock:
            return {
                "hci_active": self._hci_watcher.active,
                "hci_radios": self._hci_watcher.radio_count,
                "hci_error": self._hci_watcher.error,
                "ble_available": self._ble_available,
                "watched_audio": list(self._watched_audio_meta.keys()),
                "events": list(self._timing_events),
            }

    def start(self) -> None:
        self._stop_event.clear()
        self._hci_watcher.start()
        self._log_event("hci_init", f"active={self._hci_watcher.active} radios={self._hci_watcher.radio_count}")
        self._os_bt_thread = threading.Thread(target=self._os_bt_loop, name="WinBluetoothWatch", daemon=True)
        self._os_bt_thread.start()
        self._telemetry_thread = threading.Thread(target=self._telemetry_loop, name="DeviceTelemetryWorker", daemon=True)
        self._telemetry_thread.start()
        self._burst_thread = threading.Thread(target=self._burst_watch_loop, name="BleBurstWatch", daemon=True)
        self._burst_thread.start()
        self._start_ble_watcher()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_worker.set()
        self._burst_event.set()
        self._hci_watcher.stop()
        self._spp.disconnect(notify=False)
        self._stop_ble_watcher()

    def _stop_ble_watcher(self) -> None:
        watcher = self._ble_watcher
        self._ble_watcher = None
        if watcher is not None:
            try:
                watcher.stop()
            except Exception:
                pass

    def _on_radio_change(self, available: bool) -> None:
        self._log_event("radio_state", f"available={int(available)}")
        if not available:
            # Release RFCOMM socket & BLE watcher immediately so Windows PnP / driver resets are never blocked
            self._spp.disconnect(notify=False)
            self._stop_ble_watcher()
            with self._lock:
                self._os_conn_states.clear()
                self.snapshot["spp_connected"] = False
                self.snapshot["os_connected"] = False
                self.snapshot["connected"] = False
                self.snapshot["anc_supported"] = False
                self.snapshot["updated_at"] = time.time()
                snap = copy.deepcopy(self.snapshot)
            self._prev_spp_connected = False
            self.on_state_update(snap)
            return

        # Radio returned (e.g. driver restart or resume from sleep): restart BLE watcher & refresh paired devices
        if not self._stop_event.is_set():
            if self._ble_watcher is None:
                self._start_ble_watcher()
            self._radio_rescan_needed = True
            self._spp_reset_backoff = True
            self._wake_worker.set()

    def get_snapshot(self) -> dict:
        with self._lock:
            return copy.deepcopy(self.snapshot)

    def list_paired_devices(self, refresh: bool = True) -> list[dict]:
        if refresh:
            try:
                devices = asyncio.run(_enumerate_paired_bluetooth_devices_async())
                with self._lock:
                    self._paired_devices = devices
                return devices
            except Exception:
                pass
        with self._lock:
            return copy.deepcopy(self._paired_devices)

    def _switch_active_device_locked(
        self,
        name: str,
        mac: str,
        brand: Optional[str] = None,
        os_connected: Optional[bool] = None,
        preserve_battery: bool = False,
    ) -> bool:
        """Switch active device in snapshot. Caller must hold self._lock. Returns True if device changed."""
        norm_mac = _normalize_mac(mac) if mac else ""
        cur_mac = self.snapshot.get("mac", "")
        cur_name = self.snapshot.get("device_name", "")
        cur_brand = self.snapshot.get("brand", "")
        resolved_brand = brand or detect_device_brand(name or cur_name)
        changed = (
            bool(norm_mac and norm_mac != cur_mac)
            or (not norm_mac and bool(name and name != cur_name))
            or (resolved_brand != cur_brand)
        )

        if changed:
            self._spp.disconnect(notify=False)
            self._prev_spp_connected = False
            self._prev_case_battery = None
            self._prev_is_charging = None
            self._case_sampled = False
            self.snapshot["spp_connected"] = False
            self.snapshot["anc_supported"] = False
            self.snapshot["anc"] = {"mode": None, "level": None, "options": ["cancellation", "normal", "awareness"]}
            self.snapshot["in_ear"] = None
            self.snapshot["software_ver"] = ""
            self.snapshot["dual_connect"] = []
            if not norm_mac:
                # Never carry over the previous device's Classic MAC to a MAC-less BLE device!
                self.snapshot["mac"] = ""
            if not preserve_battery:
                self.snapshot["battery"] = _empty_battery()
                self.snapshot["battery_source"] = ""
                self.snapshot["battery_available"] = False

        if name:
            self.snapshot["device_name"] = name
        if norm_mac:
            self.snapshot["mac"] = norm_mac
        self.snapshot["brand"] = resolved_brand
        if os_connected is not None:
            self.snapshot["os_connected"] = bool(os_connected)
        elif norm_mac and norm_mac in self._os_conn_states:
            self.snapshot["os_connected"] = bool(self._os_conn_states[norm_mac])
        self.snapshot["connected"] = bool(self.snapshot["os_connected"] or self.snapshot["spp_connected"])
        self.snapshot["updated_at"] = time.time()
        return changed

    def select_device(self, name: str, address: str) -> None:
        mac = _normalize_mac(address)
        with self._lock:
            os_conn = self._os_conn_states.get(mac, False)
            self._switch_active_device_locked(name=name, mac=mac, os_connected=os_conn, preserve_battery=False)
            snap = copy.deepcopy(self.snapshot)
        self._wake_worker.set()
        self.on_state_update(snap)

    def set_anc_mode(self, mode: str) -> bool:
        if mode not in ("cancellation", "awareness", "normal"):
            return False
        if not self._spp.connected:
            return False
        ok = self._spp.set_anc_mode(mode)
        if ok:
            with self._lock:
                self.snapshot["anc"]["mode"] = mode
                snap = copy.deepcopy(self.snapshot)
            self.on_state_update(snap)
        return ok

    def get_ble_radar(self) -> dict:
        now = time.time()
        with self._lock:
            items = []
            for addr, info in list(self._ble_devices.items()):
                age = now - info["last_seen"]
                if age > 25:
                    continue
                items.append(
                    {
                        "address": addr,
                        "name": info["name"] or "Huawei / Xiaomi BLE",
                        "brand": info.get("brand", "huawei"),
                        "company_id": f"0x{info['company_id']:04X}",
                        "rssi": info["rssi"],
                        "payload_hex": info["payload_hex"],
                        "signature": info["sig"],
                        "battery_summary": info.get("battery_summary", ""),
                        "age_sec": round(age, 1),
                        "is_steady": (now - info["continuous_since"]) > 12.0,
                    }
                )
            items.sort(key=lambda x: x["rssi"], reverse=True)
            return {
                "ble_available": self._ble_available,
                "ble_error": self._ble_error,
                "devices": items[:12],
            }

    def _fire_trigger(self, reason: str, force_bypass_cooldown: bool = False) -> None:
        cfg = self.get_config().get("triggers", {})
        if not cfg.get("enabled", True):
            return
        now = time.monotonic()
        cooldown = max(3, int(cfg.get("ble_cooldown_sec", 10)))
        with self._lock:
            # Allow instant reopen after an explicit lid-close / disconnect
            reopen_after_close = (now - self._last_closed_ts) < cooldown and self._last_closed_ts > self._last_trigger_ts
            if not force_bypass_cooldown and not reopen_after_close and (now - self._last_trigger_ts) < cooldown:
                return
            self._last_trigger_ts = now
            if reason in ("os_connected", "connected"):
                self._last_connect_trigger_ts = now
            self.snapshot["trigger_reason"] = reason
            snap = copy.deepcopy(self.snapshot)
        self._log_event("trigger", f"{reason} dev={snap.get('device_name','')}")
        try:
            self.on_trigger(reason, snap)
            if reason in ("os_connected", "ble_lid_open"):
                self._wake_worker.set()
        except Exception:
            pass

    def _fire_close(self, reason: str) -> None:
        with self._lock:
            self._last_closed_ts = time.monotonic()
        try:
            if self.popup_active():
                self.on_close(reason)
        except Exception:
            pass

    # ---------- Huawei SPP Live Push Callbacks ----------
    def _on_spp_battery(self, bat: dict) -> None:
        trig_cfg = self.get_config().get("triggers", {})
        trigger_reason = ""
        close_reason = ""

        with self._lock:
            if self.snapshot.get("brand") != "huawei":
                return
            cur = self.snapshot["battery"]
            has_case_field = bool(bat.get("_has_case_field"))
            for k in ("left", "right", "case", "global"):
                if k in bat:
                    cur[k] = bat[k]
            for ck in ("left_charging", "right_charging", "case_charging", "buds_charging", "is_charging"):
                if ck in bat:
                    cur[ck] = bool(bat[ck])

            has_any = any(_valid_pct(cur.get(k)) for k in ("left", "right", "case", "global"))
            if has_any:
                self.snapshot["battery_source"] = "huawei_spp"
                self.snapshot["battery_available"] = True
            self.snapshot["updated_at"] = time.time()

            case_val = cur.get("case")
            is_charging = bool(cur.get("is_charging", False))
            case_valid = _valid_pct(case_val)

            recently_connected = (time.monotonic() - self._last_connect_trigger_ts) < 4.0
            if self._prev_spp_connected and not recently_connected:
                if (
                    trig_cfg.get("trigger_on_case_wake", True)
                    and case_valid
                    and case_val > 0
                    and (self._prev_case_battery is None or self._prev_case_battery <= 0)
                ):
                    trigger_reason = "case_opened"
                elif (
                    trig_cfg.get("trigger_on_charging_change", False)
                    and self._prev_is_charging is True
                    and is_charging is False
                ):
                    trigger_reason = "case_opened"

            # Lid-close heuristic: complete battery report had valid case previously, now case became unavailable
            if has_case_field:
                if self._case_sampled and not case_valid and self.popup_active():
                    close_reason = "case_closed"
                self._case_sampled = case_valid

            self._prev_case_battery = case_val if case_valid else None
            self._prev_is_charging = is_charging
            snap = copy.deepcopy(self.snapshot)

        self.on_state_update(snap)
        if close_reason:
            self._fire_close(close_reason)
        elif trigger_reason:
            self._fire_trigger(trigger_reason)

    def _on_spp_anc(self, anc: dict) -> None:
        with self._lock:
            self.snapshot["anc"] = anc
            self.snapshot["updated_at"] = time.time()
            snap = copy.deepcopy(self.snapshot)
        self.on_state_update(snap)

    def _on_spp_in_ear(self, in_ear: bool) -> None:
        with self._lock:
            self.snapshot["in_ear"] = bool(in_ear)
            self.snapshot["updated_at"] = time.time()
            snap = copy.deepcopy(self.snapshot)
        self.on_state_update(snap)

    def _on_spp_info(self, info: dict) -> None:
        with self._lock:
            if info.get("software_ver"):
                self.snapshot["software_ver"] = info["software_ver"]
            self.snapshot["updated_at"] = time.time()
            snap = copy.deepcopy(self.snapshot)
        self.on_state_update(snap)

    def _on_spp_dual_connect(self, devices: list[dict]) -> None:
        with self._lock:
            self.snapshot["dual_connect"] = devices
            self.snapshot["updated_at"] = time.time()
            snap = copy.deepcopy(self.snapshot)
        self.on_state_update(snap)

    def _on_spp_disconnect(self) -> None:
        with self._lock:
            was_spp = self.snapshot["spp_connected"]
            self.snapshot["spp_connected"] = False
            self.snapshot["anc_supported"] = False
            self.snapshot["connected"] = bool(self.snapshot.get("os_connected", False))
            if self.snapshot.get("battery_source") == "huawei_spp":
                self.snapshot["battery"] = _empty_battery()
                self.snapshot["battery_source"] = ""
                self.snapshot["battery_available"] = False
            self.snapshot["anc"] = {"mode": None, "level": None, "options": ["cancellation", "normal", "awareness"]}
            self.snapshot["in_ear"] = None
            self.snapshot["dual_connect"] = []
            self.snapshot["updated_at"] = time.time()
            snap = copy.deepcopy(self.snapshot)
        self._prev_spp_connected = False
        self._prev_case_battery = None
        self._prev_is_charging = None
        self._case_sampled = False
        self.on_state_update(snap)
        if was_spp:
            self._fire_close("spp_disconnected")

    # ---------- Channel 0: Kernel bthport.sys HCI / L2CAP Instant Events (0ms hardware notification) ----------
    def _lookup_watched_audio(self, mac: str) -> Optional[tuple[str, str]]:
        norm = _normalize_mac(mac)
        if not norm:
            return None
        with self._lock:
            meta = self._watched_audio_meta.get(norm)
            if meta is not None:
                return meta
        dev_cfg = (self.get_config() or {}).get("device", {})
        if _normalize_mac(dev_cfg.get("address", "")) == norm:
            name = dev_cfg.get("name") or "Bluetooth Audio"
            return name, detect_device_brand(name)
        return None

    def _on_kernel_hci_event(self, mac: str, conn_type: int, connected: bool) -> None:
        self._log_event("kernel_hci", f"mac={mac} type={conn_type} conn={int(connected)}")
        if conn_type != HCI_CONNECTION_TYPE_ACL:
            return
        meta = self._lookup_watched_audio(mac)
        if meta is None:
            return
        name, brand = meta
        self._handle_os_connection_change(mac, name, brand, connected, source="kernel_hci")

    def _on_kernel_l2cap_event(self, mac: str, psm: int, connected: bool) -> None:
        if not connected or psm not in (0x0019, 0x0003, 0x0017):
            return
        meta = self._lookup_watched_audio(mac)
        if meta is None:
            return
        self._log_event("kernel_l2cap", f"mac={mac} psm=0x{psm:04X}")
        name, brand = meta
        if psm == 0x0019:
            # A2DP stereo channel just bound: clear SPP grace wait so Huawei SPP connects immediately!
            with self._lock:
                self._spp_connect_after = 0.0
            self._wake_worker.set()
        self._handle_os_connection_change(mac, name, brand, True, source="kernel_l2cap")

    def _handle_os_connection_change(
        self,
        mac: str,
        name: str,
        brand: str,
        is_conn: bool,
        source: str = "winrt",
    ) -> None:
        trig_cfg = self.get_config().get("triggers", {})
        auto_switch = bool(trig_cfg.get("auto_switch_devices", True))
        selected_mac = _normalize_mac(self.get_config().get("device", {}).get("address", ""))

        with self._lock:
            prev_conn = self._os_conn_states.get(mac)
            if prev_conn is is_conn:
                return
            self._os_conn_states[mac] = is_conn
            active_mac = self.snapshot.get("mac", "")

            is_active = (mac == active_mac) or (not active_mac)
            should_switch = auto_switch and is_conn and (prev_conn is not True)

            if not is_active and not should_switch:
                return

            if should_switch and (mac != active_mac or brand != self.snapshot.get("brand")):
                keep_bat = (
                    brand == "xiaomi"
                    and self.snapshot.get("brand") == "xiaomi"
                    and self.snapshot.get("battery_source") == "xiaomi_ble"
                    and (time.monotonic() - self._last_xiaomi_ble_bat_ts) < 15.0
                )
                self._switch_active_device_locked(
                    name=name,
                    mac=mac,
                    brand=brand,
                    os_connected=True,
                    preserve_battery=keep_bat,
                )
            else:
                self.snapshot["os_connected"] = is_conn
                self.snapshot["connected"] = is_conn or self.snapshot["spp_connected"]
                if mac:
                    self.snapshot["mac"] = mac
                if brand:
                    self.snapshot["brand"] = brand
                if name:
                    self.snapshot["device_name"] = name
                if not is_conn:
                    self.snapshot["spp_connected"] = False
                    self.snapshot["anc_supported"] = False
                    self.snapshot["battery"] = _empty_battery()
                    self.snapshot["battery_source"] = ""
                    self.snapshot["battery_available"] = False
                    self.snapshot["anc"] = {"mode": None, "level": None, "options": ["cancellation", "normal", "awareness"]}
                    self.snapshot["in_ear"] = None
                    self.snapshot["dual_connect"] = []
                self.snapshot["updated_at"] = time.time()

            snap_copy = copy.deepcopy(self.snapshot)

        self._log_event("os_state", f"src={source} mac={mac} conn={int(is_conn)}")

        if not is_conn and mac == active_mac:
            self._spp.disconnect(notify=False)
            self._prev_spp_connected = False
            self._prev_case_battery = None
            self._prev_is_charging = None
            self._case_sampled = False
            self.on_state_update(snap_copy)
            self._fire_close("os_disconnected")
            return

        self.on_state_update(snap_copy)

        if prev_conn is not True and is_conn is True:
            # Give A2DP a brief head start on raw HCI ACL connect (cleared instantly once L2CAP A2DP binds)
            grace = 0.25 if source == "kernel_hci" else 0.10
            with self._lock:
                self._spp_connect_after = time.monotonic() + grace
            self._spp_reset_backoff = True
            if trig_cfg.get("trigger_on_connect", True):
                if auto_switch or not selected_mac or mac == selected_mac:
                    self._fire_trigger("os_connected", force_bypass_cooldown=True)
            self._wake_worker.set()
        elif is_conn:
            self._wake_worker.set()

    # ---------- Channel 1: Multi-Device Windows Bluetooth Connection Watcher ----------
    def _os_bt_loop(self) -> None:
        try:
            asyncio.run(self._os_bt_async_loop())
        except Exception:
            pass

    async def _os_bt_async_loop(self) -> None:
        try:
            from winsdk.windows.devices.bluetooth import BluetoothConnectionStatus, BluetoothDevice
        except Exception:
            return

        # mac -> (BluetoothDevice, token, name, brand)
        watchers: dict[str, tuple] = {}
        last_scan = 0.0

        while not self._stop_event.is_set():
            now = time.monotonic()
            try:
                # Avoid hammering Windows BT/PnP stack: every 6s if no devices/radio yet, else every 45s
                scan_interval = 6.0 if not watchers else 45.0
                if self._radio_rescan_needed or last_scan == 0.0 or (now - last_scan) >= scan_interval:
                    self._radio_rescan_needed = False
                    last_scan = now
                    paired = await _enumerate_paired_bluetooth_devices_async()

                    dev_cfg = self.get_config().get("device", {})
                    selected_mac = _normalize_mac(dev_cfg.get("address", ""))
                    auto_switch = bool(self.get_config().get("triggers", {}).get("auto_switch_devices", True))

                    # Decide which paired devices to watch (all audio devices when auto_switch=True, plus selected)
                    targets: dict[str, dict] = {}
                    for d in paired:
                        m = d["address"]
                        if (auto_switch and d["is_audio"]) or (selected_mac and m == selected_mac):
                            targets[m] = d

                    with self._lock:
                        self._paired_devices = paired
                        self._watched_audio_meta = {m: (d["name"], d["brand"]) for m, d in targets.items()}

                    # Remove unwatched devices
                    for m in list(watchers.keys()):
                        if m not in targets:
                            bt_dev, tok, _, _ = watchers.pop(m)
                            try:
                                bt_dev.remove_connection_status_changed(tok)
                                bt_dev.close()
                            except Exception:
                                pass

                    # Add new watched devices
                    for m, info in targets.items():
                        if m in watchers:
                            continue
                        mac_int = _mac_to_int(m)
                        if mac_int is None:
                            continue
                        dev = await BluetoothDevice.from_bluetooth_address_async(mac_int)
                        if dev is None:
                            continue
                        real_name = dev.name or info["name"]
                        brand = detect_device_brand(real_name)

                        def _make_cb(cb_mac, cb_name, cb_brand):
                            def _cb(sender, _args):
                                try:
                                    c = sender.connection_status == BluetoothConnectionStatus.CONNECTED
                                    self._handle_os_connection_change(cb_mac, cb_name, cb_brand, c, source="winrt")
                                except Exception:
                                    pass
                            return _cb

                        tok = dev.add_connection_status_changed(_make_cb(m, real_name, brand))
                        init_conn = dev.connection_status == BluetoothConnectionStatus.CONNECTED
                        watchers[m] = (dev, tok, real_name, brand)
                        with self._lock:
                            self._watched_audio_meta[m] = (real_name, brand)
                            if m not in self._os_conn_states:
                                self._os_conn_states[m] = init_conn

                    # Initialize baseline active device on first scan (prefer currently connected audio, else selected, else first Huawei/Xiaomi)
                    with self._lock:
                        if not self.snapshot.get("mac") or (
                            self.snapshot.get("mac") in self._os_conn_states and self.snapshot.get("updated_at", 0) == 0
                        ):
                            pick = None
                            if selected_mac and selected_mac in targets:
                                pick = targets[selected_mac]
                            for d in targets.values():
                                if self._os_conn_states.get(d["address"]):
                                    if pick is None or auto_switch:
                                        pick = d
                                        break
                            if pick is None and targets:
                                pick = next(iter(targets.values()))
                            if pick is not None:
                                m = pick["address"]
                                self._switch_active_device_locked(
                                    name=pick["name"],
                                    mac=m,
                                    brand=pick["brand"],
                                    os_connected=self._os_conn_states.get(m, False),
                                    preserve_battery=False,
                                )
                                snap0 = copy.deepcopy(self.snapshot)
                            else:
                                snap0 = None
                        else:
                            snap0 = None
                    if snap0 is not None:
                        self.on_state_update(snap0)
                        if snap0.get("os_connected"):
                            self._wake_worker.set()

                # Backup poll of watched devices in case a WinRT callback was coalesced
                for m, (bt_dev, _, real_name, brand) in list(watchers.items()):
                    try:
                        cur_conn = bt_dev.connection_status == BluetoothConnectionStatus.CONNECTED
                        prev_conn = self._os_conn_states.get(m)
                        if prev_conn is not None and cur_conn != prev_conn:
                            self._handle_os_connection_change(m, real_name, brand, cur_conn, source="winrt_poll")
                    except Exception:
                        pass
            except Exception:
                pass

            await asyncio.sleep(0.35)

        for bt_dev, tok, _, _ in watchers.values():
            try:
                bt_dev.remove_connection_status_changed(tok)
                bt_dev.close()
            except Exception:
                pass

    # ---------- Channel 2: Huawei SPP + Universal Windows System Battery Fallback ----------
    def _poll_windows_universal_battery(self, mac: str) -> None:
        """Read Windows DEVPKEY_Bluetooth_Battery (~4ms) as universal fallback for any Bluetooth device."""
        level = query_device_battery(mac)
        if not _valid_pct(level):
            return
        with self._lock:
            if self.snapshot.get("mac") != mac:
                return
            # Never overwrite higher-precision Huawei SPP or fresh Xiaomi BLE (< 15s) L/R/Case battery
            if self.snapshot.get("spp_connected") and self.snapshot.get("battery_source") == "huawei_spp":
                return
            if (
                self.snapshot.get("battery_source") == "xiaomi_ble"
                and (time.monotonic() - self._last_xiaomi_ble_bat_ts) < 15.0
            ):
                return

            cur = self.snapshot["battery"]
            changed = (
                cur.get("global") != level
                or self.snapshot.get("battery_source") != "windows_hfp"
                or not self.snapshot.get("battery_available")
            )
            cur["global"] = level
            self.snapshot["battery_source"] = "windows_hfp"
            self.snapshot["battery_available"] = True
            self.snapshot["updated_at"] = time.time()
            snap = copy.deepcopy(self.snapshot) if changed else None
        if snap is not None:
            self.on_state_update(snap)

    def _telemetry_loop(self) -> None:
        last_spp_refresh = 0.0
        last_win_bat_poll = 0.0
        last_polled_mac = ""
        spp_fail_count = 0
        while not self._stop_event.is_set():
            with self._lock:
                mac = self.snapshot.get("mac", "")
                brand = self.snapshot.get("brand", "generic")
                os_conn = bool(self.snapshot.get("os_connected", False))
                spp_after = self._spp_connect_after

            if mac != last_polled_mac:
                last_polled_mac = mac
                last_win_bat_poll = 0.0
                last_spp_refresh = 0.0
                spp_fail_count = 0

            if self._spp_reset_backoff:
                self._spp_reset_backoff = False
                spp_fail_count = 0

            if not mac or not os_conn:
                if self._spp.connected:
                    self._spp.disconnect(notify=True)
                spp_fail_count = 0
                self._wake_worker.wait(0.8)
                self._wake_worker.clear()
                continue

            now = time.monotonic()

            # A) Huawei devices: let Windows A2DP/HFP bind cleanly first, reading instant Windows battery (~4ms) meanwhile
            if brand == "huawei":
                if not self._spp.connected:
                    if last_win_bat_poll == 0.0 or (now - last_win_bat_poll) >= 2.0:
                        self._poll_windows_universal_battery(mac)
                        last_win_bat_poll = time.monotonic()
                    grace_rem = spp_after - time.monotonic()
                    if grace_rem > 0:
                        self._wake_worker.wait(min(grace_rem, 0.4))
                        self._wake_worker.clear()
                        continue
                    port = int(self.get_config().get("device", {}).get("spp_port", 1) or 1)
                    try:
                        self._spp.connect(mac, port=port, timeout=2.2)
                        spp_fail_count = 0
                        with self._lock:
                            if self.snapshot.get("mac") != mac:
                                self._spp.disconnect(notify=False)
                                continue
                            self.snapshot["spp_connected"] = True
                            self.snapshot["anc_supported"] = True
                            self.snapshot["connected"] = True
                            self.snapshot["updated_at"] = time.time()
                        self._prev_spp_connected = True
                        self.on_state_update(self.get_snapshot())
                        self._spp.sync_all()
                        last_spp_refresh = time.monotonic()
                    except Exception:
                        self._spp.disconnect(notify=False)
                        spp_fail_count += 1
                        self._poll_windows_universal_battery(mac)
                        backoff_table = (0.6, 1.5, 4.0, 10.0, 30.0)
                        retry_wait = backoff_table[min(spp_fail_count - 1, len(backoff_table) - 1)]
                        self._wake_worker.wait(retry_wait)
                        self._wake_worker.clear()
                        continue
                else:
                    # Faster polling (~0.55s visible, 2.0s idle) so reopening the case while connected reacts swiftly
                    interval = 0.55 if self.popup_active() else 2.0
                    if (now - last_spp_refresh) >= interval:
                        try:
                            self._spp.read_battery()
                            last_spp_refresh = time.monotonic()
                        except Exception:
                            self._spp.disconnect(notify=True)
            else:
                # B) Xiaomi & Generic devices: keep Huawei SPP closed, poll Windows universal battery
                if self._spp.connected:
                    self._spp.disconnect(notify=False)
                interval = 0.8 if self.popup_active() else 3.0
                if (now - last_win_bat_poll) >= interval:
                    self._poll_windows_universal_battery(mac)
                    last_win_bat_poll = time.monotonic()

            wait_s = 0.4 if self.popup_active() else 1.0
            self._wake_worker.wait(wait_s)
            self._wake_worker.clear()

    # ---------- Channel 3: Dual-Brand Native BLE Watcher (Huawei 0x027D + Xiaomi 0xFD2D/0x038F) ----------
    def _start_ble_watcher(self) -> None:
        try:
            import winsdk.windows.devices.bluetooth.advertisement as ble
            from winsdk.windows.storage.streams import DataReader

            watcher = ble.BluetoothLEAdvertisementWatcher()
            # PASSIVE scanning avoids 24/7 SCAN_REQ RF transmissions that contend with Classic BT/A2DP on combo Wi-Fi/BT radios
            watcher.scanning_mode = ble.BluetoothLEScanningMode.PASSIVE

            def on_received(sender, args):
                try:
                    self._handle_ble_packet(args, DataReader)
                except Exception:
                    pass

            watcher.add_received(on_received)
            watcher.start()
            self._ble_watcher = watcher
            self._ble_available = True
            self._ble_error = ""
        except Exception as e:
            self._ble_available = False
            self._ble_error = str(e)

    def _burst_watch_loop(self) -> None:
        """Close popup if a matched BLE lid-open burst ends (~1.6s silence) while not OS-connected."""
        while not self._stop_event.is_set():
            self._burst_event.wait(0.4)
            self._burst_event.clear()
            with self._lock:
                addr = self._burst_addr
                cnt = self._burst_count
                last_ts = self._burst_last_ts
                os_conn = bool(self.snapshot.get("os_connected", False))
            if addr and cnt >= 2 and (time.monotonic() - last_ts) >= 1.65:
                with self._lock:
                    self._burst_addr = None
                    self._burst_count = 0
                if not os_conn and self.popup_active():
                    self._fire_close("ble_burst_end")

    def _handle_ble_packet(self, args, DataReader) -> None:
        trig_cfg = self.get_config().get("triggers", {})
        ble_addr = f"{args.bluetooth_address:012X}"
        strength = getattr(args, "raw_signal_strength_in_dbm", None)
        if strength is None:
            strength = getattr(args, "raw_signal_strength_in_d_bm", None)
        rssi = int(strength if strength is not None else args.rssi)
        local_name = args.advertisement.local_name or ""
        now = time.time()
        mono = time.monotonic()

        # 1. Inspect Manufacturer Data (Huawei 0x027D / Honor 0x0642 / Xiaomi 0x038F)
        matched_cid = None
        mfg_bytes = b""
        xiaomi_mfg_bytes = None
        brand = ""

        for md in args.advertisement.manufacturer_data:
            cid = int(md.company_id)
            if cid in (HUAWEI_COMPANY_ID, HONOR_COMPANY_ID, XIAOMI_COMPANY_ID) or "FREEBUDS" in local_name.upper():
                dr = DataReader.from_buffer(md.data)
                raw = bytes(dr.read_byte() for _ in range(md.data.length))
                if cid == XIAOMI_COMPANY_ID:
                    xiaomi_mfg_bytes = raw
                    matched_cid = cid
                    mfg_bytes = raw
                    brand = "xiaomi"
                    break
                matched_cid = cid
                mfg_bytes = raw
                brand = "huawei"
                break

        # 2. Check Xiaomi Fast Connect Service Data (0xFD2D -> carries real L/R/Case battery!)
        # Note: Do NOT auto-trigger on Huawei 0xFDEE Service Data because FreeBuds 7i / phones broadcast
        # 0xFDEE continuously as a Find-My/Nearby heartbeat even when closed & disconnected.
        xiaomi_fc = None
        fd2d_payload = extract_service_data_16(args.advertisement, XIAOMI_FAST_CONNECT_UUID16, DataReader)
        if fd2d_payload:
            xiaomi_fc = parse_xiaomi_fast_connect(fd2d_payload, xiaomi_mfg_bytes)
            if xiaomi_fc is not None:
                brand = "xiaomi"
                matched_cid = XIAOMI_COMPANY_ID
                mfg_bytes = fd2d_payload

        if matched_cid is None:
            return

        if xiaomi_fc is not None:
            payload_hex = xiaomi_fc["payload_hex"]
            sig = xiaomi_fc["signature"]
            display_name = xiaomi_fc["model_name"]
            bat = xiaomi_fc.get("battery") or {}
            bat_parts = []
            if _valid_pct(bat.get("left")):
                bat_parts.append(f"L:{bat['left']}%")
            if _valid_pct(bat.get("right")):
                bat_parts.append(f"R:{bat['right']}%")
            if _valid_pct(bat.get("case")):
                bat_parts.append(f"盒:{bat['case']}%")
            battery_summary = " ".join(bat_parts)
        else:
            payload_hex = mfg_bytes.hex().upper()
            sig = payload_hex[:8] if len(payload_hex) >= 8 else payload_hex
            display_name = local_name or ("Xiaomi BLE" if brand == "xiaomi" else "Huawei / Nearby BLE")
            battery_summary = ""

        should_trigger = False
        updated_snap = None
        close_case_reason = ""

        with self._lock:
            prev = self._ble_devices.get(ble_addr)
            if prev is None:
                is_reappear = True
                payload_changed = False
                stable_transition = False
                continuous_since = now
                last_change_ts = now
            else:
                gap = now - prev["last_seen"]
                is_reappear = gap > 8.0
                payload_changed = (prev["payload_hex"] != payload_hex) and (len(payload_hex) >= 8)
                prev_change_ts = prev.get("last_change_ts", prev["first_seen"])
                # A real lid-open flips payload after being static >= 1.8s (unlike rotating-nonce phones that flip every packet)
                stable_transition = payload_changed and ((now - prev_change_ts) >= 1.8)
                continuous_since = now if is_reappear else prev["continuous_since"]
                last_change_ts = now if payload_changed else prev_change_ts

            self._ble_devices[ble_addr] = {
                "rssi": rssi,
                "name": display_name or (prev["name"] if prev else ""),
                "brand": brand,
                "company_id": matched_cid,
                "payload_hex": payload_hex,
                "sig": sig,
                "battery_summary": battery_summary,
                "first_seen": prev["first_seen"] if prev else now,
                "last_seen": now,
                "continuous_since": continuous_since,
                "last_change_ts": last_change_ts,
                "last_payload": prev["payload_hex"] if prev else "",
            }

            if len(self._ble_devices) > 64:
                for k in list(self._ble_devices.keys()):
                    if now - self._ble_devices[k]["last_seen"] > 60:
                        del self._ble_devices[k]

            # Track active burst heartbeat if this BLE packet matches active device
            if self._burst_addr == ble_addr:
                self._burst_count += 1
                self._burst_last_ts = mono
                self._burst_event.set()

            # Apply live Xiaomi 0xFD2D L/R/Case battery directly to snapshot if relevant!
            if xiaomi_fc is not None and xiaomi_fc.get("battery"):
                xm_mac = xiaomi_fc.get("mac", "")
                active_mac = self.snapshot.get("mac", "")
                auto_switch = bool(trig_cfg.get("auto_switch_devices", True))
                paired_macs = {d["address"]: d["name"] for d in self._paired_devices}
                matches_active = bool(xm_mac and xm_mac == active_mac) or (
                    self.snapshot.get("brand") == "xiaomi" and not xm_mac and not active_mac
                )
                matches_paired = bool(xm_mac and xm_mac in paired_macs)
                threshold = int(trig_cfg.get("ble_rssi_threshold", -68))
                bound_sig_l = (trig_cfg.get("ble_bound_signature") or "").strip().upper()
                bound_addr_l = (trig_cfg.get("ble_bound_address") or "").strip().upper()
                matches_bound_l = bool((bound_addr_l and ble_addr == bound_addr_l) or (bound_sig_l and sig == bound_sig_l))
                # Never let an unpaired, unbound nearby Xiaomi BLE packet hijack an active connected non-Xiaomi headset,
                # and require close proximity (>= -58 dBm) for unpaired Xiaomi discovery to avoid neighbor bleed-through.
                active_other_connected = bool(
                    self.snapshot.get("brand") != "xiaomi"
                    and (self.snapshot.get("os_connected") or self.snapshot.get("spp_connected"))
                )
                allow_unpaired_xm = (
                    auto_switch
                    and not active_other_connected
                    and not bool(trig_cfg.get("ble_only_when_bound", False))
                    and rssi >= max(threshold, -58)
                )

                if matches_active or matches_bound_l or (auto_switch and matches_paired) or allow_unpaired_xm:
                    xm_name = paired_macs.get(xm_mac) or xiaomi_fc["model_name"]
                    if not matches_active:
                        self._switch_active_device_locked(
                            name=xm_name,
                            mac=xm_mac,
                            brand="xiaomi",
                            os_connected=self._os_conn_states.get(xm_mac, False) if xm_mac else False,
                            preserve_battery=False,
                        )
                    elif xm_name and not self.snapshot.get("device_name"):
                        self.snapshot["device_name"] = xm_name

                    xm_bat = xiaomi_fc["battery"]
                    cur_bat = self.snapshot["battery"]
                    for k in (
                        "left",
                        "right",
                        "case",
                        "global",
                        "left_charging",
                        "right_charging",
                        "case_charging",
                        "buds_charging",
                        "is_charging",
                    ):
                        if k in xm_bat:
                            cur_bat[k] = xm_bat[k]
                    self.snapshot["battery_source"] = "xiaomi_ble"
                    self.snapshot["battery_available"] = True
                    self.snapshot["updated_at"] = now
                    self._last_xiaomi_ble_bat_ts = mono

                    # Lid-close detection for Xiaomi BLE: case reading disappeared
                    case_valid = _valid_pct(cur_bat.get("case"))
                    if self._case_sampled and not case_valid and self.popup_active():
                        close_case_reason = "case_closed"
                    self._case_sampled = case_valid
                    updated_snap = copy.deepcopy(self.snapshot)

        if updated_snap is not None:
            self.on_state_update(updated_snap)
        if close_case_reason:
            self._fire_close(close_case_reason)
            return

        if not trig_cfg.get("ble_enabled", True) or not trig_cfg.get("enabled", True):
            return

        threshold = int(trig_cfg.get("ble_rssi_threshold", -68))
        if rssi < threshold:
            return

        bound_sig = (trig_cfg.get("ble_bound_signature") or "").strip().upper()
        bound_addr = (trig_cfg.get("ble_bound_address") or "").strip().upper()
        only_when_bound = bool(trig_cfg.get("ble_only_when_bound", False))
        auto_switch = bool(trig_cfg.get("auto_switch_devices", True))

        is_steady_ambient = (now - continuous_since) > 12.0

        # Xiaomi Fast Connect 0xFD2D with real battery is an explicit earbud lid-open broadcast!
        if xiaomi_fc is not None and xiaomi_fc.get("battery") is not None:
            xm_mac = xiaomi_fc.get("mac", "")
            with self._lock:
                selected_mac = _normalize_mac(self.get_config().get("device", {}).get("address", ""))
                paired_macs = {d["address"] for d in self._paired_devices}
                other_connected = bool(
                    self.snapshot.get("brand") != "xiaomi"
                    and (self.snapshot.get("os_connected") or self.snapshot.get("spp_connected"))
                )
            is_paired_or_bound = bool(
                (xm_mac and (xm_mac == selected_mac or xm_mac in paired_macs))
                or (bound_addr and ble_addr == bound_addr)
                or (bound_sig and sig == bound_sig)
            )
            allowed = is_paired_or_bound or (
                auto_switch and not only_when_bound and not other_connected and rssi >= max(threshold, -58)
            )
            if allowed and (is_reappear or payload_changed or (xm_mac in paired_macs and not is_steady_ambient)):
                should_trigger = True
        elif bound_sig or bound_addr:
            matches_bound = (bound_addr and ble_addr == bound_addr) or (
                bound_sig and (payload_hex.startswith(bound_sig) or sig == bound_sig)
            )
            if matches_bound and (is_reappear or payload_changed):
                should_trigger = True
        elif not only_when_bound:
            # Never auto-trigger on bare unbound vendor Manufacturer Data (Huawei 0x027D / Honor 0x0642 / Xiaomi 0x038F)
            # without an explicit earbud name or 0xFD2D Fast Connect battery frame: nearby phones (e.g. HarmonyOS Share /
            # Nearby), watches, tablets, and closed-case BLE RPA address rotations emit intermittent 0x027D bursts that
            # otherwise cause ghost popups. Paired Huawei earbuds wake at 0ms via Kernel HCI ACL + SPP case_opened.
            if brand != "xiaomi" and "FREEBUDS" in local_name.upper():
                if (is_reappear and not is_steady_ambient) or (payload_changed and not is_steady_ambient):
                    should_trigger = True

        if should_trigger:
            with self._lock:
                self._burst_addr = ble_addr
                self._burst_count = 1
                self._burst_last_ts = mono
                # If a Huawei BLE lid-open arrives while card was showing another brand, switch back to paired Huawei device
                if brand == "huawei" and auto_switch and self.snapshot.get("brand") != "huawei":
                    for d in self._paired_devices:
                        if d.get("is_huawei"):
                            self._switch_active_device_locked(
                                name=d["name"],
                                mac=d["address"],
                                brand="huawei",
                                os_connected=self._os_conn_states.get(d["address"], False),
                                preserve_battery=False,
                            )
                            break
            self._burst_event.set()
            self._fire_trigger("ble_lid_open")
