import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from backend_state import did_keyboard_become_available  # noqa: E402


class TestBackendState(unittest.TestCase):
    def test_only_new_or_replaced_keyboards(self):
        self.assertFalse(did_keyboard_become_available({}, {}))
        self.assertTrue(did_keyboard_become_available(
            {}, {"keyboard": {"serial": "keyboard-1"}}))
        self.assertFalse(did_keyboard_become_available(
            {"keyboard": {"serial": "keyboard-1"}},
            {"keyboard": {"serial": "keyboard-1"}}))
        self.assertTrue(did_keyboard_become_available(
            {"keyboard": {"serial": "keyboard-1"}},
            {"keyboard": {"serial": "keyboard-2"}}))


if __name__ == "__main__":
    unittest.main()
