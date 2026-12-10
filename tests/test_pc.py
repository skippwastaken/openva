"""Tests for pc.py: the parts that don't need Windows (matching, file search, wording),
plus the action handlers with Windows calls faked."""
import os
import sys
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import actions  # noqa: E402
import pc  # noqa: E402

WINDOWS = [(1, "Discord", "Discord"), (2, "Minecraft 1.21.4", "javaw"),
           (3, "Daft Punk - One More Time", "Spotify"), (4, "New tab - Google Chrome", "chrome"),
           (5, "Prism Launcher 9.1", "prismlauncher")]


def test_match_windows_by_process_or_title():
    assert [w[0] for w in pc.match_windows("spotify", WINDOWS)] == [3]
    assert [w[0] for w in pc.match_windows("Minecraft", WINDOWS)] == [2]
    assert [w[0] for w in pc.match_windows("google chrome", WINDOWS)] == [4]
    assert [w[0] for w in pc.match_windows("prism launcher", WINDOWS)] == [5]
    assert [w[0] for w in pc.match_windows("the discord app", WINDOWS)] == [1]
    assert pc.match_windows("steam", WINDOWS) == []


def _tree(tmp_path, files):
    now = time.time()
    for i, name in enumerate(files):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
        os.utime(p, (now - 1000 + i, now - 1000 + i))  # later in the list = newer


def test_find_files_prefers_exact_then_fewest_extra_words(tmp_path):
    _tree(tmp_path, ["Documents/tax return 2024.pdf", "Documents/old/tax return.pdf",
                     "Documents/tax stuff.txt", "Downloads/return policy.pdf"])
    hits = pc.find_files("my tax return", roots=[str(tmp_path)])
    assert [os.path.basename(p) for p, _ in hits] == ["tax return.pdf", "tax return 2024.pdf"]


def test_find_files_kind_filter_and_newest_first(tmp_path):
    _tree(tmp_path, ["a/holiday.jpg", "a/holiday.docx", "b/holiday.png"])
    hits = pc.find_files("holiday photo", kind="photo", roots=[str(tmp_path)])
    assert [os.path.basename(p) for p, _ in hits] == ["holiday.png", "holiday.jpg"]


def test_find_files_folders_and_skipped_dirs(tmp_path):
    _tree(tmp_path, ["games/minecraft mods/x.jar", "node_modules/minecraft mods/y.jar",
                     ".hidden/minecraft mods.txt"])
    hits = pc.find_files("minecraft mods folder", want_dir=True, roots=[str(tmp_path)])
    assert [(os.path.relpath(p, tmp_path), d) for p, d in hits] == [(os.path.join("games", "minecraft mods"), True)]


def test_newest_file_ignores_partial_downloads(tmp_path):
    _tree(tmp_path, ["setup.exe", "photo.jpg", "movie.mp4.crdownload"])
    assert os.path.basename(pc.newest_file(str(tmp_path))) == "photo.jpg"
    assert os.path.basename(pc.newest_file(str(tmp_path), "installer")) == "setup.exe"


def test_known_folders(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("OneDrive", raising=False)
    (tmp_path / "Downloads").mkdir()
    assert pc.known_folder("my downloads") == str(tmp_path / "Downloads")
    assert pc.known_folder("download") == str(tmp_path / "Downloads")
    assert pc.known_folder("screenshots") == str(tmp_path / "Pictures" / "Screenshots")
    assert pc.known_folder("minecraft") is None


def test_uptime_wording():
    assert pc.describe_uptime(3 * 3600 + 5 * 60) == "3 hours and 5 minutes"
    assert pc.describe_uptime(2 * 86400 + 3600 + 59) == "2 days and 1 hour"
    assert pc.describe_uptime(60) == "1 minute"


def test_settings_page_lookup(monkeypatch):
    opened = []
    monkeypatch.setattr(pc, "_start", lambda t, *a: opened.append(t))
    for page in ["Bluetooth", "night light settings", "startup apps", "nonsense"]:
        pc.open_settings({"page": page})
    assert opened == ["ms-settings:bluetooth", "ms-settings:nightlight", "ms-settings:startupapps",
                      "ms-settings:"]


def test_actions_routes_to_pc_and_reports_failures(monkeypatch):
    monkeypatch.setitem(actions.HANDLERS, "keys", lambda a, speak: f"pressed {a['keys']}")
    assert actions.run({"type": "keys", "keys": "ctrl+s"}, print, print) == "pressed ctrl+s"

    def broken(a, speak):
        raise OSError("no")
    monkeypatch.setitem(actions.HANDLERS, "keys", broken)
    assert actions.run({"type": "keys", "keys": "x"}, print, print) == "Sorry, that didn't work."


def test_type_text_pastes_then_restores_clipboard(monkeypatch):
    clip = ["old"]
    pressed = []
    monkeypatch.setattr(pc, "get_clipboard", lambda: clip[0])
    monkeypatch.setattr(pc, "set_clipboard", lambda t: clip.__setitem__(0, t) or True)
    monkeypatch.setattr(pc, "press_keys", pressed.append)
    monkeypatch.setattr(pc.time, "sleep", lambda s: None)
    started = []
    monkeypatch.setattr(pc.threading, "Thread", lambda target, daemon: mock.Mock(start=lambda: started.append(target)))
    pc.type_text({"type": "type_text", "text": "hello there", "enter": True})
    assert clip[0] == "hello there" and pressed == ["ctrl+v", "enter"]
    started[0]()
    assert clip[0] == "old"


def test_set_volume_without_pycaw_uses_keys(monkeypatch):
    pressed = []
    monkeypatch.setattr(pc, "_endpoint_volume", lambda: None)
    monkeypatch.setattr(pc, "press_keys", pressed.append)
    pc.set_volume({"level": 31})
    assert pressed == ["volume_down*50 volume_up*15"]


def test_power_waits_and_can_be_cancelled(monkeypatch):
    runs = []
    monkeypatch.setattr(pc.subprocess, "run", lambda args, **kw: runs.append(args))
    assert "one minute" in pc.power({"op": "shutdown"})
    assert pc.power({"op": "cancel"}) == "Okay, cancelled."
    assert runs == [["shutdown", "/s", "/t", "60"], ["shutdown", "/a"]]
    monkeypatch.setattr(pc.config, "ALLOW_POWER", False, raising=False)
    assert "switched off" in pc.power({"op": "restart"})


def test_desktop_knows_media_keys():
    import desktop
    assert desktop.parse_keys("volume_down*50") == [([0xAE], 50)]
