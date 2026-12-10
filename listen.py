"""Hearing: wake word detection, recording a request, and speech-to-text.

`read_chunk` is any function that returns the next 80 ms of 16 kHz mono int16 audio
as a 1-D numpy array (the microphone in real use, a sound file in tests).
"""
import json
import os
import re
import time
from collections import deque

import numpy as np

import config

RATE = 16000
CHUNK = 1280  # 80 ms, the size openWakeWord expects


# Wake words openWakeWord ships ready-made. Anything else (like "claude") is spotted by
# transcribing short bursts of speech with Whisper instead.
BUILT_IN_WAKE_WORDS = {"hey_jarvis", "alexa", "hey_mycroft", "hey_rhasspy"}


def _rms(chunk):
    return float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))


def uses_whisper_wake():
    return config.WAKE_WORD not in BUILT_IN_WAKE_WORDS


def find_wake_word(text):
    """If `text` contains the wake word, return what was said after it ("" if nothing).
    Returns None if the wake word isn't there."""
    words = [config.WAKE_WORD.replace("_", " ")] + list(getattr(config, "WAKE_SOUNDALIKES", []))
    pattern = r"\b(?:" + "|".join(re.escape(w) for w in words) + r")(?:'s)?\b"
    m = re.search(pattern, text, re.IGNORECASE)
    if not m:
        return None
    rest = text[m.end():].strip(" ,.!?;:-")
    return rest if len(rest) > 1 else ""


HINTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "speech_hints.json")
_hints_cache = (None, "")


def speech_hints():
    """Text that tells Whisper which unusual names to expect: SPEECH_HINTS from config.py plus
    the artists and songs played lately (music.py saves them). Whisper treats it as what was
    said just before, so it spells "100 gecs" right instead of "100 gax".
    The wake word is left out on purpose: on noise Whisper sometimes repeats its prompt, and
    that must never sound like someone saying the wake word."""
    global _hints_cache
    try:
        stamp = os.path.getmtime(HINTS_FILE)
    except OSError:
        stamp = 0
    if _hints_cache[0] == stamp:
        return _hints_cache[1]
    words = list(getattr(config, "SPEECH_HINTS", []))
    try:
        with open(HINTS_FILE, encoding="utf-8") as f:
            words += [w for w in json.load(f) if isinstance(w, str)]
    except (OSError, ValueError):
        pass
    wake = {config.WAKE_WORD.replace("_", " ").lower(), *map(str.lower, getattr(config, "WAKE_SOUNDALIKES", []))}
    seen, keep = set(), []
    for w in words:
        w = w.strip()
        if w and w.lower() not in seen and not any(x in w.lower().split() for x in wake):
            seen.add(w.lower())
            keep.append(w)
    text = (", ".join(keep[-40:]) + ".") if keep else None
    _hints_cache = (stamp, text)
    return text


def remember_hints(names, limit=60):
    """Add names (an artist, a song) to the speech hints, newest last."""
    try:
        with open(HINTS_FILE, encoding="utf-8") as f:
            old = [w for w in json.load(f) if isinstance(w, str)]
    except (OSError, ValueError):
        old = []
    new = [n.strip() for n in names if n and n.strip()]
    lower = {n.lower() for n in new}
    words = [w for w in old if w.lower() not in lower] + new
    try:
        with open(HINTS_FILE, "w", encoding="utf-8") as f:
            json.dump(words[-limit:], f, ensure_ascii=False, indent=0)
    except OSError:
        pass


def _warm_up(whisper):
    """The first transcription is much slower than the rest (it sets things up and loads the
    voice detector), so do one at startup instead of on your first request."""
    quiet = np.zeros(RATE, dtype=np.float32)
    try:
        for vad in (False, True):
            segments, _ = whisper.transcribe(quiet, language="en", beam_size=1, vad_filter=vad,
                                             without_timestamps=True)
            list(segments)
    except Exception as e:  # never stop the assistant over this
        print(f"(Speech model warm-up failed: {e})")


class Ears:
    def __init__(self, whisper=None):
        self.wake = None
        if not uses_whisper_wake():
            import openwakeword.utils
            from openwakeword.model import Model
            openwakeword.utils.download_models(model_names=[config.WAKE_WORD])
            self.wake = Model(wakeword_models=[config.WAKE_WORD], inference_framework="onnx")
        if whisper is None:
            from faster_whisper import WhisperModel
            # faster-whisper uses 4 threads by default; use the real cores if there are more
            # (not hyper-threads, and more than 8 stops helping).
            threads = getattr(config, "WHISPER_THREADS", 0) or min(8, max(4, (os.cpu_count() or 4) // 2))
            whisper = WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8",
                                   cpu_threads=threads)
            _warm_up(whisper)
        self.whisper = whisper
        self.noise = 200.0  # running estimate of background loudness
        self.command = ""   # anything said in the same breath as the wake word
        self.heard_at = None        # when the speaker last stopped talking (time.monotonic())
        self.transcribed_at = None  # when that speech was turned into text

    def wait_for_wake(self, read_chunk, should_run=lambda: True):
        """Block until the wake word is heard. Returns False if stopped or the audio ran out.
        Afterwards self.command holds whatever was said right after the wake word, if anything."""
        self.command = ""
        if self.wake is None:
            return self._spot_wake_word(read_chunk, should_run)
        while should_run():
            chunk = read_chunk()
            if chunk is None:
                return False
            self.noise = 0.95 * self.noise + 0.05 * _rms(chunk)
            if max(self.wake.predict(chunk).values()) >= config.WAKE_THRESHOLD:
                return True
        return False

    def _spot_wake_word(self, read_chunk, should_run):
        """Wait for a burst of speech, transcribe it, and look for the wake word in it.
        Costs almost nothing in a quiet room; Whisper only runs while someone is talking."""
        step = CHUNK / RATE
        before = deque(maxlen=4)  # keep 0.3 s from before the speech started
        burst, quiet = [], 0.0
        while should_run():
            chunk = read_chunk()
            if chunk is None:
                return False
            loud = _rms(chunk) > max(self.noise * 2.5, 300)
            if not burst:
                if loud:
                    burst = list(before) + [chunk]
                    quiet = 0.0
                    self.heard_at = time.monotonic()
                else:
                    self.noise = 0.95 * self.noise + 0.05 * _rms(chunk)
                    before.append(chunk)
                continue
            burst.append(chunk)
            if loud:
                self.heard_at = time.monotonic()
            quiet = 0.0 if loud else quiet + step
            if quiet >= 0.6 or len(burst) * step >= config.MAX_RECORD_SECONDS:
                audio = np.concatenate(burst).astype(np.float32) / 32768.0
                burst = []
                before.clear()
                heard = self.transcribe(audio)
                self.transcribed_at = time.monotonic()
                if getattr(config, "WAKE_DEBUG", False) and heard:
                    print(f"(heard: {heard})")
                rest = find_wake_word(heard)
                if rest is not None:
                    self.command = rest
                    return True
        return False

    def record(self, read_chunk, start_timeout=3.0):
        """Record until the speaker goes quiet. Returns float32 audio.
        Gives up after `start_timeout` seconds if nobody starts talking (self.heard is then False)."""
        threshold = max(self.noise * 2.5, 300)
        step = CHUNK / RATE
        frames, quiet, heard = [], 0.0, False
        self.heard = False
        self.heard_at = time.monotonic()
        for _ in range(int(config.MAX_RECORD_SECONDS / step)):
            chunk = read_chunk()
            if chunk is None:
                break
            frames.append(chunk)
            loud = _rms(chunk) > threshold
            heard |= loud
            if loud:
                self.heard_at = time.monotonic()
            quiet = 0.0 if loud else quiet + step
            if (heard and quiet >= config.SILENCE_TO_STOP) or (not heard and quiet >= start_timeout):
                break
        self.heard = heard
        if not frames:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(frames).astype(np.float32) / 32768.0

    def transcribe(self, audio):
        if audio.size < RATE // 4:
            return ""
        segments, _ = self.whisper.transcribe(
            audio, language="en", beam_size=getattr(config, "WHISPER_BEAM_SIZE", 1),
            vad_filter=True,
            without_timestamps=True,           # we only need the words
            condition_on_previous_text=False,  # each request stands alone
            initial_prompt=speech_hints())     # names it would otherwise mishear
        return " ".join(s.text for s in segments).strip()

    def reset(self):
        if self.wake is not None:
            self.wake.reset()
