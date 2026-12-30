"""Per-key programmer-mode matrices.

Frames are lists of rows of {"red","green","blue"} dicts in memory; stored
layouts (JSON) use [r,g,b] lists per cell and are normalized on load.
"""

import math

from color_utils import _num, _round_half_up
from keyboard_layout import KEYBOARD_EDITOR_KEY_MAP, get_legacy_keyboard_editor_key_map_for_version
from presets import CUSTOM_MODE_LAYOUT_VERSION


def _number_or_zero(value):
    if value is None:
        return 0
    numeric = _num(value)
    if math.isnan(numeric):
        return 0
    return int(numeric) if float(numeric).is_integer() else numeric


def clone_color(color):
    if isinstance(color, (list, tuple)):
        values = list(color) + [0, 0, 0]
        return {"red": _number_or_zero(values[0]), "green": _number_or_zero(values[1]),
                "blue": _number_or_zero(values[2])}
    if isinstance(color, dict):
        return {"red": _number_or_zero(color.get("red")), "green": _number_or_zero(color.get("green")),
                "blue": _number_or_zero(color.get("blue"))}
    return {"red": 0, "green": 0, "blue": 0}


def create_blank_matrix(rows, cols):
    return [[{"red": 0, "green": 0, "blue": 0} for _ in range(cols)] for _ in range(rows)]


def paint_cell(matrix, row, col, color):
    if row < 0 or row >= len(matrix):
        return
    if col < 0 or col >= len(matrix[row]):
        return
    matrix[row][col] = clone_color(color)


def paint_cells(matrix, row, cols, color):
    for col in cols:
        paint_cell(matrix, row, col, color)


def paint_segment(matrix, row, start_col, end_col, color):
    if row < 0 or row >= len(matrix):
        return
    clamped_start = max(0, start_col)
    clamped_end = min(len(matrix[row]) - 1, end_col)
    for col in range(clamped_start, clamped_end + 1):
        matrix[row][col] = clone_color(color)


def paint_key_by_id(matrix, key_id, color, key_map=None):
    if key_map is None:
        key_map = KEYBOARD_EDITOR_KEY_MAP
    key_def = key_map.get(key_id)
    if not key_def:
        return
    for row, col in key_def["cells"]:
        paint_cell(matrix, row, col, color)


def paint_keys_by_id(matrix, key_ids, color, key_map=None):
    for key_id in key_ids:
        paint_key_by_id(matrix, key_id, color, key_map)


def clone_matrix_frame(frame):
    return [[clone_color(color) for color in row] for row in frame]


def build_programmer_mode_matrix(mode_preset, matrix_dimensions=None):
    if (isinstance(matrix_dimensions, (list, tuple)) and len(matrix_dimensions) >= 2):
        rows, cols = int(matrix_dimensions[0]), int(matrix_dimensions[1])
    else:
        rows, cols = 6, 18

    frame = mode_preset.get("frame") if isinstance(mode_preset, dict) else None
    if (isinstance(frame, list) and len(frame) == rows
            and all(isinstance(row, list) and len(row) == cols for row in frame)):
        return clone_matrix_frame(frame)

    matrix = create_blank_matrix(rows, cols)
    colors = mode_preset["colors"]

    paint_key_by_id(matrix, "esc", colors["escape"])
    paint_keys_by_id(matrix, ["f1", "f3", "f4", "f6", "f7", "f8", "f9", "f11", "f12"],
                     colors["functionKeys"])
    paint_keys_by_id(matrix, ["f2", "f10"], colors["functionPrimary"])
    paint_key_by_id(matrix, "f5", colors["functionSecondary"])
    paint_keys_by_id(matrix, ["print-screen", "scroll-lock", "pause"], colors["navigation"])

    paint_keys_by_id(matrix, ["grave", "backspace"], colors["modifiers"])
    paint_keys_by_id(matrix, [f"digit-{n}" for n in range(1, 10)] + ["digit-0"], colors["digits"])
    paint_keys_by_id(matrix, ["minus", "equals"], colors["symbols"])
    paint_keys_by_id(matrix, ["insert", "home", "page-up"], colors["navigation"])

    paint_key_by_id(matrix, "tab", colors["modifiers"])
    paint_keys_by_id(matrix, list("qwertyuiop"), colors["letters"])
    paint_keys_by_id(matrix, ["bracket-left", "bracket-right", "backslash"], colors["symbols"])
    paint_keys_by_id(matrix, ["delete", "end", "page-down"], colors["navigation"])

    paint_key_by_id(matrix, "caps-lock", colors["modifiers"])
    paint_keys_by_id(matrix, list("asdfghjkl"), colors["letters"])
    paint_keys_by_id(matrix, ["semicolon", "quote"], colors["symbols"])
    paint_key_by_id(matrix, "enter", colors["escape"])

    paint_keys_by_id(matrix, ["shift-left", "shift-right"], colors["modifiers"])
    paint_keys_by_id(matrix, list("zxcvbnm"), colors["letters"])
    paint_keys_by_id(matrix, ["comma", "period", "slash"], colors["symbols"])
    paint_key_by_id(matrix, "arrow-up", colors["navigation"])

    paint_key_by_id(matrix, "win", colors["escape"])
    paint_keys_by_id(matrix, ["ctrl-left", "alt-left", "space", "alt-right", "fn", "menu",
                              "ctrl-right"], colors["modifiers"])
    paint_keys_by_id(matrix, ["arrow-left", "arrow-down", "arrow-right"], colors["navigation"])
    return matrix


def create_mode_layout(frame, matrix_dimensions=None, version=CUSTOM_MODE_LAYOUT_VERSION):
    if isinstance(matrix_dimensions, (list, tuple)) and len(matrix_dimensions) >= 2:
        rows, cols = int(matrix_dimensions[0]), int(matrix_dimensions[1])
    else:
        rows, cols = 6, 18
    return {"version": version, "rows": rows, "cols": cols, "frame": clone_matrix_frame(frame)}


def _cell_rgb(color):
    """RGB of a frame cell stored as dict or [r,g,b] list (stored JSON uses lists)."""
    if isinstance(color, (list, tuple)):
        values = list(color) + [0, 0, 0]
        return (_number_or_zero(values[0]), _number_or_zero(values[1]),
                _number_or_zero(values[2]))
    if isinstance(color, dict):
        return (_number_or_zero(color.get("red")), _number_or_zero(color.get("green")),
                _number_or_zero(color.get("blue")))
    return (0, 0, 0)


def read_key_color_from_layout(mode_layout, key_def):
    if not isinstance(mode_layout, dict):
        return {"red": 0, "green": 0, "blue": 0}
    frame = mode_layout.get("frame")
    cells = key_def.get("cells") if isinstance(key_def, dict) else None
    if not frame or not cells:
        return {"red": 0, "green": 0, "blue": 0}
    red = green = blue = samples = 0
    for row, col in cells:
        try:
            color = frame[row][col]
        except (IndexError, TypeError, KeyError):
            continue
        if color is None:
            continue
        cr, cg, cb = _cell_rgb(color)
        red += cr
        green += cg
        blue += cb
        samples += 1
    if samples == 0:
        return {"red": 0, "green": 0, "blue": 0}
    return {"red": _round_half_up(red / samples), "green": _round_half_up(green / samples),
            "blue": _round_half_up(blue / samples)}


def paint_key_cells(mode_layout, key_def, color):
    for row, col in key_def["cells"]:
        paint_cell(mode_layout["frame"], row, col, color)


def migrate_mode_layout_to_current_version(mode_layout):
    if not mode_layout:
        return None
    version = mode_layout.get("version")
    if version is not None and _num(version) >= CUSTOM_MODE_LAYOUT_VERSION:
        return create_mode_layout(
            mode_layout["frame"],
            [mode_layout["rows"], mode_layout["cols"]],
            version,
        )
    legacy_key_map = get_legacy_keyboard_editor_key_map_for_version(
        1 if version is None else version
    )
    frame = create_blank_matrix(mode_layout["rows"], mode_layout["cols"])
    for key_id, current_key_def in KEYBOARD_EDITOR_KEY_MAP.items():
        legacy_key_def = legacy_key_map.get(key_id)
        if not legacy_key_def:
            continue
        color = read_key_color_from_layout(mode_layout, legacy_key_def)
        for row, col in current_key_def["cells"]:
            paint_cell(frame, row, col, color)
    return create_mode_layout(
        frame, [mode_layout["rows"], mode_layout["cols"]], CUSTOM_MODE_LAYOUT_VERSION
    )


def migrate_custom_mode_layouts(mode_layouts):
    changed = False
    next_layouts = {}
    for mode_id, mode_layout in (mode_layouts or {}).items():
        version = mode_layout.get("version") if isinstance(mode_layout, dict) else None
        if version is not None and _num(version) >= CUSTOM_MODE_LAYOUT_VERSION:
            next_layouts[mode_id] = mode_layout
            continue
        next_layouts[mode_id] = migrate_mode_layout_to_current_version(mode_layout)
        changed = True
    return {"layouts": next_layouts, "changed": changed}
