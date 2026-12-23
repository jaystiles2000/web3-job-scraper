"""BD watcher: check each target company's careers page and alert Jay to
new roles. Run twice a day by .github/workflows/bd-watcher.yml, after
discovery.

  1. Reads the rows in the Sheet's Targets tab marked "watching" (found
     and checked by discovery, or confirmed by Jay).
  2. Reads each careers page the cheapest way first (see readers.py).
  3. The first time a company is read, its current roles are remembered
     silently, so Jay is only told about roles that appear after that.
  4. Each new role must pass Jay's Solana or Rust rule (the same as his
     job feed), reading the full ad. An ad that can't be read is tried on
     the next two runs. After that, a role at Jay's own client, a past
     client or a target is sent once, marked "Couldn't read the ad, check
     by hand". A colleague's client's role is dropped (Jay, 15 Dec 2026).
  5. New roles are sorted into lanes. At most one instant alert per
     company per cooldown period. The rest go into a digest. At weekends
     everything goes into the digest.
  6. Memory (roles seen, last alert, page fingerprints) is kept in the
     Sheet's "Watcher memory" tab, not in this public repo.

The log prints counts only, never company names. With BD_WATCHER_DRY_RUN=1
nothing is sent and the memory is not changed: the alerts it would send go
to the Sheet's "Test run" tab for Jay to look at.
"""
from __future__ import annotations

import html
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import discovery as d  # noqa: E402
import patches  # noqa: E402
import readers as r  # noqa: E402
import send_telegram as st  # noqa: E402
import web3_job_scraper as w  # noqa: E402
from company_names import normalise_company  # noqa: E402
from core import angle_for, classify_lane, load_config, stable_job_id  # noqa: E402
from sheet import REJECTED_COL  # noqa: E402

FORGET_AFTER_DAYS = 180      # roles not seen for this long are forgotten
SENT_KIND = w.WATCHER_SENT_KIND   # memory rows the daily feed reads (one copy per role)
JAY_SEEN_FILE = HERE.parent / "seen_jobs.json"
TEST_RUN_NEW_DAYS = 7        # dry run: roles posted this recently count as new
UNDECIDED_RETRIES = 2        # an ad that can't be read is tried on this many more runs
# A company read in the last week that comes back with none of the roles it
# had (at least this many on both reads) has new role ids, not new roles.
IDS_CHANGED_MIN = 3
IDS_CHANGED_DAYS = 7
LATER = "later"              # the run's read budget was used up: not counted as a try
CHECK_BY_HAND = "Couldn't read the ad, check by hand"
# Jay, 15 Dec 2026: a new role at these companies is worth knowing about
# even when its ad can't be read. A colleague's client's role is dropped.
CHECK_BY_HAND_TAGS = {st.TAG_MY_CLIENT, st.TAG_PAST_CLIENT, st.TAG_TARGET}
WATCHABLE = {"high", "medium", d.CHECK, d.CONFIRMED}
# Jay, 22 Dec 2026: the company comes from the job itself. A page where at
# least this many roles, and most of them, belong to other companies is a
# job board, not the company's own list of jobs.
OTHERS_MIN = 3
# Jay, 16 Dec 2026: a company matched on name alone is watched while he checks it.
NAME_ONLY = "Matched on name only, check it's the right company"


def _days_between(a: str, b: str) -> int:
    try:
        return (datetime.strptime(b[:10], "%Y-%m-%d") - datetime.strptime(a[:10], "%Y-%m-%d")).days
    except ValueError:
        return 10 ** 6


class Memory:
    """What the watcher remembers between runs, one Sheet row per fact."""

    def __init__(self, records: list[dict]):
        self.jobs: dict[tuple[str, str], list[str]] = {}    # (company, id) -> [first seen, last seen]
        self.seeded: dict[str, str] = {}
        self.sources: dict[str, str] = {}                     # company -> careers page last read
        self.alerted: dict[str, str] = {}
        self.pages: dict[str, dict] = {}
        self.undecided: dict[tuple[str, str], int] = {}     # (company, id) -> tries so far
        self.gone: dict[str, list[str]] = {}                  # company -> [gone page Jay was told about, date]
        # Roles sent to Jay, by the feed's id for them (Jay, 22 Dec 2026), so
        # his job feed doesn't send them again: role id -> (company, date).
        self.sent: dict[str, tuple[str, str]] = {}
        for rec in records:
            company, kind = rec.get("Company", ""), rec.get("Kind", "")
            if kind == "job":
                self.jobs[(company, rec.get("Key", ""))] = [rec.get("Value", ""), rec.get("Updated", "")]
            elif kind == "seeded":
                self.seeded[company] = rec.get("Value", "")
                if rec.get("Key"):
                    self.sources[company] = rec["Key"]
            elif kind == "alerted":
                self.alerted[company] = rec.get("Value", "")
            elif kind == "undecided":
                try:
                    self.undecided[(company, rec.get("Key", ""))] = int(rec.get("Value", "") or 0)
                except ValueError:
                    pass
            elif kind == "gone":
                self.gone[company] = [rec.get("Key", ""), rec.get("Value", "")]
            elif kind == SENT_KIND:
                self.sent[rec.get("Key", "")] = (company, rec.get("Value", ""))
            elif kind == "page":
                try:
                    self.pages[company] = json.loads(rec.get("Value", "") or "{}")
                except ValueError:
                    pass

    def new_roles(self, company: str, ids: list[str], today: str) -> list[str]:
        """Remember these roles and return the ones never seen before. The
        first read of a company is silent."""
        first_read = company not in self.seeded
        new = [] if first_read else [i for i in ids if (company, i) not in self.jobs]
        for i in ids:
            first = self.jobs.get((company, i), [today])[0] or today
            self.jobs[(company, i)] = [first, today]
        if first_read:
            self.seeded[company] = today
        return new

    def new_source(self, company: str, url: str) -> bool:
        """When a company's careers page changes (the finder moved it to a job
        board, or Jay pasted a new one), its roles get new ids. Forget the old
        ones so the next read is silent, like a first read, instead of
        sending every open role again. Returns True if it changed."""
        before = self.sources.get(company)
        self.sources[company] = url
        if not before or before == url:
            return False
        self.forget(company)
        return True

    def ids_changed(self, company: str, ids: list[str], today: str) -> bool:
        """True when a company read in the last week comes back with none of
        the roles it had. Its roles got new ids (its careers page moved before
        the page was remembered, or the way it's read changed), so sending
        them would repeat old roles as new. Real roles never all change
        between two reads a few hours apart. Found on 16 Dec 2026, when
        companies watched before the page was remembered moved to a job board."""
        if company not in self.seeded or len(ids) < IDS_CHANGED_MIN:
            return False
        recent = {i for (c, i), (_, last) in self.jobs.items()
                  if c == company and _days_between(last, today) <= IDS_CHANGED_DAYS}
        return len(recent) >= IDS_CHANGED_MIN and not recent.intersection(ids)

    def forget(self, company: str) -> None:
        """Forget a company's roles, so its next read is silent like a first read."""
        self.seeded.pop(company, None)
        self.jobs = {k: v for k, v in self.jobs.items() if k[0] != company}
        self.undecided = {k: v for k, v in self.undecided.items() if k[0] != company}

    def tell_gone(self, company: str, url: str, today: str) -> bool:
        """A careers page Jay confirmed has gone. True the first time for
        this page, so he is told once, not on every run until he fixes it."""
        if (self.gone.get(company) or [""])[0] == url:
            return False
        self.gone[company] = [url, today]
        return True

    def note_page(self, company: str, url: str, chars: int, fingerprint: str, today: str) -> bool:
        """For pages waiting for the Claude step. Returns True if it changed."""
        p = self.pages.get(company) or {"url": url, "since": today, "checks": 0, "changes": 0}
        changed = bool(p.get("fingerprint")) and p.get("fingerprint") != fingerprint
        p.update(url=url, fingerprint=fingerprint, chars=chars, checks=int(p.get("checks", 0)) + 1,
                 changes=int(p.get("changes", 0)) + int(changed), last=today)
        self.pages[company] = p
        return changed

    def records(self, today: str) -> list[dict]:
        out = []
        for (company, key), (first, last) in sorted(self.jobs.items()):
            if _days_between(last, today) <= FORGET_AFTER_DAYS:
                out.append({"Company": company, "Kind": "job", "Key": key, "Value": first, "Updated": last})
        out += [{"Company": c, "Kind": "seeded", "Key": self.sources.get(c, ""), "Value": v, "Updated": v}
                for c, v in sorted(self.seeded.items())]
        out += [{"Company": c, "Kind": "alerted", "Value": v, "Updated": v} for c, v in sorted(self.alerted.items())]
        out += [{"Company": c, "Kind": "undecided", "Key": k, "Value": str(n), "Updated": today}
                for (c, k), n in sorted(self.undecided.items())]
        out += [{"Company": c, "Kind": "gone", "Key": url, "Value": when, "Updated": when}
                for c, (url, when) in sorted(self.gone.items())]
        out += [{"Company": c, "Kind": SENT_KIND, "Key": k, "Value": when, "Updated": when}
                for k, (c, when) in sorted(self.sent.items()) if _days_between(when, today) <= FORGET_AFTER_DAYS]
        out += [{"Company": c, "Kind": "page", "Key": p.get("url", ""), "Value": json.dumps(p, sort_keys=True),
                 "Updated": p.get("last", "")} for c, p in sorted(self.pages.items())]
        return out


def matches_jay(company: str, job: dict) -> bool | None | str:
    """Jay's feed rule (CLAUDE.md): the title or full ad mentions Solana,
    Rust (whole word) or the Anchor framework. A watched company counts as
    crypto. None means the ad could not be read this time. LATER means the
    run's read budget ran out before this ad, so it doesn't count as a try."""
    item = {"title": job["title"], "company": company, "url": job["url"], "source": w.WATCHER_SOURCE,
            "location": job.get("location", ""), "posted_at": job.get("posted_at", "")}
    if job.get("apply_url"):
        item["apply_url"] = job["apply_url"]
    if job.get("board_copy"):
        # Read the job board's copy of the ad first, then the company's own page.
        item["url"], item["apply_url"] = job["board_copy"], job["url"]
    with r.quiet():
        decision, reason = w.jay_evaluate(item)
    if decision is None and "budget" in reason:
        return LATER
    return decision


def _same(employer: str, company: str) -> bool:
    return w.same_company(employer, company) or (
        bool(normalise_company(employer)) and normalise_company(employer) == normalise_company(company))


def split_by_employer(company: str, careers_url: str, jobs: list[dict]) -> tuple[list[dict], list[dict]]:
    """(the company's own roles, other companies' roles) on one careers page.
    Roles with no employer named count as the company's. A page that names
    one employer on every role is the company's own (perhaps under another
    name), unless the page is on a site that lists many companies' roles."""
    named = {w._compact(j["employer"]) for j in jobs if j.get("employer")}
    if not named or (len(named) == 1 and not r.on_job_site(careers_url)):
        return jobs, []
    own = [j for j in jobs if not j.get("employer") or _same(j["employer"], company)]
    other = [j for j in jobs if j.get("employer") and not _same(j["employer"], company)]
    return own, other


def drop_page(sheet, row: dict, company: str, why: str, today: str) -> None:
    """The careers page isn't the company's list of jobs. Remember it as
    rejected and clear the row, so the finder looks for another page on its
    next run (it runs before the watcher)."""
    url = row["Careers URL"].strip()
    sheet.update_target(company, {
        "Careers URL": "", "Platform": "", "How read": "", "Confidence": "", "Status": "",
        REJECTED_COL: d.with_rejected(row, url), "Last checked": today,
        "Evidence": f"The watcher dropped {url} because {why}. The finder looks for another page."[:400]})


def watchable(row: dict) -> bool:
    """Watched rows: a careers page found, and the Patch isn't Hugo (Jay, 17
    Dec 2026: no watcher for Hugo yet). A Jay row alerts on every new role.
    A blank or check row alerts only on roles whose ad mentions Solana, SVM
    or Anchor, so nothing of Hugo's is sent and no company drops off the
    list while Jay reviews the column (22 Dec: the first fill marked over
    half the Targets rows check, mostly because no ads could be read)."""
    return ((row.get("Status") or "").strip().lower() == d.WATCHING
            and (row.get("Confidence") or "").strip().lower() in WATCHABLE
            and bool((row.get("Careers URL") or "").strip())
            and patches.normal(row.get(patches.COLUMN, "")) != patches.HUGO)


def not_watched_for_patch(row: dict) -> bool:
    """A row the watcher would read if its Patch weren't Hugo."""
    return (patches.normal(row.get(patches.COLUMN, "")) == patches.HUGO
            and watchable({**row, patches.COLUMN: patches.JAY}))


# ---------------------------------------------------------------------------
# Messages for Jay (plain English, no em dashes or semicolons)
# ---------------------------------------------------------------------------

def format_instant(company: str, tag: str, job: dict, lane: str, angle: str, prefix: str, extra: int) -> str:
    lines = [f"<b>{html.escape(prefix)}: {html.escape(company)}</b>",
             f"🏷 {html.escape(tag)}",
             f"Role: {html.escape(job['title'])}"]
    if job.get("_unread"):
        lines.append(f"⚠️ {CHECK_BY_HAND}")
    if job.get("_name_only"):
        lines.append(f"⚠️ {NAME_ONLY}")
    lines += [f"Lane: {lane.replace('_', ' ')}"]
    if job.get("posted_at"):
        lines.append(f"Posted: {job['posted_at']}")
    lines.append(f"Link: {html.escape(job['url'])}")
    if extra > 0:
        lines.append(f"(+{extra} more new at this company, in the digest)")
    lines += ["", f"Angle: {html.escape(angle)}"]
    return "\n".join(lines)


def format_digest(items: list[tuple[str, dict]], prefix: str, today: str, tagger) -> str:
    lines = [f"<b>{html.escape(prefix)} {today}</b>"]
    for company, job in items:
        unread = f"\n⚠️ {CHECK_BY_HAND}" if job.get("_unread") else ""
        unread += f"\n⚠️ {NAME_ONLY}" if job.get("_name_only") else ""
        lines.append(f"{html.escape(company)}: {html.escape(job['title'])}\n"
                     f"🏷 {html.escape(tagger.label(company))}{unread}\n{html.escape(job['url'])}")
    return "\n\n".join(lines)


def format_blocked(names: list[str]) -> str:
    return ("<b>BD watcher: careers pages now blocked</b>\n"
            "These pages showed a bot check or refused the watcher, so it stopped (never bypassed). "
            "Try the company's job board on a VC portfolio site, or check by hand:\n"
            + ", ".join(html.escape(n) for n in sorted(names)))


# ---------------------------------------------------------------------------

def role_ids(company: str, job: dict) -> set[str]:
    """The ids Jay's job feed gives this role (title plus company), so the
    feed and the watcher send each role once between them."""
    norm = w.normalise_url(job.get("url", ""))
    names = {company, job.get("employer", "")} - {""}
    return {w.make_seen_id(job["title"], n, norm) for n in names}


def feed_sent() -> set[str]:
    """Roles Jay's job feed already sent (its seen_jobs.json in this checkout)."""
    try:
        return set(json.loads(JAY_SEEN_FILE.read_text()))
    except (OSError, ValueError):
        return set()


def _load_blocks(sheet) -> "w.Blocklist":
    """Jay's Blocked tab (22 Dec 2026), or the built-in list if it can't be read."""
    try:
        return w.Blocklist(sheet.blocked())
    except Exception as e:  # noqa: BLE001
        print(f"  Blocked tab unreadable ({type(e).__name__}), using the built-in list", file=sys.stderr)
        from sheet import BLOCKED_SEED
        return w.Blocklist(BLOCKED_SEED)


def run(sheet, config: dict, today: str, weekend: bool, dry: bool, tagger=None) -> tuple[dict, list[str]]:
    """One watcher run. Returns (counts for the log, messages for Jay)."""
    tagger = tagger or st.Tagger()
    blocks = w.BLOCKLIST = _load_blocks(sheet)       # jay_evaluate checks it too
    # Jay's feed rule needs the Patch column: every role at a Patch = Jay
    # company is his, the rest only when the ad mentions Solana, SVM or Anchor.
    w.PATCHES = w.load_patches(sheet)
    records = sheet.targets().records()
    rows = [row for row in records
            if watchable(row) and not blocks.blocks_company(row.get("Company", ""))]
    memory = Memory(sheet.memory().records())
    lanes = config.get("lanes") or {}
    instant_lanes = set(config.get("instant_lanes") or [])
    cooldown_days = int(config.get("cooldown_days", 7))

    already_sent = feed_sent()
    counts: Counter = Counter(companies=len(rows))
    counts["not watched (Patch is Hugo)"] = sum(not_watched_for_patch(row) for row in records)
    new_by_company: dict[str, list[dict]] = {}
    blocked: list[str] = []
    gone_confirmed: list[str] = []
    dropped: list[tuple[str, str]] = []
    not_read: list[dict] = []
    for row in rows:
        company = row["Company"].strip()
        res = r.read_row(row)
        counts[res.status] += 1
        if res.status != r.READ:
            not_read.append(not_read_row(row, res, today))
        if res.status == r.BLOCKED:
            blocked.append(company)
            if not dry:
                sheet.update_target(company, {
                    "Status": d.BLOCKED, "Last checked": today,
                    "Evidence": f"Watcher stopped at {res.note}. Try a VC portfolio job board, or check by hand."})
        elif res.status == r.GONE and not dry:
            if (row.get("Confidence") or "").strip().lower() == d.CONFIRMED:
                # The finder sets a confirmed row back to watching on its next
                # run, so this is found again each run. Jay hears about it once.
                if memory.tell_gone(company, row["Careers URL"].strip(), today):
                    gone_confirmed.append(company)
                sheet.update_target(company, {"Status": d.NEEDS_JAY, "Last checked": today,
                                              "Evidence": "The careers page you confirmed has gone. Please check it."})
            else:
                sheet.update_target(company, {"Status": "", "Last checked": today,
                                              "Evidence": "Careers page gone. Discovery will look for it again."})
        elif res.status == r.NOT_JOBS:
            if (row.get("Confidence") or "").strip().lower() != d.CONFIRMED:
                counts["careers pages dropped (not a list of jobs)"] += 1
                dropped.append((company, res.note))
                if not dry:
                    drop_page(sheet, row, company, res.note, today)
        elif res.status == r.NEEDS_CLAUDE:
            counts["claude page chars"] += res.chars
            counts["claude pages changed"] += memory.note_page(company, row["Careers URL"].strip(),
                                                               res.chars, res.fingerprint, today)
        elif res.status == r.READ:
            own, other = split_by_employer(company, row["Careers URL"], res.jobs)
            if other:
                counts["roles at other companies skipped"] += len(other)
                if (len(other) >= OTHERS_MIN and len(other) > len(own)
                        and (row.get("Confidence") or "").strip().lower() != d.CONFIRMED):
                    counts["careers pages dropped (other companies' roles)"] += 1
                    dropped.append((company, "it lists other companies' roles, so it's a job board"))
                    if not dry:
                        drop_page(sheet, row, company, "it lists other companies' roles (a job board)", today)
                    continue
                res.jobs = own
            memory.gone.pop(company, None)
            if memory.new_source(company, row["Careers URL"].strip()):
                counts["companies re-read silently (careers page changed)"] += 1
            platform = (row.get("Platform") or "page").strip()
            _, board = d.detect_ats(row["Careers URL"])
            by_id = {stable_job_id(platform, board, j["external_id"], j["title"], j["url"]): j for j in res.jobs}
            if memory.ids_changed(company, list(by_id), today):
                memory.forget(company)
                counts["companies re-read silently (role ids changed)"] += 1
            counts["roles open"] += len(by_id)
            first_read = company not in memory.seeded
            counts["companies seeded"] += first_read
            if dry and first_read:
                to_check = [i for i, j in by_id.items()
                            if j.get("posted_at") and _days_between(j["posted_at"], today) <= TEST_RUN_NEW_DAYS]
            else:
                to_check = memory.new_roles(company, list(by_id), today)
                to_check += [i for (c, i) in memory.undecided if c == company and i in by_id and i not in to_check]
            new = []
            for i in to_check:
                title = by_id[i]["title"]
                if blocks.reason("", title) or w.is_general_application(title) or w.is_intern(title):
                    counts["roles skipped (blocked, general application or intern)"] += 1
                    memory.undecided.pop((company, i), None)
                    continue
                decision = matches_jay(company, by_id[i])
                counts["roles checked"] += 1
                if decision == LATER:
                    memory.undecided.setdefault((company, i), 0)
                    counts["roles to check again"] += 1
                    continue
                if decision is None:
                    tries = memory.undecided.get((company, i), 0) + 1
                    # A test run can't wait for the next runs, so it shows the result now.
                    if tries <= UNDECIDED_RETRIES and not dry:
                        memory.undecided[(company, i)] = tries
                        counts["roles to check again"] += 1
                        continue
                    memory.undecided.pop((company, i), None)
                    if tagger.tag_for(company) in CHECK_BY_HAND_TAGS:
                        by_id[i]["_unread"] = True
                        new.append(by_id[i])
                        counts["roles sent to check by hand"] += 1
                    else:
                        counts["roles dropped (ad unreadable)"] += 1
                    continue
                memory.undecided.pop((company, i), None)
                if decision:
                    new.append(by_id[i])
            # One copy per role: skip roles Jay's job feed already sent him,
            # and remember the rest so the feed doesn't send them later.
            fresh = [j for j in new if not role_ids(company, j) & (already_sent | set(memory.sent))]
            counts["roles the job feed already sent"] += len(new) - len(fresh)
            new = fresh
            for j in new:
                for k in role_ids(company, j):
                    memory.sent[k] = (company, today)
            if (row.get("Confidence") or "").strip().lower() == d.CHECK:
                for j in new:
                    j["_name_only"] = True
            if new:
                new_by_company[company] = new

    messages: list[str] = []
    attempted = counts[r.READ] + counts[r.FAILED]
    ratio = float(config.get("max_ats_failure_ratio", 0.25))
    if attempted and counts[r.FAILED] / attempted > ratio:
        messages.append(f"<b>{html.escape(config.get('prefix_warning', 'BD watcher warning'))}</b>\n"
                        f"{counts[r.FAILED]} of {attempted} careers pages could not be read this run. Worth a look.")

    digest: list[tuple[str, dict]] = []
    for company, jobs in new_by_company.items():
        counts["new roles"] += len(jobs)
        for j in jobs:
            j["_lane"] = classify_lane(j["title"], lanes)
        last = memory.alerted.get(company, "")
        cooling = bool(last) and _days_between(last, today) < cooldown_days
        hero = next((j for j in jobs if j["_lane"] in instant_lanes), None)
        if hero is None or cooling or weekend:
            digest += [(company, j) for j in jobs]
            continue
        messages.append(format_instant(company, tagger.label(company), hero, hero["_lane"],
                                       angle_for(hero["_lane"], hero["title"], config.get("angles") or {}),
                                       config.get("prefix_instant", "BD TRIGGER"), len(jobs) - 1))
        counts["instant alerts"] += 1
        memory.alerted[company] = today
        digest += [(company, j) for j in jobs if j is not hero]
    if digest:
        messages.append(format_digest(digest, config.get("prefix_digest", "BD DIGEST"), today, tagger))
        counts["roles in digest"] += len(digest)
    if blocked:
        messages.append(format_blocked(blocked))
    if gone_confirmed:
        messages.append("<b>BD watcher: a careers page you confirmed has gone</b>\n"
                        "Please check the Careers URL in the Sheet for: "
                        + ", ".join(html.escape(n) for n in sorted(gone_confirmed)))
    if dropped:
        # Each page is dropped once (it goes into Rejected pages), so Jay
        # hears about each one once.
        messages.append("<b>BD watcher: careers pages dropped</b>\n"
                        "These pages weren't the company's own list of jobs. Each one is cleared and added to "
                        "Rejected pages, so it isn't suggested again, and the finder looks for the right page "
                        "on its next run.\n"
                        + "\n".join(f"{html.escape(c, quote=False)}: {html.escape(why, quote=False)}"
                                    for c, why in sorted(dropped)))

    write_not_read(sheet, not_read, len(rows), dry)
    if not dry:
        sheet.memory().replace_all(memory.records(today))
    return dict(counts), messages


# ---------------------------------------------------------------------------
# The companies the watcher couldn't read (Jay, 16 and 23 Dec 2026)
# ---------------------------------------------------------------------------

# Why, in the order the groups are listed.
NOT_READ_WHY = {
    r.NEEDS_CLAUDE: "Waiting for the Claude step",
    r.FAILED: "Couldn't be read",
    r.GONE: "Careers page gone",
    r.BLOCKED: "Bot check",
    r.NOT_JOBS: "Not a list of jobs",
}
NOT_READ_DETAIL = {
    r.NEEDS_CLAUDE: "its own careers page, which only the Claude step can read (not switched on yet)",
    r.BLOCKED: "never bypassed, so the finder tries the job boards instead",
}


def not_read_row(row: dict, res: r.Result, today: str) -> dict:
    detail = res.note or NOT_READ_DETAIL.get(res.status, "")
    if res.status == r.BLOCKED:
        detail = f"{detail}, {NOT_READ_DETAIL[r.BLOCKED]}" if res.note else NOT_READ_DETAIL[r.BLOCKED]
    if res.status == r.NOT_JOBS and (row.get("Confidence") or "").strip().lower() == d.CONFIRMED:
        detail += " (you confirmed this page, so it stays)"
    elif res.status == r.NOT_JOBS:
        detail += " (dropped, the finder looks for the right page)"
    return {"Company": row["Company"].strip(), "Why": NOT_READ_WHY.get(res.status, res.status),
            "Careers URL": (row.get("Careers URL") or "").strip(), "Detail": detail, "Date": today}


def _not_read_order(rec: dict) -> tuple:
    order = list(NOT_READ_WHY.values())
    why = rec["Why"]
    return (order.index(why) if why in order else len(order), rec["Company"].lower())


def not_read_messages(recs: list[dict], watched: int) -> list[str]:
    """The test run's copy of the Not read tab, one message per reason."""
    out = [f"Not read this run (test run): {len(recs)} of {watched} watched companies. "
           "A real run writes the same list to the Not read tab."]
    groups: dict[str, list[dict]] = {}
    for rec in recs:
        groups.setdefault(rec["Why"], []).append(rec)
    for why, group in groups.items():
        names = [rec["Company"] if why == NOT_READ_WHY[r.NEEDS_CLAUDE] or not rec["Detail"]
                 else f"{rec['Company']} ({rec['Detail']})" for rec in group]
        out.append(f"{why} ({len(group)}): " + ", ".join(names))
    return out


def write_not_read(sheet, recs: list[dict], watched: int, dry: bool) -> None:
    """Rewritten on every real run, in one request. A test run writes it to
    the Test run tab instead and changes nothing else."""
    recs = sorted(recs, key=_not_read_order)
    if dry:
        sheet.write_test_run(not_read_messages(recs, watched), fresh=False)
    else:
        sheet.not_read().replace_all(recs)


def log_line(counts: dict) -> str:
    """Counts only: the Actions log is public."""
    order = ["companies", r.READ, r.FAILED, r.BLOCKED, r.GONE, r.NEEDS_CLAUDE, "companies seeded",
             "companies re-read silently (careers page changed)",
             "companies re-read silently (role ids changed)",
             "roles at other companies skipped", "careers pages dropped (other companies' roles)",
             "careers pages dropped (not a list of jobs)",
             "roles open", "roles skipped (blocked, general application or intern)",
             "roles checked", "roles to check again", "roles sent to check by hand",
             "roles the job feed already sent",
             "roles dropped (ad unreadable)",
             "new roles", "instant alerts", "roles in digest"]
    parts = [f"{counts[k]} {k}" for k in order if counts.get(k)]
    if counts.get(r.NEEDS_CLAUDE):
        avg = counts.get("claude page chars", 0) // counts[r.NEEDS_CLAUDE]
        parts.append(f"pages waiting for the Claude step: average {avg} characters, "
                     f"{counts.get('claude pages changed', 0)} changed since last check")
    return "Watcher: " + (", ".join(parts) or "nothing to watch")


def main() -> int:
    from sheet import open_sheet
    sheet = open_sheet()
    if sheet is None:
        print("GOOGLE_SERVICE_ACCOUNT_JSON or SHEET_ID not set, watcher skipped")
        return 0
    config = load_config()
    d.HOST_DELAY = float(config.get("request_delay_seconds", d.HOST_DELAY))
    d.TIMEOUT = float(config.get("request_timeout_seconds", d.TIMEOUT))
    dry = os.environ.get("BD_WATCHER_DRY_RUN") == "1"
    now = datetime.now(timezone.utc)
    # Tags come from the Sheet. The list secrets are only the backup.
    tagger, note = st.build_tagger()
    counts, messages = run(sheet, config, now.strftime("%Y-%m-%d"), now.weekday() >= 5, dry, tagger)
    if note and messages:
        messages[0] = f"{note}\n\n{messages[0]}"
    print(log_line(counts))
    if dry:
        # Discovery ran first and cleared the tab, so the alerts go below its summary.
        sheet.write_test_run(messages, fresh=False)
        print(f"Dry run: {len(messages)} message(s) written to the Sheet's Test run tab, nothing sent")
        return 0
    token, chat = os.environ.get("TELEGRAM_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", "")
    if not (token and chat):
        print("TELEGRAM_TOKEN or TELEGRAM_CHAT_ID not set, nothing sent")
        return 0
    from send_telegram import send_chunked
    sent = 0
    for m in messages:
        try:
            sent += send_chunked(token, chat, m)
        except Exception as e:  # noqa: BLE001
            print(f"Telegram send failed ({type(e).__name__})")
    print(f"Sent {sent} Telegram message(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
