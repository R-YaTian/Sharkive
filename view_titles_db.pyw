import sqlite3
import tkinter as tk
from itertools import groupby
from tkinter import font
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from title_storage import default_database, open_database


PAGE = 100
LANGUAGES = ("简体中文", "繁體中文", "English")
# Columns follow LANGUAGES in display order.
MESSAGES = {
    "app": ("游戏数据库", "遊戲資料庫", "Game database"),
    "open": ("打开数据库", "開啟資料庫", "Open database"),
    "query": ("名称 / Title ID / Build ID", "名稱 / Title ID / Build ID", "Name / Title ID / Build ID"),
    "search": ("搜索", "搜尋", "Search"),
    "versions": ("所选游戏的版本", "所選遊戲的版本", "Versions of selected game"),
    "title_id": ("Title ID", "Title ID", "Title ID"),
    "name": ("名称", "名稱", "Name"),
    "region": ("地区", "地區", "Region"),
    "version": ("版本", "版本", "Version"),
    "unclassified": ("未分类", "未分類", "Unclassified"),
    "date": ("补丁日期", "更新日期", "Patch date"),
    "short": ("短 Build ID", "短 Build ID", "Short Build ID"),
    "full": ("完整 Build ID", "完整 Build ID", "Full Build ID"),
    "prev": ("上一页", "上一頁", "Previous"),
    "next": ("下一页", "下一頁", "Next"),
    "files": ("所有文件", "所有檔案", "All files"),
    "error": ("无法打开游戏数据库", "無法開啟遊戲資料庫", "Unable to open game database"),
    "no_db": ("请打开游戏数据库", "請開啟遊戲資料庫", "Open a game database"),
    "empty": ("没有匹配的游戏", "沒有符合的遊戲", "No matching games"),
    "range": ("第 {start}–{end} 条", "第 {start}–{end} 筆", "Rows {start}–{end}"),
}
DETAILS = """
    SELECT v.version, v.release_date, b.buildid_short, b.buildid
    FROM title_versions v LEFT JOIN version_builds b USING (title_id, version)
    WHERE v.title_id = ? ORDER BY v.version DESC, b.buildid
"""


def table(parent, columns):
    frame = ttk.Frame(parent)
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(0, weight=1)
    tree = ttk.Treeview(frame, columns=[c for c, _ in columns], show="headings",
                        selectmode="browse")
    for col, width in columns:
        tree.heading(col, text=col)
        tree.column(col, width=width, minwidth=width)
    tree.grid(row=0, column=0, sticky="nsew")
    for axis, side in [("y", "vertical"), ("x", "horizontal")]:
        bar = ttk.Scrollbar(frame, orient=side, command=getattr(tree, axis + "view"))
        tree.configure(**{axis + "scrollcommand": bar.set})
        bar.grid(row=int(axis == "x"), column=int(axis == "y"),
                 sticky="ew" if axis == "x" else "ns")
    return tree


class Viewer:
    def __init__(self, root):
        self.root = root
        self.db = None
        self.offset = 0
        self.term = ""
        self.filename = ""
        root.geometry("1080x680")
        toolbar = ttk.Frame(root, padding=8)
        toolbar.pack(fill="x")
        self.open_button = ttk.Button(toolbar, command=self.choose)
        self.open_button.pack(side="left")
        self.query_label = ttk.Label(toolbar)
        self.query_label.pack(side="left", padx=8)
        self.entry = ttk.Entry(toolbar)
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda _: self.search())
        self.search_button = ttk.Button(toolbar, command=self.search)
        self.search_button.pack(side="left", padx=4)
        self.language = ttk.Combobox(toolbar, values=LANGUAGES, state="readonly", width=10)
        self.language.current(0)
        self.language.pack(side="left")
        self.language.bind("<<ComboboxSelected>>", lambda _: self.apply_language())
        panes = ttk.Panedwindow(root, orient="vertical")
        panes.pack(fill="both", expand=True, padx=8)
        top, bottom = ttk.Frame(panes), ttk.LabelFrame(panes)
        self.version_frame = bottom
        panes.add(top, weight=3)
        panes.add(bottom, weight=2)
        self.titles = table(top, [("title_id", 160), ("name", 350), ("region", 55)])
        self.details = table(bottom, [("version", 70), ("date", 100),
                                      ("short", 155), ("full", 530)])
        self.titles.bind("<<TreeviewSelect>>", lambda _: self.show_details())
        nav = ttk.Frame(root, padding=6)
        nav.pack(fill="x")
        self.prev = ttk.Button(nav, command=lambda: self.page(-1))
        self.next = ttk.Button(nav, command=lambda: self.page(1))
        self.prev.pack(side="left")
        self.next.pack(side="left")
        self.status = ttk.Label(nav)
        self.status.pack(side="left", padx=8)
        self.refresh()
        self.apply_language()
        root.protocol("WM_DELETE_WINDOW", self.close)

    def tr(self, key):
        return MESSAGES[key][self.language.current()]

    def apply_language(self):
        title = self.tr("app")
        self.root.title(f"{title} · {self.filename}" if self.filename else title)
        for widget, key in [(self.open_button, "open"), (self.query_label, "query"),
                            (self.search_button, "search"), (self.version_frame, "versions"),
                            (self.prev, "prev"), (self.next, "next")]:
            widget.configure(text=self.tr(key))
        for tree in (self.titles, self.details):
            for key in tree["columns"]:
                tree.heading(key, text=self.tr(key))
        if self.details.exists("-1"):
            self.details.set("-1", "version", self.tr("unclassified"))
        self.update_status()

    def choose(self):
        path = filedialog.askopenfilename(parent=self.root, title=self.tr("open"),
                                          filetypes=[("SQLite / XZ", "*.xz *.sqlite3 *.sqlite *.db"),
                                                     (self.tr("files"), "*")])
        if path:
            self.open(Path(path))

    def open(self, path):
        db = None
        try:
            db = open_database(path)
            db.execute("SELECT title_id,name,region FROM titles LIMIT 0")
            db.execute(DETAILS, ("",))
        except (OSError, sqlite3.Error) as error:
            if db:
                db.close()
            messagebox.showerror(self.tr("error"), str(error), parent=self.root)
            return
        if self.db:
            self.db.close()
        self.db = db
        self.filename = path.name
        self.apply_language()
        self.entry.delete(0, "end")
        self.search()

    def search(self):
        self.term = self.entry.get().strip()
        self.offset = 0
        self.refresh()

    def page(self, direction):
        self.offset += PAGE * direction
        self.refresh()

    def refresh(self):
        self.titles.delete(*self.titles.get_children())
        self.details.delete(*self.details.get_children())
        rows = []
        if self.db:
            sql = "SELECT title_id, name, region FROM titles"
            params = []
            if self.term:
                sql += """ WHERE instr(upper(title_id),upper(?)) OR instr(lower(name),lower(?))
                           OR title_id IN (SELECT title_id FROM version_builds
                                           WHERE buildid_short=? OR buildid=?)"""
                params = [self.term] * 4
            rows = self.db.execute(sql + " ORDER BY title_id LIMIT ? OFFSET ?",
                                   (*params, PAGE + 1, self.offset)).fetchall()
        for title, name, region in rows[:PAGE]:
            self.titles.insert("", "end", iid=title, values=(title, name or "", region))
        self.prev.configure(state="normal" if self.offset else "disabled")
        self.next.configure(state="normal" if len(rows) > PAGE else "disabled")
        if rows:
            self.titles.selection_set(rows[0][0])
        self.update_status()

    def update_status(self):
        count = len(self.titles.get_children())
        status = self.tr("empty" if self.db else "no_db")
        if count:
            status = self.tr("range").format(start=self.offset + 1, end=self.offset + count)
        self.status.configure(text=status)

    def show_details(self):
        self.details.delete(*self.details.get_children())
        selected = self.titles.selection()
        if selected:
            rows = self.db.execute(DETAILS, (selected[0],))
            widths = {"short": 155, "full": 530}
            cell_font = font.nametofont("TkDefaultFont")
            for (version, day), group in groupby(rows, key=lambda row: row[:2]):
                builds = list(group)
                short = ", ".join(row[2] for row in builds if row[2]) or "—"
                full = ", ".join(row[3] if row[3] and len(row[3]) == 64 else "—" for row in builds)
                label = self.tr("unclassified") if version == -1 else version
                self.details.insert("", "end", iid=str(version), values=(label, day or "—", short, full))
                for column, value in zip(widths, (short, full)):
                    widths[column] = max(widths[column], cell_font.measure(value) + 20)
            for column, width in widths.items():
                self.details.column(column, width=width, minwidth=width)

    def close(self):
        if self.db:
            self.db.close()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    viewer = Viewer(root)
    default = default_database(Path(__file__).resolve().parent / "db")
    if default.is_file():
        viewer.open(default)
    root.mainloop()
