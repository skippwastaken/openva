# OpenVA: a lightweight voice assistant powered by Claude

Say **"Claude"**, then ask for something (or say it all in one go: *"Claude, open Spotify"*): *"open Spotify"*, *"set a timer for 10 minutes"*,
*"turn the volume down"*, *"note that I need milk"*, *"what's the capital of Peru?"*.

## How it stays light
- In a quiet room it does almost nothing while it waits. When someone talks, the short burst of speech is
  transcribed locally (faster-whisper) to check for "Claude"; nothing leaves your PC until it hears it.
- Prefer the ready-made "hey_jarvis" wake word (set `WAKE_WORD` in config.py) if the TV is often on:
  it uses openWakeWord, about 3% of one CPU core, and never transcribes other people's speech.
- Claude runs in the cloud; your PC only sends text.
- Speech uses the voices built into Windows, so nothing extra is downloaded.

## Setup (Windows, one time)
1. Download this repo (green **Code** button → **Download ZIP**) and unzip it somewhere, e.g. `C:\Users\<you>\openva`.
2. Double-click **setup.bat**. It installs Python 3.11 and Claude Code if you don't have them,
   installs the packages, downloads the speech models (about 150 MB), then opens Claude Code
   so you can log in with your Claude subscription (type `/exit` when done).

## Run
| File | What it does |
|---|---|
| **start.bat** | Runs the assistant in a window so you can see what it hears and says. |
| `start.bat --text` | Type instead of talking (handy for testing without a microphone). |
| **start-hidden.bat** | Runs it in the background with no window; messages go to `assistant.log`. |
| **stop.bat** | Stops the background assistant. You can also say "Claude, stop listening". |
| **dev-link.bat** | Links OpenVA to your Claude project for "work on yourself" requests (see below). |
| **autostart.bat** | Starts it hidden every time you log in. Run it again to turn that off. |

## Picking a voice
The first time it starts, a small window opens so you can hear each Windows voice and pick one
(and set how fast it talks). Change it later from the tray icon: right-click → **Change voice...**.
Your choice is saved in `settings.json` and used straight away, no restart needed.
For more voices, click **Get more voices** in that window (Windows Settings → Speech → Add voices);
new ones show up the next time you open it.

![Voice picker](docs/voice-picker.png)

## Tray icon
A microphone icon in the system tray shows what the assistant is doing, even when it runs hidden:
**blue** while waiting for the wake word, **red** while listening, **purple** while thinking
(with a small light circling the edge), **green** while speaking. Hover it to see the state in
words. Left-click opens the log; right-click for Change voice, Open notes, Open log and Quit.
Set `SHOW_STATUS = False` in config.py to hide it.
(Windows may tuck new icons under the ^ arrow; drag it onto the taskbar to keep it visible.)

![Tray icon states](docs/tray-states.png)

## Things to say
- "Open Spotify" / "open Discord" / "open Minecraft" (anything in your Start Menu, Store apps and
  Steam games included; if it isn't there, it searches the PC for it)
- Multi-step jobs: "open Prism Launcher and launch my PVP modpack", "open my latest download",
  "play my Discover Weekly on Spotify" (see below)
- "Search for cheap flights to Rome" / "go to youtube"
- "Set a timer for 10 minutes" / "remind me at 6:30 to call mum" / "cancel my timers"
- "Volume up" / "mute" / "pause the music" / "next song" / "lock my computer"
- "Make a note to buy milk" / "read my notes"
- Any question: "how many ounces in a cup?"

### Controlling the PC (instant, no "On it" wait)
- **Windows**: "switch to Discord", "minimize Spotify", "maximize this", "close Chrome",
  "put Spotify on the left", "move this to my other monitor", "show the desktop", "what's open?"
- **Sound and screen**: "set the volume to 30", "what's the volume?", "brightness 70",
  "make the screen brighter", "turn on dark mode", "turn off Bluetooth", "turn Wi-Fi on"
- **Settings**: "open Bluetooth settings", "open display settings", "open startup apps"
- **Typing and shortcuts**: "type hello, I'll be there in 5", "press control S", "undo that",
  "reopen the tab I closed", "copy my IP address"
- **Clipboard**: "summarise what I copied", "translate what I copied into Spanish and paste it",
  "fix the spelling in what I copied and type it"
- **Files and folders**: "open my tax return PDF", "find my resume", "show me where the Minecraft
  mods folder is", "open my downloads", "open the newest thing in downloads", "open my last screenshot"
- **Screenshots**: "take a screenshot" (saved in Pictures\Screenshots), "screenshot this window",
  "let me snip part of the screen"
- **PC info**: "how's my battery?", "how much RAM am I using?", "how much disk space is left?",
  "what's my IP?", "how long has my PC been on?"
- **Power**: "put the PC to sleep", "shut down" / "restart" (after one minute; say
  "cancel the shutdown" to stop it). Set `ALLOW_POWER = False` in config.py to turn these off.

### Media, the web and memory
- **Music and videos**: "play Sensimilla by 100 gecs on Spotify", "play some 100 gecs",
  "what song is this?", "play lofi hip hop on YouTube", "play the new MrBeast video".
  Songs are found with Spotify's own search and matched by sound, so a misheard name
  ("a sense of mila by 100 gax") still finds the right one; it only says "Playing ..." once
  Spotify shows that song playing. Names you play are remembered to help speech-to-text.
- **Weather**: "what's the weather?", "will it rain tomorrow?", "weather in Tokyo"
  (`TEMPERATURE_UNIT` and `WEATHER_PLACE` in config.py if it guesses wrong)
- **Look things up online**: "who won the Lakers game?", "when does the new GTA come out?",
  "is Costco open right now?", "what's Bitcoin at?" (a quick web search, answered out loud)
- **Remembering**: "remember that my locker code is 4821", "what's my locker code?",
  "what do you remember?", "forget my locker code". Saved in `memory.json` on your PC.
- **Timers and reminders** now survive a restart: "remind me at 6 to take the bins out",
  "what timers do I have?", "cancel the pasta timer". If the PC was off when one was due, it
  tells you when it starts again.
- **Follow-ups**: for 5 seconds after it answers, just keep talking, no "Claude" needed:
  "what's the weather?" ... "and tomorrow?". Say "thanks" or wait to end it.
  `FOLLOW_UP_SECONDS = 0` in config.py turns this off.

Exact volume uses the `pycaw` package: run **setup.bat** once more after updating to install it
(without it, volume still works by pressing the volume keys).
- "Work on yourself: add a command that tells jokes" (see below)

## Multi-step jobs
When a request needs more than one simple action, the assistant says "On it" and hands the job to
Claude Code with a PowerShell tool (`agent.py`, using the cheapest model, `haiku`; set `AGENT_MODEL = "sonnet"` in config.py for tricky jobs). It can look around
your PC, find where things are installed, start programs with the right options (Prism Launcher's
`--launch <instance>`, Steam's `steam://` links, ...) and, for apps with no command line, read their
buttons and lists, take a screenshot to see the screen, then click and type (`desktop.py`).
It reports back out loud when it's done. Jobs usually take 10 to 60 seconds.

Jobs happen on your left monitor (`WORK_MONITOR` in config.py: "left", "right", "primary", a
number, or "off"), and never take your mouse, keyboard or focus (`BACKGROUND_ONLY`), so you can
keep playing a game or working on another screen: apps it opens appear on the left monitor without jumping in front of you,
and it presses buttons through UI Automation and sends clicks and keys straight to the app's window.
When the job is done it puts the left monitor back as it was: it minimizes what it opened (so
Spotify keeps playing but isn't left up), puts back windows it moved and returns the focus. Things you
asked to see, like a game you asked it to launch, stay up. `RESTORE_AFTER_JOBS = False` turns that off.

It is told never to delete or overwrite your files, uninstall anything, change system settings,
buy anything, sign in or send messages unless you asked for exactly that, and the commonest
delete/shutdown commands are blocked outright. Set `ALLOW_PC_CONTROL = False` in config.py to
turn jobs off and keep to the simple actions.

## Working on itself
Say *"Claude, work on yourself: make the beep quieter"* (or *"improve yourself, ..."*, or just
*"work on yourself"* and it asks what to change). The request goes to the Claude project where
OpenVA is developed: a new thread there makes the change and opens a draft pull request, and you
get a phone notification when it's done. The exact words, plus the branch your PC is running,
are sent, and nothing else. Each sent request is listed in `dev_requests.log`.

One-time setup:
1. Open [claude.ai/code/routines](https://claude.ai/code/routines) and click **OpenVA voice dev request**.
2. Edit it, click **+** in the **Trigger** row, choose **API**, then **Generate token** and copy it.
3. Double-click **dev-link.bat** and paste the token. It is saved in `dev_token.txt`, which is never committed.

To check it without talking: `.venv\Scripts\python devlink.py send "add a joke command"` (this starts a real thread).
Set `ALLOW_DEV_REQUESTS = False` in config.py to turn it off.

## Speed
- Claude Code is started ahead of time, so it is already waiting when you ask, and the reply is
  spoken as soon as its first part arrives instead of after the whole answer.
- The speech model is warmed up at startup and the app list is loaded in the background.
- Everyday commands are understood instantly on your PC without asking Claude at all: volume,
  "pause", "next song", "set the volume to 30", "what time is it", "open Spotify", "switch to
  Discord", "close Chrome", "take a screenshot", "turn Wi-Fi on", "dark mode"... Anything else
  goes to Claude as before. `INSTANT_COMMANDS = False` turns this off.
- The helper for multi-step jobs is started ahead of time too, so "On it" jobs begin working
  straight away instead of after Claude Code starts up. `AGENT_PREWARM = False` saves the
  memory it uses while waiting.
- Each request prints a timing line, counted from when you stopped talking, e.g.
  `(timing: transcribed 0.5s, reply ready 2.1s, first words 2.2s, answered 2.4s, done 3.9s)`.
  Turn it off with `SHOW_TIMING = False`.
- `.venv\Scripts\python bench.py` measures speech-to-text and Claude Code on your PC, old way vs new.
- Still slow? `WHISPER_MODEL = "tiny.en"` transcribes faster (a little less accurate), and
  `SILENCE_TO_STOP` is how long it waits after you stop talking.

## Troubleshooting
- **It doesn't wake up**: set `WAKE_DEBUG = True` in config.py, run start.bat, and see how it spells
  what you say; add that spelling to `WAKE_SOUNDALIKES`. Check Windows is using the right microphone.
- **It wakes up by accident**: remove the culprit (e.g. "cloud") from `WAKE_SOUNDALIKES`.
- **It mishears you**: add the names it gets wrong to `SPEECH_HINTS` in config.py, or set
  `WHISPER_MODEL = "small.en"` (more accurate, about 1-3 s slower; `WHISPER_THREADS = 16`
  helps on a big CPU).
- **What is it doing?** Hover over the tray icon: while it works it says what, e.g.
  "Searching Spotify for Sensimilla".
- **"Claude Code failed"**: open a terminal, run `claude`, and make sure you're logged in.

## Settings
Edit **config.py** to change the wake word, its sensitivity, the speech model, or the Claude model
(`CLAUDE_CODE_MODEL` answers you, `AGENT_MODEL` does multi-step jobs).
Set `BRAIN = "api"` and the `ANTHROPIC_API_KEY` environment variable to use an API key instead.

Notes are saved to `notes.txt` in this folder.

## Tests
`.venv\Scripts\pip install pytest` then `.venv\Scripts\python -m pytest tests`.
