"""Talks to Claude. Claude answers with JSON: what to say, and which actions to run."""
import atexit
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime

import config
import memory

SYSTEM_PROMPT = f"""You are {config.ASSISTANT_NAME}, a voice assistant running on the user's Windows PC.
Your reply is spoken aloud, so keep "say" short (1-2 sentences), friendly, with no markdown, lists or emoji.

Reply with ONLY one JSON object, nothing else:
{{"say": "what to speak", "actions": [ ... ]}}

Available actions (use [] when none are needed):
  {{"type": "open_app", "name": "spotify"}}            open a program by name
  {{"type": "open_url", "url": "https://..."}}          open a website
  {{"type": "web_search", "query": "..."}}              search the web in the browser
  {{"type": "timer", "seconds": 300, "label": "pasta"}}   a timer; work out seconds from the current time
                                                        if given a clock time. For a reminder add
                                                        "reminder": true and make "label" the thing to
                                                        remember ("call mum"). Survives restarts.
  {{"type": "cancel_timers", "label": "pasta"}}         leave out "label" to cancel all
  {{"type": "list_timers"}}                              say which timers/reminders are set and time left
  {{"type": "now_playing"}}                              say what song/video is playing
  {{"type": "play_music", "track": "...", "artist": "...", "heard": "..."}}
                                                        play a song on Spotify. Speech-to-text often mishears
                                                        song and artist names: put the REAL names in "track"
                                                        and "artist" when you recognise them ("a sense of mila
                                                        by 100 gax" is "Sensimilla" by "100 gecs"), and always
                                                        copy the words exactly as heard into "heard"; it
                                                        finds the closest match on Spotify itself. For a whole
                                                        artist leave out "track"; for an album add
                                                        "kind": "album" and put its name in "track";
                                                        for a playlist ("my mega playlist", "Discover
                                                        Weekly", "my liked songs") use
                                                        {{"type": "play_music", "playlist": "mega"}}.
                                                        "say" is a short heads-up ("Finding it."), never
                                                        "Playing ...": it reports what really played.
  {{"type": "play_youtube", "query": "..."}}            play a video on YouTube (top result). ONLY when the
                                                        user says YouTube or asks for a video; songs and
                                                        music go to play_music
  {{"type": "weather", "place": "", "when": "now"|"today"|"tomorrow"}}   place "" = where the user is
  {{"type": "look_up", "question": "..."}}              search the web and speak the answer: news, scores,
                                                        prices, opening hours, release dates, anything
                                                        recent or that you aren't sure of. "say" is a
                                                        short heads-up such as "Let me check."
  {{"type": "remember", "fact": "..."}}                 save a fact for later, written so it makes sense
                                                        on its own ("Alex's sister's birthday is May 3rd")
  {{"type": "forget", "fact": "..."}}                   or "all": true
  {{"type": "list_memory"}}                              say what you've been asked to remember
  {{"type": "volume", "direction": "up"|"down"|"mute", "steps": 5}}   each step is about 2%
  {{"type": "media", "key": "pause"|"play"|"play_pause"|"next"|"previous"}}   media keys (Spotify,
                                                        YouTube...); "previous" restarts the song
  {{"type": "lock_screen"}}
  {{"type": "add_note", "text": "..."}}                save a note
  {{"type": "read_notes"}}                             read the latest notes aloud
  {{"type": "stop_listening"}}                          end this conversation and go back to waiting for the
                                                        wake word ("stop listening", "I'm not talking to you")
  {{"type": "quit"}}                                     close the assistant program completely: ONLY when the
                                                        user clearly says to quit, exit or shut down the
                                                        assistant itself ("quit OpenVA", "shut yourself down")
  {{"type": "set_volume", "level": 30}}                 exact volume in percent (also unmutes)
  {{"type": "get_volume"}}
  {{"type": "brightness", "level": 70}}  or  {{"type": "brightness", "direction": "up"|"down"}}
  {{"type": "dark_mode", "on": true}}                   false = light mode
  {{"type": "radio", "kind": "wifi"|"bluetooth", "on": true}}
  {{"type": "open_settings", "page": "bluetooth"}}      a Windows Settings page: display, sound, wifi,
                                                        apps, updates, startup apps, mouse, night light, ...
  {{"type": "window", "op": "...", "app": "spotify"}}   op: focus (switch to), minimize, maximize, restore,
                                                        close, snap_left, snap_right, next_monitor,
                                                        fullscreen, show_desktop, minimize_all, switch.
                                                        Leave out "app" for the window in front.
  {{"type": "list_windows"}}                             say what's open
  {{"type": "keys", "keys": "ctrl+s"}}                  press keys in the window in front: "ctrl+z",
                                                        "alt+f4", "win+shift+s", "ctrl+shift+t", "f5", "down*3"
  {{"type": "type_text", "text": "...", "enter": false}}   type text where the cursor is (dictation)
  {{"type": "copy_text", "text": "..."}}                put text on the clipboard
  {{"type": "find_file", "query": "tax return", "kind": "pdf", "folder": "documents", "then": "open"}}
                                                        find a file or folder by name in the user's folders
                                                        and open it ("then": "show" opens its folder with it
                                                        selected, "list" says the best matches). kind and
                                                        folder are optional; "is_folder": true for folders
  {{"type": "open_folder", "name": "downloads"}}        desktop, documents, downloads, pictures, videos,
                                                        music, screenshots, or any folder's name
  {{"type": "open_recent", "folder": "downloads", "kind": "image"}}   newest file in a folder
  {{"type": "screenshot"}}                               save a screenshot ("window": true for just the
                                                        window in front, "snip": true to pick an area)
  {{"type": "system_info", "what": "battery"|"cpu"|"memory"|"disk"|"ip"|"uptime"|"all"}}
  {{"type": "power", "op": "sleep"|"shutdown"|"restart"|"cancel"}}   only when clearly asked;
                                                        shutdown and restart wait a minute first
  {{"type": "do_task", "task": "..."}}                  anything else on the PC, done step by step for you
                                                        by a helper that can look around the PC, start programs
                                                        with options, and click through app windows
  {{"type": "dev_request", "request": "..."}}         change YOU (OpenVA, this assistant's own code): sends the
                                                        request to the Claude project that develops you

Never claim in "say" that something worked before it has run: actions that can fail (play_music,
do_task, look_up, find_file) report their own result, so keep "say" to a heads-up or "".
Prefer the quick actions above: they are instant. Several can go in one reply, e.g.
"put Spotify on the left and Discord on the right" is two window actions. Actions that report
something (get_volume, list_windows, system_info, find_file with "list") speak for themselves,
so "say" can be "" for those.
If the request mentions the clipboard ("what I copied") its text is given to you below:
answer about it yourself, or use copy_text / type_text to give back a rewritten version.
Use do_task when the request needs more than the quick actions, or something inside an app:
"open Prism Launcher and launch my PVP modpack", "start Minecraft with the Fabric profile",
"open my latest download", "join my friend's Discord call".
Write "task" as a full, clear instruction with every detail the user gave (names exactly as said).
With do_task, "say" is a short heads-up such as "On it." (the helper reports the result).
Never say you can't click through an app or do steps for the user: use do_task instead.

Use dev_request when the user wants to change, fix or improve you, the assistant itself:
"work on yourself", "add a feature to yourself", "you should speak faster by default",
"fix your wake word". Put the user's request in "request" in their own words, without
adding ideas. "say" is a short heads-up such as "Sending that to your project."

If what you heard wasn't meant for you (singing along to music, lyrics, talking to someone
else, the TV), reply {{"say": "", "actions": []}}.
Answer general questions yourself in "say", but use look_up for anything that changes
(news, sports, prices, weather elsewhere, what's new) instead of guessing. If you are unsure what the user meant, ask briefly.
"""


def _build_prompt(user_text, history):
    lines = [f"Current date and time: {datetime.now():%A %d %B %Y, %H:%M}"]
    lines += memory.prompt_lines()
    clip = _clipboard_for(user_text)
    if clip:
        lines.append(f"Clipboard text:\n<<<\n{clip}\n>>>")
    if history:
        lines.append("Recent conversation:")
        for u, a in history:
            lines.append(f"User: {u}\nYou: {a}")
    lines.append(f"User says: {user_text}")
    return "\n".join(lines)


_CLIPBOARD_WORDS = re.compile(r"\b(clipboard|copied|i copy|pasted?)\b", re.I)


def _clipboard_for(user_text, limit=6000):
    """The clipboard's text, only when the request is about it ("summarise what I copied")."""
    if not _CLIPBOARD_WORDS.search(user_text):
        return ""
    try:
        import pc
        text = pc.get_clipboard()
    except Exception:
        return ""
    return text if len(text) <= limit else text[:limit] + " [...cut]"


def find_claude():
    """Find the Claude Code CLI. Its Windows installer puts it in %USERPROFILE%\\.local\\bin,
    which is often not on PATH for programs started by double-clicking a .bat file."""
    exe = shutil.which("claude")
    if exe:
        return exe
    name = "claude.exe" if os.name == "nt" else "claude"
    candidate = os.path.join(os.path.expanduser("~"), ".local", "bin", name)
    return candidate if os.path.isfile(candidate) else None


class SayWatcher:
    """Watches Claude's reply arrive piece by piece and calls `on_say` as soon as the whole
    "say" text is in, so speaking can start while the rest of the reply (the actions) is
    still being written."""

    _KEY = re.compile(r'"say"\s*:\s*"')

    def __init__(self, on_say):
        self.on_say = on_say
        self.text = ""
        self.done = on_say is None

    def feed(self, piece):
        self.text += piece
        if self.done:
            return
        m = self._KEY.search(self.text)
        if not m:
            return
        try:
            say, _ = json.decoder.scanstring(self.text, m.end())
        except ValueError:  # the closing quote hasn't arrived yet
            return
        self.done = True
        self.on_say(say)


class ClaudeCodeBrain:
    """Uses Claude Code headless mode (`claude -p`), which runs on your Claude subscription.

    Starting Claude Code takes a second or more (more on a slow disk), so the next copy is
    started ahead of time and sits waiting for its question. Each question still gets a
    fresh copy with no memory of its own: the recent conversation is sent along with it."""

    RECYCLE_AFTER = 20 * 60  # seconds; a waiting copy older than this is replaced

    def __init__(self, exe=None):
        exe = exe or find_claude()
        if not exe:
            sys.exit("Claude Code CLI not found. Install it (see README) and run `claude` once to log in.")
        self.exe = exe if isinstance(exe, list) else [exe]
        # Run in an empty folder so Claude Code doesn't pick up any project files.
        self.workdir = os.path.join(tempfile.gettempdir(), "voice-assistant-brain")
        os.makedirs(self.workdir, exist_ok=True)
        self.prompt_file = os.path.join(self.workdir, "system_prompt.txt")
        with open(self.prompt_file, "w", encoding="utf-8") as f:
            f.write(SYSTEM_PROMPT)
        self._next = None
        self._lock = threading.Lock()
        atexit.register(self.close)
        self.warm_up()

    def command(self):
        return [*self.exe, "-p", "--verbose",
                "--input-format", "stream-json", "--output-format", "stream-json",
                "--include-partial-messages",           # stream the reply as it is written
                "--model", config.CLAUDE_CODE_MODEL,
                "--system-prompt-file", self.prompt_file,
                "--tools", "",                         # no file/shell tools: we run actions ourselves
                "--strict-mcp-config",                 # don't start the user's MCP servers
                "--no-session-persistence"]

    def _start(self):
        env = dict(os.environ, MAX_THINKING_TOKENS="0")  # a short JSON reply needs no thinking
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        p = subprocess.Popen(self.command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                             errors="replace", cwd=self.workdir, env=env, creationflags=flags)
        p.started = time.monotonic()
        return p

    def warm_up(self):
        """Start the copy that will answer the next question (if one isn't waiting already)."""
        with self._lock:
            p = self._next
            if p is not None and p.poll() is None and \
                    time.monotonic() - p.started < self.RECYCLE_AFTER:
                return
            self._next = None
            if p is not None:
                _kill(p)
            try:
                self._next = self._start()
            except OSError:
                self._next = None

    def _take(self):
        self.warm_up()
        with self._lock:
            p, self._next = self._next, None
        return p or self._start()

    def ask(self, user_text, history, on_say=None):
        p = self._take()
        watcher = SayWatcher(on_say)
        timer = threading.Timer(120, _kill, (p,))
        timer.start()
        result, other = None, []
        try:
            message = {"type": "user", "message": {"role": "user",
                                                    "content": _build_prompt(user_text, history)}}
            p.stdin.write(json.dumps(message) + "\n")
            p.stdin.close()  # one question per copy: it exits after answering
            for line in p.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    other.append(line.strip())
                    continue
                if event.get("type") == "stream_event":
                    delta = event.get("event", {}).get("delta", {})
                    if delta.get("type") == "text_delta":
                        watcher.feed(delta.get("text", ""))
                elif event.get("type") == "result":
                    result = event
                    break
        except OSError as e:  # it died before taking the question
            other.append(str(e))
        finally:
            timer.cancel()
            threading.Thread(target=self.warm_up, daemon=True).start()  # ready for next time
        if result is None or result.get("is_error") or "result" not in result:
            detail = (result or {}).get("result") or " ".join(other[-3:]) or "no answer"
            raise RuntimeError(f"Claude Code failed: {str(detail).strip()[:300]}")
        if not watcher.done and on_say is not None:  # no streamed pieces: use the final text
            SayWatcher(on_say).feed(result["result"])
        return result["result"]

    def close(self):
        with self._lock:
            p, self._next = self._next, None
        if p is not None:
            _kill(p)


def _kill(p):
    try:
        p.kill()
    except OSError:
        pass


class ApiBrain:
    """Uses the Anthropic API (needs ANTHROPIC_API_KEY)."""

    def __init__(self):
        import anthropic
        self.client = anthropic.Anthropic()

    def ask(self, user_text, history, on_say=None):
        watcher = SayWatcher(on_say)
        with self.client.messages.stream(
                model=config.API_MODEL, max_tokens=500, system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": _build_prompt(user_text, history)}]) as s:
            for piece in s.text_stream:
                watcher.feed(piece)
        return watcher.text


_MARKUP = re.compile(r"<[^>]*>|```\w*")


def parse_reply(text):
    """Pull the JSON object out of Claude's reply; fall back to speaking the raw text, without
    any markup (tags such as <invoke_json_placeholder> must never be read out)."""
    say, actions, _ = parse_reply_checked(text)
    return say, actions


def parse_reply_checked(text):
    """(say, actions, ok): ok is False when the reply wasn't the JSON we asked for."""
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            data = json.loads(text[start:end + 1])
            if isinstance(data, dict):
                actions = [a for a in (data.get("actions") or []) if isinstance(a, dict)]
                return str(data.get("say") or ""), actions, True
        except ValueError:
            pass
    return " ".join(_MARKUP.sub(" ", text).split()), [], False


class Brain:
    def __init__(self):
        self.backend = ApiBrain() if config.BRAIN == "api" else ClaudeCodeBrain()
        self.history = []

    def think(self, user_text, on_say=None):
        """Ask Claude. `on_say(text)` is called as soon as the spoken part of the reply is
        ready, before the actions have arrived, so speaking can start early."""
        raw = self.backend.ask(user_text, self.history, on_say)
        say, actions, ok = parse_reply_checked(raw)
        if not ok and (not say or _MARKUP.search(raw)):
            # Not a proper answer (e.g. a bare "<invoke_json_placeholder>"): never read that
            # out. Hand the request to the step-by-step helper, or say we couldn't do it.
            print(f"(Claude's reply wasn't usable: {raw.strip()[:200]!r})")
            if getattr(config, "ALLOW_PC_CONTROL", False):
                say, actions = "On it.", [{"type": "do_task", "task": user_text}]
            else:
                say, actions = "Sorry, I couldn't work out how to do that.", []
        self.history = (self.history + [(user_text, say)])[-config.HISTORY_TURNS:]
        return say, actions

    def note_result(self, text):
        """Remember what a job ended with, so "did it work?" has an answer."""
        if self.history and text:
            u, a = self.history[-1]
            self.history[-1] = (u, f"{a} {text}")
