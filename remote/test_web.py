import json
import threading
import urllib.error
import urllib.request

import pytest

from gamepad import normalize
from web import make_server, parse_action, parse_drive


class FakeDriver:
    def __init__(self):
        self.drives, self.actions = [], []

    def drive(self, x, y):
        self.drives.append((x, y))

    def action(self, name):
        self.actions.append(name)

    def status(self):
        return {"sitting": True, "action": None}


# --- parsing ---


def test_parse_drive_ok():
    assert parse_drive(b'{"x": 0.5, "y": -1}') == (0.5, -1.0)


@pytest.mark.parametrize(
    "body", [b"not json", b"[1, 2]", b'{"x": "fast"}', b'{"x": true, "y": 0}']
)
def test_parse_drive_rejects_junk(body):
    with pytest.raises(ValueError):
        parse_drive(body)


def test_parse_action_only_known_moves():
    assert parse_action(b'{"name": "wave"}') == "wave"
    with pytest.raises(ValueError):
        parse_action(b'{"name": "self destruct"}')


# --- gamepad axis normalisation ---


@pytest.mark.parametrize(
    "raw, expected", [(0, -1.0), (255, 1.0), (127.5, 0.0), (300, 1.0)]
)
def test_normalize(raw, expected):
    assert normalize(raw, 0, 255) == pytest.approx(expected)


# --- the real HTTP server, on a random port ---


@pytest.fixture
def server():
    driver = FakeDriver()
    srv = make_server(driver, port=0, battery=lambda: 7.91, camera=False)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv, driver, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def post(url, obj):
    req = urllib.request.Request(url, json.dumps(obj).encode(), method="POST")
    return urllib.request.urlopen(req, timeout=5)


def test_http_drive_and_action(server):
    _, driver, base = server
    post(base + "/drive", {"x": 0, "y": 1})
    post(base + "/action", {"name": "wave"})
    assert driver.drives == [(0.0, 1.0)]
    assert driver.actions == ["wave"]


def test_http_bad_request_is_400(server):
    _, driver, base = server
    with pytest.raises(urllib.error.HTTPError) as e:
        post(base + "/action", {"name": "explode"})
    assert e.value.code == 400
    assert driver.actions == []


def test_http_status_and_page(server):
    _, _, base = server
    status = json.load(urllib.request.urlopen(base + "/status", timeout=5))
    assert status["battery"] == 7.91 and status["camera"] is False
    page = urllib.request.urlopen(base + "/", timeout=5).read()
    assert b"PiCrawler Remote" in page


def test_http_video_without_camera_is_503(server):
    _, _, base = server
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(base + "/video?123", timeout=5)
    assert e.value.code == 503


class FakeSounds:
    def __init__(self):
        self.names = ["bell", "happy"]
        self.played = []

    def play(self, name):
        if name not in self.names:
            raise ValueError(name)
        self.played.append(name)


def test_http_sound(tmp_path):
    driver, sounds = FakeDriver(), FakeSounds()
    srv = make_server(driver, port=0, camera=False, sounds=sounds)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        post(base + "/sound", {"name": "happy"})
        with pytest.raises(urllib.error.HTTPError) as e:
            post(base + "/sound", {"name": "airhorn"})
        assert e.value.code == 400
        status = json.load(urllib.request.urlopen(base + "/status", timeout=5))
        assert status["sounds"] == ["bell", "happy"]
    finally:
        srv.shutdown()
        srv.server_close()
    assert sounds.played == ["happy"]
