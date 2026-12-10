"""Instant commands: everyday requests that are understood right here, without asking Claude.

"Volume up", "pause", "next song", "set the volume to 30", "what time is it", "open Spotify",
"switch to Discord", "take a screenshot", "turn Wi-Fi on"... are matched by the patterns below
and done at once, which saves the second or two a round trip to Claude takes. Anything that
doesn't match exactly goes to Claude as usual, so these only ever make things faster.
(Turning Wi-Fi back on also works this way when the internet is off.)

match(text) returns (say, actions) like Brain.think, or None.
INSTANT_COMMANDS = False in config.py sends everything to Claude instead.
"""
import re
from datetime import datetime

import config

_NUM_WORDS = {"zero": 0, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "twenty five": 25,
              "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
              "ninety": 90, "hundred": 100, "a hundred": 100, "one hundred": 100, "max": 100,
              "full": 100, "half": 50}


def _clean(text):
    """'Claude, turn the volume UP please!' -> 'turn the volume up'"""
    t = text.lower().replace("%", " percent").replace("wi-fi", "wifi").replace("wi fi", "wifi")
    t = " ".join("".join(c if c.isalnum() or c in "'" else " " for c in t).split())
    t = re.sub(r"^(?:(?:hey|ok|okay|um|uh|so|and|can you|could you|would you|will you|"
               r"please|just|now)\s+)+", "", t)
    t = re.sub(r"(?:\s+(?:please|for me|now|thanks|thank you))+$", "", t)
    return t.strip()


def _number(s):
    s = s.strip()
    if s.isdigit():
        return int(s)
    return _NUM_WORDS.get(s)


def _time_now():
    now = datetime.now()
    hour = now.hour % 12 or 12
    return f"It's {hour}:{now.minute:02d} {'AM' if now.hour < 12 else 'PM'}."


def _date_now():
    now = datetime.now()
    return f"It's {now:%A}, {now:%B} {now.day}."


_THE = r"(?:the |my |this )?"
_A_LOT = r"(?: (a lot|lots|way more|a bit|a little|a little bit|by (\d{1,2}|[a-z]+)(?: percent)?))?"
_MUSIC = r"(?: (?:the |my |this )?(?:music|song|track|video|spotify|playback))?"

# (pattern, builder(match) -> (say, actions)). The whole cleaned sentence must match.
RULES = [
    (r"(?:turn |crank )?(?:the |my )?(?:music |song |sound |volume |it )?(?:up|louder)" + _A_LOT +
     r"|(?:turn |crank )up (?:the |my )?(?:music|song|sound|volume)" + _A_LOT +
     r"|(?:the )?(?:music |sound |volume )?(?:louder|higher)" + _A_LOT +
     r"|(?:make it )?(?:a bit |a little )?louder|volume higher|(?:the )?volume up" + _A_LOT,
     lambda m: _volume_step("up", m)),
    (r"(?:turn )?(?:the |my )?(?:music |song |sound |volume |it )?(?:down|quieter|softer)" + _A_LOT +
     r"|turn down (?:the |my )?(?:music|song|sound|volume)" + _A_LOT +
     r"|(?:the )?(?:music |sound |volume )?(?:quieter|lower|softer)" + _A_LOT +
     r"|(?:make it )?(?:a bit |a little )?quieter|volume lower|(?:the )?volume down" + _A_LOT,
     lambda m: _volume_step("down", m)),
    (r"(?:un)?mute|(?:un)?mute (?:the )?(?:sound|volume|audio|pc|computer)",
     lambda m: ("", [{"type": "volume", "direction": "mute"}])),
    (r"(?:set |turn |put )?(?:the )?volume (?:to |at )?(\d{1,3}|[a-z ]+?)(?: percent)?",
     lambda m: _volume_to(m.group(1))),
    (r"(?:pause|stop)" + _MUSIC,
     lambda m: ("", [{"type": "media", "key": "pause"}])),
    (r"(?:resume|unpause|continue)" + _MUSIC + r"|play|play music|keep playing|play it again|"
     r"(?:start|put) (?:the )?music (?:again|back on)",
     lambda m: ("", [{"type": "media", "key": "play"}])),
    (r"(?:next|skip)(?: this| the)?" + _MUSIC + r"|play the next (?:song|track)|skip it",
     lambda m: ("", [{"type": "media", "key": "next"}])),
    (r"(?:previous|last|go back(?: a)?)(?: song| track)?|play the (?:previous|last) (?:song|track)|"
     r"(?:restart|replay) (?:the |this )?(?:song|track)|from the (?:start|beginning)",
     lambda m: ("", [{"type": "media", "key": "previous"}])),
    (r"what time is it|what's the time|what is the time|time",
     lambda m: (_time_now(), [])),
    (r"what's the date|what is the date|what's today's date|what day is it|what's today|date",
     lambda m: (_date_now(), [])),
    (r"lock (?:the |my )?(?:computer|pc|screen|laptop)|lock it",
     lambda m: ("", [{"type": "lock_screen"}])),
    (r"(?:take a |take |grab a )?screenshot|screen ?shot",
     lambda m: ("", [{"type": "screenshot"}])),
    (r"show (?:me )?(?:the )?desktop|minimi[sz]e (?:everything|all(?: windows)?)",
     lambda m: ("", [{"type": "window", "op": "show_desktop"}])),
    (r"(?:turn |switch )?(on|off) (?:the )?(wifi|bluetooth)|(?:turn |switch )?(?:the )?(wifi|bluetooth) (on|off)",
     lambda m: _radio(m)),
    (r"(?:set )?(?:the )?(?:screen )?brightness (?:to |at )?(\d{1,3}|[a-z ]+?)(?: percent)?",
     lambda m: _brightness_to(m.group(1))),
    (r"(?:turn on |switch to |enable )?dark (?:mode|theme)(?: on)?",
     lambda m: ("", [{"type": "dark_mode", "on": True}])),
    (r"(?:turn on |switch to |enable )?light (?:mode|theme)(?: on)?|(?:turn off|disable) dark (?:mode|theme)|dark mode off",
     lambda m: ("", [{"type": "dark_mode", "on": False}])),
    (r"what(?:'s| is) (?:this song|playing|this)|what song is (?:this|playing)|who(?:'s| is) this|"
     r"what(?:'s| is) the name of this song",
     lambda m: ("", [{"type": "now_playing"}])),
    (r"(?:cancel|stop|clear) (?:all )?(?:my |the )?(?:timers?|reminders?)",
     lambda m: ("Okay, cancelled.", [{"type": "cancel_timers"}])),
    (r"(?:what|which) (?:timers?|reminders?) (?:do i have|are (?:set|on|running))|"
     r"how (?:much time is|long is) left(?: on (?:the |my )?timer)?|(?:list|check) (?:my )?timers?",
     lambda m: ("", [{"type": "list_timers"}])),
    (r"cancel (?:the )?(?:shutdown|restart)|don't shut down|stop the shutdown",
     lambda m: ("", [{"type": "power", "op": "cancel"}])),
    (r"(?:open|launch|start|run) (.{2,40})", lambda m: _open(m.group(1))),
    (r"(?:switch to|bring up|focus(?: on)?) (.{2,40})", lambda m: _window("focus", m.group(1))),
    # "quit OpenVA" / "close yourself" mean the assistant itself: that goes to Claude (quit)
    (r"(?:close|quit|exit) (?!(?:yourself|open ?va|the assistant|assistant|claude|the voice assistant)$)(.{2,40})",
     lambda m: _window("close", m.group(1))),
    (r"minimi[sz]e (.{2,40})", lambda m: _window("minimize", m.group(1))),
    (r"maximi[sz]e (.{2,40})", lambda m: _window("maximize", m.group(1))),
]
_COMPILED = [(re.compile(r"(?:" + p + r")$"), f) for p, f in RULES]


def _volume_step(direction, m):
    """5 steps (about 10%) by default; "a lot" 15, "a bit" 2, "by 20 percent" 10."""
    amount = next((g for g in m.groups() if g), "") if m.groups() else ""
    steps = 5
    if amount in ("a lot", "lots", "way more"):
        steps = 15
    elif amount.startswith("a "):
        steps = 2
    elif amount.startswith("by "):
        n = _number(amount[3:].replace(" percent", ""))
        if n is not None:
            steps = max(1, min(50, round(n / 2)))  # each step is about 2%
    return "", [{"type": "volume", "direction": direction, "steps": steps}]


def _volume_to(s):
    n = _number(s)
    if n is None or not 0 <= n <= 100:
        return None
    return "", [{"type": "set_volume", "level": n}]


def _brightness_to(s):
    n = _number(s)
    if n is None or not 0 <= n <= 100:
        return None
    return "", [{"type": "brightness", "level": n}]


def _radio(m):
    on = (m.group(1) or m.group(4)) == "on"
    kind = m.group(2) or m.group(3)
    return "", [{"type": "radio", "kind": kind, "on": on}]


# Words that mean the request is more than "open this one thing": let Claude handle it.
_COMPLEX = re.compile(r"\b(and|then|with|my|on|in|to|for|from|that|which|latest|last|new|"
                      r"file|folder|tab|website|page|game|modpack|profile|instance)\b")


def _open(name):
    name = re.sub(r"^(?:the |up )", "", name).strip()
    if _COMPLEX.search(name) or len(name.split()) > 4:
        return None
    import actions
    if name in ("this", "it", "that"):
        return None
    target = actions.find_app(name)
    if not target:
        return None  # not in the Start menu: Claude (and the helper) can look harder
    return "", [{"type": "open_app", "name": name}]


def _window(op, name):
    name = re.sub(r"^(?:the |my )", "", name).strip()
    if name in ("this", "it", "this window", "that", "the window", "window"):
        return "", [{"type": "window", "op": op}]
    if _COMPLEX.search(name) or len(name.split()) > 3:
        return None
    import pc
    try:
        if not pc.match_windows(name, pc.top_windows()):
            return None  # not open: Claude can work out what was meant
    except (AttributeError, OSError):
        return None
    return "", [{"type": "window", "op": op, "app": name}]


def match(text):
    """(say, actions) for an instant command, or None to ask Claude."""
    if not getattr(config, "INSTANT_COMMANDS", True):
        return None
    t = _clean(text)
    if not t or len(t) > 80:
        return None
    for pattern, build in _COMPILED:
        m = pattern.match(t)
        if m:
            return build(m)
    return None
