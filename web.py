"""Media and the web: what's playing, playing a video on YouTube, the weather, and looking
things up online (news, scores, prices, opening hours...) with a quick web search.

Every handler takes the action dict from Claude and returns a sentence to speak, or None.
"""
import json
import os
import re
import subprocess
import urllib.parse
import urllib.request
import webbrowser

import config

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) OpenVA", "Accept-Language": "en"}


def _get(url, timeout=5):
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


# ---------------------------------------------------------------- now playing
def describe_playing(windows):
    """What's playing, from window titles: Spotify shows "Artist - Song" while playing;
    browser tabs show "Song - YouTube". Returns a sentence, or None."""
    for _, title, proc in windows:
        if proc.lower() == "spotify" and " - " in title:
            artist, song = title.split(" - ", 1)
            return f"This is {song.strip()} by {artist.strip()}."
    for _, title, proc in windows:
        m = re.match(r"^(?:\(\d+\) )?(.+?) - YouTube(?: Music)?\b", title)
        if m:
            return f"On YouTube: {m.group(1).strip()}."
    for _, title, proc in windows:
        if proc.lower() == "spotify":
            return "Spotify is paused."
    return None


def now_playing(action=None, speak=None):
    import pc
    return describe_playing(pc.top_windows()) or "I can't tell what's playing."


# ---------------------------------------------------------------- YouTube
def first_video_id(html):
    m = re.search(r'"videoId":"([\w-]{11})"', html)
    return m.group(1) if m else None


def play_youtube(action, speak=None):
    """{"type": "play_youtube", "query": "lofi hip hop"}: opens the top result, playing."""
    query = action.get("query", "")
    search = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query)
    try:
        vid = first_video_id(_get(search, timeout=4))
    except OSError:
        vid = None
    webbrowser.open(f"https://www.youtube.com/watch?v={vid}" if vid else search)
    return None


# ---------------------------------------------------------------- weather
_FAHRENHEIT_COUNTRIES = {"united states of america", "united states", "usa", "liberia",
                         "bahamas", "belize", "cayman islands", "palau"}


def use_fahrenheit(data):
    unit = getattr(config, "TEMPERATURE_UNIT", "auto").upper()
    if unit in ("C", "F"):
        return unit == "F"
    try:
        country = data["nearest_area"][0]["country"][0]["value"].lower()
    except (KeyError, IndexError, TypeError):
        return False
    return country in _FAHRENHEIT_COUNTRIES


def describe_weather(data, when="now", place=""):
    """A spoken sentence from wttr.in's JSON (format=j1)."""
    f = use_fahrenheit(data)
    t = deg = "F" if f else "C"
    where = f" in {place}" if place else ""
    if when in ("tomorrow", "today") or when.startswith("tomorrow"):
        day = data["weather"][1 if when.startswith("tomorrow") else 0]
        noon = day["hourly"][len(day["hourly"]) // 2]
        desc = noon["weatherDesc"][0]["value"].strip().lower()
        rain = max(int(h.get("chanceofrain", 0)) for h in day["hourly"])
        out = (f"{when.capitalize()}{where}: {desc}, high of {day['maxtemp' + t]} and low of "
               f"{day['mintemp' + t]} degrees {deg}.")
        if rain >= 30:
            out += f" {rain} percent chance of rain."
        return out
    cur = data["current_condition"][0]
    desc = cur["weatherDesc"][0]["value"].strip().lower()
    out = f"It's {cur['temp_' + t]} degrees {deg} and {desc}{where}"
    if abs(int(cur["FeelsLike" + t]) - int(cur["temp_" + t])) >= 3:
        out += f", feels like {cur['FeelsLike' + t]}"
    today = data["weather"][0]
    return out + f". Today's high is {today['maxtemp' + t]}."


def weather(action, speak=None):
    """{"type": "weather", "place": "" (here), "when": "now"|"today"|"tomorrow"}"""
    place = (action.get("place") or getattr(config, "WEATHER_PLACE", "") or "").strip()
    try:
        data = json.loads(_get("https://wttr.in/" + urllib.parse.quote(place) + "?format=j1", timeout=6))
        return describe_weather(data, (action.get("when") or "now").lower(), action.get("place") or "")
    except (OSError, ValueError, KeyError, IndexError):
        return "I couldn't get the weather right now."


# ---------------------------------------------------------------- web look-ups
LOOKUP_PROMPT = """You answer a question that was asked out loud, using web search.
Search once (twice at most), then answer in one or two short spoken sentences: the answer
first, no preamble, no markdown, no links, no lists. Say numbers and dates the way a person
would say them. If the results don't answer it, say so briefly."""


def look_up(action, speak=None):
    """{"type": "look_up", "question": "..."}: anything that needs today's information."""
    from brain import find_claude
    question = action.get("question", "")
    exe = find_claude()
    if not exe or not question:
        webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(question))
        return "I opened a search for that."
    cmd = [exe, "-p", "--output-format", "json", "--model", getattr(config, "LOOKUP_MODEL", "haiku"),
           "--system-prompt", LOOKUP_PROMPT,
           "--tools", "WebSearch,WebFetch", "--allowedTools", "WebSearch,WebFetch",
           "--permission-mode", "dontAsk", "--strict-mcp-config", "--max-turns", "6",
           "--no-session-persistence"]
    workdir = os.path.join(os.environ.get("TEMP", "/tmp"), "voice-assistant-lookup")
    os.makedirs(workdir, exist_ok=True)
    try:
        r = subprocess.run(cmd, input=question, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60, cwd=workdir, creationflags=_NO_WINDOW,
                           env=dict(os.environ, MAX_THINKING_TOKENS="0"))
        answer = str(json.loads(r.stdout).get("result") or "").strip()
    except (subprocess.SubprocessError, ValueError, OSError):
        answer = ""
    if not answer:
        webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(question))
        return "I couldn't find that quickly, so I opened a search."
    return answer


HANDLERS = {"now_playing": now_playing, "play_youtube": play_youtube, "weather": weather,
            "look_up": look_up}
