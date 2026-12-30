import copy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import config as config_mod  # noqa: E402
from razer_keyboard_rgb_controld import Controller  # noqa: E402


def make_keyboard(serial="kb-1", brightness=75):
    return {
        "serial": serial,
        "path": f"/org/razer/device/{serial}",
        "name": "Razer BlackWidow V3 Tenkeyless",
        "role": "keyboard",
        "type": "keyboard",
        "firmwareVersion": "1.02",
        "brightness": brightness,
        "hasMatrix": True,
        "matrixDimensions": [6, 18],
        "capabilities": {
            "none": True, "spectrum": True, "static": True, "wave": True,
            "breathSingle": True, "customMatrix": True, "brightness": True,
        },
    }


def make_state(keyboard=None, devices=None, available=True):
    if devices is None:
        devices = [keyboard] if keyboard else []
    return {
        "available": available,
        "reason": None if keyboard else "no keyboard",
        "daemonVersion": "3.10.0",
        "devices": devices,
        "keyboard": keyboard,
    }


class FakeClient:
    def __init__(self, state=None):
        self.state = state or make_state()
        self.calls = []
        self.usb_present = False
        self.failures_remaining = 0
        self.restart_count = 0

    def discover_state(self):
        return copy.deepcopy(self.state)

    def _record(self, name, *args):
        self.calls.append((name, *args))
        if self.failures_remaining > 0:
            self.failures_remaining -= 1
            raise RuntimeError("device exploded")

    def apply_none(self, keyboard):
        self._record("apply_none", keyboard["serial"])

    def apply_spectrum(self, keyboard):
        self._record("apply_spectrum", keyboard["serial"])

    def apply_static(self, keyboard, red, green, blue):
        self._record("apply_static", keyboard["serial"], red, green, blue)

    def apply_wave(self, keyboard, direction):
        self._record("apply_wave", keyboard["serial"], direction)

    def apply_breath_single(self, keyboard, red, green, blue):
        self._record("apply_breath_single", keyboard["serial"], red, green, blue)

    def apply_custom_matrix(self, keyboard, frame):
        self._record("apply_custom_matrix", keyboard["serial"])

    def set_brightness(self, keyboard, percent):
        self._record("set_brightness", keyboard["serial"], percent)

    def restart_openrazer_daemon(self):
        self.restart_count += 1
        self.calls.append(("restart_openrazer_daemon",))

    def is_target_keyboard_usb_present(self):
        return self.usb_present

    def clear_introspection_cache(self, path=None):
        pass


class ControllerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config_path = str(Path(self.tmp.name) / "config.json")
        self.status_path = str(Path(self.tmp.name) / "status.json")

    def make_controller(self, client, config_data=None):
        controller = Controller(
            client,
            config_path=self.config_path,
            status_path=self.status_path,
            config_data=config_data,
        )
        config_mod.save_config(controller.config, self.config_path)
        return controller


class TestConfigApply(ControllerTestCase):
    def test_config_change_applies_full_state_in_order(self):
        client = FakeClient(make_state(make_keyboard()))
        controller = self.make_controller(client)
        controller.refresh_backend()
        controller.maybe_restore()
        client.calls.clear()

        new_config = copy.deepcopy(controller.config)
        new_config["selection"] = {
            **new_config["selection"],
            "selectedColorId": "red",
            "selectedBrightnessPercent": 25,
            "selectedBrightnessId": "brightness-25",
        }
        config_mod.save_config(new_config, self.config_path)

        self.assertTrue(controller.reload_config())
        self.assertEqual(client.calls, [
            ("apply_static", "kb-1", 255, 0, 0),
            ("set_brightness", "kb-1", 25),
        ])
        self.assertIsNone(controller.last_error)

    def test_invalid_config_keeps_last_good(self):
        client = FakeClient(make_state(make_keyboard()))
        controller = self.make_controller(client)
        controller.refresh_backend()
        controller.maybe_restore()
        good_selection = copy.deepcopy(controller.selection)

        Path(self.config_path).write_text("{not json", encoding="utf-8")
        self.assertFalse(controller.reload_config())
        self.assertEqual(controller.selection, good_selection)
        self.assertIn("unreadable", controller.last_error)


class TestRestore(ControllerTestCase):
    def test_becoming_available_restores_with_retries(self):
        client = FakeClient(make_state())
        controller = self.make_controller(client)
        controller.refresh_backend()
        self.assertFalse(controller.restore_pending)

        client.state = make_state(make_keyboard())
        controller.refresh_backend()
        self.assertTrue(controller.restore_pending)

        client.failures_remaining = 2
        self.assertEqual(controller.maybe_restore(), 2.0)
        self.assertTrue(controller.restore_pending)
        self.assertEqual(controller.maybe_restore(), 2.0)
        self.assertIsNone(controller.maybe_restore())
        self.assertFalse(controller.restore_pending)
        static_calls = [c for c in client.calls if c[0] == "apply_static"]
        self.assertEqual(len(static_calls), 3)

    def test_restore_gives_up_after_max_attempts(self):
        client = FakeClient(make_state(make_keyboard()))
        controller = self.make_controller(client)
        controller.refresh_backend()
        client.failures_remaining = 99
        self.assertEqual(controller.maybe_restore(), 2.0)
        self.assertEqual(controller.maybe_restore(), 2.0)
        self.assertIsNone(controller.maybe_restore())
        self.assertFalse(controller.restore_pending)
        self.assertIn("Failed to apply lighting", controller.last_error)

    def test_brightness_readback_syncs_when_idle(self):
        client = FakeClient(make_state(make_keyboard(brightness=75)))
        controller = self.make_controller(client)
        controller.refresh_backend()
        controller.maybe_restore()
        # Readback (75) differs from the applied/saved percent (100); the
        # next idle refresh syncs it into the config file.
        controller.refresh_backend()
        self.assertEqual(controller.selection["selectedBrightnessPercent"], 75)
        on_disk, _ = config_mod.load_config(self.config_path)
        self.assertEqual(on_disk["selection"]["selectedBrightnessPercent"], 75)


class TestLateKeyboardRecovery(ControllerTestCase):
    def test_grace_period_and_cooldown(self):
        client = FakeClient(make_state())
        client.usb_present = True
        controller = self.make_controller(client)
        controller.refresh_backend()

        self.assertFalse(controller.check_late_keyboard(now=100.0))
        self.assertFalse(controller.check_late_keyboard(now=103.0))
        self.assertTrue(controller.check_late_keyboard(now=107.0))
        self.assertEqual(client.restart_count, 1)
        # Cooldown: no second restart within 30s of the first.
        self.assertFalse(controller.check_late_keyboard(now=120.0))
        self.assertEqual(client.restart_count, 1)
        self.assertTrue(controller.check_late_keyboard(now=140.0))
        self.assertEqual(client.restart_count, 2)

    def test_usb_absent_resets_grace(self):
        client = FakeClient(make_state())
        controller = self.make_controller(client)
        controller.refresh_backend()
        client.usb_present = True
        self.assertFalse(controller.check_late_keyboard(now=100.0))
        client.usb_present = False
        self.assertFalse(controller.check_late_keyboard(now=110.0))
        client.usb_present = True
        # Grace restarts from the new sighting, not the old one.
        self.assertFalse(controller.check_late_keyboard(now=111.0))
        self.assertFalse(controller.check_late_keyboard(now=114.0))
        self.assertEqual(client.restart_count, 0)


class TestStatusSnapshot(ControllerTestCase):
    def test_payload_contents(self):
        keyboard = make_keyboard()
        other = {**make_keyboard(serial="mouse-1"), "name": "Razer Viper", "role": "other"}
        client = FakeClient(make_state(keyboard, devices=[other, keyboard]))
        controller = self.make_controller(client)
        controller.refresh_backend()

        payload = config_mod.load_status(self.status_path)
        self.assertTrue(payload["available"])
        self.assertEqual(payload["daemonVersion"], "3.10.0")
        self.assertEqual(payload["keyboard"]["name"], "Razer BlackWidow V3 Tenkeyless")
        self.assertEqual(payload["keyboard"]["brightness"], 75)
        self.assertNotIn("serial", payload["keyboard"])
        self.assertEqual(payload["otherDevices"], ["Razer Viper"])


if __name__ == "__main__":
    unittest.main()
