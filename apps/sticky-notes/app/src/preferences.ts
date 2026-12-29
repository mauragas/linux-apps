import Adw from "gi://Adw";
import Gio from "gi://Gio";
import GLib from "gi://GLib";

import type { Application } from "./application.js";
import { settings } from "./util.js";

const APP_ID = "io.github.mauragas.sticky-notes";
const DESKTOP_ID = `${APP_ID}.desktop`;

// `-i` (see application.ts): at login, only reopen notes that were left
// open instead of also popping up an empty All Notes window.
const AUTOSTART_FLAG = "-i";

let preferences_window: Adw.PreferencesWindow | null = null;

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
    if (value && value.toLowerCase() === "false") return false;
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

export function show_preferences_window(application: Application) {
  if (preferences_window) {
    preferences_window.present();
    return;
  }

  const prefs = new Adw.PreferencesWindow({
    title: _("Preferences"),
    transient_for: application.active_window,
    modal: true,
  });
  preferences_window = prefs;
  prefs.connect("destroy", () => {
    preferences_window = null;
  });

  const page = new Adw.PreferencesPage({
    title: _("General"),
    icon_name: "preferences-system-symbolic",
  });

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
  prefs.add(page);
  prefs.present();
}
