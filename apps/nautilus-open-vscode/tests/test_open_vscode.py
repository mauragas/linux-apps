"""Tests for the Nautilus "Open in VS Code" extension.

Mocks Nautilus file objects and Popen; requires the Nautilus 4.0
typelib (python3-nautilus). Skipped where it is unavailable, since
the extension cannot be imported at all without it.
"""

import importlib.util
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

EXTENSION_PATH = str(Path(__file__).resolve().parent.parent / "open-vscode.py")


def load_extension_module():
    try:
        import gi

        gi.require_version("Nautilus", "4.0")
    except (ImportError, ValueError) as exc:
        raise unittest.SkipTest(f"Nautilus typelib unavailable: {exc}")
    spec = importlib.util.spec_from_file_location("open_vscode", EXTENSION_PATH)
    if spec is None or spec.loader is None:
        raise unittest.SkipTest(f"cannot load extension spec from {EXTENSION_PATH}")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except ImportError as exc:
        raise unittest.SkipTest(f"cannot import extension: {exc}")
    return module


def fake_file(path, is_directory, scheme="file"):
    file_ = MagicMock()
    file_.get_uri_scheme.return_value = scheme
    file_.get_uri.return_value = "file://" + path.replace(" ", "%20")
    file_.is_directory.return_value = is_directory
    file_.get_name.return_value = path.rsplit("/", 1)[-1]
    return file_


class OpenVSCodeExtensionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_extension_module()
        cls.ext = cls.mod.OpenVSCodeExtension()

    def test_folder_item_opens_folder_in_vscode(self):
        with patch.object(self.mod, "Popen") as popen:
            items = self.ext.get_file_items(
                None, [fake_file("/home/user/my project", True)]
            )
            self.assertEqual([i.props.label for i in items], ["Open in VS Code"])
            items[0].emit("activate")
            popen.assert_called_once_with(
                [self.mod.CODE, "/home/user/my project"], start_new_session=True
            )

    def test_file_item_opens_file_in_vscode(self):
        with patch.object(self.mod, "Popen") as popen:
            items = self.ext.get_file_items(None, [fake_file("/tmp/a b.txt", False)])
            self.assertIsNotNone(items)
            items[0].emit("activate")
            popen.assert_called_once_with(
                [self.mod.CODE, "/tmp/a b.txt"], start_new_session=True
            )

    def test_background_item_opens_current_directory(self):
        with patch.object(self.mod, "Popen") as popen:
            items = self.ext.get_background_items(
                None, fake_file("/home/user/my project", True)
            )
            self.assertEqual(
                [i.props.label for i in items], ["Open in VS Code Here"]
            )
            items[0].emit("activate")
            popen.assert_called_once_with(
                [self.mod.CODE, "/home/user/my project"], start_new_session=True
            )

    def test_multiple_selection_returns_no_items(self):
        files = [fake_file("/tmp/a", True), fake_file("/tmp/b", True)]
        self.assertIsNone(self.ext.get_file_items(None, files))

    def test_remote_locations_return_no_items(self):
        remote = fake_file("/tmp/a", True, scheme="sftp")
        self.assertIsNone(self.ext.get_file_items(None, [remote]))
        self.assertIsNone(self.ext.get_background_items(None, remote))

    def test_no_background_file_returns_no_items(self):
        self.assertIsNone(self.ext.get_background_items(None, None))

    def test_no_arguments_returns_no_items(self):
        self.assertIsNone(self.ext.get_file_items())
        self.assertIsNone(self.ext.get_background_items())
        self.assertIsNone(self.ext.get_file_items(None, []))


if __name__ == "__main__":
    unittest.main()
