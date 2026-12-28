#!/usr/bin/env python3
"""Physical evdev grabbing + uinput virtual input, stdlib only.

The daemon grabs the physical MX Master 3S evdev node and re-emits
everything on a single virtual input device created once at startup.
That virtual device is the heart of the "never destroy it" rule: it is
created before the mouse connects and lives for the daemon's whole
lifetime, so gnome-shell never sees a virtual device disappear
mid-session (which can crash it).

ioctl request numbers are computed the kernel way (_IOC[_OR|_OW]) so no
headers or third-party modules are needed.
"""

import ctypes
import errno
import fcntl
import glob
import os
import select
import struct

# evdev event types / codes (linux/input-event-codes.h)
EV_SYN = 0x00
EV_KEY = 0x01
EV_REL = 0x02
EV_MSC = 0x04

SYN_REPORT = 0x00

BTN_LEFT = 0x110
BTN_RIGHT = 0x111
BTN_MIDDLE = 0x112
BTN_SIDE = 0x113
BTN_EXTRA = 0x114
BTN_TASK = 0x115

REL_X = 0x00
REL_Y = 0x01
REL_HWHEEL = 0x06
REL_WHEEL = 0x08
REL_WHEEL_HI_RES = 0x0B
REL_HWHEEL_HI_RES = 0x0C

KEY_MAX = 0x2FF

_EVENT = struct.Struct("llHHi")  # struct timeval + u16 + u16 + s32
EVENT_SIZE = _EVENT.size


def _ioc(direction, typ, nr, size):
    return ((direction & 0x3) << 30) | ((size & 0x3FFF) << 16) \
        | ((typ & 0xFF) << 8) | (nr & 0xFF)


def _ior(typ, nr, size):
    if isinstance(size, type):  # a ctypes type was passed
        size = ctypes.sizeof(size)
    return _ioc(2, typ, nr, size)  # _IOC_READ


def _iow(typ, nr, size):
    if isinstance(size, type):  # a ctypes type was passed
        size = ctypes.sizeof(size)
    return _ioc(1, typ, nr, size)  # _IOC_WRITE


def _io(typ, nr):
    return _ioc(0, typ, nr, 0)


EVIOCGRAB = _iow(ord("E"), 0x90, ctypes.c_int)
EVIOCGNAME = lambda n: _ior(ord("E"), 0x06, n)  # noqa: E731
UI_SET_EVBIT = _iow(ord("U"), 100, ctypes.c_int)
UI_SET_KEYBIT = _iow(ord("U"), 101, ctypes.c_int)
UI_SET_RELBIT = _iow(ord("U"), 102, ctypes.c_int)
UI_SET_ABSBIT = _iow(ord("U"), 103, ctypes.c_int)
UI_DEV_CREATE = _io(ord("U"), 1)
UI_DEV_DESTROY = _io(ord("U"), 2)
UI_DEV_SETUP = _iow(ord("U"), 3, 92)


class _InputId(ctypes.Structure):
    _fields_ = [("bustype", ctypes.c_ushort),
                ("vendor", ctypes.c_ushort),
                ("product", ctypes.c_ushort),
                ("version", ctypes.c_ushort)]


class _UinputSetup(ctypes.Structure):
    _fields_ = [("id", _InputId),
                ("name", ctypes.c_char * 80),
                ("ff_effects_max", ctypes.c_uint32)]


def _set_bit(fd, request, code):
    """UI_SET_*BIT ioctls.

    Kernel quirk (seen on 7.0): these take the code **by value**, not by
    pointer — the pointer form reads back as a huge out-of-range code
    and fails EINVAL. Older kernels dereference the argument, where the
    by-value form faults EFAULT (small ints are never valid pointers for
    our code range) and we retry by pointer.
    """
    try:
        fcntl.ioctl(fd, request, int(code))
        return
    except OSError as exc:
        if exc.errno != errno.EFAULT:
            raise
    buf = bytearray(struct.pack("=i", int(code)))
    fcntl.ioctl(fd, request, buf, True)


def parse_input_devices(text):
    """Parse /proc/bus/input/devices into a list of dicts."""
    devices = []
    cur = {}
    for line in text.splitlines():
        if not line.strip():
            if cur:
                devices.append(cur)
                cur = {}
            continue
        key, _, rest = line.partition(": ")
        if key == "I":
            for part in rest.split():
                if "=" in part:
                    k, v = part.split("=", 1)
                    cur[k] = v
        elif key == "N":
            # N: Name="..."
            cur["Name"] = rest.split('"')[1] if '"' in rest else rest
        elif key == "H":
            # H: Handlers=mouse4 event23 kbd  (space-separated list)
            if rest.startswith("Handlers="):
                cur["Handlers"] = rest[len("Handlers="):].split()
        elif key == "S":
            for part in rest.split():
                if part.startswith("Sysfs="):
                    cur["Sysfs"] = part.split("=", 1)[1]
    if cur:
        devices.append(cur)
    return devices


def find_mouse_evdev(name="Logitech MX Master 3S", devices_text=None):
    """evdev path (/dev/input/eventN) of the mouse matching *name*."""
    if devices_text is None:
        try:
            with open("/proc/bus/input/devices", "r") as fh:
                devices_text = fh.read()
        except OSError:
            return None
    for dev in parse_input_devices(devices_text):
        if dev.get("Name") == name:
            for handler in dev.get("Handlers", []):
                if handler.startswith("event"):
                    return "/dev/input/" + handler
    return None


class PhysicalInput:
    """The real mouse node: read events, grab exclusively."""

    def __init__(self, path):
        self.path = path
        self.fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        self._grabbed = False
        self._buf = b""

    def name(self):
        try:
            buf = ctypes.create_string_buffer(256)
            fcntl.ioctl(self.fd, EVIOCGNAME(256), buf)
            return buf.value.decode("utf-8", "replace")
        except OSError:
            return ""

    def grab(self):
        if not self._grabbed:
            fcntl.ioctl(self.fd, EVIOCGRAB, 1)  # EVIOCGRAB takes int by value
            self._grabbed = True

    def ungrab(self):
        if self._grabbed:
            try:
                fcntl.ioctl(self.fd, EVIOCGRAB, 0)
            except OSError:
                pass
            self._grabbed = False

    @property
    def grabbed(self):
        return self._grabbed

    def fileno(self):
        return self.fd

    def read_events(self, timeout=0.0):
        """Drain available events -> [(etype, code, value), ...].

        Returns [] when nothing is ready. Raises OSError when the node
        vanished (Bluetooth disconnect).
        """
        rlist, _, _ = select.select([self.fd], [], [], timeout)
        if not rlist:
            return []
        events = []
        while True:
            try:
                chunk = os.read(self.fd, 4096)
            except BlockingIOError:
                break
            if not chunk:
                raise OSError("evdev EOF (device gone)")
            self._buf += chunk
            while len(self._buf) >= EVENT_SIZE:
                raw, self._buf = self._buf[:EVENT_SIZE], self._buf[EVENT_SIZE:]
                _sec, _usec, etype, code, value = _EVENT.unpack(raw)
                events.append((etype, code, value))
            # hidraw-style nodes return one packet per read; evdev may
            # need several reads to drain a burst.
            rlist, _, _ = select.select([self.fd], [], [], 0)
            if not rlist:
                break
        return events

    def close(self):
        self.ungrab()
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None


class VirtualInput:
    """One uinput device mirroring mouse + keyboard.

    Created once; kept for the daemon's lifetime. destroy() exists only
    for daemon shutdown — see module docstring for why that is the one
    dangerous operation mid-session.
    """

    NAME = "mouse-control Virtual Input"

    def __init__(self, name=NAME):
        self.name = name
        self.dropped_packets = 0
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        try:
            self._setup()
        except Exception:
            os.close(self.fd)
            self.fd = None
            raise

    def _setup(self):
        fd = self.fd
        for evbit in (EV_SYN, EV_KEY, EV_REL):
            _set_bit(fd, UI_SET_EVBIT, evbit)
        for code in range(0x00, 0x10):
            _set_bit(fd, UI_SET_RELBIT, code)
        for code in range(1, KEY_MAX + 1):
            _set_bit(fd, UI_SET_KEYBIT, code)
        setup = _UinputSetup()
        setup.id.bustype = 0x03  # BUS_USB (arbitrary)
        setup.id.vendor = 0x046D
        setup.id.product = 0xB034
        setup.name = self.name.encode("utf-8")[:79]
        fcntl.ioctl(fd, UI_DEV_SETUP, setup)
        # Push kernel autorepeat far away: our keypresses are taps; a
        # delayed release must never turn into a repeat storm (skipped
        # songs). 60s delay/period = effectively off for taps.
        try:
            rep = bytearray(struct.pack("=ii", 60000, 60000))
            fcntl.ioctl(fd, _iow(ord("E"), 0x03, 8), rep)
        except OSError:
            pass
        fcntl.ioctl(fd, UI_DEV_CREATE, 0)

    def send(self, events):
        """Write [(type, code, value), ...] followed by SYN_REPORT.

        Bounded retries, then drop: a wedged consumer (busy shell) must
        never wedge the daemon — input drops beats frozen input. The
        fd is non-blocking; EAGAIN means the reader is behind.
        """
        if self.fd is None:
            return
        out = bytearray()
        for etype, code, value in events:
            out += _EVENT.pack(0, 0, etype, code, value)
        out += _EVENT.pack(0, 0, EV_SYN, SYN_REPORT, 0)
        view = memoryview(bytes(out))
        attempts = 0
        while view and attempts < 5:
            try:
                n = os.write(self.fd, view)
            except BlockingIOError:
                attempts += 1
                select.select([], [self.fd], [], 0.005)
                continue
            except OSError:
                return
            if n <= 0:
                return
            view = view[n:]
        if view:
            self.dropped_packets += 1

    def press_key(self, code, value=1):
        self.send([(EV_KEY, code, value)])

    def destroy(self):
        if self.fd is not None:
            try:
                fcntl.ioctl(self.fd, UI_DEV_DESTROY, 0)
            except OSError:
                pass
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None


# Kernel key names -> evdev codes. Subset covering what mouse bindings
# realistically use: media keys, modifiers, F-keys, navigation, common
# combos. The UI offers exactly these names for key capture/binding.
KEY_CODES = {
    "KEY_ESC": 1, "KEY_1": 2, "KEY_2": 3, "KEY_3": 4, "KEY_4": 5,
    "KEY_5": 6, "KEY_6": 7, "KEY_7": 8, "KEY_8": 9, "KEY_9": 10,
    "KEY_0": 11, "KEY_MINUS": 12, "KEY_EQUAL": 13, "KEY_BACKSPACE": 14,
    "KEY_TAB": 15, "KEY_Q": 16, "KEY_W": 17, "KEY_E": 18, "KEY_R": 19,
    "KEY_T": 20, "KEY_Y": 21, "KEY_U": 22, "KEY_I": 23, "KEY_O": 24,
    "KEY_P": 25, "KEY_LEFTBRACE": 26, "KEY_RIGHTBRACE": 27,
    "KEY_ENTER": 28, "KEY_LEFTCTRL": 29, "KEY_A": 30, "KEY_S": 31,
    "KEY_D": 32, "KEY_F": 33, "KEY_G": 34, "KEY_H": 35, "KEY_J": 36,
    "KEY_K": 37, "KEY_L": 38, "KEY_SEMICOLON": 39, "KEY_APOSTROPHE": 40,
    "KEY_GRAVE": 41, "KEY_LEFTSHIFT": 42, "KEY_BACKSLASH": 43,
    "KEY_Z": 44, "KEY_X": 45, "KEY_C": 46, "KEY_V": 47, "KEY_B": 48,
    "KEY_N": 49, "KEY_M": 50, "KEY_COMMA": 51, "KEY_DOT": 52,
    "KEY_SLASH": 53, "KEY_RIGHTSHIFT": 54, "KEY_KPASTERISK": 55,
    "KEY_LEFTALT": 56, "KEY_SPACE": 57, "KEY_CAPSLOCK": 58,
    "KEY_F1": 59, "KEY_F2": 60, "KEY_F3": 61, "KEY_F4": 62,
    "KEY_F5": 63, "KEY_F6": 64, "KEY_F7": 65, "KEY_F8": 66,
    "KEY_F9": 67, "KEY_F10": 68, "KEY_NUMLOCK": 69, "KEY_SCROLLLOCK": 70,
    "KEY_KP7": 71, "KEY_KP8": 72, "KEY_KP9": 73, "KEY_KPMINUS": 74,
    "KEY_KP4": 75, "KEY_KP5": 76, "KEY_KP6": 77, "KEY_KPPLUS": 78,
    "KEY_KP1": 79, "KEY_KP2": 80, "KEY_KP3": 81, "KEY_KP0": 82,
    "KEY_KPDOT": 83, "KEY_F11": 87, "KEY_F12": 88, "KEY_SYSRQ": 99,
    "KEY_RIGHTALT": 100, "KEY_HOME": 102, "KEY_UP": 103,
    "KEY_PAGEUP": 104, "KEY_LEFT": 105, "KEY_RIGHT": 106,
    "KEY_END": 107, "KEY_DOWN": 108, "KEY_PAGEDOWN": 109,
    "KEY_INSERT": 110, "KEY_DELETE": 111, "KEY_PAUSE": 119,
    "KEY_LEFTMETA": 125, "KEY_RIGHTMETA": 126, "KEY_COMPOSE": 127,
    "KEY_MENU": 139,
    # Consumer / media keys (what this app's defaults use)
    "KEY_MUTE": 113, "KEY_VOLUMEDOWN": 114, "KEY_VOLUMEUP": 115,
    "KEY_POWER": 116, "KEY_STOP": 128, "KEY_PLAYPAUSE": 164,
    "KEY_NEXTSONG": 163, "KEY_PREVIOUSSONG": 165, "KEY_STOPCD": 166,
    "KEY_EJECTCD": 161, "KEY_BACK": 158, "KEY_FORWARD": 159,
    "KEY_MEDIA": 226, "KEY_MAIL": 155, "KEY_SEARCH": 217,
    "KEY_BRIGHTNESSDOWN": 224, "KEY_BRIGHTNESSUP": 225,
    "KEY_KBDILLUMDOWN": 236, "KEY_KBDILLUMUP": 237,
}
CODE_TO_KEY = {}
for _name, _code in KEY_CODES.items():
    CODE_TO_KEY.setdefault(_code, _name)

# Mouse button names <-> evdev codes (for the mouse_button action)
BUTTON_CODES = {
    "left": BTN_LEFT,
    "right": BTN_RIGHT,
    "middle": BTN_MIDDLE,
    "back": BTN_SIDE,
    "forward": BTN_EXTRA,
}
CODE_TO_BUTTON = {v: k for k, v in BUTTON_CODES.items()}


def event_paths():
    return sorted(glob.glob("/dev/input/event*"))
