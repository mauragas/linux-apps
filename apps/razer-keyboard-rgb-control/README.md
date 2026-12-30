# Razer Keyboard RGB Control

Daemon + GTK4 settings window for the **Razer BlackWidow V3 Tenkeyless**
RGB lighting, via [OpenRazer](https://openrazer.github.io/). A small
daemon owns the keyboard, so saved lighting comes back on reconnect, at
login and (optionally) before login.

Two pieces, one install:

- **razer-keyboard-rgb-controld** — a `systemd --user` daemon. It is the
  only process talking to OpenRazer over D-Bus. It watches
  `~/.config/razer-keyboard-rgb-control/config.json` (or the custom file
  its `config_path` pointer names — see Data file below) and applies changes
  live, reapplies the saved preset whenever the keyboard appears
  (boot/login/reconnect), turns the lights off while the session is
  locked or the system suspends/shuts down (back on at unlock, on
  resume, and when you wake a blanked lock screen — so they are lit at
  the password prompt — and off again if you do not log in before the
  screen blanks), and restarts
  `openrazer-daemon` if the keyboard is present on USB but missing from
  the session bus. It writes a status snapshot every change (and every
  10s) to `~/.local/state/razer-keyboard-rgb-control/status.json`.
- **razer-keyboard-rgb-control** (GTK4/libadwaita) — the settings window.
  It only rewrites the config file and reads the status snapshot.

## Features

- Static colors (10 presets) and a **custom color** picker (full RGB)
- **Effects**: Spectrum, Wave ←/→, Breathe (in the current color), Off
- **Brightness** slider (0–100%) plus 0/25/50/75/100 quick presets;
  device readback is synced back into the config when idle
- **Programmer modes** (Syntax / Debug / Flow) with a per-key editor:
  click a key on the virtual keyboard, paint it with a swatch or the
  custom color, Apply Mode / Reset Mode. Painting applies immediately.
- Picking a color while Breathe is active keeps Breathe in the new
  color; picking an effect or a mode clears the other.
- **Data file** (bottom of the window): store all settings in a single
  JSON file at a path you choose — handy for backups; after a reinstall,
  set the same path again to restore everything (same feature as
  mouse-control). Selecting a folder uses
  `razer-keyboard-rgb-control.json` inside it.

Other OpenRazer devices are shown in the status header but not
controlled — the editor layout is specific to this keyboard.

## Requirements

- `python3` with PyGObject bindings: Gio for the daemon, GTK 4 +
  libadwaita for the GUI (Debian/Ubuntu:
  `python3-gi gir1.2-gtk-4.0 gir1.2-adw-1`; already present on a GNOME
  desktop in most cases)
- OpenRazer installed and `openrazer-daemon` running in the user session
- Your user in the `plugdev` group

Prepare OpenRazer before installing:

1. Install OpenRazer following the
   [official download page](https://openrazer.github.io/#download)
   (out-of-tree DKMS driver — install the matching kernel headers).
2. Add your user to `plugdev` and log out/in (or reboot) so it applies:

   ```bash
   sudo gpasswd -a "$USER" plugdev
   ```

3. Enable the daemon in your user session and verify:

   ```bash
   systemctl --user enable --now openrazer-daemon
   lsusb | grep -i razer   # sanity check the keyboard enumerates
   ```

## Install

```bash
cd apps/razer-keyboard-rgb-control
./install.sh            # or ./install.sh --prefix=DIR
```

The installer copies the Python modules to `~/.local/lib/razer-keyboard-rgb-control/`,
installs both launchers to `~/.local/bin/`, the `.desktop` entry and icon,
seeds `~/.config/razer-keyboard-rgb-control/config.json` with shipped
defaults on first install (existing configs are kept), and enables the
`razer-keyboard-rgb-controld` user service.

Verify:

```bash
~/.local/bin/razer-keyboard-rgb-controld --probe   # JSON: keyboard name/brightness present
journalctl --user -u razer-keyboard-rgb-controld -f # look for a clean start
cat ~/.local/state/razer-keyboard-rgb-control/status.json
```

The `--probe` command exits non-zero when OpenRazer or the keyboard is
unavailable, and redacts device serials in its output.

### Restoring lighting before login (optional)

Without lingering, the daemon starts at graphical login and restores the
saved preset then. For restore at boot, before login, enable user
lingering (needs sudo, printed by the installer but not run by it):

```bash
sudo loginctl enable-linger "$USER"
loginctl show-user "$USER" -p Linger   # should print Linger=yes
```

## Use

Launch **Razer Keyboard RGB Control** from the app grid (or run
`razer-keyboard-rgb-control`). Every control takes effect as soon as the
daemon sees the new config — there is nothing to restart. Quitting the
window does not stop the daemon, so reconnect restore and the
lock/suspend lights-off (with restore on unlock/resume) keep working.

Config format (`~/.config/razer-keyboard-rgb-control/config.json`):

```json
{
  "selection": {
    "selectedColorId": "custom",
    "selectedEffectId": null,
    "selectedModeId": null,
    "selectedBrightnessId": "brightness-75",
    "selectedBrightnessPercent": 75,
    "customHue": 0.333,
    "customColor": {"red": 12, "green": 34, "blue": 56}
  },
  "customModeLayouts": { "syntax-map": {"version": 4, "rows": 6, "cols": 18, "frame": [[...]]} }
}
```

`selectedBrightnessPercent` and `customColor` are the current fields;
the older `selectedBrightnessId` / `customHue` keys are kept in sync for
compatibility. Hand-editing the file is fine while the daemon runs — it
applies valid rewrites live and keeps the last-good state if the file
becomes unreadable (the error shows in the window and in `status.json`).
Deleting the file re-seeds the shipped defaults on the next daemon start.

### Data file (custom config location)

The **Data** section at the bottom of the window can point the app at a
custom file instead: type or pick a path (a folder means
`razer-keyboard-rgb-control.json` inside it) and press **Set**. The
default `config.json` then only carries a `config_path` pointer to it
(plus its last built-in settings snapshot), and all settings live in the
chosen file from then on — the switch applies immediately in both the
window and the daemon, no restart. **Clear** returns to built-in storage
(current settings are copied back into `config.json`; the custom file is
left untouched). If the custom file is ever unreadable, the app keeps
working from built-in storage and never overwrites it — fix or replace
the file, then set the path again. An existing valid file can also be
adopted as-is (confirm dialog); a missing one is created with the
current settings.

## Troubleshooting

- **Keyboard not detected**: check `openrazer-daemon` is running
  (`systemctl --user status openrazer-daemon`), the keyboard is in
  `lsusb`, and your user is in `plugdev`. The window's status header
  shows the daemon's reason.
- **Keyboard on USB but missing in the app**: the daemon polls for this
  and restarts `openrazer-daemon` automatically after a few seconds.
  If it persists, restart the daemon manually as above and reopen the
  window (Refresh).
- **Lighting not restored at boot**: confirm lingering
  (`Linger=yes` above) and check
  `journalctl --user -u razer-keyboard-rgb-controld`. Without lingering
  the restore happens at login instead.

## Tests

```bash
cd apps/razer-keyboard-rgb-control
python3 -m unittest discover -s tests -v   # no hardware needed
```

The tests cover the pure logic (selection state, matrix/keyboard layouts
incl. the v2/v3→v4 layout upgrade, color math, lighting restore), the
config storage, and the daemon core with a fake OpenRazer client.

## Uninstall

```bash
./install.sh --uninstall
```

Disables the daemon service and removes the installed files. Config
(`~/.config/razer-keyboard-rgb-control/`) and the status snapshot are
kept; delete them to reset to defaults on next install.

## File overview

- `src/openrazer.py` — OpenRazer D-Bus client (discovery, effects, custom matrix, USB presence)
- `src/razer_keyboard_rgb_controld.py` — daemon: config watch, restore-on-connect, USB recovery, lock/suspend lights-off with unlock/resume restore, status snapshot, `--probe`
- `src/razer_keyboard_rgb_control.py` — GTK4 settings window
- `src/config.py` — JSON config (atomic writes, `config_path` pointer to a custom data file) + status snapshot IO
- `src/presets.py`, `src/selection_state.py`, `src/matrix_layout.py`, `src/keyboard_layout.py`, `src/color_utils.py`, `src/lighting_restore.py`, `src/backend_state.py` — presets, selection state, matrix/keyboard layout and lighting-resolution logic
- `packaging/` — `.desktop` entry, icon, daemon service template
