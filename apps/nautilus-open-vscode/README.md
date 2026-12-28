# nautilus-open-vscode

> **Type:** Nautilus Python extension (`python3-nautilus`) — extension-only.
> There is no standalone app, `.desktop` file, or icon.

Adds **Open in VS Code** entries to the GNOME Files (Nautilus) right-click menu, mirroring the built-in **Open in Terminal** entry: right-click a folder to open it in VS Code, or right-click empty space to open the current directory.

## What it does

- Right-click a **folder** in Nautilus -> **Open in VS Code** opens that folder in VS Code
- Right-click a **file** -> **Open in VS Code** opens the file in VS Code
- Right-click **empty space** inside a folder -> **Open in VS Code Here** opens the current directory in VS Code
- Only local (`file://`) locations get an entry; remote locations (for example `sftp://`) are ignored
- Only a single selection gets an entry

## Requirements

- GNOME Files (Nautilus) — verified on Nautilus 46.4 (Ubuntu)
- `python3-nautilus` Python bindings, which provide the Nautilus extension API:

  ```bash
  sudo apt install python3-nautilus
  ```

- VS Code with the `code` command on `PATH` (the extension falls back to `/usr/share/code/code`)

This extension is adapted from the **Open in Tilix** entry (`/usr/share/nautilus-python/extensions/open-tilix.py` — the Nautilus Python example contributed by Martin Enlund, modified for Tilix), which uses the same mechanism; `python3-nautilus` may already be present if such an entry is installed.

## Files

| File             | Description                                         |
| ---------------- | --------------------------------------------------- |
| `open-vscode.py` | Nautilus Python extension (the actual menu entries) |
| `install.sh`     | Installer/uninstaller (symlinks the extension)      |
| `tests/`         | Unit tests (mocked Nautilus files, no GUI needed)   |

## Install

```bash
cd apps/nautilus-open-vscode
./install.sh
nautilus -q   # restart Files so it loads the new extension, then reopen Files
```

This symlinks `open-vscode.py` into `~/.local/share/nautilus-python/extensions/` (the per-user Nautilus Python extensions directory), so edits in this repository take effect on the next Nautilus restart. `nautilus -q` closes any open Files windows.

If the destination already exists as a regular file (for example from a manual copy), the installer refuses to overwrite it:

```text
ERROR: ~/.local/share/nautilus-python/extensions/open-vscode.py exists and is not a symlink - remove it first.
```

Remove that file and rerun `./install.sh`.

### Install options

| Command                    | Description                    |
| -------------------------- | ------------------------------ |
| `./install.sh`             | Install the extension          |
| `./install.sh --uninstall` | Remove the installed extension |
| `./install.sh --help`      | Show usage                     |

Set `NAUTILUS_PYTHON_EXTENSIONS_DIR` to install somewhere other than `~/.local/share/nautilus-python/extensions`:

```bash
NAUTILUS_PYTHON_EXTENSIONS_DIR="$HOME/.local/share/nautilus-python/extensions" ./install.sh
```

## Usage

After restarting Nautilus (`nautilus -q`, then reopen Files):

1. Right-click any folder -> **Open in VS Code**
2. Right-click empty space inside a folder -> **Open in VS Code Here**
3. Right-click a file -> **Open in VS Code**

## How it works

`open-vscode.py` implements `Nautilus.MenuProvider`:

- `get_file_items()` adds **Open in VS Code** for a single selected folder or file
- `get_background_items()` adds **Open in VS Code Here** for right-clicks on empty space

On activation it resolves the selected item to a local path with `Gio.File.new_for_uri(...).get_path()` (which correctly decodes percent-encoding such as `%20`, unlike unquoting the URI string) and launches VS Code detached:

```python
Popen([CODE, path], start_new_session=True)
```

Non-`file://` schemes return no menu items, so remote (`sftp://`, `ftp://`) locations are skipped.

## Verification

Unit tests mock the Nautilus file objects and `Popen`, so no GUI or running Nautilus is needed (they are skipped where the Nautilus 4.0 typelib is unavailable):

```bash
cd apps/nautilus-open-vscode && python3 -m unittest discover -s tests -v
python3 -m py_compile open-vscode.py
```

Observed outcome on Nautilus 46.4: all 7 tests pass — folder, file, and background activations call `/usr/bin/code <path>` with spaces in the path decoded, multi-selection and `sftp://` locations return no items.

Manual check after installing:

1. Run `./install.sh`, then `nautilus -q` and reopen Files
2. Right-click a folder -> **Open in VS Code** appears and opens that folder in VS Code
3. Right-click empty space inside a folder -> **Open in VS Code Here** appears and opens the current directory
4. Right-click a file -> **Open in VS Code** appears and opens the file
5. Right-click in a remote (`sftp://`) location -> no VS Code entry (expected)

## Troubleshooting

- **No VS Code entry after installing** — Nautilus must be restarted
  (`nautilus -q`, then reopen Files); a logout/login is the last resort.
  Confirm the symlink resolves to an existing file:
  `test -e ~/.local/share/nautilus-python/extensions/open-vscode.py && echo OK`.
  Plain `ls -l` also lists a *broken* symlink, so the link can look present
  while Nautilus fails to load it
  (`ModuleNotFoundError: No module named 'open-vscode'` in the journal);
  if the repository was moved (for example to a different drive or mount
  point), rerun `./install.sh` from the new location and restart Nautilus.
- **`python3-nautilus` missing** — install it with `sudo apt install python3-nautilus`, then restart Nautilus. `./install.sh` warns about this at install time.
- **Extension errors on startup** — inspect the user journal for Nautilus Python errors:

  ```bash
  journalctl --user -f | grep -i nautilus
  ```

- **`code` not found when clicking the entry** — check `which code`; the extension falls back to `/usr/share/code/code`, so either put `code` on `PATH` or install VS Code at that location.
- **Entry missing in remote locations** — expected by design; the extension only handles local `file://` paths.
- **`ERROR: ... exists and is not a symlink`** — remove the existing file at the destination and rerun `./install.sh` (see [Install](#install)).

## Uninstall

```bash
cd apps/nautilus-open-vscode
./install.sh --uninstall
nautilus -q   # then reopen Files
```

## License

MIT — see the repository-root [`LICENSE`](../../LICENSE).
