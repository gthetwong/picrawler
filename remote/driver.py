import math
import queue
import threading
import time


def _clean(value):
    """Clamp to -1..1 and turn NaN/inf (or junk) into 0."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(value):
        return 0.0
    return max(-1.0, min(1.0, value))


class RobotDriver:
    TIMEOUT = 0.5
    DEADZONE = 0.25
    ACTION_SPEED = 70
    SPEED_MIN = 50
    SPEED_MAX = 90
    IDLE_SIT = 30.0  # seconds of no movement before sitting to rest the servos

    def __init__(self, crawler):
        self.crawler = crawler
        self.x, self.y = 0.0, 0.0
        self.last_update = 0.0
        self.lock = threading.Lock()
        # At most one action waits in line. Extra presses (key auto-repeat,
        # button mashing) are dropped instead of piling up.
        self.actions = queue.Queue(maxsize=1)
        self.current_action = None
        self.stop_event = threading.Event()
        self.sitting = False
        self.last_moved = time.monotonic()

    def drive(self, x, y):
        with self.lock:
            self.x = _clean(x)
            self.y = _clean(y)
            self.last_update = time.monotonic()

    def action(self, name):
        if name == self.current_action:
            return  # already doing it; ignore repeats
        try:
            self.actions.put_nowait(name)
        except queue.Full:
            pass

    def _choose_move(self):
        with self.lock:
            x = self.x
            y = self.y
            last_update = self.last_update
        if time.monotonic() - last_update > self.TIMEOUT:
            return None
        strength = max(abs(x), abs(y))
        if strength < self.DEADZONE:
            return None
        if abs(y) >= abs(x):
            gait = "forward" if y > 0 else "backward"
        else:
            gait = "turn right" if x > 0 else "turn left"
        fraction = (strength - self.DEADZONE) / (
            1.0 - self.DEADZONE
        )  # 0.0 at the deadzone edge, 1.0 at full push
        speed = round(self.SPEED_MIN + fraction * (self.SPEED_MAX - self.SPEED_MIN))
        return (gait, speed)

    def _run_action(self, name):
        self.current_action = name
        try:
            self.crawler.do_action(name, 1, self.ACTION_SPEED)
        except Exception as e:  # e.g. a move name the installed library lacks
            print(f"[driver] action {name!r} failed: {e!r}")
        finally:
            self.current_action = None
        self.sitting = name == "sit"
        self.last_moved = time.monotonic()

    def _rest_if_idle(self):
        if self.sitting or time.monotonic() - self.last_moved < self.IDLE_SIT:
            return
        self.crawler.do_step("sit", 40)
        self.sitting = True

    def run(self):
        try:
            while not self.stop_event.is_set():
                try:
                    name = self.actions.get_nowait()
                except queue.Empty:
                    name = None
                if name is not None:
                    self._run_action(name)
                    continue
                move = self._choose_move()
                if move is not None:
                    gait, speed = move
                    self.crawler.do_action(gait, 1, speed)
                    self.sitting = False
                    self.last_moved = time.monotonic()
                else:
                    self._rest_if_idle()
                    self.stop_event.wait(0.02)
        finally:
            self.crawler.do_step("sit", 40)

    def status(self):
        return {"sitting": self.sitting, "action": self.current_action}

    def start(self):
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.thread.join(timeout=5)
