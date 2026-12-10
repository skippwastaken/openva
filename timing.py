"""Measures how long each request takes, counted from the moment you stopped talking,
and prints one line per request to the window or assistant.log, e.g.

    (timing: transcribed 0.9s, reply ready 2.1s, first words 2.2s, answered 2.4s, done 3.8s)

Set SHOW_TIMING = False in config.py to leave it out.
"""
import time

import config

_t0 = None
_marks = []
waiting_for_speech = False


def start(at=None):
    """A request begins. `at` is when the user stopped talking (time.monotonic()), if known."""
    global _t0, _marks, waiting_for_speech
    _t0 = time.monotonic() if at is None else at
    _marks = []
    waiting_for_speech = True


def mark(label, at=None):
    """Note that `label` happened now (or at `at`). Only the first of each label counts."""
    global waiting_for_speech
    if _t0 is None or any(name == label for name, _ in _marks):
        return
    if label == "first words":
        waiting_for_speech = False
    _marks.append((label, (time.monotonic() if at is None else at) - _t0))


def report():
    global _t0, waiting_for_speech
    if _t0 is None:
        return None
    mark("done")
    line = "(timing: " + ", ".join(f"{name} {secs:.1f}s" for name, secs in _marks) + ")"
    _t0, waiting_for_speech = None, False
    if getattr(config, "SHOW_TIMING", True):
        print(line)
    return line
