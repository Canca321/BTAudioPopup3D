"""
Xiaomi / Redmi TWS BLE Fast Connect (0xFD2D) & Manufacturer Data (0x038F) parser.

Protocol verified against LineageOS XiaomiTWS NearbyDevice.kt / DeviceBattery.kt / DeviceModel.kt:
  - Service Data 16-bit UUID 0xFD2D (AD Type 0x16, 24-byte payload):
      * payload[6:11] reversed -> 5-byte account key
      * payload[12]            -> Right earbud battery (bits 0..6 = 1..100%, bit 7 = charging)
      * payload[13]            -> Left earbud battery  (bits 0..6 = 1..100%, bit 7 = charging)
      * payload[14]            -> Case battery         (bits 0..6 = 1..100%, bit 7 = charging)
      * payload[16:18] LE      -> Product ID (PID)
      * payload[18:20] LE      -> Vendor ID (VID)
  - Manufacturer Data Company ID 0x038F (24-byte payload):
      * is_encrypted = bool(mfg[7] & 0x01)
      * offset = 18 if is_encrypted else 11
      * classic MAC = [mfg[off+1], mfg[off], mfg[off+2], mfg[off+5], mfg[off+4], mfg[off+3]]
"""

from __future__ import annotations

from typing import Optional

XIAOMI_COMPANY_ID = 0x038F
XIAOMI_FAST_CONNECT_UUID16 = 0xFD2D
XIAOMI_MIBEACON_UUID16 = 0xFE95
AD_TYPE_SERVICE_DATA_16 = 0x16

EXPECTED_DATA_LENGTH = 24

# Official (VID, PID) -> Market Name map for Xiaomi / Redmi earbuds
XIAOMI_MODELS: dict[tuple[int, int], str] = {
    (0x5A4D, 0xEA03): "Redmi AirDots 3 Pro",
    (0x5A4D, 0xEA0D): "Redmi AirDots 3 Pro 原神版",
    (0x2717, 0x5027): "Redmi Buds 3",
    (0x2717, 0x502A): "Redmi Buds 3",
    (0x2717, 0x5034): "Redmi Buds 4",
    (0x2717, 0x5037): "Redmi Buds 4",
    (0x2717, 0x5069): "Redmi Buds 4 活力版",
    (0x2717, 0x505F): "Redmi Buds 4 Active",
    (0x2717, 0x505D): "Redmi Buds 4 哈利·波特版",
    (0x5A4D, 0xEA0E): "Redmi Buds 4 Pro",
    (0x5A4D, 0xEA0F): "Redmi Buds 4 Pro",
    (0x2717, 0x506A): "Redmi Buds 5",
    (0x2717, 0x5075): "Redmi Buds 5",
    (0x2717, 0x506B): "Redmi Buds 5 AAPE",
    (0x2717, 0x506C): "Redmi Buds 5 Pro",
    (0x2717, 0x506D): "Redmi Buds 5 Pro",
    (0x2717, 0x506F): "Redmi Buds 5 Pro Gaming",
    (0x2717, 0x509F): "Redmi Buds 6",
    (0x2717, 0x50A0): "Redmi Buds 6",
    (0x2717, 0x5088): "Redmi Buds 6 活力版",
    (0x2717, 0x5089): "Redmi Buds 6 Active",
    (0x2717, 0x508A): "Redmi Buds 6 青春版",
    (0x2717, 0x508B): "Redmi Buds 6 Lite",
    (0x2717, 0x509B): "Redmi Buds 6 Play",
    (0x2717, 0x5095): "Redmi Buds 6S",
    (0x2717, 0x509D): "REDMI Buds 6 Pro",
    (0x2717, 0x509E): "Redmi Buds 6 Pro",
    (0x2717, 0x50AF): "REDMI Buds 6 Pro 电竞版",
    (0x2717, 0x50B9): "REDMI Buds 7S",
    (0x2717, 0x50E1): "REDMI Buds 8 活力版",
    (0x2717, 0x50E2): "REDMI Buds 8 Active",
    (0x2717, 0x50EE): "REDMI Buds 8 青春版",
    (0x2717, 0x50EF): "REDMI Buds 8 Lite",
    (0x2717, 0x50F2): "REDMI Buds 8",
    (0x2717, 0x50E3): "REDMI Buds 8 Pro",
    (0x2717, 0x50E5): "REDMI Buds 8 Pro",
    (0x2717, 0x509A): "REDMI Buds SE",
    (0x2717, 0x509C): "Xiaomi Air4 SE",
    (0x2717, 0x5026): "Xiaomi Buds 3",
    (0x2717, 0x502B): "Xiaomi Buds 3",
    (0x2717, 0x502D): "Xiaomi Buds 3T Pro",
    (0x2717, 0x5066): "Xiaomi 真无线降噪耳机 3 迪士尼100周年限定版",
    (0x2717, 0x5025): "Xiaomi Buds 3 Pro",
    (0x2717, 0x505E): "Xiaomi Buds 3 Star Wars",
    (0x2717, 0x505A): "Xiaomi Buds 3 Star Wars",
    (0x2717, 0x5044): "Xiaomi Buds 4",
    (0x2717, 0x5035): "Xiaomi Buds 4 Pro",
    (0x2717, 0x503B): "Xiaomi Buds 4 Pro",
    (0x2717, 0x5081): "Xiaomi Buds 5",
    (0x2717, 0x5082): "Xiaomi Buds 5",
    (0x2717, 0x50AD): "Xiaomi Buds 5 Pro",
    (0x2717, 0x50B4): "Xiaomi Buds 5 Pro",
    (0x2717, 0x50AB): "Xiaomi Buds 5 Pro Wi-Fi",
    (0x2717, 0x50AC): "Xiaomi Buds 5 Pro Wi-Fi",
    (0x2717, 0x50EA): "Xiaomi Buds 6",
    (0x2717, 0x507F): "Xiaomi 开放式耳机",
    (0x2717, 0x5080): "Xiaomi OpenWear Stereo",
    (0x2717, 0x50B8): "Xiaomi 开放式耳机 Pro",
    (0x2717, 0x50D7): "Xiaomi OpenWear Stereo Pro",
    (0x2717, 0x50B5): "Xiaomi 骨传导耳机2",
}


def decode_xiaomi_battery_byte(raw_byte: int) -> tuple[Optional[int], bool]:
    """Decode single Xiaomi battery byte: low 7 bits = 1..100%, bit 7 = charging."""
    level = int(raw_byte) & 0x7F
    charging = bool(int(raw_byte) & 0x80)
    if 1 <= level <= 100:
        return level, charging
    return None, False


def extract_xiaomi_classic_mac(mfg_data: bytes) -> str:
    """Extract classic Bluetooth MAC from Xiaomi 0x038F 24-byte Manufacturer Data."""
    if not mfg_data or len(mfg_data) != EXPECTED_DATA_LENGTH:
        return ""
    is_encrypted = bool(mfg_data[7] & 0x01)
    offset = 18 if is_encrypted else 11
    if offset + 5 >= len(mfg_data):
        return ""
    mac_bytes = bytes(
        [
            mfg_data[offset + 1],
            mfg_data[offset],
            mfg_data[offset + 2],
            mfg_data[offset + 5],
            mfg_data[offset + 4],
            mfg_data[offset + 3],
        ]
    )
    if mac_bytes == b"\x00\x00\x00\x00\x00\x00":
        return ""
    return ":".join(f"{b:02X}" for b in mac_bytes)


def parse_xiaomi_fast_connect(
    service_data: bytes,
    mfg_data: Optional[bytes] = None,
) -> Optional[dict]:
    """
    Parse Xiaomi Fast Connect 0xFD2D 24-byte service data (+ optional 0x038F mfg data).
    Returns dict with mac, model_name, vid, pid, account_key, battery, or None if invalid.
    """
    if not service_data or len(service_data) != EXPECTED_DATA_LENGTH:
        return None
    if mfg_data is not None and len(mfg_data) != EXPECTED_DATA_LENGTH:
        mfg_data = None

    right_lvl, right_chg = decode_xiaomi_battery_byte(service_data[12])
    left_lvl, left_chg = decode_xiaomi_battery_byte(service_data[13])
    case_lvl, case_chg = decode_xiaomi_battery_byte(service_data[14])

    pid = int.from_bytes(service_data[16:18], "little")
    vid = int.from_bytes(service_data[18:20], "little")
    account_key = service_data[6:11][::-1].hex().upper()
    classic_mac = extract_xiaomi_classic_mac(mfg_data) if mfg_data else ""
    model_name = XIAOMI_MODELS.get((vid, pid)) or f"Xiaomi Buds ({vid:04X}:{pid:04X})"

    has_any_bat = any(v is not None for v in (left_lvl, right_lvl, case_lvl))
    pair = [v for v in (left_lvl, right_lvl) if v is not None]
    global_lvl = min(pair) if pair else None

    battery = None
    if has_any_bat:
        battery = {
            "left": left_lvl,
            "right": right_lvl,
            "case": case_lvl,
            "global": global_lvl,
            "left_charging": left_chg,
            "right_charging": right_chg,
            "case_charging": case_chg,
            "buds_charging": bool(left_chg or right_chg),
            "is_charging": bool(left_chg or right_chg or case_chg),
            "_has_case_field": True,
        }

    return {
        "brand": "xiaomi",
        "mac": classic_mac,
        "model_name": model_name,
        "known_model": (vid, pid) in XIAOMI_MODELS,
        "vid": vid,
        "pid": pid,
        "account_key": account_key,
        "battery": battery,
        "payload_hex": service_data.hex().upper(),
        "signature": f"FD2D_{vid:04X}{pid:04X}",
    }


def extract_service_data_16(advertisement, target_uuid16: int, DataReader) -> Optional[bytes]:
    """Extract 16-bit Service Data payload (AD Type 0x16) from a WinRT BLE advertisement."""
    sections = getattr(advertisement, "data_sections", None)
    if not sections:
        return None
    for sec in sections:
        if int(getattr(sec, "data_type", -1)) != AD_TYPE_SERVICE_DATA_16:
            continue
        buf = sec.data
        length = int(getattr(buf, "length", 0))
        if length < 2:
            continue
        dr = DataReader.from_buffer(buf)
        raw = bytes(dr.read_byte() for _ in range(length))
        uuid16 = int.from_bytes(raw[:2], "little")
        if uuid16 == target_uuid16:
            return raw[2:]
    return None
