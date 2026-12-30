"""Saved selection state and custom mode layouts.

Normalization always emits every key. ``selectedBrightnessPercent`` (the
slider value; authoritative when present) and ``customColor`` (full RGB from
the color picker) are derived during normalization when absent: a missing
percent is parsed from ``selectedBrightnessId`` and a missing custom color
is derived from ``customHue``.
"""

import copy
import math
import re

from color_utils import _num, _round_half_up, hsv_to_rgb
from presets import DEFAULT_CUSTOM_HUE

DEFAULT_SELECTION_STATE = {
    "selectedColorId": "green",
    "selectedEffectId": None,
    "selectedModeId": None,
    "selectedBrightnessId": "brightness-100",
    "selectedBrightnessPercent": 100,
    "customHue": DEFAULT_CUSTOM_HUE,
    "customColor": {"red": 0, "green": 255, "blue": 0},
}

_BRIGHTNESS_ID_RE = re.compile(r"^brightness-(\d+)$")


def clamp_byte(value):
    numeric = _num(value)
    if math.isnan(numeric):
        return 0
    return max(0, min(255, _round_half_up(numeric)))


def clamp_brightness(value):
    numeric = _num(value)
    if math.isnan(numeric):
        return 0.0
    return max(0.0, min(100.0, numeric))


def clamp_percent(value, fallback=0):
    numeric = _num(value)
    if math.isnan(numeric):
        return fallback
    return max(0, min(100, _round_half_up(numeric)))


def _clamp_unit(value):
    # NaN falls back to the default hue.
    numeric = _num(value)
    if math.isnan(numeric):
        return DEFAULT_SELECTION_STATE["customHue"]
    return max(0.0, min(1.0, numeric))


def _is_integer_number(value):
    return math.isfinite(value) and float(value).is_integer()


def normalize_matrix_dimensions(value):
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        return None
    rows = _num(value[0])
    cols = _num(value[1])
    if not _is_integer_number(rows) or not _is_integer_number(cols):
        return None
    rows, cols = int(rows), int(cols)
    if rows <= 0 or cols <= 0:
        return None
    return [rows, cols]


def normalize_matrix_color(color):
    if isinstance(color, (list, tuple)) and len(color) >= 3:
        return [clamp_byte(c) for c in color[:3]]
    if isinstance(color, dict):
        return [clamp_byte(color.get("red")), clamp_byte(color.get("green")),
                clamp_byte(color.get("blue"))]
    return [0, 0, 0]


def normalize_custom_color(value):
    """{red,green,blue} ints from a dict/list color, or None if unusable."""
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        return {"red": clamp_byte(value[0]), "green": clamp_byte(value[1]),
                "blue": clamp_byte(value[2])}
    if isinstance(value, dict) and any(k in value for k in ("red", "green", "blue")):
        return {"red": clamp_byte(value.get("red")), "green": clamp_byte(value.get("green")),
                "blue": clamp_byte(value.get("blue"))}
    return None


def _brightness_percent_from_id(brightness_id):
    if not isinstance(brightness_id, str):
        return None
    match = _BRIGHTNESS_ID_RE.match(brightness_id)
    if not match:
        return None
    return max(0, min(100, int(match.group(1))))


def normalize_selection_state(value):
    if not isinstance(value, dict):
        value = {}

    def _str_or(key, fallback):
        raw = value.get(key)
        return raw if isinstance(raw, str) and raw else fallback

    selected_color_id = _str_or("selectedColorId", DEFAULT_SELECTION_STATE["selectedColorId"])
    selected_effect_id = _str_or("selectedEffectId", None)
    selected_mode_id = _str_or("selectedModeId", None)
    # None (JSON null) also falls back, mirroring `value?.customHue ?? default`.
    raw_hue = value.get("customHue")
    if raw_hue is None:
        raw_hue = DEFAULT_SELECTION_STATE["customHue"]
    custom_hue = _clamp_unit(raw_hue)

    raw_percent = value.get("selectedBrightnessPercent")
    percent = None
    if raw_percent is not None and not (
        isinstance(raw_percent, str) and raw_percent.strip() == ""
    ):
        numeric = _num(raw_percent)
        if not math.isnan(numeric):
            percent = clamp_percent(raw_percent, 100)
    brightness_id = _str_or(
        "selectedBrightnessId", DEFAULT_SELECTION_STATE["selectedBrightnessId"]
    )
    if percent is None:
        percent = _brightness_percent_from_id(brightness_id)
    if percent is None:
        percent = 100
    elif raw_percent is not None and not (
        isinstance(raw_percent, str) and raw_percent.strip() == ""
    ) and not math.isnan(_num(raw_percent)):
        # The percent field is authoritative; keep the id in sync with it.
        brightness_id = f"brightness-{percent}"

    custom_color = normalize_custom_color(value.get("customColor"))
    if custom_color is None:
        custom_color = hsv_to_rgb(custom_hue)

    return {
        "selectedColorId": selected_color_id,
        "selectedEffectId": selected_effect_id,
        "selectedModeId": selected_mode_id,
        "selectedBrightnessId": brightness_id,
        "selectedBrightnessPercent": percent,
        "customHue": custom_hue,
        "customColor": custom_color,
    }


def normalize_stored_mode_layout(mode_layout, fallback_rows=6, fallback_cols=18):
    if not isinstance(mode_layout, dict):
        mode_layout = {}
    rows = _num(mode_layout.get("rows"))
    cols = _num(mode_layout.get("cols"))
    raw_version = mode_layout.get("version")
    version = _num(1 if raw_version is None else raw_version)
    normalized_rows = int(rows) if _is_integer_number(rows) and rows > 0 else fallback_rows
    normalized_cols = int(cols) if _is_integer_number(cols) and cols > 0 else fallback_cols
    frame_source = mode_layout.get("frame")
    frame = []
    for row_index in range(normalized_rows):
        source_row = frame_source[row_index] if (
            isinstance(frame_source, list) and row_index < len(frame_source)
            and isinstance(frame_source[row_index], list)
        ) else []
        row = []
        for col_index in range(normalized_cols):
            cell = source_row[col_index] if col_index < len(source_row) else None
            row.append(normalize_matrix_color(cell))
        frame.append(row)
    return {
        "version": int(version) if _is_integer_number(version) and version > 0 else 1,
        "rows": normalized_rows,
        "cols": normalized_cols,
        "frame": frame,
    }


def default_selection_state():
    return copy.deepcopy(DEFAULT_SELECTION_STATE)
