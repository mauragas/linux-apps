import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from color_utils import (  # noqa: E402
    build_color_chip_style,
    build_custom_color_preset,
    build_keyboard_editor_key_style,
    clamp_unit,
    css_rgb,
    get_readable_text_color,
    hsv_to_rgb,
    rgb_to_hex,
)
from keyboard_layout import KEYBOARD_EDITOR_ROW_HEIGHT_PX, KEYBOARD_EDITOR_UNIT_PX  # noqa: E402
from presets import DEFAULT_CUSTOM_HUE  # noqa: E402


class TestColorUtils(unittest.TestCase):
    def test_clamp_unit_fallback_and_bounds(self):
        self.assertEqual(clamp_unit("not-a-number"), DEFAULT_CUSTOM_HUE)
        self.assertEqual(clamp_unit(-1), 0)
        self.assertEqual(clamp_unit(2), 1)

    def test_hsv_and_custom_preset(self):
        self.assertEqual(hsv_to_rgb(1 / 3), {"red": 0, "green": 255, "blue": 0})
        self.assertEqual(rgb_to_hex(255, 214, 10), "#FFD60A")
        self.assertEqual(css_rgb(12, 34, 56), "rgb(12, 34, 56)")
        custom = build_custom_color_preset(1 / 3)
        self.assertEqual(custom["id"], "custom")
        self.assertEqual(custom["label"], "Custom")
        self.assertEqual(custom["hex"], "#00FF00")
        self.assertEqual(
            {k: custom[k] for k in ("red", "green", "blue")},
            {"red": 0, "green": 255, "blue": 0},
        )

    def test_style_builders(self):
        self.assertEqual(
            get_readable_text_color({"red": 255, "green": 255, "blue": 255}),
            "rgba(18, 18, 24, 0.98)",
        )
        self.assertEqual(
            get_readable_text_color({"red": 0, "green": 0, "blue": 0}),
            "rgba(255, 255, 255, 0.98)",
        )
        chip_style = build_color_chip_style({"red": 255, "green": 0, "blue": 0}, True)
        self.assertIn("background-color: rgb(255, 0, 0);", chip_style)
        self.assertIn("border: 2px solid rgba(255, 255, 255, 0.98);", chip_style)

        key_style = build_keyboard_editor_key_style(
            {"red": 0, "green": 255, "blue": 0}, True, KEYBOARD_EDITOR_UNIT_PX * 2
        )
        self.assertIn(f"width: {KEYBOARD_EDITOR_UNIT_PX * 2}px;", key_style)
        self.assertIn(f"height: {KEYBOARD_EDITOR_ROW_HEIGHT_PX}px;", key_style)
        self.assertIn("background-color: rgb(0, 255, 0);", key_style)


if __name__ == "__main__":
    unittest.main()
