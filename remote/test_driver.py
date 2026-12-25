import pytest

import driver as driver_module
from driver import RobotDriver


class FakeClock:
    """Stands in for time.monotonic so tests can move time forward instantly."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class FakeCrawler:
    """Records every call instead of moving servos.

    Stops the driver after `stop_after` do_action calls, so run() can be
    called directly on the test's own thread and still finish.
    """

    def __init__(self, driver=None, stop_after=None, fail_on=None):
        self.driver = driver
        self.stop_after = stop_after
        self.fail_on = fail_on
        self.calls = []

    def do_action(self, name, step, speed):
        if name == self.fail_on:
            raise RuntimeError(f"servo error during {name}")
        self.calls.append(("do_action", name, step, speed))
        if self.stop_after is not None and len(self.calls) >= self.stop_after:
            self.driver.stop_event.set()

    def do_step(self, name, speed):
        self.calls.append(("do_step", name, speed))


@pytest.fixture
def clock(monkeypatch):
    fake = FakeClock()
    monkeypatch.setattr(driver_module.time, "monotonic", fake)
    return fake


@pytest.fixture
def d(clock):
    return RobotDriver(None)


# --- _choose_move: direction ---


@pytest.mark.parametrize(
    "x, y, gait",
    [
        (0.0, 1.0, "forward"),
        (0.0, -1.0, "backward"),
        (-1.0, 0.0, "turn left"),
        (1.0, 0.0, "turn right"),
    ],
)
def test_full_push_picks_gait_at_max_speed(d, x, y, gait):
    d.drive(x, y)
    assert d._choose_move() == (gait, RobotDriver.SPEED_MAX)


def test_stronger_axis_wins(d):
    d.drive(0.3, 0.9)
    assert d._choose_move()[0] == "forward"
    d.drive(-0.9, 0.3)
    assert d._choose_move()[0] == "turn left"


def test_equal_axes_prefer_walking_over_turning(d):
    d.drive(0.7, 0.7)
    assert d._choose_move()[0] == "forward"


# --- _choose_move: deadzone and speed ---


def test_inside_deadzone_stands_still(d):
    d.drive(0.1, -0.2)
    assert d._choose_move() is None


def test_deadzone_edge_is_min_speed(d):
    d.drive(0.0, RobotDriver.DEADZONE)
    assert d._choose_move() == ("forward", RobotDriver.SPEED_MIN)


def test_speed_scales_with_push(d):
    d.drive(-0.5, 0.1)
    assert d._choose_move() == ("turn left", 63)


# --- drive: clamping ---


def test_out_of_range_input_is_clamped(d):
    d.drive(0.0, 5.0)
    assert d._choose_move() == ("forward", RobotDriver.SPEED_MAX)
    d.drive(-12.0, 0.0)
    assert d._choose_move() == ("turn left", RobotDriver.SPEED_MAX)


# --- _choose_move: safety cutoff ---


def test_no_input_yet_stands_still(d):
    assert d._choose_move() is None


def test_fresh_input_is_used(d, clock):
    d.drive(0.0, 1.0)
    clock.now += RobotDriver.TIMEOUT - 0.01
    assert d._choose_move() is not None


def test_stale_input_stops_the_robot(d, clock):
    d.drive(0.0, 1.0)
    clock.now += RobotDriver.TIMEOUT + 0.01
    assert d._choose_move() is None


def test_new_input_after_timeout_resumes(d, clock):
    d.drive(0.0, 1.0)
    clock.now += 10
    d.drive(0.0, 1.0)
    assert d._choose_move() is not None


# --- run ---


def test_queued_action_runs_before_walking(clock):
    d = RobotDriver(None)
    d.crawler = FakeCrawler(driver=d, stop_after=2)
    d.drive(0.0, 1.0)
    d.action("wave")

    d.run()

    assert d.crawler.calls[:2] == [
        ("do_action", "wave", 1, RobotDriver.ACTION_SPEED),
        ("do_action", "forward", 1, RobotDriver.SPEED_MAX),
    ]


def test_sits_when_stopped(clock):
    d = RobotDriver(None)
    d.crawler = FakeCrawler(driver=d, stop_after=1)
    d.drive(0.0, 1.0)

    d.run()

    assert d.crawler.calls[-1] == ("do_step", "sit", 40)


def test_sits_even_if_walking_crashes(clock):
    d = RobotDriver(None)
    d.crawler = FakeCrawler(driver=d, fail_on="forward")
    d.drive(0.0, 1.0)

    with pytest.raises(RuntimeError):
        d.run()

    assert d.crawler.calls == [("do_step", "sit", 40)]


def test_failed_action_is_skipped_not_fatal(clock):
    d = RobotDriver(None)
    d.crawler = FakeCrawler(driver=d, stop_after=1, fail_on="moonwalk")
    d.action("moonwalk")
    d.drive(0.0, 1.0)

    d.run()

    assert d.crawler.calls[0] == ("do_action", "forward", 1, RobotDriver.SPEED_MAX)


# --- action queue: repeats are dropped ---


def test_only_latest_action_waits_in_line(d):
    for _ in range(30):  # e.g. a held key auto-repeating
        d.action("wave")
    d.action("dance")
    assert d.actions.qsize() == 1
    assert d.actions.get_nowait() == "dance"


def test_repeat_of_running_action_is_ignored(d):
    d.current_action = "wave"
    d.action("wave")
    assert d.actions.empty()


# --- drive: bad numbers ---


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), "fast", None])
def test_junk_input_counts_as_centred(d, bad):
    d.drive(bad, bad)
    assert d._choose_move() is None


# --- resting when idle ---


def test_sits_after_idle_then_not_again(clock):
    d = RobotDriver(None)
    d.crawler = FakeCrawler(driver=d)
    clock.now += RobotDriver.IDLE_SIT + 1
    d._rest_if_idle()
    d._rest_if_idle()
    assert d.crawler.calls == [("do_step", "sit", 40)]


def test_no_idle_sit_while_recently_moved(clock):
    d = RobotDriver(None)
    d.crawler = FakeCrawler(driver=d)
    clock.now += RobotDriver.IDLE_SIT - 1
    d._rest_if_idle()
    assert d.crawler.calls == []


def test_start_and_stop_with_real_thread():
    d = RobotDriver(None)
    d.crawler = FakeCrawler(driver=d)
    d.start()
    d.stop()

    assert not d.thread.is_alive()
    assert d.crawler.calls == [("do_step", "sit", 40)]


# --- cancelling a long move ---


class MoveList(dict):
    """Like the library's MoveList: indexing an unknown move is AttributeError."""

    def __getitem__(self, name):
        if name not in self:
            raise AttributeError(name)
        return dict.__getitem__(self, name)


class FramedCrawler:
    """A crawler whose moves are lists of frames, like the real library.

    `on_step(n)` runs after the n-th do_step, so a test can press buttons
    part-way through a move.
    """

    def __init__(self, driver, on_step=None):
        self.driver = driver
        self.on_step = on_step
        self.stand_position = 0
        self.move_list = MoveList(
            dance=[f"dance{i}" for i in range(10)], wave=["w0", "w1"]
        )
        self.steps = []

    def do_step(self, frame, speed):
        self.steps.append(frame)
        if self.on_step:
            self.on_step(len(self.steps))

    def do_action(self, name, step, speed):
        raise AssertionError("moves should be stepped frame by frame")


def test_move_runs_every_frame(clock):
    d = RobotDriver(None)
    d.crawler = FramedCrawler(d)
    d._run_action("wave")
    assert d.crawler.steps == ["w0", "w1"]


def test_stop_cancels_between_frames_then_stands(clock):
    d = RobotDriver(None)
    d.crawler = FramedCrawler(d, on_step=lambda n: n == 3 and d.action("stop"))
    d._run_action("dance")
    assert d.crawler.steps == ["dance0", "dance1", "dance2", "stand"]
    assert d.current_action is None


def test_pushing_the_stick_cancels_a_move(clock):
    d = RobotDriver(None)
    d.crawler = FramedCrawler(d, on_step=lambda n: n == 2 and d.drive(0.0, 1.0))
    d._run_action("dance")
    assert d.crawler.steps == ["dance0", "dance1", "stand"]


def test_tiny_stick_drift_does_not_cancel(clock):
    d = RobotDriver(None)
    d.crawler = FramedCrawler(d, on_step=lambda n: n == 2 and d.drive(0.05, 0.1))
    d._run_action("dance")
    assert len(d.crawler.steps) == 10


def test_different_move_cancels_and_queues(clock):
    d = RobotDriver(None)
    d.crawler = FramedCrawler(d, on_step=lambda n: n == 2 and d.action("wave"))
    d._run_action("dance")
    assert d.crawler.steps == ["dance0", "dance1", "stand"]
    assert d.actions.get_nowait() == "wave"


def test_unknown_move_is_skipped(clock, capsys):
    d = RobotDriver(None)
    d.crawler = FramedCrawler(d)
    d._run_action("moonwalk")
    assert d.crawler.steps == []
    assert "moonwalk" in capsys.readouterr().out
