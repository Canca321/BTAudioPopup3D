"""
Standalone native Huawei FreeBuds 7i (and compatible Huawei TWS) Bluetooth Classic SPP/RFCOMM driver.
Uses Python's built-in AF_BLUETOOTH / BTPROTO_RFCOMM socket on Windows with zero external service dependency.
"""

from __future__ import annotations

import socket
import threading
import time
from typing import Callable, Optional

CMD_INFO_READ = b"\x01\x07"
CMD_BATTERY_READ = b"\x01\x08"
CMD_BATTERY_NOTIFY = b"\x01\x27"
CMD_EVENT_NOTIFY = b"\x2b\x03"
CMD_ANC_WRITE = b"\x2b\x04"
CMD_IN_EAR_READ = b"\x2b\x25"
CMD_ANC_READ = b"\x2b\x2a"
CMD_DUAL_CONNECT_ENUMERATE = b"\x2b\x31"
CMD_DUAL_CONNECT_CHANGE = b"\x2b\x36"

ANC_MODE_MAP = {
    0: "normal",
    1: "cancellation",
    2: "awareness",
}
ANC_MODE_REVERSE = {v: k for k, v in ANC_MODE_MAP.items()}

CANCEL_LEVEL_MAP = {
    0: "normal",
    1: "comfort",
    2: "ultra",
    3: "dynamic",
}
AWARENESS_LEVEL_MAP = {
    1: "voice_boost",
    2: "normal",
}


def crc16_xmodem(data: bytes) -> bytes:
    """Compute big-endian CRC-16/XMODEM (poly 0x1021, init 0x0000)."""
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc.to_bytes(2, "big")


class HuaweiSppPackage:
    """Huawei 0x5A framed SPP packet with TLV parameters and CRC-16/XMODEM."""

    def __init__(
        self,
        cmd: bytes,
        parameters: Optional[list[tuple[int, bytes | int]]] = None,
    ):
        if len(cmd) != 2:
            raise ValueError("command_id must be 2 bytes")
        self.command_id = cmd
        self.parameters: dict[int, bytes] = {}
        if parameters:
            for p_type, p_val in parameters:
                if isinstance(p_val, int):
                    p_val = p_val.to_bytes(1, byteorder="big", signed=False)
                self.parameters[int(p_type)] = bytes(p_val)

    @staticmethod
    def read_rq(cmd: bytes, param_ids: list[int]) -> "HuaweiSppPackage":
        return HuaweiSppPackage(cmd, [(pid, b"") for pid in param_ids])

    @staticmethod
    def change_rq(cmd: bytes, parameters: list[tuple[int, bytes | int]]) -> "HuaweiSppPackage":
        return HuaweiSppPackage(cmd, parameters)

    def find_param(self, *param_ids: int) -> bytes:
        for pid in param_ids:
            if pid in self.parameters:
                return self.parameters[pid]
        return b""

    def to_bytes(self) -> bytes:
        body = bytearray(self.command_id)
        for p_type, p_val in self.parameters.items():
            body.append(p_type & 0xFF)
            body.append(len(p_val) & 0xFF)
            body.extend(p_val)
        header = b"\x5a" + (len(body) + 1).to_bytes(2, "big") + b"\x00"
        frame = header + bytes(body)
        return frame + crc16_xmodem(frame)

    @staticmethod
    def from_bytes(data: bytes, validate_checksum: bool = True) -> "HuaweiSppPackage":
        if len(data) < 8 or data[0] != 0x5A or data[3] != 0x00:
            raise ValueError("Invalid Huawei SPP header")
        length = int.from_bytes(data[1:3], "big")
        expected_len = length + 5
        if len(data) < expected_len:
            raise ValueError("Truncated Huawei SPP packet")
        frame = data[:expected_len]
        if validate_checksum and crc16_xmodem(frame[:-2]) != frame[-2:]:
            raise ValueError("CRC-16 checksum mismatch")

        cmd = frame[4:6]
        pkg = HuaweiSppPackage(cmd)
        pos = 6
        end = length + 3
        while pos + 2 <= end:
            p_type = frame[pos]
            p_len = frame[pos + 1]
            if pos + 2 + p_len > end:
                break
            pkg.parameters[p_type] = frame[pos + 2 : pos + 2 + p_len]
            pos += 2 + p_len
        return pkg


def parse_battery_package(pkg: HuaweiSppPackage) -> dict:
    """Parse 0x0108 / 0x0127 battery frame into normalized dict with per-component charging."""
    out: dict = {}
    p1 = pkg.find_param(1)
    if len(p1) == 1 and 0 <= p1[0] <= 100:
        out["global"] = int(p1[0])
    p2 = pkg.find_param(2)
    if len(p2) == 3:
        out["left"] = int(p2[0]) if 0 <= p2[0] <= 100 else None
        out["right"] = int(p2[1]) if 0 <= p2[1] <= 100 else None
        out["case"] = int(p2[2]) if 0 <= p2[2] <= 100 else None
        out["_has_case_field"] = True
    p3 = pkg.find_param(3)
    if len(p3) >= 3:
        out["left_charging"] = p3[0] == 1
        out["right_charging"] = p3[1] == 1
        out["case_charging"] = p3[2] == 1
        out["buds_charging"] = bool(out["left_charging"] or out["right_charging"])
        out["is_charging"] = bool(b"\x01" in p3)
    elif len(p3) > 0:
        chg = b"\x01" in p3
        out["is_charging"] = chg
        out["buds_charging"] = chg
    return out


def parse_anc_package(pkg: HuaweiSppPackage) -> Optional[dict]:
    """Parse 0x2b2a ANC status frame."""
    data = pkg.find_param(1)
    if len(data) != 2:
        return None
    level_byte, mode_byte = data[0], data[1]
    mode = ANC_MODE_MAP.get(mode_byte, "normal")
    level = "normal"
    if mode == "cancellation":
        level = CANCEL_LEVEL_MAP.get(level_byte, "normal")
    elif mode == "awareness":
        level = AWARENESS_LEVEL_MAP.get(level_byte, "normal")
    return {
        "mode": mode,
        "level": level,
        "options": ["cancellation", "normal", "awareness"],
    }


def parse_in_ear_package(pkg: HuaweiSppPackage) -> Optional[bool]:
    """Parse 0x2b25 wear state read or 0x2b03 wear notify frame."""
    if pkg.command_id == CMD_IN_EAR_READ:
        p1 = pkg.find_param(1)
        p2 = pkg.find_param(2)
        if len(p1) == 1 and len(p2) == 1:
            p3 = pkg.find_param(3)
            p4 = pkg.find_param(4)
            if len(p3) == 1 and len(p4) == 1:
                worn = (p1[0] == 1, p2[0] == 1)
                in_case = (p3[0] == 1, p4[0] == 1)
                return any(worn) and all(w or c for w, c in zip(worn, in_case))
            return (p1[0] == 1) or (p2[0] == 1)
        return None
    if pkg.command_id == CMD_EVENT_NOTIFY:
        val = pkg.find_param(8, 9)
        if len(val) == 1:
            return val[0] == 1
    return None


def parse_info_package(pkg: HuaweiSppPackage) -> dict:
    """Parse 0x0107 device info frame."""
    mapping = {
        3: "hardware_ver",
        7: "software_ver",
        10: "device_submodel",
        15: "device_model",
    }
    out: dict = {}
    for pid, key in mapping.items():
        raw = pkg.find_param(pid)
        if raw:
            out[key] = raw.decode("utf-8", errors="ignore").strip("\x00")
    return out


def parse_dual_connect_row(pkg: HuaweiSppPackage) -> Optional[dict]:
    """Parse a single 0x2b31 dual-connect device row."""
    mac = pkg.find_param(4).hex()
    if len(mac) < 12:
        return None
    p_idx = pkg.find_param(3)
    p_total = pkg.find_param(2)
    p_state = pkg.find_param(5)
    name = pkg.find_param(9).decode("utf-8", errors="ignore").strip("\x00")
    conn_state = p_state[0] if p_state else 0
    return {
        "index": int.from_bytes(p_idx, "big", signed=True) if p_idx else 0,
        "total": int.from_bytes(p_total, "big", signed=True) if p_total else 1,
        "mac": mac,
        "name": name or "Device",
        "connected": conn_state > 0,
        "playing": conn_state == 9,
    }


def build_anc_write_package(mode: str) -> HuaweiSppPackage:
    """Build 0x2b04 ANC mode switch packet for FreeBuds 7i."""
    mode_code = ANC_MODE_REVERSE.get(mode, 0)
    level_byte = 0x00 if mode_code == 0 else 0xFF
    return HuaweiSppPackage.change_rq(CMD_ANC_WRITE, [(1, bytes([mode_code, level_byte]))])


class HuaweiSppClient:
    """Persistent RFCOMM SPP client talking directly to HUAWEI FreeBuds."""

    def __init__(
        self,
        on_battery: Callable[[dict], None],
        on_anc: Callable[[dict], None],
        on_in_ear: Callable[[bool], None],
        on_info: Callable[[dict], None],
        on_dual_connect: Callable[[list[dict]], None],
        on_disconnect: Callable[[], None],
    ):
        self.on_battery = on_battery
        self.on_anc = on_anc
        self.on_in_ear = on_in_ear
        self.on_info = on_info
        self.on_dual_connect = on_dual_connect
        self.on_disconnect = on_disconnect

        self._sock: Optional[socket.socket] = None
        self._send_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._recv_thread: Optional[threading.Thread] = None
        self._pending: dict[bytes, tuple[threading.Event, list[HuaweiSppPackage]]] = {}
        self._dc_rows: dict[int, dict] = {}
        self._connected = False
        self._address = ""

    @property
    def connected(self) -> bool:
        return self._connected and self._sock is not None

    def connect(self, mac_address: str, port: int = 1, timeout: float = 4.0) -> bool:
        self.disconnect(notify=False)
        if not hasattr(socket, "AF_BLUETOOTH"):
            raise RuntimeError("当前 Python 环境不支持 Windows 蓝牙 RFCOMM (AF_BLUETOOTH)")

        sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        sock.settimeout(timeout)
        try:
            sock.connect((mac_address, int(port)))
            sock.settimeout(1.0)
        except Exception:
            try:
                sock.close()
            except Exception:
                pass
            raise

        self._sock = sock
        self._address = mac_address
        self._stop_event.clear()
        self._connected = True
        self._dc_rows.clear()
        self._recv_thread = threading.Thread(target=self._recv_loop, name="HuaweiSppRecv", daemon=True)
        self._recv_thread.start()
        return True

    def disconnect(self, notify: bool = False) -> None:
        was_connected = self._connected
        self._connected = False
        self._stop_event.set()
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
        with self._state_lock:
            for ev, _ in self._pending.values():
                ev.set()
            self._pending.clear()
        if notify and was_connected:
            try:
                self.on_disconnect()
            except Exception:
                pass

    def _send_raw(self, pkg: HuaweiSppPackage) -> None:
        sock = self._sock
        if sock is None or not self._connected:
            raise OSError("SPP socket not connected")
        raw = pkg.to_bytes()
        with self._send_lock:
            sock.sendall(raw)

    def send_request(self, pkg: HuaweiSppPackage, timeout: float = 2.5) -> Optional[HuaweiSppPackage]:
        ev = threading.Event()
        bucket: list[HuaweiSppPackage] = []
        with self._state_lock:
            self._pending[pkg.command_id] = (ev, bucket)
        try:
            self._send_raw(pkg)
            ev.wait(timeout=timeout)
            return bucket[0] if bucket else None
        finally:
            with self._state_lock:
                self._pending.pop(pkg.command_id, None)

    def read_battery(self) -> Optional[dict]:
        resp = self.send_request(HuaweiSppPackage.read_rq(CMD_BATTERY_READ, [1, 2, 3]), timeout=1.8)
        if resp is None:
            return None
        parsed = parse_battery_package(resp)
        if parsed:
            self.on_battery(parsed)
        return parsed

    def read_anc(self) -> Optional[dict]:
        resp = self.send_request(HuaweiSppPackage.read_rq(CMD_ANC_READ, [1, 2]), timeout=1.2)
        if resp is None:
            return None
        parsed = parse_anc_package(resp)
        if parsed:
            self.on_anc(parsed)
        return parsed

    def set_anc_mode(self, mode: str) -> bool:
        if mode not in ANC_MODE_REVERSE or not self.connected:
            return False
        try:
            self.send_request(build_anc_write_package(mode), timeout=1.5)
            readback = self.read_anc()
            return bool(readback and readback.get("mode") == mode)
        except Exception:
            return False

    def read_in_ear(self) -> Optional[bool]:
        resp = self.send_request(HuaweiSppPackage.read_rq(CMD_IN_EAR_READ, [1, 2, 3, 4]), timeout=1.2)
        if resp is None:
            return None
        val = parse_in_ear_package(resp)
        if val is not None:
            self.on_in_ear(val)
        return val

    def read_info(self) -> Optional[dict]:
        resp = self.send_request(HuaweiSppPackage.read_rq(CMD_INFO_READ, [3, 7, 10, 15]), timeout=1.2)
        if resp is None:
            return None
        info = parse_info_package(resp)
        if info:
            self.on_info(info)
        return info

    def request_dual_connect(self) -> None:
        self._dc_rows.clear()
        try:
            self._send_raw(HuaweiSppPackage(CMD_DUAL_CONNECT_ENUMERATE, [(1, b"")]))
        except Exception:
            pass

    def sync_all(self) -> None:
        self.read_battery()
        self.read_anc()
        self.read_in_ear()
        self.read_info()
        self.request_dual_connect()

    def _read_exact(self, sock: socket.socket, n: int) -> Optional[bytes]:
        buf = bytearray()
        while len(buf) < n:
            if self._stop_event.is_set():
                return None
            try:
                chunk = sock.recv(n - len(buf))
            except socket.timeout:
                if len(buf) == 0:
                    return b""
                continue
            if not chunk:
                return None
            buf.extend(chunk)
        return bytes(buf)

    def _recv_loop(self) -> None:
        sock = self._sock
        if sock is None:
            return
        try:
            while not self._stop_event.is_set() and self._connected:
                prefix = self._read_exact(sock, 1)
                if prefix is None:
                    break
                if prefix == b"" or prefix != b"\x5a":
                    continue
                len_bytes = self._read_exact(sock, 2)
                if not len_bytes or len(len_bytes) < 2:
                    break
                length = int.from_bytes(len_bytes, "big")
                if length < 3 or length > 2048:
                    continue
                rest = self._read_exact(sock, length + 2)
                if not rest or len(rest) < length + 2:
                    break
                raw = prefix + len_bytes + rest
                try:
                    pkg = HuaweiSppPackage.from_bytes(raw, validate_checksum=False)
                except ValueError:
                    continue
                self._dispatch_package(pkg)
        except OSError:
            pass
        finally:
            self.disconnect(notify=True)

    def _dispatch_package(self, pkg: HuaweiSppPackage) -> None:
        with self._state_lock:
            waiter = self._pending.get(pkg.command_id)
            if waiter is not None:
                ev, bucket = waiter
                bucket.append(pkg)
                ev.set()
                return

        cmd = pkg.command_id
        if cmd in (CMD_BATTERY_READ, CMD_BATTERY_NOTIFY):
            parsed = parse_battery_package(pkg)
            if parsed:
                self.on_battery(parsed)
        elif cmd == CMD_ANC_READ:
            parsed = parse_anc_package(pkg)
            if parsed:
                self.on_anc(parsed)
        elif cmd == CMD_IN_EAR_READ:
            val = parse_in_ear_package(pkg)
            if val is not None:
                self.on_in_ear(val)
        elif cmd == CMD_EVENT_NOTIFY:
            wear = parse_in_ear_package(pkg)
            if wear is not None:
                self.on_in_ear(wear)
            anc_evt = pkg.find_param(1)
            if len(anc_evt) == 1 and 0 <= anc_evt[0] <= 2:
                threading.Thread(target=self._safe_read_anc, daemon=True).start()
        elif cmd == CMD_DUAL_CONNECT_ENUMERATE:
            row = parse_dual_connect_row(pkg)
            if row is not None:
                self._dc_rows[row["index"]] = row
                connected_list = [
                    {"name": r["name"], "playing": r["playing"]}
                    for _, r in sorted(self._dc_rows.items())
                    if r["connected"]
                ]
                self.on_dual_connect(connected_list)
        elif cmd == CMD_DUAL_CONNECT_CHANGE:
            threading.Thread(target=self.request_dual_connect, daemon=True).start()

    def _safe_read_anc(self) -> None:
        try:
            time.sleep(0.1)
            self.read_anc()
        except Exception:
            pass
