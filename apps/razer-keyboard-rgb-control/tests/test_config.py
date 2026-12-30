import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import config as config_mod  # noqa: E402


class TestConfigRoundTrip(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / "config.json")

    def test_atomic_save_and_load_round_trip(self):
        cfg = config_mod.default_config()
        cfg["selection"] = {
            **cfg["selection"],
            "selectedColorId": "red",
            "selectedBrightnessPercent": 25,
            "selectedBrightnessId": "brightness-25",
        }
        config_mod.save_config(cfg, self.path)
        loaded, mtime = config_mod.load_config(self.path)
        self.assertIsNotNone(mtime)
        self.assertEqual(loaded["selection"]["selectedColorId"], "red")
        self.assertEqual(loaded["selection"]["selectedBrightnessPercent"], 25)
        # No temp file left behind by the atomic write.
        self.assertEqual(sorted(p.name for p in Path(self.tmp.name).iterdir()),
                         ["config.json"])

    def test_missing_file_gives_defaults(self):
        loaded, mtime = config_mod.load_config(self.path)
        self.assertIsNone(mtime)
        self.assertEqual(loaded, config_mod.default_config())

    def test_corrupt_file_gives_defaults_when_loading_leniently(self):
        Path(self.path).write_text("{broken", encoding="utf-8")
        loaded, _ = config_mod.load_config(self.path)
        self.assertEqual(loaded, config_mod.default_config())
        with self.assertRaises(ValueError):
            config_mod.read_config_file(self.path)

    def test_ensure_config_never_overwrites_existing(self):
        cfg = config_mod.default_config()
        cfg["selection"] = {**cfg["selection"], "selectedColorId": "blue"}
        config_mod.save_config(cfg, self.path)
        again, _ = config_mod.ensure_config(self.path)
        self.assertEqual(again["selection"]["selectedColorId"], "blue")


if __name__ == "__main__":
    unittest.main()
