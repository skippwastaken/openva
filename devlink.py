"""Sends "work on yourself" requests to the Claude project where OpenVA is developed.

Say "Claude, work on yourself: make the beep quieter" and the request goes to a Claude Code
cloud scheduled task that lives in your Claude project. Each request starts a new thread
there, which makes the change in the OpenVA repo and opens a draft pull request.

It works through the scheduled task's API trigger: an HTTPS POST with a bearer token.
One-time setup (see README): add an API trigger to the task at claude.ai/code/routines,
then run dev-link.bat and paste the token. The token is kept in dev_token.txt (never committed).

    python devlink.py setup            save the token
    python devlink.py send "add X"     send a request without talking (starts a real thread)
"""
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime

import config

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(HERE, "dev_token.txt")
LOG_FILE = os.path.join(HERE, "dev_requests.log")
API_VERSION = "2023-06-01"
BETA = "experimental-cc-routine-2026-04-01"

# "work on yourself: add a dark mode", "improve yourself, ...", "dev request ..." go straight
# here without asking the brain first, so the exact words are sent.
_PREFIX = re.compile(
    r"^\W*(?:(?:hey|ok|okay)\W+)?(?:please\W+)?"
    r"(?:work on yourself|improve yourself|upgrade yourself|update yourself|"
    r"dev(?:eloper)? request|tell (?:the|my) project)\b\W*(.*)$",
    re.IGNORECASE | re.DOTALL)


def match(text):
    """The request part of "work on yourself: <request>", or None if it isn't a dev request.
    Returns "" when the prefix was said with nothing after it."""
    m = _PREFIX.match(text or "")
    return m.group(1).strip() if m else None


def fire_url():
    return f"https://api.anthropic.com/v1/claude_code/routines/{config.DEV_ROUTINE_ID}/fire"


def load_token():
    token = os.environ.get("OPENVA_DEV_TOKEN", "").strip()
    if token:
        return token
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


def _git(*args):
    try:
        r = subprocess.run(["git", "-C", HERE, *args], capture_output=True, text=True,
                           timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def build_payload(request, heard=None):
    """What the project thread sees: the request, plus which code is running on the PC,
    so the thread starts from the branch you actually have."""
    lines = [f"Spoken request: {request}"]
    if heard and heard.strip() != request.strip():
        lines.append(f"Exact words heard: {heard}")
    branch, commit = _git("rev-parse", "--abbrev-ref", "HEAD"), _git("rev-parse", "--short", "HEAD")
    if branch:
        lines.append(f"OpenVA on the PC is running branch {branch} at commit {commit}.")
    lines.append(f"Sent {datetime.now():%A %d %B %Y, %H:%M} (PC local time).")
    return "\n".join(lines)


def _log(line):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%Y-%m-%d %H:%M}] {line}\n")
    except OSError:
        pass


def send(request, heard=None):
    """Start a project thread for the request. Returns a short sentence to speak."""
    if not config.ALLOW_DEV_REQUESTS:
        return "Sending requests to work on myself is turned off in the settings."
    request = (request or "").strip()
    if not request:
        return "What should I work on? Say work on yourself, then the change."
    token = load_token()
    if not token:
        return "I'm not linked to your Claude project yet. Run dev link dot bat to set it up."
    body = json.dumps({"text": build_payload(request, heard)}).encode("utf-8")
    req = urllib.request.Request(fire_url(), data=body, method="POST", headers={
        "Authorization": f"Bearer {token}", "anthropic-version": API_VERSION,
        "anthropic-beta": BETA, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            out = json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        _log(f"FAILED {e.code}: {request}")
        print(f"(Dev request failed: HTTP {e.code} {e.read()[:300]!r})")
        if e.code == 401:
            return "Your Claude project turned down my token. Run dev link dot bat with a new one."
        if e.code == 429:
            return "I've sent too many requests this hour. Try again later."
        if e.code == 400:
            return "Your Claude project didn't accept that. The task may be paused."
        return "I couldn't reach your Claude project."
    except (OSError, ValueError) as e:
        _log(f"FAILED {e}: {request}")
        print(f"(Dev request failed: {e})")
        return "I couldn't reach your Claude project."
    url = out.get("claude_code_session_url", "")
    _log(f"sent: {request}  ->  {url}")
    print(f"(Dev request sent: {url})")
    return "Sent. A thread in your Claude project is on it, and you'll get a pull request."


def _setup():
    print("Link OpenVA to your Claude project.\n")
    print("1. Open https://claude.ai/code/routines and click 'OpenVA voice dev request'.")
    print("2. Edit it, add an API trigger (Trigger row, +, API) and click Generate token.")
    print("3. Paste the token here (it starts with sk-ant-oat01-).\n")
    token = input("Token: ").strip()
    if not token.startswith("sk-ant-"):
        sys.exit("That doesn't look like a token, nothing saved.")
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        f.write(token + "\n")
    print(f"\nSaved to {TOKEN_FILE}. Now say: \"Claude, work on yourself: <what to change>\".")


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "setup":
        _setup()
    elif len(sys.argv) >= 3 and sys.argv[1] == "send":
        print(send(" ".join(sys.argv[2:])))
    else:
        print(__doc__)
