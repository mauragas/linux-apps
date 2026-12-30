#!/usr/bin/env python3
"""Unit tests for mouse-control (no hardware needed).

Run:  python3 -m pytest tests/ -q     (or)     python3 tests/test_mouse_control.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import hidpp  # noqa: E402
import config as cfgmod  # noqa: E402
from inputdev import parse_input_devices, find_mouse_evdev  # noqa: E402

# Addresses below are synthetic (00:11:...) — a real /proc sample would
# contain the device's Bluetooth MAC; never commit one.
SAMPLE_DEVICES = """
I: Bus=0005 Vendor=046d Product=b034 Version=0003
N: Name="Logitech MX Master 3S"
P: Phys=00:11:22:33:44:55
S: Sysfs=/devices/virtual/misc/uhid/0005:046D:B034.0001/input/input1
U: Uniq=66:77:88:99:aa:bb
H: Handlers=mouse4 event23
B: PROP=0
B: EV=17

I: Bus=0019 Vendor=0000 Product=0001 Version=0000
N: Name="Power Button"
H: Handlers=kbd event0
"""


def test_parse_input_devices():
    devs = parse_input_devices(SAMPLE_DEVICES)
    assert len(devs) == 2
    mouse = devs[0]
    assert mouse["Name"] == "Logitech MX Master 3S"
    assert mouse["Vendor"] == "046d"
    assert mouse["Handlers"] == ["mouse4", "event23"]
    assert find_mouse_evdev(devices_text=SAMPLE_DEVICES) == "/dev/input/event23"
    assert find_mouse_evdev("No Such Mouse", SAMPLE_DEVICES) is None


def test_build_and_parse_reports():
    # Requests are always long (0x11): BT devices don't declare short.
    req = hidpp.build_report(0xFF, 5, 2, b"\x01\x02")
    assert len(req) == 20 and req[0] == 0x11 and req[3] == 0x22
    req = hidpp.build_report(0xFF, 5, 2, b"\x01\x02\x03\x04")
    assert len(req) == 20 and req[0] == 0x11
    rep = hidpp.parse_report(bytes.fromhex("10ff0522aabbcc"))
    assert rep["feature"] == 5 and rep["function"] == 2
    assert rep["sw_id"] == 2 and rep["params"] == b"\xaa\xbb\xcc"
    # error report: [11, devidx, FF, orig_feature, (func<<4)|swid, code]
    err = hidpp.parse_report(bytes.fromhex("11ffff052207"))
    assert err["error"] and err["code"] == 7 and err["feature"] == 5
    assert err["function"] == 2 and err["sw_id"] == 2
    assert hidpp.parse_report(b"\x02\x00\x10\x20") is None  # plain HID input


def test_parse_notifications():
    pressed = hidpp.HidppDevice.parse_diverted_buttons(
        bytes.fromhex("005600c30000"))
    assert pressed == {0x56, 0xC3}
    ev = hidpp.HidppDevice.parse_thumbwheel_event(
        bytes.fromhex("ff9c12340205"))
    assert ev["rotation"] == -100 and ev["rotation_status"] == 2


def test_config_shipped_defaults():
    cfg = cfgmod.normalize_config({})
    assert cfg["dpi"] == 1000
    assert cfg["smartshift"] == {"on": True, "threshold": 20, "torque": 50}
    assert cfg["hires_scroll"]["on"] is True
    assert cfg["hires_scroll"]["multiplier"] == 0.4
    assert cfg["thumbwheel"]["left"]["keys"] == ["KEY_VOLUMEDOWN"]
    assert cfg["thumbwheel"]["right"]["keys"] == ["KEY_VOLUMEUP"]
    assert cfg["buttons"]["forward"]["keys"] == ["KEY_NEXTSONG"]
    assert cfg["buttons"]["gesture"] == {"action": "change_host",
                                          "host": "previous"}
    assert cfg["buttons"]["smartshift"]["keys"] == ["KEY_PLAYPAUSE"]


def test_config_normalizes_garbage():
    cfg = cfgmod.normalize_config({
        "dpi": "not-a-number",
        "hires_scroll": {"multiplier": 99},
        "thumbwheel": {"left": {"action": "nope"}},
        "buttons": {"forward": {"action": "keypress", "keys": [1, "KEY_A"]}},
    })
    assert cfg["dpi"] == 1000                      # fallback, not crash
    assert cfg["hires_scroll"]["multiplier"] == 3.0  # clamped
    assert "left" not in cfg["thumbwheel"]          # bad action dropped
    assert cfg["buttons"]["forward"] == {"action": "keypress",
                                           "keys": ["KEY_A"]}


def test_hidpp_dispatch_routing():
    """Responses complete the pending call; sw_id-0 reports go to handlers."""
    import threading
    dev = hidpp.HidppDevice("/nonexistent")
    seen = []
    dev.on_notification(9, 0, lambda p: seen.append(p))
    pend = {"feature": 5, "function": 2, "sw_id": 2,
            "event": threading.Event(), "result": None, "error": None}
    dev._pending = pend
    # notification (sw_id 0) -> handler, pending untouched
    dev._dispatch(bytes.fromhex("11ff09009c01"))
    assert seen == [b"\x9c\x01"]
    assert pend["result"] is None
    # matching response -> pending completes
    dev._dispatch(bytes.fromhex("10ff0522aabbcc"))
    assert pend["event"].is_set()
    assert pend["result"] == b"\xaa\xbb\xcc"
    # matching error -> HidppError stored
    pend2 = {"feature": 5, "function": 1, "sw_id": 2,
             "event": threading.Event(), "result": None, "error": None}
    dev._pending = pend2
    dev._dispatch(bytes.fromhex("11ffff051207"))
    assert pend2["event"].is_set()
    assert isinstance(pend2["error"], hidpp.HidppError)
    assert pend2["error"].code == 7


def test_feature_index_big_endian_param():
    dev = hidpp.HidppDevice("/nonexistent")
    seen = {}

    def fake_call(feature_index, function, params=b"", sw_id=2, timeout=2.0):
        seen["params"] = bytes(params)
        return bytes([7, 0x20])  # index 7, version 2

    dev.call = fake_call
    idx, ver = dev.feature_index(0x2201)
    assert idx == 7 and ver == 2
    assert seen["params"] == b"\x22\x01"  # big-endian, not little


def test_factory_default_stays_removed():
    # Regression: "factory default" in the UI removes the binding; the
    # normalizer must not resurrect shipped defaults for missing buttons.
    cfg = cfgmod.normalize_config({
        "buttons": {"forward": {"action": "keypress", "keys": ["KEY_A"]}},
        "thumbwheel": {"divert": True},
    })
    assert cfg["buttons"] == {"forward": {"action": "keypress",
                                           "keys": ["KEY_A"]}}
    assert "left" not in cfg["thumbwheel"] and "right" not in cfg["thumbwheel"]
    # ...while a file with no buttons/thumbwheel section keeps defaults.
    cfg2 = cfgmod.normalize_config({"dpi": 800})
    assert cfg2["buttons"]["gesture"] == {"action": "change_host",
                                           "host": "previous"}
    assert cfg2["thumbwheel"]["left"]["keys"] == ["KEY_VOLUMEDOWN"]


def test_config_roundtrip(tmp_path=None):
    import tempfile
    path = os.path.join(tempfile.mkdtemp(), "config.json")
    cfg = cfgmod.default_config()
    cfg["dpi"] = 1600
    cfgmod.save_config(cfg, path)
    loaded, mtime = cfgmod.load_config(path)
    assert loaded["dpi"] == 1600 and mtime is not None
    # corrupt file -> defaults, no exception
    with open(path, "w") as fh:
        fh.write("{nope")
    loaded, _ = cfgmod.load_config(path)
    assert loaded["dpi"] == 1000


def test_parse_battery_unified():
    # GetStatus: [SoC %, level bits, charging status, external power];
    # charging status: 0 discharging, 1 recharging, 2 slow, 3 full, 4 error
    b = hidpp.HidppDevice.parse_battery(bytes([15, 2, 0, 0]))
    assert b == {"level": 15, "status": "discharging"}
    b = hidpp.HidppDevice.parse_battery(bytes([90, 8, 1, 1]))
    assert b == {"level": 90, "status": "recharging"}
    b = hidpp.HidppDevice.parse_battery(bytes([50, 4, 2, 1]))
    assert b["status"] == "slow recharge"
    b = hidpp.HidppDevice.parse_battery(bytes([100, 8, 3, 1]))
    assert b["status"] == "full"
    b = hidpp.HidppDevice.parse_battery(bytes([50, 4, 4, 0]))
    assert b["status"] == "not charging"


def test_battery_uses_get_status_function():
    # Regression: func 0 is GetCapabilities ([level bitmask 0x0F, flags,
    # 0, ...]) — reading it as a percentage gave a stuck "15%".
    dev = hidpp.HidppDevice("/nonexistent")
    seen = {}

    def fake_call(feature_index, function, params=b"", sw_id=2, timeout=2.0):
        seen["feature_index"] = feature_index
        seen["function"] = function
        return bytes([90, 8, 1, 1])

    dev.feature_index = lambda fid: (8, 0)
    dev.call = fake_call
    assert dev.battery() == {"level": 90, "status": "recharging"}
    assert seen == {"feature_index": 8, "function": 1}


def test_wheel_scaler_math():
    import mouse_controld as M
    d = M.MouseDaemon.__new__(M.MouseDaemon)
    d.config = {"hires_scroll": {"multiplier": 0.4}}
    d._wheel_acc = 0.0
    d._wheel_low_acc = 0.0
    # one physical notch = 120 hi-res units -> 48 scaled, no REL_WHEEL yet
    ev = d._scale_wheel(120)
    assert ev == [(2, 0x0B, 48)]
    # three notches total -> 144 scaled -> one REL_WHEEL
    ev = d._scale_wheel(120)
    ev += d._scale_wheel(120)
    assert (2, 0x08, 1) in ev
    # negative direction truncates toward zero and accumulates remainder
    d._wheel_acc = 0.0
    d._wheel_low_acc = 0.0
    assert d._scale_wheel(-5) == [(2, 0x0B, -2)]
    assert d._scale_wheel(-5) == [(2, 0x0B, -2)]


def test_thumbwheel_one_trigger_per_notification():
    import struct as _st
    import mouse_controld as M

    class FakeExecutor:
        def __init__(self):
            self.triggers = []

        def trigger(self, action):
            self.triggers.append(action)

    d = M.MouseDaemon.__new__(M.MouseDaemon)
    d.config = {"thumbwheel": {"right": {"action": "keypress",
                                          "keys": ["KEY_VOLUMEUP"]}}}
    d.thumb_info = {"default_direction": -1}
    d.executor = FakeExecutor()
    # raw rotation -2, status active(2): normalized right, ONE trigger
    params = _st.pack(">h", -2) + bytes([0, 7, 2, 6])
    d._on_thumbwheel(params)
    assert len(d.executor.triggers) == 1
    # rot=0 / inactive status ignored
    d._on_thumbwheel(_st.pack(">h", -5) + bytes([0, 8, 0, 6]))
    d._on_thumbwheel(_st.pack(">h", 0) + bytes([0, 9, 2, 6]))
    assert len(d.executor.triggers) == 1


def test_effective_battery_status_trusts_device():
    import mouse_controld as M
    # The GetStatus charging byte is authoritative (verified live:
    # [90, 8, 1, 1] while USB-charging); no trend inference needed.
    assert M.effective_battery_status("recharging") == "recharging"
    assert M.effective_battery_status("discharging") == "discharging"
    assert M.effective_battery_status("full") == "full"
    assert M.effective_battery_status("slow recharge") == "slow recharge"
    assert M.effective_battery_status("unknown") == "unknown"
    assert M.effective_battery_status(None) == "unknown"
    assert M.effective_battery_status("") == "unknown"


def test_low_battery_band():
    import mouse_controld as M
    f = M.low_battery_band
    # first sight at 15% (discharging/unknown) -> notify band 20 once
    assert f(15, "unknown", None) == (20, 20)
    assert f(14, "discharging", 20) == (None, 20)      # no re-notify
    assert f(10, "discharging", 20) == (10, 10)        # escalate
    assert f(9, "discharging", 10) == (None, 10)
    assert f(5, "discharging", 10) == (5, 5)
    assert f(21, "discharging", 20) == (None, None)    # re-arm above 20...
    assert f(26, "discharging", 5) == (None, None)     # ...and above 25
    assert f(15, "recharging", 20) == (None, None)     # charging resets
    assert f(15, "full", None) == (None, None)
    assert f(None, "unknown", 20) == (None, 20)        # unknown level: keep
    assert f(-1, "unknown", None) == (None, None)


def test_config_super_and_modifier_aliases():
    # Super alone (e.g. Gesture -> Super) in friendly and canonical forms
    for keys in (["Super"], ["KEY_LEFTMETA"], ["leftmeta"], ["KEY_SUPER"]):
        cfg = cfgmod.normalize_config(
            {"buttons": {"gesture": {"action": "keypress", "keys": keys}}})
        assert cfg["buttons"]["gesture"] == {
            "action": "keypress", "keys": ["KEY_LEFTMETA"]}, keys
    # Combination: canonicalized, deduped, order preserved
    cfg = cfgmod.normalize_config({"buttons": {"gesture": {
        "action": "keypress",
        "keys": ["Super", "KEY_TAB", "KEY_TAB", "tab"]}}})
    assert cfg["buttons"]["gesture"]["keys"] == ["KEY_LEFTMETA", "KEY_TAB"]
    cfg = cfgmod.normalize_config({"buttons": {"gesture": {
        "action": "keypress", "keys": ["ctrl", "alt", "delete"]}}})
    assert cfg["buttons"]["gesture"]["keys"] == [
        "KEY_LEFTCTRL", "KEY_LEFTALT", "KEY_DELETE"]
    # Unknown key names are dropped; an all-unknown binding disappears
    cfg = cfgmod.normalize_config({"buttons": {"gesture": {
        "action": "keypress", "keys": ["KEY_NOPE", "Super"]}}})
    assert cfg["buttons"]["gesture"]["keys"] == ["KEY_LEFTMETA"]
    cfg = cfgmod.normalize_config({"buttons": {"gesture": {
        "action": "keypress", "keys": ["KEY_NOPE"]}}})
    assert "gesture" not in cfg["buttons"]


def test_modifier_split_combine_and_labels():
    from inputdev import (CODE_TO_KEY, KEY_CODES, canonical_key_name,
                          combine_keys, key_label, keys_label,
                          split_modifiers)
    # Right-Ctrl exists now (the GDK fallback maps Control_R to it)
    assert KEY_CODES["KEY_RIGHTCTRL"] == 97
    assert CODE_TO_KEY[97] == "KEY_RIGHTCTRL"
    assert KEY_CODES["KEY_LEFTMETA"] == 125
    # split: right-side Super snaps to the Super toggle, order canonical
    assert split_modifiers(["KEY_RIGHTMETA", "KEY_TAB"]) == (
        ["KEY_LEFTMETA"], ["KEY_TAB"])
    assert split_modifiers(["KEY_TAB", "KEY_LEFTCTRL"]) == (
        ["KEY_LEFTCTRL"], ["KEY_TAB"])
    # combine: modifiers first, deduped; lone Super stays lone Super
    assert combine_keys(["KEY_LEFTMETA"], ["KEY_TAB"]) == [
        "KEY_LEFTMETA", "KEY_TAB"]
    assert combine_keys([], ["KEY_LEFTMETA"]) == ["KEY_LEFTMETA"]
    assert combine_keys(["KEY_LEFTMETA"], ["KEY_LEFTMETA"]) == [
        "KEY_LEFTMETA"]
    assert combine_keys(["KEY_LEFTSHIFT"],
                        ["KEY_RIGHTMETA", "KEY_TAB"]) == [
        "KEY_LEFTSHIFT", "KEY_LEFTMETA", "KEY_TAB"]
    # friendly labels + aliases
    assert key_label("KEY_LEFTMETA") == "Super"
    assert keys_label(["KEY_LEFTMETA", "KEY_TAB"]) == "Super + Tab"
    assert canonical_key_name("Super") == "KEY_LEFTMETA"
    assert canonical_key_name("KEY_SUPER") == "KEY_LEFTMETA"
    assert canonical_key_name("nope") is None


def test_super_keypress_executor_events():
    import actions as actions_mod
    from inputdev import EV_KEY, KEY_CODES

    class FakeVirtual:
        def __init__(self):
            self.sent = []

        def send(self, events):
            self.sent.append(list(events))

    fake = FakeVirtual()
    ex = actions_mod.ActionExecutor(fake, None, {})
    meta = KEY_CODES["KEY_LEFTMETA"]
    tab = KEY_CODES["KEY_TAB"]
    # Super+Tab: modifiers press first, release in reverse order
    combo = {"action": "keypress", "keys": ["KEY_LEFTMETA", "KEY_TAB"]}
    ex.press(combo)
    ex.release(combo)
    assert fake.sent == [[(EV_KEY, meta, 1)], [(EV_KEY, tab, 1)],
                         [(EV_KEY, tab, 0)], [(EV_KEY, meta, 0)]]
    # Super alone (Gesture -> Super tap)
    fake.sent.clear()
    solo = {"action": "keypress", "keys": ["KEY_LEFTMETA"]}
    ex.trigger(solo)
    assert fake.sent == [[(EV_KEY, meta, 1)], [(EV_KEY, meta, 0)]]


def test_resolve_config_path():
    import tempfile
    assert cfgmod.resolve_config_path("") == ""
    assert cfgmod.resolve_config_path("   ") == ""
    with tempfile.TemporaryDirectory() as td:
        # existing directory -> mouse-control.json inside it
        assert cfgmod.resolve_config_path(td) == os.path.join(
            td, "mouse-control.json")
        # trailing slash on a not-yet-created folder -> same
        ghost = os.path.join(td, "ghost") + "/"
        assert cfgmod.resolve_config_path(ghost) == os.path.join(
            td, "ghost", "mouse-control.json")
        # plain file path unchanged (but absolute)
        f = os.path.join(td, "mine.json")
        assert cfgmod.resolve_config_path(f) == f


def test_resolve_config_path_expands_home():
    old_home = os.environ.get("HOME")
    try:
        os.environ["HOME"] = "/tmp/fakehome-mc-test"
        assert cfgmod.resolve_config_path("~/x.json") == \
            "/tmp/fakehome-mc-test/x.json"
        assert cfgmod.resolve_config_path("~") == os.path.join(
            "/tmp/fakehome-mc-test", "mouse-control.json")
    finally:
        if old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = old_home


def test_pointer_roundtrip_and_effective_path():
    import json
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        default = os.path.join(td, "config.json")
        target = os.path.join(td, "backup", "mouse-control.json")
        assert cfgmod.read_pointer(default) == ""  # missing file
        assert cfgmod.effective_config_path(default) == default
        cfgmod.write_pointer(target, default)
        assert cfgmod.read_pointer(default) == target
        assert cfgmod.effective_config_path(default) == target
        # explicit override (--config) beats the pointer
        other = os.path.join(td, "other.json")
        assert cfgmod.effective_config_path(default, override=other) == other
        # clearing removes only the pointer key, other keys preserved
        with open(default, "r") as fh:
            raw = json.load(fh)
        raw["dpi"] = 800
        with open(default, "w") as fh:
            json.dump(raw, fh)
        cfgmod.write_pointer("", default)
        assert cfgmod.read_pointer(default) == ""
        assert cfgmod.effective_config_path(default) == default
        with open(default, "r") as fh:
            assert json.load(fh)["dpi"] == 800
        # pointer to the default file itself counts as built-in
        cfgmod.write_pointer(default, default)
        assert cfgmod.read_pointer(default) == ""
        # corrupt stub -> built-in, no crash
        with open(default, "w") as fh:
            fh.write("{nope")
        assert cfgmod.read_pointer(default) == ""
        assert cfgmod.effective_config_path(default) == default


def test_probe_config_file():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        missing = os.path.join(td, "nope.json")
        assert cfgmod.probe_config_file(missing) == (False, False, "")
        good = os.path.join(td, "good.json")
        with open(good, "w") as fh:
            fh.write('{"dpi": 800}')
        assert cfgmod.probe_config_file(good) == (True, True, "")
        bad = os.path.join(td, "bad.json")
        with open(bad, "w") as fh:
            fh.write("{nope")
        exists, valid, error = cfgmod.probe_config_file(bad)
        assert exists and not valid and error
        lst = os.path.join(td, "list.json")
        with open(lst, "w") as fh:
            fh.write("[1, 2]")
        exists, valid, error = cfgmod.probe_config_file(lst)
        assert exists and not valid and "object" in error


def test_config_path_key_never_in_saved_settings():
    import json
    import tempfile
    # A hand-written pointer inside a settings file is ignored on load...
    cfg = cfgmod.normalize_config({"dpi": 800, "config_path": "/somewhere/x.json"})
    assert cfg["dpi"] == 800 and "config_path" not in cfg
    # ...and never persisted when saving settings anywhere.
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "nested", "deep", "c.json")
        cfg["config_path"] = "/somewhere/x.json"
        cfgmod.save_config(cfg, path)  # parents created on demand
        with open(path) as fh:
            assert "config_path" not in json.load(fh)


def test_ensure_config_preserves_pointer_stub():
    import json
    import tempfile
    # Regression: install.sh's no-arg ensure must not overwrite a pointer
    # stub with shipped defaults, and must seed a missing custom target.
    # Exercise it against a temp CONFIG_PATH by re-pointing the module
    # globals the helpers default to.
    with tempfile.TemporaryDirectory() as td:
        default = os.path.join(td, "config.json")
        target = os.path.join(td, "elsewhere", "mouse-control.json")
        with open(default, "w") as fh:
            json.dump({"config_path": target}, fh)
        old_default, old_dir = cfgmod.CONFIG_PATH, cfgmod.CONFIG_DIR
        cfgmod.CONFIG_PATH = default
        try:
            cfg, _mtime = cfgmod.ensure_config()
        finally:
            cfgmod.CONFIG_PATH = old_default
        with open(default) as fh:
            assert json.load(fh) == {"config_path": target}  # stub intact
        assert os.path.exists(target)                   # seeded
        with open(target) as fh:
            assert json.load(fh)["dpi"] == 1000         # shipped defaults
        assert cfg["dpi"] == 1000


def test_daemon_follows_pointer_switch_and_keeps_last_good():
    import json
    import tempfile
    import time
    import mouse_controld as M
    with tempfile.TemporaryDirectory() as td:
        default = os.path.join(td, "config.json")
        custom = os.path.join(td, "mouse-control.json")
        with open(custom, "w") as fh:
            json.dump({"dpi": 1600}, fh)
        cfgmod.save_config({"dpi": 400}, default)

        d = M.MouseDaemon.__new__(M.MouseDaemon)
        d._config_override = None
        d._default_config_path = default
        d.config_path = default
        d.config, d.config_mtime = cfgmod.load_config(default)
        assert d.config["dpi"] == 400
        d.hidpp = None  # _apply_config/_refresh_status stay out of the way

        # UI switches: pointer stub replaces the default file.
        cfgmod.write_pointer(custom, default)
        d._maybe_reload_config()
        assert d.config_path == custom
        assert d.config["dpi"] == 1600

        # Custom file becomes corrupt: last-good config kept, not defaults.
        with open(custom, "w") as fh:
            fh.write("{broken")
        time.sleep(0.02)  # ensure a distinct mtime
        d._maybe_reload_config()
        assert d.config["dpi"] == 1600

        # Fixing the file is picked up again.
        with open(custom, "w") as fh:
            json.dump({"dpi": 3200}, fh)
        time.sleep(0.02)
        d._maybe_reload_config()
        assert d.config["dpi"] == 3200

        # Clearing the pointer (default reseeded with settings) switches back.
        cfgmod.save_config({"dpi": 800}, default)
        d._maybe_reload_config()
        assert d.config_path == default
        assert d.config["dpi"] == 800


if __name__ == "__main__":
    fns = [(k, v) for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    failed = 0
    for name, fn in fns:
        try:
            fn()
            print("PASS", name)
        except Exception as exc:
            failed += 1
            print("FAIL", name, "->", exc)
    sys.exit(1 if failed else 0)
