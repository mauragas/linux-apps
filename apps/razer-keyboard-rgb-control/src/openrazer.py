"""OpenRazer D-Bus client.

Talks to org.razer on the session bus using Gio, introspecting each object
once (cached) so method argument signatures drive variant building. Only
the daemon uses this; the GUI never does.
Importing this module does not require PyGObject -- HAVE_GIO reports whether
the bindings were available.
"""

import logging
import shutil
import subprocess

try:
    import gi

    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib

    HAVE_GIO = True
except Exception:  # noqa: BLE001 - daemon/--probe report this as unavailable
    Gio = None  # type: ignore[assignment]
    GLib = None  # type: ignore[assignment]
    HAVE_GIO = False

from lighting_restore import WAVE_LEFT, WAVE_RIGHT  # noqa: E402,F401
from selection_state import (  # noqa: E402
    clamp_brightness,
    clamp_byte,
    normalize_matrix_color,
    normalize_matrix_dimensions,
)

log = logging.getLogger("razer-keyboard-rgb-controld.openrazer")

RAZER_SERVICE = "org.razer"
RAZER_MANAGER_PATH = "/org/razer"
RAZER_DAEMON_IFACE = "razer.daemon"
RAZER_DEVICES_IFACE = "razer.devices"
RAZER_DEVICE_MISC_IFACE = "razer.device.misc"
RAZER_CHROMA_IFACE = "razer.device.lighting.chroma"
RAZER_BRIGHTNESS_IFACE = "razer.device.lighting.brightness"

TARGET_KEYBOARD_USB_IDS = ["1532:0A24"]
TARGET_KEYBOARD_NAME = "BlackWidow V3 Tenkeyless"

_DBUS_SERVICE_PATH = "/org/freedesktop/DBus"
_DBUS_SERVICE_IFACE = "org.freedesktop.DBus"
_DBUS_INTROSPECTABLE_IFACE = "org.freedesktop.DBus.Introspectable"
_DEFAULT_TIMEOUT_MS = 5000

UNAVAILABLE_REASON = (
    "OpenRazer was not found on the session bus. Install OpenRazer and "
    "ensure openrazer-daemon is running in your user session."
)
KEYBOARD_MISSING_REASON = (
    "OpenRazer is running, but the Razer BlackWidow V3 Tenkeyless was not detected."
)


def hash_identifier(value):
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        return None
    result = 2166136261
    for char in text:
        result ^= ord(char)
        result = (result * 16777619) & 0xFFFFFFFF
    return format(result, "08x")


def redact_device_serial(serial):
    hashed = hash_identifier(serial)
    return f"serial-{hashed[-6:]}" if hashed else "<unknown-device>"


def create_device_path(serial):
    return f"{RAZER_MANAGER_PATH}/device/{serial}"


def build_custom_matrix_payload(matrix_frame, rows, cols):
    if not isinstance(matrix_frame, list) or len(matrix_frame) != rows:
        received = len(matrix_frame) if isinstance(matrix_frame, list) else 0
        raise ValueError(f"Expected {rows} matrix rows but received {received}")
    payload = []
    for row_index in range(rows):
        row = matrix_frame[row_index]
        if not isinstance(row, list) or len(row) != cols:
            received = len(row) if isinstance(row, list) else 0
            raise ValueError(f"Expected {cols} columns in matrix row {row_index} but received {received}")
        payload.extend([row_index, 0, cols - 1])
        for col_index in range(cols):
            payload.extend(normalize_matrix_color(row[col_index]))
    return payload


def _variant_string(variant):
    result = variant.get_string()
    return result[0] if isinstance(result, tuple) else result


def _normalize_input(signature, value):
    if signature == "y":
        return clamp_byte(value)
    if signature == "d":
        return float(clamp_brightness(value))
    if signature == "b":
        return bool(value)
    if signature in ("s", "o"):
        return str(value)
    if signature in ("as", "ao"):
        return [str(item) for item in value] if isinstance(value, (list, tuple)) else []
    if signature == "ay":
        if isinstance(value, (list, tuple, bytes, bytearray)):
            return [clamp_byte(item) for item in value]
        return []
    return value


def _unpack_variant(variant):
    type_string = variant.get_type_string()
    if type_string in ("s", "o"):
        return _variant_string(variant)
    if type_string == "b":
        return variant.get_boolean()
    if type_string == "d":
        return variant.get_double()
    if type_string == "i":
        return variant.get_int32()
    if type_string == "u":
        return variant.get_uint32()
    if type_string == "n":
        return variant.get_int16()
    if type_string == "q":
        return variant.get_uint16()
    if type_string == "y":
        get_byte = getattr(variant, "get_byte", None)
        return get_byte() if callable(get_byte) else variant.get_uint32()
    if type_string.startswith("a") or variant.n_children() > 0:
        return [_unpack_variant(variant.get_child_value(i))
                for i in range(variant.n_children())]
    return None


def _unpack_reply(reply):
    if reply is None or reply.n_children() == 0:
        return None
    if reply.n_children() == 1:
        return _unpack_variant(reply.get_child_value(0))
    return [_unpack_variant(reply.get_child_value(i)) for i in range(reply.n_children())]


class OpenRazerClient:
    """Synchronous org.razer client with a per-path introspection cache."""

    def __init__(self):
        self._introspection_cache = {}
        self._session_connection = None

    # -- low-level D-Bus plumbing -------------------------------------------

    def _connection(self):
        if self._session_connection is None:
            self._session_connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        return self._session_connection

    def clear_introspection_cache(self, path=None):
        if path:
            self._introspection_cache.pop(path, None)
        else:
            self._introspection_cache.clear()

    def _call_raw(self, path, iface_name, method_name, params, reply_type):
        connection = self._connection()
        call_sync = getattr(connection, "call_sync", None)
        if call_sync is not None:
            return call_sync(
                RAZER_SERVICE, path, iface_name, method_name, params,
                reply_type, Gio.DBusCallFlags.NONE, _DEFAULT_TIMEOUT_MS, None,
            )
        raise RuntimeError("Gio.DBusConnection.call_sync is unavailable")

    def _has_name_owner(self, name):
        connection = self._connection()
        params = GLib.Variant("(s)", [name])
        reply = connection.call_sync(
            _DBUS_SERVICE_IFACE, _DBUS_SERVICE_PATH, _DBUS_SERVICE_IFACE,
            "NameHasOwner", params, GLib.VariantType("(b)"),
            Gio.DBusCallFlags.NONE, _DEFAULT_TIMEOUT_MS, None,
        )
        return bool(reply.get_child_value(0).get_boolean())

    def _introspect_path(self, path):
        if path not in self._introspection_cache:
            try:
                self._introspection_cache[path] = self._introspect_uncached(path)
            except Exception:
                self._introspection_cache.pop(path, None)
                raise
        return self._introspection_cache[path]

    def _introspect_uncached(self, path):
        reply = self._call_raw(
            path, _DBUS_INTROSPECTABLE_IFACE, "Introspect", None,
            GLib.VariantType("(s)"),
        )
        xml = _variant_string(reply.get_child_value(0))
        node_info = Gio.DBusNodeInfo.new_for_xml(xml)
        interfaces = {}
        for iface_info in node_info.interfaces or []:
            methods = {m.name: m for m in (iface_info.methods or [])}
            interfaces[iface_info.name] = {"info": iface_info, "methods": methods}
        return {"xml": xml, "interfaces": interfaces}

    @staticmethod
    def _method_map(introspection, iface_name):
        entry = introspection["interfaces"].get(iface_name)
        return entry["methods"] if entry else {}

    def _build_params(self, method_info, args):
        in_args = list(getattr(method_info, "in_args", []) or [])
        if not in_args:
            return None
        if len(in_args) != len(args):
            raise ValueError(f"Expected {len(in_args)} arguments but received {len(args)}")
        signatures = [arg.signature for arg in in_args]
        values = [_normalize_input(arg.signature, value)
                  for arg, value in zip(in_args, args)]
        return GLib.Variant("(" + "".join(signatures) + ")", values)

    def _call_method(self, path, iface_name, method_name, args=None, introspection=None):
        args = [] if args is None else list(args)
        object_info = introspection if introspection is not None else self._introspect_path(path)
        method_info = self._method_map(object_info, iface_name).get(method_name)
        if method_info is None:
            raise RuntimeError(f"{iface_name}.{method_name} is not available on {path}")
        reply = self._call_raw(
            path, iface_name, method_name,
            self._build_params(method_info, args), None,
        )
        return _unpack_reply(reply)

    # -- discovery ------------------------------------------------------------

    @staticmethod
    def _classify_device_role(name):
        return "keyboard" if isinstance(name, str) and TARGET_KEYBOARD_NAME in name else "other"

    @staticmethod
    def _extract_capabilities(introspection):
        chroma = OpenRazerClient._method_map(introspection, RAZER_CHROMA_IFACE)
        brightness = OpenRazerClient._method_map(introspection, RAZER_BRIGHTNESS_IFACE)
        return {
            "none": "setNone" in chroma,
            "spectrum": "setSpectrum" in chroma,
            "static": "setStatic" in chroma,
            "wave": "setWave" in chroma,
            "breathSingle": "setBreathSingle" in chroma,
            "customMatrix": "setCustom" in chroma and "setKeyRow" in chroma,
            "brightness": "getBrightness" in brightness and "setBrightness" in brightness,
        }

    def _call_or(self, thunk, fallback):
        try:
            return thunk()
        except Exception:  # noqa: BLE001 - per-getter fallback, like a catch-all handler
            return fallback

    def _load_device(self, serial):
        path = create_device_path(serial)
        introspection = self._introspect_path(path)
        name = self._call_or(
            lambda: self._call_method(path, RAZER_DEVICE_MISC_IFACE, "getDeviceName", [], introspection),
            serial,
        )
        device_type = self._call_or(
            lambda: self._call_method(path, RAZER_DEVICE_MISC_IFACE, "getDeviceType", [], introspection),
            "unknown",
        )
        firmware = self._call_or(
            lambda: self._call_method(path, RAZER_DEVICE_MISC_IFACE, "getFirmware", [], introspection),
            None,
        )
        has_matrix = bool(self._call_or(
            lambda: self._call_method(path, RAZER_DEVICE_MISC_IFACE, "hasMatrix", [], introspection),
            False,
        ))
        matrix_dimensions = None
        if has_matrix:
            matrix_dimensions = normalize_matrix_dimensions(self._call_or(
                lambda: self._call_method(
                    path, RAZER_DEVICE_MISC_IFACE, "getMatrixDimensions", [], introspection),
                None,
            ))
        keyboard_layout = self._call_or(
            lambda: self._call_method(path, RAZER_DEVICE_MISC_IFACE, "getKeyboardLayout", [], introspection),
            None,
        )
        capabilities = self._extract_capabilities(introspection)
        brightness = None
        if capabilities["brightness"]:
            brightness = self._call_or(
                lambda: self._call_method(path, RAZER_BRIGHTNESS_IFACE, "getBrightness", [], introspection),
                None,
            )
        return {
            "serial": serial,
            "path": path,
            "name": name,
            "role": self._classify_device_role(name),
            "type": device_type,
            "firmwareVersion": firmware,
            "brightness": brightness,
            "hasMatrix": has_matrix,
            "matrixDimensions": matrix_dimensions,
            "keyboardLayout": keyboard_layout,
            "capabilities": capabilities,
            "introspection": introspection,
        }

    @staticmethod
    def _unavailable_state(reason):
        return {
            "available": False,
            "reason": reason,
            "daemonVersion": None,
            "devices": [],
            "keyboard": None,
        }

    def discover_state(self):
        if not HAVE_GIO:
            return self._unavailable_state(
                "PyGObject (python3-gi) is not available; the daemon needs it for D-Bus."
            )
        try:
            service_available = self._has_name_owner(RAZER_SERVICE)
        except Exception:  # noqa: BLE001
            service_available = False

        if not service_available:
            self.clear_introspection_cache()
            return self._unavailable_state(UNAVAILABLE_REASON)

        daemon_version = self._call_or(
            lambda: self._call_method(RAZER_MANAGER_PATH, RAZER_DAEMON_IFACE, "version"), None
        )

        def _devices():
            result = self._call_method(RAZER_MANAGER_PATH, RAZER_DEVICES_IFACE, "getDevices")
            return result if isinstance(result, list) else []

        serials = _devices()
        devices = []
        for serial in serials:
            try:
                devices.append(self._load_device(str(serial)))
            except Exception as error:  # noqa: BLE001
                self.clear_introspection_cache(create_device_path(str(serial)))
                log.warning(
                    "Failed to load Razer device %s: %s",
                    redact_device_serial(str(serial)), error,
                )
        devices.sort(key=lambda device: str(device.get("name") or "").lower())
        keyboard = next((d for d in devices if d["role"] == "keyboard"), None)
        return {
            "available": True,
            "reason": None if keyboard else KEYBOARD_MISSING_REASON,
            "daemonVersion": daemon_version,
            "devices": devices,
            "keyboard": keyboard,
        }

    # -- device actions ---------------------------------------------------------

    def _call_device_method(self, device, iface_name, method_name, args=None):
        if not device:
            raise RuntimeError("No device is available for this action.")
        return self._call_method(
            device["path"], iface_name, method_name, args or [], device.get("introspection")
        )

    def apply_none(self, device):
        return self._call_device_method(device, RAZER_CHROMA_IFACE, "setNone")

    def apply_spectrum(self, device):
        return self._call_device_method(device, RAZER_CHROMA_IFACE, "setSpectrum")

    def apply_static(self, device, red, green, blue):
        return self._call_device_method(device, RAZER_CHROMA_IFACE, "setStatic", [red, green, blue])

    def apply_wave(self, device, direction):
        return self._call_device_method(device, RAZER_CHROMA_IFACE, "setWave", [direction])

    def apply_breath_single(self, device, red, green, blue):
        return self._call_device_method(
            device, RAZER_CHROMA_IFACE, "setBreathSingle", [red, green, blue]
        )

    def set_brightness(self, device, brightness):
        return self._call_device_method(
            device, RAZER_BRIGHTNESS_IFACE, "setBrightness", [brightness]
        )

    def apply_custom_matrix(self, device, matrix_frame):
        if not device:
            raise RuntimeError("No device is available for this action.")
        capabilities = device.get("capabilities") or {}
        if not capabilities.get("customMatrix"):
            raise RuntimeError("This device does not support custom matrix lighting.")
        dimensions = normalize_matrix_dimensions(device.get("matrixDimensions"))
        if not dimensions:
            raise RuntimeError("Matrix dimensions are unavailable for this device.")
        rows, cols = dimensions
        payload = build_custom_matrix_payload(matrix_frame, rows, cols)
        self._call_device_method(device, RAZER_CHROMA_IFACE, "setKeyRow", [payload])
        return self._call_device_method(device, RAZER_CHROMA_IFACE, "setCustom")

    # -- host helpers -------------------------------------------------------------

    def restart_openrazer_daemon(self):
        completed = subprocess.run(
            ["systemctl", "--user", "restart", "openrazer-daemon"],
            capture_output=True, text=True, timeout=30, check=False,
        )
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            raise RuntimeError(f"systemctl restart openrazer-daemon failed: {detail}")
        self.clear_introspection_cache()
        log.info("OpenRazer daemon restarted.")

    def is_target_keyboard_usb_present(self):
        lsusb_path = shutil.which("lsusb")
        if not lsusb_path:
            return False
        try:
            completed = subprocess.run(
                [lsusb_path], capture_output=True, text=True, timeout=10, check=False
            )
        except (OSError, subprocess.SubprocessError) as error:
            log.warning("Failed to start lsusb: %s", error)
            return False
        output = (completed.stdout or "").lower()
        return any(usb_id.lower() in output for usb_id in TARGET_KEYBOARD_USB_IDS)
