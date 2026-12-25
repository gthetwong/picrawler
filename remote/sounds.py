"""Sound effects through the Robot HAT speaker.

Plays the .wav files in examples/sounds with `aplay`, which goes through the
Pi's ALSA software mixer (set up by SunFounder's i2samp script). Sounds don't
touch the servos, so they bypass the driver entirely. A new sound cuts off
the one playing, so mashing a button can't stack up a queue of noise.
"""

import subprocess
import threading
from pathlib import Path

SOUND_DIR = Path(__file__).resolve().parent.parent / "examples" / "sounds"


class SoundPlayer:
    def __init__(self, sound_dir=SOUND_DIR, command=("aplay", "-q")):
        # Skip empty files: a few in SunFounder's repo (happy, error, talk2) are 0 bytes.
        self.files = {
            p.stem: p
            for p in sorted(Path(sound_dir).glob("*.wav"))
            if p.stat().st_size > 0
        }
        self.command = list(command)
        self.current = None
        self.lock = threading.Lock()

    @property
    def names(self):
        return list(self.files)

    def play(self, name):
        """Start playing a sound by name. Raises ValueError for unknown names."""
        if name not in self.files:
            raise ValueError(f"unknown sound {name!r}")
        with self.lock:
            if self.current and self.current.poll() is None:
                self.current.terminate()
            try:
                self.current = subprocess.Popen(
                    [*self.command, str(self.files[name])],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError as e:  # aplay missing (e.g. on a Mac)
                print(f"[sound] can't play {name!r}: {e!r}")
                self.current = None

    def stop(self):
        with self.lock:
            if self.current and self.current.poll() is None:
                self.current.terminate()
