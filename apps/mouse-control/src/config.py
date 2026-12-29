#!/usr/bin/env python3
"""mouse-control configuration: loading, validation and shipped defaults.

The config lives at ~/.config/mouse-control/config.json. The GTK UI writes
it; mouse-controld polls its mtime and applies changes live, so neither
side needs privileges beyond the user's own files.

Shipped defaults:

    dpi 1000; SmartShift on threshold 20 torque 50; HiRes on invert off
    multiplier 0.4; thumbwheel diverted -> volume down/up;
    Forward (CID 0x56) -> KEY_NEXTSONG; Gesture (CID 0xc3) ->
    ChangeHost(previous); SmartShift button (CID 0xc4) -> KEY_PLAYPAUSE.

In hand-written configs, keypress keys may also use friendly names
("Super", "Ctrl", "Alt", "Shift", "Tab", ...); they are canonicalized
to KEY_* names on load. E.g. Gesture -> Super alone:
{"action": "keypress", "keys": ["KEY_LEFTMETA"]}, or Super+Tab:
{"action": "keypress", "keys": ["Super", "KEY_TAB"]}.
"""

import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from inputdev import canonical_key_name  # noqa: E402

APP_NAME = "mouse-control"
CONFIG_DIR = os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
    APP_NAME,
)
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

# Daemon status snapshot (connected/battery/DPI/host), written by
# mouse-controld and read by the UI. Kept deliberately boring: a JSON
# file with a heartbeat timestamp beats a fragile D-Bus server here.
STATE_DIR = os.path.join(
    os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"),
    APP_NAME,
)
STATUS_PATH = os.path.join(STATE_DIR, "status.json")

# Action types understood by actions.py. "none"/missing means: leave the
# control at its factory behavior (not diverted; physical events pass
# through the virtual device unchanged).
ACTION_TYPES = (
    "keypress",
    "mouse_button",
    "scroll",
    "set_dpi",
    "cycle_dpi",
    "toggle_smartshift",
    "toggle_hires",
    "change_host",
    "command",
    "none",
)

BUTTON_CONTROLS = (
    "left",
    "right",
    "middle",
    "back",
    "forward",
    "gesture",
    "smartshift",
)

DEFAULT_CONFIG = {
    "dpi": 1000,
    "dpi_cycle": [400, 800, 1000, 1600, 3200],
    "smartshift": {"on": True, "threshold": 20, "torque": 50},
    "hires_scroll": {"on": True, "invert": False, "multiplier": 0.4},
    "thumbwheel": {
        "divert": True,
        "invert": False,
        "left": {"action": "keypress", "keys": ["KEY_VOLUMEDOWN"]},
        "right": {"action": "keypress", "keys": ["KEY_VOLUMEUP"]},
    },
    "buttons": {
        "forward": {"action": "keypress", "keys": ["KEY_NEXTSONG"]},
        "gesture": {"action": "change_host", "host": "previous"},
        "smartshift": {"action": "keypress", "keys": ["KEY_PLAYPAUSE"]},
    },
}


def default_config():
    """Deep copy of the shipped defaults."""
    return copy.deepcopy(DEFAULT_CONFIG)


def _clamp_int(value, lo, hi, fallback):
    try:
        iv = int(value)
    except (TypeError, ValueError):
        return fallback
    return max(lo, min(hi, iv))


def _clamp_float(value, lo, hi, fallback):
    try:
        fv = float(value)
    except (TypeError, ValueError):
        return fallback
    return max(lo, min(hi, fv))


def _normalize_action(action, fallback=None):
    """Return a sane action dict, or fallback when unusable."""
    if not isinstance(action, dict):
        return fallback
    atype = action.get("action", "none")
    if atype not in ACTION_TYPES or atype == "none":
        return fallback
    out = {"action": atype}
    if atype == "keypress":
        # Canonicalize hand-written names ("Super", "KEY_LEFTMETA",
        # "tab", ...) to KEY_* names the daemon can send; unknown names
        # and duplicates are dropped (order preserved: modifiers first
        # as listed, released in reverse by the executor).
        keys = []
        for raw in action.get("keys") or []:
            name = canonical_key_name(raw)
            if name is not None and name not in keys:
                keys.append(name)
        if not keys:
            return fallback
        out["keys"] = keys
    elif atype == "mouse_button":
        btn = str(action.get("button", "middle"))
        if btn not in ("left", "right", "middle", "back", "forward"):
            btn = "middle"
        out["button"] = btn
    elif atype == "scroll":
        axis = str(action.get("axis", "wheel"))
        if axis not in ("wheel", "hwheel"):
            axis = "wheel"
        out["axis"] = axis
        out["steps"] = _clamp_int(action.get("steps", 1), -10, 10, 1) or 1
    elif atype in ("set_dpi",):
        out["dpi"] = _clamp_int(action.get("dpi", 1000), 50, 10000, 1000)
    elif atype == "change_host":
        host = action.get("host", "previous")
        if host not in ("previous", "next", 0, 1, 2):
            host = "previous"
        out["host"] = host
    elif atype == "command":
        cmd = str(action.get("command", "")).strip()
        if not cmd:
            return fallback
        out["command"] = cmd
    return out


def normalize_config(raw):
    """Merge *raw* (parsed JSON, may be partial/broken) over the defaults,
    clamping every value into its valid range. Never raises."""
    cfg = default_config()
    if not isinstance(raw, dict):
        return cfg

    if "dpi" in raw:
        cfg["dpi"] = _clamp_int(raw.get("dpi"), 50, 10000, cfg["dpi"])

    cycle = raw.get("dpi_cycle")
    if isinstance(cycle, list):
        vals = []
        for v in cycle:
            iv = _clamp_int(v, 50, 10000, None)
            if iv is not None and iv not in vals:
                vals.append(iv)
        if vals:
            cfg["dpi_cycle"] = vals

    ss = raw.get("smartshift")
    if isinstance(ss, dict):
        if isinstance(ss.get("on"), bool):
            cfg["smartshift"]["on"] = ss["on"]
        cfg["smartshift"]["threshold"] = _clamp_int(
            ss.get("threshold"), 0, 255, cfg["smartshift"]["threshold"])
        cfg["smartshift"]["torque"] = _clamp_int(
            ss.get("torque"), 0, 255, cfg["smartshift"]["torque"])

    hs = raw.get("hires_scroll")
    if isinstance(hs, dict):
        if isinstance(hs.get("on"), bool):
            cfg["hires_scroll"]["on"] = hs["on"]
        if isinstance(hs.get("invert"), bool):
            cfg["hires_scroll"]["invert"] = hs["invert"]
        cfg["hires_scroll"]["multiplier"] = _clamp_float(
            hs.get("multiplier"), 0.05, 3.0, cfg["hires_scroll"]["multiplier"])

    tw = raw.get("thumbwheel")
    if isinstance(tw, dict):
        if isinstance(tw.get("divert"), bool):
            cfg["thumbwheel"]["divert"] = tw["divert"]
        if isinstance(tw.get("invert"), bool):
            cfg["thumbwheel"]["invert"] = tw["invert"]
        # Explicit section = authoritative: a missing side means factory
        # default, NOT the shipped default (otherwise removing a binding
        # in the UI would resurrect it on every save).
        for side in ("left", "right"):
            if side in tw:
                act = _normalize_action(tw.get(side))
                if act is None:
                    cfg["thumbwheel"].pop(side, None)
                else:
                    cfg["thumbwheel"][side] = act
            else:
                cfg["thumbwheel"].pop(side, None)

    btns = raw.get("buttons")
    if isinstance(btns, dict):
        # Same rule: buttons present in the file are the complete set.
        # Absence of a control = factory default, never re-seeded.
        cfg["buttons"] = {}
        for name in BUTTON_CONTROLS:
            if name in btns:
                act = _normalize_action(btns[name])
                if act is not None:
                    cfg["buttons"][name] = act

    return cfg


def load_config(path=CONFIG_PATH):
    """Load and normalize the config. Missing/corrupt file -> defaults.

    Returns (config_dict, mtime_or_None).
    """
    try:
        st = os.stat(path)
    except OSError:
        return default_config(), None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return default_config(), st.st_mtime
    return normalize_config(raw), st.st_mtime


def save_config(cfg, path=CONFIG_PATH):
    """Atomically write *cfg* (normalized first) to *path*."""
    cfg = normalize_config(cfg)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)
    return cfg


def ensure_config(path=CONFIG_PATH):
    """Create the config file with shipped defaults if it does not exist."""
    if not os.path.exists(path):
        save_config(default_config(), path)
    return load_config(path)
