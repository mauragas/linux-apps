import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from keyboard_layout import (  # noqa: E402
    KEYBOARD_EDITOR_KEY_MAP,
    get_legacy_keyboard_editor_key_map_for_version,
)
from matrix_layout import (  # noqa: E402
    build_programmer_mode_matrix,
    create_blank_matrix,
    create_mode_layout,
    migrate_mode_layout_to_current_version,
    paint_key_by_id,
    read_key_color_from_layout,
)
from presets import CUSTOM_MODE_LAYOUT_VERSION, PROGRAMMER_MODE_PRESETS  # noqa: E402

OFF = [0, 0, 0]
DEBUG_ESC = [255, 36, 36]
HOT_RED = [255, 0, 0]
FUNCTION_CYAN = [0, 224, 255]
NAV_CYAN = [32, 255, 232]
DIGIT_YELLOW = [255, 214, 10]
SYMBOL_PINK = [255, 92, 232]
ACCENT_PINK = [255, 96, 188]
LETTER_GREEN = [0, 255, 0]
ORANGE = [255, 128, 0]
WHITE = [255, 255, 255]
BLUE = [0, 102, 255]

EXPECTED_DEBUG_MAP_DEFAULT_FRAME = create_mode_layout([
    [OFF, DEBUG_ESC, OFF, FUNCTION_CYAN, HOT_RED, FUNCTION_CYAN, FUNCTION_CYAN, HOT_RED, FUNCTION_CYAN, FUNCTION_CYAN, FUNCTION_CYAN, FUNCTION_CYAN, HOT_RED, FUNCTION_CYAN, FUNCTION_CYAN, ORANGE, NAV_CYAN, NAV_CYAN],
    [OFF, BLUE, DIGIT_YELLOW, DIGIT_YELLOW, DIGIT_YELLOW, DIGIT_YELLOW, DIGIT_YELLOW, DIGIT_YELLOW, DIGIT_YELLOW, DIGIT_YELLOW, DIGIT_YELLOW, DIGIT_YELLOW, ACCENT_PINK, ACCENT_PINK, HOT_RED, NAV_CYAN, FUNCTION_CYAN, BLUE],
    [OFF, HOT_RED, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, SYMBOL_PINK, SYMBOL_PINK, WHITE, HOT_RED, NAV_CYAN, BLUE],
    [OFF, BLUE, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, SYMBOL_PINK, SYMBOL_PINK, OFF, DEBUG_ESC, OFF, OFF, OFF],
    [OFF, BLUE, OFF, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, LETTER_GREEN, SYMBOL_PINK, SYMBOL_PINK, SYMBOL_PINK, OFF, BLUE, OFF, BLUE, OFF],
    [OFF, BLUE, HOT_RED, BLUE, OFF, OFF, OFF, LETTER_GREEN, OFF, OFF, OFF, BLUE, WHITE, BLUE, BLUE, ORANGE, BLUE, ORANGE],
])["frame"]


class TestMatrixLayout(unittest.TestCase):
    def test_create_blank_matrix_independent_cells(self):
        matrix = create_blank_matrix(2, 2)
        matrix[0][0]["red"] = 123
        self.assertEqual(matrix[0][1], {"red": 0, "green": 0, "blue": 0})
        self.assertEqual(matrix[1][0], {"red": 0, "green": 0, "blue": 0})

    def test_programmer_matrix_paints_representative_keys(self):
        preset = PROGRAMMER_MODE_PRESETS[0]
        matrix = build_programmer_mode_matrix(preset)
        self.assertEqual(matrix[0][1], preset["colors"]["escape"])
        self.assertEqual(matrix[1][11], preset["colors"]["digits"])
        self.assertEqual(matrix[3][14], preset["colors"]["escape"])
        self.assertEqual(matrix[5][7], preset["colors"]["modifiers"])

    def test_debug_map_baked_in_snapshot(self):
        preset = next(p for p in PROGRAMMER_MODE_PRESETS if p["id"] == "debug-map")
        self.assertEqual(build_programmer_mode_matrix(preset),
                         EXPECTED_DEBUG_MAP_DEFAULT_FRAME)

    def test_migration_remaps_legacy_coordinates(self):
        legacy_key_map = get_legacy_keyboard_editor_key_map_for_version(2)
        legacy_frame = create_blank_matrix(6, 18)
        esc_color = {"red": 255, "green": 0, "blue": 0}
        f3_color = {"red": 0, "green": 0, "blue": 255}
        paint_key_by_id(legacy_frame, "esc", esc_color, legacy_key_map)
        paint_key_by_id(legacy_frame, "f3", f3_color, legacy_key_map)

        migrated = migrate_mode_layout_to_current_version(
            create_mode_layout(legacy_frame, [6, 18], 2)
        )
        self.assertEqual(migrated["version"], CUSTOM_MODE_LAYOUT_VERSION)
        self.assertEqual(
            read_key_color_from_layout(migrated, KEYBOARD_EDITOR_KEY_MAP["esc"]),
            esc_color,
        )
        self.assertEqual(
            read_key_color_from_layout(migrated, KEYBOARD_EDITOR_KEY_MAP["f3"]),
            f3_color,
        )


if __name__ == "__main__":
    unittest.main()
