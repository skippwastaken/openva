"""Things to remember between conversations, and timers/reminders that survive a restart.

memory.json   facts the user asked to remember ("my sister's birthday is May 3rd"); they are
              sent to Claude with every request, so it can use them in answers.
reminders.json  timers and reminders still to come. If the assistant (or the PC) was off when
              one was due, it is mentioned as soon as the assistant starts again.
Both files live next to this one and are never committed.
"""
import json
import os
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
MEMORY_FILE = os.path.join(HERE, "memory.json")
REMINDERS_FILE = os.path.join(HERE, "reminders.json")
MAX_FACTS = 50

_lock = threading.Lock()


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


# ---------------------------------------------------------------- facts
def facts():
    return list(_load(MEMORY_FILE, []))


def _words(text):
    return set("".join(c if c.isalnum() else " " for c in text.lower()).split()) - \
        {"the", "a", "my", "is", "that", "i", "to", "of", "about", "and", "me"}


def remember(action, speak=None):
    """{"type": "remember", "fact": "Alex's sister's birthday is May 3rd"}"""
    fact = (action.get("fact") or "").strip()
    if not fact:
        return None
    with _lock:
        items = [f for f in facts() if f.lower() != fact.lower()]
        items.append(fact)
        _save(MEMORY_FILE, items[-MAX_FACTS:])
    return None


def forget(action, speak=None):
    """{"type": "forget", "fact": "sister's birthday"} or {"type": "forget", "all": true}"""
    with _lock:
        items = facts()
        if action.get("all"):
            keep = []
        else:
            words = _words(action.get("fact") or "")
            if not words:
                return "What should I forget?"
            # forget the facts sharing the most words with what was said
            scored = [(len(words & _words(f)), f) for f in items]
            best = max((s for s, _ in scored), default=0)
            if best == 0:
                return "I don't have anything like that saved."
            keep = [f for s, f in scored if s < best]
        _save(MEMORY_FILE, keep)
    return None


def list_memory(action=None, speak=None):
    items = facts()
    if not items:
        return "I haven't been asked to remember anything yet."
    return "Here's what I remember: " + ". ".join(items[-8:]) + "."


def prompt_lines():
    items = facts()
    if not items:
        return []
    return ["Things the user asked you to remember:"] + [f"- {f}" for f in items]


# ---------------------------------------------------------------- reminders
class Reminders:
    """Timers that are saved to disk, so they are still there after a restart."""

    def __init__(self, path=REMINDERS_FILE, clock=time.time):
        self.path, self.clock = path, clock
        self.timers = {}  # id -> threading.Timer
        self.items = []   # {"id", "due", "label", "kind"}

    def start(self, announce):
        """Load saved reminders, schedule them, and return the ones missed while off."""
        self.announce = announce
        now = self.clock()
        saved = _load(self.path, [])
        missed = [r for r in saved if r["due"] <= now]
        self.items = [r for r in saved if r["due"] > now]
        for r in self.items:
            self._schedule(r)
        if missed:
            self._write()
        return missed

    def _schedule(self, r):
        t = threading.Timer(max(0.0, r["due"] - self.clock()), self._fire, (r["id"],))
        t.daemon = True
        t.start()
        self.timers[r["id"]] = t

    def _fire(self, rid):
        with _lock:
            r = next((x for x in self.items if x["id"] == rid), None)
            self.items = [x for x in self.items if x["id"] != rid]
            self.timers.pop(rid, None)
            self._write()
        if r:
            self.announce(r)

    def _write(self):
        _save(self.path, self.items)

    def add(self, seconds, label, kind="timer"):
        r = {"id": f"{self.clock():.6f}", "due": self.clock() + float(seconds),
             "label": label, "kind": kind}
        with _lock:
            self.items.append(r)
            self._write()
        self._schedule(r)
        return r

    def cancel(self, label=None):
        """Cancel all, or those whose label matches. Returns how many were cancelled."""
        with _lock:
            if label:
                words = _words(label)
                gone = [r for r in self.items if words & _words(r["label"])]
            else:
                gone = list(self.items)
            for r in gone:
                t = self.timers.pop(r["id"], None)
                if t:
                    t.cancel()
            self.items = [r for r in self.items if r not in gone]
            self._write()
        return len(gone)

    def describe(self):
        if not self.items:
            return "You don't have any timers or reminders."
        parts = []
        for r in sorted(self.items, key=lambda r: r["due"]):
            parts.append(f"{r['label']} in {describe_wait(r['due'] - self.clock())}")
        return "You have " + ", ".join(parts) + "."


def describe_wait(seconds):
    seconds = max(0, int(round(seconds)))
    if seconds < 60:
        return f"{seconds} second{'s' * (seconds != 1)}"
    minutes = (seconds + 30) // 60
    if minutes < 60:
        return f"{minutes} minute{'s' * (minutes != 1)}"
    hours, minutes = divmod(minutes, 60)
    out = f"{hours} hour{'s' * (hours != 1)}"
    return out + (f" and {minutes} minute{'s' * (minutes != 1)}" if minutes else "")


def reminder_message(r, missed=False):
    label = r.get("label") or "timer"
    if r.get("kind") == "reminder":
        return f"{'While I was off, you had a reminder' if missed else 'Reminder'}: {label}."
    return f"Your {label} {'went off while I was off' if missed else 'is done'}."


HANDLERS = {"remember": remember, "forget": forget, "list_memory": list_memory}
