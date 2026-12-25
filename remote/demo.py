"""PiCrawler remote-control demo: camera + web page + PS controller.

On the Pi:
    sudo python3 remote/demo.py            # everything
    sudo python3 remote/demo.py --no-camera

Then open http://raspberrypi.local:8000 (keyboard, on-screen buttons, phone),
or tunnel for a laptop-paired gamepad:
    ssh -L 8000:localhost:8000 crawler     # then open http://localhost:8000
A controller paired to the Pi works with no browser at all.
Ctrl+C sits the robot down and exits.
"""

import argparse
import socket

from driver import RobotDriver
from gamepad import GamepadReader
from sounds import SoundPlayer
from web import make_server

# The Pi runs the old picrawler 0.0.1 / robot_hat 1.1.0, which needs an explicit
# pin list. These are 1-based pins; the repo's newer PIN_LIST won't work with it.
PIN_LIST = [10, 11, 12, 4, 5, 6, 1, 2, 3, 7, 8, 9]


def make_battery_reader():
    """Return a function giving battery volts, or None if unavailable.

    robot_hat 1.1.0's ADC.read_voltage() is buggy (it forgets to call read),
    so do the conversion here: 12-bit reading -> 0..3.3V -> x3 voltage divider.
    """
    try:
        from robot_hat import ADC

        adc = ADC("A4")
        return lambda: adc.read() * 3.3 / 4095 * 3
    except Exception as e:
        print(f"[battery] unavailable: {e!r}")
        return None


def start_camera():
    try:
        from vilib import Vilib

        Vilib.camera_start(vflip=False, hflip=False)
        Vilib.display(local=False, web=True)
        return Vilib
    except Exception as e:
        print(f"[camera] failed to start: {e!r}")
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-camera", action="store_true")
    parser.add_argument("--no-gamepad", action="store_true")
    args = parser.parse_args()

    from picrawler import Picrawler  # imported here so tests can load this file

    crawler = Picrawler(PIN_LIST)
    driver = RobotDriver(crawler)
    driver.start()

    camera = None if args.no_camera else start_camera()
    sounds = SoundPlayer()
    print(f"[sound] {len(sounds.names)} sounds: {', '.join(sounds.names)}")
    gamepad = None
    if not args.no_gamepad:
        gamepad = GamepadReader(driver, sounds=sounds)
        if not gamepad.start():
            gamepad = None

    server = make_server(
        driver,
        port=args.port,
        gamepad=gamepad,
        battery=make_battery_reader(),
        camera=camera is not None,
        sounds=sounds,
    )
    host = socket.gethostname()
    print(f"\nPiCrawler remote ready: http://{host}.local:{args.port}")
    print(f"Gamepad via laptop: ssh -L {args.port}:localhost:{args.port} crawler,")
    print(f"then open http://localhost:{args.port}. Ctrl+C to sit and quit.\n")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        print("\nSitting down...")
        server.server_close()
        if gamepad:
            gamepad.stop()
        sounds.stop()
        driver.stop()
        if camera:
            try:
                camera.camera_close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
