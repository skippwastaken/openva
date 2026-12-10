"""Which Windows voice the assistant speaks with, and remembering your pick.

Your choice is saved to settings.json in this folder (picked in picker.py, or from the tray
icon's "Change voice..." item). The speaking thread checks that file before each reply,
so a new voice is used straight away without restarting.

Windows keeps voices in two places: the classic "Desktop" voices every SAPI program sees, and
the newer OneCore voices used by Narrator (and added under Settings > Time & language > Speech).
Both are listed here.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(HERE, "settings.json")

ONECORE = r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices"

# Windows language ids (hex, as SAPI gives them) -> short names for the picker.
LANGUAGES = {
    "409": "English (US)", "809": "English (UK)", "c09": "English (Australia)",
    "1009": "English (Canada)", "4009": "English (India)", "1809": "English (Ireland)",
    "40c": "French", "c0c": "French (Canada)", "407": "German", "410": "Italian",
    "c0a": "Spanish", "80a": "Spanish (Mexico)", "416": "Portuguese (Brazil)",
    "816": "Portuguese", "413": "Dutch", "411": "Japanese", "412": "Korean",
    "804": "Chinese (Simplified)", "404": "Chinese (Traditional)", "419": "Russian",
    "415": "Polish", "41d": "Swedish", "414": "Norwegian", "406": "Danish", "40b": "Finnish",
}


# ---------- Settings ----------
def load():
    """The saved settings, or {} if none (first launch) or the file is unreadable."""
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(**changes):
    data = load()
    data.update(changes)
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, SETTINGS_FILE)  # never leave a half-written file for the speaker to read
    return data


def has_choice():
    """True once a voice has been picked (or the picker was closed), so it isn't shown again."""
    return "voice" in load()


def _mtime():
    try:
        return os.stat(SETTINGS_FILE).st_mtime_ns
    except OSError:
        return None


# ---------- Listing voices ----------
def _describe(token, kind):
    def attr(name):
        try:
            return token.GetAttribute(name) or ""
        except Exception:
            return ""
    name = attr("Name") or token.GetDescription()
    lang = attr("Language").split(";")[0].lower()
    short = name.replace("Microsoft ", "").replace(" Desktop", "")
    short = short.split(" - ")[0].strip() or name
    return {
        "id": token.Id,
        "name": short,
        "full_name": name,
        "gender": attr("Gender").lower(),
        "language": LANGUAGES.get(lang, ""),
        "english": lang.endswith("09"),  # every English variant ends in 09
        "kind": kind,  # "classic" (Desktop SAPI) or "modern" (OneCore)
        "token": token,
    }


def list_voices(sapi_voice=None):
    """Every voice this PC can speak with, English first. Each is a dict (see _describe).
    Needs Windows; pass an existing SAPI.SpVoice to reuse it."""
    import comtypes.client
    voice = sapi_voice or comtypes.client.CreateObject("SAPI.SpVoice")
    found = []
    try:
        tokens = voice.GetVoices()
        found += [_describe(tokens.Item(i), "classic") for i in range(tokens.Count)]
    except Exception:
        pass
    try:
        cat = comtypes.client.CreateObject("SAPI.SpObjectTokenCategory")
        cat.SetId(ONECORE, False)
        tokens = cat.EnumerateTokens()
        found += [_describe(tokens.Item(i), "modern") for i in range(tokens.Count)]
    except Exception:
        pass  # older Windows, or no OneCore voices: the classic ones are enough
    return sort_voices(found)


def sort_voices(voices):
    """English first, then by name. When a voice comes in both kinds (Windows has David and Zira
    as classic and newer voices), only the newer one is listed, with the classic one kept as
    its fallback in case this PC can't speak with it."""
    out, by_name = [], {}
    for v in sorted(voices, key=lambda v: (not v["english"], v["name"], v["kind"] != "modern")):
        key = (v["name"], v["language"])
        if v["id"] in {o["id"] for o in out}:
            continue
        if key in by_name:
            by_name[key].setdefault("fallback", v)
            continue
        by_name[key] = v
        out.append(v)
    return out


def find(voices, voice_id):
    """The voice with this id, also when it was saved as the fallback (classic) twin."""
    if not voice_id:
        return None
    for v in voices:
        if v["id"] == voice_id or v.get("fallback", {}).get("id") == voice_id:
            return v
    return None


def set_voice(sapi_voice, v):
    """Make an SAPI.SpVoice use voice v (a dict from list_voices), trying its classic twin if the
    newer one won't load. Raises if neither works."""
    try:
        sapi_voice.Voice = v["token"]
    except Exception:
        if not v.get("fallback"):
            raise
        sapi_voice.Voice = v["fallback"]["token"]


def use(sapi_voice, voice_id):
    """Switch an SAPI.SpVoice to the voice with this id. Returns False if it isn't installed
    any more (the voice then stays as it was)."""
    if not voice_id:
        return False
    v = find(list_voices(sapi_voice), voice_id)
    if v is None:
        return False
    try:
        set_voice(sapi_voice, v)
        return True
    except Exception:
        return False


class Follower:
    """Keeps an SAPI voice in step with settings.json. Call refresh() before speaking:
    it only reads the file when it has changed, so it costs one stat() per reply."""

    def __init__(self, sapi_voice, default_rate):
        self.voice = sapi_voice
        self.default_rate = default_rate
        self._seen = object()

    def refresh(self):
        m = _mtime()
        if m == self._seen:
            return
        self._seen = m
        s = load()
        use(self.voice, s.get("voice"))
        rate = s.get("rate", self.default_rate)
        try:
            self.voice.Rate = max(-10, min(10, int(rate)))
        except Exception:
            pass


def open_picker(first_run=False):
    """Open the voice picker (picker.py) in its own process, so it never holds up listening
    or speaking."""
    import subprocess
    import sys
    exe = sys.executable
    windowless = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(windowless):  # no console window flashing up behind it
        exe = windowless
    args = [exe, os.path.join(HERE, "picker.py")] + (["--first-run"] if first_run else [])
    try:
        return subprocess.Popen(args, cwd=HERE)
    except Exception as e:
        print(f"(Couldn't open the voice picker: {e})")
