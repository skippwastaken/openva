"""The things the assistant can do on Windows."""
import ctypes
import glob
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.parse
import webbrowser
from datetime import datetime

import agent
import config
import devlink
import memory
import music
import pc
import web

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

NOTES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "notes.txt")

# Common names that Windows knows by a different command
APP_ALIASES = {
    "calculator": "calc", "notepad": "notepad", "paint": "mspaint",
    "file explorer": "explorer", "explorer": "explorer", "files": "explorer",
    "task manager": "taskmgr", "settings": "ms-settings:", "command prompt": "cmd",
    "terminal": "wt", "edge": "msedge", "chrome": "chrome", "spotify": "spotify:",
}

# Windows virtual-key codes
VK = {"vol_up": 0xAF, "vol_down": 0xAE, "mute": 0xAD,
      "play_pause": 0xB3, "next": 0xB0, "previous": 0xB1}

reminders = memory.Reminders()
HANDLERS = {**pc.HANDLERS, **web.HANDLERS, **memory.HANDLERS, **music.HANDLERS}


def start_reminders(speak, notify=None):
    """Load saved timers/reminders at startup; mention any that went off while we were off."""
    def announce(r, missed=False):
        text = memory.reminder_message(r, missed)
        if notify:
            notify(text)
        speak(text, beep=not missed)
    reminders.started = True
    for r in reminders.start(announce):
        announce(r, missed=True)


def _spotify_state():
    """"playing", "paused", or None when Spotify isn't open or something else may be playing."""
    try:
        windows = pc.top_windows()
    except Exception:
        return None
    if any(" - YouTube" in title for _, title, _ in windows):
        return None  # a video could be what's playing: just toggle
    for _, title, proc in windows:
        if proc.lower() == "spotify":
            return "playing" if " - " in title else "paused"
    return None


def _press(vk, times=1):
    user32 = ctypes.windll.user32
    for _ in range(times):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)  # key up


def _normalize(text):
    """'Prism Launcher' -> 'prism launcher'; drops punctuation so 'Minecraft: Java' matches too."""
    return " ".join("".join(c if c.isalnum() else " " for c in text.lower()).split())


def _best_match(name, entries):
    """entries: (title, target). Exact title first, then titles containing every spoken word
    (shortest wins, so "minecraft" picks "Minecraft Launcher" over "Minecraft Education Edition")."""
    name = _normalize(name)
    words = name.split()
    if not words:
        return None
    partial = []
    for title, target in entries:
        t = _normalize(title)
        if "uninstall" in t.split() and "uninstall" not in words:
            continue
        if t == name:
            return target
        if name in t or all(w in t.split() for w in words):
            partial.append((len(t), title, target))
    return min(partial)[2] if partial else None


def _shortcuts():
    """Start Menu and desktop shortcuts, including Steam/Epic game links (.url)."""
    roots = [os.path.join(os.environ.get(v, ""), r"Microsoft\Windows\Start Menu\Programs")
             for v in ("ProgramData", "APPDATA")]
    roots += [os.path.join(os.environ.get(v, ""), "Desktop") for v in ("USERPROFILE", "PUBLIC")]
    for root in roots:
        for ext in ("lnk", "url"):
            for path in glob.glob(os.path.join(root, "**", "*." + ext), recursive=True):
                yield os.path.splitext(os.path.basename(path))[0], path


_start_apps = None
_start_apps_lock = threading.Lock()


def _installed_apps():
    """Every app in the Start menu as Windows lists it (Get-StartApps), including Store apps
    such as the Minecraft Launcher that have no .lnk file. Cached after the first call."""
    global _start_apps
    with _start_apps_lock:  # warm_up() may be asking already: wait for its answer
        if _start_apps is None:
            apps = []
            try:
                r = subprocess.run(
                    ["powershell", "-NoProfile", "-Command",
                     "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
                    capture_output=True, text=True, encoding="utf-8", timeout=20,
                    creationflags=_NO_WINDOW)
                data = json.loads(r.stdout or "[]")
                for app in data if isinstance(data, list) else [data]:
                    apps.append((app["Name"], "shell:AppsFolder\\" + app["AppID"]))
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                pass
            _start_apps = apps
    return _start_apps


def warm_up():
    """Ask Windows for its app list in the background at startup, so the first "open ..."
    doesn't wait a second or two for PowerShell."""
    threading.Thread(target=_installed_apps, daemon=True).start()


def find_app(name):
    """What to launch for a spoken app name, or None if it isn't installed."""
    name = name.strip()
    target = _best_match(name, _shortcuts()) or _best_match(name, _installed_apps())
    if target:
        return target
    alias = APP_ALIASES.get(name.lower(), name)
    if alias.endswith(":") or shutil.which(alias) or os.path.exists(alias):
        return alias
    return None


def launch(target, args=()):
    """Start a program, shortcut or URI without tying it to our console window.
    (Started directly, apps such as Prism Launcher attach to the assistant's console and
    print their own log lines into it, like "QLocalSocket::setServerName() called...".)"""
    subprocess.Popen(["cmd", "/c", "start", "", target, *args], creationflags=_NO_WINDOW,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _place_when_open(name, before, seconds=12):
    """While the user is busy on another monitor (a game, say), show a newly opened app on
    the work monitor (config.WORK_MONITOR) without taking the focus from them."""
    import desktop
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(0.4)
        new = [w for w in pc.match_windows(name, pc.top_windows()) if w[0] not in before]
        if new:
            desktop.place(new[0][0])
            return


def open_app(name, target=None):
    target = target or find_app(name)
    if not target:
        return f"I couldn't find {name.strip()}."
    before = None
    if os.name == "nt" and getattr(config, "WORK_MONITOR", "left") not in ("off", "", None):
        try:
            import desktop
            if desktop.user_busy():
                before = {w[0] for w in pc.top_windows()}
        except Exception:
            before = None
    try:
        launch(target)
    except OSError:
        return f"I couldn't open {name.strip()}."
    if before is not None:
        threading.Thread(target=_place_when_open, args=(name, before), daemon=True).start()
    return None


def _short(text, n=70):
    text = " ".join(str(text or "").split()).rstrip(".")
    return text if len(text) <= n else text[:n - 3].rstrip() + "..."


def activity(action):
    """What the tray tooltip says while an action runs ("Searching Spotify for Sensimilla"),
    or "" for instant ones that aren't worth showing."""
    kind, a = action.get("type"), action
    if kind == "play_music":
        what = a.get("track") or a.get("artist") or a.get("heard") or "music"
        if a.get("track") and a.get("artist"):
            what = f"{a['track']} by {a['artist']}"
        return "Searching Spotify for " + _short(what, 60)
    texts = {
        "do_task": lambda: "Working on: " + _short(a.get("task"), 80),
        "open_app": lambda: "Opening " + _short(a.get("name")),
        "look_up": lambda: "Looking up: " + _short(a.get("question"), 80),
        "play_youtube": lambda: "Finding on YouTube: " + _short(a.get("query")),
        "weather": lambda: "Checking the weather" + (f" in {a['place']}" if a.get("place") else ""),
        "find_file": lambda: "Looking for " + _short(a.get("query")),
        "dev_request": lambda: "Sending your request to the OpenVA project",
        "screenshot": lambda: "Taking a screenshot",
        "system_info": lambda: "Checking the PC",
        "open_url": lambda: "Opening " + _short(a.get("url")),
        "web_search": lambda: "Searching the web for " + _short(a.get("query")),
        "now_playing": lambda: "Checking what's playing",
    }
    try:
        return texts[kind]() if kind in texts else ""
    except Exception:
        return ""


def run(action, speak, stop, history=()):
    """Carry out one action. Returns a message to speak (a problem, or a job's result).
    While it runs, the tray tooltip says what it's doing."""
    import status
    doing = activity(action)
    if doing:
        status.set_activity(doing)
    try:
        return _run(action, speak, stop, history)
    finally:
        if doing:
            status.set_activity("")


def _run(action, speak, stop, history=()):
    kind = action.get("type")
    if kind == "open_app":
        name = action.get("name", "").strip()
        target = find_app(name)
        if target is None and config.ALLOW_PC_CONTROL:
            speak("Let me look for it.")  # not in the Start menu: have the agent search the PC
            return agent.run_task(f"Open {name}.", history)
        return open_app(name, target)
    if kind == "do_task":
        return agent.run_task(action.get("task", ""), history)
    if kind == "dev_request":
        return devlink.send(action.get("request", ""))
    if kind in HANDLERS:
        try:
            return HANDLERS[kind](action, speak)
        except Exception as e:  # a Windows call failed: say so instead of going quiet
            print(f"({kind} failed: {e!r})")
            return "Sorry, that didn't work."
    if kind == "open_url":
        webbrowser.open(action["url"])
    elif kind == "web_search":
        webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(action["query"]))
    elif kind == "timer":
        if not getattr(reminders, "started", False):  # not started by the assistant (tests, scripts)
            reminders.announce = lambda r: speak(memory.reminder_message(r), beep=True)
        reminders.add(float(action["seconds"]), action.get("label") or "timer",
                      "reminder" if action.get("reminder") else "timer")
    elif kind == "cancel_timers":
        n = reminders.cancel(action.get("label"))
        if action.get("label") and not n:
            return "I couldn't find that timer."
    elif kind == "list_timers":
        return reminders.describe()
    elif kind == "volume":
        d = action.get("direction", "up")
        if d == "mute":
            _press(VK["mute"])
        else:
            _press(VK["vol_up" if d == "up" else "vol_down"], int(action.get("steps", 5)))
    elif kind == "media":
        key = action.get("key")
        if key in ("pause", "play"):
            # Windows only has a play/pause toggle: "pause" while already paused would start
            # the music. Spotify's window title tells us which it is ("Artist - Song" = playing).
            state = _spotify_state()
            if state == ("playing" if key == "play" else "paused"):
                return None  # already so
            key = "play_pause"
        # A media key goes to whatever is playing: no window is focused, the mouse isn't used.
        _press(VK.get(key, VK["play_pause"]))
    elif kind == "lock_screen":
        ctypes.windll.user32.LockWorkStation()
    elif kind == "add_note":
        with open(NOTES_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%Y-%m-%d %H:%M}] {action['text']}\n")
    elif kind == "read_notes":
        try:
            with open(NOTES_FILE, encoding="utf-8") as f:
                notes = [line.split("] ", 1)[-1].strip() for line in f if line.strip()][-5:]
        except FileNotFoundError:
            notes = []
        speak(". ".join(notes) if notes else "You don't have any notes yet.")
    elif kind == "stop_listening":
        pass  # the conversation ends (assistant.handle sees it); the assistant keeps running
    elif kind == "quit":
        stop()  # assistant.handle only lets this through when the user clearly asked
    else:
        return None  # unknown action: ignore quietly
    return None
