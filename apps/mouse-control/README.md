# Mouse Control

Small, from-scratch configurator for a Logitech mouse (currently
**MX Master 3S**, Bluetooth), using only kernel interfaces:
hidraw (HID++ 2.0) and evdev/uinput.

Two pieces, one install:

- **mouse-controld** — a `systemd --user` daemon. At login it creates
  its virtual input device, then waits for the mouse, grabs it, applies
  the JSON config via HID++ (DPI, SmartShift, HiRes wheel, thumbwheel,
  diverted buttons) and forwards events. Bluetooth disconnect/reconnect
  only ungrabs/re-grabs + reapplies settings. Config changes are picked
  up live from `~/.config/mouse-control/config.json` — the daemon is
  never restarted for a settings change. If the Data setting below points
  the config at a custom file, the daemon follows that file (and pointer
  switches) live as well.
- **mouse-control** (GTK4/libadwaita) — settings UI: drawn
  mouse map with clickable controls, DPI/SmartShift/scroll/thumbwheel
  pages, per-button action editor with key capture. It only writes the
  config file and reads a status snapshot (connected/battery/DPI/host)
  the daemon writes every 10s to
  `~/.local/state/mouse-control/status.json`.

Shipped defaults: DPI 1000, SmartShift 20/50, HiRes ×0.4,
thumbwheel → volume, Forward → Next Song, Gesture → previous host,
SmartShift button → Play/Pause.

## Custom config file (Data)

The **Data** group at the bottom of the settings column can store all
mouse settings in a single JSON file at any path — handy for backups.
Selecting a folder uses `mouse-control.json` inside it; typed paths may
use `~/…`. **Set** on a new path creates the file seeded with the current
settings; **Set** on an existing file asks first, then replaces the loaded
settings with that file's (the old location's copy is kept). **Clear**
seeds the built-in `~/.config/mouse-control/config.json` with the current
settings and stops using the custom file, which is left untouched. All
switches apply live — neither the UI nor the daemon needs a restart.

The chosen path is recorded as a `config_path` key inside the built-in
`config.json` (the custom file is authoritative while the pointer is set;
the built-in file keeps its last snapshot as a fallback); the key is never
stored inside the custom file itself, so after a reinstall you simply set
the same path again to restore everything. Unparseable/non-object files
are rejected at Set time and never overwritten; if the active custom file
becomes unreadable, the UI falls back to built-in storage and the daemon
keeps its last-good config until the file is fixed. Running
`mouse-controld --config PATH` overrides the pointer (the shipped user
service passes no `--config`, so it always follows the pointer).

Mouse artwork (`data/mx-master-3s.svg`) is an original top-view
drawing made for this project — MIT, like the rest of this repository.
Rendering uses librsvg.

## Install

Dependencies: `python3`, GTK 4 + libadwaita (already on a GNOME
desktop). No pip packages — the daemon is stdlib-only.

```bash
cd apps/mouse-control
./install.sh
# then the one-time permission setup it prints:
sudo cp packaging/99-mouse-control.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo usermod -aG input $USER   # then log out and back in
```

> **Security note:** membership in the `input` group is powerful — it
> can read all input devices (including keyboards) and, via the
> included udev rule, create virtual input devices through
> `/dev/uinput`. That access is what the daemon needs to work, but
> only add your user if you accept it. The rule is scoped to this
> mouse's hidraw/evdev nodes plus `/dev/uinput`, mode `0660`.

`install.sh` installs to `~/.local` (override with `--prefix=DIR`),
seeds `~/.config/mouse-control/config.json` with the shipped defaults,
and enables the user service. Verify:

```bash
journalctl --user -u mouse-controld -f   # look for "connected: MX Master 3S"
mouse-control                             # launch the UI
```

Probe the mouse's HID++ table (root needed until the udev rule is in
place): `python3 src/mouse_controld.py --probe` (add `--verbose` for
debug logging in normal runs).

## Why the daemon never restarts devices

Destroying a uinput virtual device mid-session is dangerous:
gnome-shell holds such devices open, and their disappearance can
crash the shell (libmutter segfault). mouse-controld is built
around never doing that:

- The virtual device is created **once, immediately at daemon start**,
  before the mouse connects, and lives for the daemon's whole lifetime.
- BT disconnects only ungrab the physical node; settings re-apply on
  reconnect. No `ExecStartPre` wait scripts, no service restarts.
- **Residual hazard:** killing/stopping the daemon mid-session still
  destroys the virtual device. Stop it only at logout. Config edits
  never require a restart — handy, since
  the daemon is also written to log-and-continue through device errors
  rather than exit.

## Actions (per button / thumbwheel direction)

`keypress` (single key or combination: capture it in the UI, pick a
single key, and/or add modifiers with the Super/Ctrl/Alt/Shift toggles
in the action editor — modifiers are sent first and released last),
`mouse_button`, `scroll` (axis ± steps), `set_dpi`, `cycle_dpi`
(uses `dpi_cycle`), `toggle_smartshift`, `toggle_hires`, `change_host`
(previous/next/1–3), `command` (shell string — e.g.
`pactl set-sink-volume @DEFAULT_SINK@ +1%`), or factory default
(not diverted).

For example, to make the Gesture button tap Super alone (open
Activities on GNOME), or Super+Tab (switch apps), bind Gesture to a
`keypress` action in the UI — toggle **Super** on, with no key (Super
alone) or with Tab picked/captured (Super+Tab). By hand in
`config.json` the same bindings are:

```json
"gesture": {"action": "keypress", "keys": ["KEY_LEFTMETA"]}
"gesture": {"action": "keypress", "keys": ["Super", "KEY_TAB"]}
```

Friendly names (`Super`, `Ctrl`, `Alt`, `Shift`, `Tab`, …) are
canonicalized to `KEY_*` names on load; unknown names are dropped.

`command` actions run through your shell as your user whenever the
button is pressed. `config.json` is therefore trusted input: anyone
who can write it can already run code as you, so only ever use
config files (or `command` strings) you wrote yourself.

Directional gestures on the gesture button are **deferred** (v2).

## Validation status

Developed and verified on a real MX Master 3S (Bluetooth) for: HID++
feature application (DPI, SmartShift, HiRes mode, thumbwheel divert,
diverted buttons), thumbwheel one-trigger-per-notification, battery
level/status handling, and the wheel-scaling math (also covered by
the unit tests under `tests/`).

On a fresh machine, sanity-check in particular:

- Settings apply at boot with no manual step.
- BT sleep/wake and repeated disconnect/reconnect; config edits from
  the UI while connected.
- No gnome-shell crash across reconnects, UI config edits, suspend.
- Forward → Next Song, Gesture → previous host, SmartShift button →
  Play/Pause; thumbwheel detent = one volume step (1% via the existing
  `gsettings` volume-step); HiRes feel matches the shipped ×0.4.
- UI shows clear states with daemon down / mouse disconnected.
- Wheel scaling: ratchet slowly and compare scroll distance against
  the shipped ×0.4 multiplier — if it feels off, calibration lives in
  `mouse_controld.py:_scale_wheel` (the kernel hi-res stream × the
  configured multiplier; this device sends no HID++ wheel notifications).

## Tests

```bash
python3 tests/test_mouse_control.py        # no hardware needed
```

## Uninstall

```bash
./install.sh --uninstall
sudo rm /etc/udev/rules.d/99-mouse-control.rules && sudo udevadm control --reload-rules
```

Config (`~/.config/mouse-control/config.json`, including a possible
`config_path` pointer and the custom file it points at) is kept; delete
it to reset to the shipped defaults on next install.
