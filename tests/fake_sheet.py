"""An in-memory stand-in for a gspread spreadsheet (tests only)."""
import re


class FakeWorksheet:
    def __init__(self, title, cols=26):
        self.title = title
        self.cells = []          # list of rows (lists of strings)
        self.calls = []
        self.col_count = cols    # like Google, writes past the last column fail

    def get_all_values(self):
        width = max((len(r) for r in self.cells), default=0)
        return [r + [""] * (width - len(r)) for r in self.cells]

    def update(self, range_name, values, value_input_option=None):
        self.calls.append(("update", range_name))
        m = re.match(r"([A-Z]+)(\d+)$", range_name)
        col = 0
        for ch in m.group(1):
            col = col * 26 + ord(ch) - 64
        row0, col0 = int(m.group(2)) - 1, col - 1
        if col0 + max((len(v) for v in values), default=0) > self.col_count:
            raise ValueError(f"{range_name} exceeds grid limits")
        for i, vals in enumerate(values):
            while len(self.cells) <= row0 + i:
                self.cells.append([])
            row = self.cells[row0 + i]
            while len(row) < col0 + len(vals):
                row.append("")
            for j, v in enumerate(vals):
                row[col0 + j] = v

    def batch_update(self, data, raw=True):
        self.calls.append(("batch_update", len(data)))
        for item in data:
            self.update(item["range"], item["values"])

    def add_cols(self, cols):
        self.col_count += cols

    def update_title(self, title):
        if title in self.book.tabs:
            raise ValueError(f"a tab called {title} already exists")
        self.book.tabs[title] = self.book.tabs.pop(self.title)
        self.title = title

    def append_rows(self, rows, value_input_option=None):
        self.calls.append(("append", len(rows)))
        self.cells.extend([list(r) for r in rows])

    def clear(self):
        self.cells = []

    def resize(self, rows=None, cols=None):
        self.calls.append(("resize", rows))
        if rows is not None:
            self.cells = self.cells[:rows]


class FakeSpreadsheet:
    def __init__(self):
        self.tabs = {}

    def worksheet(self, title):
        if title not in self.tabs:
            raise LookupError(title)
        return self.tabs[title]

    def add_worksheet(self, title, rows, cols):
        self.tabs[title] = FakeWorksheet(title, cols)
        self.tabs[title].id = len(self.tabs)
        self.tabs[title].book = self
        return self.tabs[title]

    def worksheets(self):
        return list(self.tabs.values())

    def batch_update(self, body):
        self.batch_updates = getattr(self, "batch_updates", []) + [body]
