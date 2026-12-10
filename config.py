# Settings for your assistant. Change these freely.

ASSISTANT_NAME = "Claude"

# Which Claude to use:
#   "claude_code" - uses the Claude Code CLI and your Claude Pro/Max subscription (no API key)
#   "api"         - uses an Anthropic API key (set the ANTHROPIC_API_KEY environment variable)
BRAIN = "claude_code"

# Model for the brain. "haiku" is the fastest; "sonnet" is smarter but slower.
CLAUDE_CODE_MODEL = "haiku"
API_MODEL = "claude-haiku-5-5"

# Everyday commands ("volume up", "pause", "next song", "open Spotify", "what time is it",
# "switch to Discord") are understood instantly on the PC instead of asking Claude first.
INSTANT_COMMANDS = True

# Multi-step jobs, like "open Prism Launcher and launch my PVP modpack". These run Claude Code with a PowerShell tool on this PC, so it
# can find apps, start them with the right options and click through their windows.
# It is told never to delete files, uninstall, buy, sign in or send messages unless you ask.
# Set to False to keep the assistant to the simple built-in actions only.
ALLOW_PC_CONTROL = True
# "Shut down" / "restart" (after a one-minute warning you can cancel) and "go to sleep".
ALLOW_POWER = True
AGENT_MODEL = "haiku"         # the cheapest and fastest; "sonnet" is smarter for tricky multi-step jobs
AGENT_TIMEOUT = 240           # seconds before giving up on a job
AGENT_MAX_STEPS = 30
# Which monitor jobs happen on: "left", "right", "primary", a number counted from the left
# (1, 2, ...), or "off" to use whatever Windows picks. While you're using a window on another
# monitor (a game, say), jobs work there in the background without taking your mouse,
# keyboard or focus, and apps they open appear there instead of on top of your game.
WORK_MONITOR = "left"
# When a job is done, put the work monitor back as it was: minimize what the job opened
# (music keeps playing), put back windows it moved, and give the focus back.
RESTORE_AFTER_JOBS = True
# Never move your mouse, type with your keyboard or take the focus during a job: buttons are
# pressed through UI Automation and clicks/keys are sent straight to the app's window.
# A few apps (games, some custom-drawn screens) ignore those; False lets jobs use the real
# mouse and keyboard while you're on the work monitor yourself.
BACKGROUND_ONLY = True
AGENT_PREWARM = True          # keep the job helper started and waiting, so jobs begin instantly
                              # (uses some memory while idle; False starts it only when needed)

# "Claude, work on yourself: <change>" sends the request to your Claude project, where a new
# thread makes the change to OpenVA and opens a pull request. Needs a one-time setup:
# run dev-link.bat (see README). DEV_ROUTINE_ID is the project's scheduled task that receives it.
ALLOW_DEV_REQUESTS = True
DEV_ROUTINE_ID = "trig_01SacCtbLumrsQEAxnqmrE5e"

# Wake word. Any word works: "claude", "computer", ... Say it on its own and wait for the beep,
# or say it with your request in one go ("Claude, open Spotify").
# The ready-made openWakeWord models "hey_jarvis", "alexa" and "hey_mycroft" use even less CPU
# when people are talking nearby (a TV, a call), since other words never need transcribing.
WAKE_WORD = "claude"
# Ways speech-to-text sometimes spells your wake word. Add any you see in assistant.log.
WAKE_SOUNDALIKES = ["claud", "clawed", "clod", "klaud", "cloud", "clyde"]
WAKE_DEBUG = False             # True prints everything it hears while waiting, to find soundalikes
WAKE_THRESHOLD = 0.5          # only for the ready-made models: raise it if it wakes by accident

# Speech-to-text model: "tiny.en" (lightest), "base.en" (fast), "small.en" (more accurate,
# better with names), "distil-small.en", "medium.en", "turbo" (most accurate, needs a fast CPU)
WHISPER_MODEL = "base.en"
# On an i9-13980HX a 4-second request takes base.en 0.7 s, small.en 3.5 s (2 s with
# WHISPER_THREADS = 16), turbo 12.5 s. Song names are matched by sound anyway (music.py).
WHISPER_BEAM_SIZE = 1         # 1 is fastest; 5 is a little more accurate and slower
WHISPER_THREADS = 0           # 0 = automatic (up to 8); bigger models gain from more
# Unusual names you say often (artists, games, apps, friends), so speech-to-text spells them
# right. Artists and songs you play are added automatically (saved in speech_hints.json).
SPEECH_HINTS = ["Spotify", "YouTube", "Discord", "Minecraft", "Prism Launcher"]

# Recording after the wake word
MAX_RECORD_SECONDS = 10
SILENCE_TO_STOP = 0.8         # seconds of quiet that end your sentence (raise it if it cuts you off)

# After answering, keep listening this many seconds for a follow-up ("and tomorrow?",
# "louder") without the wake word. 0 turns it off. "Thanks" or silence ends the conversation.
FOLLOW_UP_SECONDS = 5

# Weather: "auto" picks Fahrenheit in the US and Celsius elsewhere; or "C" / "F".
TEMPERATURE_UNIT = "auto"
WEATHER_PLACE = ""            # blank = wherever your internet connection says you are

# How many past exchanges the assistant remembers (keep small for speed)
HISTORY_TURNS = 6

# Text-to-speech speaking rate (-10 slow .. 10 fast). The speed set in the voice picker wins.
VOICE_RATE = 1

# Print how long each request took, from when you stopped talking, e.g.
# "(timing: transcribed 0.4s, reply ready 2.1s, first words 2.2s, done 3.9s)"
SHOW_TIMING = True

# System tray icon that changes colour: waiting / listening / thinking / speaking
SHOW_STATUS = True
