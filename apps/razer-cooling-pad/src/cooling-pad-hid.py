#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import fcntl
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

try:
    import hid  # type: ignore[import-not-found]
except ImportError:
    hid = None

VID = "1532"
PID = "0f43"
REPORT_LEN = 91
REPORT_ID = 0x00
LIGHTING_LED_COUNT = 18
MIN_RPM = 500
MAX_RPM = 3200
RPM_STEP = 50
RPM_RANGE = MAX_RPM - MIN_RPM
DEVICE_NOT_FOUND_ERROR = "Razer Laptop Cooling Pad not found."
HIDRAW_NAME_PATTERN = re.compile(r"^hidraw\d+$")
TRANSACTION_ID = 0x3F
FAN_TRANSACTION_ID = 0x02
FAN_CURVE_ID = 0x05
FAN_GET_SUB_VERSION = 0x01
FAN_GET_COMMAND_ID = 0x81
ACTUAL_FAN_READ_ATTEMPTS = 8
ACTUAL_FAN_READ_RETRY_SECONDS = 0.2
FAN_REPORT_CODE_INDEX = 8
FAN_SUB_VERSION_INDEX = 9
FAN_CURVE_ID_INDEX = 10
FAN_VALUE_LOW_INDEX = 11
FAN_VALUE_HIGH_INDEX = 12
DEVICE_MODE_NORMAL = 0x00
DEVICE_MODE_DRIVER = 0x03
RESPONSE_STATUS_SUCCESS = 0x02
EXTENDED_MATRIX_VARIABLE_STORAGE = 0x01
EXTENDED_MATRIX_LED_ID = 0x05
EXTENDED_MATRIX_EFFECT_STATIC = 0x01
EXTENDED_MATRIX_EFFECT_BREATHING = 0x02
MAX_BRIGHTNESS = 0xFF
SHUTDOWN_BRIGHTNESS_PERCENT = 0
SHUTDOWN_FAN_PERCENT = 0
USB_UDEV_RULE_NAME = "71-razer-laptop-cooling-pad-usb.rules"
CONTROL_BUSY_RETRY_COUNT = 2
CONTROL_BUSY_RETRY_DELAY_MS = 150
FAN_VERIFY_DELAY_MS = 100
FAN_VERIFY_PERCENT_TOLERANCE = 5
FAN_VERIFY_TIMEOUT_MS = 2500
FAN_VERIFY_POLL_INTERVAL_MS = 100
FAN_KEEPALIVE_INTERVAL_MS = 750
FAN_KEEPALIVE_VERIFY_TIMEOUT_MS = 2500
FAN_KEEPALIVE_PID_BASENAME = f"razer-cooling-pad-fan-{os.getuid()}.pid"
FAN_KEEPALIVE_STATE_BASENAME = f"razer-cooling-pad-fan-{os.getuid()}.json"


def _parse_int_value(raw: str | None, *, minimum: int) -> int | None:
    """Parse an integer setting, clamped to ``minimum``; None if invalid."""
    if raw is None or not raw.strip():
        return None
    try:
        return max(minimum, int(raw.strip()))
    except ValueError:
        return None


def _env_int(name: str, default: int, *, minimum: int) -> int:
    """Integer tunable overridable via environment; invalid values fall back."""
    parsed = _parse_int_value(os.environ.get(name), minimum=minimum)
    return default if parsed is None else parsed


# Delay before the first "pad is off" notification of an episode (after
# login/daemon start and after every later on->off transition), how many
# times that notification is sent in total, and the interval between those
# sends. Configurable via the GUI (which writes the XDG config file below,
# read live by the daemon on every watch tick) and via environment
# variables, which override the config file, e.g. via a systemd user
# drop-in (`systemctl --user edit razer-cooling-pad.service`):
#   Environment=RAZER_COOLING_PAD_OFF_GRACE_SECONDS=20
#   Environment=RAZER_COOLING_PAD_OFF_NOTIFICATION_COUNT=3
#   Environment=RAZER_COOLING_PAD_OFF_NOTIFICATION_REPEAT_SECONDS=60
# A count of 1 restores the single-notification behavior. Invalid values
# are ignored (falling back to the next layer/default); counts below 1
# and delays below 0 are clamped. The constants below capture the
# environment layer at import for callers that pass no explicit settings.
OFF_GRACE_SECONDS = _env_int("RAZER_COOLING_PAD_OFF_GRACE_SECONDS", 20, minimum=0)
OFF_NOTIFICATION_COUNT = _env_int(
    "RAZER_COOLING_PAD_OFF_NOTIFICATION_COUNT", 3, minimum=1
)
OFF_NOTIFICATION_REPEAT_SECONDS = _env_int(
    "RAZER_COOLING_PAD_OFF_NOTIFICATION_REPEAT_SECONDS", 60, minimum=0
)
OFF_NOTIFICATION_DEFAULTS = {"delaySeconds": 20, "count": 3, "repeatSeconds": 60}
_OFF_NOTIFICATION_ENV_KEYS = {
    "delaySeconds": ("RAZER_COOLING_PAD_OFF_GRACE_SECONDS", 0),
    "count": ("RAZER_COOLING_PAD_OFF_NOTIFICATION_COUNT", 1),
    "repeatSeconds": ("RAZER_COOLING_PAD_OFF_NOTIFICATION_REPEAT_SECONDS", 0),
}
_OFF_NOTIFICATION_CONFIG_BASENAME = "off-notification.conf"


def off_notification_config_path() -> Path:
    config_home = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(config_home) / "razer-cooling-pad" / _OFF_NOTIFICATION_CONFIG_BASENAME


def read_off_notification_config(
    path: Path | None = None,
) -> dict[str, int]:
    """Settings from the GUI-written config file; only valid lines present."""
    text = read_text(path or off_notification_config_path())
    if text is None:
        return {}
    env_to_setting = {
        env_name: (setting, minimum)
        for setting, (env_name, minimum) in _OFF_NOTIFICATION_ENV_KEYS.items()
    }
    settings: dict[str, int] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, separator, raw_value = stripped.partition("=")
        if not separator:
            continue
        mapped = env_to_setting.get(key.strip())
        if mapped is None:
            continue
        setting, minimum = mapped
        parsed = _parse_int_value(raw_value, minimum=minimum)
        if parsed is not None:
            settings[setting] = parsed
    return settings


def resolve_off_notification_settings(
    path: Path | None = None,
) -> dict[str, int]:
    """Effective settings: defaults < config file < environment variables."""
    settings = dict(OFF_NOTIFICATION_DEFAULTS)
    settings.update(read_off_notification_config(path))
    for setting, (env_name, minimum) in _OFF_NOTIFICATION_ENV_KEYS.items():
        parsed = _parse_int_value(os.environ.get(env_name), minimum=minimum)
        if parsed is not None:
            settings[setting] = parsed
    return settings
WATCH_POLL_SECONDS = 5
OVERHEAT_REPEAT_SECONDS = 60
CPU_TEMP_THRESHOLD_C = 80
GPU_TEMP_THRESHOLD_C = 80
SSD_TEMP_THRESHOLD_C = 70
# Keep DEFAULT_FAN_PERCENT in sync with razer_cooling_pad.py and the fan
# percent in packaging/razer-cooling-pad.service.
DEFAULT_FAN_PERCENT = 20
BOOST_FAN_PERCENT = 30
BOOST_CPU_TEMP_THRESHOLD_C = 75
BOOST_GPU_TEMP_THRESHOLD_C = 75
BOOST_SSD_TEMP_THRESHOLD_C = 65
BOOST_SUSTAINED_SECONDS = 120
COOL_SUSTAINED_SECONDS = 120
CPU_HWMON_DRIVERS = {"k10temp", "coretemp", "zenpower"}
GPU_HWMON_DRIVERS = {"amdgpu", "nouveau"}
SSD_HWMON_DRIVERS = {"nvme"}
HWMON_TEMP_INPUT_PATTERN = re.compile(r"^temp(\d+)_input$")
NVME_DEVICE_PATTERN = re.compile(r"(nvme\d+)")
NOTIFY_APP_NAME = "Razer Cooling Pad"
# 0 = persistent: the boot-time "pad is off" reminder stays until dismissed,
# since the user may not be at the screen when it first appears.
INITIAL_NOTIFICATION_EXPIRE_MS = 0
OVERHEAT_NOTIFICATION_EXPIRE_MS = 120_000
PAD_OFF_RGB = (255, 0, 0)
PAD_ON_RGB = (0, 255, 0)
# Watcher LED effects: breathing red while the fan is off, static otherwise.
WATCH_EFFECT_STATIC = "static"
WATCH_EFFECT_BREATHING = "breathing"


class RazerProtocolError(RuntimeError):
    pass


_fan_keepalive_running = True


def _ioc(direction: int, type_: int, nr: int, size: int) -> int:
    ioc_nrbits = 8
    ioc_typebits = 8
    ioc_sizebits = 14
    ioc_nrshift = 0
    ioc_typeshift = ioc_nrshift + ioc_nrbits
    ioc_sizeshift = ioc_typeshift + ioc_typebits
    ioc_dirshift = ioc_sizeshift + ioc_sizebits
    return (
        (direction << ioc_dirshift)
        | (type_ << ioc_typeshift)
        | (nr << ioc_nrshift)
        | (size << ioc_sizeshift)
    )


IOC_WRITE = 1
IOC_READ = 2


def hidiocgfeature(length: int) -> int:
    return _ioc(IOC_READ | IOC_WRITE, ord("H"), 0x07, length)


def hidiosfeature(length: int) -> int:
    return _ioc(IOC_READ | IOC_WRITE, ord("H"), 0x06, length)


def read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def permission_hint(hidraw_path: str) -> str:
    return (
        f"Permission denied opening {hidraw_path}. Install the bundled udev rule "
        "for the Razer Laptop Cooling Pad and replug the device."
    )


def hid_module_hint() -> str:
    return (
        "Cooling-pad fan control requires the Python `hid` module. "
        "On Debian / Ubuntu install `python3-hid`, then try again."
    )


def usb_permission_hint() -> str:
    return (
        "Cooling-pad fan control currently lacks USB-device access for the Python `hid` backend. "
        f"Install the bundled {USB_UDEV_RULE_NAME} udev rule, then replug the device."
    )


def _private_fallback_runtime_dir() -> Path:
    """Per-user 0700 directory under the system temp dir.

    The temp dir itself is publicly writable, so the keepalive pid/state
    files must not live in it directly: another local user could
    pre-create or symlink those predictable names, and the pid/state
    writes follow symlinks. Refuse a pre-created path that is a symlink
    or owned by someone else instead of writing through it.
    """
    candidate = Path(tempfile.gettempdir()) / f"razer-cooling-pad-{os.getuid()}"
    candidate.mkdir(mode=0o700, parents=True, exist_ok=True)
    if (
        candidate.is_symlink()
        or not candidate.is_dir()
        or candidate.lstat().st_uid != os.getuid()
    ):
        raise RuntimeError(f"Refusing to use unsafe runtime directory: {candidate}")
    candidate.chmod(0o700)
    return candidate


def runtime_dir() -> Path:
    configured = os.environ.get("XDG_RUNTIME_DIR")
    if configured:
        return Path(configured)
    return _private_fallback_runtime_dir()


def fan_keepalive_pid_path() -> Path:
    return runtime_dir() / FAN_KEEPALIVE_PID_BASENAME


def fan_keepalive_state_path() -> Path:
    return runtime_dir() / FAN_KEEPALIVE_STATE_BASENAME


def write_json_file(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f"{path.name}.tmp{os.getpid()}")
    temp_path.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(temp_path, path)


def read_json_file(path: Path) -> dict[str, object] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

    return data if isinstance(data, dict) else None


def remove_file(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def process_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True

    return True


def read_keepalive_pid() -> int | None:
    pid_text = read_text(fan_keepalive_pid_path())
    if not pid_text or not pid_text.isdigit():
        return None

    pid = int(pid_text)
    if not process_exists(pid):
        remove_file(fan_keepalive_pid_path())
        return None

    return pid


def write_keepalive_pid(pid: int) -> None:
    fan_keepalive_pid_path().write_text(str(pid), encoding="utf-8")


def read_keepalive_state() -> dict[str, object] | None:
    return read_json_file(fan_keepalive_state_path())


class _PreserveStateField:
    """Sentinel: keep any existing override field in the state file."""


_PRESERVE_MANUAL_PERCENT = _PreserveStateField()
_PRESERVE_MANUAL_COLOR = _PreserveStateField()


def read_manual_percent(state: dict[str, object] | None) -> int | None:
    """Manual fan-percent override recorded by set-fan-percent, if any.

    While set, the watch tick honors it instead of normalizing the fan
    percent back to the 20%/30% default/boost values (thermal boost
    still acts as a 30% floor). Cleared on daemon/profile start.
    """
    if not isinstance(state, dict):
        return None
    value = state.get("manualPercent")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return clamp_percent(value)


def read_manual_color(state: dict[str, object] | None) -> tuple[int, int, int] | None:
    """Manual LED color override recorded by set-static-color, if any.

    While set, the watcher drives this color instead of the red/green
    fan-state colors. Cleared on daemon/profile start.
    """
    if not isinstance(state, dict):
        return None
    return normalize_keepalive_color(state.get("manualColor"))


def write_keepalive_state(
    percent: int,
    color: tuple[int, int, int] | None = None,
    manual_percent: int | None | _PreserveStateField = _PRESERVE_MANUAL_PERCENT,
    manual_color: tuple[int, int, int] | None | _PreserveStateField = _PRESERVE_MANUAL_COLOR,
) -> None:
    payload: dict[str, object] = {
        "percent": clamp_percent(percent),
        "updatedAt": time.time(),
    }

    existing_state = None
    if (
        color is None
        or isinstance(manual_percent, _PreserveStateField)
        or isinstance(manual_color, _PreserveStateField)
    ):
        existing_state = read_keepalive_state()

    serialized_color = serialize_keepalive_color(color)
    if serialized_color is None:
        serialized_color = serialize_keepalive_color(read_keepalive_color(existing_state))

    if serialized_color is not None:
        payload["color"] = serialized_color

    resolved_manual = (
        read_manual_percent(existing_state)
        if isinstance(manual_percent, _PreserveStateField)
        else manual_percent
    )
    if resolved_manual is not None:
        payload["manualPercent"] = clamp_percent(resolved_manual)

    resolved_manual_color = (
        read_manual_color(existing_state)
        if isinstance(manual_color, _PreserveStateField)
        else manual_color
    )
    serialized_manual_color = serialize_keepalive_color(resolved_manual_color)
    if serialized_manual_color is not None:
        payload["manualColor"] = serialized_manual_color

    write_json_file(fan_keepalive_state_path(), payload)


def clear_keepalive_state() -> None:
    remove_file(fan_keepalive_state_path())


def stop_fan_keepalive(timeout_ms: int = 1500) -> int | None:
    pid = read_keepalive_pid()
    clear_keepalive_state()
    if pid is None:
        return None

    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        remove_file(fan_keepalive_pid_path())
        return None

    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        if not process_exists(pid):
            remove_file(fan_keepalive_pid_path())
            return pid

        time.sleep(0.05)

    return pid


def _handle_keepalive_signal(_signum, _frame) -> None:
    global _fan_keepalive_running
    _fan_keepalive_running = False


def clamp_percent(value: float) -> int:
    return max(0, min(100, round(value)))


def clamp_byte(value: int | float) -> int:
    return max(0, min(255, int(round(value))))


def normalize_keepalive_color(color: object) -> tuple[int, int, int] | None:
    if isinstance(color, dict):
        try:
            return (
                clamp_byte(color["red"]),
                clamp_byte(color["green"]),
                clamp_byte(color["blue"]),
            )
        except KeyError:
            return None

    if isinstance(color, (tuple, list)) and len(color) == 3:
        return (
            clamp_byte(color[0]),
            clamp_byte(color[1]),
            clamp_byte(color[2]),
        )

    return None


def serialize_keepalive_color(color: tuple[int, int, int] | None) -> dict[str, int] | None:
    if color is None:
        return None

    red, green, blue = color
    return {
        "red": clamp_byte(red),
        "green": clamp_byte(green),
        "blue": clamp_byte(blue),
    }


def read_keepalive_color(state: dict[str, object] | None) -> tuple[int, int, int] | None:
    if not isinstance(state, dict):
        return None

    return normalize_keepalive_color(state.get("color"))


def _non_empty_string(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _usb_device_path_from_candidates(candidates: object) -> str | None:
    if not isinstance(candidates, list):
        return None
    for candidate in candidates:
        if isinstance(candidate, dict):
            usb_path = _non_empty_string(candidate.get("usbDevicePath"))
            if usb_path is not None:
                return usb_path
    return None


def get_keepalive_device_identity(info: dict[str, object]) -> str | None:
    # Prefer the stable USB device path: hidraw names flap on every
    # fan-write rebind (hidraw7 <-> hidraw8 <-> hidraw11), and treating
    # each rename as a new device made the keepalive rewrite red while
    # the watcher rewrote green (red/green switching). find_cooling_pad_
    # device() carries usbDevicePath only inside candidates, not at the
    # top level, so look there too -- all candidates are the same pad.
    usb_path = _non_empty_string(info.get("usbDevicePath"))
    if usb_path is not None:
        return usb_path

    candidate_usb_path = _usb_device_path_from_candidates(info.get("candidates"))
    if candidate_usb_path is not None:
        return candidate_usb_path

    for key in ("hidrawPath", "hidrawName"):
        value = _non_empty_string(info.get(key))
        if value is not None:
            return value

    return None


def percent_to_brightness(percent: float) -> int:
    normalized_percent = clamp_percent(percent)
    return clamp_byte(MAX_BRIGHTNESS * normalized_percent / 100.0)


def brightness_to_percent(brightness: int | None) -> int | None:
    if brightness is None:
        return None

    return clamp_percent(brightness / MAX_BRIGHTNESS * 100)


def clamp_rpm(rpm: int) -> int:
    return max(MIN_RPM, min(MAX_RPM, int(round(rpm / RPM_STEP) * RPM_STEP)))


def rpm_to_percent(rpm: int) -> int:
    if rpm <= 0:
        return 0
    if rpm <= MIN_RPM:
        return 0
    return clamp_percent((rpm - MIN_RPM) / RPM_RANGE * 100)


def percent_to_rpm(percent: float) -> int:
    if percent <= 0:
        return 0
    rpm = MIN_RPM + percent / 100.0 * RPM_RANGE
    return clamp_rpm(int(round(rpm)))


def build_usb_device_path(current: Path) -> str | None:
    busnum = read_text(current / "busnum")
    devnum = read_text(current / "devnum")
    if not busnum or not devnum or not busnum.isdigit() or not devnum.isdigit():
        return None

    return f"/dev/bus/usb/{int(busnum):03d}/{int(devnum):03d}"


def maybe_update_usb_device_path(
    current: Path,
    vendor: str | None,
    product: str | None,
    usb_device_path: str | None,
) -> str | None:
    if usb_device_path or not vendor or not product:
        return usb_device_path

    return build_usb_device_path(current)


def inspect_hidraw_device(hid_device_path: Path) -> tuple[str | None, str | None, str | None, str | None]:
    current = hid_device_path
    interface_number = None
    vendor = None
    product = None
    usb_device_path = None

    while True:
        interface_number = interface_number or read_text(current / "bInterfaceNumber")
        vendor = read_text(current / "idVendor") or vendor
        product = read_text(current / "idProduct") or product
        usb_device_path = maybe_update_usb_device_path(current, vendor, product, usb_device_path)

        if vendor and product or current.parent == current:
            return interface_number, vendor, product, usb_device_path

        current = current.parent


def collect_hidraw_info(hidraw_dir: Path) -> dict[str, object] | None:
    hid_device_path = (hidraw_dir / "device").resolve()
    interface_number, vendor, product, usb_device_path = inspect_hidraw_device(hid_device_path)

    if (vendor or "").lower() != VID or (product or "").lower() != PID:
        return None

    return {
        "hidrawPath": f"/dev/{hidraw_dir.name}",
        "hidrawName": hidraw_dir.name,
        "interfaceNumber": interface_number,
        "sysfsPath": str(hidraw_dir),
        "writable": os.access(f"/dev/{hidraw_dir.name}", os.R_OK | os.W_OK),
        "readable": os.access(f"/dev/{hidraw_dir.name}", os.R_OK),
        "usbDevicePath": usb_device_path,
    }


def enumerate_hidapi_devices() -> list[dict[str, object]]:
    if hid is None:
        return []

    try:
        return list(hid.enumerate(int(VID, 16), int(PID, 16)))
    except Exception:
        return []


def get_hidapi_fan_candidate() -> dict[str, object] | None:
    candidates = enumerate_hidapi_devices()
    if not candidates:
        return None

    return next(
        (candidate for candidate in candidates if candidate.get("interface_number") == 0),
        candidates[0],
    )


def open_hidapi_fan_device():
    if hid is None:
        raise RuntimeError(hid_module_hint())

    candidate = get_hidapi_fan_candidate()
    if candidate is None:
        raise RuntimeError("Python hidapi could not find the cooling-pad fan interface.")

    device = hid.device()
    try:
        path = candidate.get("path")
        if isinstance(path, (bytes, str)) and path:
            device.open_path(path)
        else:
            device.open(int(VID, 16), int(PID, 16))
    except OSError as exc:
        try:
            device.close()
        except Exception:
            pass
        raise PermissionError(usb_permission_hint()) from exc

    return device


def parse_hidapi_fan_feature_report(report: list[int] | bytes | bytearray) -> dict[str, object]:
    if len(report) <= FAN_VALUE_HIGH_INDEX:
        raise RazerProtocolError("Cooling-pad fan feature report was shorter than expected.")

    raw_rpm_value = report[FAN_VALUE_LOW_INDEX] | (report[FAN_VALUE_HIGH_INDEX] << 8)
    rpm = raw_rpm_value * RPM_STEP
    return {
        "reportLength": len(report),
        "reportCode": int(report[FAN_REPORT_CODE_INDEX]),
        "subVersion": int(report[FAN_SUB_VERSION_INDEX]),
        "curveId": int(report[FAN_CURVE_ID_INDEX]),
        "rawRpmValue": raw_rpm_value,
        "rpm": rpm,
        "percent": rpm_to_percent(rpm),
    }


def probe_hidapi_fan_status(device) -> dict[str, object]:
    report = device.get_feature_report(REPORT_ID, REPORT_LEN)
    if not report:
        raise RazerProtocolError("Cooling-pad fan feature report was empty.")

    return parse_hidapi_fan_feature_report(report)


def fan_status_matches_target(percent: int, rpm: int, fan_status: dict[str, object]) -> bool:
    reported_rpm = fan_status.get("rpm")
    reported_percent = fan_status.get("percent")

    if not isinstance(reported_rpm, (int, float)) or not isinstance(reported_percent, (int, float)):
        return False

    if percent <= 0:
        return int(reported_rpm) == 0 and int(reported_percent) == 0

    return (
        int(reported_rpm) > 0 and
        abs(int(round(reported_percent)) - percent) <= FAN_VERIFY_PERCENT_TOLERANCE
    )


def read_direct_fan_status(info: dict[str, object] | None = None) -> dict[str, object]:
    device_info = info if info is not None else find_cooling_pad_device()
    if not device_info.get("present"):
        return {
            "fanStatusKnown": False,
            "fanReadError": DEVICE_NOT_FOUND_ERROR,
        }

    if device_info.get("fanReadSupported") is not True:
        return {
            "fanStatusKnown": False,
            "fanReadError": str(device_info.get("fanError") or hid_module_hint()),
        }

    try:
        device = open_hidapi_fan_device()
    except (PermissionError, RuntimeError) as exc:
        return {
            "fanStatusKnown": False,
            "fanReadError": str(exc),
        }

    try:
        return {
            **probe_hidapi_fan_status(device),
            "fanStatusKnown": True,
        }
    except (OSError, RazerProtocolError) as exc:
        return {
            "fanStatusKnown": False,
            "fanReadError": str(exc),
        }
    finally:
        device.close()


def build_get_fan_value_packet() -> bytearray:
    return build_report(
        0x0D,
        FAN_GET_COMMAND_ID,
        [FAN_GET_SUB_VERSION, FAN_CURVE_ID],
    )


def parse_actual_fan_value_report(report: bytearray) -> dict[str, object]:
    if len(report) <= 12:
        raise RazerProtocolError("Cooling-pad fan value report was shorter than expected.")

    raw_rpm_value = int(report[11]) | (int(report[12]) << 8)
    rpm = raw_rpm_value * RPM_STEP
    return {
        "reportLength": len(report),
        "reportCode": int(report[8]),
        "subVersion": int(report[9]),
        "curveId": int(report[10]),
        "rawRpmValue": raw_rpm_value,
        "rpm": rpm,
        "percent": rpm_to_percent(rpm),
    }


def _read_actual_fan_status_once(device_info: dict[str, object]) -> dict[str, object]:
    if not device_info.get("present"):
        return {
            "fanStatusKnown": False,
            "fanReadError": DEVICE_NOT_FOUND_ERROR,
        }

    try:
        hidraw_name = get_control_hidraw_name(device_info)
        fd = open_device(hidraw_name)
    except (OSError, ValueError) as exc:
        return {
            "fanStatusKnown": False,
            "fanReadError": str(exc),
        }

    try:
        try:
            response = send_razer_report(fd, build_get_fan_value_packet())
        except RazerProtocolError:
            ensure_driver_mode(fd)
            response = send_razer_report(fd, build_get_fan_value_packet())
        return {
            **parse_actual_fan_value_report(response),
            "fanStatusKnown": True,
        }
    except (OSError, RazerProtocolError, ValueError) as exc:
        return {
            "fanStatusKnown": False,
            "fanReadError": str(exc),
        }
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def read_actual_fan_status(info: dict[str, object] | None = None) -> dict[str, object]:
    """Read the fan value the device reports for its curve.

    Unlike the hidapi feature-report readback (which echoes the last curve
    written), this control GET returns 0 when the pad's fan button is off,
    even though a curve is stored. Each fan-curve write briefly resets the
    fan HID interface (the hidraw node is recreated, sometimes under a new
    number), so opens/reads that land in that window fail transiently --
    PermissionError or FileNotFoundError from the vanishing node -- and are
    retried a few times instead of crashing the caller.
    """
    device_info = info if info is not None else find_cooling_pad_device()
    if not device_info.get("present"):
        return {
            "fanStatusKnown": False,
            "fanReadError": DEVICE_NOT_FOUND_ERROR,
        }

    status = _read_actual_fan_status_once(device_info)
    for _attempt in range(ACTUAL_FAN_READ_ATTEMPTS - 1):
        if status.get("fanStatusKnown") is True:
            return status
        time.sleep(ACTUAL_FAN_READ_RETRY_SECONDS)
        status = _read_actual_fan_status_once(device_info)
    return status


def read_settled_direct_fan_status(
    info: dict[str, object] | None = None,
    expected_report_code: int | None = None,
    timeout_ms: int = FAN_VERIFY_TIMEOUT_MS,
) -> dict[str, object]:
    deadline = time.monotonic() + timeout_ms / 1000.0

    while True:
        status = read_direct_fan_status(info)
        if status.get("fanStatusKnown") is not True:
            return status

        report_code = status.get("reportCode")
        if expected_report_code is None or report_code != expected_report_code:
            return status

        if time.monotonic() >= deadline:
            return status

        time.sleep(FAN_VERIFY_POLL_INTERVAL_MS / 1000.0)


def read_fan_status(info: dict[str, object] | None = None) -> dict[str, object]:
    device_info = info if info is not None else find_cooling_pad_device()
    fan_status = read_direct_fan_status(device_info)
    keepalive_pid = read_keepalive_pid()
    keepalive_state = read_keepalive_state() if keepalive_pid is not None else None
    keepalive_percent = None
    if isinstance(keepalive_state, dict):
        percent_value = keepalive_state.get("percent")
        if isinstance(percent_value, (int, float)):
            keepalive_percent = clamp_percent(percent_value)

    present = device_info.get("present") is True
    ok = present and fan_status.get("fanStatusKnown") is True
    error = None
    if not present:
        error = DEVICE_NOT_FOUND_ERROR
    elif not ok:
        error = str(
            fan_status.get("fanReadError")
            or device_info.get("fanError")
            or "Cooling-pad fan status unavailable."
        )

    return {
        **device_info,
        **fan_status,
        "ok": ok,
        "keepaliveActive": keepalive_pid is not None,
        "keepalivePid": keepalive_pid,
        "keepalivePercent": keepalive_percent,
        "manualColor": serialize_keepalive_color(read_manual_color(keepalive_state)),
        "error": error,
    }


def probe_device() -> dict[str, object]:
    info = find_cooling_pad_device()
    fan_status = read_direct_fan_status(info)
    return {
        **info,
        **fan_status,
    }


CommandRunner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]
Notifier = Callable[[str, str, str, int, int | None], int | None]


def _run_command(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, check=False, timeout=5)


@dataclass(frozen=True)
class ThermalReading:
    kind: str
    label: str
    celsius: float


@dataclass
class PadWatchState:
    off_since: float | None = None
    initial_notified: bool = False
    # Successful "pad is off" sends this episode and when the last one
    # went out; repeats are scheduled from the latter.
    initial_count: int = 0
    last_initial_at: float | None = None
    last_overheat_at: float | None = None
    notification_id: int | None = None
    last_check_at: float | None = None
    no_sensors_logged: bool = False
    # Last LED color/effect successfully applied by the watcher;
    # intentionally not cleared by reset(), which only ends the
    # notification episode. Defaults to static: previously every watcher
    # write was static, and a None color still forces the first write.
    applied_color: tuple[int, int, int] | None = None
    applied_effect: str = WATCH_EFFECT_STATIC
    last_device_identity: str | None = None
    # Thermal fan boost; intentionally not cleared by reset() either.
    fan_percent: int = DEFAULT_FAN_PERCENT
    boosted: bool = False
    high_since: float | None = None
    low_since: float | None = None

    def reset(self) -> None:
        self.off_since = None
        self.initial_notified = False
        self.initial_count = 0
        self.last_initial_at = None
        self.last_overheat_at = None
        self.notification_id = None
        self.no_sensors_logged = False

    def reset_fan_boost(self) -> None:
        self.boosted = False
        self.high_since = None
        self.low_since = None

    def invalidate_applied_color(self) -> None:
        self.applied_color = None
        self.applied_effect = WATCH_EFFECT_STATIC


def _watch_log(message: str) -> None:
    print(f"razer-cooling-pad-watch: {message}", file=sys.stderr)


def _read_hwmon_temps(entry: Path) -> list[tuple[int, str, float]]:
    temps: list[tuple[int, str, float]] = []
    for input_path in sorted(entry.glob("temp*_input")):
        match = HWMON_TEMP_INPUT_PATTERN.match(input_path.name)
        if match is None:
            continue
        raw = read_text(input_path)
        if raw is None:
            continue
        try:
            millidegree = int(raw)
        except ValueError:
            continue
        index = int(match.group(1))
        label = read_text(entry / f"temp{index}_label") or ""
        temps.append((index, label, millidegree / 1000.0))
    return temps


def _nvme_friendly_label(entry: Path, fallback_index: int) -> str:
    candidates = [str(entry), str(entry / "device")]
    try:
        candidates.append(str((entry / "device").resolve()))
    except OSError:
        pass
    for candidate in candidates:
        match = NVME_DEVICE_PATTERN.search(candidate)
        if match is not None:
            return match.group(1)
    return f"nvme{fallback_index}"


_HWMON_KIND_DRIVERS = (
    ("ssd", SSD_HWMON_DRIVERS),
    ("cpu", CPU_HWMON_DRIVERS),
    ("gpu", GPU_HWMON_DRIVERS),
)


def _hwmon_kind(driver: str) -> str | None:
    for kind, drivers in _HWMON_KIND_DRIVERS:
        if driver in drivers:
            return kind
    return None


def _choose_hwmon_temp(
    kind: str, temps: list[tuple[int, str, float]]
) -> tuple[int, str, float]:
    if kind == "cpu":
        preferred = next(
            (temp for temp in temps if temp[1] == "Tctl" or "Package" in temp[1]),
            None,
        )
    else:
        preferred = next((temp for temp in temps if temp[1] == "edge"), None)
    if preferred is not None:
        return preferred
    return max(temps, key=lambda temp: temp[2])


def _hwmon_reading(
    entry: Path,
    kind: str,
    temps: list[tuple[int, str, float]],
    ssd_index: int,
) -> tuple[ThermalReading | None, int]:
    if kind != "ssd":
        chosen = _choose_hwmon_temp(kind, temps)
        return ThermalReading(kind, chosen[1] or kind.upper(), chosen[2]), ssd_index

    composite = next((temp for temp in temps if temp[0] == 1), None)
    if composite is None:
        return None, ssd_index
    reading = ThermalReading(
        kind, _nvme_friendly_label(entry, ssd_index), composite[2]
    )
    return reading, ssd_index + 1


def read_hwmon_temperatures(
    root: Path = Path("/sys/class/hwmon"),
) -> list[ThermalReading]:
    if not root.is_dir():
        return []

    readings: list[ThermalReading] = []
    ssd_index = 0
    for entry in sorted(root.glob("hwmon*")):
        if not entry.is_dir():
            continue
        driver = read_text(entry / "name")
        if driver is None:
            continue
        kind = _hwmon_kind(driver)
        if kind is None:
            continue
        temps = _read_hwmon_temps(entry)
        if not temps:
            continue
        reading, ssd_index = _hwmon_reading(entry, kind, temps, ssd_index)
        if reading is not None:
            readings.append(reading)

    kind_order = {"cpu": 0, "gpu": 1, "ssd": 2}
    return sorted(readings, key=lambda reading: (kind_order[reading.kind], reading.label))


def read_nvidia_gpu_temperature(
    runner: CommandRunner = _run_command,
    which: Callable[[str], str | None] = shutil.which,
) -> ThermalReading | None:
    executable = which("nvidia-smi")
    if not executable:
        return None

    try:
        completed = runner([
            executable,
            "--query-gpu=temperature.gpu",
            "--format=csv,noheader,nounits",
        ])
    except (OSError, subprocess.SubprocessError):
        return None

    if completed.returncode != 0:
        return None

    try:
        return ThermalReading("gpu", "nvidia-smi", float(completed.stdout.strip().splitlines()[0]))
    except (IndexError, ValueError):
        return None


def read_temperatures(
    hwmon_root: Path = Path("/sys/class/hwmon"),
    runner: CommandRunner = _run_command,
    which: Callable[[str], str | None] = shutil.which,
) -> list[ThermalReading]:
    readings = read_hwmon_temperatures(hwmon_root)
    if not any(reading.kind == "gpu" for reading in readings):
        nvidia_reading = read_nvidia_gpu_temperature(runner=runner, which=which)
        if nvidia_reading is not None:
            readings.append(nvidia_reading)
    return readings


def send_notification(
    title: str,
    body: str,
    urgency: str = "normal",
    expire_time_ms: int = INITIAL_NOTIFICATION_EXPIRE_MS,
    replace_id: int | None = None,
    runner: CommandRunner | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> int | None:
    executable = which("notify-send")
    if not executable:
        _watch_log("notify-send not found; desktop notification skipped.")
        return None

    argv = [
        executable,
        f"--app-name={NOTIFY_APP_NAME}",
        f"--urgency={urgency}",
        f"--expire-time={expire_time_ms}",
    ]
    if replace_id is not None:
        argv += ["-r", str(replace_id)]
    else:
        argv.append("-p")
    argv += [title, body]

    try:
        completed = (runner or _run_command)(argv)
    except (OSError, subprocess.SubprocessError) as exc:
        _watch_log(f"notification failed: {exc}")
        return None

    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        _watch_log(f"notify-send exited {completed.returncode}: {detail}")
        return None

    if replace_id is not None:
        return replace_id

    try:
        return int(completed.stdout.strip())
    except ValueError:
        _watch_log("notify-send did not return a notification id.")
        return None


def temp_threshold_for(kind: str) -> float | None:
    return {
        "cpu": CPU_TEMP_THRESHOLD_C,
        "gpu": GPU_TEMP_THRESHOLD_C,
        "ssd": SSD_TEMP_THRESHOLD_C,
    }.get(kind)


def reading_exceeds_threshold(reading: ThermalReading) -> bool:
    threshold = temp_threshold_for(reading.kind)
    return threshold is not None and reading.celsius >= threshold


def boost_threshold_for(kind: str) -> float | None:
    return {
        "cpu": BOOST_CPU_TEMP_THRESHOLD_C,
        "gpu": BOOST_GPU_TEMP_THRESHOLD_C,
        "ssd": BOOST_SSD_TEMP_THRESHOLD_C,
    }.get(kind)


def reading_exceeds_boost_threshold(reading: ThermalReading) -> bool:
    threshold = boost_threshold_for(reading.kind)
    return threshold is not None and reading.celsius >= threshold


def evaluate_fan_boost(
    state: PadWatchState,
    *,
    now: float,
    readings: Sequence[ThermalReading],
) -> int:
    """Return the desired fan percent for the current sustained temperatures.

    Boosts to BOOST_FAN_PERCENT only after every poll for
    BOOST_SUSTAINED_SECONDS was at/above a boost threshold, and returns to
    DEFAULT_FAN_PERCENT only after COOL_SUSTAINED_SECONDS below them. The
    caller applies the returned percent; state.fan_percent tracks what was
    last successfully applied.
    """
    over = any(reading_exceeds_boost_threshold(reading) for reading in readings)

    if over:
        state.low_since = None
        if state.high_since is None:
            state.high_since = now
        elif not state.boosted and now - state.high_since >= BOOST_SUSTAINED_SECONDS:
            state.boosted = True
    else:
        state.high_since = None
        if state.boosted:
            if state.low_since is None:
                state.low_since = now
            elif now - state.low_since >= COOL_SUSTAINED_SECONDS:
                state.boosted = False
                state.low_since = None

    return BOOST_FAN_PERCENT if state.boosted else DEFAULT_FAN_PERCENT


def _write_keepalive_percent(percent: int) -> None:
    write_keepalive_state(percent)


def _reading_display_name(reading: ThermalReading) -> str:
    if reading.kind == "cpu":
        return "CPU"
    if reading.kind == "gpu":
        return "GPU"
    return reading.label


def format_temperature_snapshot(readings: Sequence[ThermalReading]) -> str:
    return " · ".join(
        f"{_reading_display_name(reading)} {round(reading.celsius)}°C"
        for reading in readings
    )


def format_overheating_readings(readings: Sequence[ThermalReading]) -> str:
    return ", ".join(
        f"{_reading_display_name(reading)} {round(reading.celsius)}°C"
        for reading in readings
    )


def is_pad_off(info: dict[str, object], fan_status: dict[str, object]) -> bool:
    if info.get("present") is not True:
        return True

    rpm = fan_status.get("rpm")
    return (
        fan_status.get("fanStatusKnown") is True
        and isinstance(rpm, (int, float))
        and not isinstance(rpm, bool)
        and rpm == 0
    )


def _resolve_off_notification_timing(
    off_grace_seconds: int | None,
    off_notification_count: int | None,
    off_notification_repeat_seconds: int | None,
) -> tuple[int, int, int]:
    """(grace, count, repeat); explicit settings win over the constants."""
    grace_seconds = (
        OFF_GRACE_SECONDS if off_grace_seconds is None else max(0, off_grace_seconds)
    )
    count_setting = (
        OFF_NOTIFICATION_COUNT
        if off_notification_count is None
        else off_notification_count
    )
    repeat_seconds = (
        OFF_NOTIFICATION_REPEAT_SECONDS
        if off_notification_repeat_seconds is None
        else max(0, off_notification_repeat_seconds)
    )
    return grace_seconds, count_setting, repeat_seconds


def _log_no_sensors_once(state: PadWatchState) -> None:
    if state.no_sensors_logged:
        return
    _watch_log("no temperature sensors readable; overheating alerts unavailable.")
    state.no_sensors_logged = True


def _initial_repeat_due(state: PadWatchState, now: float, repeat_seconds: int) -> bool:
    # The first send of an episode is due as soon as the grace delay has
    # passed (checked by the caller); repeats are due on the schedule.
    if state.initial_count == 0:
        return True
    return (
        state.last_initial_at is None
        or now - state.last_initial_at >= repeat_seconds
    )


def _send_initial_off_notification(
    state: PadWatchState,
    *,
    now: float,
    readings: Sequence[ThermalReading],
    notifier: Notifier,
) -> None:
    snapshot = format_temperature_snapshot(readings)
    body = "Turn on the Razer cooling pad."
    if snapshot:
        body = f"{body} {snapshot}"
    else:
        body = f"{body} No temperature sensors are readable."
    # Fresh notification per repeat (no replace_id): a repeat must
    # pop up again even if the previous copy was already seen or
    # dismissed. Overheat alerts below still replace the latest id.
    notification_id = notifier(
        "Cooling pad is off",
        body,
        "normal",
        INITIAL_NOTIFICATION_EXPIRE_MS,
        None,
    )
    if notification_id is not None:
        state.initial_notified = True
        state.initial_count += 1
        state.last_initial_at = now
        state.notification_id = notification_id
        if not readings:
            _log_no_sensors_once(state)
    # On failure neither count nor schedule advance: the next tick
    # retries (e.g. until the desktop notification service is up).


def _maybe_send_overheat_notification(
    state: PadWatchState,
    *,
    now: float,
    readings: Sequence[ThermalReading],
    notifier: Notifier,
) -> None:
    if not readings:
        _log_no_sensors_once(state)
        return

    offenders = [reading for reading in readings if reading_exceeds_threshold(reading)]
    if not offenders:
        return

    if (
        state.last_overheat_at is not None
        and now - state.last_overheat_at < OVERHEAT_REPEAT_SECONDS
    ):
        return

    notification_id = notifier(
        "Cooling pad off — overheating",
        f"{format_overheating_readings(offenders)}. Turn on the cooling pad.",
        "critical",
        OVERHEAT_NOTIFICATION_EXPIRE_MS,
        state.notification_id,
    )
    if notification_id is not None:
        state.notification_id = notification_id
        state.last_overheat_at = now


def evaluate_pad_watch(
    state: PadWatchState,
    *,
    now: float,
    off: bool,
    readings: Sequence[ThermalReading],
    notifier: Notifier = send_notification,
    off_grace_seconds: int | None = None,
    off_notification_count: int | None = None,
    off_notification_repeat_seconds: int | None = None,
) -> PadWatchState:
    # Explicit settings (resolved from config file + environment by the
    # watch tick) win; otherwise fall back to the import-time constants.
    grace_seconds, count_setting, repeat_seconds = _resolve_off_notification_timing(
        off_grace_seconds, off_notification_count, off_notification_repeat_seconds
    )
    if not off:
        state.reset()
        return state

    if state.off_since is None:
        state.off_since = now
        return state

    if state.initial_count < max(1, count_setting):
        if state.initial_count == 0:
            # Delay before the first send of an episode: after login this
            # lets the desktop settle and gives time to power the pad on.
            if now - state.off_since < grace_seconds:
                return state
        if _initial_repeat_due(state, now, repeat_seconds):
            _send_initial_off_notification(
                state, now=now, readings=readings, notifier=notifier
            )
            return state
        # Repeat not due yet: fall through so overheating alerts are not
        # delayed until the repeat schedule is exhausted.

    _maybe_send_overheat_notification(
        state, now=now, readings=readings, notifier=notifier
    )
    return state


def _write_watch_color(red: int, green: int, blue: int, breathing: bool = False) -> None:
    result = (
        write_breathing_color(red, green, blue)
        if breathing
        else write_static_color(red, green, blue)
    )
    if result.get("ok") is not True:
        raise RazerProtocolError(str(result.get("error") or "LED update failed."))


def apply_watch_color(
    state: PadWatchState,
    info: dict[str, object],
    *,
    off: bool,
    color_writer: Callable[..., object] = _write_watch_color,
    manual_color: tuple[int, int, int] | None = None,
) -> None:
    if info.get("present") is not True:
        state.invalidate_applied_color()
        return

    # A replug/reconnect makes the keepalive rewrite the state-file color;
    # force a rewrite of the watcher color for the new device identity.
    identity = get_keepalive_device_identity(info)
    if identity is not None and state.last_device_identity not in (None, identity):
        state.invalidate_applied_color()
    if identity is not None:
        state.last_device_identity = identity

    # A manual set-static-color override sticks until cleared on
    # daemon/profile start and is always driven static; otherwise mirror
    # the fan state: breathing red while off, static green while running.
    if manual_color is not None:
        desired = manual_color
    elif off:
        desired = PAD_OFF_RGB
    else:
        desired = PAD_ON_RGB
    desired_effect = (
        WATCH_EFFECT_BREATHING
        if manual_color is None and off
        else WATCH_EFFECT_STATIC
    )
    if state.applied_color == desired and state.applied_effect == desired_effect:
        return

    try:
        color_writer(*desired, breathing=desired_effect == WATCH_EFFECT_BREATHING)
    except (OSError, RazerProtocolError, ValueError) as exc:
        _watch_log(f"LED color update failed: {exc}")
        return
    state.applied_color = desired
    state.applied_effect = desired_effect


def _tick_throttled(state: PadWatchState, current: float) -> bool:
    return (
        state.last_check_at is not None
        and current - state.last_check_at < WATCH_POLL_SECONDS
    )


def _desired_watch_fan_percent(
    state: PadWatchState,
    present: bool,
    manual_percent: int | None,
    readings: Sequence[ThermalReading],
    now: float,
) -> int:
    # A manual set-fan-percent records manualPercent in the state file;
    # while present it is the desired percent (thermal boost still acts
    # as a BOOST_FAN_PERCENT floor under sustained heat). Out-of-band
    # percent-only writes without manualPercent are normalized back to
    # the default/boost percent.
    if not present:
        # Reconnect starts from the default profile with fresh sustained
        # windows, matching daemon start after boot/login.
        state.reset_fan_boost()
        if manual_percent is None:
            return DEFAULT_FAN_PERCENT
        return manual_percent

    boosted_percent = evaluate_fan_boost(state, now=now, readings=readings)
    if manual_percent is None:
        return boosted_percent
    if state.boosted:
        return max(manual_percent, BOOST_FAN_PERCENT)
    return manual_percent


def _sync_watch_fan_percent(
    state: PadWatchState,
    desired_percent: int,
    file_state: dict[str, object] | None,
    percent_writer: Callable[[int], object],
) -> None:
    # Compare against the keepalive state file (the percent the loop actually
    # applies), not just internal tracking, so out-of-band changes are
    # normalized back to the desired percent on this poll.
    file_percent = desired_percent
    if isinstance(file_state, dict):
        file_percent = clamp_percent(file_state.get("percent", desired_percent))
    if desired_percent != file_percent:
        try:
            percent_writer(desired_percent)
        except OSError as exc:
            _watch_log(f"fan percent update failed: {exc}")
        else:
            state.fan_percent = desired_percent
    else:
        state.fan_percent = desired_percent


def run_pad_watch_tick(
    state: PadWatchState,
    info: dict[str, object],
    *,
    now: float | None = None,
    fan_status_reader: Callable[[dict[str, object]], dict[str, object]] = read_actual_fan_status,
    readings_reader: Callable[[], list[ThermalReading]] = read_temperatures,
    notifier: Notifier = send_notification,
    color_writer: Callable[..., object] = _write_watch_color,
    percent_writer: Callable[[int], object] = _write_keepalive_percent,
    state_reader: Callable[[], dict[str, object] | None] = read_keepalive_state,
    off_notification_settings_reader: Callable[[], dict[str, int]] = resolve_off_notification_settings,
) -> PadWatchState:
    current = time.monotonic() if now is None else now
    if _tick_throttled(state, current):
        return state
    state.last_check_at = current

    present = info.get("present") is True
    fan_status = fan_status_reader(info) if present else {}
    off = is_pad_off(info, fan_status)

    # Read the state file once: manual color/percent overrides recorded
    # by one-shot set-static-color/set-fan-percent commands win over the
    # watcher's state colors and the default/boost percents below.
    file_state = state_reader()
    apply_watch_color(
        state, info, off=off, color_writer=color_writer,
        manual_color=read_manual_color(file_state),
    )

    # Temperatures are pad-independent: needed for the off notification
    # snapshot even while the pad is unplugged, and for boost while present.
    readings = readings_reader()

    manual_percent = read_manual_percent(file_state)
    desired_percent = _desired_watch_fan_percent(
        state, present, manual_percent, readings, current
    )
    _sync_watch_fan_percent(state, desired_percent, file_state, percent_writer)

    # A deliberate manual 0% means the fan is stopped on purpose: keep
    # the red "off" LED color above, but don't raise off/overheating
    # notifications for it. Boost can still override it under heat.
    # Off-notification settings are re-read per tick (config file written
    # by the GUI + environment overrides), so GUI changes apply live.
    settings = off_notification_settings_reader()
    return evaluate_pad_watch(
        state, now=current, off=off and manual_percent != 0,
        readings=readings, notifier=notifier,
        off_grace_seconds=settings.get("delaySeconds"),
        off_notification_count=settings.get("count"),
        off_notification_repeat_seconds=settings.get("repeatSeconds"),
    )


def read_thermal_status(info: dict[str, object] | None = None) -> dict[str, object]:
    device_info = info if info is not None else find_cooling_pad_device()
    fan_status = read_actual_fan_status(device_info)
    readings = read_temperatures()
    return {
        "ok": True,
        "present": device_info.get("present") is True,
        "fanStatusKnown": fan_status.get("fanStatusKnown") is True,
        "rpm": fan_status.get("rpm"),
        "percent": fan_status.get("percent"),
        "padOff": is_pad_off(device_info, fan_status),
        "readings": [
            {
                "kind": reading.kind,
                "label": reading.label,
                "celsius": round(reading.celsius, 1),
            }
            for reading in readings
        ],
        "thresholds": {
            "cpu": CPU_TEMP_THRESHOLD_C,
            "gpu": GPU_TEMP_THRESHOLD_C,
            "ssd": SSD_TEMP_THRESHOLD_C,
        },
        "offNotification": resolve_off_notification_settings(),
    }


def apply_profile(percent: float, red: int, green: int, blue: int) -> dict[str, object]:
    normalized_percent = clamp_percent(percent)
    normalized_color = (
        clamp_byte(red),
        clamp_byte(green),
        clamp_byte(blue),
    )
    color_payload = {
        "red": normalized_color[0],
        "green": normalized_color[1],
        "blue": normalized_color[2],
        "hex": f"#{normalized_color[0]:02X}{normalized_color[1]:02X}{normalized_color[2]:02X}",
    }
    target_rpm = percent_to_rpm(normalized_percent)
    info = find_cooling_pad_device()

    write_keepalive_state(normalized_percent, color=normalized_color, manual_percent=None, manual_color=None)
    if not info.get("present"):
        keepalive_meta = ensure_fan_keepalive_running(normalized_percent, color=normalized_color)
        return {
            **info,
            "ok": True,
            "action": "apply",
            "deferred": True,
            "reason": "Cooling pad not detected yet; keepalive will retry automatically.",
            "color": color_payload,
            "fan": {
                "percent": normalized_percent,
                "targetRpm": target_rpm,
            },
            **keepalive_meta,
            "errors": [],
        }

    color_result = write_static_color(*normalized_color)
    fan_result = write_percent(normalized_percent)
    errors = []
    if color_result.get("ok") is not True and color_result.get("error"):
        errors.append(str(color_result["error"]))
    if fan_result.get("ok") is not True and fan_result.get("error"):
        errors.append(str(fan_result["error"]))

    return {
        **info,
        "ok": color_result.get("ok") is True and fan_result.get("ok") is True,
        "action": "apply",
        "color": color_result.get("color", color_payload),
        "fan": fan_result,
        "keepaliveStarted": bool(fan_result.get("keepaliveStarted")),
        "keepalivePid": fan_result.get("keepalivePid"),
        "errors": errors,
    }


def run_profile_daemon(percent: float, red: int, green: int, blue: int) -> int:
    normalized_percent = clamp_percent(percent)
    normalized_color = (
        clamp_byte(red),
        clamp_byte(green),
        clamp_byte(blue),
    )
    write_keepalive_state(normalized_percent, color=normalized_color, manual_percent=None, manual_color=None)
    return run_fan_keepalive()


def build_fan_write_request(percent: float) -> tuple[int, int, bytearray]:
    normalized_percent = clamp_percent(percent)
    if normalized_percent <= 0:
        return normalized_percent, 0, build_off_packet()

    target_rpm = percent_to_rpm(normalized_percent)
    return normalized_percent, target_rpm, build_curve_packet(target_rpm)


def send_fan_report_once(report: bytearray) -> int:
    device = open_hidapi_fan_device()
    try:
        bytes_written = device.send_feature_report(bytes(report))
        if bytes_written <= 0:
            raise RazerProtocolError("Cooling-pad fan report was not accepted.")

        return bytes_written
    finally:
        device.close()


def release_keepalive_control(state: dict[str, object] | None) -> None:
    if not isinstance(state, dict):
        return

    percent = clamp_percent(state.get("percent", 0))
    if percent <= 0:
        return

    try:
        send_fan_report_once(build_off_packet())
    except (OSError, RuntimeError):
        pass


def refresh_keepalive_color(
    info: dict[str, object],
    color: tuple[int, int, int] | None,
    last_device_identity: str | None,
) -> tuple[str | None, bool]:
    """Return (identity, wrote_color) for this iteration.

    wrote_color tells the caller the keepalive just overwrote the LED
    color (with the state-file color), so the watcher's applied-color
    cache must be invalidated or it will skip re-asserting the correct
    on/off color and the pad stays on the keepalive color (red).
    """
    current_device_identity = get_keepalive_device_identity(info)
    if color is None:
        return current_device_identity, False

    if current_device_identity == last_device_identity:
        return last_device_identity, False

    color_result = write_static_color(*color)
    if color_result.get("ok") is True:
        return current_device_identity, True

    return None, False


def run_keepalive_iteration(
    state: dict[str, object],
    last_device_identity: str | None,
) -> tuple[bool, str | None, dict[str, object], bool]:
    percent = clamp_percent(state.get("percent", 0))
    if percent <= 0:
        # Manual 0% (or a transient zero before the tick normalizes it):
        # hold instead of exiting -- exiting here would kill the systemd
        # daemon permanently (clean exit, never restarted) and lose the
        # watcher. Skip the fan write; the tick still runs and either
        # keeps the manual 0 or restores the default/boost percent.
        info = find_cooling_pad_device()
        if info.get("present") is not True:
            return True, None, info, False
        return True, last_device_identity, info, False

    info = find_cooling_pad_device()
    if info.get("present") is not True:
        return True, None, info, False

    # On reconnect the watcher color is rewritten from the state file:
    # a manual color override wins over the profile color there too.
    color = read_manual_color(state) or read_keepalive_color(state)
    next_device_identity, color_written = refresh_keepalive_color(
        info, color, last_device_identity
    )
    _normalized_percent, _target_rpm, report = build_fan_write_request(percent)
    try:
        send_fan_report_once(report)
    except (OSError, RuntimeError):
        # Preserve the identity (including a color just written above):
        # resetting it to None makes the next iteration rewrite the
        # state-file color (red), and the watcher -- whose applied-color
        # cache still holds green for the unchanged device identity --
        # would never rewrite green, leaving the pad stuck on red after
        # a transient fan-write failure (e.g. during a manual speed
        # change, when one-shot/GUI helpers contend for the device).
        return True, next_device_identity, info, color_written

    return True, next_device_identity, info, color_written


def wait_for_direct_fan_status(
    info: dict[str, object],
    target_percent: int,
    target_rpm: int,
    timeout_ms: int = FAN_KEEPALIVE_VERIFY_TIMEOUT_MS,
) -> dict[str, object]:
    deadline = time.monotonic() + timeout_ms / 1000.0
    while True:
        status = read_direct_fan_status(info)
        if status.get("fanStatusKnown") is not True:
            return status

        if fan_status_matches_target(target_percent, target_rpm, status):
            return status

        if time.monotonic() >= deadline:
            return status

        time.sleep(FAN_VERIFY_POLL_INTERVAL_MS / 1000.0)


def ensure_fan_keepalive_running(
    percent: int,
    color: tuple[int, int, int] | None = None,
    manual_percent: int | None | _PreserveStateField = _PRESERVE_MANUAL_PERCENT,
) -> dict[str, object]:
    normalized_percent = clamp_percent(percent)
    write_keepalive_state(
        normalized_percent, color=color, manual_percent=manual_percent
    )

    pid = read_keepalive_pid()
    if pid is not None:
        return {
            "keepaliveStarted": False,
            "keepalivePid": pid,
        }

    helper_path = Path(__file__).resolve()
    proc = subprocess.Popen(
        [sys.executable, str(helper_path), "fan-keepalive"],
        cwd=str(helper_path.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return {
        "keepaliveStarted": True,
        "keepalivePid": proc.pid,
    }


def _debounce_absent_device_identity(
    device_info: dict[str, object],
    previous_identity: str | None,
    last_device_identity: str | None,
    absent_streak: int,
) -> tuple[str | None, int]:
    """Keep the previous identity through brief enumeration misses.

    Enumeration can miss the pad for an iteration during a hidraw
    rebind, and resetting the identity then makes the next iteration
    rewrite the state-file color (red flash) before the watcher
    restores the state color. Only a sustained absence counts as a
    disconnect/reconnect.
    """
    if device_info.get("present") is True:
        return last_device_identity, 0
    absent_streak += 1
    if absent_streak < 3 and previous_identity is not None:
        return previous_identity, absent_streak
    return last_device_identity, absent_streak


def _run_watch_tick_safely(watch_state: PadWatchState, device_info: dict[str, object]) -> None:
    # The watcher must never kill the daemon: a transient hidraw
    # rebind (each fan-curve write recreates the node) can fail a
    # read/write mid-tick, and a crashed daemon re-applies the red
    # off-profile on every systemd restart (red/green blinking).
    try:
        run_pad_watch_tick(watch_state, device_info)
    except (OSError, RazerProtocolError, ValueError) as exc:
        _watch_log(f"watch tick failed, will retry next poll: {exc}")


def run_fan_keepalive() -> int:
    global _fan_keepalive_running
    _fan_keepalive_running = True
    signal.signal(signal.SIGTERM, _handle_keepalive_signal)
    signal.signal(signal.SIGINT, _handle_keepalive_signal)
    write_keepalive_pid(os.getpid())
    last_state: dict[str, object] | None = None
    last_device_identity: str | None = None
    absent_streak = 0
    watch_state = PadWatchState()

    try:
        while _fan_keepalive_running:
            state = read_keepalive_state()
            if not state:
                break

            last_state = state
            previous_identity = last_device_identity
            try:
                (
                    should_continue,
                    last_device_identity,
                    device_info,
                    color_written,
                ) = run_keepalive_iteration(
                    state,
                    last_device_identity,
                )
            except (OSError, RuntimeError, ValueError) as exc:
                _watch_log(f"keepalive iteration failed, will retry: {exc}")
                time.sleep(FAN_KEEPALIVE_INTERVAL_MS / 1000.0)
                continue
            if not should_continue:
                break

            last_device_identity, absent_streak = _debounce_absent_device_identity(
                device_info, previous_identity, last_device_identity, absent_streak
            )

            if color_written:
                # The keepalive just overwrote the LED color; make the
                # watcher re-assert the on/off color on this tick instead
                # of trusting its applied-color cache.
                watch_state.invalidate_applied_color()

            _run_watch_tick_safely(watch_state, device_info)

            time.sleep(FAN_KEEPALIVE_INTERVAL_MS / 1000.0)
    finally:
        release_keepalive_control(last_state)
        remove_file(fan_keepalive_pid_path())

    return 0


def verify_fan_write_result(
    info: dict[str, object],
    normalized_percent: int,
    target_rpm: int,
    report: bytearray,
) -> dict[str, object]:
    expected_report_code = int(report[FAN_REPORT_CODE_INDEX]) if len(report) > FAN_REPORT_CODE_INDEX else None
    time.sleep(FAN_VERIFY_DELAY_MS / 1000.0)
    fan_probe = read_settled_direct_fan_status(
        info,
        expected_report_code=expected_report_code,
    )
    probe_ok = fan_probe.get("fanStatusKnown") is True
    matches_target = probe_ok and fan_status_matches_target(
        normalized_percent,
        target_rpm,
        fan_probe,
    )

    if probe_ok and not matches_target:
        error = (
            "Cooling-pad fan command did not persist on the device. "
            f"Requested {normalized_percent}% ({target_rpm} RPM) but direct probe reported "
            f"{fan_probe.get('percent')}% ({fan_probe.get('rpm')} RPM)."
        )
    elif not probe_ok:
        error = str(fan_probe.get("fanReadError") or "Cooling-pad fan verification failed.")
    else:
        error = None

    return {
        **info,
        "ok": matches_target,
        "percent": normalized_percent,
        "targetRpm": target_rpm,
        "rpm": fan_probe.get("rpm"),
        "reportedPercent": fan_probe.get("percent"),
        "reportedRawRpmValue": fan_probe.get("rawRpmValue"),
        "reportCode": fan_probe.get("reportCode"),
        "subVersion": fan_probe.get("subVersion"),
        "curveId": fan_probe.get("curveId"),
        "probeOk": probe_ok,
        "fanStatusKnown": fan_probe.get("fanStatusKnown") is True,
        "error": error,
    }


def verify_keepalive_fan_write_result(
    info: dict[str, object],
    normalized_percent: int,
    target_rpm: int,
    keepalive_meta: dict[str, object],
) -> dict[str, object]:
    fan_probe = wait_for_direct_fan_status(info, normalized_percent, target_rpm)
    probe_ok = fan_probe.get("fanStatusKnown") is True
    matches_target = probe_ok and fan_status_matches_target(
        normalized_percent,
        target_rpm,
        fan_probe,
    )

    if probe_ok and not matches_target:
        error = (
            "Cooling-pad fan keepalive did not hold the requested device state. "
            f"Requested {normalized_percent}% ({target_rpm} RPM) but direct probe reported "
            f"{fan_probe.get('percent')}% ({fan_probe.get('rpm')} RPM)."
        )
    elif not probe_ok:
        error = str(fan_probe.get("fanReadError") or "Cooling-pad fan verification failed.")
    else:
        error = None

    return {
        **info,
        "ok": matches_target,
        "percent": normalized_percent,
        "targetRpm": target_rpm,
        "rpm": fan_probe.get("rpm"),
        "reportedPercent": fan_probe.get("percent"),
        "reportedRawRpmValue": fan_probe.get("rawRpmValue"),
        "reportCode": fan_probe.get("reportCode"),
        "subVersion": fan_probe.get("subVersion"),
        "curveId": fan_probe.get("curveId"),
        "probeOk": probe_ok,
        "fanStatusKnown": fan_probe.get("fanStatusKnown") is True,
        "keepaliveStarted": bool(keepalive_meta.get("keepaliveStarted")),
        "keepalivePid": keepalive_meta.get("keepalivePid"),
        "error": error,
    }


def inspect_fan_backend(control_info: dict[str, object] | None = None) -> dict[str, object]:
    if hid is None:
        return {
            "fanBackend": None,
            "fanWritable": False,
            "fanReadSupported": False,
            "fanError": hid_module_hint(),
        }

    candidate = get_hidapi_fan_candidate()
    if candidate is None:
        return {
            "fanBackend": "hidapi",
            "fanWritable": False,
            "fanReadSupported": False,
            "fanError": "Python hidapi could not find the cooling-pad fan interface.",
        }

    usb_device_path = None
    if isinstance(control_info, dict):
        candidate_usb_path = control_info.get("usbDevicePath")
        if isinstance(candidate_usb_path, str) and candidate_usb_path:
            usb_device_path = candidate_usb_path

    if usb_device_path and not os.access(usb_device_path, os.R_OK | os.W_OK):
        return {
            "fanBackend": "hidapi",
            "fanWritable": False,
            "fanReadSupported": False,
            "fanError": usb_permission_hint(),
        }

    return {
        "fanBackend": "hidapi",
        "fanWritable": True,
        "fanReadSupported": True,
        "fanError": None,
    }


def find_cooling_pad_device() -> dict[str, object]:
    matches: list[dict[str, object]] = []
    for hidraw_dir in sorted(Path("/sys/class/hidraw").glob("hidraw*")):
        info = collect_hidraw_info(hidraw_dir)
        if info:
            matches.append(info)

    if not matches:
        return {
            "ok": True,
            "present": False,
            "deviceName": "Razer Laptop Cooling Pad",
            "vendorId": f"0x{VID}",
            "productId": f"0x{PID}",
            "protocol": "hidraw-feature-91",
            "lighting": {
                "ledCount": LIGHTING_LED_COUNT,
                "modes": ["static", "off"],
            },
            "fan": {
                "minRpm": MIN_RPM,
                "maxRpm": MAX_RPM,
                "stepRpm": RPM_STEP,
            },
            **inspect_fan_backend(),
        }

    control_match = next((item for item in matches if item.get("interfaceNumber") == "00"), matches[0])
    return {
        "ok": True,
        "present": True,
        "deviceName": "Razer Laptop Cooling Pad",
        "vendorId": f"0x{VID}",
        "productId": f"0x{PID}",
        "protocol": "hidraw-feature-91",
        "lighting": {
            "ledCount": LIGHTING_LED_COUNT,
            "modes": ["static", "off"],
        },
        "fan": {
            "minRpm": MIN_RPM,
            "maxRpm": MAX_RPM,
            "stepRpm": RPM_STEP,
        },
        "hidrawName": control_match["hidrawName"],
        "hidrawPath": control_match["hidrawPath"],
        "interfaceNumber": control_match["interfaceNumber"],
        "writable": control_match["writable"],
        "readable": control_match["readable"],
        "candidates": matches,
        **inspect_fan_backend(control_match),
    }


def get_control_hidraw_name(info: dict[str, object]) -> str:
    hidraw_name = info.get("hidrawName")
    if isinstance(hidraw_name, str) and hidraw_name:
        return hidraw_name

    hidraw_path = info.get("hidrawPath")
    if isinstance(hidraw_path, str) and hidraw_path:
        candidate_name = Path(hidraw_path).name
        if HIDRAW_NAME_PATTERN.fullmatch(candidate_name):
            return candidate_name

    candidates = info.get("candidates")
    if isinstance(candidates, list):
        preferred_candidate = next(
            (
                candidate
                for candidate in candidates
                if candidate.get("interfaceNumber") == info.get("interfaceNumber")
            ),
            candidates[0] if candidates else None,
        )
        if isinstance(preferred_candidate, dict):
            candidate_name = preferred_candidate.get("hidrawName")
            if isinstance(candidate_name, str) and candidate_name:
                return candidate_name

    raise ValueError("Cooling-pad hidraw device name is unavailable.")


def resolve_hidraw_path(hidraw_name: str) -> Path:
    if not HIDRAW_NAME_PATTERN.fullmatch(hidraw_name):
        raise ValueError(f"Refusing to open unexpected hidraw device name: {hidraw_name}")

    return Path("/dev", hidraw_name)


def open_device(hidraw_name: str) -> int:
    path = resolve_hidraw_path(hidraw_name)
    try:
        return os.open(path, os.O_RDWR)
    except PermissionError as exc:
        raise PermissionError(permission_hint(str(path))) from exc


def get_feature_report(fd: int) -> bytearray:
    report = bytearray(REPORT_LEN)
    report[0] = REPORT_ID
    fcntl.ioctl(fd, hidiocgfeature(len(report)), report, True)
    return report


def set_feature_report(fd: int, report: bytearray) -> None:
    fcntl.ioctl(fd, hidiosfeature(len(report)), report, True)


def get_response_status_name(status: int) -> str:
    return {
        0x01: "busy",
        RESPONSE_STATUS_SUCCESS: "successful",
        0x03: "failure",
        0x04: "timeout",
        0x05: "not supported",
    }.get(status, f"0x{status:02X}")


def get_report_arguments(report: bytearray) -> bytes:
    return bytes(report[9:9 + report[6]])


def build_report(
    command_class: int,
    command_id: int,
    arguments: list[int] | bytes | bytearray,
    transaction_id: int = TRANSACTION_ID,
) -> bytearray:
    report = bytearray(REPORT_LEN)
    report[0] = REPORT_ID
    report[1] = 0x00
    report[2] = transaction_id & 0xFF
    report[3] = 0x00
    report[4] = 0x00
    report[5] = 0x00
    payload = bytes(arguments)
    report[6] = len(payload)
    report[7] = command_class & 0xFF
    report[8] = command_id & 0xFF
    report[9:9 + len(payload)] = payload
    report[89] = calculate_crc(report)
    report[90] = 0x00
    return report


def build_base_fan_packet() -> bytearray:
    report = bytearray(REPORT_LEN)
    report[0] = REPORT_ID
    report[1] = 0x00
    report[2] = FAN_TRANSACTION_ID
    report[3] = 0x00
    report[4] = 0x00
    report[5] = 0x00
    report[6] = 0x03
    report[7] = 0x0D
    report[8] = 0x10
    report[9] = 0x01
    report[10] = 0x02
    report[11] = 0x36
    report[12] = 0x00
    return report


def build_curve_packet(rpm: int) -> bytearray:
    report = build_base_fan_packet()
    raw = int(round(clamp_rpm(rpm) / RPM_STEP))
    report[8] = 0x01
    report[9] = 0x01
    report[10] = FAN_CURVE_ID
    report[11] = raw & 0xFF
    report[12] = (raw >> 8) & 0xFF
    report[89] = report[11] ^ 0x0B
    report[90] = 0x00
    return report


def build_off_packet() -> bytearray:
    report = build_base_fan_packet()
    report[8] = 0x10
    report[9] = 0x00
    report[10] = 0x06
    report[11] = 0x00
    report[12] = 0x00
    report[89] = 0x18
    report[90] = 0x00
    return report


def calculate_crc(report: bytearray) -> int:
    crc = 0
    for index in range(3, 89):
        crc ^= report[index]

    return crc


def send_razer_report(fd: int, report: bytearray) -> bytearray:
    for attempt in range(CONTROL_BUSY_RETRY_COUNT + 1):
        set_feature_report(fd, report)
        response = get_feature_report(fd)
        status = response[1]
        if response[7] != report[7] or response[8] != report[8]:
            raise RazerProtocolError(
                "Unexpected response command "
                f"0x{response[7]:02X}/0x{response[8]:02X} "
                f"for request 0x{report[7]:02X}/0x{report[8]:02X}."
            )

        if status == RESPONSE_STATUS_SUCCESS:
            return response

        if status == 0x01 and attempt < CONTROL_BUSY_RETRY_COUNT:
            time.sleep(CONTROL_BUSY_RETRY_DELAY_MS / 1000.0)
            continue

        raise RazerProtocolError(
            f"Cooling-pad command failed with status {get_response_status_name(status)}."
        )

    raise RazerProtocolError("Cooling-pad command retry loop exhausted unexpectedly.")


def build_get_device_mode_packet() -> bytearray:
    return build_report(0x00, 0x84, [0x00, 0x00])


def build_set_device_mode_packet(mode: int) -> bytearray:
    normalized_mode = DEVICE_MODE_DRIVER if mode == DEVICE_MODE_DRIVER else DEVICE_MODE_NORMAL
    return build_report(0x00, 0x04, [normalized_mode, 0x00])


def build_get_brightness_packet() -> bytearray:
    return build_report(
        0x0F,
        0x84,
        [EXTENDED_MATRIX_VARIABLE_STORAGE, EXTENDED_MATRIX_LED_ID, 0x00],
    )


def build_set_brightness_packet(brightness: int) -> bytearray:
    return build_report(
        0x0F,
        0x04,
        [
            EXTENDED_MATRIX_VARIABLE_STORAGE,
            EXTENDED_MATRIX_LED_ID,
            clamp_byte(brightness),
        ],
    )


def read_device_mode(fd: int) -> int:
    response = send_razer_report(fd, build_get_device_mode_packet())
    arguments = get_report_arguments(response)
    if not arguments:
        raise RazerProtocolError("Cooling-pad mode response did not include a mode value.")

    return arguments[0]


def set_device_mode(fd: int, mode: int) -> int:
    normalized_mode = DEVICE_MODE_DRIVER if mode == DEVICE_MODE_DRIVER else DEVICE_MODE_NORMAL
    send_razer_report(fd, build_set_device_mode_packet(normalized_mode))
    current_mode = read_device_mode(fd)
    if current_mode != normalized_mode:
        readable_mode = "driver" if normalized_mode == DEVICE_MODE_DRIVER else "normal"
        raise RazerProtocolError(f"Cooling pad refused to enter {readable_mode} mode.")

    return current_mode


def ensure_driver_mode(fd: int) -> None:
    mode = read_device_mode(fd)
    if mode == DEVICE_MODE_DRIVER:
        return

    set_device_mode(fd, DEVICE_MODE_DRIVER)


def ensure_normal_mode(fd: int) -> None:
    mode = read_device_mode(fd)
    if mode == DEVICE_MODE_NORMAL:
        return

    set_device_mode(fd, DEVICE_MODE_NORMAL)


def read_brightness(fd: int) -> int | None:
    response = send_razer_report(fd, build_get_brightness_packet())
    arguments = get_report_arguments(response)
    if len(arguments) < 3:
        return None

    return arguments[2]


def build_get_firmware_version_packet() -> bytearray:
    return build_report(0x00, 0x81, [0x00, 0x00])


def read_firmware_version(fd: int) -> str | None:
    response = send_razer_report(fd, build_get_firmware_version_packet())
    arguments = get_report_arguments(response)
    if len(arguments) < 2:
        return None

    return f"v{arguments[0]}.{arguments[1]:02d}"


def build_lights_off_packet() -> bytearray:
    return build_report(
        0x0F,
        0x02,
        [EXTENDED_MATRIX_VARIABLE_STORAGE, EXTENDED_MATRIX_LED_ID, 0x00, 0x00, 0x00, 0x00],
    )


def _build_color_effect_packet(
    effect_id: int, colour_count_arg: int, red: int, green: int, blue: int
) -> bytearray:
    """Extended-matrix single-color effect packet (class 0x0F, cmd 0x02).

    Argument layout: varstore, led id, effect id, colour-count arg, 0x00,
    colour count (1), RGB. Static uses effect 0x01 with the count arg 0x00;
    breathing uses effect 0x02 with the count arg 0x01 (OpenRazer
    ``razer_chroma_extended_matrix_effect_breathing_single``).
    """
    return build_report(
        0x0F,
        0x02,
        [
            EXTENDED_MATRIX_VARIABLE_STORAGE,
            EXTENDED_MATRIX_LED_ID,
            effect_id,
            colour_count_arg,
            0x00,
            0x01,
            clamp_byte(red),
            clamp_byte(green),
            clamp_byte(blue),
        ],
    )


def build_static_color_packet(red: int, green: int, blue: int) -> bytearray:
    return _build_color_effect_packet(
        EXTENDED_MATRIX_EFFECT_STATIC, 0x00, red, green, blue
    )


def build_breathing_color_packet(red: int, green: int, blue: int) -> bytearray:
    return _build_color_effect_packet(
        EXTENDED_MATRIX_EFFECT_BREATHING, 0x01, red, green, blue
    )


def _write_color_effect(
    red: int, green: int, blue: int, packet: bytearray
) -> dict[str, object]:
    info = find_cooling_pad_device()
    if not info.get("present"):
        return {
            **info,
            "ok": False,
            "error": DEVICE_NOT_FOUND_ERROR,
        }

    try:
        hidraw_name = get_control_hidraw_name(info)
        fd = open_device(hidraw_name)
    except (OSError, ValueError) as exc:
        return {
            **info,
            "ok": False,
            "error": str(exc),
        }

    try:
        normalized_red = clamp_byte(red)
        normalized_green = clamp_byte(green)
        normalized_blue = clamp_byte(blue)
        ensure_driver_mode(fd)
        send_razer_report(fd, build_set_brightness_packet(MAX_BRIGHTNESS))
        send_razer_report(fd, packet)
        return {
            **info,
            "ok": True,
            "color": {
                "red": normalized_red,
                "green": normalized_green,
                "blue": normalized_blue,
                "hex": f"#{normalized_red:02X}{normalized_green:02X}{normalized_blue:02X}",
            },
            "ledCount": LIGHTING_LED_COUNT,
        }
    except (OSError, RazerProtocolError) as exc:
        return {
            **info,
            "ok": False,
            "error": str(exc),
        }
    finally:
        os.close(fd)


def write_static_color(red: int, green: int, blue: int) -> dict[str, object]:
    return _write_color_effect(
        red, green, blue, build_static_color_packet(red, green, blue)
    )


def write_breathing_color(red: int, green: int, blue: int) -> dict[str, object]:
    result = _write_color_effect(
        red, green, blue, build_breathing_color_packet(red, green, blue)
    )
    if result.get("ok") is True:
        result["effect"] = WATCH_EFFECT_BREATHING
    return result


def write_brightness(percent: float) -> dict[str, object]:
    info = find_cooling_pad_device()
    if not info.get("present"):
        return {
            **info,
            "ok": False,
            "error": DEVICE_NOT_FOUND_ERROR,
        }

    try:
        hidraw_name = get_control_hidraw_name(info)
        fd = open_device(hidraw_name)
    except (OSError, ValueError) as exc:
        return {
            **info,
            "ok": False,
            "error": str(exc),
        }

    try:
        normalized_percent = clamp_percent(percent)
        brightness = percent_to_brightness(normalized_percent)
        ensure_driver_mode(fd)
        send_razer_report(fd, build_set_brightness_packet(brightness))
        return {
            **info,
            "ok": True,
            "brightness": brightness,
            "brightnessPercent": normalized_percent,
        }
    except (OSError, RazerProtocolError) as exc:
        return {
            **info,
            "ok": False,
            "error": str(exc),
        }
    finally:
        os.close(fd)


def write_lights_off() -> dict[str, object]:
    info = find_cooling_pad_device()
    if not info.get("present"):
        return {
            **info,
            "ok": False,
            "error": DEVICE_NOT_FOUND_ERROR,
        }

    try:
        hidraw_name = get_control_hidraw_name(info)
        fd = open_device(hidraw_name)
    except (OSError, ValueError) as exc:
        return {
            **info,
            "ok": False,
            "error": str(exc),
        }

    try:
        ensure_driver_mode(fd)
        send_razer_report(fd, build_lights_off_packet())
        return {
            **info,
            "ok": True,
        }
    except (OSError, RazerProtocolError) as exc:
        return {
            **info,
            "ok": False,
            "error": str(exc),
        }
    finally:
        os.close(fd)


def soft_power_off() -> dict[str, object]:
    stopped_pid = stop_fan_keepalive()
    info = find_cooling_pad_device()
    if not info.get("present"):
        return {
            **info,
            "ok": True,
            "skipped": True,
            "action": "soft-power-off",
            "reason": DEVICE_NOT_FOUND_ERROR,
            "keepaliveStopped": stopped_pid is not None,
            "keepalivePid": stopped_pid,
        }

    try:
        hidraw_name = get_control_hidraw_name(info)
        fd = open_device(hidraw_name)
    except (OSError, ValueError) as exc:
        return {
            **info,
            "ok": False,
            "error": str(exc),
        }

    try:
        ensure_driver_mode(fd)
        send_razer_report(fd, build_set_brightness_packet(percent_to_brightness(0)))
        send_razer_report(fd, build_lights_off_packet())
        ensure_normal_mode(fd)
        return {
            **info,
            "ok": True,
            "action": "soft-power-off",
            "brightness": 0,
            "brightnessPercent": 0,
            "deviceMode": DEVICE_MODE_NORMAL,
            "driverModeEnabled": False,
            "keepaliveStopped": stopped_pid is not None,
            "keepalivePid": stopped_pid,
        }
    except (OSError, RazerProtocolError) as exc:
        return {
            **info,
            "ok": False,
            "error": str(exc),
        }
    finally:
        os.close(fd)


def read_status() -> dict[str, object]:
    info = find_cooling_pad_device()
    if not info.get("present"):
        return {
            **info,
            **read_direct_fan_status(info),
        }

    try:
        hidraw_name = get_control_hidraw_name(info)
        fd = open_device(hidraw_name)
    except (OSError, ValueError) as exc:
        return {
            **info,
            "ok": False,
            "error": str(exc),
        }

    try:
        device_mode = read_device_mode(fd)
        brightness = read_brightness(fd)
        firmware_version = read_firmware_version(fd)
        fan_status = read_direct_fan_status(info)
        return {
            **info,
            "ok": True,
            "deviceMode": device_mode,
            "driverModeEnabled": device_mode == DEVICE_MODE_DRIVER,
            "brightness": brightness,
            "brightnessPercent": brightness_to_percent(brightness),
            "firmwareVersion": firmware_version,
            **fan_status,
        }
    except (OSError, RazerProtocolError) as exc:
        return {
            **info,
            "ok": False,
            "error": str(exc),
        }
    finally:
        os.close(fd)


def write_percent(percent: float) -> dict[str, object]:
    info = find_cooling_pad_device()
    if not info.get("present"):
        return {
            **info,
            "ok": False,
            "error": DEVICE_NOT_FOUND_ERROR,
        }

    if info.get("fanWritable") is not True:
        return {
            **info,
            "ok": False,
            "error": str(info.get("fanError") or usb_permission_hint()),
        }

    try:
        normalized_percent, target_rpm, report = build_fan_write_request(percent)

        if normalized_percent <= 0:
            if read_keepalive_pid() is None:
                stop_fan_keepalive()
            else:
                # Record a manual 0% override for the running daemon to
                # honor (its loop holds at 0 and its tick keeps 0, apart
                # from the thermal-boost floor). Never SIGTERM the
                # keepalive here: that pid may be the systemd service
                # main process, whose clean exit Restart=on-failure
                # never revives -- the watcher would be gone for good.
                write_keepalive_state(0, manual_percent=0)
            send_fan_report_once(report)
            return verify_fan_write_result(info, normalized_percent, target_rpm, report)

        # Record the manual override so the daemon watch tick honors
        # this percent instead of normalizing it back to 20%/30%.
        keepalive_meta = ensure_fan_keepalive_running(
            normalized_percent, manual_percent=normalized_percent
        )
        return verify_keepalive_fan_write_result(
            info,
            normalized_percent,
            target_rpm,
            keepalive_meta,
        )
    except (OSError, RuntimeError) as exc:
        return {
            **info,
            "ok": False,
            "error": str(exc),
        }


def write_off() -> dict[str, object]:
    return write_percent(0)


def shutdown_device() -> tuple[dict[str, object], int]:
    payload = soft_power_off()
    payload["action"] = "shutdown"
    exit_code = 0 if payload.get("ok") is True or payload.get("skipped") is True else 1
    return payload, exit_code


def emit(payload: dict[str, object], exit_code: int = 0) -> int:
    json.dump(payload, sys.stdout)
    sys.stdout.write("\n")
    return exit_code


def parse_percent_arg(argv: list[str]) -> tuple[float | None, int | None]:
    if len(argv) < 3:
        return None, emit({"ok": False, "error": "Missing percent value."}, 2)

    try:
        return float(argv[2]), None
    except ValueError:
        return None, emit({"ok": False, "error": f"Invalid percent: {argv[2]}"}, 2)


def parse_rgb_args(argv: list[str]) -> tuple[tuple[int, int, int] | None, int | None]:
    if len(argv) < 5:
        return None, emit({"ok": False, "error": "Missing RGB values."}, 2)

    try:
        return (int(argv[2]), int(argv[3]), int(argv[4])), None
    except ValueError:
        return None, emit({"ok": False, "error": f"Invalid RGB values: {' '.join(argv[2:5])}"}, 2)


def emit_percent_command(argv: list[str], writer) -> int:
    percent, error_code = parse_percent_arg(argv)
    if error_code is not None:
        return error_code

    return emit(writer(percent))


def record_manual_color_override(color: tuple[int, int, int]) -> None:
    """Persist a manual set-static-color choice for the running daemon.

    Preserves the current percent/manualPercent/color in the state file;
    cleared on daemon/profile start (see write_keepalive_state calls in
    run_profile_daemon/apply_profile) and on shutdown (state cleared).
    """
    existing = read_keepalive_state()
    percent = DEFAULT_FAN_PERCENT
    if isinstance(existing, dict):
        percent_value = existing.get("percent")
        if isinstance(percent_value, (int, float)) and not isinstance(percent_value, bool):
            percent = clamp_percent(percent_value)
    write_keepalive_state(percent, manual_color=color)


def emit_static_color_command(argv: list[str]) -> int:
    rgb_values, error_code = parse_rgb_args(argv)
    if error_code is not None:
        return error_code

    red, green, blue = rgb_values
    result = write_static_color(red, green, blue)
    if result.get("ok") is True:
        try:
            record_manual_color_override((clamp_byte(red), clamp_byte(green), clamp_byte(blue)))
        except OSError as exc:
            return emit({
                **result,
                "ok": False,
                "error": f"Color was set but recording the manual override failed: {exc}",
            })
    return emit(result)


def emit_apply_profile_command(argv: list[str]) -> int:
    if len(argv) < 6:
        return emit({"ok": False, "error": "Missing percent or RGB values."}, 2)

    try:
        percent = float(argv[2])
        red = int(argv[3])
        green = int(argv[4])
        blue = int(argv[5])
    except ValueError:
        return emit({"ok": False, "error": f"Invalid profile arguments: {' '.join(argv[2:6])}"}, 2)

    return emit(apply_profile(percent, red, green, blue))


def run_profile_daemon_command(argv: list[str]) -> int:
    if len(argv) < 6:
        return emit({"ok": False, "error": "Missing percent or RGB values."}, 2)

    try:
        percent = float(argv[2])
        red = int(argv[3])
        green = int(argv[4])
        blue = int(argv[5])
    except ValueError:
        return emit({"ok": False, "error": f"Invalid profile arguments: {' '.join(argv[2:6])}"}, 2)

    return run_profile_daemon(percent, red, green, blue)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        return emit({"ok": False, "error": "Missing command."}, 2)

    command = argv[1]
    simple_commands = {
        "probe": lambda: emit(probe_device()),
        "fan-status": lambda: emit(read_fan_status()),
        "thermal-status": lambda: emit(read_thermal_status()),
        "status": lambda: emit(read_status()),
        "fan-keepalive": lambda: run_fan_keepalive(),
        "soft-power-off": lambda: emit(soft_power_off()),
        "fan-off": lambda: emit(write_off()),
        "lights-off": lambda: emit(write_lights_off()),
    }
    if command in simple_commands:
        return simple_commands[command]()

    if command == "set-fan-percent":
        return emit_percent_command(argv, write_percent)

    if command == "set-brightness-percent":
        return emit_percent_command(argv, write_brightness)

    if command == "set-static-color":
        return emit_static_color_command(argv)

    if command == "apply-profile":
        return emit_apply_profile_command(argv)

    if command == "profile-daemon":
        return run_profile_daemon_command(argv)

    if command in {"shutdown", "poweroff"}:
        payload, exit_code = shutdown_device()
        return emit(payload, exit_code)

    return emit({"ok": False, "error": f"Unknown command: {command}"}, 2)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
