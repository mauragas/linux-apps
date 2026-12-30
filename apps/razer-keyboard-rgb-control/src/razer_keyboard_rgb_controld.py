#!/usr/bin/env python3
"""razer-keyboard-rgb-controld: daemon applying the saved RGB preset.

Owns all OpenRazer D-Bus traffic. The GUI only rewrites config.json; this
daemon watches it and applies changes live, reapplies the saved lighting
whenever the keyboard (re)appears, recovers a keyboard that is present on
USB but missing from the session bus by restarting openrazer-daemon, and
turns the lights off on shutdown. It writes a status snapshot the GUI reads.

Core logic (Controller) is GLib-free and unit-testable with a fake client;
the GLib wiring at the bottom only adds signals, timers and file watching.
"""

import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config as config_mod  # noqa: E402
from backend_state import did_keyboard_become_available  # noqa: E402
from lighting_restore import apply_selection_state  # noqa: E402
from openrazer import (  # noqa: E402
    HAVE_GIO,
    OpenRazerClient,
    RAZER_DEVICES_IFACE,
    RAZER_MANAGER_PATH,
    RAZER_SERVICE,
    redact_device_serial,
)

log = logging.getLogger("razer-keyboard-rgb-controld")

RESTORE_MAX_ATTEMPTS = 3
RESTORE_RETRY_DELAY_SECONDS = 2.0
USB_RECOVERY_GRACE_SECONDS = 6.0
OPENRAZER_RESTART_COOLDOWN_SECONDS = 30.0
STATUS_HEARTBEAT_SECONDS = 10
LATE_KEYBOARD_POLL_SECONDS = 4
HOTPLUG_REFRESH_DELAY_MS = 1200
HOTPLUG_REMOVED_REFRESH_DELAY_MS = 250
CONFIG_DEBOUNCE_MS = 150

LOGIN1_SERVICE = "org.freedesktop.login1"
LOGIN1_MANAGER_PATH = "/org/freedesktop/login1"
LOGIN1_MANAGER_IFACE = "org.freedesktop.login1.Manager"


def _unavailable_state(reason):
    return {
        "available": False,
        "reason": reason,
        "daemonVersion": None,
        "devices": [],
        "keyboard": None,
    }


class Controller:
    """Applies config/selection state to the keyboard via *client*.

    *client* needs discover_state(), the apply_*/set_brightness methods,
    restart_openrazer_daemon() and is_target_keyboard_usb_present()
    (OpenRazerClient, or a fake in tests). All methods are synchronous and
    safe to call from the GLib callbacks; failures land in ``last_error``
    and the status snapshot rather than raising.
    """

    def __init__(self, client, config_path=None, status_path=None,
                 now_fn=time.monotonic, config_data=None):
        self.client = client
        self.config_path = config_path or config_mod.CONFIG_PATH
        self.status_path = status_path or config_mod.STATUS_PATH
        self._now = now_fn
        self.config = config_data if config_data is not None else config_mod.default_config()
        self.backend_state = _unavailable_state("Discovering Razer devices…")
        self.last_error = None
        self.apply_in_flight = False
        self.restore_pending = False
        self.restore_attempts = 0
        self._usb_seen_since = None
        self._last_daemon_restart_at = None

    # -- config ------------------------------------------------------------

    @property
    def selection(self):
        return self.config["selection"]

    @property
    def layouts(self):
        return self.config["customModeLayouts"]

    @property
    def keyboard(self):
        return self.backend_state.get("keyboard")

    def reload_config(self):
        """Re-read the config file. Returns True when it changed (and was
        applied if a keyboard is present). An unreadable file keeps the
        last-good config and records the error."""
        try:
            new_config = config_mod.read_config_file(self.config_path)
        except (OSError, ValueError) as error:
            self.last_error = f"Config file is unreadable: {error}"
            log.warning(self.last_error)
            self.write_status()
            return False
        changed = new_config != self.config
        self.config = new_config
        self.last_error = None
        if changed:
            self.apply_current_config()
        self.write_status()
        return changed

    # -- backend discovery / restore -----------------------------------------

    def refresh_backend(self):
        """Rediscover devices; queue a restore on (re)connect and sync the
        brightness readback into the config when idle."""
        previous = self.backend_state
        try:
            next_state = self.client.discover_state()
        except Exception as error:  # noqa: BLE001
            next_state = _unavailable_state(str(error))
        became_available = did_keyboard_become_available(previous, next_state)
        self.backend_state = next_state
        if became_available:
            self.restore_pending = True
            self.restore_attempts = 0
            log.info("Keyboard became available; restoring saved lighting")
        if next_state.get("keyboard"):
            self._usb_seen_since = None
        self._sync_brightness_readback()
        self.write_status()
        return next_state

    def _sync_brightness_readback(self):
        keyboard = self.keyboard
        if not keyboard:
            return
        brightness = keyboard.get("brightness")
        if not isinstance(brightness, (int, float)) or isinstance(brightness, bool):
            return
        if self.restore_pending or self.apply_in_flight:
            return
        percent = max(0, min(100, round(float(brightness))))
        if percent == self.selection.get("selectedBrightnessPercent"):
            return
        self.selection["selectedBrightnessPercent"] = percent
        self.selection["selectedBrightnessId"] = f"brightness-{percent}"
        try:
            config_mod.save_config(self.config, self.config_path)
        except OSError as error:
            log.warning("Failed to save synced brightness: %s", error)

    def maybe_restore(self):
        """Apply the saved state after (re)connect/start.

        Returns a retry delay in seconds, or None when done/idle."""
        if not self.restore_pending or self.apply_in_flight or not self.keyboard:
            return None
        self.restore_attempts += 1
        attempt = self.restore_attempts
        if self._apply_to_keyboard():
            self.restore_pending = False
            self.restore_attempts = 0
            self._rediscover_after_apply()
            return None
        if attempt >= RESTORE_MAX_ATTEMPTS:
            log.warning("Giving up on automatic keyboard lighting restore")
            self.restore_pending = False
            self.restore_attempts = 0
            self.write_status()
            return None
        self.write_status()
        return RESTORE_RETRY_DELAY_SECONDS

    def _rediscover_after_apply(self):
        try:
            state = self.client.discover_state()
        except Exception:  # noqa: BLE001
            return
        if isinstance(state, dict) and state.get("keyboard"):
            self.backend_state = state

    # -- applying --------------------------------------------------------------

    def _apply_to_keyboard(self):
        keyboard = self.keyboard
        if not keyboard:
            return False
        self.apply_in_flight = True
        try:
            apply_selection_state(self.client, keyboard, self.selection, self.layouts)
            self.last_error = None
            return True
        except Exception as error:  # noqa: BLE001
            self.last_error = f"Failed to apply lighting: {error}"
            log.warning(self.last_error)
            return False
        finally:
            self.apply_in_flight = False

    def apply_current_config(self):
        """Apply the in-memory config now (no-op without a keyboard; the
        restore-on-connect path applies it when the device appears)."""
        if not self.keyboard:
            return False
        applied = self._apply_to_keyboard()
        self.write_status()
        return applied

    def shutdown_lights_off(self):
        keyboard = self.keyboard
        if not keyboard:
            return
        try:
            self.client.apply_none(keyboard)
        except Exception as error:  # noqa: BLE001
            log.warning("Failed to turn off keyboard lights on shutdown: %s", error)

    # -- late-keyboard USB recovery ----------------------------------------------

    def check_late_keyboard(self, now=None):
        """Restart openrazer-daemon when the keyboard is on USB but absent
        from D-Bus for longer than the grace period. Returns True when a
        restart was triggered."""
        if self.keyboard:
            self._usb_seen_since = None
            return False
        try:
            usb_present = bool(self.client.is_target_keyboard_usb_present())
        except Exception:  # noqa: BLE001
            usb_present = False
        if not usb_present:
            self._usb_seen_since = None
            return False
        now = self._now() if now is None else now
        if self._usb_seen_since is None:
            log.info("Keyboard USB detected while OpenRazer has no keyboard yet")
            self._usb_seen_since = now
            return False
        if now - self._usb_seen_since < USB_RECOVERY_GRACE_SECONDS:
            return False
        if self._last_daemon_restart_at is not None and (
            now - self._last_daemon_restart_at < OPENRAZER_RESTART_COOLDOWN_SECONDS
        ):
            return False
        self._last_daemon_restart_at = now
        try:
            self.client.clear_introspection_cache()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.client.restart_openrazer_daemon()
            self.last_error = None
        except Exception as error:  # noqa: BLE001
            self.last_error = f"OpenRazer recovery restart failed: {error}"
            log.warning(self.last_error)
        self.write_status()
        return True

    # -- status --------------------------------------------------------------------

    def status_payload(self):
        state = self.backend_state
        keyboard = state.get("keyboard")
        keyboard_payload = None
        if keyboard:
            keyboard_payload = {
                "name": keyboard.get("name"),
                "brightness": keyboard.get("brightness"),
                "firmwareVersion": keyboard.get("firmwareVersion"),
                "matrixDimensions": keyboard.get("matrixDimensions"),
                "capabilities": dict(keyboard.get("capabilities") or {}),
            }
        return {
            "available": bool(state.get("available")),
            "reason": state.get("reason"),
            "daemonVersion": state.get("daemonVersion"),
            "keyboard": keyboard_payload,
            "otherDevices": [
                device.get("name")
                for device in (state.get("devices") or [])
                if not keyboard or device.get("serial") != keyboard.get("serial")
            ],
            "lastError": self.last_error,
            "applying": self.apply_in_flight,
            "restorePending": self.restore_pending,
            "updatedAt": datetime.now(timezone.utc).isoformat(),
        }

    def write_status(self):
        try:
            config_mod.save_status(self.status_payload(), self.status_path)
        except OSError as error:
            log.warning("Failed to write status snapshot: %s", error)


def public_probe_state(state):
    """Discovery state safe to print: no introspection blobs, serials hashed."""
    def _device(device):
        if not device:
            return None
        return {
            "serial": redact_device_serial(device.get("serial")),
            "name": device.get("name"),
            "role": device.get("role"),
            "type": device.get("type"),
            "firmwareVersion": device.get("firmwareVersion"),
            "brightness": device.get("brightness"),
            "matrixDimensions": device.get("matrixDimensions"),
            "capabilities": device.get("capabilities"),
        }

    keyboard = state.get("keyboard") if isinstance(state, dict) else None
    return {
        "available": bool(state.get("available")) if isinstance(state, dict) else False,
        "reason": state.get("reason") if isinstance(state, dict) else None,
        "daemonVersion": state.get("daemonVersion") if isinstance(state, dict) else None,
        "keyboard": _device(keyboard),
        "devices": [_device(d) for d in (state.get("devices") or [])] if isinstance(state, dict) else [],
    }


# -- GLib wiring -----------------------------------------------------------------


def _run_probe():
    client = OpenRazerClient()
    state = client.discover_state()
    print(json.dumps(public_probe_state(state), indent=2))
    return 0 if state.get("available") else 1


def run_daemon(config_path=None):
    if not HAVE_GIO:
        print(
            "error: PyGObject Gio bindings (python3-gi) not found; "
            "the daemon needs them for OpenRazer D-Bus access.\n"
            "Install with (Debian/Ubuntu): sudo apt install python3-gi",
            file=sys.stderr,
        )
        return 2

    from gi.repository import Gio, GLib

    client = OpenRazerClient()
    effective_path = config_path or config_mod.CONFIG_PATH
    seeded, _mtime = config_mod.ensure_config(
        None if config_path is None else effective_path
    )
    controller = Controller(client, config_path=effective_path, config_data=seeded)

    restore_retry_id = {"id": None}
    refresh_id = {"id": None}
    config_id = {"id": None}

    def schedule_restore_retry(delay_seconds):
        if restore_retry_id["id"] is not None:
            return

        def _retry():
            restore_retry_id["id"] = None
            delay = controller.maybe_restore()
            if delay is not None:
                schedule_restore_retry(delay)
            return GLib.SOURCE_REMOVE

        restore_retry_id["id"] = GLib.timeout_add(
            int(delay_seconds * 1000), _retry
        )

    def refresh_and_restore():
        controller.refresh_backend()
        delay = controller.maybe_restore()
        if delay is not None:
            schedule_restore_retry(delay)

    def schedule_refresh(delay_ms):
        if refresh_id["id"] is not None:
            GLib.source_remove(refresh_id["id"])
            refresh_id["id"] = None

        def _refresh():
            refresh_id["id"] = None
            client.clear_introspection_cache()
            refresh_and_restore()
            return GLib.SOURCE_REMOVE

        refresh_id["id"] = GLib.timeout_add(delay_ms, _refresh)

    # Config file watching.
    monitor = Gio.File.new_for_path(effective_path).monitor_file(
        Gio.FileMonitorFlags.NONE, None
    )

    def _on_config_changed(*_args):
        if config_id["id"] is not None:
            GLib.source_remove(config_id["id"])

        def _reload():
            config_id["id"] = None
            controller.reload_config()
            return GLib.SOURCE_REMOVE

        config_id["id"] = GLib.timeout_add(CONFIG_DEBOUNCE_MS, _reload)

    monitor.connect("changed", _on_config_changed)

    # OpenRazer hotplug signals.
    def _on_openrazer_signal(_conn, _sender, _path, _iface, _signal, _params):
        client.clear_introspection_cache()
        schedule_refresh(HOTPLUG_REFRESH_DELAY_MS)

    try:
        session = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        session.signal_subscribe(
            RAZER_SERVICE, RAZER_DEVICES_IFACE, "device_added",
            RAZER_MANAGER_PATH, None, Gio.DBusSignalFlags.NONE, _on_openrazer_signal, None,
        )
        session.signal_subscribe(
            RAZER_SERVICE, RAZER_DEVICES_IFACE, "device_removed",
            RAZER_MANAGER_PATH, None, Gio.DBusSignalFlags.NONE,
            lambda *_a: schedule_refresh(HOTPLUG_REMOVED_REFRESH_DELAY_MS), None,
        )
        session.signal_subscribe(
            "org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged",
            "/org/freedesktop/DBus", RAZER_SERVICE, Gio.DBusSignalFlags.NONE,
            _on_openrazer_signal, None,
        )
    except Exception as error:  # noqa: BLE001 - polling still recovers devices
        log.warning("Could not subscribe to OpenRazer hotplug signals: %s", error)

    # Lights off on shutdown.
    try:
        system = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)

        def _on_prepare_for_shutdown(_conn, _sender, _path, _iface, _signal, params):
            try:
                preparing = params.get_child_value(0).get_boolean()
            except Exception:  # noqa: BLE001
                preparing = False
            if preparing:
                controller.shutdown_lights_off()

        system.signal_subscribe(
            LOGIN1_SERVICE, LOGIN1_MANAGER_IFACE, "PrepareForShutdown",
            LOGIN1_MANAGER_PATH, None, Gio.DBusSignalFlags.NONE,
            _on_prepare_for_shutdown, None,
        )
    except Exception as error:  # noqa: BLE001
        log.warning("Could not subscribe to login1 shutdown signal: %s", error)

    def _poll_late_keyboard():
        if controller.keyboard:
            return GLib.SOURCE_CONTINUE
        controller.refresh_backend()
        if controller.check_late_keyboard():
            schedule_refresh(HOTPLUG_REFRESH_DELAY_MS)
        delay = controller.maybe_restore()
        if delay is not None:
            schedule_restore_retry(delay)
        return GLib.SOURCE_CONTINUE

    GLib.timeout_add_seconds(LATE_KEYBOARD_POLL_SECONDS, _poll_late_keyboard)
    GLib.timeout_add_seconds(
        STATUS_HEARTBEAT_SECONDS,
        lambda: (controller.write_status(), GLib.SOURCE_CONTINUE)[1],
    )

    refresh_and_restore()
    log.info("razer-keyboard-rgb-controld running (config: %s)", effective_path)
    GLib.MainLoop().run()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="razer-keyboard-rgb-controld",
        description="Apply the saved Razer keyboard RGB preset (OpenRazer daemon).",
    )
    parser.add_argument(
        "--probe", action="store_true",
        help="Print OpenRazer discovery state as JSON and exit.",
    )
    parser.add_argument(
        "--config", metavar="PATH",
        help="Config file to watch (default: ~/.config/razer-keyboard-rgb-control/config.json).",
    )
    parser.add_argument(
        "--verbose", action="store_true", help="Enable debug logging."
    )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="[%(name)s] %(message)s",
    )
    if args.probe:
        return _run_probe()
    return run_daemon(args.config)


if __name__ == "__main__":
    raise SystemExit(main())
