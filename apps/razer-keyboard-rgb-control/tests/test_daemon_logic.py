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


class TestCustomConfigFile(ControllerTestCase):
    """Daemon follows the default file's `config_path` pointer live."""

    def _config_with(self, **selection_patch):
        cfg = config_mod.default_config()
        cfg["selection"] = {**cfg["selection"], **selection_patch}
        return cfg

    def test_follows_pointer_switch_and_keeps_last_good(self):
        client = FakeClient(make_state(make_keyboard()))
        controller = self.make_controller(client)
        controller.refresh_backend()
        controller.maybe_restore()
        client.calls.clear()

        # GUI points the default file at a custom file (red, 25%).
        custom_path = str(Path(self.tmp.name) / "backup" / "rgb.json")
        config_mod.save_config(
            self._config_with(selectedColorId="red",
                              selectedBrightnessPercent=25,
                              selectedBrightnessId="brightness-25"),
            custom_path)
        config_mod.write_pointer(custom_path, self.config_path)

        self.assertTrue(controller.sync_effective_path())
        self.assertEqual(controller.config_path, custom_path)
        self.assertEqual(controller.selection["selectedColorId"], "red")
        self.assertIn(("apply_static", "kb-1", 255, 0, 0), client.calls)
        self.assertIn(("set_brightness", "kb-1", 25), client.calls)

        # No pointer change -> the periodic sync is a no-op.
        self.assertFalse(controller.sync_effective_path())

        # Custom file becomes corrupt: last-good config kept, not defaults.
        Path(custom_path).write_text("{broken", encoding="utf-8")
        self.assertFalse(controller.reload_config())
        self.assertEqual(controller.selection["selectedColorId"], "red")
        self.assertIn("unreadable", controller.last_error)
        self.assertEqual(controller.config_path, custom_path)

        # Fixing the file is picked up again.
        config_mod.save_config(
            self._config_with(selectedColorId="blue"), custom_path)
        self.assertTrue(controller.reload_config())
        self.assertEqual(controller.selection["selectedColorId"], "blue")

        # Clearing the pointer (default reseeded with settings) switches back.
        config_mod.save_config(
            self._config_with(selectedBrightnessPercent=50,
                              selectedBrightnessId="brightness-50"),
            self.config_path)
        client.calls.clear()
        self.assertTrue(controller.reload_config())
        self.assertEqual(controller.config_path, self.config_path)
        self.assertEqual(controller.selection["selectedBrightnessPercent"], 50)

    def test_brightness_sync_targets_custom_and_skips_corrupt(self):
        # Keyboard readback is 75%; saved default is 100%.
        client = FakeClient(make_state(make_keyboard(brightness=75)))
        controller = self.make_controller(client)
        controller.refresh_backend()
        controller.maybe_restore()

        custom_path = str(Path(self.tmp.name) / "rgb.json")
        config_mod.save_config(config_mod.default_config(), custom_path)
        config_mod.write_pointer(custom_path, self.config_path)
        self.assertTrue(controller.sync_effective_path())  # path switch
        self.assertEqual(controller.config_path, custom_path)

        # Idle readback sync lands in the custom file, not the default.
        controller.refresh_backend()
        self.assertEqual(controller.selection["selectedBrightnessPercent"], 75)
        on_custom, _ = config_mod.load_config(custom_path)
        self.assertEqual(
            on_custom["selection"]["selectedBrightnessPercent"], 75)
        on_default, _ = config_mod.load_config(self.config_path)
        self.assertEqual(
            on_default["selection"]["selectedBrightnessPercent"], 100)

        # Corrupt custom file: sync must not overwrite it.
        Path(custom_path).write_text("{broken", encoding="utf-8")
        self.assertFalse(controller.reload_config())
        client.state = make_state(make_keyboard(brightness=40))
        controller.refresh_backend()
        self.assertEqual(controller.selection["selectedBrightnessPercent"], 40)
        self.assertEqual(
            Path(custom_path).read_text(encoding="utf-8"), "{broken")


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


class TestLockUnlockResume(ControllerTestCase):
    def setUp(self):
        super().setUp()
        self.client = FakeClient(make_state(make_keyboard()))
        self.controller = self.make_controller(self.client)
        self.controller.refresh_backend()
        self.controller.maybe_restore()
        self.client.calls.clear()

    def test_lock_turns_lights_off(self):
        self.controller.on_session_lock()
        self.assertTrue(self.controller.session_locked)
        self.assertEqual(self.client.calls, [("apply_none", "kb-1")])

    def test_unlock_restores_saved_preset(self):
        self.controller.on_session_lock()
        self.client.calls.clear()
        self.assertIsNone(self.controller.on_session_unlock())
        self.assertFalse(self.controller.session_locked)
        self.assertIn(("apply_static", "kb-1", 0, 255, 0), self.client.calls)
        self.assertIn(("set_brightness", "kb-1", 100), self.client.calls)

    def test_resume_restores_while_still_locked(self):
        # Suspend -> off; resume (user at the password prompt, session
        # still locked) -> lights back on without unlocking the session.
        self.assertIsNone(self.controller.on_prepare_for_shutdown(True))
        self.assertEqual(self.client.calls, [("apply_none", "kb-1")])
        self.controller.on_session_lock()
        self.client.calls.clear()
        self.assertIsNone(self.controller.on_prepare_for_shutdown(False))
        self.assertTrue(self.controller.session_locked)
        self.assertIn(("apply_static", "kb-1", 0, 255, 0), self.client.calls)

    def test_idle_hint_wake_restores_while_locked(self):
        # User wakes the blanked lock screen (display on, password
        # prompt): session becomes active again (IdleHint false) while
        # still locked -> lights back on. Going idle again -> off.
        self.controller.on_session_lock()
        self.client.calls.clear()
        self.assertIsNone(self.controller.on_session_idle_hint(False))
        self.assertTrue(self.controller.session_locked)
        self.assertIn(("apply_static", "kb-1", 0, 255, 0), self.client.calls)
        self.client.calls.clear()
        self.assertIsNone(self.controller.on_session_idle_hint(True))
        self.assertEqual(self.client.calls, [("apply_none", "kb-1")])

    def test_idle_hint_applies_while_unlocked(self):
        # The shell's lock path may never emit login1 Lock (only a later
        # Unlock), so blank/wake must work from IdleHint alone: going
        # idle turns lights off, becoming active restores them, without
        # any lock state involved.
        self.assertIsNone(self.controller.on_session_idle_hint(True))
        self.assertEqual(self.client.calls, [("apply_none", "kb-1")])
        self.client.calls.clear()
        self.assertIsNone(self.controller.on_session_idle_hint(False))
        self.assertIn(("apply_static", "kb-1", 0, 255, 0), self.client.calls)

    def test_queued_restore_waits_while_locked(self):
        # A keyboard (re)appearing while locked must not light up; the
        # pending restore applies at unlock instead.
        self.controller.on_session_lock()
        self.client.state = make_state(make_keyboard(serial="kb-2"))
        self.controller.refresh_backend()
        self.assertTrue(self.controller.restore_pending)
        self.client.calls.clear()
        self.assertIsNone(self.controller.maybe_restore())
        self.assertEqual(self.client.calls, [])
        self.assertIsNone(self.controller.on_session_unlock())
        self.assertIn(("apply_static", "kb-2", 0, 255, 0), self.client.calls)

    def test_wake_deadline_turns_off_at_lock_screen(self):
        clock = [1000.0]
        client = FakeClient(make_state(make_keyboard()))
        controller = Controller(
            client, config_path=self.config_path,
            status_path=self.status_path, now_fn=lambda: clock[0],
            idle_delay_seconds=60,
        )
        config_mod.save_config(controller.config, self.config_path)
        controller.refresh_backend()
        controller.maybe_restore()

        # Wake at the lock screen: lights on, deadline armed.
        controller.on_session_lock()
        client.calls.clear()
        self.assertIsNone(controller.on_session_idle_hint(False))
        self.assertIn(("apply_static", "kb-1", 0, 255, 0), client.calls)
        self.assertEqual(controller.prompt_wake_deadline, 1060.0)

        # Before the deadline: nothing happens.
        client.calls.clear()
        clock[0] = 1059.0
        self.assertFalse(controller.check_prompt_wake_deadline(screensaver_active=True))
        self.assertEqual(client.calls, [])

        # At the deadline, still at the (now blank) lock screen: off.
        clock[0] = 1060.0
        self.assertTrue(controller.check_prompt_wake_deadline(screensaver_active=True))
        self.assertEqual(client.calls, [("apply_none", "kb-1")])
        self.assertIsNone(controller.prompt_wake_deadline)

    def test_wake_deadline_dropped_when_unlocked(self):
        clock = [1000.0]
        client = FakeClient(make_state(make_keyboard()))
        controller = Controller(
            client, config_path=self.config_path,
            status_path=self.status_path, now_fn=lambda: clock[0],
            idle_delay_seconds=60,
        )
        config_mod.save_config(controller.config, self.config_path)
        controller.refresh_backend()
        controller.maybe_restore()
        controller.on_session_idle_hint(False)
        self.assertIsNotNone(controller.prompt_wake_deadline)
        client.calls.clear()
        clock[0] = 2000.0
        # Screensaver inactive (user on the desktop): lights untouched.
        self.assertFalse(controller.check_prompt_wake_deadline(screensaver_active=False))
        self.assertEqual(client.calls, [])
        self.assertIsNone(controller.prompt_wake_deadline)

    def test_screensaver_wake_restores_after_deadline_off(self):
        # Second wake at the lock prompt: no IdleHint transition fires
        # (already false), but ScreenSaver WakeUpScreen does -> restore
        # again and re-arm the deadline for another cycle.
        clock = [1000.0]
        client = FakeClient(make_state(make_keyboard()))
        controller = Controller(
            client, config_path=self.config_path,
            status_path=self.status_path, now_fn=lambda: clock[0],
            idle_delay_seconds=60,
        )
        config_mod.save_config(controller.config, self.config_path)
        controller.refresh_backend()
        controller.maybe_restore()
        controller.on_session_lock()
        controller.on_screensaver_wake()
        clock[0] = 1060.0
        self.assertTrue(controller.check_prompt_wake_deadline(screensaver_active=True))
        client.calls.clear()
        clock[0] = 1200.0
        self.assertIsNone(controller.on_screensaver_wake())
        self.assertIn(("apply_static", "kb-1", 0, 255, 0), client.calls)
        self.assertEqual(controller.prompt_wake_deadline, 1260.0)

    def test_power_save_transitions_drive_lights(self):
        # Mutter PowerSaveMode: 0 = display on, non-zero = blanked.
        # It transitions on every blank/wake at the lock prompt,
        # including wakes after the first, when no other signal fires.
        self.assertIsNone(self.controller.on_display_power_save_mode(0))
        self.assertEqual(self.client.calls, [])
        self.assertIsNone(self.controller.on_display_power_save_mode(3))
        self.assertEqual(self.client.calls, [("apply_none", "kb-1")])
        self.client.calls.clear()
        self.assertIsNone(self.controller.on_display_power_save_mode(3))
        self.assertEqual(self.client.calls, [])
        self.assertIsNone(self.controller.on_display_power_save_mode(0))
        self.assertIn(("apply_static", "kb-1", 0, 255, 0), self.client.calls)

    def test_lock_without_keyboard_is_safe(self):
        client = FakeClient(make_state())
        controller = self.make_controller(client)
        controller.refresh_backend()
        controller.on_session_lock()
        self.assertTrue(controller.session_locked)
        self.assertEqual(client.calls, [])
        # Unlock with no keyboard queues nothing and does not raise.
        self.assertIsNone(controller.on_session_unlock())
        self.assertFalse(controller.session_locked)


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
