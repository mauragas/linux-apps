#!/usr/bin/env python3
"""mouse-control: GTK4/libadwaita settings UI.

A drawn mouse map with clickable controls on the left,
settings on the right. The UI only ever writes the config file (the daemon
watches it and applies changes live) and reads a status snapshot the
daemon writes to ~/.local/state/mouse-control/status.json. By default the
config is ~/.config/mouse-control/config.json; the Data group at the
bottom of the settings column can point it at a custom file instead (the
default file then only holds the `config_path` pointer — see config.py).
"""

import json
import logging
import os
import sys
import time

log = logging.getLogger("mouse-control.ui")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

import config as cfgmod  # noqa: E402
from inputdev import (  # noqa: E402
    CODE_TO_KEY,
    KEY_CODES,
    MODIFIER_EQUIVALENT,
    MODIFIER_TOGGLES,
    combine_keys,
    key_label,
    keys_label,
    split_modifiers,
)

APP_ID = "io.github.mauragas.mouse-control"

CONTROL_LABELS = {
    "left": "Left button",
    "right": "Right button",
    "middle": "Middle button",
    "back": "Back button",
    "forward": "Forward button",
    "gesture": "Gesture button",
    "smartshift": "SmartShift button",
}
CONTROL_ORDER = ("left", "right", "middle", "back", "forward",
                 "gesture", "smartshift")
THUMB_LABELS = {"left": "Thumbwheel left", "right": "Thumbwheel right"}

ACTION_TYPE_LABELS = [
    ("none", "Factory default"),
    ("keypress", "Keypress (combination)"),
    ("mouse_button", "Mouse button"),
    ("scroll", "Scroll"),
    ("set_dpi", "Set DPI"),
    ("cycle_dpi", "Cycle DPI"),
    ("toggle_smartshift", "Toggle SmartShift"),
    ("toggle_hires", "Toggle HiRes scroll"),
    ("change_host", "Switch host"),
    ("command", "Run command"),
]


def action_summary(action):
    if not action:
        return "Factory default"
    atype = action.get("action", "none")
    if atype == "keypress":
        return "Keypress: " + keys_label(action.get("keys", []))
    if atype == "mouse_button":
        return "Mouse button: " + str(action.get("button", "middle")).title()
    if atype == "scroll":
        return "Scroll {} x{}".format(action.get("axis", "wheel"),
                                      action.get("steps", 1))
    if atype == "set_dpi":
        return "Set DPI {}".format(action.get("dpi", 1000))
    if atype == "cycle_dpi":
        return "Cycle DPI"
    if atype == "toggle_smartshift":
        return "Toggle SmartShift"
    if atype == "toggle_hires":
        return "Toggle HiRes scroll"
    if atype == "change_host":
        return "Switch host: {}".format(action.get("host", "previous"))
    if atype == "command":
        return "Run: " + action.get("command", "")
    return "Factory default"


def make_spin_button(minimum, maximum, step, width_chars, digits=0):
    """Spin button whose entry is pinned to `width_chars` characters.

    The width is the widest formatted value the range can show (plus
    the sign/decimal separator), and max_width_chars pins it there, so
    the text never clips when the value gains a digit and the -/+
    columns line up across rows instead of jumping with the value.
    Centering the text keeps shorter values (20 vs 255, 1.00 vs 0.40)
    from sitting at the left edge with dead space after them.
    """
    spin = Gtk.SpinButton.new_with_range(minimum, maximum, step)
    spin.set_digits(digits)
    spin.set_width_chars(width_chars)
    spin.set_max_width_chars(width_chars)
    spin.set_alignment(0.5)
    return spin


# GDK keyval -> our kernel key name (fallback when the raw keycode path
# is unavailable). Built from whatever this GDK version provides.
def _gdk_keyval_map():
    pairs = {}
    names = [
        "a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l", "m",
        "n", "o", "p", "q", "r", "s", "t", "u", "v", "w", "x", "y", "z",
        "0", "1", "2", "3", "4", "5", "6", "7", "8", "9",
        "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10",
        "F11", "F12", "F13", "F14", "F15", "F16", "F17", "F18", "F19",
        "F20", "F21", "F22", "F23", "F24",
        "Escape", "Tab", "Return", "space", "BackSpace",
        "Up", "Down", "Left", "Right", "Home", "End", "Page_Up",
        "Page_Down", "Insert", "Delete", "Caps_Lock", "Num_Lock",
        "Scroll_Lock", "Pause", "Menu",
        "Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R",
        "Super_L", "Super_R",
        "AudioMute", "AudioLowerVolume", "AudioRaiseVolume",
        "AudioPlay", "AudioPause", "AudioNext", "AudioPrev", "AudioStop",
    ]
    to_key = {
        "Escape": "KEY_ESC", "Tab": "KEY_TAB", "Return": "KEY_ENTER",
        "space": "KEY_SPACE", "BackSpace": "KEY_BACKSPACE",
        "Up": "KEY_UP", "Down": "KEY_DOWN", "Left": "KEY_LEFT",
        "Right": "KEY_RIGHT", "Home": "KEY_HOME", "End": "KEY_END",
        "Page_Up": "KEY_PAGEUP", "Page_Down": "KEY_PAGEDOWN",
        "Insert": "KEY_INSERT", "Delete": "KEY_DELETE",
        "Caps_Lock": "KEY_CAPSLOCK", "Num_Lock": "KEY_NUMLOCK",
        "Scroll_Lock": "KEY_SCROLLLOCK", "Pause": "KEY_PAUSE",
        "Menu": "KEY_MENU", "Control_L": "KEY_LEFTCTRL",
        "Control_R": "KEY_RIGHTCTRL", "Shift_L": "KEY_LEFTSHIFT",
        "Shift_R": "KEY_RIGHTSHIFT", "Alt_L": "KEY_LEFTALT",
        "Alt_R": "KEY_RIGHTALT", "Super_L": "KEY_LEFTMETA",
        "Super_R": "KEY_RIGHTMETA",
        "AudioMute": "KEY_MUTE", "AudioLowerVolume": "KEY_VOLUMEDOWN",
        "AudioRaiseVolume": "KEY_VOLUMEUP", "AudioPlay": "KEY_PLAYPAUSE",
        "AudioPause": "KEY_PLAYPAUSE", "AudioNext": "KEY_NEXTSONG",
        "AudioPrev": "KEY_PREVIOUSSONG", "AudioStop": "KEY_STOPCD",
    }
    for name in names:
        kv = getattr(Gdk, "KEY_" + name, None)
        if kv is None:
            continue
        if name in to_key:
            pairs[kv] = to_key[name]
        elif len(name) == 1 and name.isalpha():
            pairs[kv] = "KEY_" + name.upper()
        elif len(name) == 1 and name.isdigit():
            pairs[kv] = "KEY_" + name
        elif name.startswith("F"):
            pairs[kv] = "KEY_" + name.upper()
    return pairs


GDK_KEYVAL_TO_NAME = _gdk_keyval_map()


def evdev_name_from_event(event):
    """Best-effort evdev KEY_* name for a Gtk key event."""
    try:
        _dev, keycode = event.get_keycode()
        code = keycode - 8  # XKB/libinput hardware keycode offset
        if code in CODE_TO_KEY:
            return CODE_TO_KEY[code]
    except Exception:
        pass
    return GDK_KEYVAL_TO_NAME.get(event.get_keyval())


class KeyCaptureButton(Gtk.Button):
    """Click to capture a key combination (press keys, then release)."""

    def __init__(self, initial=None, on_change=None):
        super().__init__(label="Click, then press keys…")
        self._on_change = on_change
        self.keys = list(initial or [])
        self._capturing = False
        self._held = []
        self._captured = []
        self.connect("clicked", self._on_clicked)
        self._ctrl = Gtk.EventControllerKey()
        self._ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self._ctrl.connect("key-pressed", self._on_pressed)
        self._ctrl.connect("key-released", self._on_released)
        self.add_controller(self._ctrl)
        self._refresh_label()

    def _notify_change(self):
        if self._on_change is not None:
            self._on_change()

    def _refresh_label(self):
        if self.keys:
            self.set_label(keys_label(self.keys) + "  (click to rebind)")
        elif self._capturing:
            self.set_label("Listening… press keys, then release")
        else:
            self.set_label("Click, then press keys…")
        self._notify_change()

    def _on_clicked(self, _btn):
        self.grab_focus()
        self._capturing = True
        self._held = []
        self._captured = []
        self.set_label("Listening… press keys, then release")

    def _on_pressed(self, ctrl, keyval, keycode, _state):
        if not self._capturing:
            return False
        name = evdev_name_from_event(ctrl.get_current_event())
        if name:
            if name not in self._held:
                self._held.append(name)
            if name not in self._captured:
                self._captured.append(name)
            self.set_label(keys_label(self._captured))
            self._notify_change()
        return True  # swallow while capturing

    def _on_released(self, ctrl, keyval, keycode, _state):
        if not self._capturing:
            return False
        name = evdev_name_from_event(ctrl.get_current_event())
        if name in self._held:
            self._held.remove(name)
        if not self._held and self._captured:
            # Whole combination released: commit it.
            self.keys = list(self._captured)
            self._capturing = False
            self._refresh_label()
        elif not self._held:
            self._capturing = False
            self._refresh_label()
        return True

    def finish(self):
        """Commit whatever was captured (call when the dialog is accepted)."""
        if self._capturing and self._captured:
            self.keys = list(self._captured)
        self._capturing = False
        self._refresh_label()
        return list(self.keys)

    def set_keys(self, keys):
        self.keys = list(keys or [])
        self._refresh_label()


class MouseMap(Gtk.DrawingArea):
    """Mouse map: renders the device SVG (librsvg) and maps clicks
    to controls by the SVG's button rectangles.

    Artwork: data/mx-master-3s.svg (source viewBox space,
    78x117.740 units, right side cropped). Rectangles below are
    in that space;
    thumbwheel halves map to the thumb_left/thumb_right actions.
    """

    SVG_W, SVG_H = 78.0, 117.73977
    # Element bounding boxes in viewBox units, derived from the SVG
    # artwork itself (each button element's geometry with the Device
    # layer transform, translate(-2.0025,-191.10823) scale(1.05),
    # applied), verified against rendered captures:
    #   button0 Left plate   (24.84, 3.68, 23.10, 44.20)
    #   button1 Right plate  (47.94, 5.62, 22.87, 41.58)
    #   button2 wheel        (44.54, 17.60, 7.56, 16.06)
    #   button6 SmartShift   (46.20, 43.46, 4.23, 7.56)
    #   button4 Forward pill (19.11, 47.01, 1.45, 9.41)
    #   button3 Back pill    (19.14, 58.01, 1.45, 9.40)
    #   button5 Gesture pill (6.51, 61.85, 1.80, 6.69)  (tilted ~6 deg)
    #   #hwheel thumb slot   (21.60, 48.80, 3.60, 16.80), split at
    #   y=57.2: upper half = thumb_right, lower = thumb_left.
    # HIGHLIGHT_RECTS (x, y, w, h, corner radius) hug those boxes:
    # a small pad for the thin pills/wheel, a slight inset for the
    # click plates so the blue stays on the plate. HIT_RECTS are the
    # same boxes enlarged for clicking (the pills are only ~4px wide
    # on screen); _hit checks smallest first, so a pill/wheel/track
    # hit wins over the plate underneath it.
    HIGHLIGHT_RECTS = {
        "left": (25.54, 4.38, 21.70, 42.80, 3.0),
        "right": (48.64, 6.82, 21.47, 39.68, 4.0),
        "middle": (43.64, 16.70, 9.36, 17.86, 2.2),
        "smartshift": (45.10, 42.36, 6.43, 9.76, 2.4),
        "forward": (17.91, 45.96, 3.85, 11.51, 1.9),
        "back": (17.94, 56.96, 3.85, 11.50, 1.9),
        "gesture": (5.11, 60.80, 4.60, 8.79, 2.3),
        "thumb_right": (20.70, 47.90, 5.40, 9.30, 2.2),
        "thumb_left": (20.70, 57.20, 5.40, 9.30, 2.2),
    }
    HIT_RECTS = {
        "left": (23.64, 2.48, 25.50, 46.60),
        "right": (46.74, 4.42, 25.27, 44.00),
        "middle": (42.84, 15.90, 10.96, 19.46),
        "smartshift": (44.50, 41.76, 7.63, 10.96),
        "forward": (17.31, 45.81, 5.60, 11.90),
        "back": (17.34, 56.81, 5.60, 11.90),
        "gesture": (4.91, 60.35, 5.00, 9.80),
        "thumb_right": (20.40, 47.60, 6.00, 9.60),
        "thumb_left": (20.40, 57.20, 6.00, 9.60),
    }

    def __init__(self):
        super().__init__()
        self.set_content_width(233)
        self.set_content_height(352)
        self.set_draw_func(self._draw)
        # No control is highlighted until one is picked for editing.
        self.selected = None
        # Control under the pointer, if any: previewed with the same
        # highlight, before any click (hover only, no cursor change).
        self.hovered = None
        self.on_select = None
        self._handle = None
        self._rsvg = None
        self._load_svg()
        click = Gtk.GestureClick()
        click.connect("pressed", self._on_click)
        self.add_controller(click)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("enter", self._on_motion)
        motion.connect("leave", lambda *_a: self._set_hovered(None))
        self.add_controller(motion)

    def _svg_path(self):
        here = os.path.dirname(os.path.abspath(__file__))
        for cand in (os.path.join(here, "data", "mx-master-3s.svg"),
                     os.path.join(here, "..", "data", "mx-master-3s.svg")):
            if os.path.exists(cand):
                return cand
        return None

    def _load_svg(self):
        path = self._svg_path()
        if not path:
            return
        try:
            gi.require_version("Rsvg", "2.0")
            from gi.repository import Rsvg
            self._rsvg = Rsvg
            self._handle = Rsvg.Handle.new_from_file(path)
        except Exception:
            log.exception("failed to load mouse artwork %s", path)
            self._handle = None

    def _transform(self, w, h):
        s = min(w / self.SVG_W, h / self.SVG_H)
        return s, (w - self.SVG_W * s) / 2.0, (h - self.SVG_H * s) / 2.0

    def _hit(self, x, y):
        w, h = self.get_width(), self.get_height()
        if w <= 0 or h <= 0:
            return None
        s, dx, dy = self._transform(w, h)
        sx, sy = (x - dx) / s, (y - dy) / s
        # Hit rects overlap (wheel/pills/track sit inside the click
        # plates' bounding boxes); smallest-first gives them priority.
        for name, (rx, ry, rw, rh) in sorted(
                self.HIT_RECTS.items(), key=lambda kv: kv[1][2] * kv[1][3]):
            if rx <= sx <= rx + rw and ry <= sy <= ry + rh:
                return name
        return None

    def _on_click(self, _gesture, _n, x, y):
        hit = self._hit(x, y)
        if hit:
            self.selected = hit
            self.queue_draw()
            if self.on_select:
                self.on_select(self.selected)
        else:
            # Clicked away from every control: drop the highlight.
            self.clear_selection()

    def select(self, name):
        self.selected = name
        self.queue_draw()

    def _set_hovered(self, name):
        # Motion fires per pixel; only redraw when the hovered
        # control actually changes (a redraw re-renders the SVG).
        if name == self.hovered:
            return
        self.hovered = name
        self.queue_draw()

    def _on_motion(self, _ctrl, x, y):
        self._set_hovered(self._hit(x, y))

    def clear_selection(self):
        # Also drop the hover preview: this runs when the modal
        # editor closes (and on click-away), when no motion events
        # reach the map, so a retained hover could stick stale
        # until the next movement. The next motion re-previews.
        if self.selected is not None or self.hovered is not None:
            self.selected = None
            self.hovered = None
            self.queue_draw()

    def _rr(self, ctx, x, y, w, h, r):
        # A radius wider than half the smaller side would make the
        # corner arcs cross (thin pills/SmartShift are only a few
        # units wide), so clamp it.
        r = min(r, w / 2.0, h / 2.0)
        ctx.new_path()
        ctx.arc(x + r, y + r, r, 3.14159, 4.71239)
        ctx.arc(x + w - r, y + r, r, 4.71239, 6.28319)
        ctx.arc(x + w - r, y + h - r, r, 0, 1.5708)
        ctx.arc(x + r, y + h - r, r, 1.5708, 3.14159)
        ctx.close_path()

    def _draw(self, _area, ctx, w, h):
        if self._handle is None:
            return
        s, dx, dy = self._transform(w, h)
        ctx.save()
        ctx.translate(dx, dy)
        ctx.scale(s, s)
        # Current librsvg API (render_cairo_sub is deprecated). The
        # artwork file contains only the #Device group, so rendering
        # the whole document is equivalent (see _render_document).
        self._render_document(ctx)
        ctx.restore()
        self._draw_highlight(ctx, w, h, s, dx, dy)

    def _viewport(self):
        viewport = self._rsvg.Rectangle()
        viewport.x, viewport.y = 0, 0
        viewport.width, viewport.height = self.SVG_W, self.SVG_H
        return viewport

    def _render_document(self, ctx):
        if hasattr(self._handle, "render_document"):
            self._handle.render_document(ctx, self._viewport())
        else:  # very old librsvg without render_document
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                self._handle.render_cairo_sub(ctx, "#Device")

    def _silhouette_surface(self, w, h, s, dx, dy):
        """Device-size surface holding just the artwork's alpha, so
        highlight corners that overshoot a curved edge (plate tops,
        the Gesture pill on the rim) can be clipped to the mouse
        shape instead of painting blue onto the background. Cached
        per allocation size; None if pycairo is unavailable."""
        key = (w, h, round(s, 4), round(dx, 2), round(dy, 2))
        cached = getattr(self, "_silhouette_cache", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        try:
            import cairo
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
            mctx = cairo.Context(surf)
            mctx.translate(dx, dy)
            mctx.scale(s, s)
            self._render_document(mctx)
        except Exception:
            log.exception("failed to render highlight silhouette")
            return None
        self._silhouette_cache = (key, surf)
        return surf

    def _draw_highlight(self, ctx, w, h, s, dx, dy):
        # Hover previews the control under the pointer with the same
        # highlight a click would show; when not hovering anything,
        # fall back to the selected (being-edited) control. Drawn
        # once even when hovered == selected.
        name = self.hovered if self.hovered is not None else self.selected
        entry = self.HIGHLIGHT_RECTS.get(name)
        if not entry:
            return
        rx, ry, rw, rh, radius = entry
        x, y = dx + rx * s, dy + ry * s
        width, height = rw * s, rh * s
        radius *= s
        mask = self._silhouette_surface(w, h, s, dx, dy)
        if mask is None:
            ctx.set_source_rgba(0.35, 0.65, 1.0, 0.22)
            self._rr(ctx, x, y, width, height, radius)
            ctx.fill()
            ctx.set_source_rgb(0.35, 0.65, 1.0)
            ctx.set_line_width(2)
            ctx.stroke()
            return
        # Paint fill (then stroke) on an offscreen surface and keep
        # only the part inside the artwork silhouette (DEST_IN with
        # the silhouette as source), then composite it over the map.
        import cairo
        for stroke in (False, True):
            tmp = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
            tctx = cairo.Context(tmp)
            self._rr(tctx, x, y, width, height, radius)
            if stroke:
                tctx.set_source_rgb(0.35, 0.65, 1.0)
                tctx.set_line_width(2)
                tctx.stroke()
            else:
                tctx.set_source_rgba(0.35, 0.65, 1.0, 0.22)
                tctx.fill()
            tctx.set_operator(cairo.OPERATOR_DEST_IN)
            tctx.set_source_surface(mask, 0, 0)
            tctx.paint()
            ctx.set_source_surface(tmp, 0, 0)
            ctx.paint()


class ActionEditorDialog(Adw.Dialog):
    def __init__(self, parent, title, action, on_apply):
        super().__init__(title="Edit: " + title)
        self.set_content_width(460)
        self._on_apply = on_apply

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(18)
        box.set_margin_bottom(18)
        box.set_margin_start(18)
        box.set_margin_end(18)

        self._type_row = Adw.ComboRow(title="Action")
        self._type_row.set_model(Gtk.StringList.new(
            [label for _k, label in ACTION_TYPE_LABELS]))
        current = (action or {}).get("action", "none")
        idx = next((i for i, (k, _l) in enumerate(ACTION_TYPE_LABELS)
                    if k == current), 0)
        self._type_row.set_selected(idx)

        # keypress: captured combination, picked single key, and modifier
        # toggles. The toggles exist so combinations like Super or
        # Super+Tab can be built without physically capturing Super --
        # the compositor may swallow that keypress before this UI sees
        # it. Modifiers already in the preset start toggled on and are
        # stripped from the capture/dropdown body.
        preset_keys = list((action or {}).get("keys", []))
        preset_mods, preset_body = split_modifiers(preset_keys)
        self._key_capture = KeyCaptureButton(
            preset_body, on_change=self._refresh_key_preview)
        key_row = Adw.ActionRow(title="Key combination")
        key_row.add_suffix(self._key_capture)
        self._key_row = key_row

        ordered_keys = (
            [name for name, _label in MODIFIER_TOGGLES]
            + ["KEY_RIGHTCTRL", "KEY_RIGHTALT", "KEY_RIGHTSHIFT",
               "KEY_RIGHTMETA"]
            + sorted(n for n in KEY_CODES if n not in MODIFIER_EQUIVALENT)
        )
        self._key_names = ordered_keys
        self._key_combo = Gtk.DropDown.new_from_strings(
            [key_label(n) for n in ordered_keys])
        pick = preset_body[-1] if preset_body else (
            preset_keys[-1] if preset_keys else None)
        if pick in ordered_keys:
            self._key_combo.set_selected(ordered_keys.index(pick))
        pick_row = Adw.ActionRow(title="…or pick a single key")
        pick_row.add_suffix(self._key_combo)
        self._pick_row = pick_row
        # Choosing from the dropdown replaces any captured binding.
        self._key_combo.connect("notify::selected", self._on_pick_changed)

        self._mod_toggles = {}
        mods_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        for mod_name, mod_label in MODIFIER_TOGGLES:
            toggle = Gtk.ToggleButton(label=mod_label)
            toggle.set_active(mod_name in preset_mods)
            mods_box.append(toggle)
            self._mod_toggles[mod_name] = toggle
        for toggle in self._mod_toggles.values():
            toggle.connect(
                "toggled", lambda *_a: self._refresh_key_preview())
        mod_row = Adw.ActionRow(
            title="Modifiers",
            subtitle="Added on top of the captured/picked key")
        mod_row.add_suffix(mods_box)
        self._mod_row = mod_row

        self._key_result_row = Adw.ActionRow(title="Resulting combination")

        # mouse button
        self._btn_combo = Gtk.DropDown.new_from_strings(
            ["Left", "Right", "Middle", "Back", "Forward"])
        bmap = {"left": 0, "right": 1, "middle": 2, "back": 3, "forward": 4}
        self._btn_combo.set_selected(
            bmap.get((action or {}).get("button", "middle"), 2))
        btn_row = Adw.ActionRow(title="Mouse button")
        btn_row.add_suffix(self._btn_combo)
        self._btn_row = btn_row

        # scroll
        self._axis_combo = Gtk.DropDown.new_from_strings(
            ["Vertical wheel", "Horizontal wheel"])
        self._axis_combo.set_selected(
            1 if (action or {}).get("axis") == "hwheel" else 0)
        # "-10" is the widest value: 3 chars including the sign.
        self._scroll_steps = make_spin_button(-10, 10, 1, width_chars=3)
        self._scroll_steps.set_value((action or {}).get("steps", 1) or 1)
        scroll_row = Adw.ActionRow(title="Scroll axis / steps")
        scroll_row.add_suffix(self._axis_combo)
        scroll_row.add_suffix(self._scroll_steps)
        self._scroll_row = scroll_row

        # dpi
        self._dpi_spin = make_spin_button(50, 10000, 50, width_chars=5)
        self._dpi_spin.set_value((action or {}).get("dpi", 1000))
        dpi_row = Adw.ActionRow(title="DPI value")
        dpi_row.add_suffix(self._dpi_spin)
        self._dpi_row = dpi_row

        # host
        self._host_combo = Gtk.DropDown.new_from_strings(
            ["Previous host", "Next host", "Host 1", "Host 2", "Host 3"])
        hostvals = ["previous", "next", 0, 1, 2]
        hv = (action or {}).get("host", "previous")
        self._host_combo.set_selected(
            hostvals.index(hv) if hv in hostvals else 0)
        host_row = Adw.ActionRow(title="Target host")
        host_row.add_suffix(self._host_combo)
        self._host_row = host_row

        # command
        self._cmd_entry = Gtk.Entry()
        self._cmd_entry.set_text((action or {}).get("command", ""))
        self._cmd_entry.set_placeholder_text("e.g. pactl set-sink-volume @DEFAULT_SINK@ +1%")
        cmd_row = Adw.ActionRow(
            title="Shell command",
            subtitle="Runs via your shell as you, whenever the button is "
                     "pressed. Only put commands you trust here.")
        cmd_row.add_suffix(self._cmd_entry)
        self._cmd_row = cmd_row

        self._type_row.connect("notify::selected", self._refresh_visibility)
        rows_box = Gtk.ListBox()
        rows_box.set_selection_mode(Gtk.SelectionMode.NONE)
        rows_box.add_css_class("boxed-list")
        for row in (self._type_row, key_row, pick_row, mod_row,
                    self._key_result_row, btn_row,
                    scroll_row, dpi_row, host_row, cmd_row):
            rows_box.append(row)
        box.append(rows_box)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        buttons.set_halign(Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda _b: self.close())
        apply_btn = Gtk.Button(label="Apply")
        apply_btn.add_css_class("suggested-action")
        apply_btn.connect("clicked", self._on_apply_clicked)
        buttons.append(cancel)
        buttons.append(apply_btn)
        box.append(buttons)

        toolbar.set_content(box)
        self.set_child(toolbar)
        self._refresh_visibility()

    def _selected_type(self):
        return ACTION_TYPE_LABELS[self._type_row.get_selected()][0]

    def _refresh_visibility(self, *_a):
        t = self._selected_type()
        self._key_row.set_visible(t == "keypress")
        self._pick_row.set_visible(t == "keypress")
        self._mod_row.set_visible(t == "keypress")
        self._key_result_row.set_visible(t == "keypress")
        if t == "keypress":
            self._refresh_key_preview()
        self._btn_row.set_visible(t == "mouse_button")
        self._scroll_row.set_visible(t == "scroll")
        self._dpi_row.set_visible(t == "set_dpi")
        self._host_row.set_visible(t == "change_host")
        self._cmd_row.set_visible(t == "command")

    def _on_pick_changed(self, *_a):
        # Choosing from the dropdown replaces any captured binding.
        self._key_capture.set_keys([])
        self._refresh_key_preview()

    def _selected_modifiers(self):
        return [name for name, _label in MODIFIER_TOGGLES
                if self._mod_toggles[name].get_active()]

    def _current_keys(self):
        """Key list the dialog would apply right now (no side effects):
        toggled modifiers + modifiers captured physically, on top of
        the captured body key(s) or the dropdown pick."""
        captured = list(self._key_capture.keys)
        captured_mods, body = split_modifiers(captured)
        if captured:
            return combine_keys(
                self._selected_modifiers() + captured_mods, body)
        idx = self._key_combo.get_selected()
        picked = (self._key_names[idx]
                  if 0 <= idx < len(self._key_names) else None)
        return combine_keys(
            self._selected_modifiers(), [picked] if picked else [])

    def _refresh_key_preview(self, *_a):
        if not hasattr(self, "_mod_toggles") or \
                not hasattr(self, "_key_result_row"):
            return  # capture button reports before the dialog is built
        keys = self._current_keys()
        self._key_result_row.set_subtitle(
            keys_label(keys) if keys else "—")

    def _on_apply_clicked(self, _btn):
        t = self._selected_type()
        self._key_capture.finish()
        keys = []
        if t == "keypress":
            # Modifiers captured physically also light up their toggles.
            captured_mods, _body = split_modifiers(
                list(self._key_capture.keys))
            for name in captured_mods:
                self._mod_toggles[name].set_active(True)
            keys = self._current_keys()
        action = self._build(t, keys)
        self._on_apply(action)
        self.close()

    def _build(self, t, keys):
        if t == "none":
            return None
        if t == "keypress":
            return {"action": t, "keys": keys}
        if t == "mouse_button":
            names = ["left", "right", "middle", "back", "forward"]
            return {"action": t, "button": names[self._btn_combo.get_selected()]}
        if t == "scroll":
            return {"action": t,
                    "axis": "hwheel" if self._axis_combo.get_selected() else "wheel",
                    "steps": int(self._scroll_steps.get_value())}
        if t == "set_dpi":
            return {"action": t, "dpi": int(self._dpi_spin.get_value())}
        if t == "change_host":
            hostvals = ["previous", "next", 0, 1, 2]
            return {"action": t, "host": hostvals[self._host_combo.get_selected()]}
        if t == "command":
            return {"action": t, "command": self._cmd_entry.get_text().strip()}
        return {"action": t}


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Mouse Control")
        self.set_default_size(980, 940)
        self._loading = False  # guards reload-in-place (see Data group)
        self._custom_path = cfgmod.read_pointer()
        self._data_blocked = False
        if self._custom_path:
            exists, valid, _err = cfgmod.probe_config_file(self._custom_path)
            if exists and not valid:
                # Corrupt custom file (sticky-notes' blocked mode): never
                # overwrite it; work from built-in storage until the user
                # fixes/replaces the file or clears the setting.
                self._data_blocked = True
                self.config_path = cfgmod.CONFIG_PATH
                self.config, _ = cfgmod.load_config(cfgmod.CONFIG_PATH)
            else:
                self.config_path = self._custom_path
                self.config, _ = cfgmod.load_config(self.config_path)
        else:
            self.config_path = cfgmod.CONFIG_PATH
            self.config, _ = cfgmod.load_config(self.config_path)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)
        self.set_content(toolbar)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        toolbar.set_content(root)

        # status banner
        self._status_label = Gtk.Label(label="…")
        self._status_label.set_margin_top(10)
        self._status_label.set_margin_bottom(4)
        self._status_label.set_margin_start(16)
        self._status_label.set_margin_end(16)
        self._status_label.set_xalign(0)
        root.append(self._status_label)

        self._banner = Gtk.InfoBar()
        self._banner.set_visible(False)
        inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._banner_text = Gtk.Label(label="")
        self._banner_text.set_xalign(0)
        inner.append(self._banner_text)
        self._banner.add_child(inner)
        root.append(self._banner)

        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.set_wide_handle(True)
        paned.set_vexpand(True)
        paned.set_position(320)
        root.append(paned)

        # left: mouse map + control list
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        left.set_margin_top(6)
        left.set_margin_bottom(6)
        left.set_margin_start(6)
        left.set_margin_end(6)
        self._map = MouseMap()
        self._map.set_halign(Gtk.Align.CENTER)
        self._map.on_select = self._on_map_select
        left.append(self._map)
        # Clicking anywhere in the window content clears the mouse-map
        # highlight. This runs in the capture phase, before the clicked
        # widget's own handlers, so a click on a mouse-map control or an
        # Edit button still re-selects (and opens its editor) right
        # after; clicks on settings/E entries just deselect. Clicks in
        # the modal editor dialog don't reach this box, so the
        # highlight stays put while editing; it clears on close below.
        click_away = Gtk.GestureClick()
        click_away.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click_away.connect(
            "pressed", lambda *_a: self._map.clear_selection())
        root.add_controller(click_away)
        control_list = Gtk.ListBox()
        control_list.set_selection_mode(Gtk.SelectionMode.NONE)
        left.append(control_list)
        self._control_rows = {}
        for name in CONTROL_ORDER:
            row = Adw.ActionRow(title=CONTROL_LABELS[name])
            btn = Gtk.Button(label="Edit")
            btn.add_css_class("flat")
            btn.connect("clicked", lambda _b, n=name: self._edit_button(n))
            row.add_suffix(btn)
            row.connect("activated", lambda _r, n=name: self._edit_button(n))
            self._control_rows[name] = row
            control_list.append(row)
        for side in ("left", "right"):
            row = Adw.ActionRow(title=THUMB_LABELS[side])
            btn = Gtk.Button(label="Edit")
            btn.add_css_class("flat")
            btn.connect("clicked", lambda _b, s=side: self._edit_thumb(s))
            row.add_suffix(btn)
            self._control_rows["thumb_" + side] = row
            control_list.append(row)
        left_scroll = Gtk.ScrolledWindow()
        left_scroll.set_overlay_scrolling(False)
        left_scroll.set_child(left)
        left_scroll.set_vexpand(True)
        paned.set_start_child(left_scroll)

        # right: settings groups
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        right.set_margin_top(8)
        right.set_margin_bottom(8)
        right.set_margin_start(8)
        right.set_margin_end(8)

        dpi_group = Adw.PreferencesGroup(title="Sensitivity")
        # All main-window spin buttons share width_chars=5 (the widest
        # value any of them can show is DPI's "10000"), so their -/+
        # buttons form aligned columns across the groups.
        self._dpi_spin = make_spin_button(50, 10000, 50, width_chars=5)
        self._dpi_spin.set_value(self.config["dpi"])
        self._dpi_spin.connect("value-changed", self._on_dpi_changed)
        dpi_row = Adw.ActionRow(title="DPI")
        dpi_row.add_suffix(self._dpi_spin)
        dpi_group.add(dpi_row)
        self._cycle_entry = Gtk.Entry()
        # Sized to its content (the shipped list is 26 chars); without
        # hexpand it no longer stretches to fill the row, squeezing the
        # row title and leaving dead space after the text. Longer
        # lists added by hand simply scroll inside the entry.
        self._cycle_entry.set_width_chars(26)
        self._cycle_entry.set_text(
            ", ".join(str(v) for v in self.config.get("dpi_cycle", [])))
        self._cycle_entry.connect("changed", self._on_cycle_changed)
        cycle_row = Adw.ActionRow(title="DPI cycle list (for Cycle DPI actions)")
        cycle_row.add_suffix(self._cycle_entry)
        dpi_group.add(cycle_row)
        right.append(dpi_group)

        ss_group = Adw.PreferencesGroup(title="SmartShift")
        self._ss_on = Adw.SwitchRow(title="SmartShift on")
        self._ss_on.set_active(bool(self.config["smartshift"]["on"]))
        self._ss_on.connect("notify::active", self._on_smartshift_changed)
        ss_group.add(self._ss_on)
        self._ss_thr = make_spin_button(0, 255, 1, width_chars=5)
        self._ss_thr.set_value(self.config["smartshift"]["threshold"])
        self._ss_thr.connect("value-changed", self._on_smartshift_changed)
        thr_row = Adw.ActionRow(title="Flick threshold (0–255; 255 = always ratcheted)")
        thr_row.add_suffix(self._ss_thr)
        ss_group.add(thr_row)
        self._ss_tor = make_spin_button(0, 255, 1, width_chars=5)
        self._ss_tor.set_value(self.config["smartshift"]["torque"])
        self._ss_tor.connect("value-changed", self._on_smartshift_changed)
        tor_row = Adw.ActionRow(title="Torque (enhanced SmartShift only)")
        tor_row.add_suffix(self._ss_tor)
        ss_group.add(tor_row)
        right.append(ss_group)

        hs_group = Adw.PreferencesGroup(title="HiRes scroll wheel")
        self._hs_on = Adw.SwitchRow(title="HiRes on")
        self._hs_on.set_active(bool(self.config["hires_scroll"]["on"]))
        self._hs_on.connect("notify::active", self._on_hires_changed)
        hs_group.add(self._hs_on)
        self._hs_inv = Adw.SwitchRow(title="Invert scroll direction")
        self._hs_inv.set_active(bool(self.config["hires_scroll"]["invert"]))
        self._hs_inv.connect("notify::active", self._on_hires_changed)
        hs_group.add(self._hs_inv)
        self._hs_mult = make_spin_button(0.05, 3.0, 0.05, width_chars=5,
                                         digits=2)
        self._hs_mult.set_value(self.config["hires_scroll"]["multiplier"])
        self._hs_mult.connect("value-changed", self._on_hires_changed)
        mult_row = Adw.ActionRow(title="Scroll speed multiplier")
        mult_row.add_suffix(self._hs_mult)
        hs_group.add(mult_row)
        right.append(hs_group)

        tw_group = Adw.PreferencesGroup(title="Thumbwheel")
        self._tw_divert = Adw.SwitchRow(title="Divert thumbwheel (enable actions)")
        self._tw_divert.set_active(bool(self.config["thumbwheel"].get("divert")))
        self._tw_divert.connect("notify::active", self._on_thumb_changed)
        tw_group.add(self._tw_divert)
        self._tw_invert = Adw.SwitchRow(title="Invert thumbwheel")
        self._tw_invert.set_active(bool(self.config["thumbwheel"].get("invert")))
        self._tw_invert.connect("notify::active", self._on_thumb_changed)
        tw_group.add(self._tw_invert)
        right.append(tw_group)

        # -- Data (custom config file) -------------------------------------
        # Mirrors sticky-notes Preferences -> Data: all settings in one
        # JSON file at a user-chosen path (handy for backups; re-Set the
        # same path after a reinstall to restore). The path itself is the
        # `config_path` pointer in the default file (config.py); switching
        # is live for both this UI and the daemon, no restart.
        data_group = Adw.PreferencesGroup(
            title="Data",
            description="Store all mouse settings in a single file — handy "
                        "for backups. After a reinstall, set the same path "
                        "again to restore everything. Selecting a folder "
                        "uses mouse-control.json inside it.")
        self._data_row = Adw.ActionRow(title="Config File")
        self._data_entry = Gtk.Entry(
            text=self._custom_path,
            width_chars=30,
            placeholder_text="No file — built-in storage",
            tooltip_text="Path to the JSON config file, or a folder "
                         "containing mouse-control.json")
        self._data_entry.set_valign(Gtk.Align.CENTER)
        self._data_entry.connect("changed", self._on_data_entry_changed)
        self._data_entry.connect("activate", self._on_data_entry_activate)
        self._data_row.add_suffix(self._data_entry)

        choose_button = Gtk.MenuButton(
            icon_name="folder-open-symbolic",
            tooltip_text="Choose Folder or File…",
            valign=Gtk.Align.CENTER)
        choose_button.add_css_class("flat")
        choose_popover = Gtk.Popover()
        choose_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        choose_box.set_margin_top(6)
        choose_box.set_margin_bottom(6)
        choose_box.set_margin_start(6)
        choose_box.set_margin_end(6)
        choose_folder_button = Gtk.Button(label="Choose Folder…",
                                          tooltip_text="Use mouse-control.json "
                                                       "in the selected folder")
        choose_folder_button.add_css_class("flat")
        choose_file_button = Gtk.Button(label="Choose Existing File…",
                                        tooltip_text="Pick a config file to "
                                                     "restore from")
        choose_file_button.add_css_class("flat")
        choose_folder_button.connect(
            "clicked", lambda _b: self._choose_data_path(choose_popover, folder=True))
        choose_file_button.connect(
            "clicked", lambda _b: self._choose_data_path(choose_popover, folder=False))
        choose_box.append(choose_folder_button)
        choose_box.append(choose_file_button)
        choose_popover.set_child(choose_box)
        choose_button.set_popover(choose_popover)
        self._data_row.add_suffix(choose_button)

        self._data_set_btn = Gtk.Button(
            label="Set", tooltip_text="Use this config file",
            valign=Gtk.Align.CENTER)
        self._data_set_btn.add_css_class("flat")
        self._data_set_btn.connect("clicked", self._on_data_set_clicked)
        self._data_row.add_suffix(self._data_set_btn)

        self._data_clear_btn = Gtk.Button(
            label="Clear", tooltip_text="Stop using the config file",
            valign=Gtk.Align.CENTER)
        self._data_clear_btn.add_css_class("flat")
        self._data_clear_btn.connect(
            "clicked", lambda _b: self._apply_data_path(""))
        self._data_row.add_suffix(self._data_clear_btn)

        data_group.add(self._data_row)
        right.append(data_group)
        self._refresh_data_row()

        right_scroll = Gtk.ScrolledWindow()
        right_scroll.set_overlay_scrolling(False)
        right_scroll.set_child(right)
        right_scroll.set_vexpand(True)
        paned.set_end_child(right_scroll)

        self._refresh_rows()
        self._poll_status()
        GLib.timeout_add(2000, self._poll_status)

    # -- config persistence ---------------------------------------------------

    def _save(self):
        if self._data_blocked:
            # Built-in fallback while the custom file is unreadable: save
            # to the default file, then restore the pointer in it (the
            # save strips it) so the custom path is not lost.
            self.config = cfgmod.save_config(self.config, cfgmod.CONFIG_PATH)
            if self._custom_path:
                cfgmod.write_pointer(self._custom_path)
        else:
            self.config = cfgmod.save_config(self.config, self.config_path)
        self._refresh_rows()

    def _refresh_rows(self):
        for name in CONTROL_ORDER:
            act = self.config["buttons"].get(name)
            self._control_rows[name].set_subtitle(action_summary(act))
        for side in ("left", "right"):
            act = self.config["thumbwheel"].get(side)
            self._control_rows["thumb_" + side].set_subtitle(action_summary(act))

    # -- custom config file (Data group) --------------------------------------

    def _load_config_into_widgets(self):
        """Push self.config into every settings widget (reload in place
        after switching files). Guarded so handlers don't save the
        half-updated widget state back into the new file."""
        self._loading = True
        try:
            self._dpi_spin.set_value(self.config["dpi"])
            self._cycle_entry.set_text(
                ", ".join(str(v) for v in self.config.get("dpi_cycle", [])))
            self._ss_on.set_active(bool(self.config["smartshift"]["on"]))
            self._ss_thr.set_value(self.config["smartshift"]["threshold"])
            self._ss_tor.set_value(self.config["smartshift"]["torque"])
            self._hs_on.set_active(bool(self.config["hires_scroll"]["on"]))
            self._hs_inv.set_active(bool(self.config["hires_scroll"]["invert"]))
            self._hs_mult.set_value(self.config["hires_scroll"]["multiplier"])
            self._tw_divert.set_active(
                bool(self.config["thumbwheel"].get("divert")))
            self._tw_invert.set_active(
                bool(self.config["thumbwheel"].get("invert")))
        finally:
            self._loading = False
        self._refresh_rows()

    def _refresh_data_row(self):
        if self._data_blocked:
            self._data_row.set_subtitle(
                "The config file is unreadable — using built-in storage. "
                "Fix or replace the file, then set the path again.")
        elif self._custom_path:
            self._data_row.set_subtitle(
                "All mouse settings are stored in this file.")
        else:
            self._data_row.set_subtitle(
                "Not using a config file — settings are kept in the "
                "built-in file.")
        self._data_clear_btn.set_visible(bool(self._custom_path))
        if not self._data_entry.has_focus():
            self._data_entry.set_text(self._custom_path)
        self._sync_data_set_sensitivity()

    def _sync_data_set_sensitivity(self, *_a):
        self._data_set_btn.set_sensitive(
            self._data_blocked
            or cfgmod.resolve_config_path(self._data_entry.get_text())
            != self._custom_path)

    def _on_data_entry_changed(self, *_a):
        self._sync_data_set_sensitivity()

    def _on_data_entry_activate(self, *_a):
        self._apply_data_path(self._data_entry.get_text())

    def _on_data_set_clicked(self, *_a):
        self._apply_data_path(self._data_entry.get_text())

    def _choose_data_path(self, popover, folder=False):
        popover.popdown()
        dialog = Gtk.FileDialog(
            title="Choose Folder" if folder else "Choose Config File",
            accept_label="Select")

        def _done(_dlg, result, _user_data=None):
            # GtkFileDialog async callbacks get (dialog, result, user_data)
            # from PyGObject — a 2-arg def raises TypeError and the choice
            # is silently lost (entry never filled, Set stays disabled).
            try:
                picked = (dialog.select_folder_finish(result) if folder
                          else dialog.open_finish(result))
            except GLib.Error:
                return  # chooser cancelled/dismissed; keep entry as-is
            except Exception:
                log.exception("file chooser failed")
                return
            path = picked.get_path()
            if path:
                resolved = cfgmod.resolve_config_path(path)
                self._data_entry.set_text(resolved)
                self._sync_data_set_sensitivity()

        if folder:
            dialog.select_folder(self, None, _done, None)
        else:
            dialog.open(self, None, _done, None)

    def _show_data_dialog(self, title, body, confirm_label=None,
                          destructive=False, on_confirm=None):
        """One-shot confirm/info dialog (Adw.AlertDialog where available,
        Adw.MessageDialog otherwise — same response-id protocol)."""
        if hasattr(Adw, "AlertDialog"):
            dlg = Adw.AlertDialog.new(title, body)
        else:
            dlg = Adw.MessageDialog.new(self, title, body)
        if confirm_label:
            dlg.add_response("cancel", "Cancel")
            dlg.add_response("confirm", confirm_label)
            if destructive:
                dlg.set_response_appearance(
                    "confirm", Adw.ResponseAppearance.DESTRUCTIVE)
            dlg.set_default_response("cancel")
            dlg.set_close_response("cancel")
        else:
            dlg.add_response("ok", "OK")
            dlg.set_default_response("ok")
            dlg.set_close_response("ok")

        def _response(_dlg, response):
            if response == "confirm" and on_confirm is not None:
                on_confirm()

        dlg.connect("response", _response)
        dlg.present(self)

    def _data_error_dialog(self, target, error):
        self._show_data_dialog(
            "Cannot Use This File",
            "“{}” is not a valid Mouse Control config file ({}). "
            "Nothing was changed.".format(target, error or "invalid format"))

    def _apply_data_path(self, entered):
        target = cfgmod.resolve_config_path(entered)
        if target == self._custom_path and not self._data_blocked:
            return
        if not target:
            self._show_data_dialog(
                "Stop Using the Config File?",
                "Mouse settings will be stored in the built-in location "
                "again. The config file itself is left untouched, and "
                "changes made from now on will not be written to it.",
                "Use Built-in Storage", destructive=True,
                on_confirm=self._clear_data_path)
            return
        exists, valid, error = cfgmod.probe_config_file(target)
        if exists and not valid:
            self._data_error_dialog(target, error)
            return
        if exists:
            self._show_data_dialog(
                "Use This Config File?",
                "“{}” will replace the settings currently loaded (their "
                "copies in the old location are kept). Applies immediately "
                "— no restart needed.".format(target),
                "Use File", destructive=True,
                on_confirm=lambda: self._use_existing_data_file(target))
            return
        self._show_data_dialog(
            "Create Config File?",
            "“{}” does not exist yet. It will be created with your "
            "current settings.".format(target),
            "Create", on_confirm=lambda: self._create_data_file(target))

    def _use_existing_data_file(self, target):
        try:
            cfgmod.write_pointer(target)
        except OSError as exc:
            self._data_error_dialog(target, str(exc))
            return
        self._custom_path = target
        self.config_path = target
        self._data_blocked = False
        self.config, _ = cfgmod.load_config(target)
        self._load_config_into_widgets()
        self._refresh_data_row()

    def _create_data_file(self, target):
        try:
            # Seed the target first, then the pointer: the daemon must
            # never see a pointer to a missing file.
            self.config = cfgmod.save_config(self.config, target)
            cfgmod.write_pointer(target)
        except OSError as exc:
            self._data_error_dialog(target, str(exc))
            return
        self._custom_path = target
        self.config_path = target
        self._data_blocked = False
        self._refresh_data_row()

    def _clear_data_path(self):
        # One atomic replace of the default file: current settings, no
        # pointer key — seed + unpointer in a single step for the daemon.
        try:
            self.config = cfgmod.save_config(self.config, cfgmod.CONFIG_PATH)
        except OSError as exc:
            self._show_data_dialog(
                "Cannot Use Built-in Storage",
                "Writing {} failed ({}). Nothing was changed.".format(
                    cfgmod.CONFIG_PATH, exc))
            return
        self._custom_path = ""
        self.config_path = cfgmod.CONFIG_PATH
        self._data_blocked = False
        self._refresh_data_row()

    # -- editors ----------------------------------------------------------------

    def _on_map_select(self, name):
        if name in ("thumb_left", "thumb_right"):
            self._edit_thumb("left" if name == "thumb_left" else "right")
            return
        self._edit_button(name)

    def _edit_button(self, name):
        self._map.select(name)
        action = self.config["buttons"].get(name)
        dlg = ActionEditorDialog(
            self, CONTROL_LABELS[name], action,
            lambda new: self._apply_button(name, new))
        dlg.connect("closed", lambda *_a: self._map.clear_selection())
        dlg.present(self)

    def _apply_button(self, name, new):
        if new is None:
            self.config["buttons"].pop(name, None)
        else:
            self.config["buttons"][name] = new
        self._save()

    def _edit_thumb(self, side):
        self._map.select("thumb_" + side)
        action = self.config["thumbwheel"].get(side)
        dlg = ActionEditorDialog(
            self, THUMB_LABELS[side], action,
            lambda new: self._apply_thumb(side, new))
        dlg.connect("closed", lambda *_a: self._map.clear_selection())
        dlg.present(self)

    def _apply_thumb(self, side, new):
        if new is None:
            self.config["thumbwheel"].pop(side, None)
        else:
            self.config["thumbwheel"][side] = new
        self._save()

    # -- scalar settings -----------------------------------------------------------

    def _on_dpi_changed(self, spin):
        if getattr(self, "_loading", False):
            return
        self.config["dpi"] = int(spin.get_value())
        self._save()

    def _on_cycle_changed(self, entry):
        if getattr(self, "_loading", False):
            return
        vals = []
        for part in entry.get_text().replace(";", ",").split(","):
            part = part.strip()
            if part.isdigit():
                v = int(part)
                if 50 <= v <= 10000 and v not in vals:
                    vals.append(v)
        if vals:
            self.config["dpi_cycle"] = vals
            self._save()

    def _on_smartshift_changed(self, *_a):
        if getattr(self, "_loading", False):
            return
        self.config["smartshift"] = {
            "on": bool(self._ss_on.get_active()),
            "threshold": int(self._ss_thr.get_value()),
            "torque": int(self._ss_tor.get_value()),
        }
        self._save()

    def _on_hires_changed(self, *_a):
        if getattr(self, "_loading", False):
            return
        self.config["hires_scroll"] = {
            "on": bool(self._hs_on.get_active()),
            "invert": bool(self._hs_inv.get_active()),
            "multiplier": float(self._hs_mult.get_value()),
        }
        self._save()

    def _on_thumb_changed(self, *_a):
        if getattr(self, "_loading", False):
            return
        self.config["thumbwheel"]["divert"] = bool(self._tw_divert.get_active())
        self.config["thumbwheel"]["invert"] = bool(self._tw_invert.get_active())
        self._save()

    # -- status file ---------------------------------------------------------------

    def _poll_status(self):
        try:
            with open(cfgmod.STATUS_PATH, "r", encoding="utf-8") as fh:
                st = json.load(fh)
            age = time.time() - float(st.get("updated", 0))
            if age > 25:  # daemon heartbeats every 10s; older = dead
                raise RuntimeError("stale status file")
            parts = ["Connected" if st.get("connected") else "Mouse not connected"]
            level = st.get("battery_level", -1)
            if level is not None and level >= 0:
                batt = "Battery {}%".format(level)
                bstr = st.get("battery_status", "")
                if bstr and bstr != "unknown":
                    batt += " ({})".format(bstr)
                parts.append(batt)
            dpi = st.get("dpi", -1)
            if dpi and dpi > 0:
                parts.append("DPI {}".format(dpi))
            host = st.get("host", -1)
            if host is not None and host >= 0:
                parts.append("Host {}".format(host + 1))
            self._status_label.set_text("  •  ".join(parts))
            self._banner.set_visible(False)
        except Exception:
            self._status_label.set_text("Daemon not running")
            self._banner_text.set_text(
                "mouse-controld is not running. Start it with: "
                "systemctl --user enable --now mouse-controld")
            self._banner.set_visible(True)
        return True  # keep polling


class App(Adw.Application):
    def do_activate(self):
        win = MainWindow(self)
        win.present()


def main():
    app = App(application_id=APP_ID)
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
