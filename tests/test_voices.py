"""Tests for voices.py: saving the choice and keeping the speaker in step (no Windows needed)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import voices  # noqa: E402


def voice(name, kind, lang="English (US)", english=True):
    return {"id": f"{name}-{kind}", "name": name, "full_name": name, "gender": "female",
            "language": lang, "english": english, "kind": kind, "token": f"token-{name}-{kind}"}


def use_tmp(monkeypatch, tmp_path):
    monkeypatch.setattr(voices, "SETTINGS_FILE", str(tmp_path / "settings.json"))


def test_first_launch_until_saved(monkeypatch, tmp_path):
    use_tmp(monkeypatch, tmp_path)
    assert voices.load() == {} and not voices.has_choice()
    voices.save(voice="Zira-modern", rate=2)
    voices.save(rate=3)
    assert voices.load() == {"voice": "Zira-modern", "rate": 3}
    assert voices.has_choice()


def test_closing_the_picker_counts_as_a_choice(monkeypatch, tmp_path):
    use_tmp(monkeypatch, tmp_path)
    voices.save(voice="")
    assert voices.has_choice()


def test_broken_settings_file_is_ignored(monkeypatch, tmp_path):
    use_tmp(monkeypatch, tmp_path)
    (tmp_path / "settings.json").write_text("{not json")
    assert voices.load() == {}


def test_sorting_and_twins():
    listed = voices.sort_voices([
        voice("Zira", "classic"), voice("Hortense", "modern", "French", False),
        voice("Zira", "modern"), voice("David", "classic"), voice("David", "classic"),
    ])
    assert [(v["name"], v["kind"]) for v in listed] == [
        ("David", "classic"), ("Zira", "modern"), ("Hortense", "modern")]
    zira = listed[1]
    assert zira["fallback"]["id"] == "Zira-classic"
    assert voices.find(listed, "Zira-classic") is zira  # a classic pick still finds its twin
    assert voices.find(listed, "") is None and voices.find(listed, None) is None


class FakeSapi:
    def __init__(self, refuse=()):
        self.refuse = refuse
        self._voice = None
        self.Rate = 0

    @property
    def Voice(self):
        return self._voice

    @Voice.setter
    def Voice(self, token):
        if token in self.refuse:
            raise OSError("can't load that voice")
        self._voice = token


def test_set_voice_falls_back_to_classic_twin():
    zira = voices.sort_voices([voice("Zira", "classic"), voice("Zira", "modern")])[0]
    sapi = FakeSapi(refuse={"token-Zira-modern"})
    voices.set_voice(sapi, zira)
    assert sapi.Voice == "token-Zira-classic"


def test_follower_applies_changes_once(monkeypatch, tmp_path):
    use_tmp(monkeypatch, tmp_path)
    installed = [voice("David", "modern"), voice("Zira", "modern")]
    looks = []
    monkeypatch.setattr(voices, "list_voices", lambda sapi=None: looks.append(1) or installed)
    sapi = FakeSapi()
    f = voices.Follower(sapi, default_rate=1)
    f.refresh()                       # nothing saved yet: Windows default, config rate
    assert sapi.Voice is None and sapi.Rate == 1
    voices.save(voice="Zira-modern", rate=4)
    f.refresh()
    f.refresh()
    assert sapi.Voice == "token-Zira-modern" and sapi.Rate == 4
    assert len(looks) == 1            # only looked the voices up when the file changed
    voices.save(voice="gone-voice", rate=99)
    os.utime(voices.SETTINGS_FILE, ns=(1, 1))  # make sure the change is noticed
    f.refresh()
    assert sapi.Voice == "token-Zira-modern" and sapi.Rate == 10  # kept the old voice, clamped rate
