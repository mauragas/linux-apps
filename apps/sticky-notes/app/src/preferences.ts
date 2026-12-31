import Adw from "gi://Adw";
import Gdk from "gi://Gdk?version=4.0";
import Gio from "gi://Gio";
import GLib from "gi://GLib";
import Gtk from "gi://Gtk?version=4.0";
import Pango from "gi://Pango";

import type { Application } from "./application.js";
import {
  begin_data_file_switch,
  data_file_blocked,
  data_file_mode,
  probe_data_file,
  resolve_data_file_path,
  save_notes,
} from "./store.js";
import {
  customizable_styles,
  DEFAULT_TOOLBAR_LAYOUT,
  get_toolbar_layout,
  Note,
  parse_style_colors,
  parse_toolbar_layout,
  serialize_toolbar_layout,
  set_toolbar_layout,
  settings,
  STYLE_COLOR_DEFAULTS,
  STYLE_COLOR_FIELDS,
  Style,
  StyleColors,
  style_color_key,
  styles,
  TOOLBAR_BUTTON_ICONS,
  toolbar_button_label,
  type ToolbarButtonLayoutEntry,
} from "./util.js";

const APP_ID = "io.github.mauragas.sticky-notes";
const DESKTOP_ID = `${APP_ID}.desktop`;

// `-i` (see application.ts): at login, only reopen notes that were left
// open instead of also popping up an empty All Notes window.
const AUTOSTART_FLAG = "-i";

// Deliberately Adw.PreferencesWindow, not the Adw.PreferencesDialog
// that replaces it since libadwaita 1.6: a dialog must be presented
// inside a parent window (making that note unusable while open),
// while this window stays independent and non-modal so notes remain
// usable underneath (see show_preferences_window). The deprecated
// class still works on every supported runtime (libadwaita 1.5-1.7).
let preferences_window: Adw.PreferencesWindow | null = null; // NOSONAR(S1874) intentional, see rationale above

/** Path of the per-user XDG autostart entry that enables start on boot. */
export function autostart_path() {
  return GLib.build_filenamev([
    GLib.get_user_config_dir(),
    "autostart",
    DESKTOP_ID,
  ]);
}

function load_keyfile(path: string): GLib.KeyFile | null {
  const keyfile = new GLib.KeyFile();
  try {
    keyfile.load_from_file(path, GLib.KeyFileFlags.NONE);
    return keyfile;
  } catch {
    return null;
  }
}

/**
 * Whether Sticky Notes currently starts on boot. The XDG autostart file
 * is the source of truth (other tools, e.g. GNOME Tweaks, can edit it),
 * so this reads the file rather than any stored setting.
 */
export function is_start_on_boot_enabled() {
  const keyfile = load_keyfile(autostart_path());
  if (!keyfile) return false;

  const entry = "Desktop Entry";
  try {
    if (keyfile.get_boolean(entry, "Hidden")) return false;
  } catch {
    // No Hidden key: treated as not hidden.
  }
  try {
    const value = keyfile.get_string(entry, "X-GNOME-Autostart-enabled");
    if (value?.toLowerCase() === "false") return false;
  } catch {
    // No X-GNOME-Autostart-enabled key: autostart defaults to enabled.
  }
  return true;
}

/**
 * Mirror the autostart state into the `start-on-boot` setting. The file
 * above stays authoritative; the setting only records the last state
 * seen here, so it stays correct even if the entry is edited elsewhere.
 */
function sync_start_on_boot_setting(enabled: boolean) {
  try {
    settings.set_boolean("start-on-boot", enabled);
  } catch (error) {
    console.error(error);
  }
}

/** Installed `io.github.mauragas.sticky-notes.desktop`, if any (XDG dirs). */
function find_installed_desktop_file() {
  const dirs = [
    GLib.get_user_data_dir(),
    ...GLib.get_system_data_dirs(),
  ];
  for (const dir of dirs) {
    const path = GLib.build_filenamev([dir, "applications", DESKTOP_ID]);
    if (Gio.File.new_for_path(path).query_exists(null)) return path;
  }
  return null;
}

/** Autostart entry based on the installed desktop file (or a minimal one). */
function build_autostart_keyfile() {
  const keyfile = new GLib.KeyFile();
  const entry = "Desktop Entry";

  const filename = find_installed_desktop_file();
  let loaded = false;
  if (filename) {
    try {
      keyfile.load_from_file(filename, GLib.KeyFileFlags.NONE);
      loaded = true;
    } catch (error) {
      console.error(error);
    }
  }
  if (!loaded) {
    // Not installed (e.g. running from the build tree): fall back to a
    // minimal entry launching the app by name, like the installed one.
    keyfile.set_string(entry, "Type", "Application");
    keyfile.set_string(entry, "Name", _("Sticky Notes"));
    keyfile.set_string(entry, "Comment", _("Pin notes to your desktop"));
    keyfile.set_string(entry, "Exec", APP_ID);
    keyfile.set_string(entry, "Icon", APP_ID);
    keyfile.set_string(entry, "Terminal", "false");
    keyfile.set_string(entry, "Categories", "GNOME;GTK;Utility;");
  }

  let exec = "";
  try {
    exec = keyfile.get_string(entry, "Exec") ?? "";
  } catch {
    exec = "";
  }
  const args = exec.split(/\s+/).filter(Boolean);
  if (args.length === 0) args.push(APP_ID);
  if (!args.includes(AUTOSTART_FLAG)) args.push(AUTOSTART_FLAG);
  keyfile.set_string(entry, "Exec", args.join(" "));
  keyfile.set_boolean(entry, "Hidden", false);
  keyfile.set_string(entry, "X-GNOME-Autostart-enabled", "true");

  return keyfile;
}

/**
 * Enable or disable starting Sticky Notes on login by writing or
 * deleting `~/.config/autostart/io.github.mauragas.sticky-notes.desktop`.
 * Returns whether the requested state is in effect afterwards.
 */
export function set_start_on_boot_enabled(enabled: boolean) {
  try {
    const path = autostart_path();
    if (!enabled) {
      const file = Gio.File.new_for_path(path);
      if (file.query_exists(null)) file.delete(null);
      sync_start_on_boot_setting(false);
      return !is_start_on_boot_enabled();
    }

    GLib.mkdir_with_parents(GLib.path_get_dirname(path), 0o755);
    if (!build_autostart_keyfile().save_to_file(path)) return false;
    sync_start_on_boot_setting(true);
    return is_start_on_boot_enabled();
  } catch (error) {
    console.error(error);
    return false;
  }
}

type StyleColorField = (typeof STYLE_COLOR_FIELDS)[number];

// Fields shown in the Colors page: the active mode's bg/header/fg
// plus the mode-shared ink/link (see slot_for in
// show_preferences_window).
const COLOR_DISPLAY_FIELDS = ["bg", "header", "fg", "ink", "link"] as const;
type ColorDisplayField = (typeof COLOR_DISPLAY_FIELDS)[number];

const STYLE_COLOR_FIELD_LABELS: Record<ColorDisplayField, string> = {
  bg: _("Background"),
  header: _("Header"),
  fg: _("Text"),
  ink: _("Selection"),
  link: _("Link"),
};

function rgba_from_hex(hex: string) {
  const rgba = new Gdk.RGBA();
  rgba.parse(hex);
  return rgba;
}

function hex_from_rgba(rgba: Gdk.RGBA) {
  const channel = (value: number) =>
    Math.round(Math.min(1, Math.max(0, value)) * 255)
      .toString(16)
      .padStart(2, "0");
  return `#${channel(rgba.red)}${channel(rgba.green)}${channel(rgba.blue)}`;
}

/** Font description to show in the picker: the setting, or the system font. */
function current_font_desc() {
  let font = "";
  try {
    font = settings.get_string("font");
  } catch {
    font = "";
  }
  if (font) return Pango.FontDescription.from_string(font);
  const system = Gtk.Settings.get_default()?.gtk_font_name;
  return Pango.FontDescription.from_string(system ?? "Sans 11");
}

export function show_preferences_window(application: Application) {
  // A closed preferences window is invisible but not yet disposed: the
  // widget "destroy" signal fires only at dispose time, which the JS
  // reference below itself postpones indefinitely. Presenting such a
  // stale window yields a zombie ("A window is shown after it has been
  // destroyed") whose headerbar close button and shortcuts are dead, so
  // only a still-visible window counts as the live singleton. The
  // close-request handler below clears the reference synchronously on
  // every close path, and the destroy handler is identity-guarded so a
  // late dispose of a previous window cannot clear a newer one.
  if (preferences_window?.get_visible()) {
    preferences_window.present();
    return;
  }
  preferences_window = null;

  // Deliberately NOT transient-for or modal to the window it was opened
  // from: as a modal transient it was placed over (replacing) that note
  // window, grouped with it by the window manager, and the note could
  // not be used while preferences were open. As an independent
  // application window it gets its own placement and the notes stay
  // usable underneath it. Registered with the application (instead of
  // inheriting it via transient-for) so the app still tracks and
  // tears it down with the other windows.
  const prefs = new Adw.PreferencesWindow({
    title: _("Preferences"),
    application,
    modal: false,
  });
  // AdwPreferencesWindow's template defaults modal to true and wins
  // over the construction property above, so clear it explicitly
  // before the window is mapped.
  prefs.set_modal(false);
  preferences_window = prefs;

  // Disconnects for the settings/style-manager handlers registered
  // below; run once when the window starts closing (see above) so
  // stale closures cannot retain this window's widget tree or fire on
  // destroyed widgets during later settings changes.
  const cleanups: Array<() => void> = [];
  let cleaned_up = false;
  const cleanup = () => {
    if (cleaned_up) return;
    cleaned_up = true;
    for (const disconnect of cleanups) disconnect();
  };
  prefs.connect("close-request", () => {
    if (preferences_window === prefs) preferences_window = null;
    cleanup();
  });
  prefs.connect("destroy", () => {
    if (preferences_window === prefs) preferences_window = null;
    cleanup();
  });

  const page = new Adw.PreferencesPage({
    title: _("General"),
    icon_name: "preferences-system-symbolic",
  });

  // -- Appearance ---------------------------------------------------------

  const appearance_group = new Adw.PreferencesGroup({
    title: _("Appearance"),
  });

  const scheme_labels = [
    _("Follow System Style"),
    _("Light"),
    _("Prefer Light"),
    _("Prefer Dark"),
    _("Dark"),
  ];
  const clamp_scheme = (value: number) =>
    Math.min(scheme_labels.length - 1, Math.max(0, value));
  const scheme_row = new Adw.ComboRow({
    title: _("Color Scheme"),
    model: Gtk.StringList.new(scheme_labels),
    selected: clamp_scheme(settings.get_int("color-scheme")),
  });
  let scheme_updating = false;
  scheme_row.connect("notify::selected", () => {
    if (!scheme_updating) {
      settings.set_int("color-scheme", scheme_row.selected);
    }
  });
  const scheme_changed_id = settings.connect("changed::color-scheme", () => {
    const value = clamp_scheme(settings.get_int("color-scheme"));
    if (value !== scheme_row.selected) {
      scheme_updating = true;
      scheme_row.selected = value;
      scheme_updating = false;
    }
  });
  cleanups.push(() => settings.disconnect(scheme_changed_id));
  appearance_group.add(scheme_row);
  page.add(appearance_group);

  // -- Notes --------------------------------------------------------------

  const notes_group = new Adw.PreferencesGroup({
    title: _("Notes"),
    description: _("Defaults for newly created notes."),
  });

  const style_index = styles.indexOf(
    settings.get_enum("default-style") as Style,
  );
  const style_row = new Adw.ComboRow({
    title: _("Default Style"),
    // Numbered, not color-named: colors are customizable below.
    model: Gtk.StringList.new(
      styles.map((_style, i) => `${_("Style")} ${i + 1}`),
    ),
    selected: Math.max(0, style_index),
  });
  let style_updating = false;
  style_row.connect("notify::selected", () => {
    if (!style_updating) {
      settings.set_enum("default-style", styles[style_row.selected]);
    }
  });
  const style_changed_id = settings.connect("changed::default-style", () => {
    const index = styles.indexOf(settings.get_enum("default-style") as Style);
    if (index >= 0 && index !== style_row.selected) {
      style_updating = true;
      style_row.selected = index;
      style_updating = false;
    }
  });
  cleanups.push(() => settings.disconnect(style_changed_id));
  notes_group.add(style_row);

  const make_size_row = (key: string, title: string) => {
    const size_row = new Adw.SpinRow({
      title,
      adjustment: new Gtk.Adjustment({
        lower: 120,
        upper: 3840,
        step_increment: 10,
        page_increment: 100,
      }),
      digits: 0,
    });
    size_row.add_suffix(
      new Gtk.Label({ label: _("px"), css_classes: ["dim-label"] }),
    );
    settings.bind(key, size_row, "value", Gio.SettingsBindFlags.DEFAULT);
    return size_row;
  };
  notes_group.add(make_size_row("default-note-width", _("Default Width")));
  notes_group.add(make_size_row("default-note-height", _("Default Height")));

  const confirm_row = new Adw.SwitchRow({
    title: _("Confirm Note Deletion"),
    subtitle: _("Ask before deleting a note"),
  });
  settings.bind(
    "confirm-delete",
    confirm_row,
    "active",
    Gio.SettingsBindFlags.DEFAULT,
  );
  notes_group.add(confirm_row);

  page.add(notes_group);

  // -- Arrangement (window snapping) --------------------------------------
  // Dragging/resizing snapping itself lives in the GNOME Shell extension
  // (a Wayland client cannot know or set absolute window positions); these
  // rows only own the shared settings it reads. Without the extension they
  // are inert, hence the subtitle.

  const arrangement_group = new Adw.PreferencesGroup({
    title: _("Arrangement"),
    description: _(
      "Snap a note to its neighbours while dragging. Hold Ctrl during a drag to move freely.",
    ),
  });

  const snap_row = new Adw.SwitchRow({
    title: _("Snap Notes Together"),
    subtitle: _("Align and tile notes when dragging (requires the GNOME Shell extension)"),
  });
  settings.bind(
    "snap-to-notes",
    snap_row,
    "active",
    Gio.SettingsBindFlags.DEFAULT,
  );
  arrangement_group.add(snap_row);

  // Keep in sync with the `snap-gap` schema range and SNAP_GAP_MAX_PX in
  // the extension's geometry.js (see the schema key comment).
  const SNAP_GAP_MAX = 64;
  const gap_row = new Adw.SpinRow({
    title: _("Snap Gap"),
    subtitle: _("Space kept between notes tiled edge-to-edge"),
    adjustment: new Gtk.Adjustment({
      lower: 0,
      upper: SNAP_GAP_MAX,
      step_increment: 1,
      page_increment: 8,
    }),
    digits: 0,
  });
  gap_row.add_suffix(new Gtk.Label({ label: _("px"), css_classes: ["dim-label"] }));
  settings.bind("snap-gap", gap_row, "value", Gio.SettingsBindFlags.DEFAULT);
  arrangement_group.add(gap_row);

  const sync_gap_sensitivity = () => {
    gap_row.sensitive = settings.get_boolean("snap-to-notes");
  };
  sync_gap_sensitivity();
  const snap_changed_id = settings.connect(
    "changed::snap-to-notes",
    sync_gap_sensitivity,
  );
  cleanups.push(() => settings.disconnect(snap_changed_id));

  page.add(arrangement_group);

  // -- Text ---------------------------------------------------------------

  const text_group = new Adw.PreferencesGroup({
    title: _("Text"),
  });

  const font_row = new Adw.ActionRow({
    title: _("Font"),
  });
  const font_button = new Gtk.FontDialogButton({
    font_desc: current_font_desc(),
    use_font: true,
    use_size: true,
    // See the GtkColorDialogButton note below: GTK 4.14 fails to
    // create the font dialog lazily as well.
    dialog: new Gtk.FontDialog(),
  });
  const font_reset = new Gtk.Button({
    icon_name: "edit-clear-symbolic",
    tooltip_text: _("Use System Font"),
    visible: false,
    css_classes: ["flat"],
  });
  font_row.add_suffix(font_reset);
  font_row.add_suffix(font_button);

  let font_updating = false;
  const update_font_row = () => {
    let font = "";
    try {
      font = settings.get_string("font");
    } catch {
      font = "";
    }
    font_row.subtitle = font || _("System Default");
    font_reset.visible = !!font;
    font_updating = true;
    font_button.font_desc = current_font_desc();
    font_updating = false;
  };
  font_button.connect("notify::font-desc", () => {
    if (font_updating) return;
    const desc = font_button.font_desc;
    if (desc) settings.set_string("font", desc.to_string());
  });
  font_reset.connect("clicked", () => {
    settings.set_string("font", "");
  });
  const font_changed_id = settings.connect("changed::font", update_font_row);
  cleanups.push(() => settings.disconnect(font_changed_id));
  update_font_row();
  text_group.add(font_row);

  const title_row = new Adw.SwitchRow({
    title: _("Show Note Title"),
    subtitle: _("First line in larger bold text"),
  });
  settings.bind(
    "show-note-title",
    title_row,
    "active",
    Gio.SettingsBindFlags.DEFAULT,
  );
  text_group.add(title_row);

  page.add(text_group);

  // -- Note Toolbar ---------------------------------------------------------

  const toolbar_group = new Adw.PreferencesGroup({
    title: _("Note Toolbar"),
    description: _(
      "Order and visibility of the buttons at the bottom of a note window. Changes apply immediately.",
    ),
  });

  let toolbar_layout: ToolbarButtonLayoutEntry[] = get_toolbar_layout();
  let toolbar_updating = false;
  const toolbar_rows: Adw.ActionRow[] = [];

  const write_toolbar_layout = () => {
    toolbar_updating = true;
    set_toolbar_layout(toolbar_layout);
    toolbar_updating = false;
  };

  const rebuild_toolbar_rows = () => {
    for (const row of toolbar_rows) toolbar_group.remove(row);
    toolbar_rows.length = 0;

    toolbar_layout.forEach((entry, index) => {
      const row = new Adw.ActionRow({
        title: toolbar_button_label(entry.id),
      });
      row.add_prefix(
        new Gtk.Image({ icon_name: TOOLBAR_BUTTON_ICONS[entry.id] }),
      );

      const up_button = new Gtk.Button({
        icon_name: "go-up-symbolic",
        tooltip_text: _("Move Up"),
        sensitive: index > 0,
        valign: Gtk.Align.CENTER,
        css_classes: ["flat"],
      });
      up_button.connect("clicked", () => {
        if (index === 0) return;
        const above = toolbar_layout[index - 1];
        toolbar_layout[index - 1] = toolbar_layout[index];
        toolbar_layout[index] = above;
        write_toolbar_layout();
        rebuild_toolbar_rows();
      });
      row.add_suffix(up_button);

      const down_button = new Gtk.Button({
        icon_name: "go-down-symbolic",
        tooltip_text: _("Move Down"),
        sensitive: index < toolbar_layout.length - 1,
        valign: Gtk.Align.CENTER,
        css_classes: ["flat"],
      });
      down_button.connect("clicked", () => {
        if (index >= toolbar_layout.length - 1) return;
        const below = toolbar_layout[index + 1];
        toolbar_layout[index + 1] = toolbar_layout[index];
        toolbar_layout[index] = below;
        write_toolbar_layout();
        rebuild_toolbar_rows();
      });
      row.add_suffix(down_button);

      const show_switch = new Gtk.Switch({
        active: entry.visible,
        tooltip_text: _("Show Button"),
        valign: Gtk.Align.CENTER,
      });
      show_switch.connect("notify::active", () => {
        if (toolbar_updating) return;
        entry.visible = show_switch.active;
        write_toolbar_layout();
      });
      row.add_suffix(show_switch);

      toolbar_group.add(row);
      toolbar_rows.push(row);
    });
  };
  rebuild_toolbar_rows();

  const toolbar_changed_id = settings.connect(
    "changed::toolbar-buttons",
    () => {
      if (toolbar_updating) return;
      const incoming = get_toolbar_layout();
      // Our own writes also land here if the signal arrives after
      // the guard cleared; an unchanged layout needs no rebuild.
      if (
        serialize_toolbar_layout(incoming) ===
        serialize_toolbar_layout(toolbar_layout)
      ) {
        return;
      }
      toolbar_layout = incoming;
      rebuild_toolbar_rows();
    },
  );
  cleanups.push(() => settings.disconnect(toolbar_changed_id));

  // Fresh entries: the shared default objects must never be mutated
  // by the visibility switches above.
  const toolbar_reset_row = new Adw.ActionRow({
    title: _("Reset to Default Order"),
  });
  const toolbar_reset_button = new Gtk.Button({
    label: _("Reset"),
    valign: Gtk.Align.CENTER,
    css_classes: ["flat"],
  });
  toolbar_reset_button.connect("clicked", () => {
    toolbar_layout = parse_toolbar_layout(DEFAULT_TOOLBAR_LAYOUT);
    write_toolbar_layout();
    rebuild_toolbar_rows();
  });
  toolbar_reset_row.add_suffix(toolbar_reset_button);
  toolbar_group.add(toolbar_reset_row);

  page.add(toolbar_group);

  // -- Startup ------------------------------------------------------------

  const group = new Adw.PreferencesGroup({
    title: _("Startup"),
    description: _("Sticky Notes can open automatically when you log in."),
  });

  const enabled = is_start_on_boot_enabled();
  sync_start_on_boot_setting(enabled);

  const row = new Adw.SwitchRow({
    title: _("Start on Boot"),
    subtitle: _("Reopen notes that were open at login"),
    active: enabled,
  });
  let updating = false;
  row.connect("notify::active", () => {
    if (updating) return;
    if (!set_start_on_boot_enabled(row.active)) {
      // Writing/removing the autostart entry failed: revert the switch
      // to the state that is actually in effect.
      updating = true;
      row.active = is_start_on_boot_enabled();
      updating = false;
    }
  });
  group.add(row);

  page.add(group);

  // -- Data file ------------------------------------------------------------
  // One JSON file holding notes + settings + (via the extension) window
  // positions. The path itself stays in the `data-file-path` GSettings key
  // (the bootstrap pointer — see store.ts); everything else migrates into
  // the file. Setting the path happens here; the app picks snapshots up at
  // startup, so pointing at an existing file requires a restart.

  const data_group = new Adw.PreferencesGroup({
    title: _("Data"),
    description: _(
      "Store all notes, settings and window positions in a single file — handy for backups. After a reinstall, set the same path again to restore everything. Selecting a folder uses sticky-notes.json inside it.",
    ),
  });

  const data_row = new Adw.ActionRow({
    title: _("Data File"),
  });

  const update_data_status = () => {
    if (data_file_blocked()) {
      data_row.subtitle = _(
        "The data file is unreadable — using built-in storage. Fix or replace the file, then restart.",
      );
    } else if (data_file_mode()) {
      data_row.subtitle = _(
        "All notes, settings and window positions are stored in this file.",
      );
    } else {
      data_row.subtitle = _(
        "Not using a data file — notes are kept in separate files.",
      );
    }
  };

  const current_data_path = () => {
    try {
      return settings.get_string("data-file-path").trim();
    } catch {
      return "";
    }
  };
  // Folder selections resolve to `<folder>/sticky-notes.json` (store.ts);
  // comparisons use the resolved form so typing the folder that already
  // holds the active file does not count as a change.
  const current_resolved_path = () =>
    resolve_data_file_path(current_data_path());

  const data_entry = new Gtk.Entry({
    text: current_resolved_path(),
    width_chars: 30,
    placeholder_text: _("No file — built-in storage"),
    tooltip_text: _(
      "Path to the JSON data file, or a folder containing sticky-notes.json",
    ),
  });
  data_row.add_suffix(data_entry);

  const choose_button = new Gtk.MenuButton({
    icon_name: "folder-open-symbolic",
    tooltip_text: _("Choose Folder or File…"),
    valign: Gtk.Align.CENTER,
    css_classes: ["flat"],
  });
  data_row.add_suffix(choose_button);

  const choose_popover = new Gtk.Popover();
  const choose_box = new Gtk.Box({
    orientation: Gtk.Orientation.VERTICAL,
    spacing: 2,
    margin_top: 6,
    margin_bottom: 6,
    margin_start: 6,
    margin_end: 6,
  });
  const choose_folder_button = new Gtk.Button({
    label: _("Choose Folder…"),
    tooltip_text: _("Use sticky-notes.json in the selected folder"),
    css_classes: ["flat"],
  });
  const choose_file_button = new Gtk.Button({
    label: _("Choose Existing File…"),
    tooltip_text: _("Pick a data file to restore from"),
    css_classes: ["flat"],
  });
  choose_box.append(choose_folder_button);
  choose_box.append(choose_file_button);
  choose_popover.set_child(choose_box);
  choose_button.set_popover(choose_popover);

  const apply_button = new Gtk.Button({
    label: _("Set"),
    tooltip_text: _("Use this data file"),
    valign: Gtk.Align.CENTER,
    sensitive: false,
    css_classes: ["flat"],
  });
  data_row.add_suffix(apply_button);

  const clear_button = new Gtk.Button({
    label: _("Clear"),
    tooltip_text: _("Stop using the data file"),
    valign: Gtk.Align.CENTER,
    visible: data_file_mode(),
    css_classes: ["flat"],
  });
  data_row.add_suffix(clear_button);

  const refresh_data_row = () => {
    update_data_status();
    clear_button.visible = data_file_mode();
    if (!data_entry.has_focus) data_entry.text = current_resolved_path();
    apply_button.sensitive =
      resolve_data_file_path(data_entry.text) !== current_resolved_path();
  };

  const show_data_dialog = (
    title: string,
    body: string,
    confirm_label: string,
    destructive: boolean,
    on_confirm: () => void,
  ) => {
    const dialog = Adw.AlertDialog.new(title, body);
    dialog.add_response("cancel", _("Cancel"));
    dialog.add_response("confirm", confirm_label);
    if (destructive) {
      dialog.set_response_appearance("confirm", Adw.ResponseAppearance.DESTRUCTIVE);
    }
    dialog.set_default_response("cancel");
    dialog.set_close_response("cancel");
    dialog.connect("response", (_dialog, response) => {
      if (response === "confirm") on_confirm();
    });
    dialog.present(prefs);
  };

  const restart_application = () => {
    const bin = GLib.find_program_in_path(APP_ID);
    if (!bin) {
      const dialog = Adw.AlertDialog.new(
        _("Restart Required"),
        _(
          "Quit and relaunch Sticky Notes to finish restoring from the data file. Until then, changes are kept in the built-in storage only.",
        ),
      );
      dialog.add_response("ok", _("OK"));
      dialog.set_default_response("ok");
      dialog.set_close_response("ok");
      dialog.present(prefs);
      return;
    }
    // Quit first (the replacement instance must not just forward to this
    // one), then relaunch shortly after. The data-file switch is already
    // suppressed in store.ts, so the shutdown save cannot clobber the
    // restore source.
    application.quit();
    GLib.timeout_add(GLib.PRIORITY_DEFAULT, 700, () => {
      try {
        GLib.spawn_command_line_async(GLib.shell_quote(bin));
      } catch (error) {
        console.error(error);
      }
      return GLib.SOURCE_REMOVE;
    });
  };

  const apply_data_path = (entered: string) => {
    // A folder (typed or chosen) resolves to the default file inside it;
    // from here on `target` is always the concrete file path, which is
    // also what gets stored and shown in the dialogs below.
    const target = resolve_data_file_path(entered);
    if (target === current_resolved_path()) return;

    if (!target) {
      show_data_dialog(
        _("Stop Using the Data File?"),
        _(
          "Notes and settings will be stored in the built-in locations again. The data file itself is left untouched, and changes made from now on will not be written to it.",
        ),
        _("Use Built-in Storage"),
        true,
        () => {
          settings.set_string("data-file-path", "");
          refresh_data_row();
        },
      );
      return;
    }

    const probe = probe_data_file(target);
    if (probe.exists && !probe.valid) {
      const dialog = Adw.AlertDialog.new(
        _("Cannot Use This File"),
        _(
          "“%s” is not a valid Sticky Notes data file (%s). Nothing was changed.",
        ).format(target, probe.error || _("invalid format")),
      );
      dialog.add_response("ok", _("OK"));
      dialog.set_default_response("ok");
      dialog.set_close_response("ok");
      dialog.present(prefs);
      return;
    }

    if (probe.exists) {
      show_data_dialog(
        _("Use This Data File?"),
        _(
          "%d notes are stored in “%s”. Restoring it replaces the notes and settings currently loaded (their copies in the old location are kept). Sticky Notes must restart to apply.",
        ).format(probe.noteCount, target),
        _("Restart Now"),
        true,
        () => {
          begin_data_file_switch();
          // Set the handshake before the path: the extension reacts to the
          // path change by suppressing position saves while this is set,
          // so its shutdown saves cannot overwrite the restore file's
          // saved positions with the pre-restart layout. Cleared by the
          // app at startup (store.ts load_data_file_settings).
          settings.set_boolean("data-file-switch-pending", true);
          settings.set_string("data-file-path", target);
          restart_application();
        },
      );
      return;
    }

    show_data_dialog(
      _("Create Data File?"),
      _(
        "“%s” does not exist yet. It will be created with your current notes and settings; window positions are copied from the extension's current state.",
      ).format(target),
      _("Create"),
      false,
      () => {
        settings.set_string("data-file-path", target);
        // Seed immediately from the live notes (file mode is now active,
        // so this writes the new file and keeps using it).
        const notes: Note[] = [];
        application.foreach_note((note) => notes.push(note));
        save_notes(notes);
        refresh_data_row();
      },
    );
  };

  data_entry.connect("changed", () => {
    apply_button.sensitive =
      resolve_data_file_path(data_entry.text) !== current_resolved_path();
  });
  data_entry.connect("activate", () => apply_data_path(data_entry.text));
  apply_button.connect("clicked", () => apply_data_path(data_entry.text));
  clear_button.connect("clicked", () => apply_data_path(""));

  const entry_path_chosen = (path: string) => {
    const resolved = resolve_data_file_path(path);
    data_entry.text = resolved;
    apply_button.sensitive = resolved !== current_resolved_path();
  };

  choose_folder_button.connect("clicked", () => {
    choose_popover.popdown();
    const dialog = new Gtk.FileDialog({
      title: _("Choose Folder"),
      accept_label: _("Select"),
    });
    dialog.select_folder(prefs, null, (_dialog, result) => {
      try {
        const folder = dialog.select_folder_finish(result);
        const path = folder.get_path();
        if (path) entry_path_chosen(path);
      } catch {
        // Chooser cancelled or failed; keep the current entry.
      }
    });
  });

  choose_file_button.connect("clicked", () => {
    choose_popover.popdown();
    const dialog = new Gtk.FileDialog({
      title: _("Choose Data File"),
      accept_label: _("Select"),
    });
    dialog.open(prefs, null, (_dialog, result) => {
      try {
        const file = dialog.open_finish(result);
        const path = file.get_path();
        if (path) entry_path_chosen(path);
      } catch {
        // Chooser cancelled or failed; keep the current entry.
      }
    });
  });

  const data_path_changed_id = settings.connect(
    "changed::data-file-path",
    refresh_data_row,
  );
  cleanups.push(() => settings.disconnect(data_path_changed_id));

  update_data_status();
  data_group.add(data_row);
  page.add(data_group);

  prefs.add(page); // NOSONAR(S1874) intentional, see rationale above

  // -- Colors -------------------------------------------------------------

  const colors_page = new Adw.PreferencesPage({
    title: _("Colors"),
    icon_name: "preferences-color-symbolic",
  });
  const colors_group = new Adw.PreferencesGroup();

  // The rows edit whichever palette is currently active (light or
  // dark); the other mode's values are preserved untouched. Showing
  // both palettes side by side invited editing the inactive mode's
  // invisible fields.
  const style_manager = Adw.StyleManager.get_default();
  const DARK_SLOT_FOR: Record<ColorDisplayField, StyleColorField> = {
    bg: "bg_dark",
    header: "header_dark",
    fg: "fg_dark",
    ink: "ink",
    link: "link",
  };
  const slot_for = (field: ColorDisplayField): StyleColorField =>
    style_manager.dark ? DARK_SLOT_FOR[field] : field;
  const update_colors_description = () => {
    colors_group.description = style_manager.dark
      ? _(
        "Editing the dark palette — changes apply to the dark appearance. Style 8 follows your system theme and cannot be customized.",
      )
      : _(
        "Editing the light palette — changes apply to the light appearance. Style 8 follows your system theme and cannot be customized.",
      );
  };
  update_colors_description();

  // Color edits are buffered here and only written to settings when
  // the Preferences window closes. Writing on every picker change
  // churned dconf + the style provider (full restyle) underneath the
  // open chooser dialog, which wedged the window in the real echoes
  // session (Preferences could no longer be closed). On close, all
  // buffered palettes persist at once and the provider restyles
  // every existing note according to its style number/class.
  interface ColorStyleState {
    key: string;
    values: StyleColors;
    customized: boolean;
    dirty: boolean;
    cleared: boolean;
  }
  const color_states: ColorStyleState[] = [];
  let colors_persisted = false;
  const persist_colors = () => {
    if (colors_persisted) return;
    colors_persisted = true;
    for (const state of color_states) {
      if (state.cleared) {
        settings.set_string(state.key, "");
      } else if (state.dirty) {
        settings.set_string(
          state.key,
          STYLE_COLOR_FIELDS.map((f) => state.values[f]).join(";"),
        );
      }
    }
  };
  prefs.connect("close-request", () => {
    persist_colors();
  });
  prefs.connect("destroy", persist_colors);

  const refreshers: Array<() => void> = [];
  for (const style of customizable_styles) {
    const key = style_color_key(style);
    let stored = "";
    try {
      stored = settings.get_string(key);
    } catch {
      stored = "";
    }
    const values: StyleColors = parse_style_colors(stored, style);
    let customized = !!stored;
    const state: ColorStyleState = {
      key,
      values,
      customized,
      dirty: false,
      cleared: false,
    };
    color_states.push(state);

    const expander = new Adw.ExpanderRow({
      title: `${_("Style")} ${styles.indexOf(style) + 1}`,
      subtitle: customized ? values[slot_for("bg")] : _("Default"),
    });

    let refreshing = false;
    const buttons = new Map<ColorDisplayField, Gtk.ColorDialogButton>();
    const refresh = () => {
      refreshing = true;
      for (const field of COLOR_DISPLAY_FIELDS) {
        buttons.get(field)!.rgba = rgba_from_hex(values[slot_for(field)]);
      }
      expander.subtitle = customized ? values[slot_for("bg")] : _("Default");
      refreshing = false;
    };
    refreshers.push(refresh);

    for (const field of COLOR_DISPLAY_FIELDS) {
      const color_row = new Adw.ActionRow({
        title: STYLE_COLOR_FIELD_LABELS[field],
      });
      // GTK 4.14's GtkColorDialogButton fails to create its dialog
      // lazily (`gtk_color_dialog_choose_rgba: assertion
      // 'GTK_IS_COLOR_DIALOG (self)' failed`, chooser never opens),
      // so pass an explicit GtkColorDialog. Same for the font
      // chooser button.
      const button = new Gtk.ColorDialogButton({
        rgba: rgba_from_hex(values[slot_for(field)]),
        dialog: new Gtk.ColorDialog(),
      });
      button.connect("notify::rgba", () => {
        if (refreshing || !button.rgba) return;
        values[slot_for(field)] = hex_from_rgba(button.rgba);
        customized = true;
        state.customized = true;
        state.dirty = true;
        state.cleared = false;
        expander.subtitle = values[slot_for("bg")];
      });
      color_row.add_suffix(button);
      expander.add_row(color_row);
      buttons.set(field, button);
    }

    const reset_row = new Adw.ActionRow({ title: _("Reset to Defaults") });
    const reset_button = new Gtk.Button({
      label: _("Reset"),
      css_classes: ["flat"],
    });
    reset_button.connect("clicked", () => {
      Object.assign(values, STYLE_COLOR_DEFAULTS.get(style)!);
      customized = false;
      state.customized = false;
      state.dirty = false;
      state.cleared = true;
      refresh();
    });
    reset_row.add_suffix(reset_button);
    expander.add_row(reset_row);

    colors_group.add(expander);
  }

  const dark_changed_id = style_manager.connect("notify::dark", () => {
    update_colors_description();
    for (const refresh of refreshers) refresh();
  });
  cleanups.push(() => style_manager.disconnect(dark_changed_id));

  colors_page.add(colors_group);
  prefs.add(colors_page); // NOSONAR(S1874) intentional, see rationale above
  prefs.present();
}
