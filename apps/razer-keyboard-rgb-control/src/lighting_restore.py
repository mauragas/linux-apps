"""Resolve a saved selection state into concrete lighting, plus the shared
apply dispatch the daemon uses."""

import math
import re

from color_utils import _num, build_custom_color_preset, rgb_to_hex
from matrix_layout import build_programmer_mode_matrix
from presets import COLOR_PRESET_MAP, DEFAULT_CUSTOM_HUE, PROGRAMMER_MODE_PRESETS
from selection_state import normalize_custom_color

DEFAULT_MATRIX_DIMENSIONS = [6, 18]
_FALLBACK_COLOR_ID = "green"
_BRIGHTNESS_ID_RE = re.compile(r"^brightness-(\d+)$")

# OpenRazer wave directions (shared.js WAVE_LEFT / WAVE_RIGHT).
WAVE_RIGHT = 0x01
WAVE_LEFT = 0x02


def _normalize_matrix_dimensions(value):
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        rows = _num(value[0])
        cols = _num(value[1])
        if math.isfinite(rows) and math.isfinite(cols) \
                and float(rows).is_integer() and float(cols).is_integer() \
                and rows > 0 and cols > 0:
            return [int(rows), int(cols)]
    return list(DEFAULT_MATRIX_DIMENSIONS)


def _layout_matches_dimensions(layout, dimensions):
    if not isinstance(layout, dict):
        return True
    rows, cols = layout.get("rows"), layout.get("cols")
    if not isinstance(rows, int) or isinstance(rows, bool) \
            or not isinstance(cols, int) or isinstance(cols, bool):
        # Accept integral floats/strings as dimensions too.
        try:
            rows_f, cols_f = _num(rows), _num(cols)
        except Exception:
            return True
        if not (math.isfinite(rows_f) and float(rows_f).is_integer()
                and math.isfinite(cols_f) and float(cols_f).is_integer()):
            return True
        return int(rows_f) == dimensions[0] and int(cols_f) == dimensions[1]
    return layout["rows"] == dimensions[0] and layout["cols"] == dimensions[1]


def resolve_selection_color(selection_state):
    state = selection_state or {}
    if state.get("selectedColorId") == "custom":
        custom = normalize_custom_color(state.get("customColor"))
        if custom is not None:
            return {
                "id": "custom",
                "label": "Custom",
                "red": custom["red"],
                "green": custom["green"],
                "blue": custom["blue"],
                "hex": rgb_to_hex(custom["red"], custom["green"], custom["blue"]),
            }
        return build_custom_color_preset(state.get("customHue"))
    preset = COLOR_PRESET_MAP.get(state.get("selectedColorId"))
    if preset is not None:
        return preset
    fallback = COLOR_PRESET_MAP.get(_FALLBACK_COLOR_ID)
    if fallback is not None:
        return fallback
    return build_custom_color_preset(DEFAULT_CUSTOM_HUE)


def resolve_mode_layout_frame(mode_id, custom_mode_layouts=None, matrix_dimensions=None):
    if not mode_id:
        return None
    dimensions = _normalize_matrix_dimensions(
        DEFAULT_MATRIX_DIMENSIONS if matrix_dimensions is None else matrix_dimensions
    )
    stored = (custom_mode_layouts or {}).get(mode_id)
    if isinstance(stored, dict) and stored.get("frame") \
            and _layout_matches_dimensions(stored, dimensions):
        return stored["frame"]
    for preset in PROGRAMMER_MODE_PRESETS:
        if preset["id"] == mode_id:
            return build_programmer_mode_matrix(preset, dimensions)
    return None


def get_brightness_percent(selection_state):
    state = selection_state or {}
    raw = state.get("selectedBrightnessPercent")
    if raw is not None and not isinstance(raw, bool):
        numeric = _num(raw)
        if not math.isnan(numeric):
            clamped = max(0.0, min(100.0, numeric))
            return int(clamped) if float(clamped).is_integer() else clamped
    match = _BRIGHTNESS_ID_RE.match(state.get("selectedBrightnessId") or "")
    if not match:
        return None
    return max(0, min(100, int(match.group(1))))


def apply_selection_state(client, keyboard, selection_state, custom_mode_layouts=None):
    """Apply the full saved state to *keyboard* through *client*.

    *client* needs apply_none/apply_spectrum/apply_static/apply_wave/
    apply_breath_single/apply_custom_matrix/set_brightness (see openrazer.py).
    """
    state = selection_state or {}
    dimensions = keyboard.get("matrixDimensions") if isinstance(keyboard, dict) else None
    mode_frame = resolve_mode_layout_frame(
        state.get("selectedModeId"), custom_mode_layouts or {}, dimensions
    )
    if mode_frame is not None:
        client.apply_custom_matrix(keyboard, mode_frame)
    else:
        color = resolve_selection_color(state)
        effect = state.get("selectedEffectId")
        if effect == "spectrum":
            client.apply_spectrum(keyboard)
        elif effect == "wave-left":
            client.apply_wave(keyboard, WAVE_LEFT)
        elif effect == "wave-right":
            client.apply_wave(keyboard, WAVE_RIGHT)
        elif effect == "breathe":
            client.apply_breath_single(keyboard, color["red"], color["green"], color["blue"])
        elif effect == "off":
            client.apply_none(keyboard)
        else:
            client.apply_static(keyboard, color["red"], color["green"], color["blue"])
    brightness = get_brightness_percent(state)
    if brightness is not None:
        client.set_brightness(keyboard, brightness)
