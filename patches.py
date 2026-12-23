"""The Patch column (Jay, 17 Dec 2026): "I keep Solana, Hugo gets non-Solana Rust."

Every company on the Sheet's Targets and Clients tabs has a Patch:

  Jay    Jay's company. Every role there comes to Jay's feed, and the BD
         watcher watches it.
  Hugo   Not a Solana company. Its Rust roles go to Hugo's feed. A role
         that mentions Solana, SVM or Anchor still goes to Jay.
  check  Not sure yet. The Patch evidence column says why. Jay decides.

The code only fills blank cells. Patch evidence records what it wrote, for
example "auto Jay: on jobs.solana.com". When the Patch cell no longer
matches that, Jay typed it, and the code never changes it again (its
evidence becomes "set by Jay"). Clearing a cell lets the code fill it again.

The Plan tab: Jay pastes a list (Company, Also known as, Website, Patch)
into a tab named Plan once. The next run sets the Patch on each company's
existing Clients and Targets rows (exact name, or one of its other names),
adds the rest to the Targets tab, and renames the tab "Plan (used)" so the
same list is never added twice. A Patch Jay typed by hand still wins.

Nothing here prints company names: the repo and its logs are public.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone

from company_names import exact_company_key, normalise_company

JAY, HUGO, CHECK = "Jay", "Hugo", "check"
VALUES = [JAY, HUGO, CHECK]
COLUMN, EVIDENCE = "Patch", "Patch evidence"
SET_BY_JAY = "set by Jay"
AUTO, PLAN = "auto", "plan"
PLAN_TABS = {"plan"}
PLAN_USED_TAB = "Plan (used)"
SOURCE_PLAN = "January plan"
PLAN_REASON = "on your January plan"
SAME_AS_TARGETS = "same as its Targets row"
RECHECK_DAYS = 7          # an automatic "check" is looked at again after a week
FLUSH_EVERY = 20          # Targets rows written per request while filling

_CODE_RE = re.compile(r"^(auto|plan) (jay|hugo|check)\b", re.IGNORECASE)
_DATE_RE = re.compile(r"\(checked (\d{4}-\d{2}-\d{2})\)\s*$")


def normal(value: str) -> str:
    """"Jay", "Hugo" or "check" for any spelling of those, else ""."""
    return {"jay": JAY, "hugo": HUGO, "check": CHECK}.get((value or "").strip().lower(), "")


def evidence(kind: str, value: str, reason: str, today: str = "") -> str:
    """What the code writes in Patch evidence, e.g. "auto Jay: on jobs.solana.com"."""
    text = f"{kind} {value}: {reason}"
    return f"{text} (checked {today})" if today and value == CHECK else text


def by_hand(rec: dict) -> bool:
    """True when Jay typed the Patch cell himself."""
    cell = (rec.get(COLUMN) or "").strip()
    if not cell:
        return False
    m = _CODE_RE.match((rec.get(EVIDENCE) or "").strip())
    return not (m and normal(m.group(2)) == normal(cell))


def due_again(rec: dict, today: str) -> bool:
    """An automatic "check" (not the plan's, not Jay's) is looked at again
    once a week, so a company that starts posting gets sorted."""
    if by_hand(rec) or normal(rec.get(COLUMN, "")) != CHECK:
        return False
    ev = (rec.get(EVIDENCE) or "").strip()
    if not ev.lower().startswith(f"{AUTO} "):
        return False
    m = _DATE_RE.search(ev)
    if not m:
        return True
    try:
        return (date.fromisoformat(today) - date.fromisoformat(m.group(1))).days >= RECHECK_DAYS
    except ValueError:
        return True


# ---------------------------------------------------------------------------
# Looking a company up
# ---------------------------------------------------------------------------

class Lookup:
    """Each company's Patch, from both tabs. A value Jay typed wins over
    everything, then the Targets tab, then the Clients tab. Exact name
    first (so "Nova" and "Nova Labs" stay apart). The looser name (which
    drops words like Labs and Protocol) is only the fallback, and only when
    every row with that looser name agrees."""

    def __init__(self, targets: list[dict], clients: list[dict]):
        self.exact: dict[str, tuple[int, str]] = {}
        loose: dict[str, dict[int, set[str]]] = {}
        for tab_rank, recs in ((1, targets), (2, clients)):
            for rec in recs:
                name, cell = (rec.get("Company") or "").strip(), (rec.get(COLUMN) or "").strip()
                if not name or not cell:
                    continue
                value = normal(cell) or CHECK
                rank = 0 if by_hand(rec) else tab_rank
                ek = exact_company_key(name)
                if ek and (ek not in self.exact or rank < self.exact[ek][0]):
                    self.exact[ek] = (rank, value)
                lk = normalise_company(name)
                if lk:
                    loose.setdefault(lk, {}).setdefault(rank, set()).add(value)
        self.loose: dict[str, str] = {}
        for lk, by_rank in loose.items():
            best = by_rank[min(by_rank)]
            if len(best) == 1:
                self.loose[lk] = next(iter(best))

    def get(self, company: str) -> str:
        ek = exact_company_key(company or "")
        if ek in self.exact:
            return self.exact[ek][1]
        return self.loose.get(normalise_company(company or ""), "")

    def __len__(self) -> int:
        return len(self.exact)


def lookup_from_sheet(sheet) -> Lookup:
    return Lookup(sheet.targets().records(), sheet.clients().records())


# ---------------------------------------------------------------------------
# Writing (one request for many cells: Google allows 60 writes a minute)
# ---------------------------------------------------------------------------

def write_cells(tab, changes: list[tuple[int, dict]], chunk: int = 500) -> int:
    """changes: (sheet row, {column: value}). Returns the number of rows written."""
    if not changes:
        return 0
    from sheet import _a1
    tab.records()                          # makes sure the columns exist
    header = tab._header
    data = [{"range": _a1(row, header.index(col) + 1), "values": [[str(value)]]}
            for row, cols in changes for col, value in cols.items() if col in header]
    for i in range(0, len(data), chunk):
        tab.ws.batch_update(data[i:i + chunk], raw=True)
    return len(changes)


def mark_hand_edits(tab, recs: list[dict]) -> int:
    """Rows where Jay typed the Patch get "set by Jay" as their evidence."""
    changes = [(r["_row"], {EVIDENCE: SET_BY_JAY}) for r in recs
               if by_hand(r) and (r.get(EVIDENCE) or "").strip() != SET_BY_JAY]
    return write_cells(tab, changes) if changes else 0


# ---------------------------------------------------------------------------
# The Plan tab
# ---------------------------------------------------------------------------

def _names(company: str, aka: str) -> list[str]:
    out = [company.strip()]
    out += [n.strip() for n in re.split(r"[,/;]", aka or "") if n.strip()]
    return [n for n in out if exact_company_key(n)]


def import_plan(sheet, today: str = "") -> dict | None:
    """Jay's January plan, pasted into a tab named Plan. Returns counts, or
    None when there is no Plan tab. Runs once: the tab is then renamed."""
    source = next((ws for ws in sheet.book.worksheets() if ws.title.strip().lower() in PLAN_TABS), None)
    if source is None:
        return None
    values = source.get_all_values()
    head = [h.strip().lower() for h in (values[0] if values else [])]
    if "company" not in head:
        return {"Plan tab has no Company column, so it was left alone": 1}
    col = {k: (head.index(k) if k in head else None) for k in ("company", "also known as", "website", "patch")}

    def cell(row, key):
        i = col[key]
        return row[i].strip() if i is not None and i < len(row) else ""

    clients, targets = sheet.clients(), sheet.targets()
    client_recs, target_recs = clients.records(), targets.records()
    client_changes: dict[int, dict] = {}
    target_changes: dict[int, dict] = {}
    new: list[dict] = []
    counts = {"plan companies": 0, "set on the Clients tab": 0, "set on the Targets tab": 0,
              "added to the Targets tab": 0, "kept because you set them by hand": 0}
    for row in values[1:]:
        company = cell(row, "company")
        names = _names(company, cell(row, "also known as"))
        if not names:
            continue
        counts["plan companies"] += 1
        value = normal(cell(row, "patch")) or CHECK
        keys = {exact_company_key(n) for n in names}
        note = evidence(PLAN, value, PLAN_REASON)
        found = False
        for recs, changes, label in ((client_recs, client_changes, "set on the Clients tab"),
                                     (target_recs, target_changes, "set on the Targets tab")):
            for rec in recs:
                if exact_company_key(rec.get("Company", "")) not in keys:
                    continue
                found = True
                if by_hand(rec):
                    counts["kept because you set them by hand"] += 1
                    continue
                change = {COLUMN: value, EVIDENCE: note}
                website = cell(row, "website")
                if (recs is target_recs and website and not (rec.get("Website") or "").strip()
                        and (rec.get("Confidence") or "").strip().lower() != "confirmed by jay"):
                    change["Website"] = website if website.startswith("http") else f"https://{website}"
                changes.setdefault(rec["_row"], {}).update(change)
                counts[label] += 1
        if not found and not any(exact_company_key(n["Company"]) in keys for n in new):
            website = cell(row, "website")
            new.append({"Company": company, "Source": SOURCE_PLAN,
                        "Website": (website if not website or website.startswith("http") else f"https://{website}"),
                        COLUMN: value, EVIDENCE: note})
    if client_changes:
        write_cells(clients, list(client_changes.items()))
    if target_changes:
        write_cells(targets, list(target_changes.items()))
    targets.append(new)
    counts["added to the Targets tab"] = len(new)
    try:
        source.update_title(PLAN_USED_TAB)
    except Exception:  # noqa: BLE001  (a tab with that name already exists)
        source.update_title(f"{PLAN_USED_TAB} {datetime.now(timezone.utc):%Y-%m-%d %H%M}")
    return counts


# ---------------------------------------------------------------------------
# Filling blank cells
# ---------------------------------------------------------------------------

def fill(sheet, decide_target, decide_client, today: str, limit: int = 250) -> dict:
    """Fill the blank Patch cells (and automatic "check" cells due again).

    decide_target(rec) and decide_client(rec, targets_lookup) return
    (value, reason), or ("", "") to leave the cell for the next run.
    Targets first, so the Clients tab can copy their values. Returns counts."""
    counts: dict[str, int] = {}
    targets = sheet.targets()
    recs = targets.records()
    counts["Targets rows you set by hand, noted"] = mark_hand_edits(targets, recs)
    changes, looked = [], 0
    for rec in recs:
        if not (rec.get("Company") or "").strip():
            continue
        if (rec.get(COLUMN) or "").strip() and not due_again(rec, today):
            continue
        if looked >= limit:
            counts["Targets rows left for the next run"] = counts.get("Targets rows left for the next run", 0) + 1
            continue
        looked += 1
        value, reason = decide_target(rec)
        if not value:
            continue
        note = evidence(AUTO, value, reason, today)
        if normal(rec.get(COLUMN, "")) == value and (rec.get(EVIDENCE) or "").split(" (checked")[0] == note.split(" (checked")[0]:
            changes.append((rec["_row"], {EVIDENCE: note}))      # same answer, new date
            counts["Targets rows still check"] = counts.get("Targets rows still check", 0) + 1
        else:
            changes.append((rec["_row"], {COLUMN: value, EVIDENCE: note}))
            counts[f"Targets rows set to {value}"] = counts.get(f"Targets rows set to {value}", 0) + 1
        rec.update({COLUMN: value, EVIDENCE: note})
        if len(changes) >= FLUSH_EVERY:      # saved as it goes, in case the run is cut short
            write_cells(targets, changes)
            changes = []
    write_cells(targets, changes)

    from_targets = Lookup(recs, [])
    clients = sheet.clients()
    crecs = clients.records()
    counts["Clients rows you set by hand, noted"] = mark_hand_edits(clients, crecs)
    changes = []
    for rec in crecs:
        if not (rec.get("Company") or "").strip() or by_hand(rec):
            continue
        cell = (rec.get(COLUMN) or "").strip()
        copied = (rec.get(EVIDENCE) or "").startswith(f"{AUTO} ") and SAME_AS_TARGETS in (rec.get(EVIDENCE) or "")
        if cell and not copied and not due_again(rec, today):
            continue
        value, reason = decide_client(rec, from_targets)
        if not value:
            continue
        note = evidence(AUTO, value, reason, today)
        if normal(cell) == value and (rec.get(EVIDENCE) or "").split(" (checked")[0] == note.split(" (checked")[0]:
            if value != CHECK:
                continue                                         # nothing changed
            changes.append((rec["_row"], {EVIDENCE: note}))
            continue
        changes.append((rec["_row"], {COLUMN: value, EVIDENCE: note}))
        counts[f"Clients rows set to {value}"] = counts.get(f"Clients rows set to {value}", 0) + 1
    write_cells(clients, changes)
    return {k: v for k, v in counts.items() if v}
