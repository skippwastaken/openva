"""Does multi-step jobs on the PC ("open Prism Launcher and launch my PVP modpack").

The quick brain (brain.py) only picks from a fixed list of actions. When a request needs more,
it hands the job to this agent: Claude Code with a PowerShell tool, which can look around the
PC, find where things are installed, start programs with the right arguments, and, for apps
with no command line, drive their windows with the helpers in desktop.py.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

import config
from brain import find_claude

HERE = os.path.dirname(os.path.abspath(__file__))
DESKTOP_HELPERS = os.path.join(HERE, "desktop.py")

SYSTEM_PROMPT = f"""You are the hands of {config.ASSISTANT_NAME}, a voice assistant on the user's Windows PC.
The user asked for something out loud; do it on this PC with the PowerShell tool, then reply.

Your final reply is spoken aloud: one or two short, plain sentences saying what you did
(or what stopped you). No markdown, lists, paths or emoji.

How to work:
- Be quick: the user is waiting. Do the most direct thing that will work, check it worked, stop.
- To see what's open, use the desktop tool's `windows` command (below). If a command is
  refused, don't give up: do it another way.
- Find programs: Get-StartApps (name + AppID, launch with
  Start-Process "shell:AppsFolder\\<AppID>"), Start Menu and desktop shortcuts (.lnk, .url),
  "$env:LOCALAPPDATA\\Programs", "$env:ProgramFiles", "${{env:ProgramFiles(x86)}}", Steam
  libraries, and the uninstall registry keys (InstallLocation).
- Always start programs with Start-Process so you don't wait for them to close.
- Prefer a program's own command line, URI scheme or config files over clicking. Examples:
  Prism Launcher: instances are folders in "$env:APPDATA\\PrismLauncher\\instances" (the
  display name is the name= line of each instance.cfg), and
  `prismlauncher.exe --launch <folder name>` starts one. Steam games:
  Start-Process "steam://rungameid/<appid>". Spotify: "spotify:search:<words>".
- Names were spoken, so match loosely, but prefer the item whose name contains the most of
  the words the user said ("PVP modpack" means "uku's pvp modpack" over "PvP"). If two or more
  fit about equally well, don't guess: ask which one, naming them.
- Check that it really worked before saying so. After starting a game, wait and look for its
  process (Minecraft runs as java or javaw) or window. If it hasn't appeared after about 20
  seconds, the launcher is probably showing a question or error: take a screenshot, read it,
  and deal with it (press the obvious OK/Continue/Launch, never sign in, buy or delete).
  If you can't get it going, say what is on screen.
- Only when there is no other way, drive the app's window with the desktop tool:
  `& $env:OPENVA_PYTHON $env:OPENVA_DESKTOP <command> ...` where command is one of:
  windows [TITLE], place TITLE, focus TITLE, wait TITLE [SECONDS], keep TITLE,
  controls TITLE [TEXT] (lists named buttons/list items with their screen centres),
  press TITLE NAME [--double], screenshot [all] (then look at the PNG it names with the Read
  tool), click X Y [--right] [--double] (coordinates in that screenshot),
  type --to TITLE [--field NAME] [--replace] TEXT (adds to the box's text;
  --replace swaps it, e.g. for a search box), keys --to TITLE KEYS (enter, tab, down*3).
  TITLE is part of the window's title; apps retitle windows as you use them ("Untitled -
  Notepad" becomes "*hello - Notepad"), so use a short lasting part such as "Notepad".
  Look again after each step to check what happened.
- Work on the {getattr(config, "WORK_MONITOR", "left")} monitor. The user may be playing a game
  or busy on their other screen while you work, so never take the mouse, keyboard or focus
  from them (no SendKeys, mouse or focus tricks in PowerShell either): after starting a program, `wait` for its window (that puts it on the work
  monitor without focusing it); prefer press (UI Automation) over click; always give type and
  keys a window with --to. focus, click and screenshot already keep to the work monitor and
  work in the background.
- When the job ends, OpenVA puts the work monitor back as it was: it minimizes the windows you
  opened (music keeps playing) and returns the focus. If the user wants to see or use what you
  opened (they asked to open, show or launch it, like a game or a page to read), run
  `keep TITLE` for that window so it stays up.

Stay safe. Never delete, move or overwrite the user's files; never uninstall anything, change
system or security settings, buy anything, sign in, type passwords, or send messages or emails,
unless the user asked for exactly that. If the request is unclear or risky, do nothing and ask
a short question in your reply instead.
"""

# Commands the agent may never run, however it is asked.
DENY = ["PowerShell(Remove-Item *)", "PowerShell(rm *)", "PowerShell(del *)", "PowerShell(rd *)",
        "PowerShell(rmdir *)", "PowerShell(Format-Volume*)", "PowerShell(Format-Disk*)",
        "PowerShell(Clear-Disk*)",
        "PowerShell(Stop-Computer*)", "PowerShell(Restart-Computer*)", "PowerShell(shutdown*)",
        "PowerShell(Set-ExecutionPolicy*)", "PowerShell(reg delete*)", "PowerShell(Uninstall-*)",
        "Edit", "Write", "NotebookEdit"]


def console_python():
    """Our Python, as python.exe: when started hidden we run as pythonw.exe, which prints nothing."""
    exe = sys.executable
    folder, name = os.path.split(exe)
    if name.lower() == "pythonw.exe" and os.path.isfile(os.path.join(folder, "python.exe")):
        return os.path.join(folder, "python.exe")
    return exe


def _workdir():
    d = os.path.join(tempfile.gettempdir(), "voice-assistant-agent")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "system_prompt.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(SYSTEM_PROMPT)
    return d, path


def command(exe, prompt_file):
    exe = exe if isinstance(exe, list) else [exe]
    return [*exe, "-p", "--verbose",
            "--input-format", "stream-json", "--output-format", "stream-json",
            "--model", config.AGENT_MODEL,
            "--system-prompt-file", prompt_file,
            "--tools", "PowerShell,Read,Glob,Grep",
            "--allowedTools", "PowerShell,Read,Glob,Grep",
            "--disallowedTools", *DENY,
            "--permission-mode", "dontAsk",          # anything not allowed above is refused
            "--strict-mcp-config",                   # don't start the user's MCP servers
            "--max-turns", str(config.AGENT_MAX_STEPS),
            "--no-session-persistence"]


RECYCLE_AFTER = 20 * 60  # seconds; a waiting helper older than this is replaced
_next = None
_lock = threading.Lock()


def _start(exe):
    workdir, prompt_file = _workdir()
    env = dict(os.environ, OPENVA_DESKTOP=DESKTOP_HELPERS, OPENVA_WORKDIR=workdir,
               OPENVA_PYTHON=console_python(), CLAUDE_CODE_USE_POWERSHELL_TOOL="1")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    p = subprocess.Popen(command(exe, prompt_file), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                         cwd=workdir, env=env, creationflags=flags)
    p.started = time.monotonic()
    return p


def _fresh(p):
    return p is not None and p.poll() is None and time.monotonic() - p.started < RECYCLE_AFTER


def warm_up(exe=None):
    """Start the helper for the next job ahead of time (Claude Code takes a few seconds to
    start), so a job begins working the moment it's asked for. AGENT_PREWARM = False skips it."""
    global _next
    if not config.ALLOW_PC_CONTROL or not getattr(config, "AGENT_PREWARM", True):
        return
    exe = exe or find_claude()
    if not exe:
        return
    with _lock:
        if _fresh(_next):
            return
        old, _next = _next, None
        if old is not None:
            _kill(old)
        try:
            _next = _start(exe)
        except OSError:
            _next = None


def _take(exe):
    global _next
    with _lock:
        p, _next = _next, None
    if _fresh(p):
        return p
    if p is not None:
        _kill(p)
    return _start(exe)


def _kill(p):
    try:
        p.kill()
    except OSError:
        pass


def close():
    global _next
    with _lock:
        p, _next = _next, None
    if p is not None:
        _kill(p)


def _snapshot():
    """How the windows look before a job, or None (turned off, or not on Windows)."""
    if not getattr(config, "RESTORE_AFTER_JOBS", True) or os.name != "nt":
        return None
    try:
        import desktop
        desktop.clear_keep(_workdir()[0])
        return desktop.snapshot()
    except Exception as e:  # never let tidying up stop the job itself
        print(f"(Couldn't note the windows before the job: {e!r})")
        return None


def _tidy_up(snap):
    """Put the work monitor back as it was before the job (see desktop.restore)."""
    if snap is None:
        return
    try:
        import desktop
        desktop.restore(snap, desktop.read_keep(_workdir()[0]))
    except Exception as e:
        print(f"(Couldn't tidy up after the job: {e!r})")


def run_task(task, history=()):
    """Do the task; returns a short sentence to speak."""
    if not config.ALLOW_PC_CONTROL:
        return "Controlling your PC is turned off in the settings."
    exe = find_claude()
    if not exe:
        return "I need Claude Code installed to do that."
    snap = _snapshot()
    try:
        return _run(exe, task, history)
    finally:
        _tidy_up(snap)


def _run(exe, task, history):
    lines = [f"Earlier: user said {u!r}, you said {a!r}" for u, a in history]
    lines.append(f"Task: {task}")
    try:
        p = _take(exe)
    except OSError as e:
        print(f"(Agent failed to start: {e})")
        return "Sorry, I couldn't do that."
    timed_out = threading.Event()

    def stop():
        timed_out.set()
        _kill(p)
    timer = threading.Timer(config.AGENT_TIMEOUT, stop)
    timer.start()
    result, other = None, []
    try:
        message = {"type": "user", "message": {"role": "user", "content": "\n".join(lines)}}
        p.stdin.write(json.dumps(message) + "\n")
        p.stdin.close()  # one job per helper: it exits when done
        for line in p.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                other.append(line.strip())
                continue
            if event.get("type") == "result":
                result = event
                break
    except OSError as e:
        other.append(str(e))
    finally:
        timer.cancel()
        threading.Thread(target=warm_up, args=(exe,), daemon=True).start()  # ready for next time
    if timed_out.is_set():
        return "That took too long, so I stopped."
    if result is None:
        print(f"(Agent failed: {' '.join(other[-3:])[:300]})")
        return "Sorry, I couldn't do that."
    if result.get("subtype") == "error_max_turns":
        return "That took more steps than I'm allowed, so I stopped."
    if result.get("is_error"):
        print(f"(Agent failed: {str(result.get('result'))[:300]})")
        return "Sorry, I couldn't do that."
    return str(result.get("result") or "Done.").strip()
