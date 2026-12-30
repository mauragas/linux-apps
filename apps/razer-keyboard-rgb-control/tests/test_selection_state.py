import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from selection_state import (  # noqa: E402
    DEFAULT_SELECTION_STATE,
    normalize_selection_state,
    normalize_stored_mode_layout,
)


class TestSelectionState(unittest.TestCase):
    def test_defaults_for_empty_input(self):
        self.assertEqual(
            normalize_selection_state({})["selectedColorId"],
            DEFAULT_SELECTION_STATE["selectedColorId"],
        )
        self.assertEqual(normalize_selection_state(None), DEFAULT_SELECTION_STATE)

    def test_normalize_clamps_and_ignores_unknown_fields(self):
        state = normalize_selection_state({
            "selectedColorId": "custom",
            "customHue": 2,
            "unknownAccentId": "cyan",
            "unknownModeFlag": "auto",
        })
        self.assertEqual(state["selectedColorId"], "custom")
        self.assertEqual(state["customHue"], 1)
        self.assertNotIn("unknownAccentId", state)
        self.assertNotIn("unknownModeFlag", state)
        # Missing customColor is derived from the (clamped) hue;
        # hsvToRgb(1) wraps to blue.
        self.assertEqual(state["customColor"],
                         {"red": 0, "green": 0, "blue": 255})

    def test_ignores_unknown_properties_and_derives_percent(self):
        state = normalize_selection_state({
            "selectedColorId": "blue",
            "selectedBrightnessId": "brightness-50",
            "unknownEnabled": False,
            "unknownLevel": 80,
            "unknownProfile": {"low": 50, "high": 90},
        })
        self.assertEqual(state, {
            **DEFAULT_SELECTION_STATE,
            "selectedColorId": "blue",
            "selectedBrightnessId": "brightness-50",
            # Percent parsed from the brightness id when not present.
            "selectedBrightnessPercent": 50,
        })

    def test_brightness_percent_field_is_authoritative(self):
        state = normalize_selection_state({
            "selectedBrightnessId": "brightness-50",
            "selectedBrightnessPercent": 33,
        })
        self.assertEqual(state["selectedBrightnessPercent"], 33)
        self.assertEqual(state["selectedBrightnessId"], "brightness-33")

    def test_custom_color_field_is_kept(self):
        state = normalize_selection_state({
            "selectedColorId": "custom",
            "customHue": 0.5,
            "customColor": {"red": 12, "green": 34, "blue": 56},
        })
        self.assertEqual(state["customColor"], {"red": 12, "green": 34, "blue": 56})
        self.assertEqual(state["customHue"], 0.5)


class TestStoredModeLayout(unittest.TestCase):
    def test_normalize_invalid_frames(self):
        normalized = normalize_stored_mode_layout({
            "version": "2",
            "rows": 2,
            "cols": 3,
            "frame": [
                [
                    {"red": 300, "green": -2, "blue": 4},
                    [5, 6, 7],
                ],
            ],
        })
        self.assertEqual(normalized, {
            "version": 2,
            "rows": 2,
            "cols": 3,
            "frame": [
                [[255, 0, 4], [5, 6, 7], [0, 0, 0]],
                [[0, 0, 0], [0, 0, 0], [0, 0, 0]],
            ],
        })


if __name__ == "__main__":
    unittest.main()
