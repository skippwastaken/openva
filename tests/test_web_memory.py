"""Tests for web.py (now playing, YouTube, weather wording), memory.py (facts and reminders
that survive restarts) and the follow-up filter in assistant.py. No network or Windows needed."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import assistant  # noqa: E402
import brain  # noqa: E402
import memory  # noqa: E402
import web  # noqa: E402


def test_now_playing_from_window_titles():
    spotify = [(1, "Discord", "Discord"), (2, "Daft Punk - One More Time", "Spotify")]
    assert web.describe_playing(spotify) == "This is One More Time by Daft Punk."
    yt = [(1, "(3) Lofi Girl - beats to relax - YouTube - Google Chrome", "chrome")]
    assert web.describe_playing(yt) == "On YouTube: Lofi Girl - beats to relax."
    assert web.describe_playing([(1, "Spotify Premium", "Spotify")]) == "Spotify is paused."
    assert web.describe_playing([(1, "Notepad", "notepad")]) is None


def test_first_youtube_video():
    html = 'x "playlistId":"PL1" "videoId":"dQw4w9WgXcQ" "videoId":"aaaaaaaaaaa"'
    assert web.first_video_id(html) == "dQw4w9WgXcQ"
    assert web.first_video_id("<html>consent</html>") is None


def _weather(country="United Kingdom"):
    hourly = [{"weatherDesc": [{"value": "Sunny"}], "chanceofrain": "0"},
              {"weatherDesc": [{"value": "Light rain "}], "chanceofrain": "70"}]
    return {"current_condition": [{"temp_C": "7", "temp_F": "45", "FeelsLikeC": "3",
                                   "FeelsLikeF": "38", "weatherDesc": [{"value": "Partly cloudy"}]}],
            "nearest_area": [{"country": [{"value": country}]}],
            "weather": [{"maxtempC": "9", "mintempC": "2", "maxtempF": "48", "mintempF": "36", "hourly": hourly},
                        {"maxtempC": "11", "mintempC": "4", "maxtempF": "52", "mintempF": "39", "hourly": hourly}]}


def test_weather_wording_and_units(monkeypatch):
    monkeypatch.setattr(web.config, "TEMPERATURE_UNIT", "auto", raising=False)
    assert web.describe_weather(_weather()) == \
        "It's 7 degrees C and partly cloudy, feels like 3. Today's high is 9."
    assert web.describe_weather(_weather("United States of America"), place="Austin").startswith(
        "It's 45 degrees F and partly cloudy in Austin")
    assert web.describe_weather(_weather(), "tomorrow") == \
        "Tomorrow: light rain, high of 11 and low of 4 degrees C. 70 percent chance of rain."


def test_weather_handler_survives_no_network(monkeypatch):
    def boom(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr(web, "_get", boom)
    assert web.weather({"type": "weather"}) == "I couldn't get the weather right now."


def test_remember_forget_and_prompt(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "MEMORY_FILE", str(tmp_path / "memory.json"))
    memory.remember({"fact": "Alex's sister's birthday is May 3rd"})
    memory.remember({"fact": "The wifi password is on the fridge"})
    assert "- Alex's sister's birthday is May 3rd" in brain._build_prompt("hi", [])
    memory.forget({"fact": "my sister's birthday"})
    assert memory.facts() == ["The wifi password is on the fridge"]
    assert memory.forget({"fact": "pizza order"}) == "I don't have anything like that saved."
    memory.forget({"all": True})
    assert "Things the user asked" not in brain._build_prompt("hi", [])


def test_reminders_survive_restart_and_report_missed(tmp_path):
    path = str(tmp_path / "reminders.json")
    now = [1000.0]
    r = memory.Reminders(path, clock=lambda: now[0])
    r.started = True
    r.announce = lambda x: None
    r.add(600, "call mum", "reminder")
    r.add(5, "pasta")
    assert r.describe() == "You have pasta in 5 seconds, call mum in 10 minutes."
    r.cancel()  # stop the real threads; put the saved file back as if we had restarted
    with open(path, "w") as f:
        json.dump([{"id": "1", "due": 1005, "label": "pasta", "kind": "timer"},
                   {"id": "2", "due": 1600, "label": "call mum", "kind": "reminder"}], f)
    now[0] = 1100.0
    r2 = memory.Reminders(path, clock=lambda: now[0])
    missed = r2.start(lambda x: None)
    assert [m["label"] for m in missed] == ["pasta"]
    assert memory.reminder_message(missed[0], missed=True) == "Your pasta went off while I was off."
    assert r2.describe() == "You have call mum in 8 minutes."
    assert r2.cancel("mum") == 1 and r2.items == []
    with open(path) as f:
        assert json.load(f) == []


def test_reminder_fires_once(tmp_path):
    fired = []
    r = memory.Reminders(str(tmp_path / "r.json"))
    r.start(fired.append)
    r.add(0.05, "tea")
    time.sleep(0.3)
    assert [x["label"] for x in fired] == ["tea"] and r.items == []
    assert memory.reminder_message(fired[0]) == "Your tea is done."


def test_follow_up_filter(monkeypatch):
    assert assistant.follow_up_text("And what about tomorrow?") == "And what about tomorrow?"
    assert assistant.follow_up_text("Claude, turn it up") == "turn it up"
    for nothing in ["Thank you.", "Okay", "", " . ", "No thanks!", "That's all"]:
        assert assistant.follow_up_text(nothing) == ""


def test_clipboard_only_sent_when_asked(monkeypatch):
    import pc
    monkeypatch.setattr(pc, "get_clipboard", lambda: "Bonjour tout le monde")
    assert "Bonjour" in brain._build_prompt("translate what I copied", [])
    assert "Bonjour" not in brain._build_prompt("open spotify", [])
