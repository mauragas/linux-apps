from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parents[1]
HELPER_PATH = SCRIPT_DIR / "src" / "cooling-pad-hid.py"
MODULE_SPEC = importlib.util.spec_from_file_location("cooling_pad_hid", HELPER_PATH)
assert MODULE_SPEC is not None and MODULE_SPEC.loader is not None
cooling_pad_hid = importlib.util.module_from_spec(MODULE_SPEC)
sys.modules[MODULE_SPEC.name] = cooling_pad_hid
MODULE_SPEC.loader.exec_module(cooling_pad_hid)


class CoolingPadHidTests(unittest.TestCase):
    def test_run_profile_daemon_persists_state_and_runs_keepalive(self) -> None:
        with mock.patch.object(cooling_pad_hid, "write_keepalive_state") as write_keepalive_state, \
             mock.patch.object(cooling_pad_hid, "run_fan_keepalive", return_value=0) as run_fan_keepalive:
            exit_code = cooling_pad_hid.run_profile_daemon(15, 255, 0, 0)

        self.assertEqual(exit_code, 0)
        write_keepalive_state.assert_called_once_with(15, color=(255, 0, 0))
        run_fan_keepalive.assert_called_once_with()

    def test_send_razer_report_retries_busy_response_once(self) -> None:
        report = cooling_pad_hid.build_set_brightness_packet(255)
        busy_response = bytearray(cooling_pad_hid.REPORT_LEN)
        busy_response[1] = 0x01
        busy_response[7] = report[7]
        busy_response[8] = report[8]

        success_response = bytearray(cooling_pad_hid.REPORT_LEN)
        success_response[1] = cooling_pad_hid.RESPONSE_STATUS_SUCCESS
        success_response[7] = report[7]
        success_response[8] = report[8]

        with mock.patch.object(cooling_pad_hid, "set_feature_report") as set_feature_report, \
             mock.patch.object(cooling_pad_hid, "get_feature_report", side_effect=[busy_response, success_response]), \
             mock.patch.object(cooling_pad_hid, "time") as time_module:
            response = cooling_pad_hid.send_razer_report(10, report)

        self.assertEqual(response, success_response)
        self.assertEqual(set_feature_report.call_count, 2)
        time_module.sleep.assert_called_once()

    def test_write_keepalive_state_persists_profile_color(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": temp_dir}, clear=False):
                cooling_pad_hid.write_keepalive_state(15, color=(255, 0, 0))

                state = cooling_pad_hid.read_keepalive_state()

        self.assertIsNotNone(state)
        assert state is not None
        self.assertEqual(state["percent"], 15)
        self.assertEqual(state["color"], {"red": 255, "green": 0, "blue": 0})

    def test_release_keepalive_control_releases_fan_to_device_default(self) -> None:
        off_report = bytearray(b"off")
        with mock.patch.object(cooling_pad_hid, "build_off_packet", return_value=off_report), \
             mock.patch.object(cooling_pad_hid, "send_fan_report_once") as send_fan_report_once:
            cooling_pad_hid.release_keepalive_control({"percent": 15})

        send_fan_report_once.assert_called_once_with(off_report)

    def test_run_fan_keepalive_reapplies_color_after_reconnect(self) -> None:
        state = {"percent": 15, "color": {"red": 255, "green": 0, "blue": 0}}
        with mock.patch.object(cooling_pad_hid, "read_keepalive_state", side_effect=[state, state, None]), \
             mock.patch.object(cooling_pad_hid, "write_keepalive_pid"), \
             mock.patch.object(cooling_pad_hid, "remove_file"), \
             mock.patch.object(cooling_pad_hid, "time") as time_module, \
             mock.patch.object(cooling_pad_hid, "find_cooling_pad_device", side_effect=[
                 {"present": False},
                 {"present": True, "hidrawPath": "/dev/hidraw8"},
             ]), \
             mock.patch.object(cooling_pad_hid, "write_static_color", return_value={"ok": True}) as write_static_color, \
             mock.patch.object(cooling_pad_hid, "send_fan_report_once", side_effect=[OSError("disconnected"), 91]), \
             mock.patch.object(cooling_pad_hid, "run_pad_watch_tick"), \
             mock.patch.object(cooling_pad_hid, "release_keepalive_control"):
            time_module.sleep.return_value = None

            exit_code = cooling_pad_hid.run_fan_keepalive()

        self.assertEqual(exit_code, 0)
        write_static_color.assert_called_once_with(255, 0, 0)

    def test_run_fan_keepalive_send_failure_does_not_rewrite_red(self) -> None:
        # Regression (stuck red after a speed change): when a fan-curve
        # write transiently fails (device contention during a manual
        # speed change), the keepalive must not drop the device identity.
        # Dropping it made the next iteration rewrite the state-file red
        # while the watcher's applied-color cache still held green for
        # the unchanged identity, so green was never re-asserted.
        state = {"percent": 15, "color": {"red": 255, "green": 0, "blue": 0}}
        device = {
            "present": True,
            "hidrawPath": "/dev/hidraw7",
            "usbDevicePath": "/dev/bus/usb/005/014",
        }
        applied_seen: list[object] = []

        def fake_tick(watch_state, _info) -> None:
            applied_seen.append(watch_state.applied_color)
            watch_state.applied_color = (0, 255, 0)

        with mock.patch.object(cooling_pad_hid, "read_keepalive_state", side_effect=[state, state, state, None]), \
             mock.patch.object(cooling_pad_hid, "write_keepalive_pid"), \
             mock.patch.object(cooling_pad_hid, "remove_file"), \
             mock.patch.object(cooling_pad_hid, "time") as time_module, \
             mock.patch.object(cooling_pad_hid, "find_cooling_pad_device", return_value=device), \
             mock.patch.object(cooling_pad_hid, "write_static_color", return_value={"ok": True}) as write_static_color, \
             mock.patch.object(cooling_pad_hid, "send_fan_report_once", side_effect=[91, OSError("busy"), 91]), \
             mock.patch.object(cooling_pad_hid, "run_pad_watch_tick", side_effect=fake_tick), \
             mock.patch.object(cooling_pad_hid, "release_keepalive_control"):
            time_module.sleep.return_value = None

            exit_code = cooling_pad_hid.run_fan_keepalive()

        self.assertEqual(exit_code, 0)
        write_static_color.assert_called_once_with(255, 0, 0)
        self.assertEqual(applied_seen, [None, (0, 255, 0), (0, 255, 0)])

    def test_write_percent_zero_does_not_stop_running_keepalive(self) -> None:
        # Regression: set-fan-percent 0 used to SIGTERM the keepalive pid,
        # which is the systemd service main process; a clean exit is never
        # restarted (Restart=on-failure), permanently losing the watcher.
        info = {"present": True, "fanWritable": True}
        settled = {
            "fanStatusKnown": True,
            "rpm": 0,
            "percent": 0,
            "reportCode": 16,
            "rawRpmValue": 0,
            "subVersion": 1,
            "curveId": 5,
        }
        with mock.patch.object(cooling_pad_hid, "find_cooling_pad_device", return_value=info), \
             mock.patch.object(cooling_pad_hid, "read_keepalive_pid", return_value=4242), \
             mock.patch.object(cooling_pad_hid, "stop_fan_keepalive") as stop_keepalive, \
             mock.patch.object(cooling_pad_hid, "send_fan_report_once") as send_report, \
             mock.patch.object(cooling_pad_hid, "read_settled_direct_fan_status", return_value=settled), \
             mock.patch.object(cooling_pad_hid.time, "sleep"):
            result = cooling_pad_hid.write_percent(0)

        stop_keepalive.assert_not_called()
        send_report.assert_called_once()
        self.assertTrue(result["ok"])


if __name__ == "__main__":
    unittest.main()
