"""Voice assistant: wake word -> record -> transcribe -> Claude -> speak + act.

Run:  python assistant.py          (voice mode)
      python assistant.py --text   (type instead of talking; good for testing)
"""
import atexit
import queue
import re
import sys
import threading

import agent
import config
import actions
import devlink
import music
import quick
import status
import timing
import voices
from brain import Brain

running = True


def stop():
    global running
    running = False


# ---------- Speaking (Windows built-in voice, on its own thread) ----------
_speech_q = queue.Queue()


def _speaker():
    import comtypes
    import comtypes.client
    comtypes.CoInitialize()
    voice = comtypes.client.CreateObject("SAPI.SpVoice")
    voice.Rate = config.VOICE_RATE
    chosen = voices.Follower(voice, config.VOICE_RATE)  # the voice picked in picker.py
    while True:
        text, beep, done = _speech_q.get()
        if beep:
            import winsound
            winsound.Beep(880, 300)
        before = status.get_state()
        if text:
            try:
                chosen.refresh()
            except Exception as e:
                print(f"(Couldn't switch voice: {e})")
            if timing.waiting_for_speech:
                timing.mark("first words")
            status.set_state("speaking")
            voice.Speak(text)
        if _speech_q.empty() and status.get_state() == "speaking":
            # back to what it was doing: "thinking" if a job is still running, else waiting
            status.set_state(before if before != "speaking" else "idle")
        done.set()


def speak(text, beep=False, wait=False):
    if text:  # speak("", wait=True) only waits for the queue: nothing to show
        print(f"{config.ASSISTANT_NAME}: {text}")
    done = threading.Event()
    _speech_q.put((text, beep, done))
    if wait:
        done.wait()


# ---------- Handling one request ----------
_awaiting_dev_request = False  # said "work on yourself" with nothing after it


def handle(brain, user_text):
    """Answer one request. Returns True to listen for a follow-up afterwards."""
    print(f"You: {user_text}")
    status.set_state("thinking")
    global _awaiting_dev_request
    request = user_text if _awaiting_dev_request else devlink.match(user_text)
    _awaiting_dev_request = False
    if request is not None and request.lower().strip(" .!") in ("never mind", "nevermind", "cancel", "nothing"):
        speak("Okay.", wait=True)
        return False
    if request == "":  # just "work on yourself": the next thing said is the request
        _awaiting_dev_request = True
        speak("What should I change about myself?", wait=True)
        return True
    if request is not None:  # "work on yourself: ..." goes straight to the Claude project
        reply = devlink.send(request, heard=user_text)
        brain.history = (brain.history + [(user_text, reply)])[-config.HISTORY_TURNS:]
        speak(reply, wait=True)
        return True
    spoken = []

    def say_early(text):  # the spoken part of the reply is ready: start speaking right away
        if text:
            spoken.append(text)
            speak(text)
            timing.mark("reply ready")

    try:
        instant = quick.match(user_text)
    except Exception as e:  # a bad pattern must never stop a request: ask Claude instead
        print(f"(Instant command check failed: {e!r})")
        instant = None
    if instant is not None:  # "volume up", "open Spotify"...: done without asking Claude
        say, todo = instant
        timing.mark("instant")
        done = say or "Done: " + ", ".join(a.get("type", "") for a in todo)
        brain.history = (brain.history + [(user_text, done)])[-config.HISTORY_TURNS:]
    else:
        try:
            say, todo = brain.think(user_text, on_say=say_early)
        except Exception as e:  # keep running whatever goes wrong
            speak(f"Sorry, something went wrong. {e}", wait=True)
            return True
    timing.mark("answered")
    todo = music.fix_actions(user_text, todo)
    todo = [a if a.get("type") != "quit" or asked_to_quit(user_text) else {"type": "stop_listening"}
            for a in todo]
    if spoken:
        say = ""
    if say and any(a.get("type") == "do_task" for a in todo):
        speak(say)  # "On it", while the job starts
        say = ""
    results = [r for r in (actions.run(a, speak, stop, brain.history) for a in todo) if r]
    brain.note_result(" ".join(results))
    reply = " ".join([say] + results).strip()
    if reply:
        speak(reply)
    speak("", wait=True)  # let everything queued finish before listening again
    return wants_follow_up(todo)


_QUIT = re.compile(
    r"\b(?:quit|exit|close|shut\s*down|turn\s*off|switch\s*off|kill|stop\s+running|end)\b.*"
    r"\b(?:yourself|openva|open va|the assistant|assistant|claude|the program|voice assistant)\b|"
    r"\b(?:shut|turn|switch)\s+(?:yourself|openva|open va|the assistant|claude)\s+(?:down|off)\b",
    re.I)


def asked_to_quit(user_text):
    """Did the user clearly ask to close the assistant itself ("quit OpenVA", "shut yourself
    down")? "Stop listening to me, I'm singing" must never close it."""
    return bool(_QUIT.search(user_text or ""))


_MUSIC_ACTIONS = {"play_music", "play_youtube", "media"}


def wants_follow_up(todo):
    """Keep listening for a follow-up after this reply? Not when the conversation was ended,
    and not with music on: it would hear the song, or the user singing along, as a request."""
    kinds = {a.get("type") for a in todo}
    if kinds & ({"stop_listening", "quit"} | _MUSIC_ACTIONS):
        return False
    try:
        import pc
        import web
        playing = web.describe_playing(pc.top_windows()) or ""
    except Exception:
        playing = ""
    return not playing.startswith(("This is", "On YouTube"))


# ---------- Voice mode ----------
def voice_loop(brain):
    import sounddevice as sd
    import winsound
    from listen import Ears, RATE, CHUNK

    print("Loading models (the first run downloads them)...")
    ears = Ears()
    stream = sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=CHUNK)
    read = lambda: stream.read(CHUNK)[0][:, 0]
    stream.start()
    status.set_state("idle")
    print(f"Ready. Say \"{config.WAKE_WORD.replace('_', ' ')}\".  (Ctrl+C to quit)")

    while running and ears.wait_for_wake(read, lambda: running):
        if ears.command:  # "Claude, open Spotify" in one go: no need to wait for more
            stream.stop()  # don't listen to ourselves while thinking/speaking
            text = ears.command
            timing.start(ears.heard_at)
            timing.mark("transcribed", ears.transcribed_at)
        else:
            status.set_state("listening")
            winsound.Beep(1000, 120)
            audio = ears.record(read)
            stream.stop()
            timing.start(ears.heard_at)
            status.set_state("thinking")
            text = ears.transcribe(audio)
            timing.mark("transcribed")
        if not text:
            winsound.Beep(500, 150)
        while text and running:
            more = handle(brain, text)
            timing.report()
            text = _follow_up(ears, stream, read) if more else ""
        status.set_state("idle")
        ears.reset()
        if running:
            stream.start()
    stream.close()


# Said right after a reply, these just end the conversation (no answer needed).
_CONVERSATION_ENDERS = {"thanks", "thank you", "thanks claude", "thank you claude", "ok", "okay",
                        "cool", "nice", "great", "perfect", "no", "nope", "no thanks", "that's all",
                        "that's it", "nothing", "never mind", "nevermind", "bye", "goodbye"}


def follow_up_text(heard):
    """What to do with speech heard just after a reply: the request (wake word optional),
    or "" when it was only "thanks" / "okay" or noise."""
    from listen import find_wake_word
    rest = find_wake_word(heard)
    text = (heard if rest is None else rest).strip()
    plain = " ".join("".join(c if c.isalnum() or c == "'" else " " for c in text.lower()).split())
    if not plain or plain in _CONVERSATION_ENDERS or len(plain) < 3:
        return ""
    return text


def _follow_up(ears, stream, read):
    """After a reply, listen for a few seconds for a follow-up ("and tomorrow?", "make it
    louder") without needing the wake word again. Returns the follow-up, or "" if none."""
    seconds = getattr(config, "FOLLOW_UP_SECONDS", 0)
    if not seconds or not running:
        return ""
    ears.reset()
    stream.start()
    status.set_state("listening")
    audio = ears.record(read, start_timeout=seconds)
    stream.stop()
    if not ears.heard:
        return ""
    timing.start(ears.heard_at)
    status.set_state("thinking")
    text = follow_up_text(ears.transcribe(audio))
    timing.mark("transcribed")
    return text


# ---------- Text mode ----------
def text_loop(brain):
    print("Text mode. Type a request (empty line or Ctrl+C to quit).")
    status.set_state("idle")
    while running:
        try:
            line = input("> ").strip()
        except EOFError:  # input closed (Ctrl+Z, or piped text ran out)
            break
        if not line:
            break
        timing.start()
        handle(brain, line)
        timing.report()
        status.set_state("idle")


def _already_running():
    """Windows named mutex, so two copies don't both answer you."""
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    main._mutex = kernel32.CreateMutexW(None, False, "Local\\ClaudeVoiceAssistant")
    return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS


def main():
    if sys.stdout is None:  # started hidden with pythonw: write messages to a log file
        import os
        log = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "assistant.log"),
                   "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log
    if "--text" not in sys.argv and _already_running():
        print("The assistant is already running.")
        return
    threading.Thread(target=_speaker, daemon=True).start()
    if config.SHOW_STATUS:
        status.start(on_quit=stop)
    if not voices.has_choice():  # first launch: pick a voice while the speech models load
        voices.open_picker(first_run=True)
        status.notify_when_ready(f"Say \"{config.WAKE_WORD.replace('_', ' ')}\" and ask me anything.")
    actions.warm_up()
    actions.start_reminders(speak, status.notify)
    threading.Thread(target=agent.warm_up, daemon=True).start()  # the job helper, ready to go
    atexit.register(agent.close)
    brain = Brain()  # also starts Claude Code ahead of the first question
    try:
        (text_loop if "--text" in sys.argv else voice_loop)(brain)
    except KeyboardInterrupt:
        pass
    print("Bye!")


if __name__ == "__main__":
    main()
