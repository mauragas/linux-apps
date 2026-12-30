#!/usr/bin/env python3
"""Razer Keyboard RGB Control: GTK4/libadwaita settings window.

The window never talks to OpenRazer itself: every action rewrites
~/.config/razer-keyboard-rgb-control/config.json (atomically) and the
daemon applies it live, reporting back through the status snapshot in
~/.local/state/razer-keyboard-rgb-control/status.json. By default the
config is that file; the Data section at the bottom can point it at a
custom file instead (the default file then only holds the `config_path`
pointer — see config.py), like mouse-control.
"""

from __future__ import annotations

import colorsys
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config as config_mod  # noqa: E402
from color_utils import css_rgb, get_readable_text_color, rgb_to_hex  # noqa: E402
from keyboard_layout import (  # noqa: E402
    KEYBOARD_EDITOR_KEY_MAP,
    KEYBOARD_EDITOR_ROW_HEIGHT_PX,
    KEYBOARD_EDITOR_ROWS,
    build_keyboard_editor_preview_layout,
)
from matrix_layout import (  # noqa: E402
    build_programmer_mode_matrix,
    create_mode_layout,
    migrate_mode_layout_to_current_version,
    paint_key_cells,
    read_key_color_from_layout,
)
from presets import (  # noqa: E402
    CUSTOM_MODE_LAYOUT_VERSION,
    PRIMARY_COLOR_ROWS,
    PROGRAMMER_MODE_PRESETS,
)
from selection_state import clamp_byte, clamp_percent  # noqa: E402

APP_ID = "io.github.mauragas.razer-keyboard-rgb-control"
APP_TITLE = "Razer Keyboard RGB Control"

if __name__ == "__main__":
    # The Shell docks windows by WM_CLASS, which Gtk derives from the
    # program name that PyGObject takes from sys.argv[0] when gi is
    # imported (below). Running as a plain script would leave it as
    # this file's name, so the window would not match the desktop
    # entry (and would show a generic icon). Set it before importing gi.
    sys.argv[0] = APP_ID
AUTO_REFRESH_SECONDS = 5
BRIGHTNESS_DEBOUNCE_MS = 350
DEFAULT_MATRIX_DIMENSIONS = (6, 18)

try:  # GUI toolkit is optional for the (testable) patch logic below.
    import cairo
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

EFFECT_PRESETS = [
    ("spectrum", "Spectrum"),
    ("wave-left", "Wave ←"),
    ("wave-right", "Wave →"),
    ("breathe", "Breathe"),
    ("off", "Off"),
]
BRIGHTNESS_PRESET_VALUES = [0, 25, 50, 75, 100]


# -- pure patch logic (shared with tests) ---------------------------------------


def color_patch(selection, color_id):
    """Picking a color keeps Breathe active (in the new color), clears mode."""
    keep_breathe = (selection or {}).get("selectedEffectId") == "breathe"
    return {
        "selectedColorId": color_id,
        "selectedEffectId": "breathe" if keep_breathe else None,
        "selectedModeId": None,
    }


def custom_color_patch(selection, red, green, blue):
    rgb = {"red": clamp_byte(red), "green": clamp_byte(green), "blue": clamp_byte(blue)}
    patch = color_patch(selection, "custom")
    patch["customColor"] = rgb
    hue, saturation, value = colorsys.rgb_to_hsv(
        rgb["red"] / 255, rgb["green"] / 255, rgb["blue"] / 255
    )
    patch["customHue"] = hue if saturation > 0 and value > 0 else (selection or {}).get("customHue", hue)
    return patch


def effect_patch(selection, effect_id):
    return {"selectedEffectId": effect_id, "selectedModeId": None}


def mode_patch(selection, mode_id):
    return {"selectedModeId": mode_id, "selectedEffectId": None}


def brightness_patch(percent):
    value = clamp_percent(percent, 100)
    return {
        "selectedBrightnessPercent": value,
        "selectedBrightnessId": f"brightness-{value}",
    }


def mode_preset_by_id(mode_id):
    for preset in PROGRAMMER_MODE_PRESETS:
        if preset["id"] == mode_id:
            return preset
    return PROGRAMMER_MODE_PRESETS[0]


def default_mode_layout(mode_id, matrix_dimensions=DEFAULT_MATRIX_DIMENSIONS):
    preset = mode_preset_by_id(mode_id)
    frame = build_programmer_mode_matrix(preset, list(matrix_dimensions))
    return create_mode_layout(frame, list(matrix_dimensions), CUSTOM_MODE_LAYOUT_VERSION)


def get_editor_layout(custom_mode_layouts, mode_id,
                      matrix_dimensions=DEFAULT_MATRIX_DIMENSIONS):
    """Editable clone of the stored layout for *mode_id* (upgraded to the
    current layout version when needed)."""
    stored = (custom_mode_layouts or {}).get(mode_id)
    dims = list(matrix_dimensions)
    if isinstance(stored, dict) and stored.get("frame") \
            and stored.get("rows") == dims[0] and stored.get("cols") == dims[1]:
        version = stored.get("version", CUSTOM_MODE_LAYOUT_VERSION)
        if isinstance(version, (int, float)) and version >= CUSTOM_MODE_LAYOUT_VERSION:
            return create_mode_layout(stored["frame"], dims, version)
        migrated = migrate_mode_layout_to_current_version(stored)
        if migrated is not None:
            return migrated
    return default_mode_layout(mode_id, matrix_dimensions)


def paint_mode_key(custom_mode_layouts, mode_id, key_id, color,
                   matrix_dimensions=DEFAULT_MATRIX_DIMENSIONS):
    """Return the layout for *mode_id* with *key_id* painted *color*."""
    layout = get_editor_layout(custom_mode_layouts, mode_id, matrix_dimensions)
    key_def = KEYBOARD_EDITOR_KEY_MAP.get(key_id)
    if key_def is None and KEYBOARD_EDITOR_ROWS:
        key_def = KEYBOARD_EDITOR_ROWS[0][0]
    if key_def is not None:
        paint_key_cells(layout, key_def, color)
    return layout


def _rgba_from_rgb(color):
    rgba = Gdk.RGBA()
    rgba.red = clamp_byte(color.get("red", 0)) / 255
    rgba.green = clamp_byte(color.get("green", 0)) / 255
    rgba.blue = clamp_byte(color.get("blue", 0)) / 255
    rgba.alpha = 1.0
    return rgba


def _rgb_from_rgba(rgba):
    return {
        "red": clamp_byte(round(rgba.red * 255)),
        "green": clamp_byte(round(rgba.green * 255)),
        "blue": clamp_byte(round(rgba.blue * 255)),
    }


def _rounded_rect_path(cr, x, y, width, height, radius):
    radius = min(radius, width / 2, height / 2)
    cr.move_to(x + radius, y)
    cr.line_to(x + width - radius, y)
    cr.arc(x + width - radius, y + radius, radius, -math.pi / 2, 0)
    cr.line_to(x + width, y + height - radius)
    cr.arc(x + width - radius, y + height - radius, radius, 0, math.pi / 2)
    cr.line_to(x + radius, y + height)
    cr.arc(x + radius, y + height - radius, radius, math.pi / 2, math.pi)
    cr.line_to(x, y + radius)
    cr.arc(x + radius, y + radius, radius, math.pi, 3 * math.pi / 2)
    cr.close_path()


if HAVE_GUI:

    class EditorKeyboard(Gtk.DrawingArea):
        """Virtual keyboard drawn at exact preview geometry.

        Gtk.Buttons inside a Gtk.Fixed cannot be used here: their minimum
        width (label + padding) exceeds the 30px key pitch, so wide labels
        such as "Backspace" force buttons to overlap their neighbours.
        Drawing the keys directly keeps every key exactly where the
        layout puts it; clicks are hit-tested against the same rects.
        """

        def __init__(self, placed_keys, row_height, on_select):
            super().__init__()
            self._keys = placed_keys
            self._row_height = row_height
            self._on_select = on_select
            self._colors = {}
            self._selected_id = None
            self._width = max((k["x"] + k["width"] for k in placed_keys), default=0)
            self._height = max((k["y"] + row_height for k in placed_keys), default=0)
            self.set_size_request(int(self._width) + 2, int(self._height) + 2)
            self.set_halign(Gtk.Align.CENTER)
            self.set_tooltip_text("Click a key to select it for painting")
            self.set_draw_func(self._draw)
            gesture = Gtk.GestureClick.new()
            gesture.connect("pressed", self._on_pressed)
            self.add_controller(gesture)

        def set_frame(self, colors_by_id, selected_id):
            self._colors = colors_by_id
            self._selected_id = selected_id
            self.queue_draw()

        def _scale(self):
            allocated = self.get_width()
            if allocated <= 0 or self._width <= 0:
                return 1.0
            return min(1.0, allocated / (self._width + 2))

        def _on_pressed(self, _gesture, _n_press, x, y):
            scale = self._scale()
            px, py = x / scale - 1, y / scale - 1
            for key in reversed(self._keys):
                if (key["x"] <= px < key["x"] + key["width"]
                        and key["y"] <= py < key["y"] + self._row_height):
                    self._on_select(key["id"])
                    return

        def _draw(self, _area, cr, _width, _height):
            scale = self._scale()
            cr.save()
            cr.translate(1, 1)
            cr.scale(scale, scale)
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
            cr.set_font_size(9)
            for key in self._keys:
                color = self._colors.get(key["id"]) or {"red": 0, "green": 0, "blue": 0}
                red = clamp_byte(color.get("red", 0)) / 255
                green = clamp_byte(color.get("green", 0)) / 255
                blue = clamp_byte(color.get("blue", 0)) / 255
                selected = key["id"] == self._selected_id
                _rounded_rect_path(cr, key["x"], key["y"], key["width"],
                                   self._row_height, 8)
                cr.set_source_rgba(red, green, blue, 1.0)
                cr.fill_preserve()
                if selected:
                    cr.set_source_rgba(1.0, 1.0, 1.0, 0.98)
                    cr.set_line_width(2.0)
                else:
                    cr.set_source_rgba(1.0, 1.0, 1.0, 0.18)
                    cr.set_line_width(1.0)
                cr.stroke()

                luminance = 0.299 * red + 0.587 * green + 0.114 * blue
                if luminance >= 0.7:
                    cr.set_source_rgba(0.07, 0.07, 0.09, 0.98)
                else:
                    cr.set_source_rgba(1.0, 1.0, 1.0, 0.98)
                cr.save()
                _rounded_rect_path(cr, key["x"], key["y"], key["width"],
                                   self._row_height, 8)
                cr.clip()
                # Fit the label into the key: shrink long text instead of
                # clipping it, and give arrow glyphs a larger size.
                font_size = 13.0 if key["label"] in ("↑", "↓", "←", "→") else 9.0
                cr.set_font_size(font_size)
                extents = cr.text_extents(key["label"])
                max_width = key["width"] - 6
                if extents.width > max_width > 0:
                    font_size = max(6.0, font_size * max_width / extents.width)
                    cr.set_font_size(font_size)
                    extents = cr.text_extents(key["label"])
                cr.move_to(
                    key["x"] + (key["width"] - extents.width) / 2 - extents.x_bearing,
                    key["y"] + self._row_height / 2
                    - (extents.y_bearing + extents.height / 2),
                )
                cr.show_text(key["label"])
                cr.restore()
            cr.restore()

else:
    EditorKeyboard = None  # type: ignore[assignment]


# -- window -----------------------------------------------------------------------


def build_window(application=None):
    """Build the GTK window. Caller must have HAVE_GUI checked."""
    # Custom config file (Data section below): while a `config_path`
    # pointer is set the pointed-at file holds all settings. A corrupt
    # custom file is blocked mode (like mouse-control/sticky-notes):
    # never overwrite it; work from built-in storage until the user
    # fixes/replaces the file or clears the setting.
    custom_path = config_mod.read_pointer()
    data_blocked = False
    if custom_path:
        exists, valid, _err = config_mod.probe_config_file(custom_path)
        if exists and not valid:
            data_blocked = True
            data_path = config_mod.CONFIG_PATH
        else:
            data_path = custom_path
    else:
        data_path = config_mod.CONFIG_PATH
    cfg, _mtime = config_mod.load_config(data_path)
    data_state = {
        "custom_path": custom_path,
        "blocked": data_blocked,
        "config_path": data_path,
    }
    state = {
        "editor_mode_id": (cfg["selection"].get("selectedModeId")
                           or PROGRAMMER_MODE_PRESETS[0]["id"]),
        "editor_key_id": "esc",
        "updating": False,
        "brightness_dirty": False,
        "brightness_timer": None,
    }

    window = Adw.ApplicationWindow(title=APP_TITLE)
    if application is not None:
        # Associate before presenting so the X11 surface picks up the
        # application ID (WM_CLASS) from the start.
        window.set_application(application)
    window.set_default_size(780, 640)
    window.set_icon_name(APP_ID)

    toolbar = Adw.ToolbarView()
    header_bar = Adw.HeaderBar()
    header_bar.set_decoration_layout(":minimize,maximize,close")
    toolbar.add_top_bar(header_bar)
    window.set_content(toolbar)

    scroller = Gtk.ScrolledWindow()
    scroller.set_propagate_natural_height(True)
    toolbar.set_content(scroller)

    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    content.set_margin_top(12)
    content.set_margin_bottom(12)
    content.set_margin_start(12)
    content.set_margin_end(12)
    scroller.set_child(content)

    display = Gdk.Display.get_default()
    main_css = Gtk.CssProvider()
    main_css.load_from_data(
        b"""
        .section-title { font-weight: bold; margin-top: 6px; }
        .status-title { font-size: 15px; font-weight: bold; }
        .status-error { color: @error_color; }
        """
    )
    if display is not None:
        Gtk.StyleContext.add_provider_for_display(
            display, main_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    dyn_counter = [0]

    def _color_css(css_class, color, selected, radius=8):
        red, green, blue = color.get("red", 0), color.get("green", 0), color.get("blue", 0)
        border = ("rgba(255, 255, 255, 0.98)" if selected
                  else "rgba(255, 255, 255, 0.18)")
        return (
            f".{css_class} {{ background-color: {css_rgb(red, green, blue)}; "
            f"color: {get_readable_text_color(color)}; "
            f"border: 2px solid {border}; border-radius: {radius}px; }}"
        ).encode()

    def make_color_button(label, color, on_click, selected=False, radius=8):
        button = Gtk.Button(label=label)
        button.set_hexpand(True)
        dyn_counter[0] += 1
        css_class = f"rrc-dyn-{dyn_counter[0]}"
        button.add_css_class(css_class)
        provider = Gtk.CssProvider()
        holder = {"button": button, "provider": provider, "radius": radius,
                  "css_class": css_class}
        update_color_button(holder, color, selected)
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )
        button.connect("clicked", lambda _b, c=color: on_click(c))
        return holder

    def update_color_button(holder, color, selected):
        holder["provider"].load_from_data(
            _color_css(holder["css_class"], color, selected, holder["radius"])
        )

    def save_and_refresh(patch=None):
        if patch:
            cfg["selection"] = {**cfg["selection"], **patch}
        if data_state["blocked"]:
            # Built-in fallback while the custom file is unreadable: save
            # to the default file, then restore the pointer in it (the
            # save strips it) so the custom path is not lost.
            saved = config_mod.save_config(cfg, config_mod.CONFIG_PATH)
            if data_state["custom_path"]:
                config_mod.write_pointer(data_state["custom_path"])
        else:
            saved = config_mod.save_config(cfg, data_state["config_path"])
        cfg.clear()
        cfg.update(saved)
        refresh_selection_ui()

    # -- status header ------------------------------------------------------

    status_title = Gtk.Label(label="Loading…")
    status_title.set_xalign(0)
    status_title.add_css_class("status-title")
    content.append(status_title)

    status_detail = Gtk.Label(label="")
    status_detail.set_xalign(0)
    status_detail.set_wrap(True)
    content.append(status_detail)

    status_note = Gtk.Label(label="")
    status_note.set_xalign(0)
    status_note.set_wrap(True)
    content.append(status_note)

    def refresh_status():
        status = config_mod.load_status()
        if not status:
            status_title.set_text("Daemon not running yet")
            status_detail.set_text(
                "Start razer-keyboard-rgb-controld (install.sh does this) "
                "to see the keyboard status."
            )
            status_note.set_text("")
            return
        keyboard = status.get("keyboard")
        if keyboard:
            status_title.set_text(keyboard.get("name") or "Razer keyboard")
            parts = []
            if status.get("daemonVersion"):
                parts.append(f"OpenRazer {status['daemonVersion']}")
            if isinstance(keyboard.get("brightness"), (int, float)):
                parts.append(f"Brightness {round(keyboard['brightness'])}%")
            if keyboard.get("firmwareVersion"):
                parts.append(f"FW {keyboard['firmwareVersion']}")
            status_detail.set_text(" • ".join(parts) or "Detected over OpenRazer")
        else:
            status_title.set_text("No keyboard detected")
            status_detail.set_text(status.get("reason") or "")
        notes = []
        others = status.get("otherDevices") or []
        if others:
            notes.append(f"Also detected: {', '.join(str(o) for o in others)}")
        if status.get("applying") or status.get("restorePending"):
            notes.append("Applying preset…")
        status_note.set_text("\n".join(notes))
        if status.get("lastError"):
            status_note.add_css_class("status-error")
            status_note.set_text(
                (status_note.get_text() + "\n" if status_note.get_text() else "")
                + str(status["lastError"])
            )
        else:
            status_note.remove_css_class("status-error")

    refresh_button = Gtk.Button(label="Refresh")
    header_bar.pack_end(refresh_button)

    # -- static colors --------------------------------------------------------

    content.append(_section_label("Static colors"))
    static_holders = {}
    for row_presets in PRIMARY_COLOR_ROWS:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        for preset in row_presets:
            holder = make_color_button(
                preset["label"], preset,
                lambda color, pid=preset["id"]: save_and_refresh(
                    color_patch(cfg["selection"], pid)
                ),
            )
            static_holders[preset["id"]] = (holder, preset)
            row.append(holder["button"])
        content.append(row)

    # -- custom modes -----------------------------------------------------------

    content.append(_section_label("Custom modes"))
    mode_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    mode_buttons = {}
    for preset in PROGRAMMER_MODE_PRESETS:
        button = Gtk.Button(label=preset["label"])
        button.set_hexpand(True)
        mode_buttons[preset["id"]] = button
        button.connect(
            "clicked",
            lambda _b, mid=preset["id"]: _select_mode(mid, apply=True),
        )
        mode_row.append(button)
    content.append(mode_row)

    # -- mode editor --------------------------------------------------------------

    content.append(_section_label("Mode editor"))
    editor_label = Gtk.Label(label="")
    editor_label.set_xalign(0)
    editor_label.set_wrap(True)
    content.append(editor_label)

    preview = build_keyboard_editor_preview_layout()
    placed_keys = [
        {
            "id": placed["keyDef"]["id"],
            "label": placed["keyDef"]["label"],
            "x": placed["x"],
            "y": placed["y"],
            "width": placed["widthPx"],
        }
        for row_layout in preview["rowLayouts"]
        for placed in row_layout["keys"]
    ]
    editor_keyboard = EditorKeyboard(
        placed_keys,
        KEYBOARD_EDITOR_ROW_HEIGHT_PX,
        lambda key_id: _select_editor_key(key_id),
    )
    content.append(editor_keyboard)

    editor_hint = Gtk.Label(
        label="Click a key, then paint it with a swatch or the custom color below.",
    )
    editor_hint.set_xalign(0)
    editor_hint.set_wrap(True)
    content.append(editor_hint)

    for row_presets in PRIMARY_COLOR_ROWS:
        palette_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        for preset in row_presets:
            holder = make_color_button(
                preset["label"], preset,
                lambda color: _paint_editor_key(
                    {"red": color["red"], "green": color["green"], "blue": color["blue"]}
                ),
            )
            palette_row.append(holder["button"])
        content.append(palette_row)

    editor_color_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    editor_color_button = Gtk.ColorButton()
    editor_color_row.append(editor_color_button)
    paint_button = Gtk.Button(label="Paint")
    editor_color_row.append(paint_button)
    content.append(editor_color_row)

    editor_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    apply_mode_button = Gtk.Button(label="Apply Mode")
    reset_mode_button = Gtk.Button(label="Reset Mode")
    editor_actions.append(apply_mode_button)
    editor_actions.append(reset_mode_button)
    content.append(editor_actions)

    def _current_editor_layout():
        return get_editor_layout(cfg["customModeLayouts"], state["editor_mode_id"])

    def _select_editor_key(key_id):
        state["editor_key_id"] = key_id
        repaint_editor()

    def _paint_editor_key(color):
        layout = paint_mode_key(
            cfg["customModeLayouts"], state["editor_mode_id"],
            state["editor_key_id"], color,
        )
        cfg["customModeLayouts"][state["editor_mode_id"]] = layout
        save_and_refresh(mode_patch(cfg["selection"], state["editor_mode_id"]))

    def repaint_editor():
        layout = _current_editor_layout()
        preset = mode_preset_by_id(state["editor_mode_id"])
        selected_def = KEYBOARD_EDITOR_KEY_MAP.get(state["editor_key_id"])
        selected_label = selected_def["label"] if selected_def else "?"
        selected_color = (
            read_key_color_from_layout(layout, selected_def) if selected_def
            else {"red": 0, "green": 0, "blue": 0}
        )
        editor_label.set_text(
            f"Editing {preset['label']} • Selected {selected_label} "
            f"{rgb_to_hex(selected_color['red'], selected_color['green'], selected_color['blue'])}"
        )
        editor_keyboard.set_frame(
            {
                key_id: read_key_color_from_layout(layout, key_def)
                for key_id, key_def in KEYBOARD_EDITOR_KEY_MAP.items()
            },
            state["editor_key_id"],
        )

    def _select_mode(mode_id, apply=False):
        state["editor_mode_id"] = mode_id
        if apply:
            cfg["customModeLayouts"][mode_id] = _current_editor_layout()
            save_and_refresh(mode_patch(cfg["selection"], mode_id))
        else:
            refresh_selection_ui()

    paint_button.connect(
        "clicked",
        lambda _b: _paint_editor_key(_rgb_from_rgba(editor_color_button.get_rgba())),
    )
    apply_mode_button.connect(
        "clicked",
        lambda _b: _select_mode(state["editor_mode_id"], apply=True),
    )

    def _reset_mode():
        mode_id = state["editor_mode_id"]
        cfg["customModeLayouts"][mode_id] = default_mode_layout(mode_id)
        save_and_refresh(mode_patch(cfg["selection"], mode_id))

    reset_mode_button.connect("clicked", lambda _b: _reset_mode())

    # -- custom color ---------------------------------------------------------------

    content.append(_section_label("Custom color"))
    custom_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    custom_color_button = Gtk.ColorButton()
    custom_row.append(custom_color_button)
    custom_hex_label = Gtk.Label(label="")
    custom_row.append(custom_hex_label)
    content.append(custom_row)

    def _on_custom_color_set(_button):
        if state["updating"]:
            return
        rgb = _rgb_from_rgba(custom_color_button.get_rgba())
        custom_hex_label.set_text(
            rgb_to_hex(rgb["red"], rgb["green"], rgb["blue"])
        )
        save_and_refresh(custom_color_patch(cfg["selection"],
                                            rgb["red"], rgb["green"], rgb["blue"]))

    custom_color_button.connect("color-set", _on_custom_color_set)

    # -- effects -----------------------------------------------------------------------

    content.append(_section_label("Effects"))
    effect_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    effect_buttons = {}
    for effect_id, label in EFFECT_PRESETS:
        button = Gtk.Button(label=label)
        button.set_hexpand(True)
        effect_buttons[effect_id] = button
        button.connect(
            "clicked",
            lambda _b, eid=effect_id: save_and_refresh(
                effect_patch(cfg["selection"], eid)
            ),
        )
        effect_row.append(button)
    content.append(effect_row)

    # -- brightness -----------------------------------------------------------------------

    content.append(_section_label("Brightness"))
    brightness_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    brightness_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
    brightness_scale.set_hexpand(True)
    brightness_row.append(brightness_scale)
    brightness_value = Gtk.Label(label="—")
    brightness_value.set_width_chars(4)
    brightness_row.append(brightness_value)
    content.append(brightness_row)

    brightness_presets_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    brightness_buttons = {}
    for value in BRIGHTNESS_PRESET_VALUES:
        button = Gtk.Button(label=f"{value}%")
        button.set_hexpand(True)
        brightness_buttons[value] = button
        button.connect(
            "clicked",
            lambda _b, v=value: save_and_refresh(brightness_patch(v)),
        )
        brightness_presets_row.append(button)
    content.append(brightness_presets_row)

    # -- Data (custom config file) --------------------------------------------
    # Mirrors mouse-control's Data group: all settings in one JSON file at
    # a user-chosen path (handy for backups; re-Set the same path after a
    # reinstall to restore). The path itself is the `config_path` pointer
    # in the default file (config.py); switching is live for both this UI
    # and the daemon, no restart.
    data_group = Adw.PreferencesGroup(
        title="Data",
        description="Store all keyboard settings in a single file — handy "
                    "for backups. After a reinstall, set the same path "
                    "again to restore everything. Selecting a folder "
                    "uses razer-keyboard-rgb-control.json inside it.")
    data_row = Adw.ActionRow(title="Config File")
    data_entry = Gtk.Entry(
        text=data_state["custom_path"],
        width_chars=30,
        placeholder_text="No file — built-in storage",
        tooltip_text="Path to the JSON config file, or a folder "
                     "containing razer-keyboard-rgb-control.json")
    data_entry.set_hexpand(True)
    data_entry.set_valign(Gtk.Align.CENTER)
    data_entry.connect("changed", lambda *_a: _sync_data_set_sensitivity())
    data_entry.connect("activate", lambda *_a: _apply_data_path(data_entry.get_text()))
    data_row.add_suffix(data_entry)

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
    choose_folder_button = Gtk.Button(
        label="Choose Folder…",
        tooltip_text="Use razer-keyboard-rgb-control.json in the "
                     "selected folder")
    choose_folder_button.add_css_class("flat")
    choose_file_button = Gtk.Button(
        label="Choose Existing File…",
        tooltip_text="Pick a config file to restore from")
    choose_file_button.add_css_class("flat")
    choose_folder_button.connect(
        "clicked", lambda _b: _choose_data_path(choose_popover, folder=True))
    choose_file_button.connect(
        "clicked", lambda _b: _choose_data_path(choose_popover, folder=False))
    choose_box.append(choose_folder_button)
    choose_box.append(choose_file_button)
    choose_popover.set_child(choose_box)
    choose_button.set_popover(choose_popover)
    data_row.add_suffix(choose_button)

    data_set_btn = Gtk.Button(
        label="Set", tooltip_text="Use this config file",
        valign=Gtk.Align.CENTER)
    data_set_btn.add_css_class("flat")
    data_set_btn.connect(
        "clicked", lambda _b: _apply_data_path(data_entry.get_text()))
    data_row.add_suffix(data_set_btn)

    data_clear_btn = Gtk.Button(
        label="Clear", tooltip_text="Stop using the config file",
        valign=Gtk.Align.CENTER)
    data_clear_btn.add_css_class("flat")
    data_clear_btn.connect("clicked", lambda _b: _apply_data_path(""))
    data_row.add_suffix(data_clear_btn)

    data_group.add(data_row)
    content.append(data_group)

    def _refresh_data_row():
        if data_state["blocked"]:
            data_row.set_subtitle(
                "The config file is unreadable — using built-in storage. "
                "Fix or replace the file, then set the path again.")
        elif data_state["custom_path"]:
            data_row.set_subtitle(
                "All keyboard settings are stored in this file.")
        else:
            data_row.set_subtitle(
                "Not using a config file — settings are kept in the "
                "built-in file.")
        data_clear_btn.set_visible(bool(data_state["custom_path"]))
        if not data_entry.has_focus():
            data_entry.set_text(data_state["custom_path"])
        _sync_data_set_sensitivity()

    def _sync_data_set_sensitivity():
        data_set_btn.set_sensitive(
            data_state["blocked"]
            or config_mod.resolve_config_path(data_entry.get_text())
            != data_state["custom_path"])

    def _choose_data_path(popover, folder=False):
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
                print("file chooser failed")
                return
            path = picked.get_path()
            if path:
                data_entry.set_text(config_mod.resolve_config_path(path))
                _sync_data_set_sensitivity()

        if folder:
            dialog.select_folder(window, None, _done, None)
        else:
            dialog.open(window, None, _done, None)

    def _show_data_dialog(title, body, confirm_label=None,
                          destructive=False, on_confirm=None):
        """One-shot confirm/info dialog (Adw.AlertDialog where available,
        Adw.MessageDialog otherwise — same response-id protocol)."""
        if hasattr(Adw, "AlertDialog"):
            dlg = Adw.AlertDialog.new(title, body)
        else:
            dlg = Adw.MessageDialog.new(window, title, body)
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
        dlg.present(window)

    def _data_error_dialog(target, error):
        _show_data_dialog(
            "Cannot Use This File",
            "“{}” is not a valid Razer Keyboard RGB config file ({}). "
            "Nothing was changed.".format(target, error or "invalid format"))

    def _apply_data_path(entered):
        target = config_mod.resolve_config_path(entered)
        if target == data_state["custom_path"] and not data_state["blocked"]:
            return
        if not target:
            _show_data_dialog(
                "Stop Using the Config File?",
                "Keyboard settings will be stored in the built-in location "
                "again. The config file itself is left untouched, and "
                "changes made from now on will not be written to it.",
                "Use Built-in Storage", destructive=True,
                on_confirm=_clear_data_path)
            return
        exists, valid, error = config_mod.probe_config_file(target)
        if exists and not valid:
            _data_error_dialog(target, error)
            return
        if exists:
            _show_data_dialog(
                "Use This Config File?",
                "“{}” will replace the settings currently loaded (their "
                "copies in the old location are kept). Applies immediately "
                "— no restart needed.".format(target),
                "Use File", destructive=True,
                on_confirm=lambda: _use_existing_data_file(target))
            return
        _show_data_dialog(
            "Create Config File?",
            "“{}” does not exist yet. It will be created with your "
            "current settings.".format(target),
            "Create", on_confirm=lambda: _create_data_file(target))

    def _use_existing_data_file(target):
        try:
            config_mod.write_pointer(target)
        except OSError as exc:
            _data_error_dialog(target, str(exc))
            return
        data_state["custom_path"] = target
        data_state["config_path"] = target
        data_state["blocked"] = False
        fresh, _mtime = config_mod.load_config(target)
        cfg.clear()
        cfg.update(fresh)
        refresh_selection_ui()
        _refresh_data_row()

    def _create_data_file(target):
        try:
            # Seed the target first, then the pointer: the daemon must
            # never see a pointer to a missing file.
            saved = config_mod.save_config(cfg, target)
            config_mod.write_pointer(target)
        except OSError as exc:
            _data_error_dialog(target, str(exc))
            return
        cfg.clear()
        cfg.update(saved)
        data_state["custom_path"] = target
        data_state["config_path"] = target
        data_state["blocked"] = False
        _refresh_data_row()

    def _clear_data_path():
        # One atomic replace of the default file: current settings, no
        # pointer key — seed + unpointer in a single step for the daemon.
        try:
            saved = config_mod.save_config(cfg, config_mod.CONFIG_PATH)
        except OSError as exc:
            _show_data_dialog(
                "Cannot Use Built-in Storage",
                "Writing {} failed ({}). Nothing was changed.".format(
                    config_mod.CONFIG_PATH, exc))
            return
        cfg.clear()
        cfg.update(saved)
        data_state["custom_path"] = ""
        data_state["config_path"] = config_mod.CONFIG_PATH
        data_state["blocked"] = False
        _refresh_data_row()

    _refresh_data_row()

    def _brightness_apply_now():
        state["brightness_timer"] = None
        state["brightness_dirty"] = False
        save_and_refresh(brightness_patch(int(brightness_scale.get_value())))

    def _on_brightness_changed(_scale):
        value = int(_scale.get_value())
        brightness_value.set_text(f"{value}%")
        if state["updating"]:
            return
        state["brightness_dirty"] = True
        if state["brightness_timer"] is not None:
            GLib.source_remove(state["brightness_timer"])

        def _fire():
            _brightness_apply_now()
            return GLib.SOURCE_REMOVE

        state["brightness_timer"] = GLib.timeout_add(
            BRIGHTNESS_DEBOUNCE_MS, _fire
        )

    brightness_scale.connect("value-changed", _on_brightness_changed)

    # -- selection UI refresh ----------------------------------------------------------------

    def refresh_selection_ui():
        selection = cfg["selection"]
        state["updating"] = True
        try:
            for color_id, (holder, preset) in static_holders.items():
                active = selection.get("selectedColorId") == color_id \
                    and selection.get("selectedEffectId") != "breathe"
                update_color_button(holder, preset, active)
            custom_active = selection.get("selectedColorId") == "custom" \
                and selection.get("selectedEffectId") != "breathe"
            custom_color = selection.get("customColor") or {"red": 0, "green": 255, "blue": 0}
            custom_color_button.set_rgba(_rgba_from_rgb(custom_color))
            custom_hex_label.set_text(
                rgb_to_hex(custom_color.get("red", 0), custom_color.get("green", 0),
                           custom_color.get("blue", 0))
            )
            for mode_id, button in mode_buttons.items():
                _set_active(button, selection.get("selectedModeId") == mode_id
                            and not selection.get("selectedEffectId"))
            for effect_id, button in effect_buttons.items():
                _set_active(button, selection.get("selectedEffectId") == effect_id)
            percent = selection.get("selectedBrightnessPercent", 100)
            brightness_scale.set_value(percent)
            brightness_value.set_text(f"{int(percent)}%")
            for value, button in brightness_buttons.items():
                _set_active(button, int(percent) == value)
            editor_color_button.set_rgba(_rgba_from_rgb(custom_color))
            if state["editor_mode_id"] not in mode_buttons:
                state["editor_mode_id"] = PROGRAMMER_MODE_PRESETS[0]["id"]
        finally:
            state["updating"] = False
        repaint_editor()

    def _refresh_all(_button=None):
        refresh_status()
        if not state["brightness_dirty"]:
            fresh, _mtime = config_mod.load_config(data_state["config_path"])
            cfg.clear()
            cfg.update(fresh)
            refresh_selection_ui()

    refresh_button.connect("clicked", _refresh_all)

    window.present()
    refresh_status()
    refresh_selection_ui()

    def _auto_refresh():
        _refresh_all()
        return True

    GLib.timeout_add_seconds(AUTO_REFRESH_SECONDS, _auto_refresh)
    return window


def _section_label(text):
    label = Gtk.Label(label=text)
    label.set_xalign(0)
    label.add_css_class("section-title")
    return label


def _set_active(button, active):
    if active:
        button.add_css_class("suggested-action")
    else:
        button.remove_css_class("suggested-action")


def main(argv=None):
    if not HAVE_GUI:
        print(
            "error: GTK 4 / libadwaita Python bindings (PyGObject) not found.\n"
            "Install with (Debian/Ubuntu): "
            "sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1",
            file=sys.stderr,
        )
        return 2
    argv = list(sys.argv if argv is None else argv)
    # The Shell docks windows by WM_CLASS, which Gtk derives from the
    # program name (argv[0] would be this script's filename). Present
    # the application ID instead so the window matches the desktop
    # entry (and its icon) when launched through the python3 wrapper.
    if argv:
        argv[0] = APP_ID
    GLib.set_prgname(APP_ID)
    app = Adw.Application(application_id=APP_ID)

    def on_activate(application):
        build_window(application)

    app.connect("activate", on_activate)
    return app.run(argv)


if __name__ == "__main__":
    raise SystemExit(main())
