"""Tests for quick.py: everyday commands understood without asking Claude."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import actions  # noqa: E402
import assistant  # noqa: E402
import pc  # noqa: E402
import quick  # noqa: E402


@pytest.fixture(autouse=True)
def fake_pc(monkeypatch):
    apps = {"spotify": "spotify:", "discord": "Discord.lnk", "notepad": "notepad"}
    monkeypatch.setattr(actions, "find_app", lambda n: apps.get(n.lower()))
    monkeypatch.setattr(pc, "top_windows", lambda: [(1, "Discord", "Discord"), (2, "Song - Artist", "Spotify")])
    monkeypatch.setattr(quick.config, "INSTANT_COMMANDS", True, raising=False)


def types(text):
    m = quick.match(text)
    return None if m is None else [{k: v for k, v in a.items()} for a in m[1]]


@pytest.mark.parametrize("text,expected", [
    ("Volume up.", [{"type": "volume", "direction": "up", "steps": 5}]),
    ("Can you turn it down please?", [{"type": "volume", "direction": "down", "steps": 5}]),
    ("Mute", [{"type": "volume", "direction": "mute"}]),
    ("Set the volume to 30%", [{"type": "set_volume", "level": 30}]),
    ("volume fifty", [{"type": "set_volume", "level": 50}]),
    ("Pause the music.", [{"type": "media", "key": "pause"}]),
    ("Skip this song", [{"type": "media", "key": "next"}]),
    ("Previous track", [{"type": "media", "key": "previous"}]),
    ("Lock my computer.", [{"type": "lock_screen"}]),
    ("Take a screenshot", [{"type": "screenshot"}]),
    ("Turn off Wi-Fi", [{"type": "radio", "kind": "wifi", "on": False}]),
    ("Bluetooth on", [{"type": "radio", "kind": "bluetooth", "on": True}]),
    ("Brightness 70", [{"type": "brightness", "level": 70}]),
    ("Turn on dark mode", [{"type": "dark_mode", "on": True}]),
    ("Light mode", [{"type": "dark_mode", "on": False}]),
    ("What song is this?", [{"type": "now_playing"}]),
    ("Cancel my timers", [{"type": "cancel_timers"}]),
    ("Cancel the shutdown", [{"type": "power", "op": "cancel"}]),
    ("Open Spotify", [{"type": "open_app", "name": "spotify"}]),
    ("Switch to Discord", [{"type": "window", "op": "focus", "app": "discord"}]),
    ("Close Spotify.", [{"type": "window", "op": "close", "app": "spotify"}]),
    ("Minimize this", [{"type": "window", "op": "minimize"}]),
    ("Show the desktop", [{"type": "window", "op": "show_desktop"}]),
])
def test_instant(text, expected):
    assert types(text) == expected


@pytest.mark.parametrize("text", [
    "Open Prism Launcher and launch my PVP modpack",  # a job
    "Open my latest download",
    "Open Photoshop",               # not installed: Claude/the helper looks for it
    "Close Steam",                  # not open
    "Play Discover Weekly on Spotify",
    "Set the volume to 300",
    "What's the weather?",
    "Turn the volume up and open Discord",
    "Go to YouTube",
])
def test_left_for_claude(text):
    assert quick.match(text) is None


def test_time_and_date_are_spoken():
    say, todo = quick.match("What time is it?")
    assert say.startswith("It's ") and (" AM" in say or " PM" in say) and todo == []
    assert quick.match("what day is it")[0].startswith("It's ")


def test_can_be_turned_off(monkeypatch):
    monkeypatch.setattr(quick.config, "INSTANT_COMMANDS", False)
    assert quick.match("volume up") is None


def test_handle_skips_claude_for_instant_commands(monkeypatch):
    said, ran = [], []

    class NoBrain:
        history = []

        def think(self, *a, **k):
            raise AssertionError("Claude should not be asked")

        def note_result(self, text):
            pass
    monkeypatch.setattr(assistant, "speak", lambda text, beep=False, wait=False: said.append(text))
    monkeypatch.setattr(assistant.actions, "run", lambda a, *rest: ran.append(a) and None)
    b = NoBrain()
    assistant.handle(b, "Next song")
    assert ran == [{"type": "media", "key": "next"}]
    assert b.history[-1][0] == "Next song"


@pytest.mark.parametrize("text,expected", [
    ("turn the music up", [{"type": "volume", "direction": "up", "steps": 5}]),
    ("turn up the volume", [{"type": "volume", "direction": "up", "steps": 5}]),
    ("music quieter", [{"type": "volume", "direction": "down", "steps": 5}]),
    ("turn it up a lot", [{"type": "volume", "direction": "up", "steps": 15}]),
    ("turn it down a bit", [{"type": "volume", "direction": "down", "steps": 2}]),
    ("turn the volume down by 20 percent", [{"type": "volume", "direction": "down", "steps": 10}]),
    ("skip this song", [{"type": "media", "key": "next"}]),
    ("go back", [{"type": "media", "key": "previous"}]),
    ("restart the song", [{"type": "media", "key": "previous"}]),
    ("stop the music", [{"type": "media", "key": "pause"}]),
    ("resume", [{"type": "media", "key": "play"}]),
])
def test_music_controls(text, expected):
    assert types(text) == expected


@pytest.mark.parametrize("text", ["quit OpenVA", "quit open va", "close yourself", "exit the assistant",
                                  "quit claude"])
def test_quitting_the_assistant_is_not_closing_a_window(text, monkeypatch):
    import pc
    # even with a console window titled "OpenVA" open, this must reach Claude (the quit action)
    monkeypatch.setattr(pc, "top_windows", lambda: [(1, "OpenVA", "WindowsTerminal"), (2, "Claude", "claude")])
    assert quick.match(text) is None


@pytest.mark.parametrize("text,key", [("unpause my music", "play"), ("pause my music", "pause"),
                                      ("skip my song", "next")])
def test_my_music(text, key):
    assert types(text) == [{"type": "media", "key": key}]
