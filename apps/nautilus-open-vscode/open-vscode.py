"""Nautilus (python3-nautilus) extension: "Open in VS Code".

Adapted from /usr/share/nautilus-python/extensions/open-tilix.py
(the Nautilus Python example contributed by Martin Enlund, modified
for Tilix).

Install with ./install.sh, which symlinks this file into
~/.local/share/nautilus-python/extensions/.
Then restart Nautilus: nautilus -q   (reopen Files afterwards)
"""

import shutil
from subprocess import Popen

import gi

gi.require_version("Nautilus", "4.0")
from gi.repository import Gio, GObject, Nautilus

CODE = shutil.which("code") or "/usr/share/code/code"


class OpenVSCodeExtension(GObject.GObject, Nautilus.MenuProvider):
    def _open_vscode(self, file_):
        if file_ is None or file_.get_uri_scheme() != "file":
            return
        # get_path() correctly decodes %20 etc., unlike unquoting the URI
        path = Gio.File.new_for_uri(file_.get_uri()).get_path()
        if not path:
            return
        try:
            Popen([CODE, path], start_new_session=True)
        except OSError:
            # e.g. the `code` binary is missing; see README troubleshooting
            pass

    def _menu_activate_cb(self, menu, file_):
        self._open_vscode(file_)

    def _make_menu_item(self, name, label, tip, file_):
        item = Nautilus.MenuItem(name=name, label=label, tip=tip)
        try:
            item.set_property("icon", "vscode")
        except Exception:
            # The icon property is optional and may not exist everywhere
            pass
        item.connect("activate", self._menu_activate_cb, file_)
        return item

    def get_file_items(self, *args):
        # Nautilus >= 43: get_file_items(menu, files); older: get_file_items(files)
        if not args:
            return
        files = args[-1]
        if len(files) != 1:
            return
        file_ = files[0]
        if file_.get_uri_scheme() != "file":
            return

        if file_.is_directory():
            tip = f"Open VS Code in {file_.get_name()}"
        else:
            tip = f"Open VS Code with {file_.get_name()}"

        return [
            self._make_menu_item(
                "NautilusPython::open_vscode_item",
                "Open in VS Code",
                tip,
                file_,
            )
        ]

    def get_background_items(self, *args):
        # Right-click on empty space inside a folder
        if not args:
            return
        file_ = args[-1]
        if file_ is None or file_.get_uri_scheme() != "file":
            return

        return [
            self._make_menu_item(
                "NautilusPython::open_vscode_bg_item",
                "Open in VS Code Here",
                "Open VS Code in this directory",
                file_,
            )
        ]
