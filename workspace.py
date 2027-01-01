"""Cwave Proclaim: three-column live workspace."""
import re
import sqlite3
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, font as tkfont

from main import (BG, PANEL, FIELD, LINE, TEXT, MUTED, ACCENT, button, label, listbox, entry,
                  fold, parse_slides,
                  ACCENT_TEXT, SELECT, CHORD_FG)
from presentation import render, names, load_items, save_items, CHORD, OPTIONS


META = ("Reference", "Author", "Composer", "Copyright")


def compact_reference(value):
    return re.sub(r"[^a-z0-9]", "", fold(value))


def parse_reference(value):
    match = re.fullmatch(r"\s*(.+?)\s*(\d+)\s*[.:]\s*(\d+)(?:\s*-\s*(\d+))?\s*",
                         value)
    if not match:
        return None
    book, chapter, verse, end_verse = match.groups()
    return compact_reference(book), int(chapter), int(verse), (
        int(end_verse) if end_verse else None)


class WorkspacePage(tk.Frame):
    def __init__(self, parent, db, live, songs):
        super().__init__(parent, bg=BG, padx=12, pady=12)
        self.db, self.live, self.songs = db, live, songs
        self.pid, self.items, self.rows, self.verses = None, [], [], []
        self.song_id, self.category, self.background, self.saved = None, "", "", ("", "")
        self.sections, self.checks, self.buttons, self.current = [], [], [], 0
        with self.db.con:
            self.db.con.execute(
                "CREATE TABLE IF NOT EXISTS song_info(song_id INTEGER PRIMARY KEY REFERENCES "
                "songs(id) ON DELETE CASCADE, reference TEXT, author TEXT, composer TEXT, copyright TEXT)")
        panes = tk.PanedWindow(self, bg=BG, sashwidth=8, bd=0, opaqueresize=True)
        panes.pack(fill="both", expand=True)
        left, center, right = (
            tk.Frame(panes, bg=PANEL, padx=14, pady=14,
                     highlightthickness=1, highlightbackground=LINE)
            for _ in range(3))
        panes.add(left, width=270, minsize=225, stretch="never")
        panes.add(center, minsize=340, stretch="always")
        panes.add(right, width=440, minsize=340, stretch="never")
        self.build_left(left)
        self.build_center(center)
        self.build_right(right)
        self.reload()

    def bar(self, parent, *actions):
        frame = tk.Frame(parent, bg=PANEL)
        frame.pack(fill="x", pady=4)
        for name, command in actions:
            button(frame, name, command).pack(side="left", padx=(0, 4))

    def build_left(self, box):
        label(box, "AGENDA (drag to reorder)").pack(fill="x")
        self.picker = ttk.Combobox(box, state="readonly", width=30)
        self.picker.pack(fill="x", pady=4)
        self.picker.bind("<<ComboboxSelected>>", lambda _: self.open_agenda(self.ids[self.picker.current()]))
        self.bar(box, ("New", self.new_agenda), ("Remove item", self.remove_item))
        self.agenda = listbox(box, height=7)
        self.agenda.pack(fill="x")
        self.hint = tk.Label(self.agenda, bg=FIELD, fg=MUTED, justify="center",
                             text="The agenda is empty.\nDouble-click a song or add\na Bible verse below.")
        self.agenda.bind("<<ListboxSelect>>", lambda _: self.open_item())
        self.agenda.bind("<B1-Motion>", self.drag)
        self.tabs = ttk.Notebook(box)
        self.tabs.pack(fill="both", expand=True, pady=(10, 0))
        song_tab, bible_tab = (tk.Frame(self.tabs, bg=PANEL, pady=6) for _ in range(2))
        self.tabs.add(song_tab, text="Songbook")
        self.tabs.add(bible_tab, text="Bible")

        self.query = tk.StringVar()
        label(song_tab, "Search words or song number").pack(fill="x")
        entry(song_tab, self.query).pack(fill="x", ipady=5)
        self.query.trace_add("write", lambda *_: self.fill_library())
        self.bar(song_tab, ("Add to agenda", self.add_song))
        self.library = listbox(song_tab, height=6)
        self.library.pack(fill="both", expand=True)
        self.library.bind("<<ListboxSelect>>", lambda _: self.pick_song())
        self.library.bind("<Double-Button-1>", lambda _: self.add_song())

        self.translation = ttk.Combobox(bible_tab, state="readonly")
        self.translation.pack(fill="x")
        self.book = ttk.Combobox(bible_tab, state="readonly")
        self.book.pack(fill="x", pady=4)
        self.translation.bind("<<ComboboxSelected>>", lambda _: self.fill_books())
        self.book.bind("<<ComboboxSelected>>", lambda _: self.fill_verses())
        self.verse_query = tk.StringVar()
        search = entry(bible_tab, self.verse_query)
        search.pack(fill="x", ipady=3)
        label(bible_tab, "Search words or reference (e.g. 2cor5.6)").pack(fill="x", pady=(3, 0))
        search.bind("<Return>", lambda _: self.search_verses())
        self.bar(bible_tab, ("Add verse to agenda", self.add_verse))
        self.verse_list = listbox(bible_tab, height=5)
        self.verse_list.pack(fill="both", expand=True)
        self.verse_list.bind("<<ListboxSelect>>", lambda _: self.pick_verse())

    def build_center(self, box):
        self.title, self.group = tk.StringVar(), tk.StringVar()
        self.meta = [tk.StringVar() for _ in META]
        self.heading = label(box, "New song", fg=TEXT, font=("TkDefaultFont", 14, "bold"))
        self.heading.pack(fill="x")
        row = tk.Frame(box, bg=PANEL)
        row.pack(fill="x", pady=8)
        group = entry(row, self.group)  # packed first so it is never squeezed out
        group.configure(width=12)
        group.pack(side="right", ipady=5)
        label(row, "Category").pack(side="right", padx=6)
        label(row, "Title").pack(side="left", padx=(0, 6))
        title = entry(row, self.title)
        title.configure(width=8)
        title.pack(side="left", fill="x", expand=True, ipady=5)
        self.size = 12
        self.bar(box, ("A+", lambda: self.zoom(1)), ("A−", lambda: self.zoom(-1)),
                 ("Undo", lambda: self.history("<<Undo>>")), ("Redo", lambda: self.history("<<Redo>>")))
        self.bar(box, ("Verse", lambda: self.insert_section("Verse")),
                 ("Chorus", lambda: self.insert_section("Chorus")),
                 ("Bridge", lambda: self.insert_section("Bridge")))
        bottom = tk.Frame(box, bg=PANEL)
        bottom.pack(side="bottom", fill="x")
        for i, name in enumerate(META):
            label(bottom, name).grid(row=i // 2, column=i % 2 * 2, sticky="w", padx=(0, 6))
            entry(bottom, self.meta[i]).grid(row=i // 2, column=i % 2 * 2 + 1, sticky="ew",
                                             padx=(0, 10), pady=2, ipady=2)
        bottom.columnconfigure((1, 3), weight=1)
        actions = tk.Frame(bottom, bg=PANEL)
        actions.grid(row=2, column=0, columnspan=4, sticky="w", pady=(8, 0))
        button(actions, "Save song", self.save, primary=True).pack(side="left")
        button(actions, "New song", self.new_song).pack(side="left", padx=6)
        self.editor = tk.Text(box, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat",
                              highlightthickness=1, highlightbackground=LINE,
                              highlightcolor=ACCENT, undo=True, wrap="word",
                              width=20, height=8, padx=14, pady=10, spacing1=2,
                              font=("TkDefaultFont", self.size))
        self.editor.pack(fill="both", expand=True, pady=(4, 10))
        self.editor.tag_configure("section", background=SELECT, foreground=ACCENT_TEXT)
        self.editor.tag_configure("chord", foreground=CHORD_FG)
        self.editor.bind("<KeyRelease>", lambda _: self.parse())

    def zoom(self, step):
        self.size = min(24, max(9, self.size + step))
        self.editor.configure(font=("TkDefaultFont", self.size))

    def history(self, event):
        self.editor.event_generate(event)
        self.parse()

    def insert_section(self, name):
        text = self.editor.get("1.0", "end-1c").rstrip()
        if name == "Verse":
            name = f"Verse {text.count('[Verse') + 1}"
        self.editor.insert("end", ("\n\n" if text else "") + f"[{name}]\n")
        self.editor.mark_set("insert", "end-1c")
        self.editor.see("end")
        self.editor.focus_set()
        self.parse()

    def highlight(self):
        for tag in ("section", "chord"):
            self.editor.tag_remove(tag, "1.0", "end")
        for number, line in enumerate(self.editor.get("1.0", "end-1c").split("\n"), 1):
            chords = list(CHORD.finditer(line))
            for match in chords:
                self.editor.tag_add("chord", f"{number}.{match.start()}", f"{number}.{match.end()}")
            if not chords and re.fullmatch(r"\s*\[[^\[\]]+\]\s*", line):
                self.editor.tag_add("section", f"{number}.0", f"{number}.end")

    def build_right(self, box):
        self.caption = label(box, "Sections", fg=TEXT, font=("TkDefaultFont", 12, "bold"))
        self.caption.pack(fill="x", pady=(0, 6))
        bottom = tk.Frame(box, bg=PANEL)
        bottom.pack(side="bottom", fill="x")
        self.preview = tk.Canvas(bottom, width=352, height=198, bg="black", highlightthickness=0)
        self.preview.pack(fill="x", pady=(10, 8))
        self.preview.bind("<Configure>", self.resize)
        row = tk.Frame(bottom, bg=PANEL)
        row.pack(fill="x")
        for name, color, command in (("GO LIVE", "#1f9d55", self.go_live),
                                     ("BLACK", "#b83232", lambda: self.live.toggle("black")),
                                     ("CLEAR", "#c9731d", lambda: self.live.toggle("clear")),
                                     ("CLOSE", FIELD, self.live.close_output)):
            item = button(row, name, command)
            item["bg"] = color
            item.pack(side="left", expand=True, fill="x", padx=2)
        self.scroller = tk.Canvas(box, bg=PANEL, highlightthickness=0, height=100)
        bar = ttk.Scrollbar(box, orient="vertical", command=self.scroller.yview)
        bar.pack(side="right", fill="y")
        self.scroller.pack(fill="both", expand=True)
        self.scroller.configure(yscrollcommand=bar.set)
        self.section_box = tk.Frame(self.scroller, bg=PANEL)
        window = self.scroller.create_window(0, 0, window=self.section_box, anchor="nw")
        self.scroller.bind("<Configure>", lambda e: self.scroller.itemconfigure(window, width=e.width))
        self.section_box.bind("<Configure>", lambda _: self.scroller.configure(
            scrollregion=self.scroller.bbox("all")))
        for event, step in (("<Button-4>", -1), ("<Button-5>", 1)):
            self.scroller.bind_all(event, lambda e, s=step: self.wheel(e, s))
        self.bind_all("<MouseWheel>", lambda e: self.wheel(e, -1 if e.delta > 0 else 1))

    def wheel(self, event, step):
        inside = str(event.widget).startswith(str(self.scroller))
        if inside and self.section_box.winfo_height() > self.scroller.winfo_height():
            self.scroller.yview_scroll(step * 3, "units")

    def resize(self, event):
        height = event.width * 9 // 16
        if abs(event.height - height) > 2:
            self.preview.configure(height=height)
        self.draw_monitor()

    def draw_monitor(self):
        """Operator preview: like the projection, plus chords above the lyrics."""
        text, background = self.slide()
        width = max(self.preview.winfo_width(), 352)
        height = width * 9 // 16
        render(self.preview, width, height, "", background, "")
        lines = text.split("\n") if text else []
        size = height // 11
        while size > 8:
            face = tkfont.Font(size=-size, weight="bold")
            widest = max((face.measure(CHORD.sub("", x)) for x in lines), default=0)
            if widest <= width * .94 and len(lines) * size * 1.9 <= height * .86:
                break
            size -= 1
        if lines:
            face, small = tkfont.Font(size=-size, weight="bold"), ("TkDefaultFont", -max(8, size * 2 // 3), "bold")
            y = height / 2 - len(lines) * size * .95 + size * 1.2
            for line in lines:
                plain = CHORD.sub("", line)
                x = (width - face.measure(plain)) / 2
                for match in CHORD.finditer(line):
                    offset = face.measure(CHORD.sub("", line[:match.start()]))
                    self.preview.create_text(x + offset, y - size * .85, text=match.group()[1:-1],
                                             fill="#fff2b0", font=small, anchor="w")
                for shift, color in ((2, "black"), (0, "white")):
                    self.preview.create_text(width / 2 + shift, y + shift, text=plain, fill=color, font=face)
                y += size * 1.9
        if self.title.get():
            self.preview.create_text(width / 2, height - 10, text=self.title.get(),
                                     fill="white", font=("TkDefaultFont", 8))

    # Data
    def reload(self):
        rows = names(self.db.con)
        self.ids = [r[0] for r in rows]
        self.picker["values"] = [r[1] for r in rows]
        if self.pid not in self.ids:
            self.pid = self.ids[0] if self.ids else None
        self.picker.set(rows[self.ids.index(self.pid)][1] if self.pid else "")
        self.open_agenda(self.pid)
        self.fill_library()
        found = [r[0] for r in self.db.con.execute(
            "SELECT DISTINCT translation FROM bible_references ORDER BY 1")]
        self.translation["values"] = found
        if found and self.translation.get() not in found:
            self.translation.set(found[0])
            self.fill_books()
        if self.song_id and not self.dirty():
            if self.song_id in [r[0] for r in self.db.search()]:
                self.load_song(self.song_id)
            else:
                self.set_editor(None, "", "", "", "")

    def open_agenda(self, pid, select=None):
        self.pid = pid
        self.items = load_items(self.db.con, pid) if pid else []
        self.agenda.delete(0, "end")
        for kind, _, title in self.items:
            icon = "♪" if kind == "song" else "✚"
            self.agenda.insert("end", f"{icon} {' '.join(title.split())[:45]}")
        if self.items:
            self.hint.place_forget()
        else:
            self.hint.place(relx=.5, rely=.5, anchor="center")
        if select is not None and self.items:
            self.agenda.selection_set(min(select, len(self.items) - 1))

    def new_agenda(self):
        name = (simpledialog.askstring("New agenda", "Name:", parent=self) or "").strip()
        if name:
            with self.db.con:
                self.pid = self.db.con.execute("INSERT INTO presentations(name) VALUES(?)",
                                               (name,)).lastrowid
            self.reload()

    def change(self, items, select):
        save_items(self.db.con, self.pid, items)
        self.open_agenda(self.pid, select)

    def add_item(self, item):
        if not self.pid:
            self.new_agenda()
        if self.pid:
            self.change(self.items + [item], len(self.items))

    def selected(self, box):
        current = box.curselection()
        return current[0] if current else None

    def remove_item(self):
        index = self.selected(self.agenda)
        if index is not None:
            self.change(self.items[:index] + self.items[index + 1:], index)

    def drag(self, event):
        old, new = self.selected(self.agenda), self.agenda.nearest(event.y)
        if old is not None and old != new:
            items = list(self.items)
            items.insert(new, items.pop(old))
            self.change(items, new)

    def open_item(self):
        index = self.selected(self.agenda)
        if index is None:
            return
        kind, ref, title = self.items[index]
        if kind == "song" and ref in [r[0] for r in self.db.search()]:
            if ref != self.song_id and self.confirm():
                self.load_song(ref)
        elif kind == "text":
            self.show_sections([("Text", title)], "")

    def fill_library(self):
        query = self.query.get().strip()
        rows = self.db.search("" if query.isdigit() else query)
        self.rows = sorted((r for r in rows if not query.isdigit() or str(r[0]).startswith(query)))
        self.library.delete(0, "end")
        for number, title in self.rows:
            self.library.insert("end", f"{number:>4}  {title}")

    def pick_song(self):
        index = self.selected(self.library)
        if index is not None and self.rows[index][0] != self.song_id and self.confirm():
            self.load_song(self.rows[index][0])

    def add_song(self):
        index = self.selected(self.library)
        if index is not None:
            self.add_item(("song", *self.rows[index]))

    def fill_books(self):
        self.book["values"] = [r[0] for r in self.db.con.execute(
            "SELECT book FROM bible_references WHERE translation=? GROUP BY book ORDER BY MIN(id)",
            (self.translation.get(),))]
        if self.book["values"]:
            self.book.current(0)
            self.fill_verses()

    def fill_verses(self, words=""):
        where, value = (("instr(fold(text), ?) > 0", fold(words)) if words
                        else ("book=?", self.book.get()))
        self.verses = self.db.con.execute(
            f"SELECT book, chapter, verse, text FROM bible_references WHERE translation=? "
            f"AND {where} ORDER BY id LIMIT 2500", (self.translation.get(), value)).fetchall()
        self.verse_list.delete(0, "end")
        for book, chapter, verse, text in self.verses:
            self.verse_list.insert("end", f"{book[:4]} {chapter}:{verse}  {text}")

    def search_verses(self):
        query = self.verse_query.get().strip()
        reference = parse_reference(query)
        if not reference:
            self.fill_verses(query)
            return
        book_key, chapter, verse, end_verse = reference
        available = [row[0] for row in self.db.con.execute(
            "SELECT book FROM bible_references WHERE translation=? "
            "GROUP BY book ORDER BY MIN(id)", (self.translation.get(),))]
        exact = [book for book in available if compact_reference(book) == book_key]
        matches = exact or [book for book in available
                            if compact_reference(book).startswith(book_key)]
        if not matches:
            messagebox.showwarning("Bible reference", f"Book not found: {query}")
            return
        if len(matches) > 1:
            messagebox.showwarning(
                "Bible reference", f"Book abbreviation is ambiguous: {query}\n"
                f"Use a longer abbreviation or the full book name.")
            return
        book = matches[0]
        if end_verse is None:
            sql = ("SELECT book, chapter, verse, text FROM bible_references "
                   "WHERE translation=? AND book=? AND chapter=? AND verse>=? "
                   "ORDER BY verse")
            values = (self.translation.get(), book, chapter, verse)
        else:
            sql = ("SELECT book, chapter, verse, text FROM bible_references "
                   "WHERE translation=? AND book=? AND chapter=? AND verse BETWEEN ? AND ? "
                   "ORDER BY verse")
            values = (self.translation.get(), book, chapter, verse, end_verse)
        self.verses = self.db.con.execute(sql, values).fetchall()
        if not self.verses or self.verses[0][2] != verse:
            messagebox.showwarning("Bible reference", f"Verse not found: {query}")
            return
        self.verse_list.delete(0, "end")
        for verse_book, verse_chapter, verse_number, text in self.verses:
            self.verse_list.insert(
                "end", f"{verse_book[:4]} {verse_chapter}:{verse_number}  {text}")
        self.verse_list.selection_clear(0, "end")
        self.verse_list.selection_set(0)
        self.verse_list.see(0)
        sections = [(f"{b} {c}:{v}", f"{text}\n\n{b} {c}:{v}")
                    for b, c, v, text in self.verses]
        self.show_sections(sections, "")
        if OPTIONS["instant"]:
            self.live.send(self.slide())
        self.verse_list.focus_set()

    def verse_text(self):
        index = self.selected(self.verse_list)
        if index is None:
            return ""
        book, chapter, verse, text = self.verses[index]
        return f"{text}\n\n{book} {chapter}:{verse}"

    def pick_verse(self):
        if self.verse_text():
            self.show_sections([("Verse", self.verse_text())], "")

    def add_verse(self):
        if self.verse_text():
            self.add_item(("text", None, self.verse_text()))

    # Editor
    def state(self):
        return (self.title.get().strip(), self.group.get().strip(),
                self.editor.get("1.0", "end-1c").strip(), *(v.get().strip() for v in self.meta))

    def dirty(self):
        return self.song_id is not None and self.state() != self.saved or (
            self.song_id is None and bool(self.state()[0] or self.state()[2]))

    def confirm(self):
        if not self.dirty():
            return True
        answer = messagebox.askyesnocancel("Unsaved changes", "Save changes to this song?")
        return False if answer is None else (self.save() if answer else True)

    def set_editor(self, song_id, title, category, text, background):
        self.song_id, self.background = song_id, background
        self.title.set(title)
        self.group.set(category)
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", text)
        self.editor.edit_reset()
        info = self.db.con.execute("SELECT reference, author, composer, copyright FROM song_info "
                                   "WHERE song_id=?", (song_id,)).fetchone()
        for variable, value in zip(self.meta, info or [""] * 4):
            variable.set(value)
        self.heading["text"] = f"{title}  (#{song_id})" if song_id else "New song"
        self.saved = self.state()
        self.parse()

    def load_song(self, song_id):
        self.set_editor(song_id, *self.db.load(song_id))

    def new_song(self):
        if self.confirm():
            self.set_editor(None, "", "", "", "")

    def save(self):
        title, category, text, *info = self.state()
        if not title:
            messagebox.showwarning("Title needed", "Give the song a title before saving.")
            return False
        try:
            self.song_id = self.db.save(self.song_id, title, category, text, self.background)
            with self.db.con:
                self.db.con.execute("INSERT OR REPLACE INTO song_info VALUES(?,?,?,?,?)",
                                    (self.song_id, *info))
        except sqlite3.Error as error:
            messagebox.showerror("Could not save", str(error))
            return False
        self.saved = self.state()
        self.heading["text"] = f"{title}  (#{self.song_id})"
        self.fill_library()
        self.songs.sync()
        return True

    # Sections and live
    def parse(self):
        self.highlight()
        self.show_sections(parse_slides(self.editor.get("1.0", "end-1c")), self.background)

    def show_sections(self, sections, background):
        same = [s[0] for s in sections] == [s[0] for s in self.sections]
        ticks = [v.get() for v in self.checks] if same else [True] * len(sections)
        self.sections, self.shown_background = sections, background
        if not same:
            self.current = 0
        for child in self.section_box.winfo_children():
            child.destroy()
        self.checks, self.buttons = [], []
        for i, (name, body) in enumerate(sections):
            value = tk.BooleanVar(value=ticks[i])
            row = tk.Frame(self.section_box, bg=PANEL)
            row.pack(fill="x", pady=2)
            tk.Checkbutton(row, variable=value, bg=PANEL, activebackground=PANEL,
                           selectcolor=FIELD, fg=TEXT, highlightthickness=0).pack(side="left")
            words = name.split()
            badge = (words[0][0].upper() + "".join(words[1:])) if words else str(i + 1)
            label(row, badge[:3], fg=ACCENT_TEXT, width=3,
                  font=("TkDefaultFont", 10, "bold")).pack(side="left")
            item = button(row, CHORD.sub("", body), lambda n=i: self.choose(n),
                          anchor="w", justify="left", wraplength=360)
            item.pack(side="left", fill="x", expand=True)
            self.checks.append(value)
            self.buttons.append(item)
        self.caption["text"] = self.title.get() or "Sections"
        self.refresh_preview()

    def slide(self):
        if not self.buttons:
            return "", ""
        self.current = min(self.current, len(self.buttons) - 1)
        return self.sections[self.current][1], self.shown_background

    def refresh_preview(self):
        for i, item in enumerate(self.buttons):
            active = i == self.current
            item.configure(bg=ACCENT if active else FIELD,
                           fg="#ffffff" if active else TEXT)
        self.draw_monitor()

    def choose(self, index):
        self.current = index
        self.refresh_preview()
        if self.live.output:
            self.live.send(self.slide())

    def go_live(self):
        self.live.send(self.slide())

    def key(self, event):
        if event.state & 4 or isinstance(event.widget, (tk.Entry, ttk.Entry, tk.Text)):
            return
        step = {"Right": 1, "Next": 1, "Left": -1, "Prior": -1}.get(event.keysym)
        if step:
            index = self.current + step
            while 0 <= index < len(self.buttons) and not self.checks[index].get():
                index += step
            if 0 <= index < len(self.buttons):
                self.choose(index)
        elif event.keysym == "Return":
            self.go_live()
        elif event.keysym.lower() in ("b", "c"):
            self.live.toggle("black" if event.keysym.lower() == "b" else "clear")