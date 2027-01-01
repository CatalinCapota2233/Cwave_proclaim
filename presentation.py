"""Cwave Proclaim, Phase 2: presentation builder and live output."""
import ctypes
import math
import os
import shutil
import re
import subprocess
import sys
import tkinter as tk
from fractions import Fraction
from tkinter import ttk, messagebox, simpledialog

from main import BG, PANEL, LINE, TEXT, MUTED, button, label, listbox, entry, parse_slides


def names(con):
    return con.execute("SELECT id, name FROM presentations ORDER BY name").fetchall()


def load_items(con, pid):
    return con.execute("SELECT kind, ref_id, title FROM presentation_items "
                       "WHERE presentation_id=? ORDER BY position", (pid,)).fetchall()


def save_items(con, pid, items):
    with con:
        con.execute("DELETE FROM presentation_items WHERE presentation_id=?", (pid,))
        con.executemany(
            "INSERT INTO presentation_items(presentation_id, position, kind, ref_id, title) "
            "VALUES(?,?,?,?,?)", [(pid, i, *item) for i, item in enumerate(items)])


CHORD = re.compile(r"\[[A-G][#b]?(?:maj|min|m|sus|dim|aug|add)?\d{0,2}(?:/[A-G][#b]?)?\]")
OPTIONS = {"scale": 100, "color": "white", "background": "", "shadow": 1, "instant": 1,
           "theme": "light", "ui_size": 100, "start_page": "Live"}


def render(canvas, width, height, text, path, mode):
    """mode: '' normal, 'clear' background only, 'black' nothing."""
    canvas.delete("all")
    if mode == "black":
        return
    text = CHORD.sub("", text)  # the audience never sees chords
    path = path or OPTIONS["background"]
    if not path:  # default gradient: red to amber
        for i in range(48):
            color = f"#{110 + i * 2:02x}{20 + i * 2:02x}14"
            canvas.create_rectangle(0, i * height // 48, width, (i + 1) * height // 48 + 1,
                                    fill=color, width=0)
    if path:
        key = (path, width, height)
        if getattr(canvas, "key", None) != key:
            canvas.key, canvas.image = key, None
            try:
                image = tk.PhotoImage(file=path)
                fit = min(width / image.width(), height / image.height())
                scale = Fraction(fit).limit_denominator(6) or Fraction(1, math.ceil(1 / fit))
                canvas.image = tk.PhotoImage()
                canvas.image.tk.call(canvas.image, "copy", image, "-zoom", scale.numerator,
                                     "-subsample", scale.denominator)
            except tk.TclError:
                pass  # missing or unreadable file: stay on black
        if canvas.image:
            canvas.create_image(width // 2, height // 2, image=canvas.image)
    if mode == "clear" or not text:
        return
    size, shift = max(8, height * OPTIONS["scale"] // 1100), max(1, height // 300)
    while True:  # shrink long slides until they fit
        font = ("TkDefaultFont", -size, "bold")
        probe = canvas.create_text(width // 2, height // 2, text=text, font=font,
                                   width=int(width * .9), justify="center")
        box = canvas.bbox(probe)
        canvas.delete(probe)
        if box[3] - box[1] <= height * .9 or size <= 8:
            break
        size -= 2
    layers = ((shift, "black"),) if OPTIONS["shadow"] else ()
    for offset, color in layers + ((0, OPTIONS["color"]),):
        canvas.create_text(width // 2 + offset, height // 2 + offset, text=text, fill=color,
                           font=font, width=int(width * .9), justify="center")


def second_monitor():
    """(width, height, x, y) of a non-primary monitor, or None."""
    found = []  # (width, height, x, y, primary)
    if sys.platform == "win32":
        from ctypes import wintypes
        kind = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                  ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

        def add(_monitor, _dc, rect, _data):
            r = rect.contents
            found.append((r.right - r.left, r.bottom - r.top, r.left, r.top,
                          r.left == 0 and r.top == 0))
            return True
        ctypes.windll.user32.EnumDisplayMonitors(None, None, kind(add), 0)
    else:
        try:
            text = subprocess.run(["xrandr", "--query"], capture_output=True,
                                  text=True, timeout=3).stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        for primary, *box in re.findall(
                r" connected (primary )?(\d+)x(\d+)\+(\d+)\+(\d+)", text):
            found.append((*map(int, box), bool(primary)))
    if len(found) < 2:
        return None
    main_screen = next((s for s in found if s[4]),
                       next((s for s in found if s[2:4] == (0, 0)), found[0]))
    return next((s[:4] for s in found if s != main_screen and s[2:4] != main_screen[2:4]), None)


class PresentationPage(tk.Frame):
    def __init__(self, parent, db):
        super().__init__(parent, bg=BG, padx=16, pady=16)
        self.db, self.pid, self.items, self.deck = db, None, [], []
        self.output, self.screen, self.mode, self.live = None, None, "", None
        self.video = None
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)

        left, middle, right = (
            tk.Frame(self, bg=PANEL, padx=14, pady=14,
                     highlightthickness=1, highlightbackground=LINE)
            for _ in range(3))
        left.grid(row=0, column=0, sticky="nsew")
        middle.grid(row=0, column=1, sticky="nsew", padx=12)
        right.grid(row=0, column=2, sticky="nsew")
        left.columnconfigure(0, weight=1)
        left.rowconfigure(4, weight=1)
        middle.columnconfigure(0, weight=1)
        middle.rowconfigure(1, weight=1)
        right.columnconfigure(0, weight=1)

        label(left, "PRESENTATION", fg=TEXT,
              font=("TkDefaultFont", 9, "bold")).pack(fill="x", pady=(0, 6))
        self.picker = ttk.Combobox(left, state="readonly")
        self.picker.pack(fill="x", ipady=2)
        self.picker.bind("<<ComboboxSelected>>",
                         lambda _: self.open(self.ids[self.picker.current()]))
        self.row(left, ("New", self.create), ("Delete", self.remove_presentation))
        label(left, "Order of service", fg=TEXT,
              font=("TkDefaultFont", 10, "bold")).pack(fill="x", pady=(8, 2))
        label(left, "Saved automatically", fg=MUTED).pack(fill="x", pady=(0, 5))
        self.order = listbox(left, width=32, height=10)
        self.order.pack(fill="both", expand=True)
        self.order.bind("<<ListboxSelect>>", lambda _: self.show_item())
        self.row(left, ("Up", lambda: self.move(-1)), ("Down", lambda: self.move(1)),
                 ("Remove", self.remove_item))
        label(left, "ADD A SONG", fg=TEXT,
              font=("TkDefaultFont", 9, "bold")).pack(fill="x", pady=(12, 4))
        self.song = ttk.Combobox(left, state="readonly")
        self.song.pack(fill="x", ipady=2)
        self.row(left, ("Add song", self.add_song))
        label(left, "ADD A TEXT SLIDE", fg=TEXT,
              font=("TkDefaultFont", 9, "bold")).pack(fill="x", pady=(12, 4))
        self.text = tk.StringVar()
        entry(left, self.text).pack(fill="x", ipady=4)
        self.row(left, ("Add text", self.add_text))

        label(middle, "SLIDES", fg=TEXT,
              font=("TkDefaultFont", 9, "bold")).grid(row=0, column=0, sticky="w", pady=(0, 8))
        self.slides = listbox(middle, font=("TkDefaultFont", 12))
        self.slides.grid(row=1, column=0, sticky="nsew")
        self.slides.bind("<<ListboxSelect>>", lambda _: self.update_views(True))

        label(right, "LIVE PREVIEW", fg=TEXT,
              font=("TkDefaultFont", 9, "bold")).pack(fill="x", pady=(0, 8))
        self.preview = tk.Canvas(right, width=384, height=216, bg="black", highlightthickness=0)
        self.preview.pack()
        self.row(right, ("Previous", lambda: self.step(-1)), ("Next", lambda: self.step(1)))
        self.row(right, ("Show selected (Enter)", self.go_live))
        self.row(right, ("Black (B)", lambda: self.toggle("black")),
                 ("Clear (C)", lambda: self.toggle("clear")))
        self.row(right, ("Close output", self.close_output))
        self.status = label(right, "Output closed", fg=TEXT)
        self.status.pack(fill="x")
        label(right, "A second monitor is used automatically.\nF11 or double-click: full screen.", justify="left").pack(fill="x", pady=8)
        self.reload()

    def row(self, parent, *actions):
        frame = tk.Frame(parent, bg=BG)
        frame.pack(fill="x", pady=5)
        for name, command in actions:
            button(frame, name, command).pack(side="left", padx=(0, 6))

    # Builder
    def reload(self):
        """Refresh from the database, so song edits show up."""
        rows = names(self.db.con)
        self.ids = [r[0] for r in rows]
        self.picker["values"] = [r[1] for r in rows]
        self.song_rows = self.db.search()
        self.song["values"] = [r[1] for r in self.song_rows]
        if self.pid not in self.ids:
            self.pid = self.ids[0] if self.ids else None
        self.picker.set(rows[self.ids.index(self.pid)][1] if self.pid else "")
        self.open(self.pid, self.selected(self.order))

    def open(self, pid, select=0):
        self.pid = pid
        self.items = load_items(self.db.con, pid) if pid else []
        titles = dict(self.db.search())
        self.order.delete(0, "end")
        for i, (kind, ref, title) in enumerate(self.items):
            shown = titles.get(ref, f"{title} (deleted)") if kind == "song" else title
            self.order.insert("end", f"{i + 1}. {shown}")
        if self.items:
            self.order.selection_set(min(select, len(self.items) - 1))
        self.show_item()

    def create(self):
        name = (simpledialog.askstring("New presentation", "Name:", parent=self) or "").strip()
        if name:
            with self.db.con:
                self.pid = self.db.con.execute(
                    "INSERT INTO presentations(name) VALUES(?)", (name,)).lastrowid
            self.reload()

    def remove_presentation(self):
        if self.pid and messagebox.askyesno("Delete", f"Delete “{self.picker.get()}”?"):
            with self.db.con:
                self.db.con.execute("DELETE FROM presentations WHERE id=?", (self.pid,))
            self.reload()

    def change(self, items, select):
        save_items(self.db.con, self.pid, items)
        self.open(self.pid, select)

    def add(self, item):
        if not self.pid:
            messagebox.showinfo("No presentation", "Create a presentation first.")
            return
        self.change(self.items + [item], len(self.items))

    def add_song(self):
        if self.song.current() >= 0:
            song_id, title = self.song_rows[self.song.current()]
            self.add(("song", song_id, title))

    def add_text(self):
        if self.text.get().strip():
            self.add(("text", None, self.text.get().strip()))

    def move(self, step):
        old = self.selected(self.order)
        new = old + step
        if self.items and 0 <= new < len(self.items):
            items = list(self.items)
            items[old], items[new] = items[new], items[old]
            self.change(items, new)

    def remove_item(self):
        if self.items:
            items = list(self.items)
            del items[self.selected(self.order)]
            self.change(items, self.selected(self.order))

    # Live control
    @staticmethod
    def selected(box):
        current = box.curselection()
        return current[0] if current else 0

    def show_item(self, last=False, push=False):
        self.deck, names_ = [], []
        if self.items:
            kind, ref, title = self.items[self.selected(self.order)]
            if kind == "text":
                self.deck, names_ = [(title, "")], [title]
            elif ref in dict(self.db.search()):
                _, _, lyrics, background = self.db.load(ref)
                for name, body in parse_slides(lyrics):
                    self.deck.append((body, background))
                    names_.append(f"{name + ': ' if name else ''}{body.split(chr(10))[0]}")
        self.slides.delete(0, "end")
        for name in names_:
            self.slides.insert("end", name)
        if self.deck:
            index = len(self.deck) - 1 if last else 0
            self.slides.selection_set(index)
            self.slides.see(index)
        self.update_views(push)

    def step(self, direction):
        index = self.selected(self.slides) + direction
        if 0 <= index < len(self.deck):
            self.slides.selection_clear(0, "end")
            self.slides.selection_set(index)
            self.slides.see(index)
            self.update_views(True)
        else:  # continue into the neighbouring item
            item = self.selected(self.order) + direction
            if 0 <= item < len(self.items):
                self.order.selection_clear(0, "end")
                self.order.selection_set(item)
                self.order.see(item)
                self.show_item(last=direction < 0, push=True)

    def current(self):
        return self.deck[self.selected(self.slides)] if self.deck else ("", "")

    def update_views(self, push=False):
        """The preview always follows; the output only when a slide is chosen."""
        render(self.preview, 384, 216, *self.current(), "")
        if push:
            self.live = self.current()
            self.draw_output()

    def draw_output(self):
        if self.output:
            render(self.screen, max(2, self.screen.winfo_width()),
                   max(2, self.screen.winfo_height()), *self.live, self.mode)
            state = {"": "Live", "black": "Live: black", "clear": "Live: cleared"}
            self.status["text"] = state[self.mode]

    def go_live(self):
        self.send(self.current())

    def play_video(self, path):
        """Play a video inside the output window with mpv."""
        if not shutil.which("mpv"):
            messagebox.showerror("mpv needed", "Install mpv to play video.\n"
                                 "Ubuntu: sudo apt install mpv")
            return
        self.send(("", ""))
        self.output.update()
        env = dict(os.environ)
        env.pop("WAYLAND_DISPLAY", None)  # embedding needs X11 / XWayland
        self.video = subprocess.Popen(
            ["mpv", f"--wid={self.screen.winfo_id()}", "--no-terminal", "--osc=no",
             "--no-input-default-bindings", "--input-vo-keyboard=no", path], env=env)

    def stop_video(self):
        if self.video:
            self.video.terminate()
            try:
                self.video.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.video.kill()
            self.video = None

    def send(self, slide):
        self.stop_video()
        self.mode, self.live = "", slide
        if not self.output:
            self.output = tk.Toplevel(self, bg="black")
            self.output.title("Cwave Proclaim output")
            second = second_monitor()
            if second:
                width, height, x, y = second
                window = self.output
                window.geometry(f"{width}x{height}+{x}+{y}")
                window.after(300, lambda: window.winfo_exists()
                             and window.attributes("-fullscreen", True))
            else:
                self.output.geometry("960x540")
            self.screen = tk.Canvas(self.output, bg="black", highlightthickness=0)
            self.screen.pack(fill="both", expand=True)
            self.screen.bind("<Configure>", lambda _: self.draw_output())
            self.screen.bind("<Double-Button-1>", lambda _: self.fullscreen())
            self.output.bind("<F11>", lambda _: self.fullscreen())
            self.output.bind("<Escape>", lambda _: self.output.attributes("-fullscreen", False))
            self.output.bind("<Key>", self.key)
            self.output.protocol("WM_DELETE_WINDOW", self.close_output)
        self.draw_output()

    def fullscreen(self):
        self.output.attributes("-fullscreen", not self.output.attributes("-fullscreen"))

    def toggle(self, mode):
        self.stop_video()
        self.mode = "" if self.mode == mode else mode
        self.draw_output()

    def close_output(self):
        self.stop_video()
        if self.output:
            self.output.destroy()
            self.output, self.screen = None, None
            self.status["text"] = "Output closed"

    def key(self, event):
        if event.state & 4 or isinstance(event.widget, (tk.Entry, ttk.Entry, tk.Text)):
            return
        actions = {"Right": lambda: self.step(1), "Next": lambda: self.step(1),
                   "Left": lambda: self.step(-1), "Prior": lambda: self.step(-1),
                   "Return": self.go_live, "b": lambda: self.toggle("black"),
                   "c": lambda: self.toggle("clear")}
        action = actions.get(event.keysym if len(event.keysym) > 1 else event.keysym.lower())
        if action:
            action()