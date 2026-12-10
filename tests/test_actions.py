"""Tests for actions.py and the reply parser. Run: python -m pytest tests
Windows calls are replaced with fakes, so these also run on Mac/Linux."""
import os
import sys
import time
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import actions  # noqa: E402
from brain import parse_reply  # noqa: E402


@pytest.fixture(autouse=True)
def own_reminders(tmp_path, monkeypatch):  # one store per test, never the real reminders.json
    monkeypatch.setattr(actions, "reminders", actions.memory.Reminders(str(tmp_path / "reminders.json")))


def run(action, tmp_path):
    spoken, stopped = [], []
    fake_ctypes = mock.MagicMock()
    with mock.patch.object(actions, "ctypes", fake_ctypes), \
         mock.patch.object(actions, "NOTES_FILE", str(tmp_path / "notes.txt")):
        err = actions.run(action, lambda t, beep=False: spoken.append(t), lambda: stopped.append(1))
    return err, spoken, stopped, fake_ctypes.windll.user32


def test_notes_roundtrip(tmp_path):
    for n in ["buy milk", "call mum"]:
        run({"type": "add_note", "text": n}, tmp_path)
    _, spoken, _, _ = run({"type": "read_notes"}, tmp_path)
    assert spoken == ["buy milk. call mum"]


def test_read_notes_when_empty(tmp_path):
    _, spoken, _, _ = run({"type": "read_notes"}, tmp_path)
    assert "don't have any notes" in spoken[0]


def test_volume_presses_key_per_step(tmp_path):
    _, _, _, user32 = run({"type": "volume", "direction": "down", "steps": 3}, tmp_path)
    downs = [c for c in user32.keybd_event.call_args_list if c.args[2] == 0]
    assert len(downs) == 3 and downs[0].args[0] == actions.VK["vol_down"]


def test_media_and_lock(tmp_path):
    _, _, _, user32 = run({"type": "media", "key": "next"}, tmp_path)
    assert user32.keybd_event.call_args_list[0].args[0] == actions.VK["next"]
    _, _, _, user32 = run({"type": "lock_screen"}, tmp_path)
    user32.LockWorkStation.assert_called_once()


def test_timer_speaks_when_done(tmp_path):
    _, spoken, _, _ = run({"type": "timer", "seconds": 0.05, "label": "pasta"}, tmp_path)
    time.sleep(0.3)
    assert spoken == ["Your pasta is done."]


def test_cancel_timers(tmp_path):
    _, spoken, _, _ = run({"type": "timer", "seconds": 0.2, "label": "tea"}, tmp_path)
    run({"type": "cancel_timers"}, tmp_path)
    time.sleep(0.4)
    assert spoken == []


def test_stop_and_unknown(tmp_path):
    _, _, stopped, _ = run({"type": "stop_listening"}, tmp_path)
    assert stopped == []  # only ends the conversation: the assistant keeps running
    _, _, stopped, _ = run({"type": "quit"}, tmp_path)
    assert stopped == [1]
    assert run({"type": "make_coffee"}, tmp_path)[0] is None


def test_web_search_url(tmp_path):
    with mock.patch.object(actions.webbrowser, "open") as op:
        run({"type": "web_search", "query": "best pizza near me"}, tmp_path)
    op.assert_called_once_with("https://www.google.com/search?q=best%20pizza%20near%20me")


def _start_menu(tmp_path, *names):
    menu = tmp_path / "Microsoft/Windows/Start Menu/Programs/Games"
    menu.mkdir(parents=True, exist_ok=True)
    for n in names:
        (menu / n).write_text("")
    return {"ProgramData": str(tmp_path), "APPDATA": str(tmp_path / "x"),
            "USERPROFILE": str(tmp_path / "x"), "PUBLIC": str(tmp_path / "x")}


def _fake_paths():
    return mock.patch.object(actions.os.path, "join",
                             lambda *p: "/".join(map(str, p)).replace("\\", "/"))


def test_open_app_prefers_start_menu_shortcut(tmp_path):
    env = _start_menu(tmp_path, "Steam.lnk", "Steam Support Center.lnk", "Uninstall Steam.lnk")
    started = []
    with mock.patch.dict(os.environ, env), _fake_paths(), \
         mock.patch.object(actions, "_installed_apps", lambda: []), \
         mock.patch.object(actions, "launch", started.append):
        assert actions.open_app("steam") is None
    assert started[0].endswith("Steam.lnk")


def test_find_app_matches_loosely_and_finds_store_apps(tmp_path):
    env = _start_menu(tmp_path, "Prism Launcher.lnk", "Counter-Strike 2.url")
    store = [("Minecraft Launcher", "shell:AppsFolder\\Microsoft.4297127D64EC6_8wekyb3d8bbwe!Minecraft"),
             ("Minecraft Education", "shell:AppsFolder\\Edu")]
    with mock.patch.dict(os.environ, env), _fake_paths(), \
         mock.patch.object(actions, "_installed_apps", lambda: store):
        assert actions.find_app("prism").endswith("Prism Launcher.lnk")
        assert actions.find_app("counter strike 2").endswith("Counter-Strike 2.url")
        assert actions.find_app("Minecraft").endswith("!Minecraft")
        assert actions.find_app("nonexistentapp") is None


def test_open_app_unknown_reports_error(tmp_path):
    with mock.patch.dict(os.environ, _start_menu(tmp_path)), \
         mock.patch.object(actions, "_installed_apps", lambda: []):
        assert "couldn't find" in actions.open_app("nonexistentapp")


def test_unknown_app_is_handed_to_the_agent(tmp_path):
    with mock.patch.dict(os.environ, _start_menu(tmp_path)), \
         mock.patch.object(actions, "_installed_apps", lambda: []), \
         mock.patch.object(actions.config, "ALLOW_PC_CONTROL", True), \
         mock.patch.object(actions.agent, "run_task", return_value="Minecraft is starting.") as task:
        err, spoken, _, _ = run({"type": "open_app", "name": "minecraft"}, tmp_path)
    assert err == "Minecraft is starting." and spoken == ["Let me look for it."]
    assert task.call_args.args[0] == "Open minecraft."


def test_do_task_runs_the_agent(tmp_path):
    with mock.patch.object(actions.agent, "run_task", return_value="Launching PVP.") as task:
        err, _, _, _ = run({"type": "do_task", "task": "Launch the PVP modpack in Prism"}, tmp_path)
    assert err == "Launching PVP."
    assert task.call_args.args[0] == "Launch the PVP modpack in Prism"


def test_parse_reply_variants():
    assert parse_reply('{"say": "Hi", "actions": [{"type": "lock_screen"}]}') == \
        ("Hi", [{"type": "lock_screen"}])
    assert parse_reply('```json\n{"say": "Ok", "actions": null}\n```') == ("Ok", [])
    assert parse_reply("Just text.") == ("Just text.", [])


@pytest.mark.parametrize("key,title,pressed", [
    ("pause", "Car Seat Headrest - Sober to Death", [0xB3]),  # playing: pause it
    ("pause", "Spotify Premium", []),                         # already paused: leave it
    ("play", "Spotify Premium", [0xB3]),
    ("play", "Car Seat Headrest - Sober to Death", []),       # already playing
    ("next", "Spotify Premium", [0xB0]),
    ("previous", "Car Seat Headrest - Sober to Death", [0xB1]),
])
def test_media_keys_never_toggle_the_wrong_way(tmp_path, monkeypatch, key, title, pressed):
    monkeypatch.setattr(actions.pc, "top_windows", lambda: [(1, title, "Spotify")])
    keys = []
    monkeypatch.setattr(actions, "_press", lambda vk, times=1: keys.append(vk))
    run({"type": "media", "key": key}, tmp_path)
    assert keys == pressed


def test_media_keys_just_toggle_with_youtube(tmp_path, monkeypatch):
    monkeypatch.setattr(actions.pc, "top_windows", lambda: [(1, "Lofi - YouTube - Firefox", "firefox"),
                                                            (2, "Spotify Premium", "Spotify")])
    keys = []
    monkeypatch.setattr(actions, "_press", lambda vk, times=1: keys.append(vk))
    run({"type": "media", "key": "pause"}, tmp_path)
    assert keys == [0xB3]
