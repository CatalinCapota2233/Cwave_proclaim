"""Cwave Proclaim, Phase 3: Bible import, browsing, search and projection."""
import json
import sqlite3
import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

from main import BG, PANEL, LINE, TEXT, button, label, listbox, entry
from presentation import render


def import_bible(con, path):
    """JSON list of {"book", "chapter", "verse", "text"}, optional "translation"."""
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    rows = [(str(v["book"]), int(v["chapter"]), int(v["verse"]),
             str(v.get("translation") or Path(path).stem), str(v["text"])) for v in data]
    if not rows:
        raise ValueError("The file has no verses.")
    with con:  # importing a translation again replaces it
        con.executemany("DELETE FROM bible_references WHERE translation=?",
                        {(r[3],) for r in rows})
        con.executemany("INSERT INTO bible_references(book, chapter, verse, translation, text) "
                        "VALUES(?,?,?,?,?)", rows)
    return len(rows)


class BiblePage(tk.Frame):
    def __init__(self, parent, db, live):
        super().__init__(parent, bg=BG, padx=16, pady=16)
        self.con, self.live, self.verses = db.con, live, []
        self.query = tk.StringVar()
        self.columnconfigure(2, weight=1)
        self.rowconfigure(1, weight=1)

        top = tk.Frame(self, bg=PANEL, padx=12, pady=10,
                       highlightthickness=1, highlightbackground=LINE)
        top.grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, 12))
        button(top, "Import Bible (JSON)", self.load_file, primary=True).pack(side="left")
        self.translation = ttk.Combobox(top, state="readonly", width=20)
        self.translation.pack(side="left", padx=10)
        self.translation.bind("<<ComboboxSelected>>", lambda _: self.fill_books())
        label(top, "Search text").pack(side="left", padx=(10, 6))
        search = entry(top, self.query)
        search.pack(side="left", fill="x", expand=True, ipady=4)
        search.bind("<Return>", lambda _: self.search())

        self.books = listbox(self, width=20)
        self.chapters = listbox(self, width=5)
        self.list = listbox(self, selectmode="extended")
        for column, box in enumerate((self.books, self.chapters, self.list)):
            box.grid(row=1, column=column, sticky="nsew", padx=(0, 8))
        self.books.bind("<<ListboxSelect>>", lambda _: self.fill_chapters())
        self.chapters.bind("<<ListboxSelect>>", lambda _: self.fill_verses())
        self.list.bind("<<ListboxSelect>>", lambda _: self.draw())
        self.list.bind("<Double-Button-1>", lambda _: self.show_verses())

        right = tk.Frame(self, bg=PANEL, padx=12, pady=12,
                         highlightthickness=1, highlightbackground=LINE)
        right.grid(row=1, column=3, sticky="n")
        label(right, "SCRIPTURE PREVIEW", fg=TEXT,
              font=("TkDefaultFont", 9, "bold")).pack(fill="x", pady=(0, 8))
        self.preview = tk.Canvas(right, width=352, height=198, bg="black", highlightthickness=0)
        self.preview.pack()
        for name, command in (("Show on screen (Enter)", self.show_verses),
                              ("Black (B)", lambda: live.toggle("black")),
                              ("Clear (C)", lambda: live.toggle("clear")),
                              ("Close output", live.close_output)):
            button(right, name, command).pack(fill="x", pady=(8, 0))
        self.reload()

    def rows(self, sql, *values):
        return self.con.execute(sql, values).fetchall()

    def reload(self):
        names = [r[0] for r in self.rows(
            "SELECT DISTINCT translation FROM bible_references ORDER BY 1")]
        self.translation["values"] = names
        if names and self.translation.get() not in names:
            self.translation.set(names[0])
            self.fill_books()

    def load_file(self):
        path = filedialog.askopenfilename(filetypes=[("JSON", "*.json *.JSON")])
        if not path:
            return
        try:
            count = import_bible(self.con, path)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error) as error:
            messagebox.showerror("Import failed", f"This file could not be read:\n{error!r}")
            return
        self.reload()
        self.translation.set(self.rows(
            "SELECT translation FROM bible_references ORDER BY id DESC LIMIT 1")[0][0])
        self.fill_books()
        messagebox.showinfo("Bible imported", f"{count} verses imported.")

    def fill(self, box, values):
        box.delete(0, "end")
        if values:
            box.insert("end", *values)

    def fill_books(self):
        self.fill(self.books, [r[0] for r in self.rows(
            "SELECT book FROM bible_references WHERE translation=? GROUP BY book ORDER BY MIN(id)",
            self.translation.get())])
        self.fill(self.chapters, [])
        self.set_verses([])

    def fill_chapters(self):
        current = self.books.curselection()
        if current:
            self.book = self.books.get(current[0])
            self.fill(self.chapters, [r[0] for r in self.rows(
                "SELECT DISTINCT chapter FROM bible_references "
                "WHERE translation=? AND book=? ORDER BY chapter",
                self.translation.get(), self.book)])

    def fill_verses(self):
        current = self.chapters.curselection()
        if current:
            self.set_verses(self.rows(
                "SELECT book, chapter, verse, text FROM bible_references "
                "WHERE translation=? AND book=? AND chapter=? ORDER BY verse",
                self.translation.get(), self.book, int(self.chapters.get(current[0]))))

    def search(self):
        words = self.query.get().strip()
        if words:
            self.set_verses(self.rows(
                "SELECT book, chapter, verse, text FROM bible_references "
                "WHERE translation=? AND instr(fold(text), fold(?)) > 0 ORDER BY id LIMIT 200",
                self.translation.get(), words))

    def set_verses(self, verses):
        self.verses = verses
        self.fill(self.list, [f"{b} {c}:{v}  {t}" for b, c, v, t in verses])
        self.draw()

    def slide(self):
        chosen = [self.verses[i] for i in self.list.curselection()]
        if not chosen:
            return "", ""
        book, chapter, verse, _ = chosen[0]
        last = chosen[-1]
        reference = f"{book} {chapter}:{verse}"
        if len(chosen) > 1:
            same = last[:2] == (book, chapter)
            reference += f"-{last[2]}" if same else f" - {last[0]} {last[1]}:{last[2]}"
        text = " ".join(v[3] for v in chosen)
        return f"{text}\n\n{reference} ({self.translation.get()})", ""

    def draw(self):
        render(self.preview, 352, 198, *self.slide(), "")

    def show_verses(self):
        if self.list.curselection():
            self.live.send(self.slide())

    def key(self, event):
        if event.state & 4 or isinstance(event.widget, (tk.Entry, ttk.Entry)):
            return
        if event.keysym == "Return":
            self.show_verses()
        elif event.keysym.lower() in ("b", "c"):
            self.live.toggle("black" if event.keysym.lower() == "b" else "clear")
