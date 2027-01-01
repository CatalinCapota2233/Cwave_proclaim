"""Cwave Proclaim, Phase 4: media library, settings, JSON import/export."""
import json
import os
import sqlite3
import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

from main import BG, FIELD, TEXT, button, label, listbox
from presentation import OPTIONS, render, names, load_items, save_items

IMAGES, VIDEOS = (".png", ".gif"), (".mp4", ".mkv", ".avi", ".mov", ".webm")


class MediaPage(tk.Frame):
    def __init__(self, parent, db, live):
        super().__init__(parent, bg=BG, padx=16, pady=16)
        self.con, self.live, self.paths = db.con, live, []
        with self.con:
            self.con.execute("CREATE TABLE IF NOT EXISTS media(path TEXT PRIMARY KEY)")
        self.kind = ttk.Combobox(self, state="readonly", values=["All", "Images", "Videos"])
        self.kind.set("All")
        self.kind.bind("<<ComboboxSelected>>", lambda _: self.reload())
        self.kind.pack(anchor="w")
        right = tk.Frame(self, bg=BG)
        right.pack(side="right", fill="y", padx=(16, 0))
        self.files = listbox(self)
        self.files.pack(fill="both", expand=True, pady=8)
        self.files.bind("<<ListboxSelect>>", lambda _: self.draw())
        self.preview = tk.Canvas(right, width=384, height=216, bg="black", highlightthickness=0)
        self.preview.pack()
        self.info = label(right, "", fg=TEXT)
        self.info.pack(fill="x")
        for name, command in (("Add files", self.add), ("Remove from library", self.remove),
                              ("Show image on screen (Enter)", self.show),
                              ("Play video on screen", self.play),
                              ("Stop video", live.stop_video),
                              ("Black (B)", lambda: live.toggle("black")),
                              ("Close output", live.close_output)):
            button(right, name, command).pack(fill="x", pady=(8, 0))
        self.reload()

    def reload(self):
        wanted = {"Images": IMAGES, "Videos": VIDEOS}.get(self.kind.get(), IMAGES + VIDEOS)
        self.paths = [p for (p,) in self.con.execute("SELECT path FROM media ORDER BY path")
                      if p.lower().endswith(wanted)]
        self.files.delete(0, "end")
        for path in self.paths:
            missing = "" if os.path.exists(path) else " (missing)"
            self.files.insert("end", Path(path).name + missing)
        self.draw()

    def selected(self):
        current = self.files.curselection()
        return self.paths[current[0]] if current else ""

    def draw(self):
        path = self.selected()
        image = path.lower().endswith(IMAGES)
        render(self.preview, 384, 216, "", path if image else "", "" if image else "black")
        self.info["text"] = path and Path(path).name

    def add(self):
        patterns = " ".join(f"*{e} *{e.upper()}" for e in IMAGES + VIDEOS)
        paths = filedialog.askopenfilenames(filetypes=[("Images and videos", patterns)])
        with self.con:
            self.con.executemany("INSERT OR IGNORE INTO media(path) VALUES(?)",
                                 [(p,) for p in paths])
        self.reload()

    def remove(self):
        with self.con:  # the file itself is not touched
            self.con.execute("DELETE FROM media WHERE path=?", (self.selected(),))
        self.reload()

    def show(self):
        path = self.selected()
        if path.lower().endswith(IMAGES) and os.path.exists(path):
            self.live.send(("", path))

    def play(self):
        path = self.selected()
        if path.lower().endswith(VIDEOS) and os.path.exists(path):
            self.live.play_video(path)

    def key(self, event):
        if event.keysym == "Return":
            self.show()
        elif event.keysym.lower() == "b" and not event.state & 4:
            self.live.toggle("black")


def load_options(con):
    for key, value in con.execute("SELECT key, value FROM settings"):
        if key in OPTIONS:
            OPTIONS[key] = int(value) if key in ("scale", "shadow", "instant", "ui_size") else value


def export_data(db, path):
    songs = []
    for song_id, _ in db.search():
        title, category, lyrics, background = db.load(song_id)
        songs.append({"id": song_id, "title": title, "category": category,
                      "lyrics": lyrics, "background": background})
    shows = [{"name": name, "items": [{"kind": k, "ref": r, "title": t}
              for k, r, t in load_items(db.con, pid)]} for pid, name in names(db.con)]
    Path(path).write_text(json.dumps({"songs": songs, "presentations": shows},
                                     ensure_ascii=False, indent=1), encoding="utf-8")


def import_data(db, path):
    """Adds what is not there yet; never overwrites. Returns the number of new songs."""
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    songs = [(s["id"], str(s["title"]), str(s["category"]), str(s["lyrics"]),
              str(s["background"])) for s in data["songs"]]
    shows = [(str(p["name"]), [(i["kind"], i["ref"], i["title"]) for i in p["items"]])
             for p in data["presentations"]]
    known = {}
    for song_id, _ in db.search():
        title, _, lyrics, _ = db.load(song_id)
        known[title, lyrics] = song_id
    ids, added = {}, 0
    for old, title, category, lyrics, background in songs:
        if (title, lyrics) not in known:
            known[title, lyrics] = db.save(None, title, category, lyrics, background)
            added += 1
        ids[old] = known[title, lyrics]
    existing = {name for _, name in names(db.con)}
    for name, items in shows:
        if name not in existing:
            with db.con:
                pid = db.con.execute("INSERT INTO presentations(name) VALUES(?)",
                                     (name,)).lastrowid
            save_items(db.con, pid, [(k, ids.get(r), t) for k, r, t in items])
    return added


class SettingsPage(tk.Frame):
    def __init__(self, parent, db, songs):
        super().__init__(parent, bg=BG, padx=32, pady=24)
        self.db, self.songs = db, songs
        left, right = tk.Frame(self, bg=BG), tk.Frame(self, bg=BG)
        left.pack(side="left", anchor="n", padx=(0, 64))
        right.pack(side="left", anchor="n")

        self.heading(left, "Appearance")
        self.theme = self.choice(left, "Theme", ["light", "dark"], OPTIONS["theme"])
        self.ui_size = self.choice(left, "Interface size (%)", ["90", "100", "115", "130"],
                                   str(OPTIONS["ui_size"]))
        self.start_page = self.choice(left, "Page shown at start",
                                      ["Live", "Dashboard", "Songs", "Bible", "Presentations"],
                                      OPTIONS["start_page"])
        self.heading(left, "Live")
        self.instant = self.check(left, "Enter on a Bible reference projects it at once",
                                  OPTIONS["instant"])

        self.heading(right, "Projection")
        label(right, "Projected text size (%)").pack(fill="x")
        self.scale = tk.Scale(right, from_=60, to=160, orient="horizontal", length=320,
                              bg=BG, fg=TEXT, troughcolor=FIELD, highlightthickness=0)
        self.scale.set(OPTIONS["scale"])
        self.scale.pack(anchor="w")
        self.color = self.choice(right, "Text colour", ["white", "yellow", "cyan"],
                                 OPTIONS["color"])
        self.shadow = self.check(right, "Text shadow", OPTIONS["shadow"])
        label(right, "Default background (used when a slide has none)").pack(fill="x", pady=(8, 0))
        self.chosen = OPTIONS["background"]
        self.background = label(right, self.chosen or "None", fg=TEXT, wraplength=320)
        self.background.pack(fill="x")
        row = tk.Frame(right, bg=BG)
        row.pack(anchor="w")
        button(row, "Choose image", self.choose).pack(side="left")
        button(row, "Remove", lambda: self.set_background("")).pack(side="left", padx=8)

        button(left, "Save settings", self.save, primary=True).pack(anchor="w", pady=20)
        self.heading(right, "Backup")
        label(right, "Songs and presentations (not Bibles or image files)").pack(fill="x")
        row = tk.Frame(right, bg=BG)
        row.pack(anchor="w", pady=6)
        button(row, "Export JSON", self.export).pack(side="left")
        button(row, "Import JSON", self.restore).pack(side="left", padx=8)

    def heading(self, parent, text):
        label(parent, text, fg=TEXT, font=("TkDefaultFont", 11, "bold")).pack(
            fill="x", pady=(12, 6))

    def choice(self, parent, text, values, current):
        label(parent, text).pack(fill="x", pady=(8, 0))
        box = ttk.Combobox(parent, state="readonly", values=values, width=24)
        box.set(current)
        box.pack(anchor="w")
        return box

    def check(self, parent, text, value):
        variable = tk.IntVar(value=value)
        tk.Checkbutton(parent, text=text, variable=variable, bg=BG, fg=TEXT,
                       activebackground=BG, activeforeground=TEXT, selectcolor=FIELD,
                       highlightthickness=0).pack(anchor="w", pady=(8, 0))
        return variable

    def set_background(self, path):
        self.chosen = path
        self.background["text"] = path or "None"

    def choose(self):
        path = filedialog.askopenfilename(filetypes=[("PNG or GIF", "*.png *.gif *.PNG *.GIF")])
        if path:
            self.set_background(path)

    def save(self):
        before = OPTIONS["theme"], OPTIONS["ui_size"]
        OPTIONS.update(scale=int(self.scale.get()), color=self.color.get(),
                       background=self.chosen, shadow=self.shadow.get(),
                       instant=self.instant.get(), theme=self.theme.get(),
                       ui_size=int(self.ui_size.get()), start_page=self.start_page.get())
        with self.db.con:
            self.db.con.executemany("INSERT OR REPLACE INTO settings VALUES(?,?)",
                                    [(k, str(v)) for k, v in OPTIONS.items()])
        if before == (OPTIONS["theme"], OPTIONS["ui_size"]):
            messagebox.showinfo("Settings", "Saved. They apply from the next slide you show.")
        elif messagebox.askyesno("Settings", "Theme and size need a restart.\n"
                                 "Restart now? The projection will close."):
            self.winfo_toplevel().restart()

    def export(self):
        path = filedialog.asksaveasfilename(defaultextension=".json",
                                            initialfile="cwave_backup.json")
        if path:
            try:
                export_data(self.db, path)
                messagebox.showinfo("Export", "Backup saved.")
            except (OSError, sqlite3.Error) as error:
                messagebox.showerror("Export failed", str(error))

    def restore(self):
        path = filedialog.askopenfilename(filetypes=[("JSON", "*.json")])
        if path:
            try:
                added = import_data(self.db, path)
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
                messagebox.showerror("Import failed", f"Not a Cwave backup:\n{error!r}")
                return
            self.songs.refresh()
            messagebox.showinfo("Import", f"{added} new songs added.")