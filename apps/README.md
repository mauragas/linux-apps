# apps/

One directory per application. Each app is self-contained and independently
buildable — it should not depend on code in another app's directory.

## Naming

- Directory: short `kebab-case` (`apps/clipboard-history`, not `ClipBoardHistory`).
- Binary / executable: same name as the directory.
- `.desktop` file: `<app-name>.desktop`.

## Layout of an app

```txt
apps/<app-name>/
├── README.md       # What it is, dependencies, build/run/install steps
├── LICENSE         # Only if it differs from the repo-root MIT license
├── src/            # Source code (or your stack's conventional layout)
└── packaging/
    ├── <app-name>.desktop
    ├── icon.svg    # or 256/512px PNG, per hicolor theme spec
    └── ...         # Flatpak manifest, AppImage recipe, .deb rules, PKGBUILD
```

Stack-specific folders (`src-tauri/`, `pkg/`, …) are fine too — build output
is covered by the root `.gitignore`; add an app-local `.gitignore` only for
artifacts specific to that app.

## Starting a new app

Create the directory layout above, then write
`apps/<app-name>/README.md` and add your code under `src/`:

```sh
mkdir -p apps/<app-name>/src apps/<app-name>/packaging
```

Remember to add the app to the table in the top-level [`../README.md`](../README.md).
