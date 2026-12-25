import sys

import pytest

from gamepad import HAT_SOUNDS, button_command
from sounds import SoundPlayer


@pytest.fixture
def sound_dir(tmp_path):
    for name in ("happy", "bell"):
        (tmp_path / f"{name}.wav").write_bytes(b"RIFF")
    (tmp_path / "empty.wav").write_bytes(b"")  # like SunFounder's 0-byte files
    return tmp_path


def test_lists_wav_files_by_name_skipping_empty_ones(sound_dir):
    assert SoundPlayer(sound_dir).names == ["bell", "happy"]


def test_unknown_sound_is_rejected(sound_dir):
    with pytest.raises(ValueError):
        SoundPlayer(sound_dir).play("airhorn")


def test_new_sound_cuts_off_the_old_one(sound_dir):
    # Stand-in for aplay: a process that would run for 30s.
    sleeper = (sys.executable, "-c", "import time; time.sleep(30)")
    player = SoundPlayer(sound_dir, command=sleeper)
    player.play("happy")
    first = player.current
    player.play("bell")
    assert first.wait(timeout=5) is not None  # it was terminated
    player.stop()
    assert player.current.wait(timeout=5) is not None


def test_missing_player_program_does_not_crash(sound_dir, capsys):
    SoundPlayer(sound_dir, command=("no-such-player-xyz",)).play("happy")
    assert "can't play" in capsys.readouterr().out


def test_real_sound_folder_has_the_mapped_sounds():
    names = set(SoundPlayer().names)
    assert {"happy2", "depress", "talk1", "bell", "battle", "warning"} <= names


# --- controller mapping ---


@pytest.mark.parametrize(
    "names, expected",
    [
        (["BTN_NORTH", "BTN_X"], ("action", "wave")),
        (["BTN_START"], ("action", "stop")),
        (["BTN_TL2"], ("sound", "battle")),
        (["BTN_DPAD_UP"], ("sound", "happy2")),
        (["BTN_THUMBL"], None),
    ],
)
def test_button_command(names, expected):
    assert button_command(names) == expected


def test_dpad_hat_directions():
    assert HAT_SOUNDS[("ABS_HAT0Y", -1)] == "happy2"
    assert HAT_SOUNDS[("ABS_HAT0X", 1)] == "bell"
