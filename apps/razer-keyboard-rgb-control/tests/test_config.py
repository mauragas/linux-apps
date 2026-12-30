import json
import os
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


class TestCustomConfigFilePointer(unittest.TestCase):
    """The `config_path` pointer helpers, mirroring mouse-control."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.default = str(Path(self.tmp.name) / "config.json")
        self.target = str(
            Path(self.tmp.name) / "backup" / "razer-keyboard-rgb-control.json"
        )

    def test_resolve_config_path(self):
        self.assertEqual(config_mod.resolve_config_path(""), "")
        self.assertEqual(config_mod.resolve_config_path("   "), "")
        # Existing directory -> the JSON inside it.
        self.assertEqual(
            config_mod.resolve_config_path(self.tmp.name),
            os.path.join(self.tmp.name, "razer-keyboard-rgb-control.json"),
        )
        # Trailing slash on a not-yet-created folder -> same.
        ghost = os.path.join(self.tmp.name, "ghost") + "/"
        self.assertEqual(
            config_mod.resolve_config_path(ghost),
            os.path.join(self.tmp.name, "ghost",
                         "razer-keyboard-rgb-control.json"),
        )
        # Plain file path unchanged (but absolute).
        plain = os.path.join(self.tmp.name, "mine.json")
        self.assertEqual(config_mod.resolve_config_path(plain), plain)

    def test_resolve_config_path_expands_home(self):
        old_home = os.environ.get("HOME")
        try:
            os.environ["HOME"] = "/tmp/fakehome-rgb-test"
            self.assertEqual(
                config_mod.resolve_config_path("~/x.json"),
                "/tmp/fakehome-rgb-test/x.json",
            )
            self.assertEqual(
                config_mod.resolve_config_path("~"),
                os.path.join("/tmp/fakehome-rgb-test",
                             "razer-keyboard-rgb-control.json"),
            )
        finally:
            if old_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = old_home

    def test_pointer_roundtrip_and_effective_path(self):
        self.assertEqual(config_mod.read_pointer(self.default), "")  # missing
        self.assertEqual(
            config_mod.effective_config_path(self.default), self.default)

        # Seed the default file with a settings snapshot (color blue).
        cfg = config_mod.default_config()
        cfg["selection"] = {**cfg["selection"], "selectedColorId": "blue"}
        config_mod.save_config(cfg, self.default)

        config_mod.write_pointer(self.target, self.default)
        self.assertEqual(config_mod.read_pointer(self.default), self.target)
        self.assertEqual(
            config_mod.effective_config_path(self.default), self.target)
        # The snapshot is preserved next to the pointer (blocked fallback).
        raw = json.loads(Path(self.default).read_text(encoding="utf-8"))
        self.assertEqual(raw["selection"]["selectedColorId"], "blue")

        # Explicit override (--config) beats the pointer.
        other = os.path.join(self.tmp.name, "other.json")
        self.assertEqual(
            config_mod.effective_config_path(self.default, override=other),
            other)

        # Clearing removes only the pointer key; settings survive.
        config_mod.write_pointer("", self.default)
        self.assertEqual(config_mod.read_pointer(self.default), "")
        self.assertEqual(
            config_mod.effective_config_path(self.default), self.default)
        loaded, _ = config_mod.load_config(self.default)
        self.assertEqual(loaded["selection"]["selectedColorId"], "blue")

        # Pointer to the default file itself counts as built-in.
        config_mod.write_pointer(self.default, self.default)
        self.assertEqual(config_mod.read_pointer(self.default), "")

        # Corrupt stub -> built-in, no crash.
        Path(self.default).write_text("{nope", encoding="utf-8")
        self.assertEqual(config_mod.read_pointer(self.default), "")
        self.assertEqual(
            config_mod.effective_config_path(self.default), self.default)

    def test_probe_config_file(self):
        missing = os.path.join(self.tmp.name, "nope.json")
        self.assertEqual(
            config_mod.probe_config_file(missing), (False, False, ""))
        good = os.path.join(self.tmp.name, "good.json")
        Path(good).write_text('{"selection": {}}', encoding="utf-8")
        self.assertEqual(config_mod.probe_config_file(good), (True, True, ""))
        bad = os.path.join(self.tmp.name, "bad.json")
        Path(bad).write_text("{nope", encoding="utf-8")
        exists, valid, error = config_mod.probe_config_file(bad)
        self.assertTrue(exists)
        self.assertFalse(valid)
        self.assertTrue(error)
        lst = os.path.join(self.tmp.name, "list.json")
        Path(lst).write_text("[1, 2]", encoding="utf-8")
        exists, valid, error = config_mod.probe_config_file(lst)
        self.assertTrue(exists)
        self.assertFalse(valid)
        self.assertIn("object", error)

    def test_config_path_key_never_in_saved_settings(self):
        # A hand-written pointer inside a settings file is ignored on load...
        raw = config_mod.default_config()
        raw["selection"] = {**raw["selection"], "selectedColorId": "red"}
        raw["config_path"] = "/somewhere/x.json"
        cfg = config_mod.normalize_config(raw)
        self.assertNotIn("config_path", cfg)
        self.assertEqual(cfg["selection"]["selectedColorId"], "red")
        # ...and never persisted when saving settings anywhere.
        path = os.path.join(self.tmp.name, "nested", "deep", "c.json")
        cfg["config_path"] = "/somewhere/x.json"
        config_mod.save_config(cfg, path)  # parents created on demand
        on_disk = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertNotIn("config_path", on_disk)
        self.assertEqual(set(on_disk), {"selection", "customModeLayouts"})

    def test_ensure_config_preserves_pointer_stub(self):
        # Regression (from mouse-control): the no-arg ensure must not
        # overwrite a pointer stub with shipped defaults, and must seed a
        # missing custom target.
        Path(self.default).write_text(
            json.dumps({"config_path": self.target}), encoding="utf-8")
        old = config_mod.CONFIG_PATH
        config_mod.CONFIG_PATH = self.default
        try:
            cfg, _mtime = config_mod.ensure_config()
        finally:
            config_mod.CONFIG_PATH = old
        on_disk = json.loads(Path(self.default).read_text(encoding="utf-8"))
        self.assertEqual(on_disk, {"config_path": self.target})  # stub intact
        self.assertTrue(os.path.exists(self.target))             # seeded
        target_cfg, _ = config_mod.load_config(self.target)
        self.assertEqual(target_cfg, config_mod.default_config())
        self.assertEqual(cfg, config_mod.default_config())

    def test_ensure_config_seeds_custom_from_default_snapshot(self):
        cfg = config_mod.default_config()
        cfg["selection"] = {**cfg["selection"], "selectedColorId": "blue"}
        config_mod.save_config(cfg, self.default)
        config_mod.write_pointer(self.target, self.default)
        old = config_mod.CONFIG_PATH
        config_mod.CONFIG_PATH = self.default
        try:
            config_mod.ensure_config()
        finally:
            config_mod.CONFIG_PATH = old
        seeded, _ = config_mod.load_config(self.target)
        self.assertEqual(seeded["selection"]["selectedColorId"], "blue")


if __name__ == "__main__":
    unittest.main()
