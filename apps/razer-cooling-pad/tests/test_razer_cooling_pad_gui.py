from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parents[1]
GUI_PATH = SCRIPT_DIR / "src" / "razer_cooling_pad_gui.py"
MODULE_SPEC = importlib.util.spec_from_file_location(
    "razer_cooling_pad_gui", GUI_PATH
)
assert MODULE_SPEC is not None
assert MODULE_SPEC.loader is not None
gui = importlib.util.module_from_spec(MODULE_SPEC)
sys.modules[MODULE_SPEC.name] = gui
MODULE_SPEC.loader.exec_module(gui)


class FakeRunner:
    """Returns queued (returncode, payload) JSON replies, recording argv."""

    def __init__(self, responses: list[tuple[int, object]]):
        self._responses = list(responses)
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        if not self._responses:
            raise AssertionError(f"Unexpected backend invocation: {argv}")
        returncode, payload = self._responses.pop(0)
        stdout = payload if isinstance(payload, str) else json.dumps(payload)
        return subprocess.CompletedProcess(
            args=list(argv), returncode=returncode, stdout=stdout, stderr=""
        )


def make_client(responses):
    runner = FakeRunner(responses)
    client = gui.CoolingPadClient(base_dir=Path("/tmp/razer-cooling-pad"), runner=runner)
    return client, runner


class ClientCommandTests(unittest.TestCase):
    def test_probe_and_status_use_sibling_backends(self) -> None:
        client, runner = make_client(
            [
                (0, {"ok": True, "present": True}),
                (0, {"ok": True, "fanStatusKnown": True}),
                (0, {"ok": True, "padOff": False, "readings": []}),
            ]
        )
        self.assertTrue(client.probe()["ok"])
        self.assertTrue(client.fan_status()["ok"])
        self.assertTrue(client.thermal_status()["ok"])
        self.assertEqual(
            runner.calls[0][1:3],
            ["/tmp/razer-cooling-pad/razer_cooling_pad.py", "probe"],
        )
        self.assertEqual(runner.calls[1][2], "fan-status")
        self.assertEqual(runner.calls[2][2], "thermal-status")

    def test_apply_and_shutdown_delegate_to_wrapper(self) -> None:
        client, runner = make_client([(0, {"ok": True, "action": "apply"}), (0, {"ok": True})])
        self.assertTrue(client.apply_profile()["ok"])
        self.assertTrue(client.shutdown()["ok"])
        self.assertEqual(runner.calls[0][2], "apply")
        self.assertEqual(runner.calls[1][2], "shutdown")

    def test_one_shot_controls_clamp_and_pass_args(self) -> None:
        client, runner = make_client([(0, {"ok": True})] * 3)
        client.set_fan_percent(150)
        client.set_brightness_percent(-5)
        client.set_static_color(300, 12.4, 0)
        self.assertEqual(runner.calls[0][2:], ["set-fan-percent", "100"])
        self.assertEqual(runner.calls[1][2:], ["set-brightness-percent", "0"])
        self.assertEqual(runner.calls[2][2:], ["set-static-color", "255", "12", "0"])

    def test_status_uses_helper_status_command(self) -> None:
        client, runner = make_client([(0, {"ok": True, "brightnessPercent": 80})])
        self.assertEqual(client.status()["brightnessPercent"], 80)
        self.assertEqual(runner.calls[0][2], "status")

    def test_non_json_and_nonzero_exit_become_errors(self) -> None:
        client, _runner = make_client([(2, "not json")])
        payload = client.probe()
        self.assertFalse(payload["ok"])
        self.assertIn("valid JSON", str(payload["error"]))

        client, _runner = make_client([(1, {"ok": True, "error": "boom"})])
        payload = client.probe()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "boom")
        self.assertEqual(payload["exitCode"], 1)


class AsyncFetchTests(unittest.TestCase):
    def test_fetch_status_collects_all_payloads(self) -> None:
        client, _runner = make_client(
            [
                (0, {"ok": True, "present": True}),
                (0, {"ok": True, "percent": 20}),
                (0, {"ok": True, "padOff": False, "readings": []}),
                (0, {"ok": True, "brightnessPercent": 100}),
            ]
        )

        payloads = gui.fetch_status(client)

        self.assertEqual(set(payloads), {"probe", "fan", "thermal", "status"})
        self.assertTrue(all(payload["ok"] for payload in payloads.values()))

    def test_fetch_status_turns_backend_exception_into_error_payload(self) -> None:
        # Refresh runs on a worker thread; one failing backend call must
        # not lose the other payloads or crash the callback.
        client = gui.CoolingPadClient(
            base_dir=Path("/tmp/razer-cooling-pad"),
            runner=lambda argv: (_ for _ in ()).throw(RuntimeError("device busy"))
            if "thermal-status" in argv
            else subprocess.CompletedProcess(argv, 0, stdout='{"ok": true}', stderr=""),
        )

        payloads = gui.fetch_status(client)

        self.assertTrue(payloads["probe"]["ok"])
        self.assertFalse(payloads["thermal"]["ok"])
        self.assertIn("device busy", str(payloads["thermal"]["error"]))
        self.assertTrue(payloads["status"]["ok"])

    def test_default_runner_timeout_becomes_error_result(self) -> None:
        with mock.patch.object(
            gui.subprocess, "run", side_effect=subprocess.TimeoutExpired(cmd="x", timeout=30)
        ):
            completed = gui.default_runner(["python3", "helper.py", "probe"])

        self.assertEqual(completed.returncode, 124)
        self.assertIn("timed out", completed.stderr)
        payload = gui.parse_result("probe", completed)
        self.assertFalse(payload["ok"])


class TempWidgetHelperTests(unittest.TestCase):
    def test_bar_fraction_and_level(self) -> None:
        self.assertEqual(gui.bar_fraction(50), 0.5)
        self.assertEqual(gui.bar_fraction(150), 1.0)
        self.assertEqual(gui.bar_fraction(-5), 0.0)
        self.assertEqual(gui.temp_level(50, 80), "ok")
        self.assertEqual(gui.temp_level(75, 80), "warn")
        self.assertEqual(gui.temp_level(80, 80), "hot")
        self.assertEqual(gui.temp_level(95, None), "ok")

    def test_plot_area_leaves_room_for_axis_labels(self) -> None:
        self.assertEqual(gui.CHART_GRID_TEMPS, (0, 25, 50, 75, 100))
        left, right = gui.plot_area(400)
        self.assertEqual(left, gui.CHART_LEFT_PAD)
        self.assertEqual(right, 400 - gui.CHART_RIGHT_PAD)
        self.assertGreater(right, left)

    def test_chart_y_padded_keeps_extremes_inside(self) -> None:
        self.assertEqual(gui.chart_y_padded(100, 140), gui.CHART_TOP_PAD)
        self.assertEqual(gui.chart_y_padded(0, 140), 140 - gui.CHART_BOTTOM_PAD)
        self.assertLess(
            gui.chart_y_padded(100, 140), gui.chart_y_padded(0, 140)
        )

    def test_chart_y_inverts_scale(self) -> None:
        self.assertEqual(gui.chart_y(0, 100), 100)
        self.assertEqual(gui.chart_y(100, 100), 0)
        self.assertEqual(gui.chart_y(25, 200), 150)

    def test_temp_history_caps_and_tracks_series(self) -> None:
        history = gui.TempHistory(maxlen=3)
        reading = {"kind": "cpu", "label": "Tctl", "celsius": 50}
        for temp in (50, 51, 52, 53):
            history.add([{**reading, "celsius": temp}])
        self.assertEqual(len(history), 3)
        self.assertEqual(history.samples[-1]["cpu:Tctl"], 53.0)
        self.assertEqual(history.series_keys(), ["cpu:Tctl"])
        history.add("not-a-list")
        history.add([{"kind": "gpu", "label": "edge", "celsius": "hot"}])
        self.assertEqual(len(history), 3)

    def test_format_summary_one_line(self) -> None:
        summary = gui.format_summary(
            {"present": True},
            {"keepaliveActive": True, "fanStatusKnown": True, "percent": 20, "rpm": 1050},
            {"padOff": False},
            {"brightnessPercent": 100},
        )
        self.assertEqual(
            summary,
            "Detected: yes · Daemon: yes · Pad off: no · "
            "Fan: 20% (1050 RPM) · Brightness: 100%",
        )


class FormattingTests(unittest.TestCase):
    def test_error_message_prefers_errors_list(self) -> None:
        self.assertIsNone(gui.error_message({"ok": True}))
        self.assertEqual(
            gui.error_message({"ok": False, "errors": ["a", "b"]}), "a; b"
        )
        self.assertEqual(gui.error_message({"ok": False, "error": "x"}), "x")

    def test_current_value_helpers(self) -> None:
        fan_on = {"fanStatusKnown": True, "percent": 30, "keepaliveActive": True}
        thermal_on = {"percent": 0, "padOff": False}
        self.assertEqual(gui.current_fan_percent(fan_on, thermal_on), 30)
        # Unknown commanded value falls back to the actual (thermal) percent.
        self.assertEqual(
            gui.current_fan_percent({"fanStatusKnown": False}, {"percent": 20}),
            20,
        )
        self.assertIsNone(gui.current_fan_percent({}, {}))

        self.assertEqual(
            gui.current_brightness_percent({"brightnessPercent": 55}), 55
        )
        self.assertIsNone(gui.current_brightness_percent({"brightnessPercent": None}))
        self.assertIsNone(gui.current_brightness_percent({}))

        self.assertEqual(gui.current_color(fan_on, thermal_on), (0, 255, 0))
        self.assertEqual(
            gui.current_color(fan_on, {"padOff": True}), (255, 0, 0)
        )
        # A manual color override wins over the red/green state colors.
        fan_manual_color = {
            **fan_on,
            "manualColor": {"red": 0, "green": 0, "blue": 255},
        }
        self.assertEqual(gui.current_color(fan_manual_color, thermal_on), (0, 0, 255))
        self.assertEqual(
            gui.current_color(fan_manual_color, {"padOff": True}), (0, 0, 255)
        )
        # No daemon: last static color is not knowable (no readback).
        self.assertIsNone(
            gui.current_color({"keepaliveActive": False}, thermal_on)
        )

    def test_format_status_present_with_temps(self) -> None:
        lines = gui.format_status(
            {"present": True, "writable": True, "readable": True},
            {
                "fanStatusKnown": True,
                "percent": 20,
                "rpm": 1040,
                "keepaliveActive": True,
            },
            {
                "padOff": False,
                "readings": [
                    {"kind": "cpu", "label": "Tctl", "celsius": 55.0},
                    {"kind": "ssd", "label": "nvme0", "celsius": 41.5},
                ],
                "thresholds": {"cpu": 80, "gpu": 80, "ssd": 70},
            },
        )
        text = "\n".join(lines)
        self.assertIn("Pad detected (USB): yes", text)
        self.assertIn("Fan: 20% (1040 RPM)", text)
        self.assertIn("cpu Tctl: 55.0°C", text)
        self.assertIn("cpu 80°C", text)
        self.assertIn("Pad off: no", text)

    def test_format_status_includes_brightness_when_known(self) -> None:
        lines = gui.format_status(
            {"present": True},
            {"fanStatusKnown": True, "percent": 20, "rpm": 1050},
            {"padOff": False, "readings": []},
            {"brightnessPercent": 100},
        )
        self.assertIn("Brightness: 100%", "\n".join(lines))

    def test_format_status_absent_pad(self) -> None:
        lines = gui.format_status(
            {"present": False},
            {"keepaliveActive": False},
            {"padOff": True, "readings": []},
        )
        text = "\n".join(lines)
        self.assertIn("Pad detected (USB): no", text)
        self.assertIn("no sensors readable", text)
        self.assertIn("Pad off: yes", text)


class OffNotificationSettingsTests(unittest.TestCase):
    def test_clamp_settings(self) -> None:
        self.assertEqual(
            gui.clamp_off_notification_settings(30, 2, 90),
            {"delaySeconds": 30, "count": 2, "repeatSeconds": 90},
        )
        self.assertEqual(
            gui.clamp_off_notification_settings(99999, 0, -5),
            {
                "delaySeconds": gui.OFF_NOTIFICATION_MAX_DELAY_SECONDS,
                "count": 1,
                "repeatSeconds": 0,
            },
        )

    def test_current_settings_from_thermal_payload(self) -> None:
        self.assertIsNone(gui.current_off_notification_settings({}))
        self.assertIsNone(gui.current_off_notification_settings({"offNotification": "x"}))
        self.assertEqual(
            gui.current_off_notification_settings(
                {
                    "offNotification": {
                        "delaySeconds": 45,
                        "count": 0,
                        "repeatSeconds": "junk",
                    }
                }
            ),
            {"delaySeconds": 45, "count": 1, "repeatSeconds": 60},
        )

    def test_format_config_text(self) -> None:
        text = gui.format_off_notification_config(
            {"delaySeconds": 30, "count": 4, "repeatSeconds": 120}
        )
        self.assertIn("RAZER_COOLING_PAD_OFF_GRACE_SECONDS=30", text)
        self.assertIn("RAZER_COOLING_PAD_OFF_NOTIFICATION_COUNT=4", text)
        self.assertIn("RAZER_COOLING_PAD_OFF_NOTIFICATION_REPEAT_SECONDS=120", text)

    def test_write_settings_creates_config_file_without_backend(self) -> None:
        client, runner = make_client([])
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "razer-cooling-pad" / "off-notification.conf"
            payload = client.write_off_notification_settings(25, 3, 45, path=target)

            self.assertTrue(payload["ok"])
            self.assertEqual(
                payload["offNotification"],
                {"delaySeconds": 25, "count": 3, "repeatSeconds": 45},
            )
            self.assertEqual(payload["configPath"], str(target))
            text = target.read_text(encoding="utf-8")
            self.assertIn("RAZER_COOLING_PAD_OFF_GRACE_SECONDS=25", text)
            self.assertIn("RAZER_COOLING_PAD_OFF_NOTIFICATION_COUNT=3", text)
            self.assertIn("RAZER_COOLING_PAD_OFF_NOTIFICATION_REPEAT_SECONDS=45", text)
        self.assertEqual(runner.calls, [])

    def test_write_settings_default_path_uses_xdg_config_home(self) -> None:
        client, _runner = make_client([])
        with tempfile.TemporaryDirectory() as temp_dir:
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": temp_dir}, clear=True):
                payload = client.write_off_notification_settings(20, 3, 60)
                expected = (
                    Path(temp_dir)
                    / "razer-cooling-pad"
                    / "off-notification.conf"
                )
                self.assertEqual(payload["configPath"], str(expected))
                self.assertTrue(expected.is_file())


if __name__ == "__main__":
    unittest.main()
