#!/usr/bin/env python3
"""razer-keyboard-rgb-controld: daemon applying the saved RGB preset.

Owns all OpenRazer D-Bus traffic. The GUI only rewrites config.json; this
daemon watches it and applies changes live (following the default file's
`config_path` pointer to a custom config file when one is set, the same
way mouse-controld does), reapplies the saved lighting
whenever the keyboard (re)appears, recovers a keyboard that is present on
USB but missing from the session bus by restarting openrazer-daemon, turns
the lights off while the session is locked or the system suspends/shuts
down, and turns them back on at unlock and on resume. It writes a status
snapshot the GUI reads.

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
LOGIN1_SESSION_IFACE = "org.freedesktop.login1.Session"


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
                 now_fn=time.monotonic, config_data=None,
                 idle_delay_seconds=0, config_override=None):
        self.client = client
        # config_path is the *default* (bootstrap) file, which may carry a
        # `config_path` pointer to the file actually holding settings;
        # config_override (--config) pins that file instead. The pointer
        # is re-resolved on every reload, so switching files in the GUI
        # needs no daemon restart (see config.effective_config_path).
        self._config_override = config_override
        self._default_config_path = config_path or config_mod.CONFIG_PATH
        self.config_path = config_mod.effective_config_path(
            self._default_config_path, override=config_override)
        self.status_path = status_path or config_mod.STATUS_PATH
        self._now = now_fn
        self.config = config_data if config_data is not None else config_mod.default_config()
        self.backend_state = _unavailable_state("Discovering Razer devices…")
        self.last_error = None
        self.apply_in_flight = False
        self.restore_pending = False
        self.restore_attempts = 0
        self.session_locked = False
        self._restore_force = False
        # Desktop idle timeout (seconds, 0 = screen never blanks). Used
        # to expire a wake-at-lock-screen restore: if the user wakes
        # the prompt but then does not log in, lights go off again when
        # the screen would blank, even though no further IdleHint
        # transition is emitted in that state.
        self.idle_delay_seconds = idle_delay_seconds
        self.prompt_wake_deadline = None
        self._display_on = None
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
        """Re-read the effective config file (re-resolving the default
        file's `config_path` pointer first, so a file switch in the GUI
        is followed live). Returns True when the settings changed (and
        were applied if a keyboard is present). An unreadable/missing
        effective file keeps the last-good config and records the error;
        `config_path` still tracks the attempted file so the wiring can
        watch it and pick the file up once it is fixed/created."""
        new_path = config_mod.effective_config_path(
            self._default_config_path, override=self._config_override)
        try:
            new_config = config_mod.read_config_file(new_path)
        except (OSError, ValueError) as error:
            self.config_path = new_path
            self.last_error = f"Config file is unreadable: {error}"
            log.warning(self.last_error)
            self.write_status()
            return False
        changed = new_config != self.config
        self.config = new_config
        self.config_path = new_path
        self.last_error = None
        if changed:
            self.apply_current_config()
        self.write_status()
        return changed

    def sync_effective_path(self):
        """Reload only when the pointer now resolves to a different file
        than the one tracked. Periodic-poll backstop for the file
        monitors (e.g. the pointed-at file appearing after a hand edit).
        Returns True when a reload was triggered."""
        new_path = config_mod.effective_config_path(
            self._default_config_path, override=self._config_override)
        if new_path == self.config_path:
            return False
        self.reload_config()
        return True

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
        # Never overwrite an existing-but-unreadable effective file (the
        # GUI's blocked mode works from built-in storage meanwhile); a
        # merely missing file is seeded by the save as before.
        exists, valid, _error = config_mod.probe_config_file(self.config_path)
        if exists and not valid:
            log.warning(
                "Skipping brightness sync: config file %s is unreadable",
                self.config_path,
            )
            return
        try:
            config_mod.save_config(self.config, self.config_path)
        except OSError as error:
            log.warning("Failed to save synced brightness: %s", error)

    def maybe_restore(self):
        """Apply the saved state after (re)connect/start.

        Returns a retry delay in seconds, or None when done/idle."""
        if not self.restore_pending or self.apply_in_flight or not self.keyboard:
            return None
        if self.session_locked and not self._restore_force:
            # Locked with nobody at the prompt: keep the pending restore
            # queued for unlock/wake instead of lighting up now.
            return None
        self.restore_attempts += 1
        attempt = self.restore_attempts
        if self._apply_to_keyboard():
            self.restore_pending = False
            self.restore_attempts = 0
            self._restore_force = False
            self._rediscover_after_apply()
            return None
        if attempt >= RESTORE_MAX_ATTEMPTS:
            log.warning("Giving up on automatic keyboard lighting restore")
            self.restore_pending = False
            self.restore_attempts = 0
            self._restore_force = False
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

    def _turn_off_now(self, context):
        keyboard = self.keyboard
        if not keyboard:
            return False
        try:
            self.client.apply_none(keyboard)
            return True
        except Exception as error:  # noqa: BLE001
            log.warning("Failed to turn off keyboard lights on %s: %s", context, error)
            return False

    def shutdown_lights_off(self):
        self._turn_off_now("shutdown")

    # -- lock / unlock / suspend / resume --------------------------------------
    #
    # Lights follow the session: off while locked or suspended, back on
    # when the user returns. Resuming from suspend counts as the user
    # coming back even though the session is still locked (the password
    # prompt is showing), so the saved preset is restored then too; the
    # same applies to becoming active again at a blanked lock screen
    # (session IdleHint going false). Locking or going idle while locked
    # turns them off again, and an ordinary queued restore does not
    # light up while locked unless it was explicitly requested by an
    # unlock/wake event (_restore_force).

    def on_session_lock(self):
        self.session_locked = True
        self._restore_force = False
        self.prompt_wake_deadline = None
        self._turn_off_now("lock")
        self.write_status()

    def on_session_idle_hint(self, idle):
        """login1 session IdleHint changed. Becoming idle (screen
        blanking, unattended) turns lights off; becoming active again
        (user woke the display / returned) restores the saved preset.
        This is deliberately not gated on the tracked lock state: the
        shell's own lock path may not emit a login1 Lock signal at all
        (only the later Unlock), so IdleHint transitions are the
        reliable blank/wake signal. Restoring is always safe because
        the saved selection is re-applied as-is (an "off" selection
        stays off). Returns a retry delay or None."""
        if idle:
            self._restore_force = False
            self.prompt_wake_deadline = None
            self._turn_off_now("idle")
            self.write_status()
            return None
        return self._request_restore(wake=True)

    def on_session_unlock(self):
        """Restore the saved preset. Returns a retry delay or None."""
        self.session_locked = False
        return self._request_restore()

    def on_prepare_for_shutdown(self, preparing):
        """login1 PrepareForShutdown: True = going down/suspending (lights
        off), False = resumed (restore the saved preset)."""
        if preparing:
            self._restore_force = False
            self.prompt_wake_deadline = None
            self._turn_off_now("suspend/shutdown")
            self.write_status()
            return None
        return self._request_restore(wake=True)

    def _request_restore(self, wake=False):
        self._restore_force = True
        if wake and self.idle_delay_seconds > 0:
            self.prompt_wake_deadline = self._now() + self.idle_delay_seconds
        elif not wake:
            self.prompt_wake_deadline = None
        if not self.keyboard:
            self.write_status()
            return None
        self.restore_pending = True
        self.restore_attempts = 0
        delay = self.maybe_restore()
        self.write_status()
        return delay

    def on_screensaver_wake(self):
        """org.gnome.ScreenSaver WakeUpScreen: the display was woken
        while the screensaver is active (lock prompt shown again after
        blanking). Restore the preset and re-arm the prompt deadline.
        Returns a retry delay or None."""
        return self._request_restore(wake=True)

    def on_display_power_save_mode(self, mode):
        """Mutter DisplayConfig PowerSaveMode changed (0 = display on,
        non-zero = blanked/off). This is the only signal that fires on
        every blank and every wake at the lock prompt -- IdleHint only
        transitions on the first blank/wake of a lock cycle, and
        WakeUpScreen only at unlock -- so drive the lights directly
        from its transitions: blank -> off, wake -> restore (which
        also re-arms the prompt deadline as a backstop). Returns a
        retry delay or None."""
        display_on = mode == 0
        previous = self._display_on
        self._display_on = display_on
        if previous is None or previous == display_on:
            return None
        if not display_on:
            self._restore_force = False
            self.prompt_wake_deadline = None
            self._turn_off_now("display off")
            self.write_status()
            return None
        return self._request_restore(wake=True)

    def check_prompt_wake_deadline(self, screensaver_active=None, now=None):
        """Expire a wake-at-lock-screen restore. Called periodically by
        the wiring with the current screensaver activity down the line:
        if the deadline passed while the screensaver is still active
        (nobody logged in), lights go off again. Returns True when the
        lights were turned off."""
        if self.prompt_wake_deadline is None:
            return False
        now = self._now() if now is None else now
        if now < self.prompt_wake_deadline:
            return False
        self.prompt_wake_deadline = None
        self._restore_force = False
        if screensaver_active:
            self._turn_off_now("lock prompt idle timeout")
            self.write_status()
            return True
        # User is on the desktop (or screensaver state unknown and the
        # session unlocked): drop the deadline without touching lights.
        self.write_status()
        return False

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
            "sessionLocked": self.session_locked,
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
    # ensure_config(None) seeds the pointer-indirected effective file;
    # an explicit --config seeds just that file.
    seeded, _mtime = config_mod.ensure_config(config_path)
    def _desktop_idle_delay_seconds():
        # org.gnome.desktop.session idle-delay (uint32 seconds). Used
        # for the lock-prompt wake deadline. A configured 0 still blanks
        # at the lock dialog (the shell blanks it on its own timer), so
        # fall back to 60s for the prompt deadline in that case; the
        # deadline only ever turns lights off while the screensaver is
        # active. No schema (non-GNOME): no deadline.
        try:
            settings = Gio.Settings.new("org.gnome.desktop.session")
            value = int(settings.get_uint("idle-delay"))
        except Exception:  # noqa: BLE001
            return 0
        return value if value > 0 else 60

    controller = Controller(
        client, config_path=config_mod.CONFIG_PATH,
        config_override=config_path, config_data=seeded,
        idle_delay_seconds=_desktop_idle_delay_seconds(),
    )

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

    # Config file watching: watch both the default file (the GUI rewrites
    # it when the `config_path` pointer switches) and the effective file
    # holding the settings, and re-watch when the pointer moves.
    watched_monitors = {}

    def _rewatch_config_files():
        wanted = {controller._default_config_path, controller.config_path}
        for path in list(watched_monitors):
            if path not in wanted:
                watched_monitors.pop(path).cancel()
        for path in wanted:
            if path not in watched_monitors:
                monitor = Gio.File.new_for_path(path).monitor_file(
                    Gio.FileMonitorFlags.NONE, None
                )
                monitor.connect("changed", _on_config_changed)
                watched_monitors[path] = monitor

    def _on_config_changed(*_args):
        if config_id["id"] is not None:
            GLib.source_remove(config_id["id"])

        def _reload():
            config_id["id"] = None
            controller.reload_config()
            _rewatch_config_files()
            return GLib.SOURCE_REMOVE

        config_id["id"] = GLib.timeout_add(CONFIG_DEBOUNCE_MS, _reload)

    _rewatch_config_files()

    # OpenRazer hotplug signals.
    def _on_openrazer_signal(_conn, _sender, _path, _iface, _signal, _params, _user_data):
        client.clear_introspection_cache()
        schedule_refresh(HOTPLUG_REFRESH_DELAY_MS)

    session_bus = None
    try:
        session_bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        session_bus.signal_subscribe(
            RAZER_SERVICE, RAZER_DEVICES_IFACE, "device_added",
            RAZER_MANAGER_PATH, None, Gio.DBusSignalFlags.NONE, _on_openrazer_signal, None,
        )
        session_bus.signal_subscribe(
            RAZER_SERVICE, RAZER_DEVICES_IFACE, "device_removed",
            RAZER_MANAGER_PATH, None, Gio.DBusSignalFlags.NONE,
            lambda *_a: schedule_refresh(HOTPLUG_REMOVED_REFRESH_DELAY_MS), None,
        )
        session_bus.signal_subscribe(
            "org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged",
            "/org/freedesktop/DBus", RAZER_SERVICE, Gio.DBusSignalFlags.NONE,
            _on_openrazer_signal, None,
        )
    except Exception as error:  # noqa: BLE001 - polling still recovers devices
        log.warning("Could not subscribe to OpenRazer hotplug signals: %s", error)

    # Screensaver signals: ActiveChanged (diagnostic) and WakeUpScreen
    # (display woken while the screensaver is active, e.g. back at the
    # lock prompt after blanking -- the wake event the session signals
    # do not provide on the second and later wakes).
    if session_bus is not None:
        def _on_screensaver_active_changed(_c, _s, _p, _i, _sig, params, _ud):
            try:
                active = params.get_child_value(0).get_boolean()
            except Exception:  # noqa: BLE001
                return
            log.info("ScreenSaver ActiveChanged: %s", active)

        def _on_screensaver_wake(_c, _s, _p, _i, _sig, _params, _ud):
            log.info("ScreenSaver WakeUpScreen; restoring keyboard lights")
            delay = controller.on_screensaver_wake()
            if delay is not None:
                schedule_restore_retry(delay)

        try:
            session_bus.signal_subscribe(
                "org.gnome.ScreenSaver", "org.gnome.ScreenSaver",
                "ActiveChanged", "/org/gnome/ScreenSaver", None,
                Gio.DBusSignalFlags.NONE, _on_screensaver_active_changed, None,
            )
            session_bus.signal_subscribe(
                "org.gnome.ScreenSaver", "org.gnome.ScreenSaver",
                "WakeUpScreen", "/org/gnome/ScreenSaver", None,
                Gio.DBusSignalFlags.NONE, _on_screensaver_wake, None,
            )
        except Exception as error:  # noqa: BLE001
            log.warning("Could not subscribe to ScreenSaver signals: %s", error)

    # Lights off while the session is locked or the system is
    # suspending/shutting down; back on at unlock and on resume.
    try:
        system = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)

        def _on_prepare(_conn, _sender, _path, _iface, signal_name, params, _user_data):
            # PrepareForSleep (suspend/hibernate) and PrepareForShutdown
            # (shutdown) share the same (b) signature and meaning here:
            # True = going to sleep/down, False = back up.
            try:
                preparing = params.get_child_value(0).get_boolean()
            except Exception:  # noqa: BLE001
                preparing = False
            log.info("login1 %s: %s", signal_name, preparing)
            delay = controller.on_prepare_for_shutdown(preparing)
            if delay is not None:
                schedule_restore_retry(delay)

        for prepare_signal in ("PrepareForSleep", "PrepareForShutdown"):
            system.signal_subscribe(
                LOGIN1_SERVICE, LOGIN1_MANAGER_IFACE, prepare_signal,
                LOGIN1_MANAGER_PATH, None, Gio.DBusSignalFlags.NONE,
                _on_prepare, None,
            )

        # Lock/Unlock are per-session-object signals, so subscribe to this
        # user's session object specifically. GetSessionByPID cannot be
        # used from a systemd --user service (its cgroup is user@<uid>,
        # not a session scope), so discover sessions via ListSessions and
        # follow SessionNew/SessionRemoved for later logins.
        uid = os.getuid()
        session_sub = {"path": None, "ids": []}

        def _variant_string(variant):
            value = variant.get_string()
            return value[0] if isinstance(value, tuple) else value

        def _list_own_session_paths():
            try:
                reply = system.call_sync(
                    LOGIN1_SERVICE, LOGIN1_MANAGER_PATH, LOGIN1_MANAGER_IFACE,
                    "ListSessions", None,
                    GLib.VariantType("(a(susso))"), Gio.DBusCallFlags.NONE,
                    5000, None,
                )
                sessions = reply.get_child_value(0)
                paths = []
                for index in range(sessions.n_children()):
                    item = sessions.get_child_value(index)
                    if item.get_child_value(1).get_uint32() == uid:
                        paths.append(_variant_string(item.get_child_value(4)))
                return paths
            except Exception:  # noqa: BLE001
                return []

        def _is_session_locked(path):
            try:
                reply = system.call_sync(
                    LOGIN1_SERVICE, path, "org.freedesktop.DBus.Properties",
                    "Get",
                    GLib.Variant("(ss)", [LOGIN1_SESSION_IFACE, "LockedHint"]),
                    GLib.VariantType("(v)"), Gio.DBusCallFlags.NONE, 5000, None,
                )
                return bool(reply.get_child_value(0).get_child_value(0).get_boolean())
            except Exception:  # noqa: BLE001
                return False

        def _on_session_lock(_conn, _sender, path, _iface, _signal, _params, _user_data):
            if path != session_sub["path"]:
                return
            log.info("Session locked; turning keyboard lights off")
            controller.on_session_lock()

        def _on_session_unlock(_conn, _sender, path, _iface, _signal, _params, _user_data):
            if path != session_sub["path"]:
                return
            log.info("Session unlocked; restoring keyboard lights")
            delay = controller.on_session_unlock()
            if delay is not None:
                schedule_restore_retry(delay)

        def _on_session_properties_changed(_conn, _sender, path, _iface, _signal, params, _user_data):
            if path != session_sub["path"]:
                return
            try:
                changed = params.get_child_value(1)
                changed_keys = [
                    _variant_string(changed.get_child_value(i).get_child_value(0))
                    for i in range(changed.n_children())
                ]
                log.info("Session properties changed: %s", ", ".join(changed_keys))
                for index in range(changed.n_children()):
                    entry = changed.get_child_value(index)
                    key = _variant_string(entry.get_child_value(0))
                    if key != "IdleHint":
                        continue
                    idle = entry.get_child_value(1).get_child_value(0).get_boolean()
                    log.info(
                        "Session IdleHint=%s (locked=%s)",
                        idle, controller.session_locked,
                    )
                    delay = controller.on_session_idle_hint(bool(idle))
                    if delay is not None:
                        schedule_restore_retry(delay)
                    return
            except Exception as error:  # noqa: BLE001
                log.warning("Failed to parse session PropertiesChanged: %s", error)

        def _subscribe_session(path):
            for sub_id in session_sub["ids"]:
                system.signal_unsubscribe(sub_id)
            session_sub["ids"] = []
            session_sub["path"] = path
            if not path:
                return
            for member, handler in (
                ("Lock", _on_session_lock),
                ("Unlock", _on_session_unlock),
            ):
                session_sub["ids"].append(system.signal_subscribe(
                    LOGIN1_SERVICE, LOGIN1_SESSION_IFACE, member, path,
                    None, Gio.DBusSignalFlags.NONE, handler, None,
                ))
            session_sub["ids"].append(system.signal_subscribe(
                LOGIN1_SERVICE, "org.freedesktop.DBus.Properties",
                "PropertiesChanged", path, None, Gio.DBusSignalFlags.NONE,
                _on_session_properties_changed, None,
            ))
            log.info("Subscribed to login1 lock/unlock (session: %s)", path)
            if _is_session_locked(path):
                controller.on_session_lock()

        def _signal_session_path(params):
            try:
                return _variant_string(params.get_child_value(1))
            except Exception:  # noqa: BLE001
                return ""

        def _on_session_new(_conn, _sender, _path, _iface, _signal, params, _user_data):
            new_path = _signal_session_path(params)
            if new_path and new_path in _list_own_session_paths():
                _subscribe_session(new_path)

        def _on_session_removed(_conn, _sender, _path, _iface, _signal, params, _user_data):
            removed_path = _signal_session_path(params)
            if removed_path and removed_path == session_sub["path"]:
                paths = _list_own_session_paths()
                _subscribe_session(paths[0] if paths else None)

        system.signal_subscribe(
            LOGIN1_SERVICE, LOGIN1_MANAGER_IFACE, "SessionNew",
            LOGIN1_MANAGER_PATH, None, Gio.DBusSignalFlags.NONE,
            _on_session_new, None,
        )
        system.signal_subscribe(
            LOGIN1_SERVICE, LOGIN1_MANAGER_IFACE, "SessionRemoved",
            LOGIN1_MANAGER_PATH, None, Gio.DBusSignalFlags.NONE,
            _on_session_removed, None,
        )
        initial_paths = _list_own_session_paths()
        _subscribe_session(initial_paths[0] if initial_paths else None)
    except Exception as error:  # noqa: BLE001
        log.warning("Could not subscribe to login1 lock/shutdown signals: %s", error)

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

    def _screensaver_active():
        if session_bus is None:
            return None
        try:
            reply = session_bus.call_sync(
                "org.gnome.ScreenSaver", "/org/gnome/ScreenSaver",
                "org.gnome.ScreenSaver", "GetActive", None,
                GLib.VariantType("(b)"), Gio.DBusCallFlags.NONE, 5000, None,
            )
            return bool(reply.get_child_value(0).get_boolean())
        except Exception:  # noqa: BLE001
            return None

    _last_power_save_mode = {"value": None}

    def _poll_prompt_wake_deadline():
        # Backstop for the file monitors: follow a pointer switch (or a
        # pointed-at file appearing) even if a monitor event was missed.
        if controller.sync_effective_path():
            _rewatch_config_files()
        deadline = controller.prompt_wake_deadline
        if deadline is not None and time.monotonic() >= deadline:
            if controller.check_prompt_wake_deadline(
                screensaver_active=_screensaver_active()
            ):
                log.info("Keyboard lights off: lock prompt idle timeout")
        if session_bus is not None:
            try:
                reply = session_bus.call_sync(
                    "org.gnome.Mutter.DisplayConfig",
                    "/org/gnome/Mutter/DisplayConfig",
                    "org.freedesktop.DBus.Properties", "Get",
                    GLib.Variant(
                        "(ss)",
                        ["org.gnome.Mutter.DisplayConfig", "PowerSaveMode"],
                    ),
                    GLib.VariantType("(v)"), Gio.DBusCallFlags.NONE,
                    5000, None,
                )
                mode = reply.get_child_value(0).get_child_value(0).get_int32()
                if mode != _last_power_save_mode["value"]:
                    log.info("DisplayConfig PowerSaveMode: %s", mode)
                    _last_power_save_mode["value"] = mode
                    delay = controller.on_display_power_save_mode(mode)
                    if delay is not None:
                        schedule_restore_retry(delay)
            except Exception:  # noqa: BLE001
                pass
        return GLib.SOURCE_CONTINUE

    GLib.timeout_add_seconds(LATE_KEYBOARD_POLL_SECONDS, _poll_late_keyboard)
    GLib.timeout_add_seconds(5, _poll_prompt_wake_deadline)
    GLib.timeout_add_seconds(
        STATUS_HEARTBEAT_SECONDS,
        lambda: (controller.write_status(), GLib.SOURCE_CONTINUE)[1],
    )

    refresh_and_restore()
    log.info("razer-keyboard-rgb-controld running (config: %s)", controller.config_path)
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
        help="Config file to watch (default: the config_path pointer in "
             "~/.config/razer-keyboard-rgb-control/config.json, else that file).",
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
