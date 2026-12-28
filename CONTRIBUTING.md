# Contributing

Thanks for your interest. Small, focused pull requests work best here.

## Getting set up

```sh
git clone https://github.com/mauragas/linux-apps.git
cd linux-apps
```

Per-app build prerequisites are documented in each app's `README.md`
(e.g. `apps/<name>/README.md`).

## Adding or changing an app

- One app per directory under `apps/`, named in `kebab-case`.
- Keep build output out of git — the root `.gitignore` covers the usual
  artifacts (`build/`, `target/`, `node_modules/`, `*.AppImage`, `*.deb`, …).
  Add app-specific ignores locally rather than weakening the root rules.

## Linux integration checklist

Every shipped app should include, under its `packaging/` directory
(extension-only entries with no standalone app — e.g. a Nautilus extension —
skip the `.desktop` file and icon items):

- [ ] A valid `.desktop` file — check with `desktop-file-validate`.
- [ ] An icon (SVG preferred, or 256×256 / 512×512 PNG).
- [ ] Install instructions in the app's README (`make install`, Flatpak,
      AppImage, package manager, … — whatever the app supports).
- [ ] No absolute paths, no `sudo` at runtime, no writes outside the user's
      config/data directories (`$XDG_CONFIG_HOME`, `$XDG_DATA_HOME`, …).

## Code style

- Follow the formatting/linting conventions of the language or toolkit you
  are using; run the project's formatter before committing.
- `.editorconfig` sets the basics (UTF-8, LF, 4-space indent, final newline).
- Shell scripts: `bash -n` must pass; prefer `set -eu` (or `-euo pipefail`).

## Commits and pull requests

- Branch from `main`, e.g. `feat/<app-name>-window-controls` or
  `fix/<app-name>-crash-on-startup`.
- Write commit messages in the imperative mood, scoped where it helps:
  `my-app: handle Wayland display server`, `docs: fix install steps`.
- Reference related issues in the PR description and test on a real desktop
  session (note distro, desktop environment, and display server — X11/Wayland).
- Update the app's README and the table in the top-level `README.md` when
  behaviour or dependencies change.

## Reporting bugs

Use the bug report template. Include: distribution, desktop environment,
display server (X11/Wayland), steps to reproduce, and relevant log output
(journalctl / terminal output) with secrets removed.
