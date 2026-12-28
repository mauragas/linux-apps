#!/usr/bin/env python3
"""Remap-action execution.

An "action" is the dict from config.json, e.g.
{"action": "keypress", "keys": ["KEY_VOLUMEDOWN"]}. Buttons call
press()/release(); momentary sources (thumbwheel detents) call
trigger() = press+release. Everything is best-effort: failures are
logged and swallowed so a broken binding or a dropped Bluetooth link
can never take the daemon (and with it the session's virtual input
devices) down.
"""

import logging
import subprocess

from inputdev import (
    BUTTON_CODES,
    EV_KEY,
    EV_REL,
    KEY_CODES,
    REL_HWHEEL,
    REL_WHEEL,
)

log = logging.getLogger("mouse-control.actions")


class ActionExecutor:
    def __init__(self, virtual, hidpp, config):
        self.virtual = virtual      # VirtualInput
        self.hidpp = hidpp          # HidppDevice or None
        self.config = config        # current normalized config dict
        self.current_dpi = None
        self.smartshift_on = None
        self.hires_on = None
        self.on_state_change = None  # callable(), for status refresh

    def set_config(self, config):
        self.config = config

    # -- low-level emitters --------------------------------------------

    def _key(self, name, value):
        code = KEY_CODES.get(name)
        if code is None:
            log.warning("unknown key name %r; ignoring", name)
            return
        self.virtual.send([(EV_KEY, code, value)])

    def _keys(self, names, value):
        for name in names:
            self._key(name, value)

    # -- public API ------------------------------------------------------

    def press(self, action):
        if not action:
            return
        try:
            self._press(action)
        except Exception:
            log.exception("action press failed: %r", action)
        self._notify()

    def release(self, action):
        if not action:
            return
        try:
            self._release(action)
        except Exception:
            log.exception("action release failed: %r", action)

    def trigger(self, action):
        """Momentary fire (thumbwheel detent): press then release."""
        self.press(action)
        self.release(action)

    def _notify(self):
        if self.on_state_change is not None:
            try:
                self.on_state_change()
            except Exception:
                log.exception("state-change callback failed")

    # -- dispatch ----------------------------------------------------------

    def _press(self, action):
        atype = action.get("action", "none")
        if atype == "keypress":
            self._keys(action.get("keys", []), 1)
        elif atype == "mouse_button":
            code = BUTTON_CODES.get(action.get("button", "middle"))
            if code is not None:
                self.virtual.send([(EV_KEY, code, 1)])
        elif atype == "scroll":
            axis = REL_HWHEEL if action.get("axis") == "hwheel" else REL_WHEEL
            steps = int(action.get("steps", 1))
            if steps:
                self.virtual.send([(EV_REL, axis, steps)])
        elif atype == "set_dpi":
            self._set_dpi(int(action.get("dpi", 1000)))
        elif atype == "cycle_dpi":
            self._cycle_dpi()
        elif atype == "toggle_smartshift":
            self._toggle_smartshift()
        elif atype == "toggle_hires":
            self._toggle_hires()
        elif atype == "change_host":
            self._change_host(action.get("host", "previous"))
        elif atype == "command":
            cmd = action.get("command", "")
            if cmd:
                # Deliberate shell=True: "command" actions are shell
                # strings the user wrote into their own config.json
                # (e.g. "pactl set-sink-volume @DEFAULT_SINK@ +1%") --
                # running them is the feature.
                # Trust boundary: config.json is trusted input owned by
                # this user; anyone who can write it can run code as
                # this user anyway. Never load it from untrusted sources.
                log.info("running command: %s", cmd)
                subprocess.Popen(cmd, shell=True,
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL,
                                 start_new_session=True)
        # "none" and unknown types: intentionally nothing

    def _release(self, action):
        atype = action.get("action", "none")
        if atype == "keypress":
            # Release in reverse order (modifier-first presses).
            self._keys(list(reversed(action.get("keys", []))), 0)
        elif atype == "mouse_button":
            code = BUTTON_CODES.get(action.get("button", "middle"))
            if code is not None:
                self.virtual.send([(EV_KEY, code, 0)])

    # -- HID++ backed actions ----------------------------------------------

    def _set_dpi(self, dpi):
        if self.hidpp is None:
            return
        self.hidpp.dpi_set(dpi)
        self.current_dpi = dpi
        log.info("DPI set to %d", dpi)

    def _cycle_dpi(self):
        cycle = self.config.get("dpi_cycle") or [1000]
        cur = self.current_dpi
        if cur is None:
            cur = self.config.get("dpi", 1000)
        nxt = cycle[0]
        for val in cycle:
            if val > cur:
                nxt = val
                break
        self._set_dpi(nxt)

    def _toggle_smartshift(self):
        if self.hidpp is None:
            return
        cur = self.smartshift_on
        if cur is None:
            cur = bool(self.hidpp.smartshift_get()["active"])
        new = not cur
        self.hidpp.smartshift_set(active=new)
        self.smartshift_on = new
        log.info("SmartShift %s", "on" if new else "off")

    def _toggle_hires(self):
        if self.hidpp is None:
            return
        cur = self.hires_on
        if cur is None:
            cur = bool(self.hidpp.hires_get_mode() & 0x02)
        new = not cur
        self.hidpp.hires_set(on=new)
        self.hires_on = new
        log.info("HiRes wheel %s", "on" if new else "off")

    def _change_host(self, host):
        if self.hidpp is None:
            return
        info = self.hidpp.host_info()
        count = info["count"] or 3
        current = info["current"]
        if current is None:
            current = 0
        if host == "previous":
            target = (current - 1) % count
        elif host == "next":
            target = (current + 1) % count
        else:
            target = int(host) % count
        log.info("changing host %d -> %d", current, target)
        self.hidpp.host_set(target)
        # The link drops as the device switches; state refresh happens
        # on reconnect in the daemon.
