"""Playing a song, artist or album on Spotify by name, even when speech-to-text misheard it.

"Play Sensimilla by 100 gecs" often arrives as "play a sense of mila by 100 gax". Claude fixes
what it recognises and sends both its guess and the words as heard:

    {"type": "play_music", "track": "Sensimilla", "artist": "100 gecs",
     "heard": "a sense of mila by 100 gax"}

Here we then
  1. search in the Spotify app itself (it knows new songs that other searches miss) and read
     the results from its window, trying Claude's names, then the words as heard;
  2. pick the result that looks or sounds most like what was said; if none is close, ask a
     music catalogue for the right spelling, and finally go through the artist's songs;
  3. press that result's own Play button (opening a song's link only shows its page);
  4. read Spotify's window title ("100 gecs - Sensimilla") to check it really is playing,
     and only then say so. If it isn't, say what happened instead.

The matching and parsing is tested in tests/test_music.py without network or Windows.
"""
import ctypes
import difflib
import html as htmllib
import json
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
       "Accept-Language": "en-US,en;q=0.9"}
KINDS = ("track", "artist", "album", "playlist")


def _get(url, timeout=5):
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


# ---------------------------------------------------------------- sounding alike
_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
          "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
          "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
          "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
          "seventy": 70, "eighty": 80, "ninety": 90}


def _numbers_to_digits(words):
    """['one', 'hundred', 'gecs'] -> ['100', 'gecs'] (only plain counting numbers)."""
    out, n, have = [], 0, False
    for w in words + [None]:
        if w in _UNITS:
            n, have = n + _UNITS[w], True
        elif w in ("hundred", "thousand") and have:
            n, have = n * (100 if w == "hundred" else 1000), True
        else:
            if have:
                out.append(str(n))
            n, have = 0, False
            if w is not None:
                out.append(w)
    return out


def normalize(text):
    """'One Hundred Gecs!' -> '100 gecs'; '$' becomes 's' (as in 'Ke$ha'), '&' becomes 'and'."""
    text = (text or "").lower().replace("$", "s").replace("&", " and ").replace("'", "")
    words = "".join(c if c.isalnum() else " " for c in text).split()
    return " ".join(_numbers_to_digits(words))


_SOUNDS = [("ph", "f"), ("ck", "k"), ("sch", "sk"), ("sh", "x"), ("ch", "x"), ("th", "t"),
           ("wh", "w"), ("gh", "g"), ("kn", "n"), ("qu", "kw"), ("q", "k"), ("x", "ks"),
           ("z", "s"), ("v", "f"), ("dg", "j")]


def phonetic(text):
    """A rough key for how words sound, so 'cinta mela' and 'sensimilla' come out close:
    spelling differences that sound the same are folded together, vowels after the first
    sound are dropped and doubled letters are collapsed. Digits are kept as they are."""
    s = normalize(text).replace(" ", "")
    s = re.sub(r"c(?=[eiy])", "s", s)
    s = s.replace("c", "k")
    for a, b in _SOUNDS:
        s = s.replace(a, b)
    if not s:
        return ""
    head, tail = s[0], re.sub(r"[aeiouyhw]", "", s[1:])
    key = head + tail
    return re.sub(r"([a-z])\1+", r"\1", key)


def similarity(a, b):
    """0..1: how alike two names look or sound. 'cinta mela' vs 'Sensimilla' is about 0.8."""
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    spelled = difflib.SequenceMatcher(None, na.replace(" ", ""), nb.replace(" ", "")).ratio()
    pa, pb = phonetic(na), phonetic(nb)
    sounded = difflib.SequenceMatcher(None, pa, pb).ratio() if pa and pb else 0.0
    return max(spelled, 0.9 * sounded)


def _clean_title(title):
    """'Sensimilla (from GTAVI: The Album) - Remastered 2011' -> 'Sensimilla'."""
    title = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", "", title or "")
    return re.sub(r"\s+-\s+.*(?:remaster|version|edit|mix|live|from).*$", "", title, flags=re.I).strip()


def split_heard(heard):
    """'play a sense of mila by 100 gax on spotify' -> ('a sense of mila', '100 gax')."""
    t = normalize(heard)
    t = re.sub(r"^(?:(?:can you |could you |please )?(?:open spotify and )?(?:play|put on|queue)\s+)", "", t)
    t = re.sub(r"\s+(?:on|in|from|using) spotify$", "", t)
    t = re.sub(r"^(?:the song |the track |song |track )", "", t)
    if " by " in t:
        track, artist = t.rsplit(" by ", 1)
        return track.strip(), artist.strip()
    return t.strip(), ""


def score(cand, track="", artist="", heard=""):
    """How well a catalogue entry {"track", "artist"} fits the request, 0..1. Claude's guess
    and the words as heard are both tried; the better fit counts."""
    tries = [(track, artist)]
    if heard:
        heard_track, heard_artist = split_heard(heard)
        tries.append((heard_track, heard_artist))
        bare = re.sub(r"^(?:a|an|the) ", "", heard_track)  # "a sense of mila": the "a" may be noise
        if bare != heard_track:
            tries.append((bare, heard_artist))
    best = 0.0
    for t, a in tries:
        if not (t or a):
            continue
        parts = []
        if t and cand.get("track"):
            parts.append((0.6, similarity(t, _clean_title(cand["track"]))))
        if a and cand.get("artist"):
            parts.append((0.4 if t else 1.0, max(similarity(a, x) for x in _artists(cand["artist"]))))
        if parts:
            weight = sum(w for w, _ in parts)
            best = max(best, sum(w * s for w, s in parts) / weight)
    return best


def _artists(field):
    """'100 gecs, Skrillex & Fall Out Boy' -> ['100 gecs, Skrillex & Fall Out Boy', '100 gecs', ...]."""
    names = [n.strip() for n in re.split(r",|&| x | feat\.? | and ", field or "") if n.strip()]
    return [field] + names


def best_match(cands, track="", artist="", heard=""):
    """(score, candidate) for the best fitting entry, or (0, None)."""
    scored = [(score(c, track, artist, heard), i, c) for i, c in enumerate(cands)]
    if not scored:
        return 0.0, None
    s, _, c = max(scored, key=lambda x: (x[0], -x[1]))  # earlier (more popular) wins ties
    return s, c


# ---------------------------------------------------------------- the catalogue
def catalogue_search(term, kind="track", limit=25):
    """Apple's free music search. Returns [{"track", "artist", "album"}] (no network: [])."""
    entity = {"track": "song", "artist": "musicArtist", "album": "album"}[kind]
    url = ("https://itunes.apple.com/search?media=music&entity=" + entity + "&limit=" + str(limit)
           + "&term=" + urllib.parse.quote_plus(term))
    try:
        data = json.loads(_get(url, timeout=4))
    except (OSError, ValueError):
        return []
    out = []
    for r in data.get("results", []):
        out.append({"track": r.get("trackName", "") if kind == "track" else "",
                    "artist": r.get("artistName", ""),
                    "album": r.get("collectionName", "") if kind != "artist" else ""})
    if kind == "album":
        for c in out:
            c["track"] = c["album"]  # score albums by their name
    return out


def _parallel(funcs):
    results = [None] * len(funcs)

    def run(i, f):
        try:
            results[i] = f()
        except Exception as e:  # one failed search mustn't stop the others
            print(f"(music search failed: {e!r})")
            results[i] = []
    threads = [threading.Thread(target=run, args=(i, f), daemon=True) for i, f in enumerate(funcs)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(8)
    return [r or [] for r in results]


def resolve(track="", artist="", heard="", kind="track"):
    """The real names for a spoken request: (score, {"track", "artist", "album"}) or (0, None)."""
    queries = []
    if kind == "artist":
        queries = [artist or heard]
        if heard and heard != artist:
            queries.append(split_heard(heard)[0])
    else:
        queries.append(f"{track} {artist}".strip())
        heard_track, heard_artist = split_heard(heard) if heard else ("", "")
        if heard_track and normalize(f"{heard_track} {heard_artist}") != normalize(queries[0]):
            queries.append(f"{heard_track} {heard_artist}".strip())
        if artist:  # the artist's own songs, for when the title was badly misheard
            queries.append(artist)
    queries = [q for i, q in enumerate(queries) if q and q not in queries[:i]]
    found = _parallel([lambda q=q: catalogue_search(q, kind, 50 if q == artist else 25)
                       for q in queries])
    cands = [c for batch in found for c in batch]
    if kind == "artist":
        return best_match(cands, "", artist, heard)
    return best_match(cands, track, artist, heard)


# ---------------------------------------------------------------- Spotify's own search
# Spotify's desktop app has the best search for its own songs (iTunes and web searches miss
# new ones), and it lets us read the results through UI Automation: search results are a
# DataGrid named "Search results" with one DataItem per result, named after its title. Inside
# each: a Hyperlink with the title, Hyperlinks for the artists, a text whose words say the
# type ("Explicit Song • 100 gecs", or "Song More options for ...") and a Button "Play" or
# "Play <title>". A track link (spotify:track:...) only shows the page and doesn't play, so
# we press the row's own Play button instead. The "Songs" filter chip lists 20 songs, each row
# one DataItem with a Button "Play <title> by <artists>". Spotify always shows some results,
# even for nonsense, so every result is scored and a poor best match is not played.
ROW_TYPES = ("song", "single", "album", "artist", "playlist", "podcast", "episode", "show",
             "audiobook", "profile", "ep", "compilation")


def _row_type(text):
    """'Explicit Song • 100 gecs' -> 'song'; 'Song More options for X' -> 'song'."""
    t = re.sub(r"^(?:explicit|lyrics match|e)\s+", "", (text or "").strip().lower())
    before = t.split("•", 1)[0].split()
    if "•" in t and before and before[-1] in ROW_TYPES:
        return before[-1]
    first = t.split()[0] if t.split() else ""
    return first if first in ROW_TYPES else ""


def parse_row(title, parts):
    """One search result. title: the row's name. parts: [(control_type, name)] of everything
    inside it, in order. Returns {"title", "artists", "type", "lyrics", "play"} where "play" is
    the index in parts of the row's Play button (None if it has none)."""
    row = {"title": (title or "").strip(), "artists": [], "type": "", "lyrics": False, "play": None}
    texts = []
    for i, (ctype, name) in enumerate(parts):
        n = (name or "").strip()
        low = n.lower()
        if not n:
            continue
        if ctype == "Button" and (low == "play" or low.startswith("play ")):
            if row["play"] is None:
                row["play"] = i
        elif ctype == "Hyperlink":
            if normalize(n) != normalize(row["title"]) and n not in row["artists"]:
                row["artists"].append(n)
        elif ctype in ("DataItem", "Text", "Group"):
            if "lyrics match" in low:
                row["lyrics"] = True
            row["type"] = row["type"] or _row_type(n)
            texts.append(n)
    # In the "Songs" list a row's name is everything in it ("1 Play Sensimilla by 100 gecs
    # Sensimilla Explicit 100 gecs ... 3:46"), but its button says "Play <title> by <artists>".
    if row["play"] is not None:
        button = parts[row["play"]][1].strip()
        links = [n.strip() for c, n in parts if c == "Hyperlink" and n and n.strip()]
        for link in links:
            if button.lower().startswith(f"play {link.lower()} by "):
                by = button[len(f"play {link} by "):]
                row["title"] = link
                row["artists"] = [a.strip() for a in by.split(",") if a.strip()]
                break
    if not row["artists"]:  # no artist links: take them from "Explicit Song • 100 gecs"
        for t in texts:
            if "•" in t:
                names = t.split("•", 1)[1]
                row["artists"] = [a.strip() for a in names.split(",") if a.strip()]
                break
    return row


def parse_library_item(title, parts):
    """One entry of Your Library: {"title", "artists" (the owner), "type", "lyrics", "play"}."""
    title = (title or "").strip()
    row = {"title": title, "artists": [], "type": "", "lyrics": False, "play": None}
    for i, (ctype, name) in enumerate(parts):
        n = (name or "").strip()
        if ctype != "Button" or not n:
            continue
        if n.lower() == f"play {title.lower()}":
            row["play"] = i
        elif n.lower().startswith(title.lower()) and "•" in n:
            info = n[len(title):].strip()  # "Pinned Playlist • max (ine)"
            info = re.sub(r"^pinned\s+", "", info, flags=re.I)
            row["type"] = _row_type(info) or ("playlist" if "playlist" in info.lower() else "")
            owner = info.split("•", 1)[1].strip()
            row["artists"] = [re.sub(r"^made for\s+", "", owner, flags=re.I)] if owner else []
    if title.lower() == "liked songs":
        row["type"] = "playlist"
    return row


ARTIST_MATCH = 0.7  # how alike a named artist and a result's artist must at least be
TRACK_MATCH = 0.7   # and the song's title ("young man" is not "Burning Man": 0.67)


_NAME_FILLER = {"my", "the", "a", "an", "playlist", "album", "spotify", "on", "from", "please"}


def name_match(said, name):
    """How well a spoken playlist/album name fits a real one, 0..1. Playlists often have long
    names, so "my mega playlist" fits "the mega playlist of all of my songs that I really
    like": every word said (apart from filler) is in the name."""
    words = [w for w in normalize(said).split() if w not in _NAME_FILLER]
    if not words:
        return 0.0
    target = normalize(name).split()
    best = similarity(" ".join(words), name)
    if all(any(similarity(w, t) >= 0.85 for t in target) for w in words):
        best = max(best, 0.9 if len(words) < len(target) else 0.97)
    return best


def is_exact_album(row, names, heard=""):
    """An album named exactly what was said ("play Nervous Young Man"): Max wants the album
    then, not a song with a similar name."""
    if row.get("type") not in ("album", "ep", "compilation"):
        return False
    said = [t for t in (names.get("track", ""), split_heard(heard)[0] if heard else "") if t]
    if not any(normalize(t) == normalize(_clean_title(row["title"]) or row["title"]) for t in said):
        return False
    wanted = [a for a in (names.get("artist", ""), split_heard(heard)[1] if heard else "") if a]
    got = [g for a in row["artists"] for g in _artists(a)]
    return not wanted or (got and max(similarity(w, g) for w in wanted for g in got) >= ARTIST_MATCH)


def row_score(row, names, heard="", kind="track"):
    """How well a search result fits what was asked, 0..1 (1.05 for an exact album)."""
    if kind == "playlist":
        if row["type"] not in ("playlist", ""):
            return 0.0
        said = [t for t in (names.get("track", ""), heard) if t]
        return max(name_match(t, row["title"]) for t in said) if said else 0.0
    if kind == "track" and is_exact_album(row, names, heard):
        return 1.05
    if kind == "artist":
        if row["type"] != "artist":
            return 0.0
        tries = [names.get("artist", "")] + ([split_heard(heard)[1] or split_heard(heard)[0]] if heard else [])
        return max(similarity(t, row["title"]) for t in tries if t) if any(tries) else 0.0
    wanted = [a for a in (names.get("artist", ""), split_heard(heard)[1] if heard else "") if a]
    if wanted:  # an artist was named: a song by someone else never counts
        got = [g for a in row["artists"] for g in _artists(a)]
        if not got or max(similarity(w, g) for w in wanted for g in got) < ARTIST_MATCH:
            return 0.0
    titles = [t for t in (names.get("track", ""),) if t]
    if heard:
        t = split_heard(heard)[0]
        titles += [t, re.sub(r"^(?:a|an|the) ", "", t)]
    if titles and kind == "track":  # a song with a different name never counts either
        got = _clean_title(row["title"]) or row["title"]
        if max(similarity(t, got) for t in titles if t) < TRACK_MATCH:
            return 0.0
    cand = {"track": row["title"], "artist": ", ".join(row["artists"])}
    s = score(cand, names.get("track", ""), names.get("artist", ""), heard)
    if kind == "album":
        return s if row["type"] in ("album", "single", "ep", "compilation") else 0.0
    if row["type"] not in ("song", "single", ""):
        return 0.0  # an artist, playlist, podcast...: not a song
    if row["type"] == "single":
        s -= 0.03  # the song itself beats its single release
    if _clean_title(row["title"]) != row["title"].strip() and \
            _clean_title(names.get("track", "")) == names.get("track", "").strip():
        s -= 0.04  # "Sensimilla" beats "Sensimilla (from GTAVI: The Album)" unless asked for
    if row["lyrics"]:
        s -= 0.1   # only the lyrics matched what was said
    return s


def choose(rows, names, heard="", kind="track"):
    """(score, row) for the best result with a Play button, or (0, None). Earlier rows win ties."""
    best = (0.0, None)
    for row in rows:
        if row.get("play") is None:
            continue
        s = row_score(row, names, heard, kind)
        if s > best[0] + 1e-9:
            best = (s, row)
    return best


def search_uri(query):
    """spotify:search:... with spaces as %20 (a '+' or space keeps only the first word)."""
    return "spotify:search:" + urllib.parse.quote(" ".join(query.split()), safe="")


class SpotifyApp:
    """The Spotify desktop app, driven through its search page (Windows, pywinauto)."""

    def __init__(self, windows=None, open_uri=None):
        self._windows = windows or _windows
        self._open = open_uri or _open
        self._rows = []  # (row, element list) from the last read

    def hwnd(self):
        for hwnd, _, proc in self._windows():
            if proc.lower() == "spotify":
                return hwnd
        return None

    def ensure_open(self, seconds=12):
        if self.hwnd():
            return True
        self._open("spotify:")
        return _wait_until(lambda: self.hwnd() is not None, seconds) and (time.sleep(2) or True)

    def remember_focus(self):
        """Note the window the user is in, and whether Spotify was out of sight, because
        opening a spotify: link brings Spotify to the front."""
        try:
            u = ctypes.windll.user32
            self._front = u.GetForegroundWindow()
            hwnd = self.hwnd()
            self._spotify_hidden = bool(hwnd) and bool(u.IsIconic(hwnd))
        except Exception:
            self._front, self._spotify_hidden = None, False

    def restore_focus(self):
        """Give the focus back to the window the user was in (no mouse movement). Spotify
        can take the focus a moment late, so check and try again."""
        front = getattr(self, "_front", None)
        hwnd = self.hwnd()
        if not front or front == hwnd:
            return
        try:
            import pc
            u = ctypes.windll.user32
            if self._spotify_hidden and hwnd:
                u.ShowWindow(hwnd, 6)  # minimize it again
            for _ in range(3):
                pc._focus(front)
                time.sleep(0.3)
                if u.GetForegroundWindow() == front:
                    break
        except Exception as e:
            print(f"(Couldn't give the focus back: {e!r})")

    def now_playing(self):
        return playing_title(self._windows())

    def _grid(self):
        from pywinauto import Desktop
        hwnd = self.hwnd()
        if not hwnd:
            return None, None
        win = Desktop(backend="uia").window(handle=hwnd)
        for g in win.descendants(control_type="DataGrid"):
            name = (g.element_info.name or "").lower()
            if "search results" in name or name.startswith("all songs for"):
                return win, g
        return win, None

    def read(self, tries=3):
        """The rows of the search results Spotify shows now. Spotify redraws while results
        arrive, and an element that vanishes mid-read raises (KeyError(None) in pywinauto), so
        a row that fails is skipped and a failed read is tried again."""
        for attempt in range(tries):
            try:
                _, grid = self._grid()
                if grid is None:
                    return []
                items = grid.children()
            except Exception as e:  # the window went away, or it's being redrawn
                if attempt == tries - 1:
                    print(f"(Couldn't read Spotify's search results: {e!r})")
                    return []
                time.sleep(0.4)
                continue
            out, failed = [], 0
            for item in items:
                try:
                    if item.element_info.control_type != "DataItem":
                        continue
                    elems = item.descendants()
                    parts = [(e.element_info.control_type, e.element_info.name) for e in elems]
                    out.append((parse_row(item.element_info.name, parts), elems))
                except Exception:
                    failed += 1
            if failed and attempt < tries - 1:
                time.sleep(0.4)  # still drawing: read it again
                continue
            self._rows = out
            return [r for r, _ in out]
        return []

    def _read_new(self, before, seconds=5.0):
        """Wait for the results to change from `before` (Spotify loads them in a moment)."""
        sig = lambda rows: [(r["title"], tuple(r["artists"])) for r in rows]
        old, rows = sig(before), []
        end = time.monotonic() + seconds
        settle = time.monotonic() + 1.5
        while time.monotonic() < end:
            rows = self.read()
            if rows and (sig(rows) != old or (time.monotonic() > settle and old)):
                time.sleep(0.3)  # let the rest of the list arrive
                return self.read() or rows
            time.sleep(0.25)
        return rows

    def library(self):
        """The playlists, albums and artists in Your Library (the left sidebar). Each is a
        DataItem holding a Button "<name> [Pinned ]Playlist • <owner>" and a Button
        "Play <name>"."""
        try:
            from pywinauto import Desktop
            hwnd = self.hwnd()
            if not hwnd:
                return []
            win = Desktop(backend="uia").window(handle=hwnd)
            grid = next((g for g in win.descendants(control_type="DataGrid")
                         if (g.element_info.name or "").strip().lower() == "your library"), None)
            if grid is None:
                return []
            out = []
            for item in grid.children():
                try:
                    if item.element_info.control_type != "DataItem":
                        continue
                    elems = item.descendants()
                    parts = [(e.element_info.control_type, e.element_info.name) for e in elems]
                    out.append((parse_library_item(item.element_info.name, parts), elems))
                except Exception:
                    continue
        except Exception as e:
            print(f"(Couldn't read Your Library: {e!r})")
            return []
        self._rows = out
        return [r for r, _ in out]

    def search(self, query):
        # what's on screen now, so old results aren't taken for the new ones
        before = [r for r, _ in self._rows] if self._rows else self.read()
        self._open(search_uri(query))
        return self._read_new(before)

    def show_only_songs(self):
        """Press the "Songs" filter above the results, for a longer list of songs."""
        before = [r for r, _ in self._rows]
        try:
            win, _ = self._grid()
            # The filter chips are ListItems; "Songs" has an automation id ending in
            # "-option-tracks" (Your Library has ListItems with the same names, so not by name).
            for chip in win.descendants(control_type="ListItem") if win else []:
                if (chip.element_info.automation_id or "").endswith("-option-tracks"):
                    _invoke(chip)
                    return self._read_new(before, 4.0)
        except Exception as e:
            print(f"(Couldn't filter Spotify's results: {e!r})")
        return []

    def press_play(self, row):
        for r, elems in self._rows:
            if r is row or (r["title"], r["artists"]) == (row["title"], row["artists"]):
                if r["play"] is not None and r["play"] < len(elems):
                    return _invoke(elems[r["play"]])
        return False


def _invoke(element):
    """Press a control through UI Automation. Never with a real click: that would move the
    user's mouse."""
    try:
        element.invoke()
        return True
    except Exception:
        try:
            element.select()
            return True
        except Exception:
            return False


# ---------------------------------------------------------------- playing and checking
def playing_title(windows):
    """What Spotify's window says is playing, "Artist - Song", or "" if paused/closed."""
    for _, title, proc in windows:
        if proc.lower() == "spotify" and " - " in title:
            return title
    return ""


def is_playing(title, names, kind="track"):
    """Does Spotify's window title ("100 gecs - Sensimilla") show what we asked for?"""
    if " - " not in title:
        return False
    artist, song = title.split(" - ", 1)
    want_artist = names.get("artist", "")
    artist_ok = not want_artist or \
        max(similarity(a, x) for a in _artists(want_artist) for x in _artists(artist)) >= 0.8
    if kind != "track":  # an artist or album: any of their songs counts
        return artist_ok
    want, got = names.get("track", ""), song
    return artist_ok and max(similarity(want, got),
                             similarity(_clean_title(want), _clean_title(got))) >= 0.8


def _windows():
    import pc
    return pc.top_windows()


def _open(uri):
    subprocess.Popen(["cmd", "/c", "start", "", uri], creationflags=_NO_WINDOW,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _wait_until(check, seconds, step=0.25):
    end = time.monotonic() + seconds
    while True:
        if check():
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(step)


def describe(names, kind="track"):
    if kind == "playlist":
        return f"the playlist {names.get('track', '')}".strip()
    if kind == "album" and names.get("track"):
        by = f" by {names['artist']}" if names.get("artist") else ""
        return f"the album {names['track']}{by}"
    if kind == "artist" or not names.get("track"):
        return names.get("artist", "")
    if names.get("artist"):
        return f"{names['track']} by {names['artist']}"
    return names["track"]


def _doing(text):
    try:
        import status
        status.set_activity(text)
    except Exception:
        pass


def fix_actions(user_text, todo):
    """When the user named Spotify, a song must never go to YouTube instead."""
    said = normalize(user_text)
    if "spotify" not in said.split() or "youtube" in said.split():
        return todo
    out = []
    for a in todo:
        if a.get("type") == "play_youtube":
            a = {"type": "play_music", "heard": user_text}
        out.append(a)
    return out


GOOD = 0.8    # a result this close is taken straight away
ENOUGH = 0.7  # the best result must be at least this close to be played


def find(spotify, names, heard="", kind="track", resolve=resolve):
    """Search Spotify a few ways until a result fits. Returns (score, row); the row is one of
    the results on screen now, so its Play button can be pressed."""
    heard_track, heard_artist = split_heard(heard) if heard else ("", "")
    if kind == "playlist":
        # The user's own playlists are in Your Library: quickest, and the right one.
        _doing(f"Looking for {describe(names, kind)} in your library")
        found = choose(spotify.library(), names, heard, kind)
        if found[1] is not None and found[0] >= GOOD:
            return found
        name = names.get("track") or heard_track
        rows = spotify.search(name) if name else []
        found = choose(rows, names, heard, kind)
        return found if found[0] >= ENOUGH else (found[0], None)
    if kind == "artist":
        queries = [names.get("artist", ""), heard_artist or heard_track]
    else:
        queries = [f"{names.get('track', '')} {names.get('artist', '')}",
                   f"{heard_track} {heard_artist}", names.get("track", ""), heard_track]
    seen, artists_seen = set(), []
    state = {"best": (0.0, None), "from": None, "last": None}

    def attempt(query, songs_only=False):
        q = normalize(query)
        if not q or (q, songs_only) in seen:
            return False
        seen.add((q, songs_only))
        _doing(f"Searching Spotify for {query.strip()}")
        rows = spotify.search(query)
        if songs_only:
            rows = spotify.show_only_songs() or rows
        state["last"] = (q, songs_only)
        artists_seen.extend(r["title"] for r in rows if r.get("type") == "artist")
        found = choose(rows, names, heard, kind)
        if found[0] > state["best"][0]:
            state["best"], state["from"] = found, (q, songs_only)
        return state["best"][0] >= GOOD

    def done():
        sc, row = state["best"]
        # Without an artist, only a (nearly) exact title is safe: "cinta mela" must not
        # play "Cinta Melulu" by someone else.
        need = ENOUGH if (names.get("artist") or heard_artist or kind != "track") else 0.92
        if row is None or sc < need:
            return sc, None
        if state["from"] == state["last"] and not state["from"][1]:
            return sc, row
        # Found in an earlier search, or in the Songs list (whose Play buttons don't always
        # respond): search for exactly that song and take it from the new results.
        if kind == "artist":
            return sc, row if state["from"] == state["last"] else None
        exact = {"track": _clean_title(row["title"]) or row["title"],
                 "artist": (row["artists"] or [""])[0]}
        _doing(f"Searching Spotify for {describe(exact)}")
        rows = spotify.search(f"{exact['track']} {exact['artist']}")
        sc2, row2 = choose(rows, exact, "", kind)
        # If that search doesn't show it, the old row can't be pressed any more: playing
        # then fails and is reported as such, never claimed.
        return (sc, row2) if row2 is not None and sc2 >= GOOD else (sc, row)

    for q in queries:
        if attempt(q):
            return done()
    if kind != "artist":
        # Not found as said: ask the music catalogue for the right spelling and try that.
        sc, fixed = resolve(names.get("track", ""), names.get("artist", ""), heard, kind)
        if fixed and sc >= 0.6 and attempt(f"{fixed['track']} {fixed['artist']}"):
            return done()
        # Last try: every song by the artist, and pick the title that sounds most alike.
        # Spotify usually lists the real artist among the results ("100 gax" finds the
        # artist "100 gecs"): use the one whose name sounds most like what was said.
        said = [a for a in (names.get("artist"), heard_artist) if a]
        artist = said[0] if said else ""
        close_enough = lambda: artists_seen and \
            max(similarity(x, a) for x in said for a in artists_seen) >= 0.75
        for a in said:  # search for the artist on their own: Spotify corrects "100 gax"
            if close_enough():
                break
            attempt(a)
        if said and artists_seen:
            close = max(artists_seen, key=lambda a: max(similarity(x, a) for x in said))
            if max(similarity(x, close) for x in said) >= 0.75:
                artist = close
        if artist:
            attempt(artist, songs_only=True)
    return done()


def play_music(action, speak=None, *, spotify=None, resolve=resolve):
    """{"type": "play_music", "track": "...", "artist": "...",
    "kind": "track"|"artist"|"album"|"playlist", "heard": "the words as heard"}
    (or "playlist": "mega"). Returns what really happened, to be spoken."""
    kind = action.get("kind") or ("artist" if action.get("artist") and not action.get("track") else "track")
    kind = kind if kind in KINDS else "track"
    track = (action.get("track") or action.get("album") or action.get("playlist") or "").strip()
    if action.get("playlist") and not action.get("kind"):
        kind = "playlist"
    artist = (action.get("artist") or "").strip()
    heard = (action.get("heard") or "").strip()
    if not (track or artist or heard):
        return "What should I play?"
    heard_track, heard_artist = split_heard(heard) if heard else ("", "")
    names = {"track": track or (heard_track if kind != "artist" else ""),
             "artist": artist or heard_artist or (heard_track if kind == "artist" else "")}
    wanted = describe(names, kind) or heard

    spotify = spotify or SpotifyApp()
    if hasattr(spotify, "remember_focus"):
        spotify.remember_focus()
    try:
        return _play(spotify, kind, names, heard, wanted, resolve)
    finally:
        if hasattr(spotify, "restore_focus"):
            spotify.restore_focus()


def _play(spotify, kind, names, heard, wanted, resolve):
    _doing(f"Opening Spotify for {wanted}")
    if not spotify.ensure_open():
        return "I couldn't open Spotify."
    sc, row = find(spotify, names, heard, kind, resolve)
    if row is None:
        return f"I couldn't find {wanted} on Spotify. I left the search open there."
    if kind == "track" and row.get("type") in ("album", "ep", "compilation"):
        kind = "album"  # an album named exactly what was said
    found = {"track": row["title"] if kind != "artist" else "",
             "artist": row["title"] if kind == "artist" else (row["artists"] or [""])[0]}
    said = describe({"track": _clean_title(found["track"]) or found["track"],
                     "artist": found["artist"] if kind != "playlist" else ""}, kind)
    _doing(f"Starting {said} on Spotify")
    check = {"track": found["track"], "artist": found["artist"]}
    before = spotify.now_playing()
    if kind == "playlist":  # any song of it may come first: playing, and changed, is the check
        started = lambda: " - " in spotify.now_playing() and (not before or spotify.now_playing() != before)
    else:
        started = lambda: is_playing(spotify.now_playing(), check, kind)
    if kind == "track" and before and is_playing(before, check, kind):
        pass  # already on: pressing Play would pause it
    elif not spotify.press_play(row) or not _wait_until(started, 5.0):
        now = spotify.now_playing()
        if now:
            return f"I found {said} on Spotify, but it's still playing {now.replace(' - ', ': ', 1)}."
        return f"I found {said} on Spotify, but it didn't start playing."
    try:
        import listen  # so speech-to-text spells these names right next time
        listen.remember_hints([found["artist"].split(",")[0] if kind != "playlist" else "",
                               _clean_title(found["track"])])
    except Exception:
        pass
    return f"Playing {said}."


HANDLERS = {"play_music": play_music}
