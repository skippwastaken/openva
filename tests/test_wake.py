"""Tests for the "Claude" wake word (spotted by transcribing bursts of speech)."""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config  # noqa: E402
import listen  # noqa: E402


def test_find_wake_word():
    assert listen.find_wake_word("Claude.") == ""
    assert listen.find_wake_word("Hey Claude, open Spotify.") == "open Spotify"
    assert listen.find_wake_word("Clawed, what time is it?") == "what time is it"
    assert listen.find_wake_word("I like jazz.") is None
    assert listen.find_wake_word("Claudette was there") is None  # whole words only


def test_claude_uses_whisper_and_jarvis_does_not(monkeypatch):
    assert listen.uses_whisper_wake()
    monkeypatch.setattr(config, "WAKE_WORD", "hey_jarvis")
    assert not listen.uses_whisper_wake()


class FakeWhisper:
    """Returns the next scripted transcript each time Whisper is asked."""
    def __init__(self, texts):
        self.texts, self.calls = list(texts), 0

    def transcribe(self, audio, **_):
        self.calls += 1
        Seg = type("Seg", (), {})
        seg = Seg()
        seg.text = self.texts.pop(0)
        return [seg], None


def audio(*parts):
    """Build 80 ms chunks: ("talk", seconds) is loud noise, ("quiet", seconds) is near silence."""
    rng = np.random.default_rng(0)
    chunks = []
    for kind, secs in parts:
        for _ in range(int(secs / 0.08)):
            amp = 4000 if kind == "talk" else 30
            chunks.append((rng.standard_normal(listen.CHUNK) * amp).astype(np.int16))
    it = iter(chunks)
    return lambda: next(it, None)


def test_wakes_on_second_burst_and_keeps_the_command():
    whisper = FakeWhisper(["So anyway, the game was good.", "Claude, set a timer for 5 minutes."])
    ears = listen.Ears(whisper=whisper)
    read = audio(("quiet", 1), ("talk", 1.5), ("quiet", 1), ("talk", 2), ("quiet", 1))
    assert ears.wait_for_wake(read) is True
    assert ears.command == "set a timer for 5 minutes"
    assert whisper.calls == 2


def test_silence_never_runs_whisper():
    whisper = FakeWhisper([])
    ears = listen.Ears(whisper=whisper)
    assert ears.wait_for_wake(audio(("quiet", 5))) is False  # audio ran out
    assert whisper.calls == 0


def test_wake_word_alone_leaves_no_command():
    ears = listen.Ears(whisper=FakeWhisper(["Claude?"]))
    assert ears.wait_for_wake(audio(("quiet", 1), ("talk", 0.6), ("quiet", 1)))
    assert ears.command == ""
