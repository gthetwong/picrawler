"""Web control: serves the page, proxies the camera, and takes drive commands.

Standard library only (the Pi runs Python 3.9 with few extras installed).
The page POSTs the stick position ~10x a second to /drive; that stream of
updates is what keeps the driver's safety cutoff from tripping. Close the
tab or lose Wi-Fi and the robot stops within half a second.

Endpoints:
  GET  /         the control page
  GET  /video    the camera's MJPEG stream (proxied from vilib on :9000)
  GET  /status   JSON: battery, controller, driver state
  POST /drive    {"x": -1..1, "y": -1..1}
  POST /action   {"name": "wave"}
  POST /sound    {"name": "happy"}
"""

import json
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

STATIC = Path(__file__).parent / "static"
CAMERA_URL = "http://127.0.0.1:9000/mjpg"
ACTIONS = {
    "stop",
    "stand",
    "sit",
    "wave",
    "dance",
    "push up",
    "look left",
    "look right",
}
MAX_BODY = 1024


def parse_drive(body):
    """Return (x, y) from a /drive body, or raise ValueError."""
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("expected an object")
    x, y = data.get("x", 0), data.get("y", 0)
    for v in (x, y):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("x and y must be numbers")
    return float(x), float(y)  # the driver clamps and drops NaN


def parse_action(body):
    """Return a known action name from an /action body, or raise ValueError."""
    data = json.loads(body)
    name = data.get("name") if isinstance(data, dict) else None
    if name not in ACTIONS:
        raise ValueError(f"unknown action {name!r}")
    return name


def parse_name(body):
    """Return the "name" string from a JSON body, or raise ValueError."""
    data = json.loads(body)
    name = data.get("name") if isinstance(data, dict) else None
    if not isinstance(name, str):
        raise ValueError("expected a name")
    return name


def make_handler(driver, gamepad=None, battery=None, camera=True, sounds=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass  # /drive arrives 10x a second; keep the terminal quiet

        def _send(self, code, body=b"", ctype="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code, obj):
            self._send(code, json.dumps(obj).encode())

        def do_GET(self):
            path = self.path.split("?")[0]
            if path in ("/", "/index.html"):
                self._send(
                    200,
                    (STATIC / "index.html").read_bytes(),
                    "text/html; charset=utf-8",
                )
            elif path == "/status":
                self._json(200, self._status())
            elif path == "/video":
                self._proxy_video()
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                return self._json(413, {"error": "too large"})
            body = self.rfile.read(length)
            try:
                if self.path == "/drive":
                    driver.drive(*parse_drive(body))
                elif self.path == "/action":
                    driver.action(parse_action(body))
                elif self.path == "/sound" and sounds is not None:
                    sounds.play(parse_name(body))  # unknown name -> ValueError
                else:
                    return self._json(404, {"error": "not found"})
            except ValueError as e:  # json.JSONDecodeError is a ValueError
                return self._json(400, {"error": str(e)})
            self._json(200, {"ok": True})

        def _status(self):
            volts = None
            if battery is not None:
                try:
                    volts = round(battery(), 2)
                except Exception:
                    volts = None
            return {
                "battery": volts,
                "controller": bool(gamepad and gamepad.connected),
                "controller_name": gamepad.name
                if gamepad and gamepad.connected
                else None,
                "camera": camera,
                "sounds": sounds.names if sounds is not None else [],
                **driver.status(),
            }

        def _proxy_video(self):
            if not camera:
                return self._json(503, {"error": "camera disabled"})
            try:
                upstream = urllib.request.urlopen(CAMERA_URL, timeout=5)
            except OSError:
                return self._json(503, {"error": "camera not ready"})
            with upstream:
                self.send_response(200)
                self.send_header("Content-Type", upstream.headers.get("Content-Type"))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    while True:
                        chunk = upstream.read1(16384)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # viewer closed the tab

    return Handler


def make_server(driver, port=8000, **kwargs):
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(driver, **kwargs))
    server.daemon_threads = True
    return server
