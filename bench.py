"""Measures where the assistant's response time goes, on this PC. Doesn't touch the running
assistant. Uses a few short Claude requests.

Run:  .venv\\Scripts\\python bench.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import wave

import numpy as np

import config
import brain

SENTENCE = "Claude, open Spotify and play my liked songs."


def _say_to_wav(text, path):
    """Make a test recording with the Windows voice (16 kHz mono, like the microphone)."""
    import comtypes.client
    stream = comtypes.client.CreateObject("SAPI.SpFileStream")
    fmt = comtypes.client.CreateObject("SAPI.SpAudioFormat")
    fmt.Type = 18  # SAFT16kHz16BitMono
    stream.Format = fmt
    stream.Open(path, 3)  # SSFMCreateForWrite
    voice = comtypes.client.CreateObject("SAPI.SpVoice")
    voice.AudioOutputStream = stream
    voice.Speak(text)
    stream.Close()
    with wave.open(path) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768


def _time(fn, runs):
    out = []
    for _ in range(runs):
        t = time.perf_counter()
        fn()
        out.append(time.perf_counter() - t)
    return out


def bench_whisper():
    from faster_whisper import WhisperModel
    import listen
    audio = _say_to_wav(SENTENCE, os.path.join(tempfile.gettempdir(), "openva-bench.wav"))
    print(f"\nSpeech-to-text ({config.WHISPER_MODEL}, {len(audio) / 16000:.1f}s of speech)")
    old = dict(beam_size=1, vad_filter=True)
    new = dict(beam_size=1, vad_filter=True, without_timestamps=True,
               condition_on_previous_text=False)
    for label, threads in (("before", 0), ("after", min(8, max(4, (os.cpu_count() or 4) // 2)))):
        t = time.perf_counter()
        m = WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8",
                         cpu_threads=threads)
        load = time.perf_counter() - t
        opts = old if label == "before" else new
        run = lambda: " ".join(s.text for s in m.transcribe(audio, language="en", **opts)[0])
        if label == "after":
            listen._warm_up(m)
        times = _time(run, 4)
        print(f"  {label:6} load {load:.1f}s, first request {times[0]:.2f}s, "
              f"later {min(times[1:]):.2f}s  ({threads or 4} threads)  -> {run().strip()!r}")


def bench_claude():
    exe = brain.find_claude()
    if not exe:
        print("\nClaude Code not found, skipping")
        return
    prompt = brain._build_prompt("what's 2 plus 2?", [])
    print(f"\nClaude Code ({config.CLAUDE_CODE_MODEL})")
    workdir = os.path.join(tempfile.gettempdir(), "voice-assistant-brain")
    os.makedirs(workdir, exist_ok=True)
    pf = os.path.join(workdir, "system_prompt.txt")
    with open(pf, "w", encoding="utf-8") as f:
        f.write(brain.SYSTEM_PROMPT)
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

    def old():
        r = subprocess.run([exe, "-p", "--output-format", "json", "--model",
                            config.CLAUDE_CODE_MODEL, "--system-prompt-file", pf, "--tools", ""],
                           input=prompt, capture_output=True, text=True, encoding="utf-8",
                           cwd=workdir, creationflags=flags, timeout=120)
        json.loads(r.stdout)["result"]

    def startup_only():
        subprocess.run([exe, "--version"], capture_output=True, creationflags=flags, timeout=60)

    print(f"  start Claude Code only (claude --version): {min(_time(startup_only, 3)):.2f}s")
    t = _time(old, 3)
    print(f"  before (start fresh each time):  {', '.join(f'{x:.2f}s' for x in t)}")
    b = brain.ClaudeCodeBrain()
    firsts, totals = [], []
    for _ in range(3):
        time.sleep(4)  # like the pause between requests: the next copy gets ready meanwhile
        t0 = time.perf_counter()
        seen = []
        b.ask("what's 2 plus 2?", [], on_say=lambda s: seen.append(time.perf_counter() - t0))
        totals.append(time.perf_counter() - t0)
        firsts.append(seen[0] if seen else float("nan"))
    b.close()
    print(f"  after (started ahead, streamed): speaking starts {', '.join(f'{x:.2f}s' for x in firsts)}"
          f"; whole reply {', '.join(f'{x:.2f}s' for x in totals)}")


def bench_apps():
    import actions
    t = time.perf_counter()
    actions._installed_apps()
    print(f"\nApp list (Get-StartApps), now done at startup: {time.perf_counter() - t:.2f}s")
    t = time.perf_counter()
    actions.find_app("spotify")
    print(f"Finding an app once the list is loaded: {time.perf_counter() - t:.2f}s")


if __name__ == "__main__":
    which = sys.argv[1:] or ["whisper", "claude", "apps"]
    for name in which:
        try:
            globals()["bench_" + name]()
        except Exception as e:
            print(f"  {name} failed: {e}")
