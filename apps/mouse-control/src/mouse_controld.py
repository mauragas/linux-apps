#!/usr/bin/env python3
"""mouse-controld: the mouse-control daemon.

Initialization contract (see README "Why the daemon never restarts devices"):

1. Create the uinput virtual input device ONCE, immediately at startup,
   before the mouse is even connected, and keep it for the daemon's
   whole lifetime. Destroying it while gnome-shell holds it open can
   crash the shell, so it must never happen mid-session. Bluetooth
   disconnects therefore only ungrab the
   physical device and re-apply settings on reconnect.
2. Poll for the MX Master 3S (hidraw node + evdev node), grab it, apply
   config.json via HID++, and forward events through the virtual device.
3. Watch config.json (mtime); apply changes live. The daemon is never
   restarted for a settings change. When the default config carries a
   `config_path` pointer (custom config file, see config.py), the daemon
   follows it live the same way — the pointer is re-read on every poll, so
   switching files in the UI needs no restart either.

The daemon must never die because of device errors: every input-path
failure is logged and retried. The only orderly exit is SIGTERM/SIGINT
(logout), which ungrabs, closes HID++, and only then destroys the
virtual device.
"""

import argparse
import json
import logging
import os
import queue
import signal
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hidpp as hidpp_mod  # noqa: E402
from actions import ActionExecutor  # noqa: E402
import config as cfgmod  # noqa: E402
from inputdev import (  # noqa: E402
    BTN_LEFT,
    BTN_RIGHT,
    EV_KEY,
    EV_REL,
    EV_SYN,
    REL_HWHEEL,
    REL_HWHEEL_HI_RES,
    REL_WHEEL,
    REL_WHEEL_HI_RES,
    BUTTON_CODES,
    PhysicalInput,
    VirtualInput,
    find_mouse_evdev,
)

log = logging.getLogger("mouse-control.daemon")

STATUS_WRITE_INTERVAL = 10.0  # heartbeat, seconds


def effective_battery_status(device_status):
    """Decide the display status: trust the device's Unified Battery
    charging-status byte. (An earlier trend-based fallback existed only
    because battery() mistakenly called GetCapabilities func 0, whose
    padding byte always read "discharging" at a stuck 15%.)"""
    return device_status or "unknown"


LOW_BATTERY_THRESHOLDS = (20, 10, 5)
_CHARGING_STATES = ("recharging", "full", "slow recharge")


def low_battery_band(level, effective_status, notified_band):
    """Pure notification state machine.

    Returns (band_to_notify_or_None, new_notified_band). Notifies once
    per downward band crossing (20 -> 10 -> 5), re-arms above 25% or
    while charging.
    """
    if level is None or level < 0:
        return None, notified_band
    if effective_status in _CHARGING_STATES or level > 25:
        return None, None
    if level > 20:
        return None, None
    band = 20 if level > 10 else 10 if level > 5 else 5
    if notified_band is None or band < notified_band:
        return band, band
    return None, notified_band


class MouseDaemon:
    def __init__(self, config_path=None):
        # config_path is an explicit override (--config); without it the
        # effective file comes from the default file's `config_path`
        # pointer (see config.effective_config_path).
        self._config_override = config_path
        self._default_config_path = cfgmod.CONFIG_PATH
        self.config_path = cfgmod.effective_config_path(
            self._default_config_path, override=config_path)
        self.config, self.config_mtime = cfgmod.load_config(self.config_path)
        self.virtual = None
        self.hidpp = None
        self.phys = None
        self.executor = None
        self.controls_by_cid = {}
        self.diverted_cids = set()
        self.evdev_remap = {}        # evdev BTN code -> action dict
        self.evdev_pressed = {}      # evdev BTN code -> action dict (held)
        self.pressed_cids = set()    # diverted CIDs currently down
        self.thumb_info = {}
        # HID++ notifications arrive on the reader thread; they are only
        # ENQUEUED there and executed on the main loop. Executing actions
        # (which may make HID++ calls) in the reader thread deadlocks
        # against response dispatch and stalls input for seconds.
        self._hidpp_events = queue.Queue()
        self._status_dirty = False
        self._wheel_acc = 0.0        # scaled hi-res remainder
        self._wheel_low_acc = 0.0    # hi-res units toward next REL_WHEEL
        self._stop = threading.Event()
        self._state_lock = threading.Lock()
        self.status = {
            "connected": False,
            "battery_level": -1,
            "battery_status": "unknown",
            "dpi": -1,
            "host": -1,
            "device_name": "",
        }
        self._status_path = cfgmod.STATUS_PATH
        self._last_status_write = 0.0
        self._low_batt_notified = None
        self._last_battery_poll = 0.0

    # -- status -----------------------------------------------------------------

    def _set_status(self, **kw):
        with self._state_lock:
            changed = False
            for k, v in kw.items():
                if self.status.get(k) != v:
                    self.status[k] = v
                    changed = True
        if changed:
            self._write_status_file(force=True)

    def _write_status_file(self, force=False):
        now = time.monotonic()
        if not force and now - self._last_status_write < STATUS_WRITE_INTERVAL:
            return
        self._last_status_write = now
        try:
            os.makedirs(os.path.dirname(self._status_path), exist_ok=True)
            tmp = self._status_path + ".tmp"
            data = dict(self.status)
            data["updated"] = time.time()
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            os.replace(tmp, self._status_path)
        except OSError:
            log.debug("status file write failed", exc_info=True)

    # -- HID++ feature application -------------------------------------------

    def _apply_config(self):
        cfg = self.config
        self.executor.set_config(cfg)
        if self.hidpp is None:
            return
        dev = self.hidpp

        # DPI
        try:
            dev.dpi_set(int(cfg["dpi"]))
            self.executor.current_dpi = int(cfg["dpi"])
            self._set_status(dpi=int(cfg["dpi"]))
        except Exception:
            log.warning("failed to set DPI", exc_info=True)

        # SmartShift
        try:
            ss = cfg["smartshift"]
            cur = dev.smartshift_get()
            kwargs = {"active": bool(ss["on"]), "threshold": int(ss["threshold"])}
            if cur.get("version") == 2 and cur.get("torque_capable"):
                kwargs["torque"] = int(ss["torque"])
            dev.smartshift_set(**kwargs)
            self.executor.smartshift_on = bool(ss["on"])
        except Exception:
            log.warning("failed to apply SmartShift", exc_info=True)

        # HiRes wheel mode (scaling itself happens in _route_events)
        try:
            hs = cfg["hires_scroll"]
            dev.hires_set(on=bool(hs["on"]), invert=bool(hs["invert"]))
            self.executor.hires_on = bool(hs["on"])
        except Exception:
            log.warning("failed to apply HiRes wheel", exc_info=True)

        # Thumbwheel divert
        try:
            tw = cfg["thumbwheel"]
            want = bool(tw.get("divert")) and any(
                tw.get(side) for side in ("left", "right"))
            dev.thumbwheel_set(want, bool(tw.get("invert", False)))
            if want:
                self.thumb_info = dev.thumbwheel_info()
        except Exception:
            log.warning("failed to apply thumbwheel", exc_info=True)

        # Buttons: divert via HID++ where the control allows it; fall
        # back to evdev substitution (left/right are not divertable).
        self.evdev_remap = {}
        for cid, ctl in self.controls_by_cid.items():
            name = ctl.get("name")
            action = cfg["buttons"].get(name) if name else None
            divertable = ctl.get("divertable")
            if action and divertable:
                try:
                    dev.reprog_set_reporting(cid, ctl["task"], True)
                    self.diverted_cids.add(cid)
                    continue
                except Exception:
                    log.warning("divert failed for %s (cid 0x%02x); "
                                "falling back to evdev remap", name, cid,
                                exc_info=True)
            # Not diverted (by config or capability): make sure the
            # device-side state is clean, then evdev-remap if asked.
            if cid in self.diverted_cids:
                try:
                    dev.reprog_set_reporting(cid, ctl["task"], False)
                except Exception:
                    log.warning("undivert failed for cid 0x%02x", cid,
                                exc_info=True)
                self.diverted_cids.discard(cid)
            if action and name in BUTTON_CODES:
                self.evdev_remap[BUTTON_CODES[name]] = action

    def _notify_low_battery(self, level, band):
        """Desktop notification via org.freedesktop.Notifications.

        Best-effort: any failure (no session bus, no gi) is logged at
        debug level and swallowed.
        """
        try:
            from gi.repository import Gio, GLib
            urgency = 2 if band <= 10 else 1  # 0 low, 1 normal, 2 critical
            hints = {"urgency": GLib.Variant("y", urgency)}
            params = GLib.Variant(
                "(susssassa{sv}i)",
                ("Mouse Control", 0, "io.github.mauragas.mouse-control",
                 "Mouse battery low",
                 "MX Master 3S battery is at {}%. Plug in USB-C to charge."
                 .format(level),
                 [], hints, -1))
            proxy = Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SESSION, Gio.DBusProxyFlags.NONE, None,
                "org.freedesktop.Notifications",
                "/org/freedesktop/Notifications",
                "org.freedesktop.Notifications", None)
            proxy.call_sync("Notify", params, Gio.DBusCallFlags.NONE, -1, None)
            log.info("low battery notification sent (level=%s band=%s)",
                     level, band)
        except Exception:
            log.debug("low battery notification failed", exc_info=True)

    def _refresh_status(self):
        if self.hidpp is None:
            return
        try:
            bat = self.hidpp.battery()
            lvl = bat["level"]
            eff = effective_battery_status(bat["status"])
            self._set_status(
                battery_level=lvl if lvl is not None else -1,
                battery_status=eff)
            band, self._low_batt_notified = low_battery_band(
                lvl, eff, self._low_batt_notified)
            if band is not None:
                self._notify_low_battery(lvl, band)
        except Exception:
            log.debug("battery poll failed", exc_info=True)
        try:
            hosts = self.hidpp.host_info()
            self._set_status(host=hosts["current"] if hosts["current"] is not None else -1)
        except Exception:
            log.debug("host poll failed", exc_info=True)
        try:
            dpi = self.hidpp.dpi_get()
            if dpi.get("current") is not None:
                self.executor.current_dpi = dpi["current"]
                self._set_status(dpi=dpi["current"])
        except Exception:
            log.debug("dpi poll failed", exc_info=True)

    # -- connection management ------------------------------------------------

    def _connect(self):
        """Find + open the mouse. Returns True when fully connected."""
        path = hidpp_mod.find_mouse_hidraw()
        if not path:
            return False
        dev = hidpp_mod.HidppDevice(path)
        try:
            dev.open()
            # A Bluetooth mouse that just woke may need a moment; ping
            # proves the HID++ link before we do anything heavier.
            if not dev.ping():
                dev.close()
                return False
            name = dev.device_name()
            if "MX Master" not in name and "MX" not in name:
                log.debug("%s is not the target mouse (%r); skipping", path, name)
                dev.close()
                return False
            try:
                controls = dev.reprog_controls()
            except Exception:
                log.debug("ReprogControls unavailable on %s", path, exc_info=True)
                controls = []
        except Exception:
            log.debug("hidraw %s not ready yet", path, exc_info=True)
            try:
                dev.close()
            except Exception:
                pass
            return False

        evdev_path = find_mouse_evdev()
        if not evdev_path:
            log.debug("hidraw found but no matching evdev node yet")
            dev.close()
            return False
        try:
            phys = PhysicalInput(evdev_path)
            phys.grab()
        except Exception:
            log.warning("cannot grab %s (input group / udev rule missing?)",
                        evdev_path, exc_info=True)
            dev.close()
            return False

        self.hidpp = dev
        self.phys = phys
        self.executor.hidpp = dev
        self.controls_by_cid = {c["cid"]: c for c in controls}
        self.diverted_cids = set()
        self.pressed_cids = set()
        self.evdev_pressed = {}

        # Notifications: reader thread only enqueues; the main loop
        # executes (see _drain_hidpp_events). No wheel handler: this
        # device sends no HiRes wheel notifications — wheel arrives as
        # ordinary evdev axes and is scaled in _route_events.
        try:
            ridx, _ = dev.feature_index(dev.reprog_feature())
            dev.on_notification(
                ridx, 0, lambda p: self._hidpp_events.put(("buttons", p)))
        except Exception:
            log.warning("no ReprogControls notifications", exc_info=True)
        try:
            tidx, _ = dev.feature_index(hidpp_mod.F_THUMB_WHEEL)
            dev.on_notification(
                tidx, 0, lambda p: self._hidpp_events.put(("thumb", p)))
        except Exception:
            log.warning("no ThumbWheel notifications", exc_info=True)

        # Honor a pointer switch (or edit) made while disconnected before
        # applying anything: the poll loop only reloads while connected.
        self._maybe_reload_config()
        self._apply_config()
        self._set_status(connected=True, device_name=name)
        self._refresh_status()
        self._last_battery_poll = time.monotonic()
        log.info("connected: %s via %s + %s", name, path, evdev_path)
        for c in controls:
            log.info("  control cid=0x%04x task=0x%04x name=%s divertable=%s",
                     c["cid"], c["task"], c.get("name"), c.get("divertable"))
        return True

    def _disconnect(self, reason="lost"):
        # Drop queued notifications; they belong to the dead link.
        while True:
            try:
                self._hidpp_events.get_nowait()
            except queue.Empty:
                break
        # Release anything held so no key/button sticks after the link drops.
        for cid in list(self.pressed_cids):
            act = self._action_for_cid(cid)
            if act:
                self.executor.release(act)
        for _code, act in list(self.evdev_pressed.items()):
            self.executor.release(act)
        self.pressed_cids.clear()
        self.evdev_pressed.clear()
        if self.phys is not None:
            try:
                self.phys.close()
            except Exception:
                pass
            self.phys = None
        if self.hidpp is not None:
            try:
                self.hidpp.close()
            except Exception:
                pass
            self.hidpp = None
            self.executor.hidpp = None
        self.controls_by_cid = {}
        self.diverted_cids = set()
        self._set_status(connected=False, battery_level=-1,
                         battery_status="unknown", host=-1, device_name="")
        log.info("disconnected (%s); virtual devices kept alive", reason)

    # -- HID++ notification handlers -------------------------------------------

    def _action_for_cid(self, cid):
        ctl = self.controls_by_cid.get(cid)
        if not ctl or not ctl.get("name"):
            return None
        return self.config["buttons"].get(ctl["name"])

    def _on_diverted_buttons(self, params):
        new = hidpp_mod.HidppDevice.parse_diverted_buttons(params)
        for cid in new - self.pressed_cids:
            act = self._action_for_cid(cid)
            if act:
                self.executor.press(act)
        for cid in self.pressed_cids - new:
            act = self._action_for_cid(cid)
            if act:
                self.executor.release(act)
        self.pressed_cids = new

    def _on_thumbwheel(self, params):
        ev = hidpp_mod.HidppDevice.parse_thumbwheel_event(params)
        if ev is None or ev["rotation"] == 0 or ev["rotation_status"] == 0:
            return
        # Make right positive (defaultDirection from GetInfo). Fire at
        # most one action per notification (IntervalGesture press-reset
        # semantics); notifications stream ~1-2 units per detent at
        # motion rate, so one trigger per notification matches.
        rot = ev["rotation"] * int(self.thumb_info.get("default_direction", 1))
        side = "right" if rot > 0 else "left"
        action = self.config["thumbwheel"].get(side)
        if not action:
            return
        log.debug("thumbwheel rot=%d side=%s", rot, side)
        self.executor.trigger(action)

    def _drain_hidpp_events(self):
        """Execute queued HID++ notifications on the main loop thread."""
        while True:
            try:
                kind, params = self._hidpp_events.get_nowait()
            except queue.Empty:
                return
            try:
                if kind == "buttons":
                    self._on_diverted_buttons(params)
                elif kind == "thumb":
                    self._on_thumbwheel(params)
            except Exception:
                log.exception("notification handling failed (continuing)")

    def _mark_status_dirty(self):
        self._status_dirty = True

    # -- wheel scaling (evdev path) -------------------------------------------

    def _scale_wheel(self, hi_value):
        """Scale one REL_WHEEL_HI_RES value by the configured multiplier.

        Returns synthesized [(type, code, value), ...]: scaled hi-res
        events plus one REL_WHEEL per 120 accumulated hi-res units
        (per-gesture accumulation semantics, applied to the kernel's
        hi-res stream instead of HID++ notifications, which this
        device does not send).
        """
        mult = float(self.config["hires_scroll"].get("multiplier", 1.0))
        self._wheel_acc += hi_value * mult
        hi = int(self._wheel_acc)  # truncates toward zero
        self._wheel_acc -= hi
        events = []
        if hi:
            events.append((EV_REL, REL_WHEEL_HI_RES, hi))
            self._wheel_low_acc += hi
            low = int(self._wheel_low_acc / 120)
            if low:
                events.append((EV_REL, REL_WHEEL, low))
                self._wheel_low_acc -= low * 120
        return events

    # -- physical event routing --------------------------------------------------

    def _route_events(self, events):
        cfg = self.config
        hires_synth = bool(cfg["hires_scroll"].get("on"))
        tw = cfg["thumbwheel"]
        thumb_synth = bool(tw.get("divert")) and any(
            tw.get(s) for s in ("left", "right"))
        pending = []
        for etype, code, value in events:
            if etype == EV_REL and code == REL_WHEEL_HI_RES and hires_synth:
                # Scale the kernel hi-res stream (this device sends no
                # HID++ wheel notifications); synthesize REL_WHEEL too.
                pending.extend(self._scale_wheel(value))
                continue
            if etype == EV_REL and code == REL_WHEEL and hires_synth:
                continue  # synthesized from the hi-res stream above
            elif etype == EV_REL and code in (REL_HWHEEL, REL_HWHEEL_HI_RES):
                if thumb_synth:
                    continue  # synthesized from thumbwheel notifications
            elif etype == EV_KEY and code in self.evdev_remap:
                act = self.evdev_remap[code]
                if value:
                    self.evdev_pressed[code] = act
                    self.executor.press(act)
                else:
                    self.evdev_pressed.pop(code, None)
                    self.executor.release(act)
                continue
            pending.append((etype, code, value))
            if etype == EV_SYN:
                if pending:
                    self.virtual.send(pending)
                    pending = []
        if pending:
            self.virtual.send(pending)

    # -- config watch -----------------------------------------------------------

    def _maybe_reload_config(self):
        # Re-resolve the pointer on every poll: switching the custom
        # config file in the UI rewrites the default file (the pointer
        # stub), and the daemon must follow it live — never restart.
        override = getattr(self, "_config_override", None)
        default_path = getattr(self, "_default_config_path", cfgmod.CONFIG_PATH)
        new_path = cfgmod.effective_config_path(default_path, override=override)
        path_changed = new_path != self.config_path
        try:
            mtime = os.stat(new_path).st_mtime
        except OSError:
            mtime = None
        if not path_changed and self.config_mtime is not None \
                and mtime == self.config_mtime:
            return
        if mtime is None:
            if path_changed:
                # Pointer to a file that does not exist (yet): the UI
                # seeds the target before writing the pointer, so this is
                # a hand-edit race. Keep the current config.
                log.warning("config file %s does not exist; "
                            "keeping current config", new_path)
            return
        exists, valid, error = cfgmod.probe_config_file(new_path)
        if exists and not valid:
            # Unreadable/corrupt effective file: keep the last-good config
            # rather than falling back to defaults (and never write — the
            # daemon only reads). Record path+mtime so the poll loop does
            # not re-log every iteration; fixing the file bumps its mtime
            # and the next poll picks it up.
            log.warning("config file %s is unreadable (%s); "
                        "keeping current config", new_path, error)
            self.config_path = new_path
            self.config_mtime = mtime
            return
        new_cfg, new_mtime = cfgmod.load_config(new_path)
        self.config = new_cfg
        self.config_path = new_path
        self.config_mtime = new_mtime if new_mtime is not None else mtime
        log.info("config reloaded from %s", self.config_path)
        if self.hidpp is not None:
            self._apply_config()
        self._refresh_status()

    # -- main loop ----------------------------------------------------------------

    def run(self):
        # 1. Virtual devices FIRST, once, before anything else. If this
        #    fails the daemon cannot function; fail loudly at startup
        #    (no virtuals exist yet, so exiting is safe here).
        try:
            self.virtual = VirtualInput()
        except Exception:
            log.error("cannot create uinput virtual device. Install the "
                      "udev rule and make sure your user is in the 'input' "
                      "group (see README), then re-login.", exc_info=True)
            return 1
        self.executor = ActionExecutor(self.virtual, None, self.config)
        self.executor.on_state_change = self._mark_status_dirty
        self._write_status_file(force=True)
        log.info("mouse-controld started (virtual input ready); "
                 "config: %s; waiting for mouse", self.config_path)

        attempt = 0
        try:
            while not self._stop.is_set():
                if self.hidpp is None:
                    if self._connect():
                        attempt = 0
                    else:
                        attempt += 1
                        self._stop.wait(timeout=min(5.0, 1.0 + attempt * 0.5))
                        continue
                # Connected: pump physical events until the link drops.
                try:
                    events = self.phys.read_events(timeout=0.25)
                except OSError:
                    self._disconnect("evdev node vanished")
                    continue
                if events:
                    try:
                        self._route_events(events)
                    except Exception:
                        log.exception("event routing failed (continuing)")
                self._drain_hidpp_events()
                if self._status_dirty:
                    self._status_dirty = False
                    self._refresh_status()
                self._write_status_file()  # heartbeat for the UI
                if not self.hidpp.alive:
                    self._disconnect("HID++ link down")
                    continue
                self._maybe_reload_config()
                if time.monotonic() - self._last_battery_poll >= 60:
                    self._last_battery_poll = time.monotonic()
                    self._refresh_status()
        finally:
            self._shutdown()
        return 0

    def _shutdown(self):
        log.warning("shutting down: releasing physical device and HID++ "
                    "link, then destroying virtual input devices. "
                    "NOTE: stopping mid-session destroys the virtual "
                    "devices gnome-shell holds open and can crash it.")
        self._disconnect("shutdown")
        if self.virtual is not None:
            self.virtual.destroy()
            self.virtual = None

    def stop(self):
        self._stop.set()

    def reload_now(self):
        self.config_mtime = None
        self._maybe_reload_config()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mouse-controld")
    ap.add_argument("--config", default=None,
                    help="config file path (default: the default config's "
                         "config_path pointer, else ~/.config/mouse-control/"
                         "config.json)")
    ap.add_argument("--verbose", action="store_true", help="debug logging")
    ap.add_argument("--probe", action="store_true",
                    help="print a HID++ probe of the mouse and exit")
    args = ap.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s")

    if args.probe:
        path = hidpp_mod.find_mouse_hidraw()
        if not path:
            print("mouse not found", file=sys.stderr)
            return 1
        with hidpp_mod.HidppDevice(path) as dev:
            print(json.dumps(dev.probe(), indent=2, default=str))
        return 0

    # ensure_config(None) seeds the pointer-indirected effective file;
    # an explicit --config seeds just that file.
    cfgmod.ensure_config(args.config)
    daemon = MouseDaemon(args.config)
    _exists, _valid, _error = cfgmod.probe_config_file(daemon.config_path)
    if _exists and not _valid:
        log.warning("config file %s is unreadable (%s); "
                    "starting with shipped defaults", daemon.config_path, _error)

    def _handle(signum, _frame):
        log.info("signal %d received; stopping", signum)
        daemon.stop()

    signal.signal(signal.SIGTERM, _handle)
    signal.signal(signal.SIGINT, _handle)
    return daemon.run()


if __name__ == "__main__":
    sys.exit(main())
