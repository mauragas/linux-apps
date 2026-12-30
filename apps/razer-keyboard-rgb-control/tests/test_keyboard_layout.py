import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from keyboard_layout import (  # noqa: E402
    KEYBOARD_EDITOR_KEY_GAP_PX,
    KEYBOARD_EDITOR_KEY_MAP,
    KEYBOARD_EDITOR_ROW_GAP_PX,
    KEYBOARD_EDITOR_ROW_HEIGHT_PX,
    KEYBOARD_EDITOR_ROWS,
    build_keyboard_editor_preview_layout,
    get_keyboard_editor_key_width_px,
    get_legacy_keyboard_editor_key_map_for_version,
)


class TestKeyboardLayout(unittest.TestCase):
    def test_authoritative_map_critical_keys(self):
        self.assertEqual(KEYBOARD_EDITOR_KEY_MAP["esc"]["cells"], [(0, 1)])
        self.assertEqual(KEYBOARD_EDITOR_KEY_MAP["digit-0"]["cells"], [(1, 11)])
        self.assertEqual(KEYBOARD_EDITOR_KEY_MAP["enter"]["cells"], [(3, 14)])
        self.assertEqual(KEYBOARD_EDITOR_KEY_MAP["m"]["cells"], [(4, 9)])
        self.assertEqual(KEYBOARD_EDITOR_KEY_MAP["space"]["cells"], [(5, 7)])

    def test_legacy_maps_available(self):
        self.assertEqual(
            get_legacy_keyboard_editor_key_map_for_version(2)["esc"]["cells"], [(0, 0)]
        )
        self.assertEqual(
            get_legacy_keyboard_editor_key_map_for_version(3)["f3"]["cells"], [(0, 5)]
        )

    def test_preview_layout_geometry(self):
        preview = build_keyboard_editor_preview_layout()
        self.assertEqual(len(preview["rowLayouts"]), len(KEYBOARD_EDITOR_ROWS))
        self.assertEqual(
            preview["heightPx"],
            len(KEYBOARD_EDITOR_ROWS) * KEYBOARD_EDITOR_ROW_HEIGHT_PX
            + (len(KEYBOARD_EDITOR_ROWS) - 1) * KEYBOARD_EDITOR_ROW_GAP_PX,
        )
        first = preview["rowLayouts"][0]["keys"][0]
        self.assertEqual(first["keyDef"]["id"], "esc")
        self.assertEqual(first["x"], 0)
        self.assertEqual(first["widthPx"], get_keyboard_editor_key_width_px(1))
        self.assertGreater(
            preview["rowLayouts"][0]["keys"][1]["x"],
            get_keyboard_editor_key_width_px(1) + KEYBOARD_EDITOR_KEY_GAP_PX,
        )


if __name__ == "__main__":
    unittest.main()
