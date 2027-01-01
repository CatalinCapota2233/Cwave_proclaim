#!/usr/bin/env python3
"""Cwave Proclaim: main window, navigation, database, song manager."""
import math
import os
import shutil
import sqlite3
import sys
import unicodedata
import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

BG, PANEL, FIELD = "#17191d", "#20232a", "#2a2e37"
LINE, TEXT, MUTED, ACCENT = "#3a3f4b", "#eceef2", "#969daa", "#3d7eff"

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
            if first.startswith("[") and first.endswith("]"):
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
                     bg=ACCENT if primary else FIELD, fg=TEXT, activebackground=LINE,
                     activeforeground=TEXT, disabledforeground="#5d636e",
                     padx=12, pady=6, **options)


def label(parent, text, **options):
    options.setdefault("fg", MUTED)
    return tk.Label(parent, text=text, bg=parent["bg"], anchor="w", **options)


def listbox(parent, **options):
    return tk.Listbox(parent, bg=FIELD, fg=TEXT, selectbackground=ACCENT, relief="flat",
                      highlightthickness=1, highlightbackground=LINE,
                      exportselection=False, activestyle="none", **options)


def entry(parent, variable):
    return tk.Entry(parent, textvariable=variable, bg=FIELD, fg=TEXT, relief="flat",
                    insertbackground=TEXT, highlightthickness=1,
                    highlightbackground=LINE, highlightcolor=ACCENT)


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
        side = tk.Frame(self, bg=BG)
        side.grid(row=0, column=0, sticky="ns", padx=(0, 16))
        label(side, "Search titles and lyrics").pack(fill="x")
        self.search_entry = entry(side, self.query)
        self.search_entry.pack(fill="x", ipady=4, pady=(2, 8))
        button(side, "New song", self.new, primary=True).pack(side="bottom", fill="x", pady=(8, 0))
        self.songs = listbox(side, width=20)
        self.songs.pack(fill="y", expand=True)
        self.songs.bind("<<ListboxSelect>>", self.on_select)

    def _build_editor(self):
        box = tk.Frame(self, bg=BG)
        box.grid(row=0, column=1, sticky="nsew")
        label(box, "Title").pack(fill="x")
        entry(box, self.title).pack(fill="x", ipady=5, pady=(2, 8))
        label(box, "Category (pick one or type a new one)").pack(fill="x")
        self.combo = ttk.Combobox(box, textvariable=self.category)
        self.combo.pack(fill="x", pady=(2, 8))
        label(box, "Lyrics: blank line = new slide; [Verse 1] or [Chorus] names it").pack(fill="x")
        bar = tk.Frame(box, bg=BG)
        bar.pack(side="bottom", fill="x", pady=(8, 0))
        button(bar, "Save song", self.save, primary=True).pack(side="left")
        button(bar, "Delete song", self.delete).pack(side="right")
        self.lyrics = tk.Text(box, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat",
                              undo=True, wrap="word", width=20, height=10, padx=10, pady=8,
                              font=("TkDefaultFont", 12))
        self.lyrics.pack(fill="both", expand=True, pady=(2, 0))
        self.lyrics.bind("<KeyRelease>", lambda _: self.show_slides())

    def _build_preview(self):
        side = tk.Frame(self, bg=BG)
        side.grid(row=0, column=2, sticky="ns", padx=(16, 0))
        label(side, "Slide order").pack(fill="x")
        self.slides = listbox(side, height=10, width=24)
        self.slides.pack(fill="both", expand=True, pady=(2, 8))
        self.slides.bind("<<ListboxSelect>>", lambda _: self.draw())
        moves = tk.Frame(side, bg=BG)
        moves.pack(fill="x")
        button(moves, "Move up", lambda: self.move(-1)).pack(side="left")
        button(moves, "Move down", lambda: self.move(1)).pack(side="left", padx=8)
        self.canvas = tk.Canvas(side, width=320, height=180, bg="black", highlightthickness=0)
        self.canvas.pack(pady=8)
        self.bg_label = label(side, "")
        self.bg_label.pack(fill="x")
        row = tk.Frame(side, bg=BG)
        row.pack(fill="x", pady=(4, 0))
        button(row, "Choose background", self.choose_background).pack(side="left")
        button(row, "Remove", lambda: self.set_background("")).pack(side="left", padx=8)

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
        self.geometry("1200x720")
        self.minsize(1050, 650)
        self.configure(bg=BG)
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TCombobox", fieldbackground=FIELD, background=FIELD,
                        foreground=TEXT, arrowcolor=TEXT, bordercolor=LINE)
        for option, value in (("background", FIELD), ("foreground", TEXT)):
            self.option_add(f"*TCombobox*Listbox.{option}", value)
        self.db = Database(data_path())

        nav = tk.Frame(self, bg=PANEL, padx=10, pady=14)
        nav.pack(side="left", fill="y")
        label(nav, "Cwave Proclaim", fg=TEXT, font=("TkDefaultFont", 14, "bold")).pack(
            fill="x", pady=(0, 16))
        self.nav = {}
        for name, phase in (("Dashboard", 0), ("Songs", 0), ("Bible", 0), ("Media", 0),
                            ("Presentations", 0), ("Schedule", "later"), ("Settings", 0)):
            item = button(nav, f"{name} ({phase if phase == 'later' else f'phase {phase}'})" if phase else name,
                          lambda n=name: self.show(n), anchor="w", width=20)
            item.pack(fill="x", pady=2)
            if phase:
                item["state"] = "disabled"
            self.nav[name] = item

        area = tk.Frame(self, bg=BG)
        area.pack(side="left", fill="both", expand=True)
        area.rowconfigure(0, weight=1)
        area.columnconfigure(0, weight=1)
        self.songs = SongPage(area, self.db)
        dashboard = tk.Frame(area, bg=BG, padx=32, pady=28)
        self.summary = label(dashboard, "", fg=TEXT, font=("TkDefaultFont", 18))
        self.summary.pack(fill="x")
        label(dashboard, "Recently edited").pack(fill="x", pady=(20, 6))
        self.recent = label(dashboard, "", fg=TEXT, justify="left")
        self.recent.pack(fill="x")
        button(dashboard, "New song", self.new_song, primary=True).pack(anchor="w", pady=20)
        from presentation import PresentationPage  # imported here to avoid a cycle
        self.live = PresentationPage(area, self.db)
        from bible import BiblePage
        from library import MediaPage, SettingsPage, load_options
        load_options(self.db.con)
        self.bible = BiblePage(area, self.db, self.live)
        self.pages = {"Dashboard": dashboard, "Songs": self.songs, "Presentations": self.live,
                      "Bible": self.bible,
                      "Media": MediaPage(area, self.db, self.live),
                      "Settings": SettingsPage(area, self.db, self.songs)}
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")

        self.bind("<Control-n>", lambda _: self.new_song())
        self.bind("<Control-s>", lambda _: self.page == "Songs" and self.songs.save())
        self.bind("<Control-f>", lambda _: (self.show("Songs"), self.songs.search_entry.focus_set()))
        keyed = {n: self.pages[n] for n in ("Presentations", "Bible", "Media")}
        self.bind("<Key>", lambda e: self.page in keyed and keyed[self.page].key(e))
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.show("Dashboard")

    def show(self, name):
        if name == "Dashboard":
            count = len(self.db.search())
            self.summary["text"] = f"{count} song{'s' if count != 1 else ''} in your library"
            self.recent["text"] = "\n".join(r[0] for r in self.db.recent()) or "No songs yet."
        self.page = name
        if name == "Presentations":
            self.live.reload()
        self.pages[name].tkraise()
        for key, item in self.nav.items():
            item["bg"] = ACCENT if key == name else FIELD

    def new_song(self):
        self.show("Songs")
        self.songs.new()

    def close(self):
        if self.songs.confirm_discard():
            self.db.con.close()
            self.destroy()


if __name__ == "__main__":
    App().mainloop()