"""Cwave Proclaim: service schedule."""
import tkinter as tk
from datetime import date, datetime
from tkinter import ttk, messagebox

from main import BG, PANEL, LINE, TEXT, button, label, listbox, entry
from presentation import names


class SchedulePage(tk.Frame):
    def __init__(self, parent, db, open_presentation):
        super().__init__(parent, bg=BG, padx=32, pady=24)
        self.con, self.open_presentation, self.rows = db.con, open_presentation, []
        with self.con:
            self.con.execute(
                "CREATE TABLE IF NOT EXISTS schedule(id INTEGER PRIMARY KEY, starts TEXT NOT NULL,"
                " presentation_id INTEGER NOT NULL REFERENCES presentations(id) ON DELETE CASCADE,"
                " note TEXT NOT NULL DEFAULT '')")
        form = tk.Frame(self, bg=PANEL, padx=14, pady=14,
                        highlightthickness=1, highlightbackground=LINE)
        form.pack(fill="x")
        self.day = tk.StringVar(value=date.today().isoformat())
        self.time, self.note = tk.StringVar(value="10:00"), tk.StringVar()
        for column, (title, variable) in enumerate(
                (("Date (YYYY-MM-DD)", self.day), ("Time", self.time), ("Note", self.note))):
            label(form, title).grid(row=0, column=column, sticky="w", padx=(0, 10))
            entry(form, variable).grid(row=1, column=column, sticky="ew", padx=(0, 10), ipady=4)
        label(form, "Presentation").grid(row=0, column=3, sticky="w")
        self.picker = ttk.Combobox(form, state="readonly")
        self.picker.grid(row=1, column=3, padx=(0, 10))
        button(form, "Add service", self.add, primary=True).grid(row=1, column=4)
        form.columnconfigure(2, weight=1)
        bar = tk.Frame(self, bg=BG)
        bar.pack(side="bottom", fill="x")
        button(bar, "Open presentation", self.open, primary=True).pack(side="left")
        button(bar, "Remove service", self.remove).pack(side="right")
        self.list = listbox(self, font=("TkDefaultFont", 12))
        self.list.pack(fill="both", expand=True, pady=14)
        self.list.bind("<Double-Button-1>", lambda _: self.open())

    def reload(self):
        self.shows = names(self.con)
        self.picker["values"] = [n for _, n in self.shows]
        if self.picker.current() < 0:
            self.picker.set("")
        self.rows = self.con.execute(
            "SELECT s.id, s.starts, p.id, p.name, s.note FROM schedule s "
            "JOIN presentations p ON p.id = s.presentation_id ORDER BY s.starts").fetchall()
        self.list.delete(0, "end")
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        for i, (_, starts, _, name, note) in enumerate(self.rows):
            self.list.insert("end", f"{starts}   {name}   {note}")
            if starts < now:
                self.list.itemconfigure(i, fg="#7b828f")  # past service

    def add(self):
        if self.picker.current() < 0:
            messagebox.showinfo("Schedule", "Choose a presentation (create one first).")
            return
        try:
            starts = datetime.strptime(f"{self.day.get().strip()} {self.time.get().strip()}",
                                       "%Y-%m-%d %H:%M")
        except ValueError:
            messagebox.showwarning("Schedule", "Use date 2027-01-10 and time 10:00.")
            return
        with self.con:
            self.con.execute(
                "INSERT INTO schedule(starts, presentation_id, note) VALUES(?,?,?)",
                (starts.strftime("%Y-%m-%d %H:%M"), self.shows[self.picker.current()][0],
                 self.note.get().strip()))
        self.reload()

    def selected(self):
        current = self.list.curselection()
        return self.rows[current[0]] if current else None

    def open(self):
        if self.selected():
            self.open_presentation(self.selected()[2])

    def remove(self):
        row = self.selected()
        if row and messagebox.askyesno("Schedule", f"Remove the service on {row[1]}?"):
            with self.con:
                self.con.execute("DELETE FROM schedule WHERE id=?", (row[0],))
            self.reload()