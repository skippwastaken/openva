"""Tests for devlink.py (voice requests to the Claude project). No network: urlopen is faked."""
import io
import json
import os
import sys
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import devlink  # noqa: E402


def test_match_prefixes():
    assert devlink.match("work on yourself: add a dark mode") == "add a dark mode"
    assert devlink.match("Work on yourself, make the beep quieter.") == "make the beep quieter."
    assert devlink.match("okay improve yourself so you talk faster") == "so you talk faster"
    assert devlink.match("dev request fix the tray icon") == "fix the tray icon"
    assert devlink.match("work on yourself") == ""
    assert devlink.match("open spotify") is None
    assert devlink.match("how do I work on myself") is None


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _send(tmp_path, token="sk-ant-oat01-abc", urlopen=None):
    sent = []

    def fake(req, timeout=0):
        sent.append(req)
        if urlopen:
            return urlopen(req)
        return _Resp(json.dumps({"type": "routine_fire",
                                 "claude_code_session_url": "https://claude.ai/code/session_x"}).encode())
    with mock.patch.object(devlink, "TOKEN_FILE", str(tmp_path / "tok.txt")), \
         mock.patch.object(devlink, "LOG_FILE", str(tmp_path / "log.txt")), \
         mock.patch.object(devlink.config, "ALLOW_DEV_REQUESTS", True), \
         mock.patch.dict(os.environ, {"OPENVA_DEV_TOKEN": token}), \
         mock.patch.object(devlink, "_git", lambda *a: "multi-step-tasks"), \
         mock.patch.object(devlink.urllib.request, "urlopen", fake):
        said = devlink.send("add a dark mode", heard="Claude work on yourself add a dark mode")
    return said, sent


def test_send_posts_to_the_routine(tmp_path):
    said, sent = _send(tmp_path)
    assert said.startswith("Sent.")
    req = sent[0]
    assert req.full_url == devlink.fire_url() and req.get_method() == "POST"
    assert req.get_header("Authorization") == "Bearer sk-ant-oat01-abc"
    text = json.loads(req.data)["text"]
    assert "Spoken request: add a dark mode" in text and "branch multi-step-tasks" in text
    assert "session_x" in (tmp_path / "log.txt").read_text()


def test_send_without_token_explains_setup(tmp_path):
    said, sent = _send(tmp_path, token="")
    assert "dev link" in said and sent == []


def test_send_reports_rejected_token(tmp_path):
    def boom(req):
        raise urllib.error.HTTPError(req.full_url, 401, "no", {}, io.BytesIO(b"{}"))
    said, _ = _send(tmp_path, urlopen=boom)
    assert "token" in said


def test_dev_request_action(tmp_path):
    import actions
    with mock.patch.object(actions.devlink, "send", return_value="Sent.") as send:
        assert actions.run({"type": "dev_request", "request": "add X"}, print, lambda: 0) == "Sent."
    send.assert_called_once_with("add X")


def test_assistant_sends_work_on_yourself_without_the_brain():
    import assistant
    brain = mock.MagicMock(history=[])
    spoken = []
    with mock.patch.object(assistant, "speak", lambda t, **k: spoken.append(t)), \
         mock.patch.object(assistant.devlink, "send", return_value="Sent.") as send:
        assistant.handle(brain, "work on yourself")          # asks what to change
        assistant.handle(brain, "make the beep quieter")     # ...and sends the answer
        assistant.handle(brain, "work on yourself: add a dark mode")
    brain.think.assert_not_called()
    assert spoken == ["What should I change about myself?", "Sent.", "Sent."]
    assert [c.args[0] for c in send.call_args_list] == ["make the beep quieter", "add a dark mode"]
