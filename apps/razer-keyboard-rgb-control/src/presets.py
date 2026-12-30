"""Color and programmer-mode presets."""


def _rgb(red, green, blue):
    return {"red": red, "green": green, "blue": blue}


# Default frame for the `debug-map` programmer mode, used until a custom
# layout for that mode is saved.
_DEBUG_MAP_ROWS = [
    [(0, 0, 0), (255, 36, 36), (0, 0, 0), (0, 224, 255), (255, 0, 0), (0, 224, 255), (0, 224, 255), (255, 0, 0), (0, 224, 255), (0, 224, 255), (0, 224, 255), (0, 224, 255), (255, 0, 0), (0, 224, 255), (0, 224, 255), (255, 128, 0), (32, 255, 232), (32, 255, 232)],
    [(0, 0, 0), (0, 102, 255), (255, 214, 10), (255, 214, 10), (255, 214, 10), (255, 214, 10), (255, 214, 10), (255, 214, 10), (255, 214, 10), (255, 214, 10), (255, 214, 10), (255, 214, 10), (255, 96, 188), (255, 96, 188), (255, 0, 0), (32, 255, 232), (0, 224, 255), (0, 102, 255)],
    [(0, 0, 0), (255, 0, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (255, 92, 232), (255, 92, 232), (255, 255, 255), (255, 0, 0), (32, 255, 232), (0, 102, 255)],
    [(0, 0, 0), (0, 102, 255), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (255, 92, 232), (255, 92, 232), (0, 0, 0), (255, 36, 36), (0, 0, 0), (0, 0, 0), (0, 0, 0)],
    [(0, 0, 0), (0, 102, 255), (0, 0, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0), (255, 92, 232), (255, 92, 232), (255, 92, 232), (0, 0, 0), (0, 102, 255), (0, 0, 0), (0, 102, 255), (0, 0, 0)],
    [(0, 0, 0), (0, 102, 255), (255, 0, 0), (0, 102, 255), (0, 0, 0), (0, 0, 0), (0, 0, 0), (0, 255, 0), (0, 0, 0), (0, 0, 0), (0, 0, 0), (0, 102, 255), (255, 255, 255), (0, 102, 255), (0, 102, 255), (255, 128, 0), (0, 102, 255), (255, 128, 0)],
]

DEBUG_MAP_DEFAULT_FRAME = [[_rgb(*cell) for cell in row] for row in _DEBUG_MAP_ROWS]

PRIMARY_COLOR_ROWS = [
    [{'id': 'red', 'label': 'Red', 'red': 255, 'green': 0, 'blue': 0}, {'id': 'orange', 'label': 'Orange', 'red': 255, 'green': 128, 'blue': 0}, {'id': 'yellow', 'label': 'Yellow', 'red': 255, 'green': 214, 'blue': 10}, {'id': 'green', 'label': 'Green', 'red': 0, 'green': 255, 'blue': 0}, {'id': 'cyan', 'label': 'Cyan', 'red': 0, 'green': 224, 'blue': 255}],
    [{'id': 'blue', 'label': 'Blue', 'red': 0, 'green': 102, 'blue': 255}, {'id': 'purple', 'label': 'Purple', 'red': 124, 'green': 92, 'blue': 255}, {'id': 'pink', 'label': 'Pink', 'red': 255, 'green': 96, 'blue': 188}, {'id': 'white', 'label': 'White', 'red': 255, 'green': 255, 'blue': 255}, {'id': 'slate', 'label': 'Slate', 'red': 148, 'green': 163, 'blue': 184}],
]

PROGRAMMER_MODE_PRESETS = [
    {
        "id": "syntax-map",
        "label": "Syntax",
        "colors": {
            "escape": _rgb(255, 40, 40),
            "functionKeys": _rgb(136, 214, 255),
            "functionPrimary": _rgb(255, 246, 84),
            "functionSecondary": _rgb(255, 164, 64),
            "letters": _rgb(34, 255, 110),
            "digits": _rgb(255, 232, 48),
            "symbols": _rgb(64, 246, 255),
            "modifiers": _rgb(214, 124, 255),
            "navigation": _rgb(128, 244, 255),
        },
    },
    {
        "id": "debug-map",
        "label": "Debug",
        "colors": {
            "escape": _rgb(255, 36, 36),
            "functionKeys": _rgb(0, 224, 255),
            "functionPrimary": _rgb(255, 0, 0),
            "functionSecondary": _rgb(255, 0, 0),
            "letters": _rgb(0, 255, 0),
            "digits": _rgb(255, 214, 10),
            "symbols": _rgb(255, 92, 232),
            "modifiers": _rgb(180, 96, 255),
            "navigation": _rgb(32, 255, 232),
        },
        "frame": DEBUG_MAP_DEFAULT_FRAME,
    },
    {
        "id": "flow-map",
        "label": "Flow",
        "colors": {
            "escape": _rgb(255, 54, 46),
            "functionKeys": _rgb(156, 210, 255),
            "functionPrimary": _rgb(92, 255, 238),
            "functionSecondary": _rgb(255, 186, 82),
            "letters": _rgb(72, 255, 136),
            "digits": _rgb(255, 232, 84),
            "symbols": _rgb(255, 204, 96),
            "modifiers": _rgb(206, 138, 255),
            "navigation": _rgb(220, 250, 255),
        },
    },
]

DEFAULT_CUSTOM_HUE = 1 / 3
CUSTOM_MODE_LAYOUT_VERSION = 4


def flatten_preset_rows(rows):
    presets = []
    for row in rows:
        presets.extend(row)
    return presets


ALL_COLOR_PRESETS = flatten_preset_rows(PRIMARY_COLOR_ROWS)
COLOR_PRESET_MAP = {preset["id"]: preset for preset in ALL_COLOR_PRESETS}
