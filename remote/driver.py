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
        # At most one action waits in line; a newer press replaces it, so
        # key auto-repeat or button mashing can't pile up moves.
        self.actions = queue.Queue(maxsize=1)
        self.current_action = None
        self.cancel_event = threading.Event()  # interrupts a running action
        self.stop_event = threading.Event()
        self.sitting = False
        self.last_moved = time.monotonic()

    def drive(self, x, y):
        with self.lock:
            self.x = _clean(x)
            self.y = _clean(y)
            self.last_update = time.monotonic()
            pushed = max(abs(self.x), abs(self.y)) >= self.DEADZONE
        if pushed and self.current_action:
            self.cancel_event.set()  # walking takes over from a long move

    def action(self, name):
        """Queue a one-shot move. "stop" cancels whatever is running.

        Pressing a different move cancels the current one and runs the new
        one. Repeats of the running move are ignored, and only the latest
        press waits in line (so a held key can't stack up moves).
        """
        if name == "stop":
            self._clear_queue()
            self.cancel_event.set()
            return
        if name == self.current_action:
            return
        if self.current_action:
            self.cancel_event.set()
        self._clear_queue()
        try:
            self.actions.put_nowait(name)
        except queue.Full:
            pass  # another thread squeezed one in; fine either way

    def _clear_queue(self):
        try:
            while True:
                self.actions.get_nowait()
        except queue.Empty:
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

    def _frames(self, name):
        """The list of poses for a move, or None if we can't get at them.

        Mirrors what the library's do_action does internally (both the old
        0.0.1 and the 2.x versions), so we can step through the poses
        ourselves and stop between any two of them.
        """
        move_list = getattr(self.crawler, "move_list", None)
        if move_list is None:
            return None
        move_list.stand_position = self.crawler.stand_position
        try:
            return list(move_list[name])
        except AttributeError:  # not a built-in move; try the add-on list
            extra = getattr(self.crawler, "move_list_add", {})
            if name not in extra:
                raise ValueError(f"no such move {name!r}") from None
            return list(extra[name])

    def _run_action(self, name):
        self.cancel_event.clear()
        self.current_action = name
        cancelled = False
        try:
            frames = self._frames(name)
            if frames is None:  # unknown crawler type: can't cancel, just run
                self.crawler.do_action(name, 1, self.ACTION_SPEED)
            else:
                for frame in frames:
                    if self.cancel_event.is_set():
                        cancelled = True
                        break
                    self.crawler.do_step(frame, self.ACTION_SPEED)
        except Exception as e:  # e.g. a move name the installed library lacks
            print(f"[driver] action {name!r} failed: {e!r}")
        finally:
            self.current_action = None
        if cancelled:
            print(f"[driver] {name!r} cancelled")
            self.crawler.do_step("stand", self.ACTION_SPEED)  # out of mid-move poses
        self.sitting = name == "sit" and not cancelled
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
