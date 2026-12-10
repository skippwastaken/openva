"""Tests for agent.py (the multi-step job runner). Claude Code itself is faked by
tests/fake_claude.py, which streams its reply the way the real one does."""
import json
import os
import sys
import time
from unittest import mock

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import agent  # noqa: E402

FAKE = [sys.executable, os.path.join(HERE, "fake_claude.py")]


@pytest.fixture(autouse=True)
def fake(monkeypatch, tmp_path):
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    monkeypatch.setattr(agent, "find_claude", lambda: FAKE)
    monkeypatch.setattr(agent.config, "ALLOW_PC_CONTROL", True)
    yield log
    agent.close()


def _calls(log):
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def test_speaks_the_result_and_passes_the_task(fake, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_REPLY", "PVP Modpack is launching.")
    said = agent.run_task("Launch PVP Modpack in Prism Launcher", [("hi", "hello")])
    assert said == "PVP Modpack is launching."
    q = _calls(fake)[0]["question"]
    assert "Task: Launch PVP Modpack in Prism Launcher" in q and "'hi'" in q


def test_helper_is_started_ahead_and_reused(fake, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_REPLY", "Done it.")
    agent.warm_up()
    waiting = agent._next
    assert waiting is not None and waiting.poll() is None
    assert agent.run_task("open notepad") == "Done it."
    assert waiting.wait(timeout=5) is not None  # that copy did the job and exited
    for _ in range(50):  # and a new one is started for next time
        if agent._next is not None:
            break
        time.sleep(0.05)
    assert agent._next is not None and agent._next is not waiting


def test_prewarm_can_be_turned_off(monkeypatch):
    monkeypatch.setattr(agent.config, "AGENT_PREWARM", False, raising=False)
    agent.warm_up()
    assert agent._next is None


def test_command_limits_tools_and_blocks_deleting():
    cmd = agent.command("claude", "prompt.txt")
    assert cmd[cmd.index("--tools") + 1] == "PowerShell,Read,Glob,Grep"
    assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk"
    assert "PowerShell(Remove-Item *)" in cmd and "Write" in cmd


def test_environment_for_desktop_helpers(monkeypatch):
    seen = {}
    real = agent.subprocess.Popen

    def spy(cmd, **kw):
        seen.update(kw["env"])
        return real(cmd, **kw)
    monkeypatch.setattr(agent.subprocess, "Popen", spy)
    agent.run_task("x")
    assert seen["OPENVA_DESKTOP"].endswith("desktop.py")
    assert seen["CLAUDE_CODE_USE_POWERSHELL_TOOL"] == "1"


def test_failures_become_short_sentences(monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "crash")
    assert "couldn't" in agent.run_task("x")
    agent.close()
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "max_turns")
    assert "steps" in agent.run_task("x")
    agent.close()
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "hang")
    monkeypatch.setattr(agent.config, "AGENT_TIMEOUT", 1)
    assert "too long" in agent.run_task("x")


def test_can_be_turned_off():
    with mock.patch.object(agent.config, "ALLOW_PC_CONTROL", False):
        assert "turned off" in agent.run_task("anything")


def test_job_puts_the_screen_back_afterwards(monkeypatch):
    calls = []
    monkeypatch.setattr(agent, "_snapshot", lambda: calls.append("snap") or {"windows": {}})
    monkeypatch.setattr(agent, "_tidy_up", lambda snap: calls.append(("tidy", snap)))
    agent.run_task("x")
    assert calls == ["snap", ("tidy", {"windows": {}})]


def test_prompt_names_the_work_monitor():
    assert "Work on the left monitor" in agent.SYSTEM_PROMPT
    assert "keep TITLE" in agent.SYSTEM_PROMPT


def test_deny_list_blocks_disk_formatting_but_not_format_table():
    assert "PowerShell(Format-Volume*)" in agent.DENY and "PowerShell(Format-Disk*)" in agent.DENY
    assert "PowerShell(Format-*)" not in agent.DENY  # it also refused "... | Format-Table"
