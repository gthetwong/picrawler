"""PlayStation controller paired with the Pi, read through evdev.

Runs on its own thread. It turns stick movement into driver.drive(x, y) and
button presses into driver.action(name). It re-sends the stick position
10 times a second so the driver's 0.5s safety cutoff only trips when the
controller actually goes away. If no controller is connected it keeps
looking, so you can pair or wake the controller after starting the demo.
"""

import select
import threading
import time

# Buttons -> moves. Same layout as the web page.
BUTTON_ACTIONS = {
    "BTN_SOUTH": "stand",  # Cross
    "BTN_EAST": "sit",  # Circle
    "BTN_NORTH": "wave",  # Triangle
    "BTN_WEST": "dance",  # Square
    "BTN_TL": "look left",  # L1
    "BTN_TR": "look right",  # R1
    "BTN_START": "stop",  # Options: cancel the current move
}

# Buttons / D-pad -> sound effects. Same layout as the web page.
BUTTON_SOUNDS = {
    "BTN_TL2": "battle",  # L2
    "BTN_TR2": "warning",  # R2
    # Some drivers report the D-pad as buttons...
    "BTN_DPAD_UP": "happy2",
    "BTN_DPAD_DOWN": "depress",
    "BTN_DPAD_LEFT": "talk1",
    "BTN_DPAD_RIGHT": "bell",
}
# ...and the PlayStation driver reports it as a "hat" axis that reads -1/0/1.
HAT_SOUNDS = {
    ("ABS_HAT0Y", -1): "happy2",  # up
    ("ABS_HAT0Y", 1): "depress",  # down
    ("ABS_HAT0X", -1): "talk1",  # left
    ("ABS_HAT0X", 1): "bell",  # right
}

RESEND_EVERY = 0.1
ACTIVE = 0.1  # below this the stick counts as "let go"


def normalize(value, lo, hi):
    """Map a raw axis reading (e.g. 0..255) to -1..1, centre at 0."""
    mid = (lo + hi) / 2
    half = (hi - lo) / 2
    if half == 0:
        return 0.0
    return max(-1.0, min(1.0, (value - mid) / half))


def button_command(names):
    """What a button press does: ("action", name), ("sound", name) or None.

    evdev can give a button several names (e.g. BTN_SOUTH is also BTN_A),
    so `names` is a list and the first one we recognise wins.
    """
    for n in names:
        if n in BUTTON_ACTIONS:
            return ("action", BUTTON_ACTIONS[n])
        if n in BUTTON_SOUNDS:
            return ("sound", BUTTON_SOUNDS[n])
    return None


def find_controller(evdev):
    """Return the first device that has a left stick and face buttons."""
    ecodes = evdev.ecodes
    for path in evdev.list_devices():
        dev = evdev.InputDevice(path)
        caps = dev.capabilities()
        keys = caps.get(ecodes.EV_KEY, [])
        axes = [
            a[0] if isinstance(a, tuple) else a for a in caps.get(ecodes.EV_ABS, [])
        ]
        if ecodes.BTN_SOUTH in keys and ecodes.ABS_X in axes and ecodes.ABS_Y in axes:
            return dev
        dev.close()
    return None


class GamepadReader:
    def __init__(self, driver, sounds=None):
        self.driver = driver
        self.sounds = sounds
        self.connected = False
        self.name = None
        self.stop_event = threading.Event()

    def start(self):
        try:
            import evdev
        except ImportError:
            print("[gamepad] evdev not installed; Pi-paired controller disabled.")
            print("          Install with: sudo pip3 install evdev")
            return False
        self.thread = threading.Thread(target=self._loop, args=(evdev,), daemon=True)
        self.thread.start()
        return True

    def stop(self):
        self.stop_event.set()

    def _loop(self, evdev):
        announced_missing = False
        while not self.stop_event.is_set():
            dev = find_controller(evdev)
            if dev is None:
                if not announced_missing:
                    print("[gamepad] no controller found yet; will keep looking.")
                    announced_missing = True
                self.stop_event.wait(2)
                continue
            announced_missing = False
            self.connected, self.name = True, dev.name
            print(f"[gamepad] connected: {dev.name} ({dev.path})")
            try:
                self._read(evdev, dev)
            except OSError:
                print("[gamepad] controller disconnected.")
            finally:
                self.connected = False
                dev.close()

    def _read(self, evdev, dev):
        ecodes = evdev.ecodes
        rx, ry = dev.absinfo(ecodes.ABS_X), dev.absinfo(ecodes.ABS_Y)
        x = y = 0.0
        last_sent = 0.0
        was_active = False
        while not self.stop_event.is_set():
            ready, _, _ = select.select([dev.fd], [], [], RESEND_EVERY)
            if ready:
                for ev in dev.read():
                    if ev.type == ecodes.EV_ABS and ev.code == ecodes.ABS_X:
                        x = normalize(ev.value, rx.min, rx.max)
                    elif ev.type == ecodes.EV_ABS and ev.code == ecodes.ABS_Y:
                        y = -normalize(ev.value, ry.min, ry.max)  # up is 0 on the stick
                    elif ev.type == ecodes.EV_ABS and ev.value != 0:
                        axis = ecodes.ABS.get(ev.code)
                        sound = HAT_SOUNDS.get((axis, ev.value))
                        if sound:
                            self._play(sound)
                    elif ev.type == ecodes.EV_KEY and ev.value == 1:  # 1 = press
                        self._button(ecodes, ev.code)
            # Only talk while the stick is pushed (plus one "stop" on release),
            # so a browser controlling the robot at the same time isn't overridden.
            active = abs(x) > ACTIVE or abs(y) > ACTIVE
            now = time.monotonic()
            if active and now - last_sent >= RESEND_EVERY:
                self.driver.drive(x, y)
                last_sent = now
            elif was_active and not active:
                self.driver.drive(0.0, 0.0)
            was_active = active

    def _button(self, ecodes, code):
        names = ecodes.BTN.get(code) or ecodes.KEY.get(code) or str(code)
        if isinstance(names, str):
            names = [names]
        command = button_command(names)
        if command is None:
            print(f"[gamepad] unmapped button: {names}")
        elif command[0] == "action":
            self.driver.action(command[1])
        else:
            self._play(command[1])

    def _play(self, name):
        if self.sounds is None:
            return
        try:
            self.sounds.play(name)
        except ValueError as e:
            print(f"[gamepad] {e}")
