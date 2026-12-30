# Razer Cooling Pad

A standalone Python wrapper plus bundled HID helper for managing the `Razer Laptop Cooling Pad` (USB `1532:0f43`).

A headless Python/`systemd` daemon (not a GNOME Shell extension) plus a
small GTK4 control GUI. The installer copies the helper to
`~/.local/lib/razer-cooling-pad/` and installs a user `systemd` service.

This folder lives in this repository at `apps/razer-cooling-pad/`:

- Source: [github.com/mauragas/linux-apps](https://github.com/mauragas/linux-apps)
- License: [`../../LICENSE`](../../LICENSE) (MIT)

It provides two actions:

- `apply` — store the default profile, set fan speed to `20%`, and set RGB lighting to the fan-off red; while the daemon runs it switches the lighting to bright green whenever the fan is actually running (see "Off / overheating alerts")
- `shutdown` — stop the active profile daemon, release fan control, switch the LEDs off, and return the pad to normal mode when it is still connected

The included installer copies the wrapper plus the helper (and the GUI) into `~/.local/lib/razer-cooling-pad/` and installs a persistent user `systemd` service so the profile daemon runs for the full user session and releases control automatically when the service stops.

## GUI

`razer-cooling-pad` (launch **Razer Cooling Pad** from the app grid after
installing) is a GTK4/libadwaita status and actions panel over the same CLI
backends:

- **Status** (Refresh button, loaded on open): pad detected/writable,
  commanded fan %/RPM, whether the profile daemon keepalive is running,
  CPU/GPU/SSD temperatures with overheat thresholds, and the pad-off state
  the alert watcher uses.
- **Apply default profile** / **Shutdown**: the wrapper's `apply` /
  `shutdown` actions, with backend errors surfaced in the window.
- **One-shot controls**: fan %, brightness % and a static color picker,
  sent as single `set-fan-percent` / `set-brightness-percent` /
  `set-static-color` commands. **While the daemon runs manual fan % and
  manual static color stick as overrides** (see "Thermal fan boost" and
  "Off / overheating alerts"): the daemon applies the manual fan %
  instead of the default 20% (sustained heat still raises it to at
  least the 30% boost) and drives the manual color instead of the
  breathing-red/static-green state colors, until the service restarts, a profile
  is applied, or shutdown stops the daemon.
- **Pad-off notification controls**: Delay (s), Times and Every (s) spin
  buttons for the "pad is off" alert after login (see "Off / overheating
  alerts"). **Apply** saves them to
  `~/.config/razer-cooling-pad/off-notification.conf`, which the daemon
  reads live on every watch tick — no service restart needed, and the
  values persist across logins. The GUI does not edit the daemon's other
  tunables.

Dependencies: `python3` with PyGObject GTK 4 + libadwaita bindings
(on Debian/Ubuntu: `python3-gi gir1.2-gtk-4.0 gir1.2-adw-1`; the installer
warns if they are missing). The daemon/CLI path does not need them.

## Runtime behavior

- The user service now runs the keepalive loop as the main `systemd` process instead of spawning a detached background helper.
- If the cooling pad is unplugged and replugged, or powered on after login, the profile daemon retries automatically and restores the default red profile.
- When the profile daemon receives `SIGINT` or `SIGTERM`, it releases fan control back to the pad before exiting.
- This avoids relying on a separate shutdown oneshot service, which did not run reliably during poweroff on this setup.

## Hardware note

- The script treats USB detection as the cooling pad being "on" enough to manage.
- If `probe` shows `"present": true` but the fan or RGB still do not react, check the cooling pad's external power supply and hardware power button first.
- `probe` / `fan-status` report the last fan curve written to the pad (via `python3-hid`), which reads back the commanded RPM even when the pad's fan button is off. `thermal-status` instead reads the fan value back over the control interface and reports the actual RPM (0 when the fan button is off), which is what the alerts below use. That powered-off-but-plugged-in detection needs a writable hidraw control interface (the bundled `70-…hidraw.rules` udev rule), not `python3-hid`; without it, only the USB-unplugged case is detectable.

## Off / overheating alerts

The profile daemon also watches whether the pad is actually cooling:

- **Off** means USB absent, or USB present with an actual fan value of 0 RPM (read back over the control interface) while the daemon is commanding the fan. USB present with unknown actual fan value (e.g. hidraw control interface not writable) is not treated as off.
- After boot/login, and again on every later on→off transition, there is a **20s delay** (`OFF_GRACE_SECONDS`) before the first "pad is off" notification — at login this lets the desktop settle and gives time to power the pad on. If the pad is on by then, no notification is sent. If it is still off, the notification is sent including a snapshot of current temperatures when sensors are readable, then **repeated every 60s for 3 sends total** per off episode (first send included), each with a fresh temperature snapshot. Each repeat is a fresh notification so it pops up again even if the previous copy was missed or dismissed. These notifications are persistent (they stay until dismissed), since at boot you may not be at the screen when the first appears; if the desktop notification service is not up yet when the daemon first tries, the send is retried every poll until it gets through (failed sends do not advance the count or the repeat schedule).
- While the pad stays off, temperatures are polled every 5s. When any component reaches its threshold, a critical notification listing the offending temperatures is sent and repeated at most every **60s**, replacing the latest notification instead of stacking new ones. Overheating alerts are not delayed by a pending repeat: they fire between repeats (once the first "pad is off" notification has gone out) and after the repeat schedule is exhausted.
- Turning the pad back on stops the alerts silently (no confirmation notification) and resets the episode, so the next off period gets a fresh delay and repeat schedule.

The delay, repeat count, and repeat interval are configurable in the GUI's **Pad-off notification** controls (Delay / Times / Every + Apply), which write `~/.config/razer-cooling-pad/off-notification.conf`; the daemon re-reads that file on every watch tick, so GUI changes apply immediately and persist across logins. They can also be set via environment variables (read at daemon start, e.g. in a systemd user drop-in), which override the config file:

```bash
systemctl --user edit razer-cooling-pad.service
# add:
# [Service]
# Environment=RAZER_COOLING_PAD_OFF_GRACE_SECONDS=30
# Environment=RAZER_COOLING_PAD_OFF_NOTIFICATION_COUNT=3
# Environment=RAZER_COOLING_PAD_OFF_NOTIFICATION_REPEAT_SECONDS=60
systemctl --user restart razer-cooling-pad.service
```

| Variable | Default | Meaning |
| --- | --- | --- |
| `RAZER_COOLING_PAD_OFF_GRACE_SECONDS` | `20` | Delay after login / on→off before the first send |
| `RAZER_COOLING_PAD_OFF_NOTIFICATION_COUNT` | `3` | Total "pad is off" sends per off episode, first included (`1` = single notification, the previous behavior) |
| `RAZER_COOLING_PAD_OFF_NOTIFICATION_REPEAT_SECONDS` | `60` | Interval between those sends |

Precedence is built-in defaults < config file (GUI) < environment variables. Invalid values are ignored (falling back to the next layer); the count is clamped to at least 1 and the delays to at least 0 (the GUI additionally caps delay/interval at 3600s and count at 20). The active resolved values are reported by `thermal-status` under `offNotification` and seed the GUI controls on refresh.
- The LED color mirrors the cooling state whenever the pad is present: **breathing red while the fan is off, static bright green `(0, 255, 0)` while it is running**, updated within one poll of a transition (only on change of color or effect; write failures are logged and retried next poll). The breathing effect uses the extended-matrix breathing packet (effect `0x02`, single color) from OpenRazer, so the firmware pulses the red itself — no repeated host writes. This overrides the static color from `apply` while the daemon runs. A manual `set-static-color` instead records a `manualColor` override in the keepalive state file that sticks (the watcher and reconnect rewrites drive it **static** instead of breathing-red/green) until the daemon/profile restarts (service restart, login, or an `apply`) or shutdown clears the state; use **Apply default profile** to return to the breathing-red/green state colors. The device identity used for reconnect color rewrites is the stable USB device path (from the hidraw candidates), not the hidraw name, which flaps on every fan-write rebind — keying on the hidraw name previously made the keepalive rewrite red and the watcher green on every rename (red/green switching); absent-device identity resets are likewise debounced over several polls.

| Component | Threshold |
| --- | --- |
| CPU | 80°C |
| GPU | 80°C |
| SSD (NVMe Composite) | 70°C |

Temperatures are read unprivileged from `hwmon` sysfs by driver name — CPU: `k10temp`, `coretemp`, `zenpower`; GPU: `amdgpu`, `nouveau`; SSD: `nvme` — with an `nvidia-smi` fallback when no GPU hwmon sensor exists. Notifications are sent with `notify-send` and need an active desktop session; if they cannot be shown, the daemon logs to the journal and keeps running. If no sensors are readable, the initial "pad is off" notification still fires, but no overheating repeats can trigger.

All tunables (`OFF_GRACE_SECONDS`, `OFF_NOTIFICATION_COUNT`, `OFF_NOTIFICATION_REPEAT_SECONDS`, `WATCH_POLL_SECONDS`, `OVERHEAT_REPEAT_SECONDS`, `CPU_TEMP_THRESHOLD_C`, `GPU_TEMP_THRESHOLD_C`, `SSD_TEMP_THRESHOLD_C`, boost constants below) are constants at the top of `cooling-pad-hid.py`; the three off-notification ones can also be set in the GUI config file and overridden by environment variable as shown above.

### Thermal fan boost

The daemon runs the fan at **20%** by default and raises it to **30%** under sustained heat:

- Boost when any component stays at/above its boost threshold — CPU 75°C, GPU 75°C, SSD 65°C — for **120s** of consecutive polls.
- Return to 20% after temperatures stay below those thresholds for **120s**.
- The default is restored whenever the daemon starts (boot/login/reconnect) and whenever the pad disappears: boost state and sustained-heat windows reset, so a boost is never carried over from a previous session or unplug.
- While the daemon runs the keepalive applies the current desired percent and the actual fan value is read back every poll. A manual `set-fan-percent` records a `manualPercent` override in the keepalive state file and **sticks**: the desired percent is the manual value (including below 20% or 0%), except that sustained heat (boost triggered) still raises it to at least `30%`. The override survives replugs but is cleared when the daemon/profile starts (service restart, login, or an `apply`) and when shutdown stops the daemon. Manual `0%` stops the fan on purpose: the LED goes red but no off/overheating notifications are raised for it (thermal boost can still start the fan under sustained heat). A percent-only out-of-band state write without `manualPercent` is still normalized back to 20%/30% by the next poll. If no temperature sensors are readable, the fan simply stays at the manual percent or 20%.

## Protocol findings: the physical fan gear gate

Hardware/protocol investigation (December 2026, firmware `v1.10`, cross-checked against the sources listed at the end of this section). The findings below explain why the alerts exist and why they cannot simply turn the fan on themselves.

### Physical buttons

Per the [master guide](https://dl.razerzone.com/master-guides/RazerSynapse4/LaptopCoolingPad-00003907-en.pdf), the pad has three separate side buttons:

- **Power** — press to power the pad on/off
- **Fan speed** — press to enable the fan / cycle Low → Medium → High (further smart-curve positions are added when Synapse is installed); press and hold for 3s to disable the fan
- **Chroma RGB** — press to cycle lighting effects; press and hold for 3s to disable lighting

The fan motor itself is powered by the separate 12V DC adapter (USB alone powers logic and RGB), so a pad connected by USB only can light up while the fan can never spin. The three buttons are independent: RGB working says nothing about the fan gear state.

### Fan command map (class `0x0D`)

| Command | Direction | Meaning |
| --- | --- | --- |
| `0x01` args `[01, 05, units]` | host → pad | Set Fan1 speed target (`units × 50` RPM) |
| `0x10` args `[source, mode, units]` | host → pad | Set a cooling-mode record (see below); `[0, 6, 0]` releases fan control to firmware |
| `0x80` / `0x81` args `[01, 05]` | pad → host | Read Fan1 effective target (`units × 50` RPM); `0` when the physical gear is off |
| `0x83` | pad → host | Fan information (speed ladder etc.) |
| `0x88` | pad → host | Current-speed getter; **not supported** on this firmware |
| `0x90` args `[source, 0, 0]` | pad → host | Read one owner's cooling-mode record |

Cooling-mode records (`0x10`/`0x90`) are per-owner preset storage: owner `0` is firmware (modes `3/4/5` = Quiet/Balanced/Performance smart curves, `6` = Off), owner `1` is Synapse (modes `0/1/2` = Low/Mid/High fixed presets with RPM units). Writing a record stores it persistently; it does not by itself start the fan.

### The gear gate

- The physical fan button sets a **firmware-internal gear state** that is not reflected in either mode record: with the gear off, both records can read Off/preset values while the effective target (`0x81`) is `0`; pressing the button to fan-on changes *only* the `0x81` target. Mode records are identical in the on and off states.
- While the gear is off, **no host command starts the fan**. Verified live on this unit: every documented sequence was tried with the gear off — Synapse and firmware presets (Low/Mid/High), smart modes, control-transaction and hidapi-framed speed sets at several RPM values, preset+speed combinations, lighting writes interleaved, and device-mode Normal→Driver cycles, including with the daemon stopped so nothing competed. All commands were acknowledged and records persisted, but the effective target stayed `0` and the fan stayed stopped. Mode sets do produce LED feedback flashes (e.g. green/white gear indication) — that is acknowledgement, not fan enablement. Lighting (class `0x0F`) is host-driven independently, which is why RGB responds while the fan does not.
- While the gear is on, host speed writes apply immediately (the `0x81` target follows the commanded curve), which is what the daemon's 20% keepalive relies on.
- There is **no tachometer**: the hidapi feature-report readback used by `probe`/`fan-status` echoes the last curve written, RPM included, regardless of physical state. Only the control-interface `0x81` read (`thermal-status`, and the alert watcher) reports the effective target, `0` when the gear is off. Other GET IDs in class `0x0D` are unsupported on this firmware, and the HID descriptors expose no fan/button output item (interface 0 is a 90-byte vendor feature report only; interface 1 is input-only). Button presses also produced no input reports in Driver mode during testing.
- Practical consequence: when the pad is powered and lit but the fan is off, the only remedy is pressing the physical Fan speed button (or Power). That is exactly the case the off/overheating notifications above exist for.

### Quirks observed

- Each fan-curve write briefly resets the fan HID interface: the kernel logs a hidraw rebind roughly once per keepalive interval (~750ms) in both power states, and reads issued immediately after a write can transiently fail with `Permission denied` or `FileNotFoundError` (`/dev/hidrawN` momentarily absent, sometimes recreated under a different number) while the node is recreated. `read_actual_fan_status()` therefore retries opens/reads a few times; a failed read is reported as unknown rather than off, so it cannot cause false alerts. All hidraw open sites treat any `OSError` this way and the daemon loop logs and retries a failed watch tick instead of exiting — an uncaught `FileNotFoundError` here previously killed the daemon, and each `systemd` restart re-applied the red off-profile before the watcher switched back to green, making the pad blink red/green. A transient fan-write failure (common during a manual speed change, when one-shot/GUI helpers contend for the device) likewise must not reset the keepalive color identity: doing so rewrote the red state-file color while the watcher's applied-color cache still held green for the unchanged device, so green was never re-asserted and the pad stayed red; the keepalive now preserves its identity across fan-write failures and invalidates the watcher cache whenever it does rewrite a color. For the same reason `set-fan-percent 0` while the daemon runs no longer stops the keepalive pid (that pid is the systemd main process and its clean exit would never be restarted) — it records a manual `0%` override (see "Thermal fan boost") and sends the off report once; the keepalive loop holds at 0% instead of exiting.
- The `status` command can occasionally interleave a stale lighting/firmware response into its fan readback (report code `129`); `probe` and `thermal-status` reads are not affected.

### Sources

- Razer Laptop Cooling Pad master guide and support page: <https://dl.razerzone.com/master-guides/RazerSynapse4/LaptopCoolingPad-00003907-en.pdf>, <https://mysupport.razer.com/app/answers/detail/a_id/14672>
- OpenRazer cooling-pad driver PR: <https://github.com/openrazer/openrazer/pull/2973>
- ehog `razerpad-mac` protocol documentation: <https://github.com/ehog/razerpad-mac/blob/main/docs/PROTOCOL.md>
- Benson5650 FanControl plugin: <https://github.com/Benson5650/FanControl.RazerCoolingPadPlugin>
- OpenSynapse cooling-pad protocol/service (button-cycle and preset handling): <https://github.com/A1mAssist/OpenSynapse/blob/main/src/OpenSynapse.Windows/Protocols/RazerCoolingPadProtocol.cs>, <https://github.com/A1mAssist/OpenSynapse/blob/main/src/OpenSynapse.Windows/Devices/RazerCoolingPadService.FixedMode.cs>

## Requirements

- `python3`
- optional: `python3-hid` for direct fan control
- optional: `udev` rules for non-root direct lighting and fan access
- optional: `notify-send` (`libnotify-bin`) for off/overheating desktop notifications
- GUI only: PyGObject GTK 4 + libadwaita (`python3-gi gir1.2-gtk-4.0 gir1.2-adw-1`)

## Install

```bash
bash install.sh
```

The installer:

1. Copies `src/razer_cooling_pad.py` and the bundled `src/cooling-pad-hid.py`
   into `~/.local/lib/razer-cooling-pad/` (plus `src/razer_cooling_pad_gui.py`
   next to them)
2. Installs the `razer-cooling-pad` launcher wrapper into `~/.local/bin/`,
   the `.desktop` entry into `~/.local/share/applications/`, and the icon
   into `~/.local/share/icons/hicolor/scalable/apps/`
3. Copies the optional `udev` rules into `~/.local/lib/razer-cooling-pad/udev/`
4. Installs `packaging/razer-cooling-pad.service` into `~/.config/systemd/user/`
5. Stops any previously running detached helper left by older installs
6. Removes the legacy `razer-cooling-pad-shutdown.service` if it exists
7. Reloads the user `systemd` manager, enables the persistent service, and restarts it immediately

## Verify

Safe probe:

```bash
python3 ~/.local/lib/razer-cooling-pad/razer_cooling_pad.py probe
```

Expected result:

- JSON output is printed
- `"present": true` means the pad is detected over USB
- if write access is missing, the JSON explains whether you need the bundled `udev` rules and `python3-hid`

Check whether the reconnectable profile daemon is active:

```bash
python3 ~/.local/lib/razer-cooling-pad/razer_cooling_pad.py apply
python3 ~/.local/lib/razer-cooling-pad/cooling-pad-hid.py fan-status
```

Expected result:

- `apply` returns JSON with either `"ok": true` or `"deferred": true`
- `fan-status` shows `"keepaliveActive": true` after the profile has been applied
- if the pad is powered on later or replugged, the keepalive process reapplies the red profile automatically

Check the temperatures and off/on state the alert watcher uses (sends no notifications):

```bash
python3 ~/.local/lib/razer-cooling-pad/cooling-pad-hid.py thermal-status
```

Expected result:

- JSON with `"padOff": false` while the pad is cooling, `"padOff": true` when it is off
- a `readings` list with CPU, GPU, and each NVMe SSD temperature in °C
- the active `thresholds` (CPU/GPU 80°C, SSD 70°C)
- the active `offNotification` settings (`count`, `delaySeconds`, `repeatSeconds`)

Open the GUI (same status without the CLI):

```bash
razer-cooling-pad
```

Inspect the installed services:

```bash
systemctl --user status razer-cooling-pad.service
journalctl --user -u razer-cooling-pad.service -n 50 --no-pager
```

## Optional hardware access rules

For direct lighting writes without root:

```bash
sudo install -Dm644 \
  ~/.local/lib/razer-cooling-pad/udev/70-razer-laptop-cooling-pad-hidraw.rules \
  /etc/udev/rules.d/70-razer-laptop-cooling-pad-hidraw.rules
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=hidraw
```

For direct fan control through the optional Python `hid` backend:

```bash
sudo apt install python3-hid
sudo install -Dm644 \
  ~/.local/lib/razer-cooling-pad/udev/71-razer-laptop-cooling-pad-usb.rules \
  /etc/udev/rules.d/71-razer-laptop-cooling-pad-usb.rules
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=1532 --attr-match=idProduct=0f43
```

Replug the cooling pad after installing the USB rule.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Run the command from this directory (`apps/razer-cooling-pad/`). The GUI
tests mock the backend subprocess, so no display or hardware is needed.

## Uninstall

```bash
./install.sh --uninstall
```

Disables the user service and removes `~/.local/lib/razer-cooling-pad/`,
the `~/.local/bin/razer-cooling-pad` launcher, the `.desktop` entry and
icon. The optional udev rules in `/etc/udev/rules.d/` are system files and
are only printed for manual `sudo` removal by the uninstaller.

## Default profile

The default profile is fan `20%` (boosted to `30%` under sustained heat, see "Thermal fan boost") with breathing red (`255 0 0`) lighting while the fan is off; the daemon switches the lighting to static bright green `(0, 255, 0)` while the fan is running (constants `PAD_OFF_RGB` / `PAD_ON_RGB` in `cooling-pad-hid.py`). The default percent is defined in three places that must be kept in sync:

- `DEFAULT_FAN_PERCENT` / `DEFAULT_RED_RGB` in `razer_cooling_pad.py` (used by manual `apply`)
- `DEFAULT_FAN_PERCENT` in `cooling-pad-hid.py` (daemon start/boost state)
- the `profile-daemon 20 255 0 0` arguments in `packaging/razer-cooling-pad.service` (used at login)
