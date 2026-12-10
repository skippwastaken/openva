"""Tests for brain.py: the pre-started Claude Code copy and speaking before the reply ends.
Claude Code itself is faked by tests/fake_claude.py."""
import json
import os
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import brain  # noqa: E402
import timing  # noqa: E402

FAKE = [sys.executable, os.path.join(HERE, "fake_claude.py")]


@pytest.fixture
def make_brain(monkeypatch, tmp_path):
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    made = []

    def make(reply=None, mode=""):
        if reply is not None:
            monkeypatch.setenv("FAKE_CLAUDE_REPLY", reply)
        monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
        b = brain.ClaudeCodeBrain(exe=FAKE)
        made.append(b)
        return b, log
    yield make
    for b in made:
        b.close()


def _calls(log):
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def test_say_watcher_fires_once_the_say_text_is_complete():
    got = []
    w = brain.SayWatcher(got.append)
    for piece in ['{"sa', 'y": "Opening Spo', 'tify, \\"now\\"', '.", "acti', 'ons": []}']:
        w.feed(piece)
        if piece.startswith('{"sa') or piece.startswith('y"'):
            assert got == []
    assert got == ['Opening Spotify, "now".']
    assert w.text == '{"say": "Opening Spotify, \\"now\\".", "actions": []}'


def test_say_watcher_ignores_replies_without_json():
    got = []
    w = brain.SayWatcher(got.append)
    w.feed("Sure, here you go")
    assert got == []


def test_answers_with_a_started_ahead_copy(make_brain):
    reply = '{"say": "Opening Spotify.", "actions": [{"type": "open_app", "name": "spotify"}]}'
    b, log = make_brain(reply)
    assert b._next is not None and b._next.poll() is None  # started and waiting before asked
    early = []
    text = b.ask("open spotify", [("hi", "hello")], on_say=early.append)
    assert text == reply
    assert early == ["Opening Spotify."]
    (call,) = _calls(log)
    assert "User says: open spotify" in call["question"]
    assert "User: hi" in call["question"]
    argv = call["argv"]
    assert argv[argv.index("--input-format") + 1] == "stream-json"
    assert argv[argv.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in argv


def test_next_copy_is_started_after_each_answer(make_brain):
    b, log = make_brain()
    b.ask("one", [])
    deadline = time.time() + 5
    while (b._next is None or b._next.poll() is not None) and time.time() < deadline:
        time.sleep(0.05)
    assert b._next is not None and b._next.poll() is None
    b.ask("two", [])
    assert [c["question"].splitlines()[-1] for c in _calls(log)] == ["User says: one",
                                                                     "User says: two"]


def test_a_dead_waiting_copy_is_replaced(make_brain):
    b, _ = make_brain()
    b._next.kill()
    b._next.wait()
    assert brain.parse_reply(b.ask("hello", [])) == ("Hi there.", [])


def test_errors_are_reported(make_brain):
    b, _ = make_brain(mode="error")
    with pytest.raises(RuntimeError, match="Not logged in"):
        b.ask("hello", [])
    b, _ = make_brain(mode="crash")
    with pytest.raises(RuntimeError, match="Something broke"):
        b.ask("hello", [])


def test_brain_passes_on_say_and_keeps_history():
    class Backend:
        def ask(self, user_text, history, on_say=None):
            on_say("Hello!")
            return '{"say": "Hello!", "actions": []}'
    b = brain.Brain.__new__(brain.Brain)
    b.backend, b.history = Backend(), []
    early = []
    assert b.think("hi", on_say=early.append) == ("Hello!", [])
    assert early == ["Hello!"] and b.history == [("hi", "Hello!")]


def test_timing_line(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(timing.time, "monotonic", lambda: now[0])
    timing.start(99.5)
    now[0] = 100.4
    timing.mark("transcribed")
    now[0] = 101.9
    timing.mark("first words")
    timing.mark("first words")  # only the first counts
    now[0] = 103.5
    assert timing.report() == "(timing: transcribed 0.9s, first words 2.4s, done 4.0s)"
    assert timing.report() is None


def test_markup_reply_is_never_spoken(monkeypatch):
    class Backend:
        def ask(self, user_text, history, on_say=None):
            return "<invoke_json_placeholder>\n</invoke_json_placeholder>"
    b = brain.Brain.__new__(brain.Brain)
    b.backend, b.history = Backend(), []
    request = "text the girls group chat on Discord"
    monkeypatch.setattr(brain.config, "ALLOW_PC_CONTROL", True)
    say, todo = b.think(request)
    assert "<" not in say and todo == [{"type": "do_task", "task": request}]
    monkeypatch.setattr(brain.config, "ALLOW_PC_CONTROL", False)
    say, todo = b.think(request)
    assert say.startswith("Sorry") and todo == []
    assert brain.parse_reply("Sure! <b>Done</b>") == ("Sure! Done", [])
    assert brain.parse_reply('{"say": "Hi", "actions": ["junk", {"type": "media"}]}') == \
        ("Hi", [{"type": "media"}])
