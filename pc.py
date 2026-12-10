"""Quick, direct control of the PC: windows, volume, brightness, dark mode, Wi-Fi/Bluetooth,
clipboard and typing, files and folders, screenshots, system info and power.

Each of these runs in a fraction of a second right here in Python, so the assistant doesn't
have to hand the job to the slower step-by-step helper (agent.py) for everyday requests.
Every handler takes the action dict from Claude and returns a sentence to speak, or None.
Windows only; the logic that doesn't touch Windows is tested in tests/test_pc.py.
"""
import ctypes
import os
import shutil
import socket
import subprocess
import threading
import time
from datetime import datetime

import config

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _user32():
    return ctypes.windll.user32


def _kernel32():
    return ctypes.windll.kernel32


def _start(target, *args):
    """Open a file, folder, URI or program without tying it to our console."""
    subprocess.Popen(["cmd", "/c", "start", "", target, *args], creationflags=_NO_WINDOW,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _powershell(script, timeout=15):
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, creationflags=_NO_WINDOW)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def _clamp(n, lo=0, hi=100):
    return max(lo, min(hi, int(round(float(n)))))


# ---------------------------------------------------------------- keys
def press_keys(spec):
    """'ctrl+s', 'win+d', 'alt+tab', 'down*3 enter' (see desktop.parse_keys)."""
    import desktop
    u = _user32()
    for codes, times in desktop.parse_keys(spec):
        for _ in range(times):
            for c in codes:
                u.keybd_event(c, 0, 0, 0)
            for c in reversed(codes):
                u.keybd_event(c, 0, 2, 0)
            time.sleep(0.005 if times > 3 else 0.04)  # volume*50 shouldn't take seconds


# ---------------------------------------------------------------- windows
def _window_title(hwnd):
    u = _user32()
    n = u.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _process_name(hwnd):
    """'Spotify' for a window of Spotify.exe."""
    u, k = _user32(), _kernel32()
    pid = ctypes.c_ulong()
    u.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_ulong(1024)
        if k.QueryFullProcessImageNameW(ctypes.c_void_p(h), 0, buf, ctypes.byref(size)):
            return os.path.splitext(os.path.basename(buf.value))[0]
        return ""
    finally:
        k.CloseHandle(ctypes.c_void_p(h))


def top_windows():
    """Visible, titled top-level windows, front-most first: [(hwnd, title, process name)]."""
    u = _user32()
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def each(hwnd, _):
        if u.IsWindowVisible(hwnd) and u.GetWindowTextLengthW(hwnd):
            title = _window_title(hwnd)
            if title not in ("Program Manager", "Windows Input Experience"):
                found.append((hwnd, title, _process_name(hwnd)))
        return True
    u.EnumWindows(each, 0)
    return found


def _norm(text):
    return " ".join("".join(c if c.isalnum() else " " for c in text.lower()).split())


def match_windows(name, windows):
    """Windows belonging to a spoken app name: the process name ("chrome", "Discord") or the
    title ("Minecraft 1.21.4", "Prism Launcher") holds every word said. Front-most first."""
    words = [w for w in _norm(name).split() if w not in ("the", "my", "app", "window", "game")]
    if not words:
        return []
    out = []
    for w in windows:
        _, title, proc = w
        proc_n, title_n = _norm(proc), _norm(title)
        if "".join(words) == proc_n.replace(" ", "") or all(x in title_n.split() for x in words) \
                or " ".join(words) in title_n:
            out.append(w)
    return out


def _focus(hwnd):
    u = _user32()
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)  # restore
    u.keybd_event(0x12, 0, 0, 0)  # a tap of Alt lets us take the focus
    u.keybd_event(0x12, 0, 2, 0)
    u.SetForegroundWindow(hwnd)


WINDOW_OPS = ("focus", "minimize", "maximize", "restore", "close", "snap_left", "snap_right",
              "next_monitor", "fullscreen", "show_desktop", "minimize_all", "switch")


def window(action, speak=None):
    """{"type": "window", "op": "...", "app": "spotify"}  (no app = the window in front)"""
    op = (action.get("op") or "focus").lower()
    app = (action.get("app") or "").strip()
    u = _user32()
    if op in ("show_desktop", "minimize_all"):
        press_keys("win+d" if op == "show_desktop" else "win+m")
        return None
    if op == "switch":
        press_keys("alt+tab")
        return None
    if app:
        targets = match_windows(app, top_windows())
        if not targets:
            return f"I don't see {app} open."
    else:
        hwnd = u.GetForegroundWindow()
        targets = [(hwnd, "", "")] if hwnd else []
        if not targets:
            return "There's no window in front."
    if op == "close":
        for hwnd, _, _ in targets:  # asks the app to close, like clicking X: it can still ask to save
            u.PostMessageW(ctypes.c_void_p(hwnd), 0x0010, 0, 0)  # WM_CLOSE
        return None
    hwnd = targets[0][0]
    if op == "minimize":
        u.ShowWindow(hwnd, 6)
    elif op == "maximize":
        _focus(hwnd)
        u.ShowWindow(hwnd, 3)
    elif op == "restore":
        u.ShowWindow(hwnd, 9)
    elif op in ("snap_left", "snap_right", "next_monitor", "fullscreen"):
        _focus(hwnd)
        time.sleep(0.15)
        press_keys({"snap_left": "win+left", "snap_right": "win+right",
                    "next_monitor": "win+shift+right", "fullscreen": "f11"}[op])
    else:
        _focus(hwnd)
    return None


def list_windows(action=None, speak=None):
    names = []
    for _, title, proc in top_windows():
        n = proc or title
        if n and n.lower() not in ("explorer", "textinputhost", "applicationframehost") \
                and n not in names:
            names.append(n)
    if not names:
        return "Nothing is open."
    return "Open now: " + ", ".join(names[:10]) + "."


# ---------------------------------------------------------------- volume
def _endpoint_volume():
    """The speakers' volume control (pycaw). None if pycaw isn't installed."""
    try:
        import comtypes
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    except ImportError:
        return None
    try:
        comtypes.CoInitialize()
    except OSError:
        pass
    dev = AudioUtilities.GetSpeakers()
    ev = getattr(dev, "EndpointVolume", None)  # newer pycaw
    if ev is None:
        from comtypes import CLSCTX_ALL
        ev = ctypes.cast(dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None),
                         ctypes.POINTER(IAudioEndpointVolume))
    return ev


def set_volume(action, speak=None):
    """{"type": "set_volume", "level": 30}"""
    level = _clamp(action.get("level", 50))
    ev = _endpoint_volume()
    if ev is not None:
        ev.SetMute(0, None)
        ev.SetMasterVolumeLevelScalar(level / 100, None)
        return None
    # no pycaw: each volume key press is 2%, so go to 0 and count up
    press_keys(f"volume_down*50 volume_up*{level // 2}")
    return None


def get_volume(action=None, speak=None):
    ev = _endpoint_volume()
    if ev is None:
        return "I can't read the volume until setup.bat is run again."
    level = round(ev.GetMasterVolumeLevelScalar() * 100)
    return f"The volume is at {level} percent{', but muted' if ev.GetMute() else ''}."


# ---------------------------------------------------------------- brightness
class _PhysicalMonitor(ctypes.Structure):
    _fields_ = [("handle", ctypes.c_void_p), ("description", ctypes.c_wchar * 128)]


def _ddc_monitors():
    """Physical monitors that may take brightness over DDC/CI (most external screens)."""
    u, dxva = _user32(), ctypes.windll.dxva2
    hmons = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    def each(hmon, hdc, rect, data):
        hmons.append(hmon)
        return True
    u.EnumDisplayMonitors(None, None, each, 0)
    out = []
    for hmon in hmons:
        n = ctypes.c_ulong()
        if not dxva.GetNumberOfPhysicalMonitorsFromHMONITOR(ctypes.c_void_p(hmon), ctypes.byref(n)) or not n.value:
            continue
        arr = (_PhysicalMonitor * n.value)()
        if dxva.GetPhysicalMonitorsFromHMONITOR(ctypes.c_void_p(hmon), n.value, arr):
            out.extend(arr)
    return out


def _ddc_brightness(level=None, delta=None):
    """Set (or nudge) every DDC/CI monitor. Returns the new level, or None if none answered."""
    dxva = ctypes.windll.dxva2
    monitors = _ddc_monitors()
    result = None
    try:
        for m in monitors:
            lo, cur, hi = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_ulong()
            if not dxva.GetMonitorBrightness(ctypes.c_void_p(m.handle), ctypes.byref(lo),
                                             ctypes.byref(cur), ctypes.byref(hi)):
                continue
            span = max(1, hi.value - lo.value)
            now = (cur.value - lo.value) * 100 / span
            want = _clamp(level if level is not None else now + delta)
            if dxva.SetMonitorBrightness(ctypes.c_void_p(m.handle), lo.value + round(want * span / 100)):
                result = want
    finally:
        if monitors:
            arr = (_PhysicalMonitor * len(monitors))(*monitors)
            dxva.DestroyPhysicalMonitors(len(monitors), arr)
    return result


def _wmi_brightness(level=None, delta=None):
    """Laptop screens. Returns the new level, or None."""
    if level is None:
        code, out, _ = _powershell("(Get-CimInstance -Namespace root/WMI -ClassName "
                                   "WmiMonitorBrightness -ErrorAction Stop).CurrentBrightness")
        if code or not out.split():
            return None
        level = _clamp(int(out.split()[0]) + delta)
    code, _, _ = _powershell("Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods "
                             f"-ErrorAction Stop | Invoke-CimMethod -MethodName WmiSetBrightness "
                             f"-Arguments @{{Timeout=1; Brightness={_clamp(level)}}} | Out-Null")
    return None if code else _clamp(level)


def brightness(action, speak=None):
    """{"type": "brightness", "level": 70} or {"type": "brightness", "direction": "up"|"down"}"""
    level = action.get("level")
    level = _clamp(level) if level is not None else None
    delta = None if level is not None else (20 if action.get("direction", "up") == "up" else -20)
    for how in (_ddc_brightness, _wmi_brightness):
        try:
            if how(level, delta) is not None:
                return None
        except (OSError, AttributeError, subprocess.SubprocessError):
            pass
    return "Your screen doesn't let Windows change its brightness. You can use the buttons on the monitor."


# ---------------------------------------------------------------- appearance and radios
_THEME_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"


def dark_mode(action, speak=None):
    """{"type": "dark_mode", "on": true}  (on=false is light mode)"""
    import winreg
    on = bool(action.get("on", True))
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _THEME_KEY) as key:
        for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, 0 if on else 1)
    # tell open apps and the taskbar that the theme changed
    result = ctypes.c_void_p()
    _user32().SendMessageTimeoutW(ctypes.c_void_p(0xFFFF), 0x001A, 0, "ImmersiveColorSet",
                                  0x0002, 200, ctypes.byref(result))
    return None


# Turns Wi-Fi or Bluetooth on/off like the quick settings buttons do (no admin needed).
_RADIO_SCRIPT = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(-1) | Out-Null; $t.Result }
[Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus]) | Out-Null
$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
$r = $radios | Where-Object { $_.Kind -eq '__KIND__' }
if (-not $r) { 'none'; exit }
foreach ($x in $r) { Await ($x.SetStateAsync('__STATE__')) ([Windows.Devices.Radios.RadioAccessStatus]) }
"""


def radio(action, speak=None):
    """{"type": "radio", "kind": "wifi"|"bluetooth", "on": true}"""
    kind = "WiFi" if "wi" in (action.get("kind") or "wifi").lower() else "Bluetooth"
    on = bool(action.get("on", True))
    spoken = "Wi-Fi" if kind == "WiFi" else "Bluetooth"
    script = _RADIO_SCRIPT.replace("__KIND__", kind).replace("__STATE__", "On" if on else "Off")
    try:
        code, out, err = _powershell(script, timeout=20)
    except subprocess.SubprocessError:
        code, out = 1, ""
    if "none" in out.split():
        return f"This PC doesn't have {spoken}."
    if code or "Allowed" not in out:
        _start("ms-settings:" + ("network-wifi" if kind == "WiFi" else "bluetooth"))
        return f"I couldn't switch {spoken} myself, so I opened its settings."
    return None


SETTINGS_PAGES = {
    "wifi": "network-wifi", "network": "network", "bluetooth": "bluetooth", "display": "display",
    "screen": "display", "sound": "sound", "audio": "sound", "apps": "appsfeatures",
    "installed apps": "appsfeatures", "startup apps": "startupapps", "updates": "windowsupdate",
    "windows update": "windowsupdate", "power": "powersleep", "battery": "batterysaver",
    "notifications": "notifications", "focus": "quiethours", "do not disturb": "quiethours",
    "mouse": "mousetouchpad", "keyboard": "typing", "personalization": "personalization",
    "background": "personalization-background", "wallpaper": "personalization-background",
    "colors": "colors", "themes": "themes", "storage": "storagesense", "privacy": "privacy",
    "microphone": "privacy-microphone", "camera": "privacy-webcam", "default apps": "defaultapps",
    "night light": "nightlight", "vpn": "network-vpn", "gaming": "gaming-gamebar",
    "game mode": "gaming-gamemode", "about": "about", "date and time": "dateandtime",
    "time": "dateandtime", "language": "regionlanguage", "speech": "speech",
    "accounts": "yourinfo", "printers": "printers", "multitasking": "multitasking",
    "taskbar": "taskbar", "graphics": "display-advancedgraphics", "hotspot": "network-mobilehotspot",
}


def open_settings(action, speak=None):
    """{"type": "open_settings", "page": "bluetooth"}"""
    page = _norm(action.get("page") or "")
    target = SETTINGS_PAGES.get(page)
    if target is None:
        target = next((v for k, v in SETTINGS_PAGES.items() if k in page or (page and page in k)), "")
    _start("ms-settings:" + target)
    return None


# ---------------------------------------------------------------- clipboard and typing
def get_clipboard():
    """The text on the clipboard ("" if none)."""
    u, k = _user32(), _kernel32()
    u.GetClipboardData.restype = ctypes.c_void_p
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = [ctypes.c_void_p]
    k.GlobalUnlock.argtypes = [ctypes.c_void_p]
    for _ in range(10):  # another app may be holding it for a moment
        if u.OpenClipboard(None):
            break
        time.sleep(0.03)
    else:
        return ""
    try:
        h = u.GetClipboardData(13)  # CF_UNICODETEXT
        if not h:
            return ""
        p = k.GlobalLock(h)
        if not p:
            return ""
        try:
            return ctypes.wstring_at(p)
        finally:
            k.GlobalUnlock(h)
    finally:
        u.CloseClipboard()


def set_clipboard(text):
    u, k = _user32(), _kernel32()
    k.GlobalAlloc.restype = ctypes.c_void_p
    k.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = [ctypes.c_void_p]
    k.GlobalUnlock.argtypes = [ctypes.c_void_p]
    u.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    u.SetClipboardData.restype = ctypes.c_void_p
    data = str(text).encode("utf-16-le") + b"\0\0"
    h = k.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
    p = k.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    k.GlobalUnlock(h)
    for _ in range(10):
        if u.OpenClipboard(None):
            break
        time.sleep(0.03)
    else:
        return False
    try:
        u.EmptyClipboard()
        return bool(u.SetClipboardData(13, h))
    finally:
        u.CloseClipboard()


def copy_text(action, speak=None):
    """{"type": "copy_text", "text": "..."}: put text on the clipboard."""
    return None if set_clipboard(action.get("text", "")) else "I couldn't get to the clipboard."


def type_text(action, speak=None):
    """{"type": "type_text", "text": "..."}: type into whatever has the focus. Pastes it (fast and
    exact, any length or language), then puts back what was on the clipboard before."""
    text = str(action.get("text", ""))
    if not text:
        return None
    before = get_clipboard()
    if not set_clipboard(text):
        return "I couldn't type that."
    time.sleep(0.05)
    press_keys("ctrl+v")
    if action.get("enter"):
        time.sleep(0.05)
        press_keys("enter")

    def restore():
        time.sleep(0.6)  # let the app finish pasting first
        set_clipboard(before)
    threading.Thread(target=restore, daemon=True).start()
    return None


def keys(action, speak=None):
    """{"type": "keys", "keys": "ctrl+s"}"""
    try:
        press_keys(action.get("keys", ""))
    except ValueError as e:
        return f"I don't know that key: {e}."
    return None


# ---------------------------------------------------------------- files and folders
KINDS = {
    "document": {".doc", ".docx", ".pdf", ".txt", ".md", ".odt", ".rtf"},
    "pdf": {".pdf"},
    "spreadsheet": {".xls", ".xlsx", ".csv", ".ods"},
    "presentation": {".ppt", ".pptx", ".odp", ".key"},
    "image": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".heic", ".tif", ".tiff"},
    "video": {".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv"},
    "audio": {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac", ".wma"},
    "archive": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "program": {".exe", ".msi", ".bat", ".jar"},
}
KIND_WORDS = {"photo": "image", "picture": "image", "screenshot": "image", "song": "audio",
              "music": "audio", "movie": "video", "clip": "video", "doc": "document",
              "word": "document", "excel": "spreadsheet", "slides": "presentation",
              "powerpoint": "presentation", "zip": "archive", "installer": "program"}

FOLDERS = ["Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"]
SKIP_DIRS = {"node_modules", "appdata", "__pycache__", ".git", ".venv", "venv", "site-packages",
             "$recycle.bin", "cache", "temp"}


def known_folder(name):
    """'downloads' -> C:\\Users\\you\\Downloads (or its OneDrive copy). None if unknown."""
    n = _norm(name).replace("my ", "").strip()
    if n in ("home", "user", "profile"):
        return os.path.expanduser("~")
    if n in ("screenshots",):
        return known_folder("pictures") and os.path.join(known_folder("pictures"), "Screenshots")
    for f in FOLDERS:
        if n in (f.lower(), f.lower().rstrip("s"), f.lower() + "s"):
            for base in (os.path.expanduser("~"), os.environ.get("OneDrive", "")):
                path = os.path.join(base, f) if base else ""
                if path and os.path.isdir(path):
                    return path
            return os.path.join(os.path.expanduser("~"), f)
    return None


def search_roots():
    roots = []
    for f in FOLDERS:
        for base in (os.path.expanduser("~"), os.environ.get("OneDrive", "")):
            p = os.path.join(base, f) if base else ""
            if p and os.path.isdir(p) and p not in roots:
                roots.append(p)
    one = os.environ.get("OneDrive")
    if one and os.path.isdir(one) and one not in roots:
        roots.append(one)
    return roots


def _walk(roots, budget=2.5, max_depth=6):
    """(path, name, is_dir, mtime) for everything under roots, newest folders first,
    giving up after `budget` seconds so a huge folder can't stall the assistant."""
    end = time.monotonic() + budget
    stack = [(r, 0) for r in reversed(roots)]
    seen = set()
    while stack:
        folder, depth = stack.pop()
        if time.monotonic() > end:
            return
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            try:
                is_dir = e.is_dir(follow_symlinks=False)
                mtime = e.stat(follow_symlinks=False).st_mtime
            except OSError:
                continue
            if e.name.startswith((".", "~$")):
                continue
            if is_dir:
                if e.path.lower() in seen or e.name.lower() in SKIP_DIRS:
                    continue
                seen.add(e.path.lower())
                if depth < max_depth:
                    stack.append((e.path, depth + 1))
            yield e.path, e.name, is_dir, mtime


def score(query_words, name, is_dir):
    """How well a file name fits the spoken words (higher is better), or None if it doesn't."""
    stem = name if is_dir else os.path.splitext(name)[0]
    n = _norm(stem)
    words = n.split()
    if not query_words:
        return 0
    joined = " ".join(query_words)
    if n == joined:
        return 100
    hits = sum(1 for w in query_words if w in words or any(x.startswith(w) for x in words)
               or (len(w) > 3 and w in n.replace(" ", "")))
    if hits < len(query_words):
        return None
    return 60 - min(30, len(words) - len(query_words)) + (10 if joined in n else 0)


def find_files(query, kind=None, folder=None, want_dir=False, limit=5, roots=None, budget=2.5):
    """Best matches for a spoken file name: [(path, is_dir)], best first (ties: newest first)."""
    kind = KIND_WORDS.get(kind, kind)
    exts = KINDS.get(kind) if kind else None
    query_words = [w for w in _norm(query).split()
                   if w not in ("the", "my", "a", "file", "folder", "called", "named", "latest", "newest")
                   and KIND_WORDS.get(w, w) != kind]
    if roots is None:
        start = known_folder(folder) if folder else None
        roots = [start] if start else search_roots()
    found = []
    for path, name, is_dir, mtime in _walk(roots, budget):
        if want_dir and not is_dir:
            continue
        if exts and (is_dir or os.path.splitext(name)[1].lower() not in exts):
            continue
        s = score(query_words, name, is_dir)
        if s is not None:
            found.append((s, mtime, path, is_dir))
    found.sort(key=lambda x: (-x[0], -x[1]))
    return [(p, d) for _, _, p, d in found[:limit]]


def _say_name(path):
    return os.path.splitext(os.path.basename(path.rstrip("\\/")))[0]


def find_file(action, speak=None):
    """{"type": "find_file", "query": "tax return", "kind": "pdf", "folder": "documents",
        "then": "open"|"show"|"list"}"""
    query = action.get("query") or ""
    then = action.get("then") or "open"
    hits = find_files(query, action.get("kind"), action.get("folder"),
                      want_dir=bool(action.get("is_folder")))
    if not hits:
        return f"I couldn't find anything called {query}."
    if then == "list":
        return "I found " + ", ".join(_say_name(p) for p, _ in hits[:3]) + "."
    path, is_dir = hits[0]
    if then == "show" and not is_dir:
        subprocess.Popen(["explorer", "/select,", path], creationflags=_NO_WINDOW)
    else:
        os.startfile(path)
    return None


def open_folder(action, speak=None):
    """{"type": "open_folder", "name": "downloads"} (known folders, or any folder by name)"""
    name = action.get("name") or "home"
    path = known_folder(name)
    if path is None:
        hits = find_files(name, want_dir=True)
        if not hits:
            return f"I couldn't find a folder called {name}."
        path = hits[0][0]
    os.startfile(path)
    return None


def newest_file(folder, kind=None):
    exts = KINDS.get(KIND_WORDS.get(kind, kind)) if kind else None
    best = None
    try:
        for e in os.scandir(folder):
            if not e.is_file() or e.name.startswith(".") or e.name.lower() == "desktop.ini":
                continue
            ext = os.path.splitext(e.name)[1].lower()
            if ext in (".crdownload", ".part", ".tmp") or (exts and ext not in exts):
                continue
            m = e.stat().st_mtime
            if best is None or m > best[0]:
                best = (m, e.path)
    except OSError:
        return None
    return best and best[1]


def open_recent(action, speak=None):
    """{"type": "open_recent", "folder": "downloads", "kind": "image", "then": "open"|"show"}"""
    folder = known_folder(action.get("folder") or "downloads")
    if not folder:
        return "I don't know that folder."
    path = newest_file(folder, action.get("kind"))
    if not path:
        return "That folder is empty."
    if (action.get("then") or "open") == "show":
        subprocess.Popen(["explorer", "/select,", path], creationflags=_NO_WINDOW)
    else:
        os.startfile(path)
    return None


# ---------------------------------------------------------------- screenshots
def screenshot(action, speak=None):
    """{"type": "screenshot", "window": false}: saves to Pictures\\Screenshots and copies it.
    "snip": true opens the Snipping Tool's area picker instead."""
    if action.get("snip"):
        press_keys("win+shift+s")
        return None
    from PIL import ImageGrab
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        pass
    bbox = None
    if action.get("window"):
        rect = (ctypes.c_long * 4)()
        if _user32().GetWindowRect(_user32().GetForegroundWindow(), rect):
            bbox = tuple(rect)
    img = ImageGrab.grab(bbox=bbox, all_screens=bbox is None)
    folder = known_folder("screenshots")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"Screenshot {datetime.now():%Y-%m-%d %H%M%S}.png")
    img.save(path)
    return "Screenshot saved in your Pictures folder."


# ---------------------------------------------------------------- system info
class _PowerStatus(ctypes.Structure):
    _fields_ = [("ac", ctypes.c_byte), ("flag", ctypes.c_byte), ("percent", ctypes.c_byte),
                ("saver", ctypes.c_byte), ("seconds", ctypes.c_ulong), ("full", ctypes.c_ulong)]


class _MemStatus(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                ("total_page", ctypes.c_ulonglong), ("avail_page", ctypes.c_ulonglong),
                ("total_virtual", ctypes.c_ulonglong), ("avail_virtual", ctypes.c_ulonglong),
                ("ext", ctypes.c_ulonglong)]


def _cpu_percent(interval=0.3):
    k = _kernel32()

    def times():
        idle, kern, user = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
        k.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user))
        return idle.value, kern.value + user.value  # kernel time includes idle time
    i1, t1 = times()
    time.sleep(interval)
    i2, t2 = times()
    return round(100 * (1 - (i2 - i1) / max(1, t2 - t1)))


def _gb(n):
    return f"{n / 1024 ** 3:.0f}" if n >= 10 * 1024 ** 3 else f"{n / 1024 ** 3:.1f}"


def local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))  # no packet is sent; this just picks the outgoing address
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def describe_uptime(seconds):
    days, rest = divmod(int(seconds), 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    parts = [f"{days} day{'s' * (days != 1)}"] if days else []
    if hours:
        parts.append(f"{hours} hour{'s' * (hours != 1)}")
    if not days:
        parts.append(f"{minutes} minute{'s' * (minutes != 1)}")
    return " and ".join(parts)


def system_info(action, speak=None):
    """{"type": "system_info", "what": "battery"|"cpu"|"memory"|"disk"|"ip"|"uptime"|"all"}"""
    what = (action.get("what") or "all").lower()
    k = _kernel32()
    out = []
    if what in ("battery", "all"):
        ps = _PowerStatus()
        if k.GetSystemPowerStatus(ctypes.byref(ps)) and ps.flag != -128 and ps.percent != -1:
            pct = ps.percent & 0xFF
            out.append(f"Battery is at {pct} percent{', charging' if ps.ac == 1 else ''}.")
        elif what == "battery":
            out.append("This PC doesn't have a battery.")
    if what in ("cpu", "all"):
        out.append(f"The processor is {_cpu_percent()} percent busy.")
    if what in ("memory", "ram", "all"):
        m = _MemStatus()
        m.length = ctypes.sizeof(_MemStatus)
        k.GlobalMemoryStatusEx(ctypes.byref(m))
        out.append(f"{_gb(m.total - m.avail)} of {_gb(m.total)} gigabytes of memory are in use.")
    if what in ("disk", "storage", "all"):
        d = shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
        out.append(f"Drive C has {_gb(d.free)} gigabytes free of {_gb(d.total)}.")
    if what in ("ip", "network"):
        ip = local_ip()
        out.append(f"Your local IP address is {ip}." if ip else "You don't seem to be connected.")
    if what in ("uptime", "all"):
        k.GetTickCount64.restype = ctypes.c_ulonglong
        out.append(f"The PC has been on for {describe_uptime(k.GetTickCount64() / 1000)}.")
    return " ".join(out) or None


# ---------------------------------------------------------------- power
def power(action, speak=None):
    """{"type": "power", "op": "sleep"|"shutdown"|"restart"|"cancel"}. Shut down and restart
    wait a minute first, so "cancel the shutdown" can still stop them."""
    op = (action.get("op") or "").lower()
    if op == "cancel":
        subprocess.run(["shutdown", "/a"], creationflags=_NO_WINDOW, capture_output=True)
        return "Okay, cancelled."
    if not getattr(config, "ALLOW_POWER", True):
        return "Turning the PC off is switched off in the settings."
    if op in ("shutdown", "restart"):
        subprocess.run(["shutdown", "/s" if op == "shutdown" else "/r", "/t", "60"],
                       creationflags=_NO_WINDOW, capture_output=True)
        word = "Shutting down" if op == "shutdown" else "Restarting"
        return f"{word} in one minute. Say cancel the shutdown to stop it."
    if op == "sleep":
        def go():
            time.sleep(2)  # let the reply finish first
            ctypes.windll.powrprof.SetSuspendState(False, False, False)
        threading.Thread(target=go, daemon=True).start()
        return None
    return None


HANDLERS = {
    "window": window, "list_windows": list_windows, "set_volume": set_volume,
    "get_volume": get_volume, "brightness": brightness, "dark_mode": dark_mode, "radio": radio,
    "open_settings": open_settings, "copy_text": copy_text, "type_text": type_text, "keys": keys,
    "find_file": find_file, "open_folder": open_folder, "open_recent": open_recent,
    "screenshot": screenshot, "system_info": system_info, "power": power,
}
