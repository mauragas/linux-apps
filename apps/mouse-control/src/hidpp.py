#!/usr/bin/env python3
"""Minimal HID++ 2.0 client talking directly to a hidraw node.

Implements just what mouse-control needs for the MX Master 3S (and, by
construction, any HID++ 2.0 mouse): feature-index resolution via ROOT,
DEVICE NAME, ADJUSTABLE DPI, SMART SHIFT (V0 + enhanced), HIRES WHEEL,
THUMB WHEEL, REPROG CONTROLS (divert + button notifications), CHANGE HOST
and UNIFIED BATTERY.

Protocol notes (HID++ 2.0 spec):
- Report 0x11 (long, 20 bytes) is used for ALL requests:
    [type, device_index, feature_index, (function << 4) | sw_id, params...]
  Bluetooth HID++ devices (e.g. MX Master 3S) do not declare the short
  (0x10) report collection at all, so short requests are silently
  ignored by the device — so we simply always send long, which
  receivers and USB devices accept too. Responses/notifications may
  still arrive as either form and are parsed generically.
- Requests use sw_id 2; responses echo it; notifications have sw_id 0.
  ChangeHost uses sw_id 3 and expects no response (the link drops).
- HID++ 2.0 error reports (always long): byte 2 == 0xFF, byte 3 =
  original feature index, byte 4 = (orig function << 4) | orig sw_id,
  byte 5 = error code.
- Direct Bluetooth devices use device_index 0xFF.

Feature indices are always resolved at runtime via the ROOT feature;
nothing about a specific unit's table is hardcoded.
"""

import glob
import json
import logging
import os
import select
import struct
import sys
import threading
import time

log = logging.getLogger("mouse-control.hidpp")

REPORT_SHORT = 0x10
REPORT_LONG = 0x11
LONG_PARAM_LEN = 16
SHORT_PARAM_LEN = 3
HEADER_LEN = 4
DEVICE_INDEX_DIRECT = 0xFF
SW_ID = 2
SW_ID_NOACK = 3

# Feature IDs (HID++ 2.0 feature table)
F_ROOT = 0x0000
F_FEATURE_SET = 0x0001
F_DEVICE_NAME = 0x0005
F_UNIFIED_BATTERY = 0x1004
F_CHANGE_HOST = 0x1814
F_REPROG_V4 = 0x1B04
F_REPROG_V3 = 0x1B03
F_REPROG_V2_2 = 0x1B02
F_REPROG_V2 = 0x1B01
F_REPROG = 0x1B00
F_SMARTSHIFT = 0x2110
F_SMARTSHIFT_V2 = 0x2111
F_HIRES = 0x2121
F_THUMB_WHEEL = 0x2150
F_ADJUSTABLE_DPI = 0x2201

REPROG_IDS = (F_REPROG_V4, F_REPROG_V3, F_REPROG_V2_2, F_REPROG_V2, F_REPROG)

# CID (control id) -> our control name, REPROG CONTROLS info bytes 0-1.
# Verified against the device's REPROG CONTROLS map.
CID_TO_CONTROL = {
    0x0050: "left",
    0x0051: "right",
    0x0052: "middle",
    0x0053: "back",
    0x0056: "forward",
    0x00C3: "gesture",
    0x00C4: "smartshift",
}
CONTROL_TO_CID = {v: k for k, v in CID_TO_CONTROL.items()}

# ReprogControls reporting flags
REP_TEMP_DIVERTED = 0x01
REP_CHANGE_TEMP = 0x02
REP_RAWXY_DIVERTED = 0x10
REP_CHANGE_RAWXY = 0x20
DIVERT_FLAGS = REP_TEMP_DIVERTED | REP_CHANGE_TEMP | REP_CHANGE_RAWXY
UNDIVERT_FLAGS = REP_CHANGE_TEMP | REP_CHANGE_RAWXY

# ControlInfo flags
CI_TEMP_DIVERTABLE = 1 << 5
CI_PERSIST_DIVERTABLE = 1 << 6
CI_RAWXY = 1 << 0


class HidppError(Exception):
    def __init__(self, feature_index, function, code):
        self.feature_index = feature_index
        self.function = function
        self.code = code
        super().__init__(
            "HID++ error {} (feature idx {}, func {})".format(
                code, feature_index, function))


class UnsupportedFeature(Exception):
    def __init__(self, feature_id):
        self.feature_id = feature_id
        super().__init__("unsupported feature 0x{:04X}".format(feature_id))


def build_report(device_index, feature_index, function, params, sw_id=SW_ID):
    """Serialize a request as a long (0x11) report; see module docstring
    for why short reports are never sent."""
    params = bytes(params)
    rep = bytes([REPORT_LONG, device_index, feature_index,
                 ((function & 0x0F) << 4) | (sw_id & 0x0F)])
    return rep + params.ljust(LONG_PARAM_LEN, b"\x00")[:LONG_PARAM_LEN]


def parse_report(data):
    """Parse one raw report.

    Returns dict(type, device_index, feature, function, sw_id, params)
    or dict(error=True, code, feature, function, sw_id, device_index),
    or None when *data* is not an HID++ report at all (e.g. a plain HID
    mouse input report sharing the same hidraw node).
    """
    if len(data) < HEADER_LEN:
        return None
    rtype = data[0]
    if rtype not in (REPORT_SHORT, REPORT_LONG):
        return None
    devidx = data[1]
    third = data[2]
    func_swid = data[3]
    function = (func_swid >> 4) & 0x0F
    sw_id = func_swid & 0x0F
    if third == 0xFF:  # HID++ 2.0 error report (always long):
        # [type, devidx, 0xFF, orig_feature, (orig_func<<4)|orig_swid, code, ...]
        if len(data) < 6:
            return None
        return {
            "error": True,
            "device_index": devidx,
            "feature": data[3],
            "function": (data[4] >> 4) & 0x0F,
            "sw_id": data[4] & 0x0F,
            "code": data[5],
            "params": bytes(data[HEADER_LEN:]),
        }
    return {
        "error": False,
        "device_index": devidx,
        "feature": third,
        "function": function,
        "sw_id": sw_id,
        "params": bytes(data[HEADER_LEN:]),
    }


def find_hidraw_nodes():
    """List of (path, hid_id_product, bus) for every /dev/hidrawN backed
    by sysfs, sorted by path. *bus* is the HID bus number from HID_ID
    (5 = Bluetooth, 3 = USB, ...), or None when unparsable.

    Reads /sys/bus/hid/devices/*/uevent HID_ID lines so no ioctl or root
    is needed merely to enumerate candidates.
    """
    out = []
    for uevent in sorted(glob.glob("/sys/bus/hid/devices/*/uevent")):
        devdir = os.path.dirname(uevent)
        hid_id = None
        bus = None
        try:
            with open(uevent, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if line.startswith("HID_ID="):
                        # HID_ID=0005:0000046D:0000B034
                        parts = line.strip().split("=", 1)[1].split(":")
                        if len(parts) == 3:
                            bus = int(parts[0], 16)
                            hid_id = (int(parts[1], 16), int(parts[2], 16))
                        break
        except OSError:
            continue
        for link in glob.glob(os.path.join(devdir, "hidraw", "hidraw*")):
            name = os.path.basename(link)
            out.append(("/dev/" + name, hid_id, bus))
    out.sort()
    return out


def find_mouse_hidraw(vendor=0x046D, product=0xB034):
    """Path of the MX Master 3S hidraw node, or None.

    Bluetooth-direct first (bus 5); any other bus (USB cable / receiver
    sub-device) is accepted as a fallback.
    """
    fallback = None
    for path, hid_id, bus in find_hidraw_nodes():
        if hid_id == (vendor, product):
            if bus == 5:
                return path
            if fallback is None:
                fallback = path
    return fallback


class HidppDevice:
    """Thread-safe HID++ 2.0 client over one hidraw fd.

    A reader thread owns the fd: matching responses complete the pending
    call, everything else (sw_id 0) goes to notification handlers.
    Calls are serialized (one outstanding request).
    """

    def __init__(self, path, device_index=DEVICE_INDEX_DIRECT):
        self.path = path
        self.device_index = device_index
        self._fd = None
        self._thread = None
        self._closed = threading.Event()
        self._call_lock = threading.Lock()
        self._pending = None  # dict(feature, function, sw_id, event, result, error)
        self._handlers = {}   # (feature_idx, function) -> [callable(params)]
        self._feature_cache = {}  # feature_id -> (index, version)
        self.alive = False

    # -- lifecycle -------------------------------------------------------

    def open(self):
        self._fd = os.open(self.path, os.O_RDWR | os.O_NONBLOCK)
        self._closed.clear()
        self.alive = True
        self._thread = threading.Thread(
            target=self._reader_loop, name="hidpp-reader", daemon=True)
        self._thread.start()
        return self

    def close(self):
        self._closed.set()
        self.alive = False
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
        self._fail_pending(OSError("device closed"))

    def __enter__(self):
        return self.open()

    def __exit__(self, *exc):
        self.close()

    # -- reader thread ----------------------------------------------------

    def _reader_loop(self):
        fd = self._fd
        while not self._closed.is_set():
            try:
                rlist, _, _ = select.select([fd], [], [], 0.25)
            except (OSError, ValueError):
                break
            if not rlist:
                continue
            try:
                data = os.read(fd, 512)
            except BlockingIOError:
                continue
            except OSError:
                # BT link dropped / node vanished. Fail the pending call
                # and stop; the daemon re-opens on rediscovery.
                self.alive = False
                self._fail_pending(OSError("hidraw read failed (link down)"))
                break
            if not data:
                continue
            self._dispatch(data)

    def _dispatch(self, data):
        rep = parse_report(data)
        if rep is None or rep["device_index"] != self.device_index:
            return
        pend = self._pending
        if pend is not None:
            if rep["error"]:
                if (rep["function"] == pend["function"]
                        and rep["sw_id"] == pend["sw_id"]
                        and (rep["feature"] is None
                             or rep["feature"] == pend["feature"])):
                    pend["error"] = HidppError(
                        pend["feature"], pend["function"], rep["code"])
                    pend["event"].set()
                    return
            elif (rep["sw_id"] == pend["sw_id"]
                    and rep["feature"] == pend["feature"]
                    and rep["function"] == pend["function"]):
                pend["result"] = rep["params"]
                pend["event"].set()
                return
        if rep["sw_id"] == 0 and not rep["error"]:
            for cb in list(self._handlers.get((rep["feature"], rep["function"]), ())):
                try:
                    cb(rep["params"])
                except Exception:  # handlers must never kill the reader
                    log.exception("notification handler failed")

    def _fail_pending(self, exc):
        pend = self._pending
        if pend is not None:
            pend["error"] = exc
            pend["event"].set()

    def on_notification(self, feature_index, function, callback):
        with self._call_lock:
            self._handlers.setdefault((feature_index, function), []).append(callback)

    def clear_notifications(self):
        with self._call_lock:
            self._handlers.clear()

    # -- raw calls ---------------------------------------------------------

    def call(self, feature_index, function, params=b"", sw_id=SW_ID,
             timeout=2.0):
        with self._call_lock:
            return self._call_locked(feature_index, function, params, sw_id, timeout)

    def _call_locked(self, feature_index, function, params, sw_id, timeout):
        if self._fd is None or self._closed.is_set():
            raise OSError("device not open")
        pend = {
            "feature": feature_index,
            "function": function,
            "sw_id": sw_id,
            "event": threading.Event(),
            "result": None,
            "error": None,
        }
        self._pending = pend
        try:
            req = build_report(self.device_index, feature_index, function,
                               params, sw_id)
            os.write(self._fd, req)
            if not pend["event"].wait(timeout):
                raise TimeoutError(
                    "HID++ timeout feature {} func {}".format(
                        feature_index, function))
            if pend["error"] is not None:
                raise pend["error"]
            return pend["result"] or b""
        finally:
            if self._pending is pend:
                self._pending = None

    def call_no_response(self, feature_index, function, params=b""):
        """Fire-and-forget (sw_id 3); used by ChangeHost where the link
        is expected to drop before any reply could arrive."""
        if self._fd is None or self._closed.is_set():
            raise OSError("device not open")
        req = build_report(self.device_index, feature_index, function,
                           params, SW_ID_NOACK)
        with self._call_lock:
            os.write(self._fd, req)

    # -- feature resolution -------------------------------------------------

    def feature_index(self, feature_id):
        """(index, version) for *feature_id* via ROOT.GetFeature.

        NOTE: the feature ID is sent big-endian; little-endian only
        accidentally works for palindromic IDs like 0x2121.
        """
        if feature_id in self._feature_cache:
            return self._feature_cache[feature_id]
        params = bytes([(feature_id >> 8) & 0xFF, feature_id & 0xFF])
        resp = self.call(0, 0, params)           # ROOT idx 0, GetFeature func 0
        idx = resp[0] if resp else 0
        if idx == 0:
            raise UnsupportedFeature(feature_id)
        version = (resp[1] >> 4) & 0x0F if len(resp) > 1 else 0
        self._feature_cache[feature_id] = (idx, version)
        return idx, version

    def has_feature(self, feature_id):
        try:
            self.feature_index(feature_id)
            return True
        except (UnsupportedFeature, HidppError, OSError, TimeoutError):
            return False

    def call_feature(self, feature_id, function, params=b"", timeout=2.0):
        idx, _ver = self.feature_index(feature_id)
        return self.call(idx, function, params, timeout=timeout)

    def ping(self, byte=0x42):
        resp = self.call(0, 1, bytes([0, 0, byte]))  # ROOT Ping func 1
        return len(resp) > 2 and resp[2] == byte

    def get_version(self):
        resp = self.call(0, 1, b"")  # ROOT Ping with no payload -> version
        if resp and resp[0] == 0x11:
            return (1, 0)
        if len(resp) >= 2:
            return (resp[0], resp[1])
        return (2, 0)

    def enumerate_features(self):
        """All (index, feature_id) pairs via FEATURE_SET, for diagnostics."""
        idx, _ = self.feature_index(F_FEATURE_SET)
        count = self.call(idx, 0)[0]
        out = []
        for i in range(count):
            resp = self.call(idx, 1, bytes([i]))
            fid = (resp[0] << 8) | resp[1]
            out.append((i, fid))
        return out

    def device_name(self):
        idx, _ = self.feature_index(F_DEVICE_NAME)
        length = self.call(idx, 0)[0]
        name = b""
        offset = 0
        while offset < length:
            chunk = self.call(idx, 1, bytes([offset]))
            name += chunk[:LONG_PARAM_LEN]
            offset += LONG_PARAM_LEN
        return name[:length].decode("utf-8", "replace")

    # -- specific features ---------------------------------------------------

    @staticmethod
    def parse_battery(params):
        """Unified Battery (0x1004) GetStatus response.

        Format: [state of charge %, level bits, charging status,
        external power, ...]. Charging status byte (params[2]):
        0 discharging, 1 recharging, 2 slow recharge, 3 full,
        4 not charging (error). Same mapping as the kernel's
        hidpp20_unifiedbattery_map_status().
        """
        level = params[0] if params else None
        status_byte = params[2] if len(params) > 2 else None
        state = {
            0: "discharging", 1: "recharging", 2: "slow recharge",
            3: "full", 4: "not charging",
        }.get(status_byte, "unknown")
        return {"level": level, "status": state}

    def battery(self):
        # Function 1 is GetStatus. Function 0 is GetCapabilities, whose
        # response is [supported-level bitmask, flags, 0, ...] — on the
        # MX Master 3S that bitmask is 0x0F, which as a percentage reads
        # as a permanently stuck "15%" with a padding-zero status byte.
        # (The kernel driver likewise uses func 0x10 for GetStatus.)
        idx, _ = self.feature_index(F_UNIFIED_BATTERY)
        return self.parse_battery(self.call(idx, 1))

    # DPI (0x2201): 0 count, 1 list, 2 get, 3 set
    def dpi_list(self, sensor=0):
        params = bytes([sensor])
        resp = self.call_feature(F_ADJUSTABLE_DPI, 1, params)
        values, is_range, step = [], False, None
        for i in range(1, len(resp) - 1, 2):
            v = (resp[i] << 8) | resp[i + 1]
            if v == 0:
                break
            if v >= 0xE000:
                is_range = True
                step = v - 0xE000
            else:
                values.append(v)
        return {"values": values, "is_range": is_range, "step": step}

    def dpi_get(self, sensor=0):
        resp = self.call_feature(F_ADJUSTABLE_DPI, 2, bytes([sensor]))
        # [sensor, dpi_hi, dpi_lo, default_hi, default_lo, ...]
        cur = (resp[1] << 8) | resp[2] if len(resp) > 2 else None
        default = (resp[3] << 8) | resp[4] if len(resp) > 4 else None
        return {"current": cur, "default": default}

    def dpi_set(self, dpi, sensor=0):
        params = bytes([sensor, (dpi >> 8) & 0xFF, dpi & 0xFF])
        self.call_feature(F_ADJUSTABLE_DPI, 3, params)

    # SMARTSHIFT: 0x2110 V0 (get 0 / set 1), 0x2111 enhanced (caps 0 / get 1 / set 2)
    def smartshift_get(self):
        if self.has_feature(F_SMARTSHIFT_V2):
            idx, _ = self.feature_index(F_SMARTSHIFT_V2)
            caps = self.call(idx, 0)
            st = self.call(idx, 1)
            return {
                "version": 2,
                "active": bool(st[0] - 1) if st else False,
                "threshold": st[1] if len(st) > 1 else 0,
                "torque": st[2] if len(st) > 2 else None,
                "torque_capable": bool(caps[0] & 0x01) if caps else False,
                "max_torque": caps[3] if len(caps) > 3 else 100,
            }
        idx, _ = self.feature_index(F_SMARTSHIFT)
        st = self.call(idx, 0)
        return {
            "version": 1,
            "active": bool(st[0] - 1) if st else False,
            "threshold": st[1] if len(st) > 1 else 0,
            "torque": st[2] if len(st) > 2 else None,
            "torque_capable": False,
            "max_torque": None,
        }

    def smartshift_set(self, active=None, threshold=None, torque=None):
        # Read-modify-write: always send the full current state back so
        # fields we do not manage (e.g. V0 byte 2) are preserved.
        cur = self.smartshift_get()
        mode = 2 if cur["active"] else 1
        if active is not None:
            mode = 2 if active else 1
        thr = cur["threshold"] if threshold is None else threshold
        tor = cur["torque"] if torque is None else torque
        if cur["version"] == 2:
            idx, _ = self.feature_index(F_SMARTSHIFT_V2)
            params = bytes([mode, thr & 0xFF, (tor or 0) & 0xFF])
            self.call(idx, 2, params[:3])
        else:
            idx, _ = self.feature_index(F_SMARTSHIFT)
            params = bytes([mode, thr & 0xFF, (tor or 0) & 0xFF])
            self.call(idx, 1, params)

    # HIRES WHEEL (0x2121): caps 0, getMode 1, setMode 2
    HIRES_TARGET = 0x01
    HIRES_ON = 0x02
    HIRES_INVERT = 0x04

    def hires_caps(self):
        resp = self.call_feature(F_HIRES, 0)
        return {
            "multiplier": resp[0] if resp else None,
            "flags": resp[1] if len(resp) > 1 else 0,
        }

    def hires_get_mode(self):
        return self.call_feature(F_HIRES, 1)[0]

    def hires_set(self, on=None, invert=None):
        mode = self.hires_get_mode()
        if on is not None:
            mode = (mode | self.HIRES_ON) if on else (mode & ~self.HIRES_ON)
        if invert is not None:
            mode = ((mode | self.HIRES_INVERT) if invert
                    else (mode & ~self.HIRES_INVERT))
        self.call_feature(F_HIRES, 2, bytes([mode & 0xFF, 0, 0]))
        return mode

    # THUMB WHEEL (0x2150): info 0, status 1, setReporting 2, event 0
    def thumbwheel_info(self):
        r = self.call_feature(F_THUMB_WHEEL, 0)
        return {
            "native_res": ((r[0] << 8) | r[1]) if len(r) > 1 else 0,
            "diverted_res": ((r[2] << 8) | r[3]) if len(r) > 3 else 0,
            "default_direction": 1 if (len(r) > 4 and r[4]) else -1,
            "capabilities": r[5] if len(r) > 5 else 0,
        }

    def thumbwheel_status(self):
        r = self.call_feature(F_THUMB_WHEEL, 1)
        flags = r[1] if len(r) > 1 else 0
        return {
            "diverted": bool(r[0]) if r else False,
            "inverted": bool(flags & 0x01),
        }

    def thumbwheel_set(self, divert, invert):
        self.call_feature(F_THUMB_WHEEL, 2,
                          bytes([1 if divert else 0, 1 if invert else 0]))

    @staticmethod
    def parse_thumbwheel_event(params):
        if len(params) < 6:
            return None
        rotation = struct.unpack(">h", params[0:2])[0]
        return {
            "rotation": rotation,
            "timestamp": (params[2] << 8) | params[3],
            "rotation_status": params[4],
            "flags": params[5],
        }

    # REPROG CONTROLS: count 0, info 1, reporting get 2 / set 3 (V4)
    def reprog_feature(self):
        for fid in REPROG_IDS:
            if self.has_feature(fid):
                return fid
        raise UnsupportedFeature(F_REPROG_V4)

    def reprog_controls(self):
        fid = self.reprog_feature()
        idx, _ = self.feature_index(fid)
        count = self.call(idx, 0)[0]
        controls = []
        for i in range(count):
            r = self.call(idx, 1, bytes([i]))
            if len(r) < 9:
                continue
            controls.append({
                "index": i,
                "cid": (r[0] << 8) | r[1],
                "task": (r[2] << 8) | r[3],
                "flags": r[4],
                "position": r[5],
                "group": r[6],
                "group_mask": r[7],
                "additional_flags": r[8],
                "name": CID_TO_CONTROL.get((r[0] << 8) | r[1]),
                "divertable": bool(r[4] & (CI_TEMP_DIVERTABLE | CI_PERSIST_DIVERTABLE)),
                "rawxy": bool(r[8] & CI_RAWXY),
            })
        return controls

    def reprog_set_reporting(self, cid, task, diverted):
        """SetControlReporting (V4 func 3).

        Firmware quirk (verified live on MX Master 3S): the task bytes
        must repeat the CID. Sending the real task ID is rejected
        with HID++ error 2 (InvalidArgument). *task* is accepted for
        API clarity but intentionally unused.
        """
        fid = self.reprog_feature()
        idx, _ = self.feature_index(fid)
        flags = DIVERT_FLAGS if diverted else UNDIVERT_FLAGS
        params = bytes([(cid >> 8) & 0xFF, cid & 0xFF, flags,
                        (cid >> 8) & 0xFF, cid & 0xFF])
        self.call(idx, 3, params)

    @staticmethod
    def parse_diverted_buttons(params):
        """Pressed-CID set from a DivertedButtonEvent notification."""
        pressed = set()
        for i in range(0, len(params) - 1, 2):
            cid = (params[i] << 8) | params[i + 1]
            if cid == 0:
                break
            pressed.add(cid)
        return pressed

    # CHANGE HOST (0x1814): info 0, set 1 (no response)
    def host_info(self):
        r = self.call_feature(F_CHANGE_HOST, 0)
        return {
            "count": r[0] if r else 0,
            "current": r[1] if len(r) > 1 else None,
            "enhanced": bool(r[2] & 1) if len(r) > 2 else False,
        }

    def host_set(self, host):
        idx, _ = self.feature_index(F_CHANGE_HOST)
        self.call_no_response(idx, 1, bytes([host & 0xFF]))

    # -- diagnostics ---------------------------------------------------------

    def probe(self):
        """Read (almost) everything; used by --probe and tests."""
        out = {"path": self.path, "device_index": self.device_index}
        try:
            out["version"] = list(self.get_version())
        except Exception as exc:
            out["version_error"] = str(exc)
        try:
            out["name"] = self.device_name()
        except Exception as exc:
            out["name_error"] = str(exc)
        try:
            out["features"] = [[i, "0x%04X" % f] for i, f in self.enumerate_features()]
        except Exception as exc:
            out["features_error"] = str(exc)
        for key, fn in (
            ("dpi_list", lambda: self.dpi_list()),
            ("dpi", lambda: self.dpi_get()),
            ("smartshift", lambda: self.smartshift_get()),
            ("hires_caps", lambda: self.hires_caps()),
            ("hires_mode", lambda: hex(self.hires_get_mode())),
            ("thumbwheel_info", lambda: self.thumbwheel_info()),
            ("thumbwheel_status", lambda: self.thumbwheel_status()),
            ("controls", lambda: self.reprog_controls()),
            ("battery", lambda: self.battery()),
            ("hosts", lambda: self.host_info()),
        ):
            try:
                out[key] = fn()
            except Exception as exc:
                out[key + "_error"] = str(exc)
        return out


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else find_mouse_hidraw()
    if not path:
        print("mouse not found", file=sys.stderr)
        sys.exit(1)
    with HidppDevice(path) as dev:
        print(json.dumps(dev.probe(), indent=2, default=str))
