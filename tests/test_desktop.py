"""Tests for the parts of desktop.py that don't need a real Windows desktop."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import desktop  # noqa: E402


def test_parse_keys():
    assert desktop.parse_keys("ctrl+l") == [([0x11, ord("L")], 1)]
    assert desktop.parse_keys("down*3 enter") == [([0x28], 3), ([0x0D], 1)]
    assert desktop.parse_keys("Alt+F4") == [([0x12, 0x73], 1)]
    with pytest.raises(ValueError):
        desktop.parse_keys("ctrl+banana")


def test_screenshot_points_map_back_to_the_screen():
    info = {"scale": 0.5, "left": -1920, "top": 0}   # 2 screens, shrunk to half size
    assert desktop.to_screen(100, 50, info) == (-1720, 100)


def test_bad_command_prints_usage(capsys):
    assert desktop.main(["fly"]) == 1
    assert "screenshot" in capsys.readouterr().out


LEFT = {"rect": (-1920, 0, 0, 1080), "work": (-1920, 0, 0, 1040), "primary": False}
MAIN = {"rect": (0, 0, 2560, 1440), "work": (0, 0, 2560, 1400), "primary": True}


def test_pick_monitor():
    mons = [MAIN, LEFT]
    assert desktop.pick_monitor(mons, "left") is LEFT
    assert desktop.pick_monitor(mons, "right") is MAIN
    assert desktop.pick_monitor(mons, "primary") is MAIN
    assert desktop.pick_monitor(mons, 1) is LEFT
    assert desktop.pick_monitor(mons, "2") is MAIN
    assert desktop.pick_monitor(mons, "3") is None
    assert desktop.pick_monitor(mons, "off") is None
    assert desktop.pick_monitor([MAIN], "left") is MAIN   # one screen: just use it


def test_busy_when_the_user_is_on_another_monitor():
    mons = [MAIN, LEFT]
    game = (0, 0, 2560, 1440)
    assert desktop.is_busy(game, mons, LEFT)
    assert not desktop.is_busy((-1500, 100, -500, 900), mons, LEFT)   # already on the left
    assert not desktop.is_busy(None, mons, LEFT)                     # just the desktop
    assert not desktop.is_busy(game, mons, None)                     # WORK_MONITOR = "off"


def test_windows_go_to_the_middle_of_the_work_monitor():
    assert desktop.monitor_of((100, 100, 900, 700), [MAIN, LEFT]) is MAIN
    assert desktop.fit_on((100, 100, 900, 700), LEFT["work"]) == (-1360, 220, 800, 600)
    # too big for the left screen: shrunk to fit
    assert desktop.fit_on((0, 0, 2560, 1400), LEFT["work"]) == (-1920, 0, 1920, 1040)


def test_click_position_packs_into_lparam():
    assert desktop.lparam_xy(10, 20) == (20 << 16) | 10
    assert desktop.lparam_xy(-1, 0) == 0xFFFF


def test_restore_minimizes_new_windows_and_puts_back_moved_ones():
    normal = {"placement": (1, (0, 0, 800, 600)), "iconic": False}
    moved = {"placement": (1, (-1500, 0, -700, 600)), "iconic": False}
    before = {1: normal, 2: normal, 5: normal}
    after = {1: normal, 2: moved, 3: normal, 4: normal, 5: moved, 6: normal}
    on_left = {1, 2, 3, 4, 6}
    minimize, put_back = desktop.to_restore(before, after, lambda h: h in on_left, keep_hwnds={4})
    assert minimize == [3, 6]          # 4 is kept (the game the user asked for)
    assert put_back == [2]             # 5 was changed on the other monitor: the user did that
    assert desktop.to_restore(before, {7: {**normal, "iconic": True}}, lambda h: True) == ([], [])


def test_flags_for_type_and_keys():
    assert desktop._take_flag(["--to", "Spotify", "lofi", "beats"], "--to") == ("Spotify", ["lofi", "beats"])
    assert desktop._take_flag(["hello"], "--to") == (None, ["hello"])


def test_background_only_never_touches_the_real_mouse(monkeypatch):
    import config
    monkeypatch.setattr(config, "BACKGROUND_ONLY", True, raising=False)
    assert desktop.user_busy()          # no Windows calls needed: always background
    posted, real = [], []
    monkeypatch.setattr(desktop, "_post_click", lambda *a: posted.append(a) or False)
    monkeypatch.setattr(desktop, "_click_at", lambda *a: real.append(a))
    desktop._click(10, 20)              # even if nothing takes the posted click...
    assert posted and not real          # ...the real mouse is never moved


def test_find_window_survives_apps_retitling_their_window():
    wins = [(1, "Spotify Premium"), (2, "*hello from OpenVA - Notepad"), (3, "● main.py - Code")]
    assert desktop.find_window("notepad", wins) == wins[1]
    assert desktop.find_window("Untitled - Notepad", wins) == wins[1]    # retitled after typing
    assert desktop.find_window("hello from OpenVA - Notepad", wins) == wins[1]   # no "*"
    assert desktop.find_window("main.py - Code", wins) == wins[2]
    assert desktop.find_window("Discord", wins) is None
