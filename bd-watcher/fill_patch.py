"""Fill the Patch column on the Sheet's Targets and Clients tabs.

Jay, 17 Dec 2026: "I keep Solana, Hugo gets non-Solana Rust." Each company
gets a Patch of Jay, Hugo or check (see patches.py for how the column
works). Only blank cells are filled, plus automatic "check" cells once a
week. A Patch Jay typed himself is never changed.

Targets rows, strongest sign first:
  1. On jobs.solana.com (same website, or the same exact name when the
     websites don't disagree): Jay.
  2. Its most recent ads (up to 10): at least 2 mention Solana, SVM or
     Anchor, and they are at least a third of them: Jay.
  3. A weaker sign: one such ad, or 2+ but under a third, or its website
     mentions Solana, or a repo on its GitHub does: check, for Jay to decide.
  4. Ads read and no sign at all: Hugo.
  5. Nothing could be read: check.

Clients rows (about 1,500, with no website): the same value as the
company's Targets row (exact name). Otherwise Jay if it has exactly the
same name on jobs.solana.com, check if a similar name is there, else Hugo.

Writes to the Sheet even on a test run, like the finder. Prints counts
only: the repo and its logs are public.
"""
from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import web3_job_scraper as w  # noqa: E402
import discovery as d  # noqa: E402
import readers as r  # noqa: E402
import patches as p  # noqa: E402
from company_names import exact_company_key, normalise_company  # noqa: E402
from core import load_config  # noqa: E402

AD_SAMPLE = 10              # the most recent ads read per company
MIN_JAY_ADS = 2             # at least this many Solana ads ...
JAY_SHARE = 1 / 3           # ... and at least this share of the ads read
PER_RUN = int(os.environ.get("PATCH_PER_RUN", "250"))
READ_BUDGET = 3000          # ads read in one run (the feed's budget is 1,500)
GITHUB_TIMEOUT = 20
_GITHUB_ORG_RE = re.compile(r"github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})(?=[/\"'?#\s]|$)", re.IGNORECASE)
_GITHUB_NOT_ORGS = {"solana-labs", "solana-foundation", "solana-developers",
                    "sponsors", "orgs", "features", "about", "login", "topics", "marketplace", "apps"}
_SOLANA_REPO_RE = re.compile(r"solana|\bsvm\b|anchor[-_ ]lang|\bspl[-_ ]token|sealevel", re.IGNORECASE)


# ---------------------------------------------------------------------------
# jobs.solana.com
# ---------------------------------------------------------------------------

class SolanaBoard:
    """The companies listed on jobs.solana.com, open roles or not."""

    def __init__(self, companies: list):
        self.companies = companies
        self.exact = {exact_company_key(c.name) for c in companies} - {""}
        self.loose = {normalise_company(c.name) for c in companies} - {""}

    def match(self, company: str, website: str) -> str:
        """Why the company counts as on jobs.solana.com, or ""."""
        site, key = d._site(website), exact_company_key(company)
        for c in self.companies:
            theirs = d._site(c.domain)
            if site and theirs and d._same_site(site, theirs):
                return "on jobs.solana.com (same website)"
        for c in self.companies:
            theirs = d._site(c.domain)
            if key and exact_company_key(c.name) == key and not (site and theirs):
                return "on jobs.solana.com (same name)"
        return ""


def solana_board() -> SolanaBoard | None:
    boards = [b for b in w.GETRO_BOARDS if b[1] == "SolanaJobs"]
    index, failed = d.board_index(boards)
    companies = [c for c in index if c.board == d.SOLANA_BOARD]
    return SolanaBoard(companies) if companies and not failed else None


# ---------------------------------------------------------------------------
# Signs from the company's own ads, website and GitHub
# ---------------------------------------------------------------------------

def _ad_item(company: str, job: dict) -> dict:
    """The same shape the watcher's Solana check reads."""
    item = {"title": job["title"], "company": company, "url": job["url"], "source": w.WATCHER_SOURCE}
    if job.get("board_copy"):
        item["url"], item["apply_url"] = job["board_copy"], job["url"]
    return item


def ad_signs(rec: dict) -> tuple[int, int, str]:
    """(ads mentioning Solana, SVM or Anchor, ads read, why none were read)."""
    how = (rec.get("How read") or "").strip()
    if not (rec.get("Careers URL") or "").strip():
        return 0, 0, "no careers page yet"
    if how in d.CLAUDE_READS:
        return 0, 0, "its careers page waits for the Claude step, so its ads can't be read one by one yet"
    res = r.read_row(rec)
    if res.status != r.READ:
        return 0, 0, f"its careers page could not be read ({res.status})"
    if not res.jobs:
        return 0, 0, "no open roles to read"
    jobs = sorted(res.jobs, key=lambda j: j.get("posted_at") or "", reverse=True)[:AD_SAMPLE]
    hits = read = 0
    for job in jobs:
        if w.jay_solana_hits(job["title"]):
            hits, read = hits + 1, read + 1
            continue
        with r.quiet():
            text, _ = w._resolve_full_description(_ad_item(rec["Company"].strip(), job))
        if text:
            read += 1
            hits += bool(w.jay_solana_hits(text))
    return hits, read, ("" if read else "none of its ads could be read")


def github_org(page_html: str, company: str) -> str:
    """The company's own GitHub account, linked from its website."""
    words = d._name_tokens(company)
    for org in _GITHUB_ORG_RE.findall(page_html or ""):
        if org.lower() in _GITHUB_NOT_ORGS:
            continue
        if words and words[0] in org.lower():
            return org
    return ""


def github_solana_repo(org: str) -> str:
    """The name of one repo on the account that mentions Solana, or ""."""
    token = os.environ.get("GITHUB_TOKEN", "")
    headers = {"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {token}"} if token else {})}
    for kind in ("orgs", "users"):
        try:
            resp = requests.get(f"https://api.github.com/{kind}/{org}/repos",
                                params={"per_page": 100, "sort": "pushed"}, headers=headers, timeout=GITHUB_TIMEOUT)
        except requests.RequestException:
            return ""
        if resp.status_code != 200:
            continue
        try:
            repos = resp.json()
        except ValueError:
            return ""
        for repo in repos if isinstance(repos, list) else []:
            text = " ".join([str(repo.get("name") or ""), str(repo.get("description") or ""),
                             " ".join(repo.get("topics") or [])])
            if _SOLANA_REPO_RE.search(text):
                return str(repo.get("name") or "")
        return ""
    return ""


def weak_signs(rec: dict) -> list[str]:
    """Signs short of ads: its website or its GitHub mentions Solana."""
    site = (rec.get("Website") or "").strip()
    if not site:
        return []
    page = d.fetch(site if site.startswith("http") else f"https://{site}")
    if page is None or page.status >= 400 or page.blocked:
        return []
    signs = []
    if w.jay_solana_hits(r.page_text(page.text)):
        signs.append("its website mentions Solana")
    org = github_org(page.text, rec.get("Company", ""))
    repo = github_solana_repo(org) if org else ""
    if repo:
        signs.append(f"its GitHub has a Solana repo ({repo})")
    return signs


# ---------------------------------------------------------------------------
# Deciding
# ---------------------------------------------------------------------------

def decide_target(rec: dict, board: SolanaBoard) -> tuple[str, str]:
    company = (rec.get("Company") or "").strip()
    if d.domain(rec.get("Careers URL") or "") == d.SOLANA_BOARD:
        return p.JAY, "watched on jobs.solana.com"
    on_board = board.match(company, rec.get("Website") or "")
    if on_board:
        return p.JAY, on_board
    hits, read, why = ad_signs(rec)
    ads = f"{hits} of its {read} most recent ads mention Solana, SVM or Anchor"
    if hits >= MIN_JAY_ADS and hits >= read * JAY_SHARE:
        return p.JAY, ads
    if hits:
        return p.CHECK, ads + (", under a third" if hits >= MIN_JAY_ADS else "")
    signs = weak_signs(rec)
    if read:
        if signs:
            return p.CHECK, f"none of its {read} most recent ads mention Solana, but " + " and ".join(signs)
        return p.HUGO, f"none of its {read} most recent ads mention Solana, SVM or Anchor"
    if signs:
        return p.CHECK, " and ".join(signs) + f" ({why})"
    return p.CHECK, f"no sign either way ({why})"


def decide_client(rec: dict, from_targets: p.Lookup, board: SolanaBoard) -> tuple[str, str]:
    name = (rec.get("Company") or "").strip()
    ek = exact_company_key(name)
    if ek in from_targets.exact:
        return from_targets.exact[ek][1], p.SAME_AS_TARGETS
    if ek in board.exact:
        return p.JAY, "on jobs.solana.com (same name)"
    if normalise_company(name) in board.loose:
        return p.CHECK, "a company with a similar name is on jobs.solana.com"
    return p.HUGO, "no Solana sign found (not on jobs.solana.com, and not on the Targets tab)"


def main() -> int:
    from sheet import open_sheet
    sheet = open_sheet()
    if sheet is None:
        print("GOOGLE_SERVICE_ACCOUNT_JSON or SHEET_ID not set, Patch not filled")
        return 0
    config = load_config()
    d.HOST_DELAY = float(config.get("request_delay_seconds", d.HOST_DELAY))
    d.TIMEOUT = float(config.get("request_timeout_seconds", d.TIMEOUT))
    w.JAY_MAX_DESCRIPTION_FETCHES = READ_BUDGET
    board = solana_board()
    if board is None:
        # Without the board every company would look like Hugo's.
        print("Patch: jobs.solana.com could not be read, nothing filled this run")
        return 0
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    counts = p.fill(sheet, lambda rec: decide_target(rec, board),
                    lambda rec, lk: decide_client(rec, lk, board), today, limit=PER_RUN)
    print(f"Patch: {len(board.companies)} companies on jobs.solana.com, "
          + (", ".join(f"{v} {k}" for k, v in counts.items()) or "nothing to fill"))
    if os.environ.get("BD_WATCHER_DRY_RUN") == "1":
        messages = review_messages(sheet)
        sheet.write_test_run(messages, fresh=False)
        print(f"Patch review: {len(messages)} message(s) written to the Test run tab")
    return 0


REVIEW_LINES = 40     # companies per Test run row


def review_messages(sheet) -> list[str]:
    """A test run's list for Jay to review: every company marked Jay or
    check, with why. Written to the Test run tab only, never the log."""
    lines = []
    for tab, recs in (("Targets", sheet.targets().records()), ("Clients", sheet.clients().records())):
        for rec in recs:
            name = (rec.get("Company") or "").strip()
            value = p.normal(rec.get(p.COLUMN, ""))
            if name and value in (p.JAY, p.CHECK):
                why = (rec.get(p.EVIDENCE) or "").strip() or "no evidence written"
                lines.append((value != p.CHECK, tab, name.lower(), f"{name} ({tab}): {value}, {why}"))
    lines.sort()
    jay = sum(1 for keep, *_ in lines if keep)
    head = (f"Patch review (test run): {jay} rows marked Jay and {len(lines) - jay} marked check, "
            "check rows first. Change any Patch cell you disagree with. A value you type always wins.")
    text = [line for *_, line in lines]
    chunks = [text[i:i + REVIEW_LINES] for i in range(0, len(text), REVIEW_LINES)] or [[]]
    return [head + "\n" + "\n".join(chunks[0])] + ["\n".join(c) for c in chunks[1:]]


if __name__ == "__main__":
    sys.exit(main())
