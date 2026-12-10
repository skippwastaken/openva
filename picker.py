"""A small window to hear the Windows voices and pick the one the assistant uses.

It opens by itself the first time the assistant starts, and from the tray icon's
"Change voice..." item after that. Run it by hand with:  .venv\\Scripts\\pythonw picker.py

Click a voice to hear it, drag the slider to change the speed, then press "Use this voice".
The choice is saved to settings.json and the running assistant switches to it straight away.
"""
import colorsys
import math
import os
import sys
import time
import tkinter as tk

import voices

try:
    from config import ASSISTANT_NAME, VOICE_RATE
except Exception:  # never refuse to open over a broken config
    ASSISTANT_NAME, VOICE_RATE = "Claude", 1

# Colours: a dark card, and the tray icon's state colours for the orb.
BG = "#141417"
CARD = "#1e1e23"
CARD_HOVER = "#26262d"
CARD_SELECTED = "#2a2420"
BORDER = "#2e2e36"
TEXT = "#ececf1"
MUTED = "#8d8d99"
ACCENT = "#d97757"         # Claude's terracotta
ACCENT_HOVER = "#e58a6c"
ORB_COLOURS = [(59, 130, 246), (167, 139, 250), (217, 119, 87), (167, 139, 250)]
SPEAKING = (52, 211, 153)

FONT = "Segoe UI"
SAMPLE = (f"Hi, I'm {ASSISTANT_NAME}. Just say my name, and I'll open apps, "
          "set timers, or answer your questions.")
VISIBLE_ROWS = 5


# ---------- Speaking the previews ----------
class Speaker:
    """Speaks previews without blocking the window (SAPI's async mode)."""
    ASYNC, PURGE = 1, 2

    def __init__(self):
        import comtypes.client
        self.voice = comtypes.client.CreateObject("SAPI.SpVoice")
        self.all = voices.list_voices(self.voice)
        self.default_id = self.voice.Voice.Id

    def say(self, voice, text, rate):
        self.voice.Speak("", self.ASYNC | self.PURGE)  # cut off the previous preview
        voices.set_voice(self.voice, voice)
        self.voice.Rate = rate
        self.voice.Speak(text, self.ASYNC | self.PURGE)

    def stop(self):
        self.voice.Speak("", self.ASYNC | self.PURGE)

    def speaking(self):
        try:
            return self.voice.Status.RunningState == 2
        except Exception:
            return False


# ---------- The animated orb ----------
def _mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def _hex(rgb):
    return "#%02x%02x%02x" % rgb


def orb_image(size, colour, glow, bg, pulse=0.0):
    """A glowing ball: soft halo, a lit sphere, and (while speaking) a ring moving outwards.
    Drawn 3x larger and shrunk so the edges are smooth."""
    from PIL import Image, ImageDraw, ImageFilter

    k = 3
    n = size * k
    img = Image.new("RGB", (n, n), bg)
    c = n / 2
    halo = Image.new("L", (n, n), 0)
    r = n * (0.30 + 0.06 * glow)
    ImageDraw.Draw(halo).ellipse((c - r, c - r, c + r, c + r), fill=round(110 + 90 * glow))
    halo = halo.filter(ImageFilter.GaussianBlur(n * 0.09))
    img.paste(Image.new("RGB", (n, n), colour), mask=halo)
    if pulse > 0:  # a ring of sound spreading out
        ring = Image.new("L", (n, n), 0)
        rr = n * (0.24 + 0.24 * pulse)
        ImageDraw.Draw(ring).ellipse((c - rr, c - rr, c + rr, c + rr),
                                     outline=round(200 * (1 - pulse)), width=max(1, k * 2))
        img.paste(Image.new("RGB", (n, n), _mix(colour, (255, 255, 255), 0.4)), mask=ring)
    # the sphere: lighter towards the top left
    core = n * (0.215 + 0.015 * glow)
    d = ImageDraw.Draw(img)
    steps = 14
    for i in range(steps):
        t = i / (steps - 1)
        rad = core * (1 - 0.55 * t)
        off = core * 0.28 * t
        col = _mix(colour, (255, 255, 255), 0.05 + 0.5 * t ** 1.6)
        d.ellipse((c - rad - off, c - rad - off, c + rad - off, c + rad - off), fill=col)
    img = img.filter(ImageFilter.GaussianBlur(k * 0.6))
    return img.resize((size, size), Image.LANCZOS)


class Orb:
    def __init__(self, parent, size, bg):
        self.size, self.bg = size, bg
        self.canvas = tk.Canvas(parent, width=size, height=size, bg=_hex(bg),
                                highlightthickness=0, bd=0)
        self._photo = None
        self._item = None
        self.start = time.monotonic()
        self.speaking = False

    def tick(self):
        from PIL import ImageTk
        t = time.monotonic() - self.start
        if self.speaking:
            colour = SPEAKING
            glow = 0.6 + 0.4 * abs(math.sin(t * 6.0))
            pulse = (t * 1.4) % 1.0
        else:
            # drift slowly through the assistant's colours and breathe
            pos = (t / 3.5) % len(ORB_COLOURS)
            i = int(pos)
            colour = _mix(ORB_COLOURS[i], ORB_COLOURS[(i + 1) % len(ORB_COLOURS)],
                          0.5 - 0.5 * math.cos(math.pi * (pos - i)))
            glow = 0.5 + 0.5 * math.sin(t * 1.8)
            pulse = 0.0
        self._photo = ImageTk.PhotoImage(orb_image(self.size, colour, glow, self.bg, pulse))
        if self._item is None:
            self._item = self.canvas.create_image(0, 0, image=self._photo, anchor="nw")
        else:
            self.canvas.itemconfigure(self._item, image=self._photo)


# ---------- Small widgets drawn by hand (Tk's own look dated) ----------
def rounded(canvas, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


class Button:
    def __init__(self, parent, text, command, s, bg, fill=ACCENT, hover=ACCENT_HOVER,
                 fg="#ffffff", width=170):
        self.s, self.text, self.command = s, text, command
        self.fill, self.hover = fill, hover
        self.w, self.h = s(width), s(40)
        self.canvas = tk.Canvas(parent, width=self.w, height=self.h, bg=bg,
                                highlightthickness=0, bd=0, cursor="hand2")
        self.shape = rounded(self.canvas, 1, 1, self.w - 1, self.h - 1, s(12), fill=fill)
        self.label = self.canvas.create_text(self.w / 2, self.h / 2, text=text, fill=fg,
                                             font=(FONT, 10, "bold"))
        self.canvas.bind("<Enter>", lambda e: self.canvas.itemconfigure(self.shape, fill=self.hover))
        self.canvas.bind("<Leave>", lambda e: self.canvas.itemconfigure(self.shape, fill=self.fill))
        self.canvas.bind("<Button-1>", lambda e: self.command())

    def set_text(self, text):
        self.canvas.itemconfigure(self.label, text=text)


class Slider:
    """A speed slider: a thin track, the filled part in the accent colour, and a round knob."""

    def __init__(self, parent, var, lo, hi, s, bg, on_done, width=260):
        self.var, self.lo, self.hi, self.on_done = var, lo, hi, on_done
        self.s, self.w, self.h = s, s(width), s(24)
        self.canvas = tk.Canvas(parent, width=self.w, height=self.h, bg=bg,
                                highlightthickness=0, bd=0, cursor="hand2")
        self.canvas.bind("<Button-1>", self.drag)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", lambda e: self.on_done())
        self.draw()

    def _x(self, value):
        m = self.s(10)
        return m + (self.w - 2 * m) * (value - self.lo) / (self.hi - self.lo)

    def drag(self, event):
        m = self.s(10)
        t = min(1, max(0, (event.x - m) / (self.w - 2 * m)))
        value = round(self.lo + t * (self.hi - self.lo))
        if value != self.var.get():
            self.var.set(value)
            self.draw()

    def draw(self):
        c, s, y = self.canvas, self.s, self.h / 2
        c.delete("all")
        c.create_line(self._x(self.lo), y, self._x(self.hi), y, fill=BORDER, width=s(4),
                      capstyle="round")
        x = self._x(self.var.get())
        c.create_line(self._x(self.lo), y, x, y, fill=ACCENT, width=s(4), capstyle="round")
        for v in range(self.lo, self.hi + 1):  # a faint tick per step
            if v != self.var.get():
                c.create_oval(self._x(v) - 1, y - 1, self._x(v) + 1, y + 1, fill=MUTED, outline="")
        r = s(8)
        c.create_oval(x - r, y - r, x + r, y + r, fill=TEXT, outline=ACCENT, width=s(2))


class VoiceRow:
    """One voice: a radio dot, its name and details, and a play button."""

    def __init__(self, app, voice):
        s = app.s
        self.app, self.voice = app, voice
        self.frame = tk.Frame(app.list_inner, bg=CARD, highlightthickness=1,
                              highlightbackground=BORDER, highlightcolor=BORDER, cursor="hand2")
        self.dot = tk.Canvas(self.frame, width=s(18), height=s(18), bg=CARD,
                             highlightthickness=0, bd=0)
        self.dot.pack(side="left", padx=(s(14), s(10)), pady=s(12))
        text = tk.Frame(self.frame, bg=CARD)
        text.pack(side="left", fill="x", expand=True, pady=s(8))
        self.name = tk.Label(text, text=voice["name"], bg=CARD, fg=TEXT, anchor="w",
                             font=(FONT, 11, "bold"))
        self.name.pack(fill="x")
        bits = [voice["language"], voice["gender"].capitalize() if voice["gender"] else "",
                "Newer voice" if voice["kind"] == "modern" else "Classic voice"]
        self.meta = tk.Label(text, text="  ·  ".join(b for b in bits if b), bg=CARD, fg=MUTED,
                             anchor="w", font=(FONT, 9))
        self.meta.pack(fill="x")
        self.play = tk.Canvas(self.frame, width=s(34), height=s(34), bg=CARD,
                              highlightthickness=0, bd=0, cursor="hand2")
        self.play.pack(side="right", padx=s(12))
        self.parts = [self.frame, self.dot, text, self.name, self.meta, self.play]
        for w in self.parts:
            w.bind("<Button-1>", lambda e: app.choose(self, preview=True))
            w.bind("<Enter>", lambda e: self.paint(hover=True))
            w.bind("<Leave>", lambda e: self.paint(hover=False))
            w.bind("<MouseWheel>", app.on_wheel)
        self.play.bind("<Button-1>", lambda e: app.toggle_preview(self))
        self.paint()

    def paint(self, hover=False):
        s = self.app.s
        selected = self.app.selected is self
        playing = self.app.playing is self
        bg = CARD_SELECTED if selected else (CARD_HOVER if hover else CARD)
        for w in self.parts:
            w.configure(bg=bg)
        self.frame.configure(highlightbackground=ACCENT if selected else BORDER,
                             highlightcolor=ACCENT if selected else BORDER)
        d = self.dot
        d.delete("all")
        d.create_oval(s(1), s(1), s(17), s(17), outline=ACCENT if selected else MUTED,
                      width=max(1, s(2)))
        if selected:
            d.create_oval(s(5), s(5), s(13), s(13), fill=ACCENT, outline="")
        p = self.play
        p.delete("all")
        ring = _hex(SPEAKING) if playing else (ACCENT if selected or hover else BORDER)
        p.create_oval(s(1), s(1), s(33), s(33), outline=ring, width=max(1, s(2)), fill=bg)
        if playing:  # stop square
            p.create_rectangle(s(12), s(12), s(22), s(22), fill=_hex(SPEAKING), outline="")
        else:  # play triangle
            p.create_polygon(s(14), s(10), s(14), s(24), s(25), s(17), fill=TEXT, outline="")


# ---------- The window ----------
class App:
    def __init__(self, root, speaker, first_run=False):
        self.root, self.speaker, self.first_run = root, speaker, first_run
        scale = root.winfo_fpixels("1i") / 96.0
        self.s = lambda px: max(1, round(px * scale))
        s = self.s
        self.selected = None
        self.playing = None
        self.play_started = 0.0
        self.closing = False
        saved = voices.load()

        root.title(f"{ASSISTANT_NAME}'s voice")
        root.configure(bg=BG)
        root.resizable(False, False)
        try:
            from PIL import ImageTk
            import status
            self._icon = ImageTk.PhotoImage(status.image("idle", 64))
            root.iconphoto(True, self._icon)
        except Exception:
            pass

        pad = s(24)
        head = tk.Frame(root, bg=BG)
        head.pack(fill="x", padx=pad, pady=(s(22), s(14)))
        self.orb = Orb(head, s(72), (0x14, 0x14, 0x17))
        self.orb.canvas.pack(side="left", padx=(0, s(14)))
        words = tk.Frame(head, bg=BG)
        words.pack(side="left", fill="x", expand=True)
        title = f"Hi! How should I sound?" if first_run else "Change my voice"
        tk.Label(words, text=title, bg=BG, fg=TEXT, anchor="w",
                 font=(FONT, 16, "bold")).pack(fill="x")
        sub = ("Click a voice to hear it, then pick one. You can change it any time "
               "from the tray icon.") if first_run else "Click a voice to hear it."
        tk.Label(words, text=sub, bg=BG, fg=MUTED, anchor="w", justify="left",
                 wraplength=s(300), font=(FONT, 10)).pack(fill="x", pady=(s(2), 0))

        # The list of voices (scrolls when there are many)
        holder = tk.Frame(root, bg=BG)
        holder.pack(fill="x", padx=pad)
        self.list_canvas = tk.Canvas(holder, bg=BG, highlightthickness=0, bd=0,
                                     width=s(440))
        self.list_canvas.pack(side="left", fill="both", expand=True)
        self.list_inner = tk.Frame(self.list_canvas, bg=BG)
        self.list_canvas.create_window(0, 0, window=self.list_inner, anchor="nw",
                                       width=s(440))
        self.rows = []
        for v in speaker.all:
            row = VoiceRow(self, v)
            row.frame.pack(fill="x", pady=(0, s(8)))
            self.rows.append(row)
        if not self.rows:
            tk.Label(self.list_inner, text="No Windows voices were found on this PC.",
                     bg=BG, fg=MUTED, font=(FONT, 10)).pack(pady=s(20))
        self.list_inner.update_idletasks()
        full = self.list_inner.winfo_reqheight()
        shown = full
        if len(self.rows) > VISIBLE_ROWS:
            shown = sum(r.frame.winfo_reqheight() + s(8) for r in self.rows[:VISIBLE_ROWS]) + s(30)
        self.list_canvas.configure(height=shown, scrollregion=(0, 0, s(440), full))
        self.list_canvas.bind("<MouseWheel>", self.on_wheel)
        self.list_inner.bind("<MouseWheel>", self.on_wheel)

        # Speed
        speed = tk.Frame(root, bg=BG)
        speed.pack(fill="x", padx=pad, pady=(s(6), 0))
        tk.Label(speed, text="Speed", bg=BG, fg=TEXT, font=(FONT, 10, "bold")).pack(side="left")
        tk.Label(speed, text="Faster", bg=BG, fg=MUTED, font=(FONT, 9)).pack(side="right")
        self.rate = tk.IntVar(value=max(-5, min(6, int(saved.get("rate", VOICE_RATE)))))
        self.slider = Slider(speed, self.rate, -5, 6, s, BG, on_done=self.on_speed)
        self.slider.canvas.pack(side="right", padx=s(10))
        tk.Label(speed, text="Slower", bg=BG, fg=MUTED, font=(FONT, 9)).pack(side="right")

        # Footer
        foot = tk.Frame(root, bg=BG)
        foot.pack(fill="x", padx=pad, pady=(s(18), s(22)))
        more = tk.Label(foot, text="Get more voices", bg=BG, fg=MUTED, cursor="hand2",
                        font=(FONT, 9, "underline"))
        more.pack(side="left")
        more.bind("<Button-1>", lambda e: self.more_voices())
        more.bind("<Enter>", lambda e: more.configure(fg=TEXT))
        more.bind("<Leave>", lambda e: more.configure(fg=MUTED))
        self.ok = Button(foot, "Use this voice", self.confirm, s, BG)
        self.ok.canvas.pack(side="right")

        # Start on the saved voice, else whatever Windows uses by default
        start = voices.find(speaker.all, saved.get("voice")) or voices.find(speaker.all,
                                                                          speaker.default_id)
        for row in self.rows:
            if start is None or row.voice is start:
                self.choose(row)
                break

        root.bind("<Up>", lambda e: self.move(-1))
        root.bind("<Down>", lambda e: self.move(1))
        root.bind("<space>", lambda e: self.toggle_preview(self.selected))
        root.bind("<Return>", lambda e: self.confirm())
        root.bind("<Escape>", lambda e: self.close())
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.animate()

    # -- choosing and previewing
    def choose(self, row, preview=False):
        old, self.selected = self.selected, row
        if old is not None:
            old.paint()
        row.paint(hover=preview)
        self.scroll_to(row)
        if preview:
            self.preview(row)

    def move(self, step):
        if not self.rows:
            return
        i = self.rows.index(self.selected) if self.selected in self.rows else 0
        self.choose(self.rows[max(0, min(len(self.rows) - 1, i + step))])

    def preview(self, row, text=SAMPLE):
        try:
            self.speaker.say(row.voice, text, self.rate.get())
        except Exception as e:
            print(f"Couldn't play {row.voice['name']}: {e}")
            return
        old, self.playing = self.playing, row
        self.play_started = time.monotonic()
        if old is not None and old is not row:
            old.paint()
        row.paint()

    def toggle_preview(self, row):
        if row is None:
            return
        if self.playing is row and self.speaker.speaking():
            self.speaker.stop()
        else:
            self.choose(row)
            self.preview(row)

    def on_speed(self):
        # after moving the speed slider, replay so you hear the new speed
        if self.selected is not None:
            self.preview(self.selected)

    def scroll_to(self, row):
        if len(self.rows) <= VISIBLE_ROWS:
            return
        # worked out from requested sizes, which are known before the window is shown
        gap = self.s(8)
        i = self.rows.index(row)
        y1 = sum(r.frame.winfo_reqheight() + gap for r in self.rows[:i])
        y2 = y1 + row.frame.winfo_reqheight()
        total = self.list_inner.winfo_reqheight() or 1
        top = self.list_canvas.yview()[0] * total
        bottom = top + int(self.list_canvas.cget("height"))
        if y1 < top:
            self.list_canvas.yview_moveto(y1 / total)
        elif y2 > bottom:
            self.list_canvas.yview_moveto((y2 - (bottom - top)) / total)

    def on_wheel(self, event):
        if len(self.rows) > VISIBLE_ROWS:
            self.list_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    # -- the animation loop (about 30 frames a second, only while the window is open)
    def animate(self):
        speaking = self.speaker.speaking()
        # (SAPI takes a moment to start, so don't count a preview as over too early)
        if (not speaking and self.playing is not None
                and time.monotonic() - self.play_started > 0.8):
            row, self.playing = self.playing, None
            row.paint()
            if self.closing:
                self.root.destroy()
                return
        self.orb.speaking = speaking
        self.orb.tick()
        self.root.after(33, self.animate)

    # -- finishing
    def confirm(self):
        if self.selected is None or self.closing:
            return
        voices.save(voice=self.selected.voice["id"], voice_name=self.selected.voice["name"],
                    rate=self.rate.get())
        self.ok.set_text("Saved ✓")
        self.closing = True
        # say goodbye in the new voice; the window closes when it finishes
        self.preview(self.selected, f"Got it. Say {ASSISTANT_NAME} whenever you need me.")
        self.root.after(8000, self.root.destroy)  # in case the voice never reports finishing

    def close(self):
        try:
            self.speaker.stop()
        except Exception:
            pass
        if not voices.has_choice():
            voices.save(voice="")  # keep the Windows default and don't ask again on startup
        self.root.destroy()

    def more_voices(self):
        try:
            os.startfile("ms-settings:speech")
        except Exception:
            pass


def _sharp_on_high_dpi():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def _dark_title_bar(root):
    try:
        import ctypes
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        on = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), ctypes.sizeof(on))
    except Exception:
        pass


def _centre(root):
    root.update_idletasks()
    w, h = root.winfo_reqwidth(), root.winfo_reqheight()
    x = (root.winfo_screenwidth() - w) // 2
    y = (root.winfo_screenheight() - h) // 3
    root.geometry(f"+{x}+{y}")


def main(first_run=None, speaker=None):
    if first_run is None:
        first_run = "--first-run" in sys.argv
    _sharp_on_high_dpi()
    root = tk.Tk()
    root.withdraw()
    App(root, speaker or Speaker(), first_run)
    _dark_title_bar(root)
    _centre(root)
    root.deiconify()
    # come to the front (it may have been started by a hidden background process)
    root.attributes("-topmost", True)
    root.after(400, lambda: root.attributes("-topmost", False))
    root.focus_force()
    root.mainloop()


if __name__ == "__main__":
    main()
