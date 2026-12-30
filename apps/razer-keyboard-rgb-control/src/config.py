#!/usr/bin/env python3
"""razer-keyboard-rgb-control configuration: JSON storage.

The config lives at ~/.config/razer-keyboard-rgb-control/config.json:

    {"selection": {...}, "customModeLayouts": {...}}

The GUI writes it (atomically); the daemon watches it and applies changes
live -- neither side needs privileges beyond the user's own files, the
same split as mouse-control. On first creation the config is seeded with
shipped defaults; an existing config is never overwritten.

Custom config file (Preferences-style Data setting, like mouse-control):
the default file may carry a `config_path` pointer key naming another JSON
file that then holds *all* settings (handy for backups; after a reinstall,
set the same path again to restore). While a pointer is set the custom
file is authoritative (the default file keeps its last built-in settings
snapshot next to the pointer, used only as the blocked-mode fallback);
the pointer itself is never stored inside the custom file and is stripped
from loaded settings. Selecting a folder means
`razer-keyboard-rgb-control.json` inside it.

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

# File name used when the configured path is a folder (mouse-control uses
# "mouse-control.json" the same way). Keep in sync with the UI copy.
FOLDER_CONFIG_FILENAME = "razer-keyboard-rgb-control.json"

# Key in the *default* file that points at the custom config file. Never
# present in the active (normalized) settings.
POINTER_KEY = "config_path"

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


def resolve_config_path(path):
    """Resolve a user-supplied path to the config *file* it denotes.

    "" stays ""; a folder (existing directory, or carrying a trailing
    slash) gains FOLDER_CONFIG_FILENAME; anything else is the file path.
    `~` is expanded and the result made absolute (UI and daemon run with
    different cwds, so a stored relative pointer would break)."""
    if not path or not str(path).strip():
        return ""
    raw = str(path).strip()
    is_folder = raw.endswith("/") or raw.endswith(os.sep) or raw == "~"
    expanded = os.path.expanduser(raw)
    resolved = os.path.abspath(expanded)
    if is_folder or os.path.isdir(resolved):
        return os.path.join(resolved, FOLDER_CONFIG_FILENAME)
    return resolved


def _read_raw_json(path):
    """Parsed JSON at *path*, or None when missing/unreadable/non-JSON."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def read_pointer(default_path=None):
    """Custom config path recorded in the default file ("" = built-in).

    Mirrors mouse-control's bootstrap `config_path` pointer: the pointer
    lives outside the data file itself, so it can be re-set after a
    reinstall to restore an existing backup file. A pointer resolving to
    the default file itself counts as built-in."""
    if default_path is None:
        default_path = CONFIG_PATH
    raw = _read_raw_json(default_path)
    if not isinstance(raw, dict):
        return ""
    value = raw.get(POINTER_KEY)
    if not isinstance(value, str) or not value.strip():
        return ""
    resolved = resolve_config_path(value)
    if resolved == os.path.abspath(default_path):
        return ""
    return resolved


def effective_config_path(default_path=None, override=None):
    """The file actually holding settings: explicit override (daemon
    --config) wins, then the default file's pointer, then the default."""
    if default_path is None:
        default_path = CONFIG_PATH
    if override:
        return resolve_config_path(override) or os.path.abspath(override)
    pointer = read_pointer(default_path)
    return pointer or default_path


def write_pointer(resolved_path, default_path=None):
    """Atomically record (or, with "", clear) the pointer in the default
    file, preserving any other keys already there."""
    if default_path is None:
        default_path = CONFIG_PATH
    raw = _read_raw_json(default_path)
    data = dict(raw) if isinstance(raw, dict) else {}
    if resolved_path:
        data[POINTER_KEY] = resolved_path
    else:
        data.pop(POINTER_KEY, None)
    _atomic_write_json(default_path, data)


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
    """Create the config file(s) with shipped defaults if absent.

    No-arg form (install.sh): make sure the *default* file exists (never
    overwriting an existing pointer stub), then make sure the effective
    file exists — seeding a pointed-at but missing custom file from the
    default file's settings when it still has some, else shipped defaults.
    Returns ((config, mtime) for the effective file). An explicit *path*
    keeps the old behavior: create just that file if absent."""
    if path is not None:
        if not os.path.exists(path):
            save_config(default_config(), path)
        return load_config(path)
    if not os.path.exists(CONFIG_PATH):
        save_config(default_config(), CONFIG_PATH)
    effective = effective_config_path(CONFIG_PATH)
    if effective != CONFIG_PATH and not os.path.exists(effective):
        raw = _read_raw_json(CONFIG_PATH)
        seed = normalize_config(raw) if isinstance(raw, dict) else default_config()
        save_config(seed, effective)
    return load_config(effective)
