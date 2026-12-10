"""A system tray icon that shows what the assistant is doing.

    grey    loading the speech models
    blue    waiting for the wake word
    red     listening to you
    purple  thinking
    green   speaking

While thinking, a small light circles the edge of the icon. Hover over it to see the state in
words; while it's carrying something out it says what ("Searching Spotify for Sensimilla"). Left-click opens the log (what it heard and said); right-click for a small menu: change
the voice, open notes, open the log, or quit the assistant.
Turn it off with SHOW_STATUS = False in config.py.
"""
import os
import threading
import time

STATES = ("loading", "idle", "listening", "thinking", "speaking")

# state: (colour, tooltip text)
STYLE = {
    "loading":   ((140, 146, 158), "Loading..."),
    "idle":      ((59, 130, 246), "Waiting for the wake word"),
    "listening": ((239, 68, 68), "Listening"),
    "thinking":  ((167, 139, 250), "Thinking"),
    "speaking":  ((52, 211, 153), "Speaking"),
}

HERE = os.path.dirname(os.path.abspath(__file__))

SPINNER_FRAMES = 12      # the light circling the icon while thinking
SPINNER_DELAY = 0.08     # seconds per frame

_state = "loading"
_icon = None
_images = {}
_spinner = []
_lock = threading.Lock()
_changed = threading.Event()
_ready_message = None
_activity = ""  # what it's busy doing, shown instead of "Thinking": "Searching Spotify for ..."


def _lighter(colour, t):
    return tuple(round(c + (255 - c) * t) for c in colour)


def image(state, size=64, spin=None):
    """The tray picture for a state: a softly lit coloured disc with a microphone on it.
    spin (0..1) adds a light circling the edge, for the thinking animation.
    Drawn 4x larger and shrunk, so the edges stay smooth at tray size."""
    from PIL import Image, ImageDraw

    colour, _ = STYLE[state]
    k = 4
    n = size * k
    s = n / 64  # everything below is laid out on a 64 px grid
    # the disc: a top-to-bottom gradient, light at the top
    fill = Image.new("RGBA", (n, n))
    fd = ImageDraw.Draw(fill)
    for y in range(n):
        fd.line((0, y, n, y), fill=_lighter(colour, 0.22 * (1 - y / n)) + (255,))
    mask = Image.new("L", (n, n), 0)
    ImageDraw.Draw(mask).ellipse((2 * s, 2 * s, n - 3 * s, n - 3 * s), fill=255)
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    img.paste(fill, mask=mask)
    d = ImageDraw.Draw(img)
    # a thin brighter rim
    d.ellipse((2 * s, 2 * s, n - 3 * s, n - 3 * s), outline=_lighter(colour, 0.35) + (255,),
              width=round(1.5 * s))
    if spin is not None:  # a short comet with a fading tail, on its own layer so it blends
        comet = Image.new("RGBA", (n, n), (0, 0, 0, 0))
        cd = ImageDraw.Draw(comet)
        start = 360 * spin - 90
        for i in range(10):
            cd.arc((5 * s, 5 * s, n - 6 * s, n - 6 * s), start + i * 9, start + i * 9 + 10,
                   fill=(255, 255, 255, 40 + 215 * i // 9), width=round(5 * s))
        img.alpha_composite(comet)
        d = ImageDraw.Draw(img)
    white = (255, 255, 255, 255)
    d.rounded_rectangle((26 * s, 13 * s, 38 * s, 37 * s), radius=6 * s, fill=white)
    d.arc((19 * s, 22 * s, 45 * s, 44 * s), 0, 180, fill=white, width=round(3 * s))
    d.line((32 * s, 44 * s, 32 * s, 51 * s), fill=white, width=round(3 * s))
    d.line((25 * s, 51 * s, 39 * s, 51 * s), fill=white, width=round(3 * s))
    return img.resize((size, size), Image.LANCZOS)


def describe(state):
    """The state in words; while busy, what it's doing ("Searching Spotify for Sensimilla")."""
    if _activity and state in ("thinking", "speaking"):
        return _activity
    return STYLE[state][1]


def tooltip(state):
    from config import ASSISTANT_NAME
    text = f"{ASSISTANT_NAME}: {describe(state)}"
    return text if len(text) <= 120 else text[:117] + "..."  # Windows cuts tooltips at 127


def set_activity(text):
    """Say what the assistant is busy with, in the tray tooltip ("" when done)."""
    global _activity
    with _lock:
        _activity = (text or "").strip()
        icon, state = _icon, _state
    if icon is not None:
        try:
            icon.title = tooltip(state)
        except Exception:
            pass


def set_state(state):
    global _state
    if state not in STATES:
        raise ValueError(f"unknown state {state!r}")
    global _activity
    with _lock:
        if state == "idle":
            _activity = ""  # the job is over
        if state == _state:
            return
        _state = state
        icon = _icon
    _changed.set()
    if icon is not None:
        try:
            icon.icon = _images.get(state) or image(state)
            icon.title = tooltip(state)
        except Exception:
            pass  # the tray is a nice-to-have; never break the assistant over it
        if state == "idle":
            _show_ready_message(icon)


def notify(message):
    """Pop up a Windows notification from the tray icon (for timers and reminders)."""
    icon = _icon
    if icon is None:
        return
    try:
        from config import ASSISTANT_NAME
        icon.notify(message, ASSISTANT_NAME)
    except Exception:
        pass


def notify_when_ready(message):
    """Pop up a Windows notification from the tray icon the first time the assistant is ready."""
    global _ready_message
    _ready_message = message
    if _state == "idle" and _icon is not None:
        _show_ready_message(_icon)


def _show_ready_message(icon):
    global _ready_message
    message, _ready_message = _ready_message, None
    if message:
        try:
            from config import ASSISTANT_NAME
            icon.notify(message, f"{ASSISTANT_NAME} is ready")
        except Exception:
            pass


def _animate():
    """Circles a light round the icon while thinking; otherwise just waits for a change."""
    frame = 0
    while True:
        if _state != "thinking" or not _spinner or _icon is None:
            _changed.wait(1.0)
            _changed.clear()
            continue
        frame = (frame + 1) % len(_spinner)
        with _lock:  # so a frame can never land after set_state() put the next state's picture up
            if _state == "thinking":
                try:
                    _icon.icon = _spinner[frame]
                except Exception:
                    pass
        time.sleep(SPINNER_DELAY)


def get_state():
    return _state


def _open(name):
    path = os.path.join(HERE, name)
    if not os.path.exists(path):
        open(path, "a").close()
    os.startfile(path)


def _change_voice():
    import voices
    voices.open_picker()


def _on_visible(icon):
    icon.visible = True
    if _state == "idle":
        _show_ready_message(icon)


def start(on_quit=lambda: None):
    """Show the tray icon on its own thread. Never raises: the assistant works without it."""
    def run():
        global _icon
        try:
            import pystray
            for s in STATES:
                _images[s] = image(s)
            _spinner[:] = [image("thinking", spin=i / SPINNER_FRAMES)
                           for i in range(SPINNER_FRAMES)]

            def quit_(icon, _item):
                on_quit()
                icon.stop()

            menu = pystray.Menu(
                pystray.MenuItem(lambda _: describe(_state), None, enabled=False),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Change voice...", _change_voice),
                pystray.MenuItem("Open notes", lambda: _open("notes.txt")),
                pystray.MenuItem("Open log", lambda: _open("assistant.log"), default=True),
                pystray.MenuItem("Quit", quit_),
            )
            _icon = pystray.Icon("openva", _images[_state], tooltip(_state), menu)
            threading.Thread(target=_animate, daemon=True, name="tray-spinner").start()
            _icon.run(setup=_on_visible)
        except Exception as e:  # no tray available, package missing, ...
            print(f"(Tray icon unavailable: {e})")
    threading.Thread(target=run, daemon=True, name="tray-icon").start()
