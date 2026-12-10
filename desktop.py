"""Desktop control for OpenVA's job runner (agent.py). Run as a small command line tool:

    python desktop.py windows [TITLE]          list open windows (title contains TITLE)
    python desktop.py place TITLE              put a window on the work monitor, without focus
    python desktop.py focus TITLE              bring a window to the front (only places it if
                                               the user is busy on another monitor)
    python desktop.py wait TITLE [SECONDS]     wait for a window to appear (then places it)
    python desktop.py keep TITLE               leave this window up when the job ends
    python desktop.py controls TITLE [TEXT]    list a window's buttons, list items, menus...
    python desktop.py press TITLE NAME [--double]   press / select / open a control by name
    python desktop.py screenshot [all]         save the work monitor (or all) as a PNG
    python desktop.py click X Y [--right] [--double]   click a point of the last screenshot
    python desktop.py type [--to TITLE [--field NAME] [--replace]] TEXT   type into a window's box
    python desktop.py keys [--to TITLE] KEYS   press keys, e.g. enter, ctrl+l, alt+f4, down*3

The work monitor is config.WORK_MONITOR ("left" by default). Nothing here takes the focus, the
mouse or the keyboard from the user (config.BACKGROUND_ONLY, or with it off, only while they're
using another monitor): clicks and keys are sent to the window itself, and text is set through
UI Automation.

Windows only. Screenshots use Pillow; controls use pywinauto (UI Automation).
"""
import ctypes
import json
import os
import sys
import tempfile
import time

WORKDIR = os.environ.get("OPENVA_WORKDIR") or tempfile.gettempdir()
SHOT = os.path.join(WORKDIR, "openva-screen.png")
SHOT_INFO = os.path.join(WORKDIR, "openva-screen.json")
KEEP_FILE = os.path.join(WORKDIR, "openva-keep.json")
MAX_WIDTH = 1600

VK = {"enter": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20, "backspace": 0x08,
      "delete": 0x2E, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24,
      "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "ctrl": 0x11, "alt": 0x12, "shift": 0x10,
      "win": 0x5B, "insert": 0x2D, "printscreen": 0x2C, "capslock": 0x14,
      "volume_up": 0xAF, "volume_down": 0xAE, "volume_mute": 0xAD, "play_pause": 0xB3,
      "next_track": 0xB0, "prev_track": 0xB1, "minus": 0xBD, "plus": 0xBB, "comma": 0xBC,
      "period": 0xBE, "slash": 0xBF, **{f"f{i}": 0x6F + i for i in range(1, 13)}}


def parse_keys(spec):
    """'ctrl+l' -> [([ctrl, L], 1)]; 'down*3 enter' -> [([down], 3), ([enter], 1)]."""
    out = []
    for chord in spec.lower().split():
        times = 1
        if "*" in chord:
            chord, n = chord.rsplit("*", 1)
            times = int(n)
        codes = []
        for k in chord.split("+"):
            if k in VK:
                codes.append(VK[k])
            elif len(k) == 1 and k.isalnum():
                codes.append(ord(k.upper()))
            else:
                raise ValueError(f"unknown key {k!r}")
        out.append((codes, times))
    return out


def to_screen(x, y, info):
    """Screenshot pixel -> real screen pixel."""
    return round(x / info["scale"] + info["left"]), round(y / info["scale"] + info["top"])


# ---------- monitors (pure logic, tested on any OS) ----------
# A monitor is {"rect": (left, top, right, bottom), "work": (same, minus the taskbar),
# "primary": bool}.
def pick_monitor(monitors, spec):
    """The monitor config.WORK_MONITOR names: "left", "right", "primary", or 1, 2, ... counted
    from the left. None for "off" (or no such monitor)."""
    spec = str(spec if spec is not None else "").strip().lower()
    if not monitors or spec in ("", "off", "none", "false", "any"):
        return None
    by_x = sorted(monitors, key=lambda m: (m["rect"][0], m["rect"][1]))
    if spec == "left":
        return by_x[0]
    if spec == "right":
        return by_x[-1]
    if spec == "primary":
        return next((m for m in monitors if m.get("primary")), by_x[0])
    if spec.isdigit():
        n = int(spec)
        return by_x[n - 1] if 1 <= n <= len(by_x) else None
    return by_x[0]


def _overlap(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h)


def monitor_of(rect, monitors):
    """The monitor showing most of a window, or None if it's off every screen."""
    best = max(monitors, key=lambda m: _overlap(rect, m["rect"]), default=None)
    return best if best is not None and _overlap(rect, best["rect"]) > 0 else None


def fit_on(rect, work):
    """Where a window of this size goes on a monitor: same size (shrunk to fit), centred.
    Returns (x, y, width, height)."""
    w = min(rect[2] - rect[0], work[2] - work[0])
    h = min(rect[3] - rect[1], work[3] - work[1])
    x = work[0] + (work[2] - work[0] - w) // 2
    y = work[1] + (work[3] - work[1] - h) // 2
    return x, y, w, h


def is_busy(fg_rect, monitors, target):
    """Is the user using a window on a monitor other than the work monitor?"""
    if fg_rect is None or target is None:
        return False
    where = monitor_of(fg_rect, monitors)
    return where is not None and where["rect"] != target["rect"]


def lparam_xy(x, y):
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def to_restore(before, after, on_work, keep_hwnds=()):
    """What to undo when a job ends. before/after: {hwnd: {"placement": ..., "iconic": bool}}.
    on_work(hwnd) says if a window is now on the work monitor. Returns (windows to minimize,
    windows to put back as they were). Windows the user moved elsewhere are left alone."""
    minimize, put_back = [], []
    for hwnd, now in after.items():
        if hwnd in keep_hwnds or not on_work(hwnd):
            continue
        was = before.get(hwnd)
        if was is None:
            if not now["iconic"]:
                minimize.append(hwnd)  # opened during the job (music keeps playing)
        elif was != now:
            put_back.append(hwnd)
    return minimize, put_back


# ---------- Windows calls ----------
def _user32():
    u = ctypes.windll.user32
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # real pixels, so clicks land where we look
    except (AttributeError, OSError):
        u.SetProcessDPIAware()
    return u


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    def tuple(self):
        return (self.left, self.top, self.right, self.bottom)


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", _RECT), ("rcWork", _RECT),
                ("dwFlags", ctypes.c_ulong)]


class _WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint), ("flags", ctypes.c_uint), ("showCmd", ctypes.c_uint),
                ("ptMin", _POINT), ("ptMax", _POINT), ("rcNormal", _RECT)]


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("flags", ctypes.c_ulong),
                ("hwndActive", ctypes.c_void_p), ("hwndFocus", ctypes.c_void_p),
                ("hwndCapture", ctypes.c_void_p), ("hwndMenuOwner", ctypes.c_void_p),
                ("hwndMoveSize", ctypes.c_void_p), ("hwndCaret", ctypes.c_void_p),
                ("rcCaret", _RECT)]


SHELL_CLASSES = ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd")
SW_MAXIMIZE, SW_SHOWNOACTIVATE, SW_SHOWMINNOACTIVE = 3, 4, 7
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10


def monitors():
    u = _user32()
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    def each(hmon, hdc, rect, data):
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(info)
        if u.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(info)):
            found.append({"rect": info.rcMonitor.tuple(), "work": info.rcWork.tuple(),
                          "primary": bool(info.dwFlags & 1)})
        return True
    u.EnumDisplayMonitors(None, None, each, 0)
    return found


def work_monitor(mons=None):
    """The monitor OpenVA does its jobs on, or None (WORK_MONITOR = "off")."""
    try:
        import config
        spec = getattr(config, "WORK_MONITOR", "left")
    except ImportError:
        spec = "left"
    return pick_monitor(mons if mons is not None else monitors(), spec)


def _rect(hwnd):
    r = _RECT()
    _user32().GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(r))
    return r.tuple()


def _class_name(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    _user32().GetClassNameW(ctypes.c_void_p(hwnd), buf, 256)
    return buf.value


def _foreground():
    u = _user32()
    u.GetForegroundWindow.restype = ctypes.c_void_p
    hwnd = u.GetForegroundWindow()
    if not hwnd or _class_name(hwnd) in SHELL_CLASSES:
        return None
    return hwnd


def background_only():
    try:
        import config
        return bool(getattr(config, "BACKGROUND_ONLY", True))
    except ImportError:
        return True


def user_busy():
    """True when nothing may take the focus, mouse or keyboard from the user: always with
    config.BACKGROUND_ONLY (the default), else while they use a window on another monitor."""
    if background_only():
        return True
    mons = monitors()
    fg = _foreground()
    return is_busy(_rect(fg) if fg else None, mons, work_monitor(mons))


def on_work_monitor(hwnd, mons=None, target=None):
    mons = mons if mons is not None else monitors()
    target = target if target is not None else work_monitor(mons)
    if target is None:
        return True
    where = monitor_of(_rect(hwnd), mons)
    return where is not None and where["rect"] == target["rect"]


def place(hwnd):
    """Show a window on the work monitor without activating it. Returns True if it moved."""
    u = _user32()
    h = ctypes.c_void_p(hwnd)
    mons = monitors()
    target = work_monitor(mons)
    if u.IsIconic(h):
        u.ShowWindow(h, SW_SHOWNOACTIVATE)  # un-minimize, keep the focus where it is
    if target is None or on_work_monitor(hwnd, mons, target):
        u.SetWindowPos(h, None, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)  # raise it
        return False
    maximized = bool(u.IsZoomed(h))
    if maximized:
        u.ShowWindow(h, SW_SHOWNOACTIVATE)
    x, y, w, ht = (target["work"][0], target["work"][1], target["work"][2] - target["work"][0],
                   target["work"][3] - target["work"][1]) if maximized \
        else fit_on(_rect(hwnd), target["work"])
    u.SetWindowPos(h, None, x, y, w, ht, SWP_NOACTIVATE)
    return True


def _focus_hwnd(hwnd):
    u = _user32()
    if u.IsIconic(ctypes.c_void_p(hwnd)):
        u.ShowWindow(ctypes.c_void_p(hwnd), 9)  # restore
    u.keybd_event(0x12, 0, 0, 0)  # a tap of Alt lets us take the focus
    u.keybd_event(0x12, 0, 2, 0)
    u.SetForegroundWindow(ctypes.c_void_p(hwnd))


def _placement(hwnd):
    wp = _WINDOWPLACEMENT()
    wp.length = ctypes.sizeof(wp)
    _user32().GetWindowPlacement(ctypes.c_void_p(hwnd), ctypes.byref(wp))
    return wp


def _state(hwnd):
    wp = _placement(hwnd)
    return {"placement": (wp.showCmd, wp.rcNormal.tuple()), "rect": _rect(hwnd),
            "iconic": bool(_user32().IsIconic(ctypes.c_void_p(hwnd)))}


def snapshot():
    """How the windows are now, to put things back after a job (see restore)."""
    wins = {}
    for hwnd, _ in _windows():
        wins[hwnd] = _state(hwnd)
    return {"fg": _foreground(), "windows": wins}


def _compare(state):
    return {"placement": state["placement"], "iconic": state["iconic"]}


def restore(snap, keep_titles=()):
    """After a job: minimize the windows it opened on the work monitor (without closing them,
    so music keeps playing), put back the ones it moved or un-minimized, and give the focus back
    to what had it. Windows named in keep_titles (the job's result) stay up."""
    u = _user32()
    mons = monitors()
    target = work_monitor(mons)
    now = {hwnd: _state(hwnd) for hwnd, _ in _windows()}
    titles = dict(_windows())
    keep = {h for h, t in titles.items() if any(k.lower() in t.lower() for k in keep_titles if k)}
    before = {h: _compare(s) for h, s in snap["windows"].items()}
    after = {h: _compare(s) for h, s in now.items()}
    # a window that was on the work monitor before the job counts too, even if it's moved off now
    work = {h for h in now if on_work_monitor(h, mons, target)}
    work |= {h for h, s in snap["windows"].items() if h in now and target is not None
             and (monitor_of(s["rect"], mons) or {}).get("rect") == target["rect"]}
    minimize, put_back = to_restore(before, after, lambda h: h in work, keep)
    busy = user_busy()
    for hwnd in minimize:
        u.ShowWindow(ctypes.c_void_p(hwnd), SW_SHOWMINNOACTIVE)
    for hwnd in put_back:
        old = snap["windows"][hwnd]
        h = ctypes.c_void_p(hwnd)
        if old["iconic"]:
            u.ShowWindow(h, SW_SHOWMINNOACTIVE)
            continue
        wp = _placement(hwnd)
        wp.rcNormal = _RECT(*old["placement"][1])
        wp.showCmd = SW_SHOWNOACTIVATE
        u.SetWindowPlacement(h, ctypes.byref(wp))
        if old["placement"][0] == SW_MAXIMIZE:
            if busy:  # maximizing would take the focus: just cover the same area
                r = old["rect"]
                u.SetWindowPos(h, None, r[0], r[1], r[2] - r[0], r[3] - r[1], SWP_NOACTIVATE)
            else:
                u.ShowWindow(h, SW_MAXIMIZE)
    fg = snap.get("fg")
    if fg and not keep and _foreground() != fg and u.IsWindow(ctypes.c_void_p(fg)):
        _focus_hwnd(fg)
    return minimize, put_back


def read_keep(folder=WORKDIR):
    try:
        with open(os.path.join(folder, "openva-keep.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def clear_keep(folder=WORKDIR):
    try:
        os.remove(os.path.join(folder, "openva-keep.json"))
    except OSError:
        pass


def _windows(title=""):
    u = _user32()
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def each(hwnd, _):
        n = u.GetWindowTextLengthW(hwnd)
        if n and u.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, buf, n + 1)
            if title.lower() in buf.value.lower():
                found.append((hwnd, buf.value))
        return True
    u.EnumWindows(each, 0)
    return found


def _clean_title(t):
    """Drop the "unsaved" marks apps add to a title: "*notes.txt - Notepad", "● main.py"."""
    return t.strip().lstrip("*●• ").strip().lower()


def find_window(want, windows):
    """The window a TITLE argument means, from [(hwnd, title)]: part of its title; else the
    same title without an unsaved mark; else the same app (the part after the last " - "),
    since apps retitle their window as you work in it ("Untitled - Notepad" becomes
    "*hello - Notepad"). None if nothing fits."""
    w = want.strip().lower()
    if not w:
        return windows[0] if windows else None
    for tries in (lambda t: w in t.lower(),
                  lambda t: _clean_title(want) in _clean_title(t),
                  lambda t: " - " in want and t.lower().rsplit(" - ", 1)[-1].strip()
                  == w.rsplit(" - ", 1)[-1].strip()):
        hit = next((x for x in windows if tries(x[1])), None)
        if hit:
            return hit
    return None


def _find(title):
    """[(hwnd, title)] for the window TITLE means (see find_window), or []."""
    hit = find_window(title, _windows())
    return [hit] if hit else []


def cmd_windows(title=""):
    for _, t in _windows(title):
        print(t)


def cmd_place(title):
    w = _find(title)
    if not w:
        return print(f"No window titled like {title!r}")
    place(w[0][0])
    print(f"Put {w[0][1]} on the work monitor (the focus stayed where it was)")


def cmd_focus(title):
    w = _find(title)
    if not w:
        return print(f"No window titled like {title!r}")
    hwnd = w[0][0]
    place(hwnd)
    if user_busy():
        return print(f"Put {w[0][1]} on the work monitor but left the focus with the user. "
                     "Use press, type --to and keys --to; click works in the background.")
    _focus_hwnd(hwnd)
    time.sleep(0.3)
    print(f"Focused: {w[0][1]}")


def cmd_wait(title, seconds="30"):
    end = time.time() + float(seconds)
    while time.time() < end:
        w = _find(title)
        if w:
            place(w[0][0])
            return print(f"Found: {w[0][1]}")
        time.sleep(0.5)
    print(f"No window titled like {title!r} after {seconds} s")


def cmd_keep(*title):
    title = " ".join(title)
    keep = read_keep()
    if title and title not in keep:
        keep.append(title)
    with open(KEEP_FILE, "w", encoding="utf-8") as f:
        json.dump(keep, f)
    print(f"{title} will stay up when the job is done")


def _uia_window(title):
    from pywinauto import Desktop
    w = _find(title)
    if not w:
        return None
    return Desktop(backend="uia").window(handle=w[0][0]).wrapper_object()


def _named_controls(win):
    for c in win.descendants():
        info = c.element_info
        if info.name and getattr(info, "visible", True):
            yield c, info


def cmd_controls(title, text=""):
    win = _uia_window(title)
    if not win:
        return print(f"No window titled like {title!r}")
    for _, info in _named_controls(win):
        if text.lower() in info.name.lower():
            r = info.rectangle
            print(f"{info.control_type}: {info.name!r} at {(r.left + r.right) // 2},{(r.top + r.bottom) // 2}")


def cmd_press(title, name, *flags):
    win = _uia_window(title)
    if not win:
        return print(f"No window titled like {title!r}")
    controls = list(_named_controls(win))
    match = [c for c, i in controls if i.name.lower() == name.lower()] or \
            [c for c, i in controls if name.lower() in i.name.lower()]
    if not match:
        return print(f"No control named like {name!r} in {title!r}")
    c = match[0]
    r = c.element_info.rectangle
    middle = ((r.left + r.right) // 2, (r.top + r.bottom) // 2)
    if "--double" in flags:
        _click(*middle, double=True)
        return print(f"Double-clicked {c.element_info.name!r}")
    for how in ("invoke", "select"):
        try:
            getattr(c, how)()
            return print(f"{how.title()}d {c.element_info.name!r}")
        except Exception:
            pass
    _click(*middle)  # no pattern (common in Qt apps): click its middle
    print(f"Clicked {c.element_info.name!r}")


def cmd_screenshot(which=""):
    from PIL import ImageGrab
    u = _user32()
    target = None if which == "all" else work_monitor()
    if target:
        left, top = target["rect"][0], target["rect"][1]
        img = ImageGrab.grab(bbox=target["rect"], all_screens=True)
    else:
        img = ImageGrab.grab(all_screens=True)
        left, top = u.GetSystemMetrics(76), u.GetSystemMetrics(77)  # virtual screen origin
    scale = min(1.0, MAX_WIDTH / img.width)
    if scale < 1:
        img = img.resize((round(img.width * scale), round(img.height * scale)))
    img.save(SHOT)
    with open(SHOT_INFO, "w") as f:
        json.dump({"scale": scale, "left": left, "top": top}, f)
    print(f"Saved {SHOT} ({img.width}x{img.height}{', work monitor only' if target else ''}). "
          "Read it to see the screen; click uses its pixel coordinates.")


def _click_at(x, y, right=False, double=False):
    """A real click: moves the mouse."""
    u = _user32()
    u.SetCursorPos(x, y)
    time.sleep(0.08)
    down, up = (0x08, 0x10) if right else (0x02, 0x04)
    for _ in range(2 if double else 1):
        u.mouse_event(down, 0, 0, 0, 0)
        u.mouse_event(up, 0, 0, 0, 0)
        time.sleep(0.06)


def _post_click(x, y, right=False, double=False):
    """A click sent to the window under the point, leaving the mouse and focus alone.
    Most ordinary apps take it; some (games, a few custom UIs) ignore it."""
    u = _user32()
    u.WindowFromPoint.restype = ctypes.c_void_p
    hwnd = u.WindowFromPoint(_POINT(x, y))
    if not hwnd:
        return False
    pt = _POINT(x, y)
    u.ScreenToClient(ctypes.c_void_p(hwnd), ctypes.byref(pt))
    lp = lparam_xy(pt.x, pt.y)
    down, up, dbl, mk = (0x204, 0x205, 0x206, 2) if right else (0x201, 0x202, 0x203, 1)
    post = lambda msg, wp: u.PostMessageW(ctypes.c_void_p(hwnd), msg, wp, lp)  # noqa: E731
    post(0x200, 0)  # WM_MOUSEMOVE
    post(down, mk)
    post(up, 0)
    if double:
        post(dbl, mk)
        post(up, 0)
    time.sleep(0.1)
    return True


def _click(x, y, right=False, double=False):
    """Click without disturbing the user if they're busy (always, with BACKGROUND_ONLY)."""
    if user_busy():
        return "in the background" if _post_click(x, y, right, double) else "(nothing there)"
    _click_at(x, y, right, double)
    return ""


def click_element(element, double=False):
    """Click a pywinauto control in the background (no mouse move, no focus change) when the
    user is busy. For callers whose control has no Invoke pattern."""
    r = element.element_info.rectangle
    return _click((r.left + r.right) // 2, (r.top + r.bottom) // 2, double=double) != "(nothing there)"


def cmd_click(x, y, *flags):
    try:
        with open(SHOT_INFO) as f:
            info = json.load(f)
    except FileNotFoundError:
        return print("Take a screenshot first")
    sx, sy = to_screen(float(x), float(y), info)
    how = _click(sx, sy, "--right" in flags, "--double" in flags)
    print(f"Clicked screen point {sx},{sy} {how}".strip())


def _take_flag(args, flag):
    """("--to", ["--to", "Spotify", "hi"]) -> ("Spotify", ["hi"])"""
    args = list(args)
    if flag in args:
        i = args.index(flag)
        if i + 1 < len(args):
            value = args[i + 1]
            del args[i:i + 2]
            return value, args
    return None, args


def _focus_child(hwnd):
    """The control that has the keyboard focus inside a window (or the window itself)."""
    u = _user32()
    tid = u.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), None)
    info = _GUITHREADINFO()
    info.cbSize = ctypes.sizeof(info)
    if tid and u.GetGUIThreadInfo(tid, ctypes.byref(info)) and info.hwndFocus:
        return info.hwndFocus
    return hwnd


def _busy_note():
    return ("The keyboard belongs to the user (they may be using another window), so this "
            "would go to them. Name the window with --to TITLE instead.")


def cmd_type(*args):
    to, args = _take_flag(args, "--to")
    field, args = _take_flag(args, "--field")
    replace = "--replace" in args
    text = " ".join(a for a in args if a != "--replace")
    if to is None:
        if user_busy():
            return print(_busy_note())
        from pywinauto.keyboard import send_keys
        send_keys(text, with_spaces=True, with_tabs=True, with_newlines=True,
                  pause=0.01, vk_packet=True)
        return print("Typed")
    win = _uia_window(to)
    if not win:
        return print(f"No window titled like {to!r}")
    boxes = [c for c in win.descendants()
             if c.element_info.control_type in ("Edit", "ComboBox", "Document")]
    if field:
        boxes = [c for c in boxes if field.lower() in (c.element_info.name or "").lower()] or boxes
    focused = [c for c in boxes if getattr(c, "has_keyboard_focus", lambda: False)()]
    box = (focused or boxes or [None])[0]
    own = box is not None and box.handle and box.handle != win.handle
    if box is not None and (replace or not own):
        try:  # through UI Automation: no keyboard involved
            old = "" if replace else (box.iface_value.CurrentValue or "")
            box.iface_value.SetValue(old + text)
            return print(f"Set {box.element_info.name or 'the box'!r} to the text")
        except Exception:
            pass
    hwnd = box.handle if own else _focus_child(win.handle)
    u = _user32()
    for ch in text:  # typed at the box's cursor, without its window needing the focus
        u.PostMessageW(ctypes.c_void_p(hwnd), 0x0102, ord(ch), 0)  # WM_CHAR
    print("Typed (in the background)")


def _post_keys(hwnd, spec):
    u = _user32()
    target = _focus_child(hwnd)
    for codes, times in parse_keys(spec):
        sys_key = 0x12 in codes  # alt combinations are "system" keys
        down, up = (0x104, 0x105) if sys_key else (0x100, 0x101)
        for _ in range(times):
            for c in codes:
                u.PostMessageW(ctypes.c_void_p(target), down, c, 1)
            for c in reversed(codes):
                u.PostMessageW(ctypes.c_void_p(target), up, c, 0xC0000001)
            time.sleep(0.03)


def cmd_keys(*args):
    to, args = _take_flag(args, "--to")
    spec = " ".join(args)
    parse_keys(spec)  # check it before sending anything
    if to is not None:
        w = _find(to)
        if not w:
            return print(f"No window titled like {to!r}")
        _post_keys(w[0][0], spec)
        return print("Pressed (in the background; keys with ctrl may not work there)")
    if user_busy():
        return print(_busy_note())
    u = _user32()
    for codes, times in parse_keys(spec):
        for _ in range(times):
            for c in codes:
                u.keybd_event(c, 0, 0, 0)
            for c in reversed(codes):
                u.keybd_event(c, 0, 2, 0)
            time.sleep(0.05)
    print("Pressed")


def main(argv):
    for stream in (sys.stdout, sys.stderr):  # window titles can hold emoji; piped output is cp1252
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if not argv or f"cmd_{argv[0]}" not in globals():
        print(__doc__)
        return 1
    try:
        globals()[f"cmd_{argv[0]}"](*argv[1:])
    except TypeError:
        print(__doc__)
        return 1
    except ImportError as e:
        print(f"Missing package ({e.name}): run setup.bat again")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
