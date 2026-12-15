"""An in-memory stand-in for a gspread spreadsheet (tests only)."""
import re


class FakeWorksheet:
    def __init__(self, title):
        self.title = title
        self.cells = []          # list of rows (lists of strings)
        self.calls = []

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
        for i, vals in enumerate(values):
            while len(self.cells) <= row0 + i:
                self.cells.append([])
            row = self.cells[row0 + i]
            while len(row) < col0 + len(vals):
                row.append("")
            for j, v in enumerate(vals):
                row[col0 + j] = v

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
        self.tabs[title] = FakeWorksheet(title)
        self.tabs[title].id = len(self.tabs)
        return self.tabs[title]

    def batch_update(self, body):
        self.batch_updates = getattr(self, "batch_updates", []) + [body]
