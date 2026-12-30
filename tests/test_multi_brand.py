import base64
import copy
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import bth_hci_watcher
import config_manager
import device_monitor
import huawei_spp
import motion
import user_media
import windows_battery
import xiaomi_ble


class _FakeBuffer:
    def __init__(self, data: bytes):
        self._data = bytes(data)
        self.length = len(self._data)


class _FakeDataReader:
    def __init__(self, data: bytes):
        self._data = bytes(data)
        self._pos = 0

    @classmethod
    def from_buffer(cls, buf: _FakeBuffer):
        return cls(buf._data)

    def read_byte(self) -> int:
        b = self._data[self._pos]
        self._pos += 1
        return b


class _FakeMfg:
    def __init__(self, company_id: int, data: bytes):
        self.company_id = company_id
        self.data = _FakeBuffer(data)


class _FakeSection:
    def __init__(self, data_type: int, data: bytes):
        self.data_type = data_type
        self.data = _FakeBuffer(data)


class _FakeAdv:
    def __init__(self, local_name="", manufacturer_data=None, data_sections=None):
        self.local_name = local_name
        self.manufacturer_data = list(manufacturer_data or [])
        self.data_sections = list(data_sections or [])


class _FakeBleArgs:
    def __init__(self, addr_int: int, rssi: int, adv: _FakeAdv):
        self.bluetooth_address = addr_int
        self.raw_signal_strength_in_dbm = rssi
        self.advertisement = adv


def _make_xiaomi_fd2d(
    vid: int = 0x2717,
    pid: int = 0x506C,
    left: int = 82,
    left_chg: bool = False,
    right: int = 90,
    right_chg: bool = True,
    case: int | None = 45,
    case_chg: bool = True,
    account_key_hex: str = "A1B2C3D4E5",
) -> bytes:
    buf = bytearray(24)
    buf[0] = 0x01
    buf[6:11] = bytes.fromhex(account_key_hex)[::-1]
    buf[12] = (right | (0x80 if right_chg else 0)) if right is not None else 0x7F
    buf[13] = (left | (0x80 if left_chg else 0)) if left is not None else 0x7F
    buf[14] = (case | (0x80 if case_chg else 0)) if case is not None else 0x7F
    buf[16:18] = pid.to_bytes(2, "little")
    buf[18:20] = vid.to_bytes(2, "little")
    return bytes(buf)


def _make_xiaomi_038f(mac: str = "11:22:33:44:55:66", encrypted: bool = False) -> bytes:
    raw_mac = bytes(int(p, 16) for p in mac.split(":"))
    buf = bytearray(24)
    buf[7] = 0x01 if encrypted else 0x00
    off = 18 if encrypted else 11
    # Reverse of [off+1, off, off+2, off+5, off+4, off+3]
    buf[off + 1] = raw_mac[0]
    buf[off] = raw_mac[1]
    buf[off + 2] = raw_mac[2]
    buf[off + 5] = raw_mac[3]
    buf[off + 4] = raw_mac[4]
    buf[off + 3] = raw_mac[5]
    return bytes(buf)


class TestXiaomiBleProtocol(unittest.TestCase):
    def test_decode_battery_byte(self):
        self.assertEqual(xiaomi_ble.decode_xiaomi_battery_byte(85), (85, False))
        self.assertEqual(xiaomi_ble.decode_xiaomi_battery_byte(0x80 | 64), (64, True))
        self.assertEqual(xiaomi_ble.decode_xiaomi_battery_byte(0x80 | 100), (100, True))
        self.assertEqual(xiaomi_ble.decode_xiaomi_battery_byte(0x00), (None, False))
        self.assertEqual(xiaomi_ble.decode_xiaomi_battery_byte(0x7F), (None, False))
        self.assertEqual(xiaomi_ble.decode_xiaomi_battery_byte(0x80), (None, False))
        self.assertEqual(xiaomi_ble.decode_xiaomi_battery_byte(0xFF), (None, False))

    def test_extract_classic_mac_plain_and_encrypted(self):
        plain = _make_xiaomi_038f("AA:BB:CC:DD:EE:FF", encrypted=False)
        enc = _make_xiaomi_038f("12:34:56:78:9A:BC", encrypted=True)
        self.assertEqual(xiaomi_ble.extract_xiaomi_classic_mac(plain), "AA:BB:CC:DD:EE:FF")
        self.assertEqual(xiaomi_ble.extract_xiaomi_classic_mac(enc), "12:34:56:78:9A:BC")
        self.assertEqual(xiaomi_ble.extract_xiaomi_classic_mac(b"\x00" * 24), "")
        self.assertEqual(xiaomi_ble.extract_xiaomi_classic_mac(b"\x01\x02"), "")

    def test_parse_fast_connect_redmi_buds_5_pro(self):
        fd2d = _make_xiaomi_fd2d(
            vid=0x2717,
            pid=0x506C,
            left=82,
            left_chg=False,
            right=90,
            right_chg=True,
            case=45,
            case_chg=True,
            account_key_hex="DEADBEEF01",
        )
        mfg = _make_xiaomi_038f("38:1C:4A:91:20:0F", encrypted=False)
        parsed = xiaomi_ble.parse_xiaomi_fast_connect(fd2d, mfg)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["model_name"], "Redmi Buds 5 Pro")
        self.assertTrue(parsed["known_model"])
        self.assertEqual(parsed["mac"], "38:1C:4A:91:20:0F")
        self.assertEqual(parsed["account_key"], "DEADBEEF01")
        bat = parsed["battery"]
        self.assertEqual(bat["left"], 82)
        self.assertEqual(bat["right"], 90)
        self.assertEqual(bat["case"], 45)
        self.assertEqual(bat["global"], 82)
        self.assertFalse(bat["left_charging"])
        self.assertTrue(bat["right_charging"])
        self.assertTrue(bat["buds_charging"])
        self.assertTrue(bat["case_charging"])
        self.assertTrue(bat["is_charging"])

    def test_parse_fast_connect_unknown_model_and_invalid_len(self):
        fd2d = _make_xiaomi_fd2d(vid=0x1234, pid=0x5678, left=50, right=50, case=None)
        parsed = xiaomi_ble.parse_xiaomi_fast_connect(fd2d)
        self.assertFalse(parsed["known_model"])
        self.assertEqual(parsed["model_name"], "Xiaomi Buds (1234:5678)")
        self.assertIsNone(parsed["battery"]["case"])
        self.assertIsNone(xiaomi_ble.parse_xiaomi_fast_connect(b"\x00" * 10))

    def test_extract_service_data_16(self):
        payload = _make_xiaomi_fd2d()
        adv = _FakeAdv(
            data_sections=[
                _FakeSection(0x09, b"ignored"),
                _FakeSection(0x16, b"\x2D\xFD" + payload),
            ]
        )
        got = xiaomi_ble.extract_service_data_16(adv, 0xFD2D, _FakeDataReader)
        self.assertEqual(got, payload)


class TestWindowsUniversalBattery(unittest.TestCase):
    def test_extract_mac_from_instance_id(self):
        self.assertEqual(
            windows_battery.extract_mac_from_instance_id(r"BTHENUM\DEV_AABBCCDDEE11\8&2A1B3C4D&0&BLUETOOTHDEVICE_AABBCCDDEE11"),
            "AA:BB:CC:DD:EE:11",
        )
        self.assertEqual(
            windows_battery.extract_mac_from_instance_id(
                r"BTHENUM\{0000111E-0000-1000-8000-00805F9B34FB}_LOCALMFG&000F\7&1234&0&381C4A91200F_C00000000"
            ),
            "38:1C:4A:91:20:0F",
        )
        self.assertEqual(
            windows_battery.extract_mac_from_instance_id(r"BTHLE\DEV_AABBCCDDEEFF\9&1122&0"),
            "AA:BB:CC:DD:EE:FF",
        )
        self.assertEqual(windows_battery.extract_mac_from_instance_id(r"BTHENUM\DEV_000000000000\0"), "")

    def test_live_setupapi_smoke(self):
        bats = windows_battery.query_all_windows_bt_batteries()
        self.assertIsInstance(bats, dict)
        for mac, level in bats.items():
            self.assertEqual(len(mac), 17)
            self.assertTrue(0 <= level <= 100)


class TestHuaweiSppProtocol(unittest.TestCase):
    def test_frame_roundtrip_and_crc(self):
        pkg = huawei_spp.HuaweiSppPackage(
            huawei_spp.CMD_BATTERY_READ,
            [(1, bytes([88])), (2, bytes([88, 86, 65])), (3, bytes([0, 1, 1]))],
        )
        raw = pkg.to_bytes()
        decoded = huawei_spp.HuaweiSppPackage.from_bytes(raw, validate_checksum=True)
        self.assertEqual(decoded.command_id, huawei_spp.CMD_BATTERY_READ)
        bat = huawei_spp.parse_battery_package(decoded)
        self.assertEqual(bat["left"], 88)
        self.assertEqual(bat["right"], 86)
        self.assertEqual(bat["case"], 65)
        self.assertFalse(bat["left_charging"])
        self.assertTrue(bat["right_charging"])
        self.assertTrue(bat["case_charging"])
        self.assertTrue(bat["buds_charging"])
        self.assertTrue(bat["_has_case_field"])

        corrupted = bytearray(raw)
        corrupted[-1] ^= 0xFF
        with self.assertRaises(ValueError):
            huawei_spp.HuaweiSppPackage.from_bytes(bytes(corrupted), validate_checksum=True)

    def test_anc_and_wear_parsers(self):
        anc_pkg = huawei_spp.HuaweiSppPackage(huawei_spp.CMD_ANC_READ, [(1, bytes([3, 1]))])
        anc = huawei_spp.parse_anc_package(anc_pkg)
        self.assertEqual(anc["mode"], "cancellation")
        self.assertEqual(anc["level"], "dynamic")

        write_pkg = huawei_spp.build_anc_write_package("awareness")
        self.assertEqual(write_pkg.find_param(1), bytes([2, 0xFF]))

        wear_pkg = huawei_spp.HuaweiSppPackage(
            huawei_spp.CMD_IN_EAR_READ,
            [(1, 1), (2, 0), (3, 0), (4, 1)],
        )
        self.assertTrue(huawei_spp.parse_in_ear_package(wear_pkg))


class TestMultiBrandCoexistenceMonitor(unittest.TestCase):
    def setUp(self):
        self.cfg = copy.deepcopy(config_manager.DEFAULT_CONFIG)
        self.triggers = []
        self.updates = []
        self.closes = []
        self.popup_shown = False

        self.mon = device_monitor.DeviceMonitor(
            get_config=lambda: copy.deepcopy(self.cfg),
            on_trigger=lambda reason, snap: (self.triggers.append((reason, snap)), setattr(self, "popup_shown", True)),
            on_state_update=lambda snap: self.updates.append(snap),
            on_close=lambda reason: (self.closes.append(reason), setattr(self, "popup_shown", False)),
            popup_active=lambda: self.popup_shown,
        )

    def test_brand_and_audio_candidate_filtering(self):
        self.assertEqual(device_monitor.detect_device_brand("HUAWEI FreeBuds 7i"), "huawei")
        self.assertEqual(device_monitor.detect_device_brand("Redmi Buds 5 Pro"), "xiaomi")
        self.assertEqual(device_monitor.detect_device_brand("Sony WH-1000XM5"), "generic")

        self.assertTrue(device_monitor.is_audio_device_candidate("HUAWEI FreeBuds 7i", 4))
        self.assertTrue(device_monitor.is_audio_device_candidate("Redmi Buds 5 Pro", 4))
        self.assertTrue(device_monitor.is_audio_device_candidate("AirPods Pro", 4))
        # Phones (major class 2) must NEVER be treated as audio earbud candidates
        self.assertFalse(device_monitor.is_audio_device_candidate("Pura 70 Pro", 2))
        self.assertFalse(device_monitor.is_audio_device_candidate("Xiaomi 14 Ultra", 2))

    def test_huawei_to_xiaomi_ble_coexistence_and_lid_close(self):
        # 1. Start with Huawei FreeBuds 7i active & SPP connected
        self.mon.select_device("HUAWEI FreeBuds 7i", "AA:BB:CC:DD:EE:11")
        with self.mon._lock:
            self.mon.snapshot["os_connected"] = True
            self.mon.snapshot["spp_connected"] = True
            self.mon.snapshot["anc_supported"] = True
        self.mon._on_spp_battery(
            {
                "left": 88,
                "right": 86,
                "case": 65,
                "global": 86,
                "left_charging": False,
                "right_charging": False,
                "case_charging": False,
                "buds_charging": False,
                "is_charging": False,
                "_has_case_field": True,
            }
        )
        snap_hw = self.mon.get_snapshot()
        self.assertEqual(snap_hw["brand"], "huawei")
        self.assertEqual(snap_hw["battery_source"], "huawei_spp")
        self.assertTrue(snap_hw["battery_available"])
        self.assertTrue(snap_hw["anc_supported"])

        # 2. Nearby Xiaomi phone broadcasting bare 0x038F (NO 0xFD2D) must NOT trigger or steal focus!
        bare_phone_adv = _FakeAdv(
            local_name="",
            manufacturer_data=[_FakeMfg(0x038F, _make_xiaomi_038f("DE:AD:BE:EF:00:01"))],
        )
        self.mon._handle_ble_packet(_FakeBleArgs(0x112233445566, -48, bare_phone_adv), _FakeDataReader)
        self.assertEqual(len(self.triggers), 0)
        self.assertEqual(self.mon.get_snapshot()["brand"], "huawei")

        # 3. Xiaomi Redmi Buds 5 Pro lid opens nearby (0xFD2D + 0x038F) -> paired/close auto-switches & triggers!
        self.mon._paired_devices = [
            {"name": "HUAWEI FreeBuds 7i", "address": "AA:BB:CC:DD:EE:11", "brand": "huawei", "is_audio": True, "is_huawei": True},
            {"name": "Redmi Buds 5 Pro", "address": "38:1C:4A:91:20:0F", "brand": "xiaomi", "is_audio": True, "is_huawei": False},
        ]
        xm_fd2d = _make_xiaomi_fd2d(vid=0x2717, pid=0x506C, left=75, right=78, case=92, case_chg=False)
        xm_038f = _make_xiaomi_038f("38:1C:4A:91:20:0F", encrypted=False)
        xm_adv = _FakeAdv(
            manufacturer_data=[_FakeMfg(0x038F, xm_038f)],
            data_sections=[_FakeSection(0x16, b"\x2D\xFD" + xm_fd2d)],
        )
        self.mon._handle_ble_packet(_FakeBleArgs(0xAABBCCDDEE11, -55, xm_adv), _FakeDataReader)

        self.assertEqual(len(self.triggers), 1)
        self.assertEqual(self.triggers[0][0], "ble_lid_open")
        snap_xm = self.mon.get_snapshot()
        self.assertEqual(snap_xm["brand"], "xiaomi")
        self.assertEqual(snap_xm["device_name"], "Redmi Buds 5 Pro")
        self.assertEqual(snap_xm["mac"], "38:1C:4A:91:20:0F")
        self.assertEqual(snap_xm["battery_source"], "xiaomi_ble")
        self.assertTrue(snap_xm["battery_available"])
        self.assertFalse(snap_xm["anc_supported"])
        self.assertEqual(snap_xm["battery"]["left"], 75)
        self.assertEqual(snap_xm["battery"]["right"], 78)
        self.assertEqual(snap_xm["battery"]["case"], 92)
        self.assertEqual(snap_xm["battery"]["global"], 75)

        # 4. Xiaomi case lid closes (case battery byte becomes invalid 0x7F while popup active) -> auto-closes popup!
        xm_closed_fd2d = _make_xiaomi_fd2d(vid=0x2717, pid=0x506C, left=75, right=78, case=None)
        xm_closed_adv = _FakeAdv(
            manufacturer_data=[_FakeMfg(0x038F, xm_038f)],
            data_sections=[_FakeSection(0x16, b"\x2D\xFD" + xm_closed_fd2d)],
        )
        self.mon._handle_ble_packet(_FakeBleArgs(0xAABBCCDDEE11, -55, xm_closed_adv), _FakeDataReader)
        self.assertEqual(self.closes, ["case_closed"])

    def test_ambient_fdee_and_steady_huawei_do_not_false_trigger(self):
        # 1. Continuous ambient Huawei 0xFDEE beacon (closed/disconnected FreeBuds 7i) must NOT false-trigger!
        fdee_adv = _FakeAdv(
            data_sections=[_FakeSection(0x16, b"\xEE\xFD" + bytes.fromhex("010203FF0C0100016302038AAB584F47F4107702"))]
        )
        self.mon._handle_ble_packet(_FakeBleArgs(0xAABBCCDDEE11, -36, fdee_adv), _FakeDataReader)
        self.assertEqual(len(self.triggers), 0)

        # 2. Steady ambient Huawei phone/tablet (>12s) changing payload must NOT false-trigger
        now = time.time()
        self.mon._ble_devices["9988776655BB"] = {
            "rssi": -52,
            "name": "Huawei / Nearby BLE",
            "brand": "huawei",
            "company_id": 0x027D,
            "payload_hex": "AABBCCDDEEFF0011",
            "sig": "AABBCCDD",
            "battery_summary": "",
            "first_seen": now - 20.0,
            "last_seen": now - 1.0,
            "continuous_since": now - 20.0,
            "last_change_ts": now - 20.0,
            "last_payload": "AABBCCDDEEFF0010",
        }
        steady_adv = _FakeAdv(manufacturer_data=[_FakeMfg(0x027D, bytes.fromhex("AABBCCDDEEFF0012"))])
        self.mon._handle_ble_packet(_FakeBleArgs(0x9988776655BB, -52, steady_adv), _FakeDataReader)
        self.assertEqual(len(self.triggers), 0)

        # 3. Unbound fresh anonymous Huawei 0x027D burst (e.g. nearby Pura 70 Pro waking up or closed-case RPA rotation)
        # must NEVER trigger a ghost ble_lid_open popup!
        fresh_phone_adv = _FakeAdv(
            local_name="",
            manufacturer_data=[_FakeMfg(0x027D, bytes.fromhex("0102030405060708090A"))],
        )
        self.mon._handle_ble_packet(_FakeBleArgs(0x66778899AABB, -42, fresh_phone_adv), _FakeDataReader)
        self.assertEqual(len(self.triggers), 0)

        # 4. Explicit bound BLE signature still triggers when the user bound it in BLE Radar
        self.cfg["triggers"]["ble_bound_signature"] = "11223344"
        bound_adv = _FakeAdv(
            local_name="",
            manufacturer_data=[_FakeMfg(0x027D, bytes.fromhex("1122334455667788"))],
        )
        self.mon._handle_ble_packet(_FakeBleArgs(0x1122334455AA, -50, bound_adv), _FakeDataReader)
        self.assertEqual(len(self.triggers), 1)
        self.assertEqual(self.triggers[0][0], "ble_lid_open")

    def test_unpaired_macless_xiaomi_ble_never_corrupts_huawei_brand_or_mac(self):
        # Start with Huawei FreeBuds 7i selected & disconnected
        self.mon._watched_audio_meta["AA:BB:CC:DD:EE:11"] = ("HUAWEI FreeBuds 7i", "huawei")
        self.mon._os_conn_states["AA:BB:CC:DD:EE:11"] = False
        self.mon.select_device("HUAWEI FreeBuds 7i", "AA:BB:CC:DD:EE:11")
        self.assertEqual(self.mon.get_snapshot()["brand"], "huawei")

        # 1. Neighbor's unpaired MAC-less Xiaomi 0xFD2D at -64 dBm must NOT hijack snapshot or trigger
        xm_fd2d = _make_xiaomi_fd2d(vid=0x2717, pid=0x506C, left=80, right=82, case=90)
        macless_xm_adv = _FakeAdv(data_sections=[_FakeSection(0x16, b"\x2D\xFD" + xm_fd2d)])
        self.mon._handle_ble_packet(_FakeBleArgs(0x778899AABBCC, -64, macless_xm_adv), _FakeDataReader)
        snap = self.mon.get_snapshot()
        self.assertEqual(snap["brand"], "huawei")
        self.assertEqual(snap["mac"], "AA:BB:CC:DD:EE:11")
        self.assertEqual(len(self.triggers), 0)

        # 2. Very close (-48 dBm) unpaired MAC-less Xiaomi 0xFD2D while disconnected switches cleanly AND clears mac=""
        self.mon._handle_ble_packet(_FakeBleArgs(0x778899AABBDD, -48, macless_xm_adv), _FakeDataReader)
        snap_xm = self.mon.get_snapshot()
        self.assertEqual(snap_xm["brand"], "xiaomi")
        self.assertEqual(snap_xm["mac"], "")  # MUST NOT keep Huawei's MAC!

        # 3. When Huawei FreeBuds 7i connects via Kernel HCI, brand & mac MUST restore cleanly to "huawei"!
        self.mon._on_kernel_hci_event("AA:BB:CC:DD:EE:11", 1, True)
        snap_hw = self.mon.get_snapshot()
        self.assertEqual(snap_hw["brand"], "huawei")
        self.assertEqual(snap_hw["mac"], "AA:BB:CC:DD:EE:11")
        self.assertEqual(snap_hw["device_name"], "HUAWEI FreeBuds 7i")
        self.assertTrue(snap_hw["os_connected"])

        # 4. While Huawei is connected, even a -45 dBm unpaired Xiaomi 0xFD2D must NOT steal active session!
        self.mon._handle_ble_packet(_FakeBleArgs(0x778899AABBEE, -45, macless_xm_adv), _FakeDataReader)
        snap_still_hw = self.mon.get_snapshot()
        self.assertEqual(snap_still_hw["brand"], "huawei")
        self.assertEqual(snap_still_hw["mac"], "AA:BB:CC:DD:EE:11")

    def test_kernel_hci_instant_trigger_and_dedup(self):
        # Kernel HCI ACL connect fires immediately for watched audio device, ignores phone & LE
        self.mon._watched_audio_meta["AA:BB:CC:DD:EE:11"] = ("HUAWEI FreeBuds 7i", "huawei")
        self.mon._os_conn_states["AA:BB:CC:DD:EE:11"] = False
        # Phone MAC not in watched_audio_meta -> ignored
        self.mon._on_kernel_hci_event("AA:BB:CC:DD:EE:22", 1, True)
        self.assertEqual(len(self.triggers), 0)
        # Transient LE event (type=3) -> ignored
        self.mon._on_kernel_hci_event("AA:BB:CC:DD:EE:11", 3, True)
        self.assertEqual(len(self.triggers), 0)
        # Classic ACL connect (type=1) -> triggers os_connected immediately!
        self.mon._on_kernel_hci_event("AA:BB:CC:DD:EE:11", 1, True)
        self.assertEqual(len(self.triggers), 1)
        self.assertEqual(self.triggers[0][0], "os_connected")
        # Subsequent duplicate WinRT callback -> deduplicated (no double popup!)
        self.mon._handle_os_connection_change("AA:BB:CC:DD:EE:11", "HUAWEI FreeBuds 7i", "huawei", True, source="winrt")
        self.assertEqual(len(self.triggers), 1)
        # Kernel HCI ACL disconnect -> immediately dismisses popup!
        self.mon._on_kernel_hci_event("AA:BB:CC:DD:EE:11", 1, False)
        self.assertIn("os_disconnected", self.closes)

    def test_kernel_hci_payload_parsers(self):
        import struct
        raw_hci = struct.pack("<QBB", 0xAABBCCDDEE11, 1, 1)
        self.assertEqual(bth_hci_watcher.parse_hci_event_payload(raw_hci), ("AA:BB:CC:DD:EE:11", 1, True))
        raw_l2cap = struct.pack("<QHBB", 0xAABBCCDDEE11, 0x0019, 1, 0)
        self.assertEqual(bth_hci_watcher.parse_l2cap_event_payload(raw_l2cap), ("AA:BB:CC:DD:EE:11", 0x0019, True, False))

    def test_universal_windows_battery_fallback_and_priority(self):
        # Generic headset (AirPods Pro) falls back to Windows universal battery
        self.mon.select_device("AirPods Pro", "AA:BB:CC:DD:EE:01")
        with mock.patch.object(device_monitor, "query_device_battery", return_value=84):
            self.mon._poll_windows_universal_battery("AA:BB:CC:DD:EE:01")
        snap = self.mon.get_snapshot()
        self.assertEqual(snap["brand"], "generic")
        self.assertEqual(snap["battery"]["global"], 84)
        self.assertIsNone(snap["battery"]["left"])
        self.assertIsNone(snap["battery"]["case"])
        self.assertEqual(snap["battery_source"], "windows_hfp")
        self.assertTrue(snap["battery_available"])
        self.assertFalse(snap["anc_supported"])

        # Priority guard: Windows HFP must NOT overwrite active Huawei SPP battery
        self.mon.select_device("HUAWEI FreeBuds 7i", "AA:BB:CC:DD:EE:11")
        with self.mon._lock:
            self.mon.snapshot["spp_connected"] = True
            self.mon.snapshot["battery_source"] = "huawei_spp"
            self.mon.snapshot["battery"]["left"] = 91
            self.mon.snapshot["battery"]["global"] = 91
            self.mon.snapshot["battery_available"] = True
        with mock.patch.object(device_monitor, "query_device_battery", return_value=50):
            self.mon._poll_windows_universal_battery("AA:BB:CC:DD:EE:11")
        self.assertEqual(self.mon.get_snapshot()["battery"]["global"], 91)
        self.assertEqual(self.mon.get_snapshot()["battery_source"], "huawei_spp")

        # Priority guard: Windows HFP must NOT overwrite fresh (<15s) Xiaomi BLE battery
        self.mon.select_device("Redmi Buds 5 Pro", "38:1C:4A:91:20:0F")
        with self.mon._lock:
            self.mon.snapshot["battery_source"] = "xiaomi_ble"
            self.mon.snapshot["battery"]["left"] = 70
            self.mon.snapshot["battery"]["right"] = 72
            self.mon.snapshot["battery"]["case"] = 80
            self.mon.snapshot["battery"]["global"] = 70
            self.mon.snapshot["battery_available"] = True
            self.mon._last_xiaomi_ble_bat_ts = time.monotonic()
        with mock.patch.object(device_monitor, "query_device_battery", return_value=60):
            self.mon._poll_windows_universal_battery("38:1C:4A:91:20:0F")
        self.assertEqual(self.mon.get_snapshot()["battery_source"], "xiaomi_ble")
        self.assertEqual(self.mon.get_snapshot()["battery"]["global"], 70)


class TestMotionConfigAndMedia(unittest.TestCase):
    def test_defaults(self):
        cfg = config_manager.DEFAULT_CONFIG
        self.assertTrue(cfg["triggers"]["auto_switch_devices"])
        self.assertEqual(cfg["popup"]["info_delay_ms"], 1600)
        self.assertEqual(cfg["popup"]["media_focus"], 50)
        self.assertEqual(cfg["popup"]["click_action"], "device")

    def test_motion_profiles(self):
        for style in ("spring", "glide", "side", "fade", "instant"):
            s, dur = motion.motion_settings({"window_animation": style, "window_speed": 1.0}, True)
            self.assertEqual(s, style)
            if style == "instant":
                self.assertEqual(dur, 0.0)
            else:
                self.assertGreater(dur, 0.0)
            dx, dy, a = motion.motion_frame(style, "bottom_center", True, 1.0)
            self.assertEqual((dx, dy, a), (0.0, 0.0, 255))
            _, _, a_exit = motion.motion_frame(style, "bottom_center", False, 1.0)
            self.assertEqual(a_exit, 0)

    def test_user_media_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            um = user_media.UserMedia(Path(tmp))
            self.assertIsNone(um.info())
            fake_mp4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
            um.replace("anime.mp4", base64.b64encode(fake_mp4).decode("ascii"))
            info = um.info()
            self.assertEqual(info["name"], "anime.mp4")
            self.assertEqual(info["type"], "video/mp4")
            mime, data = um.read(info["url"])
            self.assertEqual(mime, "video/mp4")
            self.assertEqual(data, fake_mp4)
            # Reload from disk
            um2 = user_media.UserMedia(Path(tmp))
            self.assertEqual(um2.info()["name"], "anime.mp4")
            # Reject spoofed header
            with self.assertRaises(ValueError):
                um2.replace("fake.mp4", base64.b64encode(b"NOT_AN_MP4_FILE_DATA").decode("ascii"))


class TestKernelHciWatcherPnpSafety(unittest.TestCase):
    def test_pnp_query_remove_releases_radio_handle_and_returns_true(self):
        import bth_hci_watcher as hci

        released_single = []
        released_all = []
        scheduled = []
        downs = []

        def fake_release_one(hr, hn):
            released_single.append((hr, hn))
            return True

        def fake_release_all():
            released_all.append(True)
            return True

        ret = hci.KernelBluetoothHciWatcher._handle_pnp_lifecycle_event(
            hci.DBT_DEVICEQUERYREMOVE,
            hci.DBT_DEVTYP_HANDLE,
            0x1234,
            0x5678,
            fake_release_one,
            fake_release_all,
            scheduled.append,
            lambda: downs.append("down"),
        )
        self.assertEqual(ret, 1)
        self.assertEqual(released_single, [(0x1234, 0x5678)])
        self.assertEqual(released_all, [])
        self.assertEqual(downs, ["down"])

    def test_pnp_interface_remove_and_arrival_reattach(self):
        import bth_hci_watcher as hci

        released_all = []
        scheduled = []
        downs = []

        ret1 = hci.KernelBluetoothHciWatcher._handle_pnp_lifecycle_event(
            hci.DBT_DEVICEREMOVECOMPLETE,
            hci.DBT_DEVTYP_DEVICEINTERFACE,
            0,
            0,
            lambda hr, hn: False,
            lambda: (released_all.append(True) or True),
            scheduled.append,
            lambda: downs.append("down"),
        )
        self.assertEqual(ret1, 1)
        self.assertEqual(len(released_all), 1)
        self.assertEqual(downs, ["down"])

        ret2 = hci.KernelBluetoothHciWatcher._handle_pnp_lifecycle_event(
            hci.DBT_DEVICEARRIVAL,
            hci.DBT_DEVTYP_DEVICEINTERFACE,
            0,
            0,
            lambda hr, hn: False,
            lambda: False,
            scheduled.append,
            lambda: downs.append("down"),
        )
        self.assertEqual(ret2, 1)
        self.assertEqual(scheduled, [1500])

    def test_power_suspend_and_resume_release_and_reattach(self):
        import bth_hci_watcher as hci

        released = []
        scheduled = []
        downs = []

        ret_susp = hci.KernelBluetoothHciWatcher._handle_power_event(
            hci.PBT_APMSUSPEND,
            lambda: (released.append(True) or True),
            scheduled.append,
            lambda: downs.append("down"),
        )
        self.assertEqual(ret_susp, 1)
        self.assertEqual(len(released), 1)
        self.assertEqual(downs, ["down"])

        ret_res = hci.KernelBluetoothHciWatcher._handle_power_event(
            hci.PBT_APMRESUMEAUTOMATIC,
            lambda: False,
            scheduled.append,
            lambda: downs.append("down"),
        )
        self.assertEqual(ret_res, 1)
        self.assertEqual(scheduled, [2000])


if __name__ == "__main__":
    unittest.main()
