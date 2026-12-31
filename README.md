# Linux apps

A collection of small, open-source desktop applications and extensions for Linux.

Each app lives in its own directory under [`apps/`](#repository-structure), is
independently buildable, and ships with its own README, `.desktop` file, and
icon. Extension-only entries (no standalone app) are the exception: they ship
install instructions instead of a `.desktop` file and icon. This repository is
the home for them — not a single monolithic program.

## Repository structure

```txt
linux-apps/
├── apps/                  # One directory per application
│   └── <app-name>/        # e.g. apps/my-app/
│       ├── README.md
│       ├── src/
│       └── packaging/     # .desktop file, icon, Flatpak/AppImage specs
├── .github/               # Issue / PR templates, CI
├── CONTRIBUTING.md
└── LICENSE                # MIT
```

## Applications

| App | Description | Source |
| ----- | ------------- | -------- |
| Sticky Notes | Pin notes to your desktop — standalone GTK app (`apps/sticky-notes/app/`), plus an optional GNOME Shell extension (`apps/sticky-notes/`) that restores note window positions across restarts on Wayland | [`apps/sticky-notes`](apps/sticky-notes/) |
| Nautilus Open in VS Code | “Open in VS Code” right-click menu entries in GNOME Files — Nautilus Python extension-only entry (no standalone app) | [`apps/nautilus-open-vscode`](apps/nautilus-open-vscode/) |
| Mouse Control | Configure a Logitech mouse (MX Master 3S) from scratch — stdlib Python daemon (direct HID++/hidraw + evdev/uinput) plus a GTK4 settings UI with a drawn mouse map; boot-safe virtual devices, live config reload | [`apps/mouse-control`](apps/mouse-control/) |
| Razer Cooling Pad | Headless daemon + GTK4 control GUI for the Razer Laptop Cooling Pad (`1532:0f43`): 20% fan (30% thermal boost), red/green state lighting, off/overheating alerts | [`apps/razer-cooling-pad`](apps/razer-cooling-pad/) |
| Razer Keyboard RGB Control | Daemon + GTK4 app for Razer BlackWidow V3 Tenkeyless RGB via OpenRazer: static/custom colors, effects, brightness slider, per-key programmer-mode editor; saved lighting restored on reconnect/boot | [`apps/razer-keyboard-rgb-control`](apps/razer-keyboard-rgb-control/) |

## Adding a new app

1. Create the app directory, using a short `kebab-case` name (e.g.
   `apps/system-monitor`) and the layout in
   [`apps/README.md`](apps/README.md):

   ```sh
   mkdir -p apps/<app-name>/src apps/<app-name>/packaging
   ```

2. Fill in `apps/<app-name>/README.md`: what it does, dependencies, and exact
   build / run / install instructions. A new app without working build
   instructions is not done.

3. Put source code in `src/` (or follow your stack's conventions — Rust,
   Go, Python, C/C++, … — and ignore build output via the root `.gitignore`).

4. Add Linux integration under `packaging/`:
   - a `<app-name>.desktop` entry (validate with `desktop-file-validate`),
   - an icon (`256×256` / `512×512` PNG or SVG, following the
      [hicolor icon theme] spec),
   - packaging where practical: Flatpak manifest, AppImage recipe,
      `.deb`/`PKGBUILD`, …

5. Add a row for the app to the table above.

See [`apps/README.md`](apps/README.md) for the conventions in full and
[`CONTRIBUTING.md`](CONTRIBUTING.md) for general guidelines.

[hicolor icon theme]:
https://specifications.freedesktop.org/icon-theme-spec/

## Getting started

There are no mandatory runtime dependencies for the repository itself —
it is just sources. Per-app prerequisites (compiler, toolkit, Python, …)
are listed in each app's README. On Debian/Ubuntu, the usual build tools are:

```sh
sudo apt install git build-essential
```

## Contributing

Contributions are welcome — see [`CONTRIBUTING.md`](CONTRIBUTING.md).

## License

Released under the [MIT License](LICENSE) unless an individual app states
otherwise in its own directory.
