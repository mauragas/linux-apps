"""Color helpers."""

import math

from keyboard_layout import KEYBOARD_EDITOR_ROW_HEIGHT_PX, KEYBOARD_EDITOR_UNIT_PX
from presets import DEFAULT_CUSTOM_HUE


def _num(value):
    """Loose numeric coercion: bools 0/1, numeric strings parse, None -> 0, else NaN."""
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if value is None:
        return 0.0
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return 0.0
        try:
            return float(text)
        except ValueError:
            return float("nan")
    return float("nan")


def _round_half_up(value):
    return math.floor(value + 0.5)


def _color_parts(color):
    if isinstance(color, (list, tuple)):
        values = list(color) + [0, 0, 0]
        return values[0], values[1], values[2]
    if isinstance(color, dict):
        return color.get("red", 0), color.get("green", 0), color.get("blue", 0)
    return 0, 0, 0


def _px_number(value):
    number = _num(value)
    if math.isnan(number):
        return 0
    return int(number) if float(number).is_integer() else number


def clamp_unit(value):
    numeric = _num(value)
    if math.isnan(numeric):
        return DEFAULT_CUSTOM_HUE
    return max(0.0, min(1.0, numeric))


def hsv_to_rgb(hue, saturation=1, value=1):
    normalized_hue = clamp_unit(hue)
    chroma = value * saturation
    scaled_hue = normalized_hue * 6
    x = chroma * (1 - abs((scaled_hue % 2) - 1))

    red = green = blue = 0.0
    if scaled_hue < 1:
        red, green = chroma, x
    elif scaled_hue < 2:
        red, green = x, chroma
    elif scaled_hue < 3:
        green, blue = chroma, x
    elif scaled_hue < 4:
        green, blue = x, chroma
    elif scaled_hue < 5:
        red, blue = chroma, x
    else:
        red, blue = x, chroma

    match = value - chroma
    return {
        "red": _round_half_up((red + match) * 255),
        "green": _round_half_up((green + match) * 255),
        "blue": _round_half_up((blue + match) * 255),
    }


def rgb_to_hex(red, green, blue):
    parts = []
    for value in (red, green, blue):
        number = _num(value)
        parts.append("00" if math.isnan(number) else format(int(number), "02X"))
    return "#" + "".join(parts)


def css_rgb(red, green, blue):
    return f"rgb({red}, {green}, {blue})"


def get_readable_text_color(color):
    red, green, blue = _color_parts(color)
    luminance = (0.299 * _num(red) + 0.587 * _num(green) + 0.114 * _num(blue)) / 255
    return "rgba(18, 18, 24, 0.98)" if luminance >= 0.7 else "rgba(255, 255, 255, 0.98)"


def build_color_chip_style(color, is_active):
    red, green, blue = _color_parts(color)
    border_color = "rgba(255, 255, 255, 0.98)" if is_active else "rgba(255, 255, 255, 0.18)"
    ring = "box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.16);" if is_active else ""
    return " ".join([
        f"background-color: {css_rgb(red, green, blue)};",
        f"border: 2px solid {border_color};",
        f"color: {get_readable_text_color(color)};",
        ring,
    ])


def build_keyboard_editor_key_style(color, is_selected, width_px=KEYBOARD_EDITOR_UNIT_PX):
    key_width = _num(width_px) or KEYBOARD_EDITOR_UNIT_PX
    key_width = max(KEYBOARD_EDITOR_UNIT_PX, key_width)
    border_color = "rgba(255, 255, 255, 0.96)" if is_selected else "rgba(255, 255, 255, 0.14)"
    shadow = "box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.16);" if is_selected else ""
    red, green, blue = _color_parts(color)
    return " ".join([
        f"width: {_px_number(key_width)}px;",
        f"min-width: {_px_number(key_width)}px;",
        f"max-width: {_px_number(key_width)}px;",
        f"height: {KEYBOARD_EDITOR_ROW_HEIGHT_PX}px;",
        f"min-height: {KEYBOARD_EDITOR_ROW_HEIGHT_PX}px;",
        f"max-height: {KEYBOARD_EDITOR_ROW_HEIGHT_PX}px;",
        "padding: 4px 5px;",
        "border-radius: 8px;",
        f"background-color: {css_rgb(red, green, blue)};",
        f"border: 2px solid {border_color};",
        f"color: {get_readable_text_color(color)};",
        shadow,
    ])


def build_custom_color_preset(hue):
    rgb = hsv_to_rgb(hue)
    return {
        "id": "custom",
        "label": "Custom",
        "red": rgb["red"],
        "green": rgb["green"],
        "blue": rgb["blue"],
        "hex": rgb_to_hex(rgb["red"], rgb["green"], rgb["blue"]),
    }
