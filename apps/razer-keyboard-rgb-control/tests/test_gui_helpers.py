import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from matrix_layout import read_key_color_from_layout  # noqa: E402
from keyboard_layout import KEYBOARD_EDITOR_KEY_MAP  # noqa: E402
from razer_keyboard_rgb_control import (  # noqa: E402
    brightness_patch,
    color_patch,
    custom_color_patch,
    effect_patch,
    get_editor_layout,
    mode_patch,
    paint_mode_key,
)
from selection_state import DEFAULT_SELECTION_STATE  # noqa: E402


class TestPatches(unittest.TestCase):
    def test_color_patch_clears_mode_and_effect(self):
        selection = {**DEFAULT_SELECTION_STATE, "selectedModeId": "syntax-map",
                     "selectedEffectId": "spectrum"}
        patch = color_patch(selection, "red")
        self.assertEqual(patch, {
            "selectedColorId": "red",
            "selectedEffectId": None,
            "selectedModeId": None,
        })

    def test_color_patch_keeps_breathe(self):
        selection = {**DEFAULT_SELECTION_STATE, "selectedEffectId": "breathe"}
        self.assertEqual(color_patch(selection, "cyan")["selectedEffectId"], "breathe")

    def test_custom_color_patch_sets_rgb_and_hue(self):
        patch = custom_color_patch(DEFAULT_SELECTION_STATE, 255, 0, 0)
        self.assertEqual(patch["selectedColorId"], "custom")
        self.assertEqual(patch["customColor"], {"red": 255, "green": 0, "blue": 0})
        self.assertAlmostEqual(patch["customHue"], 0.0)

    def test_effect_and_mode_patches_clear_each_other(self):
        self.assertEqual(
            effect_patch(DEFAULT_SELECTION_STATE, "wave-left"),
            {"selectedEffectId": "wave-left", "selectedModeId": None},
        )
        self.assertEqual(
            mode_patch(DEFAULT_SELECTION_STATE, "flow-map"),
            {"selectedModeId": "flow-map", "selectedEffectId": None},
        )

    def test_brightness_patch_syncs_id(self):
        self.assertEqual(brightness_patch(42), {
            "selectedBrightnessPercent": 42,
            "selectedBrightnessId": "brightness-42",
        })
        self.assertEqual(brightness_patch(250)["selectedBrightnessPercent"], 100)


class TestEditorLayoutHelpers(unittest.TestCase):
    def test_default_layout_for_unknown_mode_is_first_preset(self):
        layout = get_editor_layout({}, "does-not-exist")
        self.assertEqual(layout["rows"], 6)
        self.assertEqual(layout["version"], 4)

    def test_paint_mode_key_paints_cells(self):
        layout = paint_mode_key({}, "syntax-map", "esc",
                                {"red": 9, "green": 8, "blue": 7})
        color = read_key_color_from_layout(layout, KEYBOARD_EDITOR_KEY_MAP["esc"])
        self.assertEqual(color, {"red": 9, "green": 8, "blue": 7})

    def test_stored_layout_is_cloned_not_aliased(self):
        stored = get_editor_layout({}, "syntax-map")
        layout = paint_mode_key({"syntax-map": stored}, "syntax-map", "esc",
                                {"red": 1, "green": 1, "blue": 1})
        orig = read_key_color_from_layout(stored, KEYBOARD_EDITOR_KEY_MAP["esc"])
        self.assertNotEqual(orig, {"red": 1, "green": 1, "blue": 1})


if __name__ == "__main__":
    unittest.main()
