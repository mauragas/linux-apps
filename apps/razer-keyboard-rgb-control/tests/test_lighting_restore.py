import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from color_utils import build_custom_color_preset  # noqa: E402
from lighting_restore import (  # noqa: E402
    DEFAULT_MATRIX_DIMENSIONS,
    get_brightness_percent,
    resolve_mode_layout_frame,
    resolve_selection_color,
)
from matrix_layout import build_programmer_mode_matrix  # noqa: E402
from presets import COLOR_PRESET_MAP, CUSTOM_MODE_LAYOUT_VERSION, PROGRAMMER_MODE_PRESETS  # noqa: E402


class TestResolveSelectionColor(unittest.TestCase):
    def test_named_preset(self):
        self.assertEqual(
            resolve_selection_color({"selectedColorId": "red"}),
            COLOR_PRESET_MAP["red"],
        )

    def test_custom_hue_via_preset(self):
        resolved = resolve_selection_color(
            {"selectedColorId": "custom", "customHue": 0.5}
        )
        self.assertEqual(resolved, build_custom_color_preset(0.5))

    def test_custom_color_field_wins_over_hue(self):
        resolved = resolve_selection_color({
            "selectedColorId": "custom",
            "customHue": 0.5,
            "customColor": {"red": 12, "green": 34, "blue": 56},
        })
        self.assertEqual(
            {k: resolved[k] for k in ("red", "green", "blue")},
            {"red": 12, "green": 34, "blue": 56},
        )
        self.assertEqual(resolved["hex"], "#0C2238")

    def test_unknown_id_falls_back_to_green(self):
        self.assertEqual(
            resolve_selection_color({"selectedColorId": "nope"}),
            COLOR_PRESET_MAP["green"],
        )


class TestResolveModeLayoutFrame(unittest.TestCase):
    def test_stored_layout_matching_dimensions(self):
        stored = {"rows": 6, "cols": 18, "frame": [[[1, 2, 3]]]}
        frame = resolve_mode_layout_frame("syntax-map", {"syntax-map": stored}, [6, 18])
        self.assertIs(frame, stored["frame"])

    def test_dimension_mismatch_falls_back_to_preset(self):
        stored = {"rows": 4, "cols": 4, "frame": [[[1, 2, 3]]]}
        preset = next(p for p in PROGRAMMER_MODE_PRESETS if p["id"] == "syntax-map")
        expected = build_programmer_mode_matrix(preset, DEFAULT_MATRIX_DIMENSIONS)
        self.assertEqual(
            resolve_mode_layout_frame("syntax-map", {"syntax-map": stored}, [6, 18]),
            expected,
        )

    def test_unknown_or_missing_mode_returns_none(self):
        self.assertIsNone(resolve_mode_layout_frame(None, {}, [6, 18]))
        self.assertIsNone(resolve_mode_layout_frame("does-not-exist", {}, [6, 18]))

    def test_debug_map_baked_in_frame(self):
        preset = next(p for p in PROGRAMMER_MODE_PRESETS if p["id"] == "debug-map")
        self.assertEqual(len(preset["frame"]), 6)
        self.assertEqual(len(preset["frame"][0]), 18)
        self.assertIsInstance(CUSTOM_MODE_LAYOUT_VERSION, int)


class TestBrightnessPercent(unittest.TestCase):
    def test_parses_preset_ids(self):
        self.assertEqual(get_brightness_percent({"selectedBrightnessId": "brightness-75"}), 75)
        self.assertEqual(get_brightness_percent({"selectedBrightnessId": "brightness-0"}), 0)
        self.assertEqual(get_brightness_percent({"selectedBrightnessId": "brightness-100"}), 100)

    def test_percent_field(self):
        self.assertEqual(get_brightness_percent({"selectedBrightnessPercent": 42}), 42)
        self.assertEqual(get_brightness_percent({"selectedBrightnessPercent": 250}), 100)

    def test_clamps_and_null_for_invalid(self):
        self.assertEqual(get_brightness_percent({"selectedBrightnessId": "brightness-250"}), 100)
        self.assertIsNone(get_brightness_percent({"selectedBrightnessId": "static-red"}))
        self.assertIsNone(get_brightness_percent({}))


if __name__ == "__main__":
    unittest.main()
