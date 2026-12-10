"""Tests for the tray icon's state handling and pictures (no screen needed)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import status  # noqa: E402


class FakeIcon:
    icon = None
    title = ""

    def __init__(self):
        self.notes = []

    def notify(self, message, title):
        self.notes.append((title, message))


def near(pixel, colour, tolerance=14):
    return all(abs(a - b) <= tolerance for a, b in zip(pixel[:3], colour))


def test_set_state_rejects_unknown():
    with pytest.raises(ValueError):
        status.set_state("dancing")


def test_set_state_updates_tray_icon(monkeypatch):
    fake = FakeIcon()
    monkeypatch.setattr(status, "_icon", fake)
    status.set_state("idle")
    status.set_state("listening")
    assert status.get_state() == "listening"
    assert fake.title.endswith("Listening")
    assert near(fake.icon.getpixel((32, 57)), status.STYLE["listening"][0])
    status.set_state("idle")


def test_broken_tray_never_breaks_the_assistant(monkeypatch):
    class Broken:
        def __setattr__(self, *_):
            raise OSError("tray went away")
    monkeypatch.setattr(status, "_icon", Broken())
    status.set_state("thinking")
    status.set_state("idle")


def test_every_state_has_a_distinct_icon():
    colours = set()
    for s in status.STATES:
        img = status.image(s)
        assert img.size == (64, 64)
        assert img.getpixel((0, 0))[3] == 0          # transparent corners
        assert img.getpixel((32, 20))[:3] == (255, 255, 255)  # microphone in the middle
        assert near(img.getpixel((32, 57)), status.STYLE[s][0])
        colours.add(img.getpixel((32, 57))[:3])
        assert status.tooltip(s)
    assert len(colours) == len(status.STATES)


def test_thinking_spinner_frames_differ():
    frames = [status.image("thinking", spin=i / 4).tobytes() for i in range(4)]
    assert len(set(frames)) == 4
    plain, spun = status.image("thinking"), status.image("thinking", spin=0)
    rim = [(x, y) for x in range(32, 64) for y in range(0, 32)  # top right, where the comet starts
           if 24 <= ((x - 32) ** 2 + (y - 32) ** 2) ** 0.5 <= 29]
    assert max(sum(spun.getpixel(p)[:3]) for p in rim) > max(sum(plain.getpixel(p)[:3]) for p in rim) + 60


def test_ready_message_shows_once_when_idle(monkeypatch):
    fake = FakeIcon()
    monkeypatch.setattr(status, "_icon", fake)
    status.set_state("thinking")
    status.notify_when_ready("Say Claude")
    assert fake.notes == []           # not ready yet
    status.set_state("idle")
    status.set_state("thinking")
    status.set_state("idle")
    assert len(fake.notes) == 1 and fake.notes[0][1] == "Say Claude"
