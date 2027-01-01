#!/usr/bin/env python3
"""Cwave Proclaim: main window, navigation, database, song manager."""
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import unicodedata
import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox, font as tkfont

SCHEMA = """
CREATE TABLE IF NOT EXISTS categories(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS songs(id INTEGER PRIMARY KEY, title TEXT NOT NULL,
  category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
  background TEXT NOT NULL DEFAULT '', updated TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS song_slides(id INTEGER PRIMARY KEY,
  song_id INTEGER NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
  position INTEGER NOT NULL, label TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS presentations(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS presentation_items(id INTEGER PRIMARY KEY,
  presentation_id INTEGER NOT NULL REFERENCES presentations(id) ON DELETE CASCADE,
  position INTEGER NOT NULL, kind TEXT NOT NULL, ref_id INTEGER, title TEXT);
CREATE TABLE IF NOT EXISTS bible_references(id INTEGER PRIMARY KEY, book TEXT NOT NULL,
  chapter INTEGER NOT NULL, verse INTEGER NOT NULL, translation TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""


def fold(value):
    """Search key that ignores case and accents (ș = s, ë = e)."""
    decomposed = unicodedata.normalize("NFKD", value or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def parse_slides(text):
    """Blank lines separate slides; an optional first line [Label] names one."""
    blocks, current = [], []
    for line in text.split("\n") + [""]:
        if line.strip():
            current.append(line.rstrip())
        elif current:
            label = ""
            first = current[0].strip()
            if re.fullmatch(r"\[[^\[\]]{2,}\]", first) and not re.match(r"\[[A-G][#bm\d/]", first):
                label, current = first[1:-1].strip(), current[1:]
            blocks.append((label, "\n".join(current)))
            current = []
    return blocks


def render_slides(slides):
    return "\n\n".join(
        "\n".join(part for part in (f"[{label}]" if label else "", body) if part)
        for label, body in slides)


def data_path():
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home()))
    else:
        base = Path.home() / ".local" / "share"
    folder = base / "CwaveProclaim"
    folder.mkdir(parents=True, exist_ok=True)
    database = folder / "cwave_proclaim.db"
    old = base / "CwaveWorship" / "cwave_worship.db"  # data from the previous name
    if old.exists() and not database.exists():
        shutil.copy(old, database)
    return database


THEMES = {
    "light": dict(BG="#f4f6fa", PANEL="#ffffff", FIELD="#f8f9fc", LINE="#e2e7ef",
                  TEXT="#172338", MUTED="#718096", ACCENT="#4f5fd5", ACCENT_TEXT="#4f5fd5",
                  HOVER="#edf1f7", SELECT="#e9ecff", HERO="#e9edff", OK_BG="#ecf7f1",
                  OK_FG="#25805a", CHORD_FG="#a15b00"),
    "dark": dict(BG="#10151f", PANEL="#18202d", FIELD="#222b3a", LINE="#2f3a4d",
                 TEXT="#e8edf5", MUTED="#9aa7bb", ACCENT="#5563d8", ACCENT_TEXT="#aab4ff",
                 HOVER="#2c374a", SELECT="#303a6b", HERO="#232b52", OK_BG="#17352a",
                 OK_FG="#6fd6a4", CHORD_FG="#f0b45a"),
}


def load_prefs():
    """Theme and size must be known before the first widget is created."""
    try:
        con = sqlite3.connect(data_path())
        try:
            return dict(con.execute("SELECT key, value FROM settings"))
        finally:
            con.close()
    except (OSError, sqlite3.Error):
        return {}  # first start: no database yet


PREFS = load_prefs()
COLORS = THEMES.get(PREFS.get("theme"), THEMES["light"])
(BG, PANEL, FIELD, LINE, TEXT, MUTED, ACCENT, ACCENT_TEXT, HOVER, SELECT, HERO, OK_BG,
 OK_FG, CHORD_FG) = COLORS.values()


class Database:
    def __init__(self, path):
        self.con = sqlite3.connect(path)
        self.con.execute("PRAGMA foreign_keys = ON")
        self.con.create_function("fold", 1, fold)
        self.con.executescript(SCHEMA)

    def search(self, query=""):
        key = fold(query.strip())
        return self.con.execute(
            "SELECT s.id, s.title FROM songs s WHERE instr(fold(s.title), ?) > 0 "
            "OR EXISTS(SELECT 1 FROM song_slides x WHERE x.song_id = s.id "
            "AND instr(fold(x.body), ?) > 0) ORDER BY fold(s.title)", (key, key)).fetchall()

    def recent(self):
        return self.con.execute(
            "SELECT title FROM songs ORDER BY updated DESC LIMIT 8").fetchall()

    def categories(self):
        return [r[0] for r in self.con.execute("SELECT name FROM categories ORDER BY name")]

    def load(self, song_id):
        title, category, background = self.con.execute(
            "SELECT s.title, IFNULL(c.name, ''), s.background FROM songs s "
            "LEFT JOIN categories c ON c.id = s.category_id WHERE s.id = ?",
            (song_id,)).fetchone()
        slides = self.con.execute(
            "SELECT label, body FROM song_slides WHERE song_id = ? ORDER BY position",
            (song_id,)).fetchall()
        return title, category, render_slides(slides), background

    def save(self, song_id, title, category, text, background):
        with self.con:  # one transaction: all or nothing
            category_id = None
            if category:
                self.con.execute("INSERT OR IGNORE INTO categories(name) VALUES(?)", (category,))
                category_id = self.con.execute(
                    "SELECT id FROM categories WHERE name = ?", (category,)).fetchone()[0]
            values = (title, category_id, background)
            if song_id is None:
                song_id = self.con.execute(
                    "INSERT INTO songs(title, category_id, background) VALUES(?,?,?)",
                    values).lastrowid
            else:
                self.con.execute(
                    "UPDATE songs SET title=?, category_id=?, background=?, "
                    "updated=CURRENT_TIMESTAMP WHERE id=?", values + (song_id,))
                self.con.execute("DELETE FROM song_slides WHERE song_id=?", (song_id,))
            self.con.executemany(
                "INSERT INTO song_slides(song_id, position, label, body) VALUES(?,?,?,?)",
                [(song_id, i, a, b) for i, (a, b) in enumerate(parse_slides(text))])
        return song_id

    def delete(self, song_id):
        with self.con:
            self.con.execute("UPDATE presentation_items SET ref_id=NULL "
                             "WHERE kind='song' AND ref_id=?", (song_id,))
            self.con.execute("DELETE FROM songs WHERE id=?", (song_id,))


def button(parent, label, command, primary=False, **options):
    return tk.Button(parent, text=label, command=command, relief="flat", bd=0,
                     bg=ACCENT if primary else FIELD, fg="#ffffff" if primary else TEXT,
                     activebackground="#414fc0" if primary else HOVER,
                     activeforeground="#ffffff" if primary else TEXT,
                     disabledforeground="#aab2c0", padx=14, pady=8,
                     highlightthickness=1 if not primary else 0,
                     highlightbackground=LINE, highlightcolor=LINE, cursor="hand2",
                     font=("TkDefaultFont", 10, "bold" if primary else "normal"),
                     **options)


def label(parent, text, **options):
    options.setdefault("fg", MUTED)
    options.setdefault("font", ("TkDefaultFont", 9))
    return tk.Label(parent, text=text, bg=parent["bg"], anchor="w", **options)


def listbox(parent, **options):
    options.setdefault("font", ("TkDefaultFont", 10))
    options.setdefault("activestyle", "none")
    return tk.Listbox(parent, bg=PANEL, fg=TEXT, selectbackground=SELECT,
                      selectforeground=TEXT, relief="flat",
                      highlightthickness=1, highlightbackground=LINE,
                      exportselection=False, **options)


def entry(parent, variable):
    return tk.Entry(parent, textvariable=variable, bg=FIELD, fg=TEXT, relief="flat",
                    insertbackground=TEXT, highlightthickness=1,
                    highlightbackground=LINE, highlightcolor=ACCENT,
                    font=("TkDefaultFont", 10), bd=0)


class SongPage(tk.Frame):
    def __init__(self, parent, db):
        super().__init__(parent, bg=BG, padx=16, pady=16)
        self.db, self.song_id, self.ids, self.image = db, None, [], None
        self.query, self.title, self.category, self.background = (tk.StringVar() for _ in range(4))
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        self._build_list()
        self._build_editor()
        self._build_preview()
        self.query.trace_add("write", lambda *_: self.refresh())
        self.clear()
        self.refresh()

    def _build_list(self):
        side = tk.Frame(self, bg=PANEL, padx=14, pady=14,
                        highlightthickness=1, highlightbackground=LINE)
        side.grid(row=0, column=0, sticky="ns", padx=(0, 12))
        label(side, "SONG LIBRARY", fg=TEXT,
              font=("TkDefaultFont", 9, "bold")).pack(fill="x", pady=(0, 5))
        label(side, "Search titles and lyrics").pack(fill="x")
        self.search_entry = entry(side, self.query)
        self.search_entry.pack(fill="x", ipady=4, pady=(2, 8))
        button(side, "New song", self.new, primary=True).pack(side="bottom", fill="x", pady=(8, 0))
        self.songs = listbox(side, width=20)
        self.songs.pack(fill="y", expand=True)
        self.songs.bind("<<ListboxSelect>>", self.on_select)

    def _build_editor(self):
        box = tk.Frame(self, bg=PANEL, padx=16, pady=14,
                       highlightthickness=1, highlightbackground=LINE)
        box.grid(row=0, column=1, sticky="nsew")
        label(box, "EDIT SONG", fg=TEXT,
              font=("TkDefaultFont", 9, "bold")).pack(fill="x", pady=(0, 8))
        label(box, "Title").pack(fill="x")
        entry(box, self.title).pack(fill="x", ipady=5, pady=(2, 8))
        label(box, "Category (pick one or type a new one)").pack(fill="x")
        self.combo = ttk.Combobox(box, textvariable=self.category)
        self.combo.pack(fill="x", pady=(2, 8))
        label(box, "Lyrics: blank line = new slide; [Verse 1] or [Chorus] names it").pack(fill="x")
        bar = tk.Frame(box, bg=PANEL)
        bar.pack(side="bottom", fill="x", pady=(8, 0))
        button(bar, "Save song", self.save, primary=True).pack(side="left")
        button(bar, "Delete song", self.delete).pack(side="right")
        self.lyrics = tk.Text(box, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat",
                              highlightthickness=1, highlightbackground=LINE,
                              highlightcolor=ACCENT, undo=True, wrap="word",
                              width=20, height=10, padx=12, pady=10,
                              font=("TkDefaultFont", 12))
        self.lyrics.pack(fill="both", expand=True, pady=(2, 0))
        self.lyrics.bind("<KeyRelease>", lambda _: self.show_slides())

    def _build_preview(self):
        side = tk.Frame(self, bg=PANEL, padx=14, pady=14,
                        highlightthickness=1, highlightbackground=LINE)
        side.grid(row=0, column=2, sticky="ns", padx=(12, 0))
        label(side, "SLIDE PREVIEW", fg=TEXT,
              font=("TkDefaultFont", 9, "bold")).pack(fill="x", pady=(0, 5))
        label(side, "Slide order").pack(fill="x")
        self.slides = listbox(side, height=10, width=24)
        self.slides.pack(fill="both", expand=True, pady=(2, 8))
        self.slides.bind("<<ListboxSelect>>", lambda _: self.draw())
        moves = tk.Frame(side, bg=PANEL)
        moves.pack(fill="x")
        button(moves, "Move up", lambda: self.move(-1)).pack(side="left")
        button(moves, "Move down", lambda: self.move(1)).pack(side="left", padx=8)
        self.canvas = tk.Canvas(side, width=320, height=180, bg="black", highlightthickness=0)
        self.canvas.pack(pady=8)
        self.bg_label = label(side, "")
        self.bg_label.pack(fill="x")
        row = tk.Frame(side, bg=PANEL)
        row.pack(fill="x", pady=(4, 0))
        button(row, "Choose background", self.choose_background).pack(side="left")
        button(row, "Remove", lambda: self.set_background("")).pack(side="left", padx=8)

    def sync(self):
        """Show changes made elsewhere, unless this editor has unsaved work."""
        if self.state() == self.saved:
            if self.song_id in [r[0] for r in self.db.search()]:
                self.fill(self.song_id, *self.db.load(self.song_id))
            else:
                self.clear()
        self.refresh()

    # Editor state
    def state(self):
        return (self.title.get().strip(), self.category.get().strip(),
                render_slides(parse_slides(self.lyrics.get("1.0", "end-1c"))),
                self.background.get())

    def fill(self, song_id, title, category, text, background):
        self.song_id = song_id
        self.title.set(title)
        self.category.set(category)
        self.lyrics.delete("1.0", "end")
        self.lyrics.insert("1.0", text)
        self.lyrics.edit_reset()
        self.set_background(background)
        self.show_slides()
        self.saved = self.state()

    def clear(self):
        self.fill(None, "", "", "", "")

    def confirm_discard(self):
        if self.state() == self.saved:
            return True
        answer = messagebox.askyesnocancel("Unsaved changes", "Save changes to this song?")
        if answer is None:
            return False
        return self.save() if answer else True

    # Actions
    def refresh(self):
        rows = self.db.search(self.query.get())
        self.ids = [r[0] for r in rows]
        self.songs.delete(0, "end")
        for _, title in rows:
            self.songs.insert("end", title)
        self.highlight()
        self.combo["values"] = self.db.categories()

    def highlight(self):
        self.songs.selection_clear(0, "end")
        if self.song_id in self.ids:
            self.songs.selection_set(self.ids.index(self.song_id))

    def on_select(self, _event):
        selection = self.songs.curselection()
        if not selection:
            return
        target = self.ids[selection[0]]
        if target == self.song_id:
            return
        if self.confirm_discard():
            self.fill(target, *self.db.load(target))
        self.highlight()

    def new(self):
        if self.confirm_discard():
            self.clear()
            self.highlight()

    def save(self):
        title, category, text, background = self.state()
        if not title:
            messagebox.showwarning("Title needed", "Give the song a title before saving.")
            return False
        try:
            self.song_id = self.db.save(self.song_id, title, category, text, background)
        except sqlite3.Error as error:
            messagebox.showerror("Could not save", str(error))
            return False
        self.saved = self.state()
        self.refresh()
        return True

    def delete(self):
        if self.song_id is None:
            messagebox.showinfo("Delete song", "Select a saved song first.")
            return
        if messagebox.askyesno("Delete song", f"Permanently delete “{self.saved[0]}”?"):
            try:
                self.db.delete(self.song_id)
            except sqlite3.Error as error:
                messagebox.showerror("Could not delete", str(error))
                return
            self.clear()
            self.refresh()

    # Slides and preview
    def show_slides(self, select=None):
        if select is None:
            current = self.slides.curselection()
            select = current[0] if current else 0
        self.parsed = parse_slides(self.lyrics.get("1.0", "end-1c"))
        self.slides.delete(0, "end")
        for i, (name, body) in enumerate(self.parsed):
            first = body.split("\n")[0]
            self.slides.insert("end", f"{i + 1}. {name or 'Slide'}: {first}")
        if self.parsed:
            select = min(select, len(self.parsed) - 1)
            self.slides.selection_set(select)
            self.slides.see(select)
        self.draw()

    def move(self, step):
        current = self.slides.curselection()
        if not current:
            return
        old, new = current[0], current[0] + step
        if 0 <= new < len(self.parsed):
            slides = list(self.parsed)
            slides[old], slides[new] = slides[new], slides[old]
            self.lyrics.delete("1.0", "end")
            self.lyrics.insert("1.0", render_slides(slides))
            self.show_slides(new)

    def choose_background(self):
        path = filedialog.askopenfilename(filetypes=[("PNG or GIF images", "*.png *.gif *.PNG *.GIF")])
        if path:
            self.set_background(path)

    def set_background(self, path):
        self.background.set(path)
        self.image, note = None, "No background"
        if path:
            note = Path(path).name
            try:
                image = tk.PhotoImage(file=path)
                factor = max(1, math.ceil(image.width() / 320), math.ceil(image.height() / 180))
                self.image = image.subsample(factor)
            except tk.TclError:
                note = f"Cannot open {note}. Choose it again."
        self.bg_label["text"] = note
        self.draw()

    def draw(self):
        self.canvas.delete("all")
        if self.image:
            self.canvas.create_image(160, 90, image=self.image)
        current = self.slides.curselection()
        if current:
            body = self.parsed[current[0]][1]
            for offset, color in ((1, "black"), (0, "white")):  # shadow, then text
                self.canvas.create_text(160 + offset, 90 + offset, text=body, fill=color,
                                        width=300, justify="center",
                                        font=("TkDefaultFont", 11, "bold"))


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Cwave Proclaim")
        self.geometry("1360x740")
        self.minsize(1220, 650)
        self.configure(bg=BG)
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", bordercolor=LINE, lightcolor=PANEL, darkcolor=PANEL,
                        foreground=TEXT, background=PANEL, fieldbackground=FIELD,
                        troughcolor=FIELD)
        style.configure("TCombobox", fieldbackground=FIELD, background=PANEL,
                        foreground=TEXT, arrowcolor=MUTED, bordercolor=LINE,
                        padding=(8, 6), relief="flat")
        style.map("TCombobox", fieldbackground=[("readonly", PANEL)],
                  foreground=[("readonly", TEXT)], selectbackground=[("readonly", PANEL)],
                  selectforeground=[("readonly", TEXT)])
        style.configure("TNotebook", background=PANEL, borderwidth=0, tabmargins=(0, 0, 0, 0))
        style.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(14, 9),
                        borderwidth=0)
        style.map("TNotebook.Tab", background=[("selected", SELECT)],
                  foreground=[("selected", ACCENT_TEXT)])
        style.configure("Vertical.TScrollbar", background=FIELD, troughcolor=PANEL,
                        bordercolor=PANEL, arrowsize=12)
        for option, value in (("background", PANEL), ("foreground", TEXT)):
            self.option_add(f"*TCombobox*Listbox.{option}", value)
        self.db = Database(data_path())
        self.scale_interface()

        sidebar = tk.Frame(self, bg="#152238", width=238)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        brand = tk.Frame(sidebar, bg="#152238", padx=22, pady=25)
        brand.pack(fill="x")
        tk.Label(brand, text="C", bg=ACCENT, fg="#ffffff", width=2, height=1,
                 font=("TkDefaultFont", 15, "bold")).pack(side="left", padx=(0, 11))
        tk.Label(brand, text="CWAVE\nPROCLAIM", bg="#152238", fg="#ffffff",
                 justify="left", anchor="w",
                 font=("TkDefaultFont", 10, "bold")).pack(side="left")
        tk.Frame(sidebar, bg="#2a3a54", height=1).pack(fill="x", padx=20, pady=(0, 23))
        self.nav = {}
        self.nav_group(sidebar, "WORKSPACE", ("Live", "Presentations", "Schedule"))
        self.nav_group(sidebar, "LIBRARY", ("Songs", "Bible", "Media"))
        self.nav_group(sidebar, "APP", ("Dashboard", "Settings"))
        tk.Frame(sidebar, bg="#2a3a54", height=1).pack(side="bottom", fill="x",
                                                       padx=20, pady=(0, 14))
        tk.Label(sidebar, text="WORSHIP PRESENTATION\nMade for your community",
                 bg="#152238", fg="#9aa9be", justify="left", anchor="w",
                 font=("TkDefaultFont", 8), padx=22, pady=0).pack(side="bottom", fill="x",
                                                                  pady=(0, 19))

        shell = tk.Frame(self, bg=BG)
        shell.pack(side="left", fill="both", expand=True)
        self.header = tk.Frame(shell, bg=PANEL, padx=32, pady=19,
                               highlightthickness=1, highlightbackground=LINE)
        self.header.pack(side="top", fill="x")
        header_copy = tk.Frame(self.header, bg=PANEL)
        header_copy.pack(side="left", fill="x", expand=True)
        self.page_title = tk.Label(header_copy, text="", bg=PANEL, fg=TEXT, anchor="w",
                                   font=("TkDefaultFont", 17, "bold"))
        self.page_title.pack(anchor="w")
        self.page_subtitle = tk.Label(header_copy, text="", bg=PANEL, fg=MUTED, anchor="w",
                                      font=("TkDefaultFont", 9))
        self.page_subtitle.pack(anchor="w", pady=(4, 0))
        tk.Label(self.header, text="●  READY", bg=OK_BG, fg=OK_FG,
                 padx=12, pady=7, font=("TkDefaultFont", 8, "bold")).pack(side="right")
        button(self.header, "⚙  Settings",
               lambda: self.show("Settings")).pack(side="right", padx=(0, 12))
        area = tk.Frame(shell, bg=BG)
        area.pack(side="top", fill="both", expand=True)
        area.rowconfigure(0, weight=1)
        area.columnconfigure(0, weight=1)
        self.songs = SongPage(area, self.db)
        dashboard = tk.Frame(area, bg=BG, padx=28, pady=24)
        hero = tk.Frame(dashboard, bg=HERO, padx=24, pady=22)
        hero.pack(fill="x", pady=(0, 18))
        tk.Label(hero, text="WELCOME TO CWAVE PROCLAIM", bg=HERO, fg=ACCENT_TEXT,
                 font=("TkDefaultFont", 9, "bold"), anchor="w").pack(fill="x")
        self.summary = tk.Label(hero, text="", bg=HERO, fg=TEXT,
                                font=("TkDefaultFont", 21, "bold"), anchor="w")
        self.summary.pack(fill="x", pady=(5, 3))
        tk.Label(hero, text="Prepare songs, Scripture and presentations for your next service.",
                 bg=HERO, fg=MUTED, font=("TkDefaultFont", 10),
                 anchor="w").pack(fill="x")
        button(hero, "＋  Create a song", self.new_song, primary=True).pack(anchor="w", pady=(16, 0))
        self.dashboard_cards = tk.Frame(dashboard, bg=BG)
        self.dashboard_cards.pack(fill="x", pady=(0, 18))
        self.song_card_value = self.metric_card(self.dashboard_cards, "SONGS", "0")
        self.show_card_value = self.metric_card(self.dashboard_cards, "PRESENTATIONS", "0")
        recent_card = tk.Frame(dashboard, bg=PANEL, padx=20, pady=18,
                               highlightthickness=1, highlightbackground=LINE)
        recent_card.pack(fill="x")
        tk.Label(recent_card, text="Recently edited", bg=PANEL, fg=TEXT,
                 font=("TkDefaultFont", 12, "bold"), anchor="w").pack(fill="x")
        self.recent = tk.Label(recent_card, text="", bg=PANEL, fg=MUTED,
                               justify="left", anchor="w", font=("TkDefaultFont", 10))
        self.recent.pack(fill="x", pady=(10, 0))
        from presentation import PresentationPage  # imported here to avoid a cycle
        self.live = PresentationPage(area, self.db)
        from bible import BiblePage
        from library import MediaPage, SettingsPage, load_options
        load_options(self.db.con)
        from schedule import SchedulePage
        from workspace import WorkspacePage
        self.bible = BiblePage(area, self.db, self.live)
        self.pages = {"Dashboard": dashboard, "Songs": self.songs, "Presentations": self.live,
                      "Bible": self.bible,
                      "Media": MediaPage(area, self.db, self.live),
                      "Settings": SettingsPage(area, self.db, self.songs),
                      "Schedule": SchedulePage(area, self.db, self.open_presentation),
                      "Live": WorkspacePage(area, self.db, self.live, self.songs)}
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")

        self.bind("<Control-n>", lambda _: self.new_song())
        self.bind("<Control-s>", lambda _: self.songs.save() if self.page == "Songs" else self.page == "Live" and self.pages["Live"].save())
        self.bind("<Control-f>", lambda _: (self.show("Songs"), self.songs.search_entry.focus_set()))
        keyed = {n: self.pages[n] for n in ("Live", "Presentations", "Bible", "Media")}
        self.bind("<Key>", lambda e: self.page in keyed and keyed[self.page].key(e))
        self.protocol("WM_DELETE_WINDOW", self.close)
        start = PREFS.get("start_page")
        self.show(start if start in self.pages else "Live")

    def scale_interface(self):
        """Fonts only; the projected slide has its own size setting."""
        factor = int(PREFS.get("ui_size", 100)) / 100
        if factor == 1:
            return
        self.tk.call("tk", "scaling", float(self.tk.call("tk", "scaling")) * factor)
        for name in ("TkDefaultFont", "TkTextFont"):  # may be sized in pixels
            named = tkfont.nametofont(name)
            if named.cget("size") < 0:
                named.configure(size=round(named.cget("size") * factor))

    def restart(self):
        if self.close():
            subprocess.Popen([sys.executable, str(Path(__file__).resolve())])

    def nav_group(self, parent, heading, pages):
        icons = {"Live": "●", "Presentations": "▧", "Schedule": "▦", "Songs": "♫",
                 "Bible": "✦", "Media": "▣", "Dashboard": "◫", "Settings": "⚙"}
        tk.Label(parent, text=heading, bg="#152238", fg="#8797ae", anchor="w",
                 font=("TkDefaultFont", 8, "bold"), padx=22).pack(fill="x", pady=(0, 7))
        for name in pages:
            item = tk.Button(parent, text=f"{icons[name]}    {name}",
                             command=lambda n=name: self.show(n),
                             relief="flat", bd=0, bg="#152238", fg="#c5cfdd",
                             activebackground="#263752", activeforeground="#ffffff",
                             anchor="w", padx=15, pady=10, cursor="hand2", highlightthickness=0,
                             font=("TkDefaultFont", 10))
            item.pack(fill="x", padx=12, pady=2)
            self.nav[name] = item
        tk.Frame(parent, bg="#17243a", height=18).pack(fill="x")

    def metric_card(self, parent, title, value):
        card = tk.Frame(parent, bg=PANEL, padx=18, pady=14,
                        highlightthickness=1, highlightbackground=LINE)
        card.pack(side="left", fill="x", expand=True, padx=(0, 12))
        tk.Label(card, text=title, bg=PANEL, fg=MUTED, anchor="w",
                 font=("TkDefaultFont", 8, "bold")).pack(fill="x")
        number = tk.Label(card, text=value, bg=PANEL, fg=TEXT, anchor="w",
                          font=("TkDefaultFont", 19, "bold"))
        number.pack(fill="x", pady=(4, 0))
        return number

    def show(self, name):
        if name == "Dashboard":
            count = len(self.db.search())
            self.summary["text"] = f"{count} song{'s' if count != 1 else ''} in your library"
            self.song_card_value["text"] = str(count)
            self.show_card_value["text"] = str(
                self.db.con.execute("SELECT COUNT(*) FROM presentations").fetchone()[0])
            self.recent["text"] = "\n".join(r[0] for r in self.db.recent()) or "No songs yet."
        titles = {
            "Live": ("Live workspace", "Build an agenda, prepare lyrics and control the screen."),
            "Dashboard": ("Dashboard", "A quick overview of your worship library."),
            "Songs": ("Song library", "Create, organize and preview song slides."),
            "Bible": ("Bible", "Browse, search and project Scripture."),
            "Media": ("Media library", "Manage background images and video."),
            "Presentations": ("Presentations", "Arrange slides and control your live output."),
            "Schedule": ("Service schedule", "Plan upcoming services and open their presentations."),
            "Settings": ("Settings & backup", "Customize projection and manage your data."),
        }
        title, subtitle = titles[name]
        self.page_title["text"], self.page_subtitle["text"] = title, subtitle
        self.page = name
        if name == "Songs":
            self.songs.sync()
        if name in ("Live", "Presentations", "Schedule"):
            self.pages[name].reload()
        self.pages[name].tkraise()
        for key, item in self.nav.items():
            item.configure(bg="#2c4263" if key == name else "#152238",
                           fg="#ffffff" if key == name else "#d3d9e5")

    def open_presentation(self, pid):
        self.live.pid = pid
        self.show("Presentations")

    def new_song(self):
        self.show("Songs")
        self.songs.new()

    def close(self):
        if self.pages["Live"].confirm() and self.songs.confirm_discard():
            self.live.stop_video()
            self.db.con.close()
            self.destroy()
            return True
        return False


if __name__ == "__main__":
    App().mainloop()