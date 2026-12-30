#!/usr/bin/env python3
"""razer-keyboard-rgb-control configuration: JSON storage.

The config lives at ~/.config/razer-keyboard-rgb-control/config.json:

    {"selection": {...}, "customModeLayouts": {...}}

The GUI writes it (atomically); the daemon watches it and applies changes
live -- neither side needs privileges beyond the user's own files, the
same split as mouse-control. On first creation the config is seeded with
shipped defaults; an existing config is never overwritten.

The daemon's status snapshot lives at
~/.local/state/razer-keyboard-rgb-control/status.json.
"""

import copy
import json
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from matrix_layout import migrate_custom_mode_layouts  # noqa: E402
from selection_state import (  # noqa: E402
    DEFAULT_SELECTION_STATE,
    normalize_selection_state,
    normalize_stored_mode_layout,
)

log = logging.getLogger("razer-keyboard-rgb-control.config")

APP_NAME = "razer-keyboard-rgb-control"
CONFIG_DIR = os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
    APP_NAME,
)
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

STATE_DIR = os.path.join(
    os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"),
    APP_NAME,
)
STATUS_PATH = os.path.join(STATE_DIR, "status.json")


def default_config():
    return {
        "selection": copy.deepcopy(DEFAULT_SELECTION_STATE),
        "customModeLayouts": {},
    }


def _normalize_layouts(raw_layouts):
    if not isinstance(raw_layouts, dict):
        return {}
    normalized = {
        mode_id: normalize_stored_mode_layout(layout)
        for mode_id, layout in raw_layouts.items()
    }
    migrated = migrate_custom_mode_layouts(normalized)
    return {
        mode_id: layout
        for mode_id, layout in migrated["layouts"].items()
        if layout is not None
    }


def normalize_config(raw):
    """Merge *raw* (parsed JSON, may be partial/broken) into a sane config."""
    if not isinstance(raw, dict):
        return default_config()
    selection_raw = raw.get("selection")
    if not isinstance(selection_raw, dict):
        # Tolerate a flat file carrying the selection keys at top level.
        selection_raw = raw if any(
            key.startswith("selected") or key == "customHue" for key in raw
        ) else {}
    layouts_raw = raw.get("customModeLayouts")
    return {
        "selection": normalize_selection_state(selection_raw),
        "customModeLayouts": _normalize_layouts(layouts_raw),
    }


def _atomic_write_json(path, data):
    dirname = os.path.dirname(path)
    if dirname:
        os.makedirs(dirname, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def read_config_file(path=CONFIG_PATH):
    """Parse + normalize *path*. Raises ValueError/OSError when unusable
    (the daemon uses this to keep its last-good config on a bad rewrite)."""
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    if not isinstance(raw, dict):
        raise ValueError("expected a JSON object")
    return normalize_config(raw)


def load_config(path=CONFIG_PATH):
    """Load and normalize. Missing/corrupt file -> defaults.

    Returns (config_dict, mtime_or_None)."""
    try:
        mtime = os.stat(path).st_mtime
    except OSError:
        return default_config(), None
    try:
        return read_config_file(path), mtime
    except (OSError, ValueError):
        return default_config(), mtime


def save_config(cfg, path=CONFIG_PATH):
    """Atomically write *cfg* (normalized first) to *path*."""
    cfg = normalize_config(cfg)
    _atomic_write_json(path, cfg)
    return cfg


def probe_config_file(path):
    """(exists, valid, error) for *path* without modifying it."""
    if not path or not os.path.exists(path):
        return False, False, ""
    if os.path.isdir(path):
        return True, False, "path is a folder"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError) as exc:
        return True, False, str(exc)
    if not isinstance(raw, dict):
        return True, False, "expected a JSON object"
    return True, True, ""


# -- status snapshot --------------------------------------------------------


def save_status(payload, path=STATUS_PATH):
    _atomic_write_json(path, payload)


def load_status(path=STATUS_PATH):
    """Parsed status snapshot dict, or None when missing/unreadable."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


# -- seeding ------------------------------------------------------------------


def ensure_config(path=None):
    """Create the config file with shipped defaults if absent.

    Returns (config, mtime). An existing file is returned as-is and never
    overwritten."""
    target = path or CONFIG_PATH
    if not os.path.exists(target):
        save_config(default_config(), target)
    return load_config(target)
