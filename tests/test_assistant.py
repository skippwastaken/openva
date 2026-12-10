"""Tests for handling one request in assistant.py, with Claude, speech and actions faked."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import assistant  # noqa: E402


class FakeBrain:
    def __init__(self, say, todo, early=True):
        self.say, self.todo, self.early, self.history = say, todo, early, []

    def think(self, user_text, on_say=None):
        if self.early and on_say:
            on_say(self.say)
        return self.say, self.todo

    def note_result(self, text):
        self.noted = text


def _handle(monkeypatch, brain, results=()):
    said = []
    monkeypatch.setattr(assistant, "speak", lambda text, beep=False, wait=False:
                        said.append((text, wait)))
    results = list(results)
    monkeypatch.setattr(assistant.actions, "run", lambda a, *rest: results.pop(0) if results else None)
    assistant.handle(brain, "hello")
    return said


def test_reply_is_spoken_once_as_soon_as_it_is_ready(monkeypatch):
    said = _handle(monkeypatch, FakeBrain("Opening Spotify.", [{"type": "open_app"}]))
    assert said == [("Opening Spotify.", False), ("", True)]


def test_reply_without_early_speech_is_still_spoken(monkeypatch):
    said = _handle(monkeypatch, FakeBrain("It's 5 o'clock.", [], early=False))
    assert said == [("It's 5 o'clock.", False), ("", True)]


def test_job_starts_without_waiting_for_on_it(monkeypatch):
    brain = FakeBrain("On it.", [{"type": "do_task"}], early=False)
    said = _handle(monkeypatch, brain, ["Prism Launcher is open."])
    assert said == [("On it.", False), ("Prism Launcher is open.", False), ("", True)]
    assert brain.noted == "Prism Launcher is open."


def test_singing_along_never_quits(monkeypatch):
    stopped = []
    monkeypatch.setattr(assistant, "stop", lambda: stopped.append(True))
    ran = []
    monkeypatch.setattr(assistant, "speak", lambda *a, **k: None)
    monkeypatch.setattr(assistant.actions, "run", lambda a, *rest: ran.append(a["type"]))
    text = "I'm not wrong, stop listening to me. I'm just singing along to this song."
    more = assistant.handle(FakeBrain("", [{"type": "quit"}]), text)
    assert ran == ["stop_listening"] and more is False and not stopped
    ran.clear()
    assistant.handle(FakeBrain("Bye!", [{"type": "quit"}]), "quit OpenVA")
    assert ran == ["quit"]


def test_asked_to_quit():
    for yes in ("quit OpenVA", "shut yourself down", "close the assistant", "exit claude",
                "turn off the voice assistant", "shut openva down"):
        assert assistant.asked_to_quit(yes), yes
    for no in ("stop listening to me", "I'm just singing along to this song",
               "close Spotify", "quit Minecraft", "shut down the PC in an hour"):
        assert not assistant.asked_to_quit(no), no


def test_no_follow_up_with_music(monkeypatch):
    import pc
    monkeypatch.setattr(pc, "top_windows", lambda: [(1, "Notepad", "notepad")])
    assert assistant.wants_follow_up([{"type": "weather"}])
    assert not assistant.wants_follow_up([{"type": "play_music"}])
    assert not assistant.wants_follow_up([{"type": "stop_listening"}])
    monkeypatch.setattr(pc, "top_windows", lambda: [(1, "Car Seat Headrest - Young Man", "Spotify")])
    assert not assistant.wants_follow_up([{"type": "weather"}])
