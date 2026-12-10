"""Tests for music.py: matching misheard song names, reading Spotify pages and search results,
and only claiming a song plays once Spotify's window shows it. No network or Windows needed."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import actions  # noqa: E402
import listen  # noqa: E402
import music  # noqa: E402
import status  # noqa: E402

GECS = [{"track": "Hollywood Baby", "artist": "100 gecs", "album": "10,000 gecs"},
        {"track": "Sensimilla", "artist": "100 gecs", "album": "x"},
        {"track": "Money Machine", "artist": "100 gecs", "album": "1000 gecs"},
        {"track": "Centimeter", "artist": "Somebody Else", "album": "y"}]


def test_misheard_names_still_match():
    assert music.similarity("100 gax", "100 gecs") >= 0.85
    assert music.similarity("one hundred gecs", "100 gecs") == 1.0
    assert music.similarity("sense of mila", "Sensimilla") >= 0.75
    assert music.similarity("cinta mela", "Sensimilla") > music.similarity("cinta mela", "Money Machine")


def test_best_match_from_what_was_heard():
    # what the screenshot showed, with and without Claude's correction
    for heard in ("Open, Spotify, and play Cinta Mela by 100 Gax.",
                  "Play a sense of mila by 100 gax on Spotify"):
        s, c = music.best_match(GECS, heard=heard)
        assert c["track"] == "Sensimilla", (heard, c)
        s, c = music.best_match(GECS, "Sense of Mila", "100 gecs", heard)
        assert c["track"] == "Sensimilla" and s >= 0.75


def test_split_heard():
    assert music.split_heard("Play a sense of mila by 100 gax on Spotify") == ("a sense of mila", "100 gax")
    assert music.split_heard("open spotify and play hollywood baby") == ("hollywood baby", "")


# What Spotify's search page shows, as UI Automation reads it (from a real PC).
TOP = ("Sensimilla", [("DataItem", ""), ("Hyperlink", "Sensimilla"), ("DataItem", "Explicit Song • 100 gecs"),
                      ("Hyperlink", "100 gecs"), ("Button", "More options for Sensimilla"),
                      ("Button", "Add to playlist"), ("Button", "Play")])


def _row(title, artists, kind="Song", lyrics=False):
    parts = [("Button", f"Play {title}"), ("Hyperlink", title)]
    parts += [("DataItem", "Explicit " + ", ".join(artists))] + [("Hyperlink", a) for a in artists]
    if lyrics:
        parts.append(("Text", "Lyrics match"))
    parts.append(("DataItem", f"{kind} More options for {title} Add to Liked Songs"))
    return title, parts


def test_parse_rows():
    top = music.parse_row(*TOP)
    assert top == {"title": "Sensimilla", "artists": ["100 gecs"], "type": "song", "lyrics": False, "play": 6}
    other = music.parse_row(*_row("Sensimilla (from GTAVI: The Album)", ["100 gecs", "Grand Theft Auto VI"]))
    assert other["type"] == "song" and other["artists"] == ["100 gecs", "Grand Theft Auto VI"] and other["play"] == 0
    artist = music.parse_row("100 gecs", [("Button", "Play 100 gecs"), ("Hyperlink", "100 gecs"),
                                          ("DataItem", "Artist More options for 100 gecs")])
    assert artist["type"] == "artist"


def test_parse_songs_list_row():
    name = ("1 Play Sensimilla by 100 gecs Sensimilla Explicit 100 gecs Grand Theft Auto VI: The Album "
            "(Deluxe Edition) Add to playlist 3:46 More options for Sensimilla by 100 gecs")
    parts = [("Text", "1"), ("Button", "Play Sensimilla by 100 gecs"), ("Hyperlink", "Sensimilla"),
             ("Text", "Explicit"), ("Hyperlink", "100 gecs"),
             ("Hyperlink", "Grand Theft Auto VI: The Album (Deluxe Edition)"), ("Button", "Add to playlist"),
             ("Text", "3:46"), ("Button", "More options for Sensimilla by 100 gecs")]
    row = music.parse_row(name, parts)
    assert row["title"] == "Sensimilla" and row["artists"] == ["100 gecs"] and row["play"] == 1
    header = music.parse_row("# Title 50 Album 50 Duration", [("Text", "#"), ("Text", "Title")])
    assert header["play"] is None


def _rows(*rows):
    return [music.parse_row(*r) for r in rows]


SEARCHES = {  # what Spotify answered on a real PC (trimmed)
    "sense of mila 100 gax": _rows(_row("Sensimilla (from GTAVI: The Album)", ["100 gecs", "Grand Theft Auto VI"]),
                                   _row("Sensimilla", ["100 gecs"]),
                                   _row("Sense of Smell", ["Narcissist Cookbook"], lyrics=True),
                                   _row("100 gecs", [], "Artist")),
    "cinta mela 100 gax": _rows(_row("1,000,001 MOLA", ["Vocaloid P"]), _row("Mela! (Cover)", ["Someone"])),
    "100 gax": _rows(_row("100 gecs", [], "Artist"), _row("Gax", ["Other"])),
    "cinta mela": _rows(_row("Cinta Melulu", ["Efek Rumah Kaca"]), _row("Cinta Melankolia", ["Other"])),
    "100 gecs": _rows(_row("100 gecs", [], "Artist")),
    "sensimilla 100 gecs": _rows(_row("Sensimilla", ["100 gecs"]), _row("Hollywood Baby", ["100 gecs"])),
    "100 gecs songs": _rows(_row("Hollywood Baby", ["100 gecs"]), _row("Money Machine", ["100 gecs"]),
                            _row("Sensimilla (from GTAVI: The Album)", ["100 gecs", "Grand Theft Auto VI"])),
}


class FakeSpotify:
    def __init__(self, plays=True, playing=""):
        self.searches, self.pressed, self.plays, self.playing = [], [], plays, playing
        self.last = ""

    def ensure_open(self):
        return True

    def search(self, query):
        self.searches.append(query)
        self.last = music.normalize(query)
        return SEARCHES.get(self.last, [])

    def show_only_songs(self):
        return SEARCHES.get(self.last + " songs", [])

    def press_play(self, row):
        self.pressed.append(row["title"])
        if self.plays:
            self.playing = f"{', '.join(row['artists'])} - {row['title']}"
        return True

    def now_playing(self):
        return self.playing


def _no_catalogue(*a):
    return 0.0, None


def test_plays_the_song_spotify_finds_for_misheard_words(monkeypatch):
    monkeypatch.setattr(listen, "remember_hints", lambda names: None)
    sp = FakeSpotify()
    out = music.play_music({"type": "play_music", "track": "Sense of Mila", "artist": "100 gax",
                            "heard": "Play a sense of mila by 100 gax on Spotify"},
                           spotify=sp, resolve=_no_catalogue)
    assert out == "Playing Sensimilla by 100 gecs."
    assert sp.pressed == ["Sensimilla"]  # the plain song beats the "(from GTAVI...)" version


def test_badly_misheard_title_found_among_the_artists_songs(monkeypatch):
    monkeypatch.setattr(listen, "remember_hints", lambda names: None)
    sp = FakeSpotify()
    out = music.play_music({"type": "play_music", "track": "Cinta Mela", "artist": "100 gecs",
                            "heard": "Open, Spotify, and play Cinta Mela by 100 Gax."},
                           spotify=sp, resolve=_no_catalogue)
    assert out.startswith("Playing Sensimilla"), (out, sp.searches)
    # found in the artist's Songs list, then played from a search for exactly that song
    assert sp.searches[-2:] == ["100 gecs", "Sensimilla 100 gecs"] and sp.pressed == ["Sensimilla"]


def test_misheard_artist_is_corrected_from_spotifys_artist_results(monkeypatch):
    monkeypatch.setattr(listen, "remember_hints", lambda names: None)
    sp = FakeSpotify()
    out = music.play_music({"type": "play_music", "track": "Cinta Mela", "artist": "100 Gax",
                            "heard": "Open, Spotify, and play Cinta Mela by 100 Gax."},
                           spotify=sp, resolve=_no_catalogue)
    assert out.startswith("Playing Sensimilla"), (out, sp.searches)
    assert "100 gecs" in sp.searches and sp.searches[-1] == "Sensimilla 100 gecs"


def test_no_artist_needs_a_near_exact_title(monkeypatch):
    sp = FakeSpotify()
    out = music.play_music({"type": "play_music", "track": "Cinta Mela", "heard": "play cinta mela"},
                           spotify=sp, resolve=_no_catalogue)
    assert out.startswith("I couldn't find") and sp.pressed == []


def test_never_claims_success_without_seeing_it_play(monkeypatch):
    monkeypatch.setattr(listen, "remember_hints", lambda names: None)
    action = {"type": "play_music", "track": "Sensimilla", "artist": "100 gecs",
              "heard": "play a sense of mila by 100 gax"}
    monkeypatch.setattr(music, "_wait_until", lambda check, s: check())
    sp = FakeSpotify(plays=False, playing="100 gecs - Hollywood Baby")
    out = music.play_music(action, spotify=sp, resolve=_no_catalogue)
    assert not out.startswith("Playing") and "Hollywood Baby" in out
    nothing = music.play_music({"type": "play_music", "track": "Zzzz", "artist": "Nobody"},
                               spotify=FakeSpotify(), resolve=_no_catalogue)
    assert nothing.startswith("I couldn't find")


def test_search_uri_keeps_every_word():
    assert music.search_uri("sensimilla  100 gecs") == "spotify:search:sensimilla%20100%20gecs"


def test_is_playing_reads_the_window_title():
    names = {"track": "Sensimilla", "artist": "100 gecs"}
    assert music.is_playing("100 gecs - Sensimilla", names)
    assert music.is_playing("100 gecs, Grand Theft Auto VI - Sensimilla (from GTAVI: The Album)", names)
    assert not music.is_playing("100 gecs - Hollywood Baby", names)
    assert not music.is_playing("Spotify Premium", names)
    assert music.is_playing("100 gecs - Hollywood Baby", {"artist": "100 gecs"}, "artist")


def test_spotify_requests_never_go_to_youtube():
    todo = [{"type": "play_youtube", "query": "Cinta Mela 100 Gax"}]
    fixed = music.fix_actions("Open Spotify and play Cinta Mela by 100 Gax", todo)
    assert fixed[0]["type"] == "play_music"
    assert music.fix_actions("play cinta mela on youtube", todo) == todo
    assert music.fix_actions("play lofi", todo) == todo


def test_tray_says_what_its_doing(monkeypatch):
    action = {"type": "play_music", "track": "Sensimilla", "artist": "100 gecs"}
    assert actions.activity(action) == "Searching Spotify for Sensimilla by 100 gecs"
    assert actions.activity({"type": "open_app", "name": "Prism Launcher"}) == "Opening Prism Launcher"
    assert actions.activity({"type": "volume", "direction": "up"}) == ""
    seen = []
    monkeypatch.setattr(status, "set_activity", seen.append)
    monkeypatch.setattr(actions, "_run", lambda *a: "done")
    assert actions.run(action, print, lambda: None) == "done"
    assert seen == ["Searching Spotify for Sensimilla by 100 gecs", ""]
    monkeypatch.undo()
    status.set_activity("Opening Prism Launcher")
    status._state = "thinking"
    assert status.tooltip("thinking").endswith("Opening Prism Launcher")
    status.set_state("idle")
    assert status.tooltip("idle").endswith("Waiting for the wake word")


def test_speech_hints_leave_out_the_wake_word(tmp_path, monkeypatch):
    monkeypatch.setattr(listen, "HINTS_FILE", str(tmp_path / "hints.json"))
    monkeypatch.setattr(listen, "_hints_cache", (None, ""))
    monkeypatch.setattr(listen.config, "SPEECH_HINTS", ["Spotify", "Claude"])
    listen.remember_hints(["100 gecs", "Sensimilla"])
    listen.remember_hints(["100 gecs"])
    assert json.load(open(tmp_path / "hints.json")) == ["Sensimilla", "100 gecs"]
    hints = listen.speech_hints()
    assert "100 gecs" in hints and "Spotify" in hints and "Claude" not in hints


def test_named_artist_must_match():
    names = {"track": "Young Man", "artist": "Car Seat Headrest"}
    heard = "play young man by car seat headrest"
    s, row = music.choose(_rows(_row("Young Man", ["The Drapels"])), names, heard)
    assert row is None and s == 0.0  # the right title by the wrong artist is never played
    # what Spotify really has: no "Young Man" by them, so nothing may be played
    rows = _rows(_row("Burning Man", ["Car Seat Headrest"]), _row("Fill In The Blank", ["Car Seat Headrest"]))
    assert music.choose(rows, names, heard) == (0.0, None)
    rows = _rows(_row("Young Man", ["The Drapels"]), _row("Young Man", ["Car Seat Headrest"]))
    s, row = music.choose(rows, names, heard)
    assert row["artists"] == ["Car Seat Headrest"]
    # a misheard artist still counts
    s, row = music.choose(_rows(_row("Sensimilla", ["100 gecs"])), {"track": "Sensimilla", "artist": "100 gax"})
    assert row and s >= music.GOOD


MEGA = "the mega playlist of all of my songs that I really like"


def test_parse_library_items():
    item = music.parse_library_item(MEGA, [("Group", ""), ("Button", f"{MEGA} Pinned Playlist\xa0•\xa0max (ine)"),
                                           ("Button", f"Play {MEGA}")])
    assert item["type"] == "playlist" and item["artists"] == ["max (ine)"] and item["play"] == 2
    liked = music.parse_library_item("Liked Songs", [("Button", "Liked Songs Pinned Playlist • 812 songs"),
                                                      ("Button", "Play Liked Songs")])
    assert liked["type"] == "playlist" and liked["play"] == 1
    # the search row for a playlist: never the "Remove ... from Your Library" button
    row = music.parse_row(MEGA, [("Hyperlink", MEGA), ("DataItem", "Playlist\xa0•\xa0max (ine)"),
                                 ("Hyperlink", "max (ine)"), ("Button", f"More options for {MEGA}"),
                                 ("Button", f"Remove {MEGA} from Your Library"), ("Button", "Play")])
    assert row["type"] == "playlist" and row["play"] == 5


def test_playlist_names_match_loosely():
    assert music.name_match("mega", MEGA) >= music.GOOD
    assert music.name_match("my mega playlist", MEGA) >= music.GOOD
    assert music.name_match("autumn", "AUTUMN!!!!!") >= music.GOOD
    assert music.name_match("discover weekly", "Discover Weekly") == 1.0
    assert music.name_match("mega", "AUTUMN!!!!!") < music.ENOUGH


class LibrarySpotify(FakeSpotify):
    LIB = [music.parse_library_item(n, [("Button", f"{n} Playlist • max (ine)"), ("Button", f"Play {n}")])
           for n in ("AUTUMN!!!!!", MEGA, "Discover Weekly")]

    def library(self):
        return self.LIB

    def press_play(self, row):
        self.pressed.append(row["title"])
        self.playing = "Black Country, New Road - Haldern"
        return True


def test_plays_a_playlist_from_the_library(monkeypatch):
    monkeypatch.setattr(listen, "remember_hints", lambda names: None)
    sp = LibrarySpotify(playing="Spotify Premium")
    out = music.play_music({"type": "play_music", "playlist": "mega", "heard": "play my mega playlist"},
                           spotify=sp, resolve=_no_catalogue)
    assert out == f"Playing the playlist {MEGA}." and sp.pressed == [MEGA] and sp.searches == []


def test_exact_album_name_beats_a_song(monkeypatch):
    monkeypatch.setattr(listen, "remember_hints", lambda names: None)
    rows = _rows(_row("Nervous Young Man", ["Car Seat Headrest"], "Album"),
                 _row("Nervous Young Inhumans", ["Car Seat Headrest"]))
    names = {"track": "Nervous Young Man", "artist": "Car Seat Headrest"}
    s, row = music.choose(rows, names)
    assert row["type"] == "album" and s > 1.0
    # a different album name is still not played for a song request
    s, row = music.choose(_rows(_row("Twin Fantasy", ["Car Seat Headrest"], "Album")), names)
    assert row is None
    SEARCHES["nervous young man car seat headrest"] = rows
    sp = FakeSpotify()
    out = music.play_music({"type": "play_music", "track": "Nervous Young Man", "artist": "Car Seat Headrest"},
                           spotify=sp, resolve=_no_catalogue)
    assert out == "Playing the album Nervous Young Man by Car Seat Headrest."
