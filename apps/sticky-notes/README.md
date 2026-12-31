# Sticky Notes

Pin notes to your desktop on GNOME. This directory ships **both pieces
together**:

- the GTK app in `app/` (`io.github.mauragas.sticky-notes`, MIT — see the
  repo-root [`LICENSE`](../../LICENSE)), a complete standalone application, and
- the GNOME Shell extension at this directory's root (`extension.js`),
  which adds window-position restore across restarts — something a
  Wayland app cannot do by itself (see "Why an extension?" below).

**One install command installs both:**

```bash
./install.sh          # app + extension
```

## Install (app + extension)

Build dependencies, Debian/Ubuntu/Zorin:

```bash
sudo apt install meson ninja-build gettext libgjs-dev \
                 desktop-file-utils appstream nodejs npm
sudo npm install -g yarn@1.22.22   # Yarn Classic; there is no apt "yarn"
```

Runtime (already present on a GNOME desktop): `gjs`, GTK 4, libadwaita.

```bash
cd apps/sticky-notes
./install.sh
```

`install.sh`:

1. builds the app with Meson and installs it to `~/.local`
   (use `--prefix=DIR` for another prefix; make sure `$DIR/bin` is in
   your `PATH`),
2. installs the extension files (`extension.js`, `metadata.json`,
   `geometry.js`, `datafile.js`) into `~/.local/share/gnome-shell/extensions/sticky-notes`
   (also disabling/removing any legacy
   `sticky-notes-arranger@mauragas.github.io` and migrating its saved
   state), and enables it,
3. on Wayland, log out/in (or restart GNOME Shell) afterwards so the
   shell discovers the extension.

Verify:

```bash
~/.local/bin/io.github.mauragas.sticky-notes -v
gnome-extensions show sticky-notes
```

Options:

| Flag | Effect |
| --- | --- |
| *(none)* | Install **both** app and extension (default) |
| `--app-only` | Install only the app (no extension) |
| `--extension-only` | Install only the extension (no app build) |
| `--link` | Extension: symlink this directory instead of copying (development) |
| `--prefix=DIR` | App install prefix (default `~/.local`) |

### Manual app-only build (packagers/developers)

Building `app/` directly installs only the app — the extension above is
not included:

```bash
cd apps/sticky-notes/app
meson setup _build --prefix="$HOME/.local"   # or /usr/local for system-wide
meson compile -C _build
meson install -C _build        # sudo … for a system prefix
```

Packagers can stage with `DESTDIR=... meson install -C _build`.

## Why an extension?

GTK 4/Wayland clients have no API to read or set their top-level window's
absolute position — the compositor owns global coordinates. So the app
alone cannot restore positions on Wayland; only code running inside
GNOME Shell (Mutter, via `Meta.Window.move_resize_frame`) can. The
extension tracks Sticky Notes windows, saves their rect + monitor after
1.5 s of inactivity (also on close/disable/logout) to
`~/.local/state/gnome-shell/sticky-notes/window-state.json` — or, when a
data file is configured (see "Single-file storage" below), into that
file's `windowPositions` section instead — and restores
them (relative to the monitor's work area) when the app reopens a note.
A note with a saved position is kept hidden while its rect is
reapplied, and starting notes are only faded in together once every
one of them is in place — notes never flash at the compositor's
default placement, jump afterwards, or pop in one by one. (Notes
without a saved position, and windows that already existed when the
extension was enabled mid-session, are shown at once as before.)
Deleting that file is safe: positions are simply re-learned. Only
individual note windows are tracked this way: the **All Notes** list
window ("Sticky Notes") is deliberately left at the compositor's
default (centred) placement, as are empty notes (titled
"Sticky Note" until they have content) — restoring a new empty note
to a previous empty note's saved rect is what made new notes jump —
and popovers/menus — which GTK titles after the app, like the
all-notes window — are never moved or saved, so opening All Notes
from a note's menu cannot displace the notes or drop the list
window on top of one.

Without the extension (`--app-only`) the app still works fully — notes,
formatting, colours, dark theme, and which notes were open are restored;
only window positions fall back to the compositor's default placement.

**Compatibility:** GNOME Shell 46–48, Wayland and Xorg.

> Limitations: windows are matched by title, which the app derives from
> the first 20 characters of the note. Two notes starting alike share
> one saved position; empty notes ("Sticky Note") and a note whose
> first line is exactly "Sticky Notes" or "Sticky Note" are left at
> the default placement instead of being restored. Window-state
> titles are note-derived, so the state file may contain small note
> snippets in plain text.

Distributable extension zip (note `--extra-source`: `gnome-extensions
pack` omits `geometry.js` and `datafile.js` by default, which would break
the extension):

```bash
gnome-extensions pack --extra-source=geometry.js \
    --extra-source=datafile.js \
    --out-dir=/tmp/sticky-notes-pack .
# install with: gnome-extensions install /tmp/sticky-notes-pack/sticky-notes.shell-extension.zip
```

## Use

Launch **Sticky Notes** from the applications menu. `-n` opens a new note,
`-a` the all-notes view, `-i` only opens notes that were left open (handy
for autostart). Position saving (with the extension) is automatic —
arrange your notes and stop moving them.

### Checkbox lists

The checkbox button in a note's formatting toolbar turns lines into a
checklist: with text selected it converts the selected lines, with no
selection the whole note except the title line (see "Note titles"
below; select the title line too if you want it converted). Items are stored as plain Markdown task lines
(`- [ ] item`), but in the note window each one shows a clickable
checkbox icon instead of the literal prefix (the All Notes preview shows
the plain text). Click the icon to check an item off (its text is struck
through) or back on. Pressing the button again when every
target line is already a checkbox item removes the checkboxes. Pressing
Enter at the end of an item starts a new unchecked item, and Enter on an
empty item ends the list — like the plain `-` lists. Hand-typed or pasted
`- [ ]`/`- [x]` lines work the same way.

### Ordered lists

The ordered-list button in the formatting toolbar turns lines
into a numbered list (`1. …`, `2. …`, …): with text selected it converts the
selected lines, with no selection the whole note except the title
line. Numbering runs from 1
across the converted lines (blank lines are kept as-is), and existing
`-`/`1.`/`- [ ]` markers are replaced rather than nested. Pressing the
button again when every target line is already numbered removes the
numbers. Pressing Enter at the end of a numbered item continues with the
next number on the new line, and Enter on an empty numbered item ends the
list — the same auto-continue plain `1.` lists have always had.

By default the note toolbar shows Checkbox List and Ordered List first,
followed by Bold, Italic, Underline, and Strikethrough. Preferences →
Note Toolbar lets you reorder these buttons with the up/down arrows, hide
individual ones with their switches (hiding all of them collapses the
toolbar), and reset to the default order.

### Note titles

A note's first line is its title: it is shown in larger bold text in the
note window and in the All Notes previews (a one-line note is entirely a
title). If the first line is blank or whitespace-only there is no title —
the next line stays body text. Turn this off in Preferences → Text →
**Show Note Title**; the change applies immediately to open notes.
Title styling is visual only and independent of manual formatting:
bolding the first line by hand still shows (and stays) when titles are
turned off. The checkbox and ordered-list buttons likewise ignore the
title line when nothing is selected, so a whole-note conversion never
turns the title into a list item.

### Snapping & alignment guides

With the extension enabled, dragging (or resizing) a note near another note
or a screen edge shows alignment guides while you drag — the note's
top/bottom/sides/centres lining up with a neighbour's, a note tiling flush
against a neighbour's edge, or a note centred with equal gaps between two
neighbours (with the gap size labelled). Let go and the note snaps into
that alignment; snapped positions are saved like any other placement.
Hold **Ctrl** during a drag to suspend snapping for that drag and place the
note freely. Preferences → Arrangement can turn snapping off and set the
gap (in px) kept between notes tiled edge-to-edge (default 0: edges touch).
Snapping considers only other notes on the same monitor and workspace,
plus the monitor's work-area edges, and needs the extension — a Wayland
client cannot read or set absolute window positions, so without the
extension the Preferences → Arrangement rows have no effect.

### Arranging all notes

The note menu and the All Notes menu both have an **Arrange All Notes**
item (under Preferences). It gathers every currently open note (closed
notes stay closed) packed tightly together centred on the primary
monitor, with the Preferences → Snap Gap spacing between notes.
Notes are fitted into a grid centred on the monitor: every column
count is tried and the fitting grid whose bounding box occupies the
least area wins — among grids that use both axes, so notes spread
sideways and up/down as their sizes best fit together instead of
collapsing into a single row or column. Each note keeps its natural
width, but is stretched vertically to its row's height (the tallest
note in that row), so every row has a straight bottom edge and the
next row touches it: there is no space between notes beyond the Snap
Gap — a short note beside a tall one no longer leaves a notch of
desktop showing under it (a free-form packing cannot promise that
when the note below is wider than the short one). Each note is first
sized to the smallest
window that shows its full text without scrolling (short notes shrink
to their longest line; long lines wrap at your default note width);
the row stretch only ever makes a short note taller than that minimum,
never narrower, so its text layout does not change.
Notes always stay inside the screen: if the natural sizes do not all
fit, they are scaled down uniformly (down to a 120px minimum) until
the grid fits, so a very long note may scroll again rather than spill
off-screen. Arranged notes never overlap when a fitting grid exists:
sizes are floored at each window's own minimum size (the headerbar
buttons alone force ~206px), and the extension re-checks the actual
frame rects after moving and re-lays-out with the real sizes if the
window manager enforced anything larger.

Like snapping, arranging needs the GNOME Shell extension — only the
extension can move and resize windows on Wayland. Without it (app-only
install, or the extension disabled), Arrange All Notes shows a dialog
saying so instead of silently doing nothing. Minimized notes and
notes on other workspaces are left where they are. Arranged positions
are saved like any other placement and restored on the next launch.
As with position restore, notes sharing the same first line share a
title and are matched to windows by that title, so their sizes may be
swapped between them.

### Single-file storage: backup & restore

By default notes live in per-note files under
`~/.local/share/io.github.mauragas.sticky-notes/notes/`, settings in dconf,
and window positions in the extension's state file. **Preferences → Data**
lets you instead point the app at one JSON file (any path, e.g. in a
backup or synced directory — or simply pick the folder and let it use
`sticky-notes.json` inside it): all notes (text, formatting, style, size,
open state), all settings (colours, fonts, defaults, snapping…), and —
with the extension — window positions and monitors are then stored in
that single file, updated live as you work. The app owns the `notes` and
`settings` sections and the extension owns `windowPositions`; both write
atomically and preserve each other's sections.

- **Backing up** is just copying/syncing that file. **Restoring** after a
  reinstall or on a new machine: install Sticky Notes, open
  Preferences → Data, set the path to the file, and restart when prompted —
  notes, settings, start-on-boot, and (with the extension) window
  positions/monitors come back from the file. The path itself is the one
  setting kept in dconf (a fresh install cannot know where the file is
  until you tell it); reinstalling normally does not wipe dconf, so
  usually you only set it once ever.
- Setting a path that does not exist yet creates it, seeded with your
  current notes/settings and the extension's current positions. Setting
  one that already holds a data file asks for confirmation (it replaces
  the currently loaded notes/settings; the old copies are left untouched)
  and restarts the app. **Clear** returns to the built-in split storage
  and leaves the file untouched.
- If the file becomes unreadable, it is never overwritten — the app falls
  back to the built-in storage and says so in Preferences → Data, so the
  file stays available for recovery. Fix or replace it, then restart.
- Notes are plain text in the file, like the per-note files before. Edit
  the file only while Sticky Notes is quit (running-app saves would
  overwrite hand edits to the notes/settings sections), and do not run
  two machines against one synced file at the same time — sections are
  preserved, but concurrent edits are last-writer-wins.

`STICKY_NOTES_DEBUG=1` in the GNOME Shell environment enables verbose
extension logs.

## Privacy

Everything stays on your machine: by default notes are stored only in
`~/.local/share/io.github.mauragas.sticky-notes/notes/`, and the
extension's window-state file (see "Why an extension?" above) only in
`~/.local/state/gnome-shell/sticky-notes/`. If you configure a data file
(Preferences → Data), notes, settings and positions are instead stored
in that one plain-text JSON file at the path you chose — and in the
built-in locations only as much as the fallback described there. There
is no network access, account, sync, or telemetry in either the app or
the extension. Deleting either directory is safe; the app simply
restarts with no notes / default window positions (deleting a configured
data file is likewise safe: it is recreated from the built-in storage on
next launch if that still exists, otherwise empty).

## Uninstall

Both (undo `./install.sh`):

```bash
gnome-extensions disable sticky-notes
rm -rf ~/.local/share/gnome-shell/extensions/sticky-notes
ninja -C apps/sticky-notes/app/_build uninstall
rm -rf ~/.local/share/io.github.mauragas.sticky-notes   # optional: deletes your notes
```

Uninstalling never touches a configured data file — delete it yourself
if you no longer want the backup.

## Tests

```bash
# Extension geometry helpers (in this directory, needs Node.js):
npm test

# App: TypeScript typecheck, desktop-file, schema, and AppStream validation:
meson test -C apps/sticky-notes/app/_build

# TypeScript typecheck on its own (after `yarn install` in app/):
yarn --cwd app run typecheck
```
