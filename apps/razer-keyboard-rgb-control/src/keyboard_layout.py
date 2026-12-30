"""Keyboard editor layout for the BlackWidow V3 Tenkeyless.

Key definitions map editor keys onto the OpenRazer 6x18 LED matrix. The v4
rows are authoritative; v2/v3 rows exist only so saved layouts from those
versions can be upgraded (see matrix_layout.migrate_mode_layout_to_current_version).
"""

KEYBOARD_EDITOR_UNIT_PX = 30
KEYBOARD_EDITOR_KEY_GAP_PX = 4
KEYBOARD_EDITOR_ROW_HEIGHT_PX = 30
KEYBOARD_EDITOR_ROW_GAP_PX = 6
_KEYBOARD_EDITOR_PITCH_PX = KEYBOARD_EDITOR_UNIT_PX + KEYBOARD_EDITOR_KEY_GAP_PX

KEYBOARD_NAV_CLUSTER_GAP = 0.5

LEGACY_V2_TOP_ROW_FUNCTION_KEY_COLUMNS = {'f1': 1, 'f2': 2, 'f3': 3, 'f4': 4, 'f5': 6, 'f6': 7, 'f7': 8, 'f8': 9, 'f9': 11, 'f10': 12, 'f11': 13, 'f12': 14}
LEGACY_V3_TOP_ROW_FUNCTION_KEY_COLUMNS = {'f1': 3, 'f2': 4, 'f3': 5, 'f4': 6, 'f5': 7, 'f6': 8, 'f7': 9, 'f8': 10, 'f9': 11, 'f10': 12, 'f11': 13, 'f12': 14}
ACTUAL_TOP_ROW_FUNCTION_KEY_COLUMNS = {'f1': 3, 'f2': 4, 'f3': 5, 'f4': 6, 'f5': 7, 'f6': 8, 'f7': 9, 'f8': 10, 'f9': 11, 'f10': 12, 'f11': 13, 'f12': 14}


def _key(key_id, label, cells, width=1):
    return {"id": key_id, "label": label, "cells": list(cells), "width": width}


def _spacer(width=0.6):
    return {"id": None, "spacer": True, "width": width}


def _build_legacy_keyboard_editor_rows(columns):
    return [
        [
            _key('esc', 'Esc', [(0, 0)], 1),
            _spacer(0.75),
            _key('f1', 'F1', [(0, columns["f1"])]),
            _key('f2', 'F2', [(0, columns["f2"])]),
            _key('f3', 'F3', [(0, columns["f3"])]),
            _key('f4', 'F4', [(0, columns["f4"])]),
            _spacer(0.5),
            _key('f5', 'F5', [(0, columns["f5"])]),
            _key('f6', 'F6', [(0, columns["f6"])]),
            _key('f7', 'F7', [(0, columns["f7"])]),
            _key('f8', 'F8', [(0, columns["f8"])]),
            _spacer(0.5),
            _key('f9', 'F9', [(0, columns["f9"])]),
            _key('f10', 'F10', [(0, columns["f10"])]),
            _key('f11', 'F11', [(0, columns["f11"])]),
            _key('f12', 'F12', [(0, columns["f12"])]),
            _spacer(0.75),
            _key('print-screen', 'prt sc', [(0, 15)]),
            _key('scroll-lock', 'scr lk', [(0, 16)]),
            _key('pause', 'pause', [(0, 17)]),
        ],
        [
            _key('grave', '`', [(1, 0)]),
            _key('digit-1', '1', [(1, 1)]),
            _key('digit-2', '2', [(1, 2)]),
            _key('digit-3', '3', [(1, 3)]),
            _key('digit-4', '4', [(1, 4)]),
            _key('digit-5', '5', [(1, 5)]),
            _key('digit-6', '6', [(1, 6)]),
            _key('digit-7', '7', [(1, 7)]),
            _key('digit-8', '8', [(1, 8)]),
            _key('digit-9', '9', [(1, 9)]),
            _key('digit-0', '0', [(1, 10)]),
            _key('minus', '-', [(1, 11)]),
            _key('equals', '=', [(1, 12)]),
            _key('backspace', 'Backspace', [(1, 13), (1, 14)], 2),
            _spacer(KEYBOARD_NAV_CLUSTER_GAP),
            _key('insert', 'Ins', [(1, 15)]),
            _key('home', 'Home', [(1, 16)]),
            _key('page-up', 'PgUp', [(1, 17)]),
        ],
        [
            _key('tab', 'Tab', [(2, 0), (2, 1)], 1.5),
            _key('q', 'Q', [(2, 2)]),
            _key('w', 'W', [(2, 3)]),
            _key('e', 'E', [(2, 4)]),
            _key('r', 'R', [(2, 5)]),
            _key('t', 'T', [(2, 6)]),
            _key('y', 'Y', [(2, 7)]),
            _key('u', 'U', [(2, 8)]),
            _key('i', 'I', [(2, 9)]),
            _key('o', 'O', [(2, 10)]),
            _key('p', 'P', [(2, 11)]),
            _key('bracket-left', '[', [(2, 12)]),
            _key('bracket-right', ']', [(2, 13)]),
            _key('backslash', '\\', [(2, 14)], 1.5),
            _spacer(KEYBOARD_NAV_CLUSTER_GAP),
            _key('delete', 'Del', [(2, 15)]),
            _key('end', 'End', [(2, 16)]),
            _key('page-down', 'PgDn', [(2, 17)]),
        ],
        [
            _key('caps-lock', 'Caps', [(3, 0), (3, 1)], 1.75),
            _key('a', 'A', [(3, 2)]),
            _key('s', 'S', [(3, 3)]),
            _key('d', 'D', [(3, 4)]),
            _key('f', 'F', [(3, 5)]),
            _key('g', 'G', [(3, 6)]),
            _key('h', 'H', [(3, 7)]),
            _key('j', 'J', [(3, 8)]),
            _key('k', 'K', [(3, 9)]),
            _key('l', 'L', [(3, 10)]),
            _key('semicolon', ';', [(3, 11)]),
            _key('quote', "'", [(3, 12)]),
            _key('enter', 'Enter', [(3, 13), (3, 14), (3, 15)], 2.25),
        ],
        [
            _key('shift-left', 'Shift', [(4, 0), (4, 1)], 2.25),
            _key('z', 'Z', [(4, 2)]),
            _key('x', 'X', [(4, 3)]),
            _key('c', 'C', [(4, 4)]),
            _key('v', 'V', [(4, 5)]),
            _key('b', 'B', [(4, 6)]),
            _key('n', 'N', [(4, 7)]),
            _key('m', 'M', [(4, 8)]),
            _key('comma', ',', [(4, 9)]),
            _key('period', '.', [(4, 10)]),
            _key('slash', '/', [(4, 11)]),
            _key('shift-right', 'Shift', [(4, 12), (4, 13), (4, 14)], 2.75),
            _spacer(1.5),
            _key('arrow-up', '↑', [(4, 16)]),
        ],
        [
            _key('ctrl-left', 'Ctrl', [(5, 0)], 1.25),
            _key('win', 'Win', [(5, 1)], 1.25),
            _key('alt-left', 'Alt', [(5, 2)], 1.25),
            _key('space', 'Space', [(5, 3), (5, 4), (5, 5), (5, 6), (5, 7), (5, 8), (5, 9)], 6.25),
            _key('alt-right', 'Alt', [(5, 10)], 1.25),
            _key('fn', 'Fn', [(5, 11)], 1.25),
            _key('menu', 'Menu', [(5, 12)], 1.25),
            _key('ctrl-right', 'Ctrl', [(5, 13)], 1.25),
            _spacer(KEYBOARD_NAV_CLUSTER_GAP),
            _key('arrow-left', '←', [(5, 15)]),
            _key('arrow-down', '↓', [(5, 16)]),
            _key('arrow-right', '→', [(5, 17)]),
        ],
    ]


LEGACY_KEYBOARD_EDITOR_ROWS_V2 = _build_legacy_keyboard_editor_rows(
    LEGACY_V2_TOP_ROW_FUNCTION_KEY_COLUMNS
)
LEGACY_KEYBOARD_EDITOR_ROWS_V3 = _build_legacy_keyboard_editor_rows(
    LEGACY_V3_TOP_ROW_FUNCTION_KEY_COLUMNS
)

KEYBOARD_EDITOR_ROWS = [
    [
        _key('esc', 'Esc', [(0, 1)], 1),
        _spacer(0.75),
        _key('f1', 'F1', [(0, ACTUAL_TOP_ROW_FUNCTION_KEY_COLUMNS["f1"])]),
        _key('f2', 'F2', [(0, ACTUAL_TOP_ROW_FUNCTION_KEY_COLUMNS["f2"])]),
        _key('f3', 'F3', [(0, ACTUAL_TOP_ROW_FUNCTION_KEY_COLUMNS["f3"])]),
        _key('f4', 'F4', [(0, ACTUAL_TOP_ROW_FUNCTION_KEY_COLUMNS["f4"])]),
        _spacer(0.5),
        _key('f5', 'F5', [(0, ACTUAL_TOP_ROW_FUNCTION_KEY_COLUMNS["f5"])]),
        _key('f6', 'F6', [(0, ACTUAL_TOP_ROW_FUNCTION_KEY_COLUMNS["f6"])]),
        _key('f7', 'F7', [(0, ACTUAL_TOP_ROW_FUNCTION_KEY_COLUMNS["f7"])]),
        _key('f8', 'F8', [(0, ACTUAL_TOP_ROW_FUNCTION_KEY_COLUMNS["f8"])]),
        _spacer(0.5),
        _key('f9', 'F9', [(0, ACTUAL_TOP_ROW_FUNCTION_KEY_COLUMNS["f9"])]),
        _key('f10', 'F10', [(0, ACTUAL_TOP_ROW_FUNCTION_KEY_COLUMNS["f10"])]),
        _key('f11', 'F11', [(0, ACTUAL_TOP_ROW_FUNCTION_KEY_COLUMNS["f11"])]),
        _key('f12', 'F12', [(0, ACTUAL_TOP_ROW_FUNCTION_KEY_COLUMNS["f12"])]),
        _spacer(0.75),
        _key('print-screen', 'prt sc', [(0, 15)]),
        _key('scroll-lock', 'scr lk', [(0, 16)]),
        _key('pause', 'pause', [(0, 17)]),
    ],
    [
        _key('grave', '`', [(1, 1)]),
        _key('digit-1', '1', [(1, 2)]),
        _key('digit-2', '2', [(1, 3)]),
        _key('digit-3', '3', [(1, 4)]),
        _key('digit-4', '4', [(1, 5)]),
        _key('digit-5', '5', [(1, 6)]),
        _key('digit-6', '6', [(1, 7)]),
        _key('digit-7', '7', [(1, 8)]),
        _key('digit-8', '8', [(1, 9)]),
        _key('digit-9', '9', [(1, 10)]),
        _key('digit-0', '0', [(1, 11)]),
        _key('minus', '-', [(1, 12)]),
        _key('equals', '=', [(1, 13)]),
        _key('backspace', 'Backspace', [(1, 14)], 2),
        _spacer(KEYBOARD_NAV_CLUSTER_GAP),
        _key('insert', 'Ins', [(1, 15)]),
        _key('home', 'Home', [(1, 16)]),
        _key('page-up', 'PgUp', [(1, 17)]),
    ],
    [
        _key('tab', 'Tab', [(2, 1)], 1.5),
        _key('q', 'Q', [(2, 2)]),
        _key('w', 'W', [(2, 3)]),
        _key('e', 'E', [(2, 4)]),
        _key('r', 'R', [(2, 5)]),
        _key('t', 'T', [(2, 6)]),
        _key('y', 'Y', [(2, 7)]),
        _key('u', 'U', [(2, 8)]),
        _key('i', 'I', [(2, 9)]),
        _key('o', 'O', [(2, 10)]),
        _key('p', 'P', [(2, 11)]),
        _key('bracket-left', '[', [(2, 12)]),
        _key('bracket-right', ']', [(2, 13)]),
        _key('backslash', '\\', [(2, 14)], 1.5),
        _spacer(KEYBOARD_NAV_CLUSTER_GAP),
        _key('delete', 'Del', [(2, 15)]),
        _key('end', 'End', [(2, 16)]),
        _key('page-down', 'PgDn', [(2, 17)]),
    ],
    [
        _key('caps-lock', 'Caps', [(3, 1)], 1.75),
        _key('a', 'A', [(3, 2)]),
        _key('s', 'S', [(3, 3)]),
        _key('d', 'D', [(3, 4)]),
        _key('f', 'F', [(3, 5)]),
        _key('g', 'G', [(3, 6)]),
        _key('h', 'H', [(3, 7)]),
        _key('j', 'J', [(3, 8)]),
        _key('k', 'K', [(3, 9)]),
        _key('l', 'L', [(3, 10)]),
        _key('semicolon', ';', [(3, 11)]),
        _key('quote', "'", [(3, 12)]),
        _key('enter', 'Enter', [(3, 14)], 2.25),
    ],
    [
        _key('shift-left', 'Shift', [(4, 1)], 2.25),
        _key('z', 'Z', [(4, 3)]),
        _key('x', 'X', [(4, 4)]),
        _key('c', 'C', [(4, 5)]),
        _key('v', 'V', [(4, 6)]),
        _key('b', 'B', [(4, 7)]),
        _key('n', 'N', [(4, 8)]),
        _key('m', 'M', [(4, 9)]),
        _key('comma', ',', [(4, 10)]),
        _key('period', '.', [(4, 11)]),
        _key('slash', '/', [(4, 12)]),
        _key('shift-right', 'Shift', [(4, 14)], 2.75),
        _spacer(1.5),
        _key('arrow-up', '↑', [(4, 16)]),
    ],
    [
        _key('ctrl-left', 'Ctrl', [(5, 1)], 1.25),
        _key('win', 'Win', [(5, 2)], 1.25),
        _key('alt-left', 'Alt', [(5, 3)], 1.25),
        _key('space', 'Space', [(5, 7)], 6.25),
        _key('alt-right', 'Alt', [(5, 11)], 1.25),
        _key('fn', 'Fn', [(5, 12)], 1.25),
        _key('menu', 'Menu', [(5, 13)], 1.25),
        _key('ctrl-right', 'Ctrl', [(5, 14)], 1.25),
        _spacer(KEYBOARD_NAV_CLUSTER_GAP),
        _key('arrow-left', '←', [(5, 15)]),
        _key('arrow-down', '↓', [(5, 16)]),
        _key('arrow-right', '→', [(5, 17)]),
    ],
]


def _build_keyboard_editor_key_map(rows):
    key_map = {}
    for row in rows:
        for key_def in row:
            if key_def.get("id"):
                key_map[key_def["id"]] = key_def
    return key_map


LEGACY_KEYBOARD_EDITOR_KEY_MAP_V2 = _build_keyboard_editor_key_map(LEGACY_KEYBOARD_EDITOR_ROWS_V2)
LEGACY_KEYBOARD_EDITOR_KEY_MAP_V3 = _build_keyboard_editor_key_map(LEGACY_KEYBOARD_EDITOR_ROWS_V3)

KEYBOARD_EDITOR_KEY_MAP = _build_keyboard_editor_key_map(KEYBOARD_EDITOR_ROWS)


def get_keyboard_editor_key_width_px(width_units=1):
    try:
        normalized = float(width_units)
    except (TypeError, ValueError):
        normalized = 0.0
    if not normalized:
        normalized = 1.0
    normalized = max(1.0, normalized)
    return normalized * KEYBOARD_EDITOR_UNIT_PX + (normalized - 1) * KEYBOARD_EDITOR_KEY_GAP_PX


def _get_keyboard_editor_advance_px(width_units=1):
    try:
        normalized = float(width_units)
    except (TypeError, ValueError):
        normalized = 0.0
    return max(0.0, normalized) * _KEYBOARD_EDITOR_PITCH_PX


def build_keyboard_editor_preview_layout(rows=None):
    if rows is None:
        rows = KEYBOARD_EDITOR_ROWS
    row_layouts = []
    keyboard_width_px = 0.0
    for row_index, key_row in enumerate(rows):
        y = row_index * (KEYBOARD_EDITOR_ROW_HEIGHT_PX + KEYBOARD_EDITOR_ROW_GAP_PX)
        x = 0.0
        keys = []
        for key_def in key_row:
            width_units = key_def.get("width", 0 if key_def.get("spacer") else 1)
            if key_def.get("spacer"):
                x += _get_keyboard_editor_advance_px(width_units)
                continue
            keys.append({
                "keyDef": key_def,
                "x": x,
                "y": y,
                "widthPx": get_keyboard_editor_key_width_px(width_units),
            })
            x += _get_keyboard_editor_advance_px(width_units)
        row_width_px = max(0.0, x - KEYBOARD_EDITOR_KEY_GAP_PX)
        keyboard_width_px = max(keyboard_width_px, row_width_px)
        row_layouts.append({"y": y, "rowWidthPx": row_width_px, "keys": keys})
    return {
        "rowLayouts": row_layouts,
        "widthPx": keyboard_width_px,
        "heightPx": len(rows) * KEYBOARD_EDITOR_ROW_HEIGHT_PX
        + max(0, len(rows) - 1) * KEYBOARD_EDITOR_ROW_GAP_PX,
    }


def get_legacy_keyboard_editor_key_map_for_version(version):
    try:
        version = int(version)
    except (TypeError, ValueError):
        version = 0
    return LEGACY_KEYBOARD_EDITOR_KEY_MAP_V3 if version >= 3 else LEGACY_KEYBOARD_EDITOR_KEY_MAP_V2
