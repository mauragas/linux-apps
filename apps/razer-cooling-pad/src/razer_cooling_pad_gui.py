#!/usr/bin/env python3
"""Razer Cooling Pad: GTK4/libadwaita status and actions panel.

Thin GUI over the existing CLI backends that live next to this file
(installed together in ~/.local/lib/razer-cooling-pad/):

- ``razer_cooling_pad.py`` -- wrapper: ``apply`` / ``shutdown`` / ``probe``
- ``cooling-pad-hid.py`` -- helper: ``fan-status`` / ``thermal-status`` and
  the one-shot ``set-fan-percent`` / ``set-brightness-percent`` /
  ``set-static-color`` commands

The off-notification settings (delay / count / repeat interval for the
"pad is off" alert) are the one config exception: this GUI writes them to
an XDG config file that the daemon reads live on every watch tick; the
daemon's other tunables are not edited here.
While the profile daemon runs, manual fan % and manual static color stick
as overrides (thermal boost still floors the fan at 30% under sustained
heat); with no override the daemon drives 20%/30% and the red-off /
green-on LED state colors. Backend calls can take seconds (device
retries/contention), so they run on worker threads and never block the
GTK main loop.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

APP_ID = "io.github.mauragas.razer-cooling-pad"
WRAPPER_NAME = "razer_cooling_pad.py"
HELPER_NAME = "cooling-pad-hid.py"
JsonDict = dict[str, object]
Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]

try:  # GUI toolkit is optional for the (testable) backend logic below.
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

    HAVE_GUI = True
except Exception:  # noqa: BLE001 - fall back to CLI error in main()
    Adw = None  # type: ignore[assignment]
    Gdk = None  # type: ignore[assignment]
    GLib = None  # type: ignore[assignment]
    Gtk = None  # type: ignore[assignment]
    HAVE_GUI = False

# Mirrors PAD_OFF_RGB / PAD_ON_RGB in cooling-pad-hid.py: while the daemon
# runs, the watcher drives the LEDs to exactly these colors, and there is
# no protocol readback for the current static color.
PAD_OFF_RGB = (255, 0, 0)
PAD_ON_RGB = (0, 255, 0)
# Matches the daemon's own watch poll (WATCH_POLL_SECONDS in the helper).
AUTO_REFRESH_SECONDS = 5

# "Pad is off" notification settings: defaults and GUI ranges mirror
# OFF_NOTIFICATION_DEFAULTS / resolve_off_notification_settings() in
# cooling-pad-hid.py. The daemon reads the config file below live, so
# applying here takes effect without a service restart; RAZER_COOLING_PAD_*
# environment variables still override the file.
OFF_NOTIFICATION_DEFAULTS = {"delaySeconds": 20, "count": 3, "repeatSeconds": 60}
OFF_NOTIFICATION_MAX_DELAY_SECONDS = 3600
OFF_NOTIFICATION_MAX_COUNT = 20
OFF_NOTIFICATION_MAX_REPEAT_SECONDS = 3600
OFF_NOTIFICATION_CONFIG_BASENAME = "off-notification.conf"


# Backend calls normally finish in well under a second, but device
# retries under contention can stretch individual commands to several
# seconds. Bound them so a wedged helper cannot hang a worker thread
# (and, historically, the whole UI) forever.
BACKEND_TIMEOUT_SECONDS = 30


def default_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            argv, capture_output=True, text=True, check=False,
            timeout=BACKEND_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(
            argv, 124, stdout="",
            stderr=f"Command timed out after {BACKEND_TIMEOUT_SECONDS}s.",
        )


def parse_result(
    command: str, completed: subprocess.CompletedProcess[str]
) -> JsonDict:
    """Parse a backend JSON reply, mirroring razer_cooling_pad.py."""
    stdout = completed.stdout.strip()
    stderr = completed.stderr.strip()
    payload: JsonDict
    if not stdout:
        payload = {
            "ok": False,
            "error": stderr or f"Command {command} returned no JSON output.",
        }
    else:
        try:
            parsed = json.loads(stdout)
        except json.JSONDecodeError:
            payload = {
                "ok": False,
                "error": f"Command {command} did not return valid JSON.",
                "stdout": stdout,
            }
        else:
            payload = parsed if isinstance(parsed, dict) else {
                "ok": False,
                "error": f"Command {command} returned unexpected JSON data.",
            }

    if completed.returncode != 0:
        payload = {
            **payload,
            "ok": False,
            "error": str(
                payload.get("error")
                or stderr
                or stdout
                or f"Command {command} failed."
            ),
        }
    payload.setdefault("exitCode", completed.returncode)
    return payload


def error_message(payload: JsonDict) -> str | None:
    if payload.get("ok") is True:
        return None
    errors = payload.get("errors")
    if isinstance(errors, list) and errors:
        return "; ".join(str(item) for item in errors)
    error = payload.get("error")
    return str(error) if error else "Unknown error."


def clamp_percent(value: float) -> int:
    return max(0, min(100, round(value)))


def clamp_byte(value: float) -> int:
    return max(0, min(255, round(value)))


def _clamped_setting(value: object, default: int, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return max(minimum, min(maximum, round(value)))


def clamp_off_notification_settings(
    delay_seconds: float, count: float, repeat_seconds: float
) -> dict[str, int]:
    """Validate GUI off-notification values into the daemon's setting dict."""
    return {
        "delaySeconds": _clamped_setting(
            delay_seconds,
            OFF_NOTIFICATION_DEFAULTS["delaySeconds"],
            0,
            OFF_NOTIFICATION_MAX_DELAY_SECONDS,
        ),
        "count": _clamped_setting(
            count, OFF_NOTIFICATION_DEFAULTS["count"], 1, OFF_NOTIFICATION_MAX_COUNT
        ),
        "repeatSeconds": _clamped_setting(
            repeat_seconds,
            OFF_NOTIFICATION_DEFAULTS["repeatSeconds"],
            0,
            OFF_NOTIFICATION_MAX_REPEAT_SECONDS,
        ),
    }


def current_off_notification_settings(thermal_status: JsonDict) -> dict[str, int] | None:
    """Resolved off-notification settings from a thermal-status payload."""
    raw = thermal_status.get("offNotification")
    if not isinstance(raw, dict):
        return None
    return {
        "delaySeconds": _clamped_setting(
            raw.get("delaySeconds"),
            OFF_NOTIFICATION_DEFAULTS["delaySeconds"],
            0,
            OFF_NOTIFICATION_MAX_DELAY_SECONDS,
        ),
        "count": _clamped_setting(
            raw.get("count"),
            OFF_NOTIFICATION_DEFAULTS["count"],
            1,
            OFF_NOTIFICATION_MAX_COUNT,
        ),
        "repeatSeconds": _clamped_setting(
            raw.get("repeatSeconds"),
            OFF_NOTIFICATION_DEFAULTS["repeatSeconds"],
            0,
            OFF_NOTIFICATION_MAX_REPEAT_SECONDS,
        ),
    }


def format_off_notification_config(settings: dict[str, int]) -> str:
    """Config file text the daemon parses (env-var names as keys)."""
    clamped = clamp_off_notification_settings(
        settings.get("delaySeconds", OFF_NOTIFICATION_DEFAULTS["delaySeconds"]),
        settings.get("count", OFF_NOTIFICATION_DEFAULTS["count"]),
        settings.get("repeatSeconds", OFF_NOTIFICATION_DEFAULTS["repeatSeconds"]),
    )
    return (
        "# Razer Cooling Pad off-notification settings (written by the GUI).\n"
        "# The daemon reads this file live; RAZER_COOLING_PAD_* environment\n"
        "# variables (e.g. a systemd drop-in) override these values.\n"
        f"RAZER_COOLING_PAD_OFF_GRACE_SECONDS={clamped['delaySeconds']}\n"
        f"RAZER_COOLING_PAD_OFF_NOTIFICATION_COUNT={clamped['count']}\n"
        f"RAZER_COOLING_PAD_OFF_NOTIFICATION_REPEAT_SECONDS={clamped['repeatSeconds']}\n"
    )


def off_notification_config_path() -> Path:
    config_home = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(config_home) / "razer-cooling-pad" / OFF_NOTIFICATION_CONFIG_BASENAME


@dataclass(frozen=True)
class CoolingPadClient:
    """Calls the wrapper/helper CLIs that sit next to this file."""

    base_dir: Path | None = None
    runner: Runner = default_runner

    def __post_init__(self) -> None:
        if self.base_dir is None:
            object.__setattr__(
                self, "base_dir", Path(__file__).resolve().parent
            )

    @property
    def wrapper_path(self) -> Path:
        assert self.base_dir is not None
        return self.base_dir / WRAPPER_NAME

    @property
    def helper_path(self) -> Path:
        assert self.base_dir is not None
        return self.base_dir / HELPER_NAME

    def _invoke(self, script: Path, command: str, *args: object) -> JsonDict:
        argv = [
            sys.executable,
            str(script),
            command,
            *(str(arg) for arg in args),
        ]
        return parse_result(command, self.runner(argv))

    def probe(self) -> JsonDict:
        return self._invoke(self.wrapper_path, "probe")

    def fan_status(self) -> JsonDict:
        return self._invoke(self.helper_path, "fan-status")

    def thermal_status(self) -> JsonDict:
        return self._invoke(self.helper_path, "thermal-status")

    def status(self) -> JsonDict:
        return self._invoke(self.helper_path, "status")

    def apply_profile(self) -> JsonDict:
        return self._invoke(self.wrapper_path, "apply")

    def shutdown(self) -> JsonDict:
        return self._invoke(self.wrapper_path, "shutdown")

    def set_fan_percent(self, percent: float) -> JsonDict:
        return self._invoke(
            self.helper_path, "set-fan-percent", clamp_percent(percent)
        )

    def set_brightness_percent(self, percent: float) -> JsonDict:
        return self._invoke(
            self.helper_path, "set-brightness-percent", clamp_percent(percent)
        )

    def set_static_color(self, red: float, green: float, blue: float) -> JsonDict:
        return self._invoke(
            self.helper_path,
            "set-static-color",
            clamp_byte(red),
            clamp_byte(green),
            clamp_byte(blue),
        )

    def write_off_notification_settings(
        self,
        delay_seconds: float,
        count: float,
        repeat_seconds: float,
        *,
        path: Path | None = None,
    ) -> JsonDict:
        """Persist off-notification settings to the daemon's config file.

        The daemon re-reads the file on every watch tick, so this takes
        effect live and survives future logins; no helper subprocess (and
        no device access) is involved.
        """
        settings = clamp_off_notification_settings(delay_seconds, count, repeat_seconds)
        target = path or off_notification_config_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(format_off_notification_config(settings), encoding="utf-8")
        return {"ok": True, "offNotification": settings, "configPath": str(target)}


def _safe_payload(work: Callable[[], JsonDict]) -> JsonDict:
    try:
        return work()
    except Exception as exc:  # noqa: BLE001 - surface as a backend error payload
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def fetch_status(client: CoolingPadClient) -> dict[str, JsonDict]:
    """All read-only backend payloads for one refresh (worker-thread safe)."""
    return {
        "probe": _safe_payload(client.probe),
        "fan": _safe_payload(client.fan_status),
        "thermal": _safe_payload(client.thermal_status),
        "status": _safe_payload(client.status),
    }


def _yes_no(value: object) -> str:
    return "yes" if value is True else "no"


def _percent_or_none(payload: JsonDict) -> int | None:
    value = payload.get("percent")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return clamp_percent(value)


def current_fan_percent(fan_status: JsonDict, thermal_status: JsonDict) -> int | None:
    """Commanded fan % from fan-status, falling back to the actual %."""
    if fan_status.get("fanStatusKnown") is True:
        percent = _percent_or_none(fan_status)
        if percent is not None:
            return percent
    return _percent_or_none(thermal_status)


def current_brightness_percent(status: JsonDict) -> int | None:
    """Brightness % read back by the helper's ``status`` command."""
    value = status.get("brightnessPercent")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return clamp_percent(value)


def current_color(fan_status: JsonDict, thermal_status: JsonDict) -> tuple[int, int, int] | None:
    """LED color the daemon watcher is currently driving, if it is running.

    The protocol has no static-color readback; while the keepalive daemon
    runs the watcher sets PAD_OFF_RGB when the pad is off and PAD_ON_RGB
    while the fan runs, so that state is the current color -- unless a
    manual set-static-color override (reported as manualColor in
    fan-status) is driving a custom color instead. With no daemon
    the last one-shot color is unknowable from here (None = leave picker).
    """
    if fan_status.get("keepaliveActive") is not True:
        return None
    manual_color = fan_status.get("manualColor")
    if isinstance(manual_color, dict):
        try:
            return (
                clamp_byte(manual_color["red"]),
                clamp_byte(manual_color["green"]),
                clamp_byte(manual_color["blue"]),
            )
        except (KeyError, TypeError, ValueError):
            pass
    if thermal_status.get("padOff") is True:
        return PAD_OFF_RGB
    if thermal_status.get("padOff") is False:
        return PAD_ON_RGB
    return None


TEMP_CHART_MAX_C = 100.0
TEMP_CHART_MAX_SAMPLES = 60
TEMP_WARN_MARGIN_C = 10.0
KIND_COLORS: dict[str, tuple[float, float, float]] = {
    "cpu": (1.0, 0.55, 0.25),
    "gpu": (0.30, 0.65, 1.0),
    "ssd": (0.20, 0.85, 0.45),
}
DEFAULT_KIND_COLOR = (0.75, 0.75, 0.75)


def kind_color(kind: str) -> tuple[float, float, float]:
    return KIND_COLORS.get(kind, DEFAULT_KIND_COLOR)


def bar_fraction(celsius: float) -> float:
    return max(0.0, min(1.0, celsius / TEMP_CHART_MAX_C))


def temp_level(celsius: float, threshold: float | None) -> str:
    """CSS level class suffix: ok / warn (within margin) / hot (at limit)."""
    if threshold is None:
        return "ok"
    if celsius >= threshold:
        return "hot"
    if celsius >= threshold - TEMP_WARN_MARGIN_C:
        return "warn"
    return "ok"


def chart_y(celsius: float, height: float) -> float:
    return height * (1.0 - bar_fraction(celsius))


CHART_TOP_PAD = 9
CHART_BOTTOM_PAD = 9


def chart_y_padded(celsius: float, height: float) -> float:
    """chart_y inset by top/bottom pads so 0/100 labels are not clipped."""
    top = float(CHART_TOP_PAD)
    bottom = max(top + 1.0, height - CHART_BOTTOM_PAD)
    return bottom - bar_fraction(celsius) * (bottom - top)


# Y-axis labels drawn at the left of the chart, over this padding.
CHART_GRID_TEMPS = (0, 25, 50, 75, 100)
CHART_LEFT_PAD = 36
CHART_RIGHT_PAD = 4


def plot_area(width: int) -> tuple[float, float]:
    """(x0, x1) of the drawable plot inside the chart widget."""
    return float(CHART_LEFT_PAD), float(max(CHART_LEFT_PAD + 1, width - CHART_RIGHT_PAD))


@dataclass
class TempHistory:
    """Rolling temperature samples for the live chart (one per refresh)."""

    maxlen: int = TEMP_CHART_MAX_SAMPLES
    samples: deque[dict[str, float]] = field(init=False, default_factory=deque)

    def __post_init__(self) -> None:
        self.samples = deque(maxlen=self.maxlen)

    def __len__(self) -> int:
        return len(self.samples)

    def add(self, readings: object) -> None:
        if not isinstance(readings, list):
            return
        sample: dict[str, float] = {}
        for reading in readings:
            if not isinstance(reading, dict):
                continue
            celsius = reading.get("celsius")
            if isinstance(celsius, bool) or not isinstance(celsius, (int, float)):
                continue
            kind = str(reading.get("kind") or "temp")
            label = str(reading.get("label") or kind)
            sample[f"{kind}:{label}"] = float(celsius)
        if sample:
            self.samples.append(sample)

    def series_keys(self) -> list[str]:
        keys: list[str] = []
        for sample in self.samples:
            for key in sample:
                if key not in keys:
                    keys.append(key)
        return keys


def format_summary(
    probe: JsonDict,
    fan_status: JsonDict,
    thermal_status: JsonDict,
    status: JsonDict | None = None,
) -> str:
    """One-line status summary shown above the temperature widgets."""
    parts = [
        f"Detected: {_yes_no(probe.get('present') is True)}",
        f"Daemon: {_yes_no(fan_status.get('keepaliveActive') is True)}",
        f"Pad off: {_yes_no(thermal_status.get('padOff') is True)}",
    ]
    if fan_status.get("fanStatusKnown") is True:
        parts.append(
            f"Fan: {fan_status.get('percent')}% ({fan_status.get('rpm')} RPM)"
        )
    brightness = (
        current_brightness_percent(status) if isinstance(status, dict) else None
    )
    if brightness is not None:
        parts.append(f"Brightness: {brightness}%")
    return " · ".join(parts)


def format_status(
    probe: JsonDict,
    fan_status: JsonDict,
    thermal_status: JsonDict,
    status: JsonDict | None = None,
) -> list[str]:
    """Human-readable status lines from the three status payloads."""
    lines: list[str] = []

    present = probe.get("present") is True
    lines.append(f"Pad detected (USB): {_yes_no(present)}")
    if present:
        lines.append(
            "HID access (writable / readable): "
            f"{_yes_no(probe.get('writable'))} / {_yes_no(probe.get('readable'))}"
        )

    if fan_status.get("fanStatusKnown") is True:
        lines.append(
            "Fan: "
            f"{fan_status.get('percent')}% ({fan_status.get('rpm')} RPM)"
        )
    elif present:
        lines.append(f"Fan status unknown: {fan_status.get('fanReadError') or fan_status.get('error') or 'unavailable'}")

    lines.append(
        f"Profile daemon (keepalive): {_yes_no(fan_status.get('keepaliveActive'))}"
    )

    brightness = (
        current_brightness_percent(status) if isinstance(status, dict) else None
    )
    if brightness is not None:
        lines.append(f"Brightness: {brightness}%")

    readings = thermal_status.get("readings")
    if isinstance(readings, list) and readings:
        lines.append("Temperatures:")
        for reading in readings:
            if isinstance(reading, dict):
                lines.append(
                    f"  {reading.get('kind', '?')} {reading.get('label', '')}: "
                    f"{reading.get('celsius')}°C"
                )
        thresholds = thermal_status.get("thresholds")
        if isinstance(thresholds, dict):
            lines.append(
                "Overheat thresholds (pad off): "
                + ", ".join(
                    f"{kind} {value}°C" for kind, value in thresholds.items()
                )
            )
    else:
        lines.append("Temperatures: no sensors readable")

    lines.append(
        "Pad off: "
        + ("yes" if thermal_status.get("padOff") is True else "no")
    )
    return lines


def build_window(client: CoolingPadClient) -> object:
    """Build the GTK window. Caller must have HAVE_GUI checked."""
    window = Adw.ApplicationWindow(title="Razer Cooling Pad")
    # Width fixed, height natural: the window hugs its content instead of
    # stretching the chart area to fill an oversized default height.
    window.set_default_size(520, -1)

    # Normal window chrome: header bar with title and window buttons
    # (minimize/maximize/close), like mouse-control's main window.
    toolbar = Adw.ToolbarView()
    header_bar = Adw.HeaderBar()
    header_bar.set_decoration_layout(":minimize,maximize,close")
    toolbar.add_top_bar(header_bar)
    window.set_content(toolbar)

    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    content.set_margin_top(12)
    content.set_margin_bottom(12)
    content.set_margin_start(12)
    content.set_margin_end(12)
    toolbar.set_content(content)

    refresh_button = Gtk.Button(label="Refresh")
    header_bar.pack_end(refresh_button)

    css = Gtk.CssProvider()
    css.load_from_data(
        b"""
        progressbar.temp-ok progress { background-color: #33d17a; }
        progressbar.temp-warn progress { background-color: #f5c211; }
        progressbar.temp-hot progress { background-color: #e01b24; }
        progressbar trough { min-height: 10px; border-radius: 5px; }
        """
    )
    display = Gdk.Display.get_default()
    if display is not None:
        Gtk.StyleContext.add_provider_for_display(
            display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    summary_label = Gtk.Label(label="Loading…")
    summary_label.set_xalign(0)
    summary_label.set_wrap(True)
    content.append(summary_label)

    temps_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    content.append(temps_box)

    history = TempHistory()
    last_thresholds: dict[str, float] = {}

    def draw_chart(
        _area: Gtk.DrawingArea, ctx: object, width: int, height: int, _user_data: object = None
    ) -> None:
        plot_left, plot_right = plot_area(width)
        plot_width = plot_right - plot_left
        # Plot background so the chart area reads as a diagram, not empty space.
        ctx.set_source_rgba(0.5, 0.5, 0.5, 0.10)
        ctx.rectangle(plot_left, 0, plot_width, height)
        ctx.fill()
        # Gridlines every 25 degrees, with temperature labels on the left.
        ctx.set_line_width(1)
        ctx.set_source_rgba(0.5, 0.5, 0.5, 0.25)
        for temp in CHART_GRID_TEMPS:
            y = chart_y_padded(temp, height)
            ctx.move_to(plot_left, y)
            ctx.line_to(plot_right, y)
            ctx.stroke()
        ctx.set_font_size(10)
        ctx.select_font_face("Sans", 0, 0)
        ctx.set_source_rgba(0.65, 0.65, 0.65, 0.95)
        for temp in CHART_GRID_TEMPS:
            y = chart_y_padded(temp, height)
            label = f"{temp}°"
            extents = ctx.text_extents(label)
            ctx.move_to(plot_left - 5 - extents.width, y + extents.height / 2)
            ctx.show_text(label)
        # Dashed overheat thresholds.
        ctx.set_source_rgba(0.9, 0.3, 0.3, 0.7)
        ctx.set_dash([4, 4])
        for value in sorted(set(last_thresholds.values())):
            y = chart_y_padded(value, height)
            ctx.move_to(plot_left, y)
            ctx.line_to(plot_right, y)
            ctx.stroke()
        ctx.set_dash([])
        # One polyline per sensor series, latest sample at the right edge.
        samples = list(history.samples)
        if not samples or width <= 0:
            return
        step = plot_width / max(TEMP_CHART_MAX_SAMPLES - 1, 1)
        series_x0 = plot_right - step * (len(samples) - 1)
        kind_seen: dict[str, int] = {}
        for key in history.series_keys():
            kind = key.split(":", 1)[0]
            occurrence = kind_seen.get(kind, 0)
            kind_seen[kind] = occurrence + 1
            red, green, blue = kind_color(kind)
            alpha = 1.0 if occurrence == 0 else 0.55
            ctx.set_source_rgba(red, green, blue, alpha)
            ctx.set_line_width(2)
            started = False
            for index, sample in enumerate(samples):
                value = sample.get(key)
                if value is None:
                    started = False
                    continue
                x = series_x0 + index * step
                y = chart_y_padded(value, height)
                if started:
                    ctx.line_to(x, y)
                else:
                    ctx.move_to(x, y)
                    started = True
            ctx.stroke()

    chart = Gtk.DrawingArea()
    chart.set_size_request(-1, 140)
    chart.set_vexpand(False)
    chart.set_valign(Gtk.Align.START)
    chart.set_draw_func(draw_chart, None)
    content.append(chart)

    legend = Gtk.Label(
        label=(
            '<span color="#ff8c40">● CPU</span>  '
            '<span color="#4da6ff">● GPU</span>  '
            '<span color="#33d98c">● SSD</span>'
        ),
        use_markup=True,
    )
    legend.set_xalign(0)
    content.append(legend)

    def update_temps(thermal: JsonDict) -> None:
        while True:
            child = temps_box.get_first_child()
            if child is None:
                break
            temps_box.remove(child)

        thresholds = thermal.get("thresholds")
        if isinstance(thresholds, dict):
            last_thresholds.clear()
            for kind, value in thresholds.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    last_thresholds[str(kind)] = float(value)

        readings = thermal.get("readings")
        if not isinstance(readings, list) or not readings:
            temps_box.append(Gtk.Label(label="No temperature sensors readable"))
            return

        for reading in readings:
            if not isinstance(reading, dict):
                continue
            celsius = reading.get("celsius")
            if isinstance(celsius, bool) or not isinstance(celsius, (int, float)):
                continue
            kind = str(reading.get("kind") or "temp")
            label = str(reading.get("label") or kind)
            threshold = last_thresholds.get(kind)

            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            name = Gtk.Label(label=f"{kind.upper()} {label}")
            name.set_width_chars(14)
            name.set_xalign(0)
            row.append(name)

            bar = Gtk.ProgressBar()
            bar.set_hexpand(True)
            bar.set_fraction(bar_fraction(float(celsius)))
            bar.add_css_class(f"temp-{temp_level(float(celsius), threshold)}")
            row.append(bar)

            value_text = f"{float(celsius):.1f}°C"
            if threshold is not None:
                shown = int(threshold) if threshold == int(threshold) else threshold
                value_text += f" / {shown}°C"
            value = Gtk.Label(label=value_text)
            value.set_width_chars(14)
            value.set_xalign(0)
            row.append(value)
            temps_box.append(row)

    result_label = Gtk.Label(label="")
    result_label.set_xalign(0)
    result_label.set_wrap(True)
    content.append(result_label)

    def show_result(prefix: str, payload: JsonDict) -> None:
        message = error_message(payload)
        if message is None:
            result_label.set_text(f"{prefix}: OK")
        else:
            result_label.set_text(f"{prefix}: {message}")

    # Controls the user has edited since the last refresh/apply are not
    # overwritten by auto-refresh; applying (or Apply/Shutdown) clears this.
    dirty = {
        "fan": False,
        "brightness": False,
        "color": False,
        "off_notification": False,
    }
    updating = {"active": False}

    def set_scale(scale: Gtk.Scale, key: str, value: int | None) -> None:
        if value is None or dirty[key]:
            return
        updating["active"] = True
        try:
            scale.set_value(value)
        finally:
            updating["active"] = False

    # Backend subprocesses can take seconds (helper verify loops and
    # hidraw retries under contention with the daemon). Never run them
    # on the GTK main thread: clicking Apply used to freeze the window
    # for the whole action + refresh sequence. Workers only fetch data;
    # every widget mutation happens in GLib idle callbacks below.
    in_flight = {"refresh": False, "action": False}
    action_buttons: list[Gtk.Button] = []

    def run_async(work: Callable[[], object], done: Callable[[object], object]) -> None:
        def _worker() -> None:
            try:
                result = work()
            except Exception as exc:  # noqa: BLE001 - delivered as an error payload
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            GLib.idle_add(done, result)

        threading.Thread(target=_worker, daemon=True).start()

    def apply_status(payloads: JsonDict) -> None:
        probe = payloads.get("probe") or {}
        fan = payloads.get("fan") or {}
        thermal = payloads.get("thermal") or {}
        status = payloads.get("status") or {}
        first_error = (
            error_message(probe)
            or (
                error_message(thermal)
                if thermal.get("padOff") is not True
                and not thermal.get("readings")
                and thermal.get("error")
                else None
            )
        )
        summary_label.set_text(format_summary(probe, fan, thermal, status))
        update_temps(thermal)
        history.add(thermal.get("readings"))
        chart.queue_draw()
        if first_error:
            result_label.set_text(first_error)

        # Seed controls with current device values (unless user-edited).
        set_scale(fan_scale, "fan", current_fan_percent(fan, thermal))
        set_scale(
            brightness_scale,
            "brightness",
            current_brightness_percent(status),
        )
        color = current_color(fan, thermal)
        if color is not None and not dirty["color"]:
            updating["active"] = True
            try:
                rgba = Gdk.RGBA()
                rgba.red = color[0] / 255
                rgba.green = color[1] / 255
                rgba.blue = color[2] / 255
                rgba.alpha = 1.0
                color_button.set_rgba(rgba)
            finally:
                updating["active"] = False

        # Seed off-notification spins with the daemon's resolved settings
        # (thermal-status reports config file + environment overrides),
        # unless the user has edited them since the last refresh/apply.
        off_settings = current_off_notification_settings(thermal)
        if off_settings is not None and not dirty["off_notification"]:
            updating["active"] = True
            try:
                for setting_key, spin in off_notification_spins.items():
                    spin.set_value(off_settings[setting_key])
            finally:
                updating["active"] = False

    def refresh(_button: Gtk.Button | None = None) -> None:
        # Coalesce overlapping polls (auto-refresh every 5s, the Refresh
        # button, and the refresh chained after an action): at most one
        # fetch, and never while an action is using the device.
        if in_flight["refresh"] or in_flight["action"]:
            return
        in_flight["refresh"] = True

        def _done(payloads: object) -> bool:
            in_flight["refresh"] = False
            if isinstance(payloads, dict):
                apply_status(payloads)
            return False

        run_async(lambda: fetch_status(client), _done)

    def run_action(
        prefix: str,
        work: Callable[[], JsonDict],
        *,
        clear_all_dirty: bool = False,
    ) -> None:
        if in_flight["action"]:
            return
        in_flight["action"] = True
        result_label.set_text(f"{prefix}: working…")
        for button in action_buttons:
            button.set_sensitive(False)

        def _done(payload: object) -> bool:
            in_flight["action"] = False
            for button in action_buttons:
                button.set_sensitive(True)
            if not isinstance(payload, dict):
                payload = {"ok": False, "error": "Backend returned no result."}
            show_result(prefix, payload)
            if clear_all_dirty:
                for key in dirty:
                    dirty[key] = False
            refresh()
            return False

        run_async(work, _done)

    refresh_button.connect("clicked", refresh)

    def run_profile_action(prefix: str, action: Callable[[], JsonDict]) -> None:
        run_action(prefix, action, clear_all_dirty=True)

    actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    apply_button = Gtk.Button(label="Apply default profile")
    apply_button.connect(
        "clicked",
        lambda _b: run_profile_action("Apply", client.apply_profile),
    )
    shutdown_button = Gtk.Button(label="Shutdown")
    shutdown_button.connect(
        "clicked",
        lambda _b: run_profile_action("Shutdown", client.shutdown),
    )
    action_buttons.extend([apply_button, shutdown_button])
    actions.append(apply_button)
    actions.append(shutdown_button)
    content.append(actions)

    content.append(
        Gtk.Label(
            label=(
                "Manual fan % and color stick as overrides while the "
                "daemon runs (heat still floors the fan at 30%); without "
                "them the daemon drives 20 / 30% and red-off / green-on. "
                "Apply default profile restores the defaults."
            ),
            wrap=True,
        )
    )

    def scale_row(
        label_text: str, key: str, action: Callable[[int], JsonDict]
    ) -> tuple[Gtk.Box, Gtk.Scale]:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.append(Gtk.Label(label=label_text))
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        scale.set_hexpand(True)
        row.append(scale)
        value_label = Gtk.Label(label="—")
        value_label.set_width_chars(4)
        row.append(value_label)

        def on_changed(_scale: Gtk.Scale) -> None:
            value_label.set_text(f"{int(scale.get_value())}%")
            if not updating["active"]:
                dirty[key] = True

        scale.connect("value-changed", on_changed)

        def apply_scale(_b: Gtk.Button) -> None:
            dirty[key] = False
            value = int(scale.get_value())
            run_action(label_text, lambda: action(value))

        button = Gtk.Button(label="Apply")
        button.connect("clicked", apply_scale)
        action_buttons.append(button)
        row.append(button)
        return row, scale

    fan_row, fan_scale = scale_row("Fan %", "fan", client.set_fan_percent)
    content.append(fan_row)
    brightness_row, brightness_scale = scale_row(
        "Brightness %", "brightness", client.set_brightness_percent
    )
    content.append(brightness_row)

    color_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    color_row.append(Gtk.Label(label="Static color"))
    color_button = Gtk.ColorButton()
    color_row.append(color_button)

    def on_color_set(_button: Gtk.ColorButton) -> None:
        if not updating["active"]:
            dirty["color"] = True

    color_button.connect("color-set", on_color_set)

    def apply_color(_b: Gtk.Button) -> None:
        rgba = color_button.get_rgba()
        dirty["color"] = False
        red, green, blue = rgba.red * 255, rgba.green * 255, rgba.blue * 255
        run_action(
            "Static color",
            lambda: client.set_static_color(red, green, blue),
        )

    color_apply = Gtk.Button(label="Apply")
    color_apply.connect("clicked", apply_color)
    action_buttons.append(color_apply)
    color_row.append(color_apply)
    content.append(color_row)

    # "Pad is off" notification settings, written to the XDG config file
    # the daemon reads live (see write_off_notification_settings).
    off_notification_heading = Gtk.Label(label="Pad-off notification (after login)")
    off_notification_heading.set_xalign(0)
    content.append(off_notification_heading)

    off_notification_spins: dict[str, Gtk.SpinButton] = {}
    off_notification_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

    def off_notification_spin(
        label_text: str, key: str, minimum: int, maximum: int, step: int
    ) -> Gtk.SpinButton:
        off_notification_row.append(Gtk.Label(label=label_text))
        spin = Gtk.SpinButton.new_with_range(minimum, maximum, step)
        spin.set_digits(0)
        spin.set_width_chars(6)

        def on_changed(_spin: Gtk.SpinButton) -> None:
            if not updating["active"]:
                dirty["off_notification"] = True

        spin.connect("value-changed", on_changed)
        updating["active"] = True
        try:
            spin.set_value(OFF_NOTIFICATION_DEFAULTS[key])
        finally:
            updating["active"] = False
        off_notification_spins[key] = spin
        off_notification_row.append(spin)
        return spin

    off_notification_spin(
        "Delay (s)", "delaySeconds", 0, OFF_NOTIFICATION_MAX_DELAY_SECONDS, 5
    )
    off_notification_spin("Times", "count", 1, OFF_NOTIFICATION_MAX_COUNT, 1)
    off_notification_spin(
        "Every (s)",
        "repeatSeconds",
        0,
        OFF_NOTIFICATION_MAX_REPEAT_SECONDS,
        5,
    )

    def apply_off_notification(_button: Gtk.Button) -> None:
        settings = clamp_off_notification_settings(
            off_notification_spins["delaySeconds"].get_value(),
            off_notification_spins["count"].get_value(),
            off_notification_spins["repeatSeconds"].get_value(),
        )
        try:
            payload = client.write_off_notification_settings(
                settings["delaySeconds"],
                settings["count"],
                settings["repeatSeconds"],
            )
        except OSError as exc:
            result_label.set_text(f"Pad-off notification: {exc}")
            return
        dirty["off_notification"] = False
        show_result("Pad-off notification", payload)

    off_apply = Gtk.Button(label="Apply")
    off_apply.connect("clicked", apply_off_notification)
    action_buttons.append(off_apply)
    off_notification_row.append(off_apply)
    content.append(off_notification_row)

    content.append(
        Gtk.Label(
            label=(
                "After login (or the pad turning off), wait Delay seconds, "
                "then send the 'Cooling pad is off' notification Times times "
                "every Interval seconds. Applying saves to "
                "~/.config/razer-cooling-pad/off-notification.conf and takes "
                "effect immediately; RAZER_COOLING_PAD_* environment "
                "variables override these values."
            ),
            wrap=True,
        )
    )

    window.present()
    refresh()

    def auto_refresh() -> bool:
        refresh()
        return True

    GLib.timeout_add_seconds(AUTO_REFRESH_SECONDS, auto_refresh)
    return window


def main(argv: list[str]) -> int:
    if not HAVE_GUI:
        print(
            "error: GTK 4 / libadwaita Python bindings (PyGObject) not found.\n"
            "Install with (Debian/Ubuntu): "
            "sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1",
            file=sys.stderr,
        )
        return 2

    app = Adw.Application(application_id=APP_ID)
    client = CoolingPadClient()

    def on_activate(application: Adw.Application) -> None:
        window = build_window(client)
        if isinstance(window, Gtk.Window):
            window.set_application(application)

    app.connect("activate", on_activate)
    return app.run(argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
