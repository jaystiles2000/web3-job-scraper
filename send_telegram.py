#!/usr/bin/env python3
"""Send each profile's digest to Telegram.

Moved out of .github/workflows/scraper.yml so it can be tested. Same
behaviour as before (split on blank lines, under Telegram's 4096-character
limit, HTML formatting), plus:

  - Jay's digest gets a tag line under each company: CLIENT, MY CLIENT,
    PAST CLIENT, TARGET or NEW. Tags come from Jay's Google Sheet (the
    Clients and Targets tabs), which is the master copy. The
    PLEXUS_CLIENTS and PLEXUS_TARGETS secrets are only a backup for days
    the Sheet can't be read, and the digest then says so. Tags are added
    here, at send time, so they never appear in the committed digest
    files or in the Actions log.
  - If a one-off backlog file (backlog_<profile>.txt) exists, it is sent
    as an attachment after the digest message.
  - Everything sent to Jay's own chats is also copied for his email (Jay,
    16 Dec 2026) when the workflow sets EMAIL_OUTBOX. send_email.py sends
    the copies as one email at the end of the run. Hugo's chat is never
    copied.

This script prints counts only. Never print company names or tags here:
the repo and its Actions logs are public.
"""

import json
import os
import re
import sys
import time
import urllib.request
import uuid
from pathlib import Path

from company_names import exact_company_key, normalise_company

# (profile name, display label, digest file, env var holding the chat id)
PROFILES = [
    ("jay",          "Jay (Solana/Rust)",  "jobs_digest.txt",              "TELEGRAM_CHAT_ID"),
    ("hugo",         "Hugo (Rust crypto)", "jobs_digest_hugo.txt",         "TELEGRAM_CHAT_ID_HUGO"),
    ("jay_personal", "Jay (market map)",   "jobs_digest_jay_personal.txt", "TELEGRAM_CHAT_ID_JAY_PERSONAL"),
]
# Hugo's tags (Jay, 17 Dec 2026) are in his Telegram only: his chat is never
# copied for email, and the committed digests carry no tags.
TAGGED_PROFILES = {"jay", "hugo"}
# How a tag reads in each feed. Hugo sees Jay's own clients as JAY'S CLIENT,
# and gets no NEW tag.
PROFILE_LABELS = {"hugo": {"MY CLIENT": "JAY'S CLIENT", "NEW": ""}}
# Jay's own chats: what reaches them is copied for his email too.
JAYS_CHATS = ("TELEGRAM_CHAT_ID", "TELEGRAM_CHAT_ID_JAY_PERSONAL")

TAG_CLIENT = "CLIENT (check owner before contacting)"
TAG_MY_CLIENT = "MY CLIENT"
TAG_PAST_CLIENT = "PAST CLIENT (worked with before, check Bullhorn for owner and terms)"
TAG_TARGET = "TARGET"
TAG_NEW = "NEW"

# When the same company appears on several client lines, the most specific wins.
_CLIENT_PRIORITY = {TAG_MY_CLIENT: 0, TAG_CLIENT: 1, TAG_PAST_CLIENT: 2, TAG_TARGET: 3}
# "closed" (Jay, 15 Dec 2026): a client that has shut down. Still PAST CLIENT.
_SUFFIX_TAGS = {"": TAG_CLIENT, "mine": TAG_MY_CLIENT, "past": TAG_PAST_CLIENT, "lapsed": TAG_TARGET,
                "closed": TAG_PAST_CLIENT}


def parse_client_lines(text: str, key_fn=normalise_company) -> dict[str, str]:
    """PLEXUS_CLIENTS -> {company key: tag}. One company per line,
    optionally followed by ', mine', ', past', ', lapsed' or ', closed'."""
    out: dict[str, str] = {}
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        name, suffix = line, ""
        m = re.match(r"^(.*?),\s*(mine|past|lapsed|closed)\s*$", line, re.IGNORECASE)
        if m:
            name, suffix = m.group(1), m.group(2).lower()
        key = key_fn(name)
        if not key:
            continue
        tag = _SUFFIX_TAGS[suffix]
        if key not in out or _CLIENT_PRIORITY[tag] < _CLIENT_PRIORITY[out[key]]:
            out[key] = tag
    return out


def parse_target_lines(text: str, key_fn=normalise_company) -> set[str]:
    return {key_fn(l) for l in (text or "").splitlines() if key_fn(l)}


class Tagger:
    """Two passes. First the exact name (only Inc, Ltd, LLC and Limited
    ignored), so "Phoenix Labs" and "Phoenix" on different lists keep their
    own tags. Only if no line matches exactly, the loose name (Labs,
    Foundation, Protocol and so on ignored too). In either pass a company
    on both lists counts as a client."""

    def __init__(self, clients_text: str = "", targets_text: str = "", sheet_targets=()):
        # Names from the Sheet's Targets tab only join the loose pass, where
        # a client always wins. Only the reviewed PLEXUS_TARGETS lines can
        # beat a client line with a slightly different name.
        self.clients = parse_client_lines(clients_text)
        self.targets = parse_target_lines(targets_text) | parse_target_lines("\n".join(sheet_targets))
        self.exact_clients = parse_client_lines(clients_text, exact_company_key)
        self.exact_targets = parse_target_lines(targets_text, exact_company_key)
        self.last_names: dict[str, set[str]] = {}    # tag -> companies, from the last tag_digest call

    @staticmethod
    def _lookup(key: str, clients: dict[str, str], targets: set[str]) -> str | None:
        if not key:
            return None
        if key in clients:
            return clients[key]
        if key in targets:
            return TAG_TARGET
        return None

    def match(self, company: str) -> tuple[str, bool]:
        """(tag, True when only the looser name matched)."""
        exact = self._lookup(exact_company_key(company), self.exact_clients, self.exact_targets)
        if exact:
            return exact, False
        loose = self._lookup(normalise_company(company), self.clients, self.targets)
        return (loose, True) if loose else (TAG_NEW, False)

    def tag_for(self, company: str) -> str:
        return self.match(company)[0]

    def label(self, company: str, profile: str = "jay") -> str:
        """The tag as shown. A tag from the loose name match only (which
        drops words like Labs and Protocol) says "check" until Jay adds the
        exact name to the Clients tab (Jay, 17 Dec 2026)."""
        tag, loose = self.match(company)
        return show_tag(tag, loose, profile)

    def tag_digest(self, body: str, prefix: str = "🏷 ", profile: str = "jay") -> tuple[str, dict]:
        """Insert a tag line after every company line. Returns (text, counts).
        last_names only holds exact matches, so a loose match never adds a
        company to the watch list by itself."""
        counts: dict[str, int] = {}
        self.last_names = {}
        out: list[str] = []
        for line in body.split("\n"):
            out.append(line)
            m = re.match(r"^🏢\s*(.+)$", line.strip())
            if m:
                company = re.sub(r"<[^>]+>", "", m.group(1))
                company = company.replace("&amp;", "&").strip()
                tag, loose = self.match(company)
                counts[tag] = counts.get(tag, 0) + 1
                if not loose:
                    self.last_names.setdefault(tag, set()).add(company)
                shown = show_tag(tag, loose, profile)
                if shown:
                    out.append(f"{prefix}{shown}")
        return "\n".join(out), counts


def show_tag(tag: str, loose: bool, profile: str = "jay") -> str:
    """CLIENT, PAST CLIENT and so on as a feed shows them. "" means no tag line."""
    short = tag.split(" (")[0]
    shown = PROFILE_LABELS.get(profile, {}).get(short, tag if not loose else short)
    if not shown:
        return ""
    if loose and tag != TAG_NEW:
        return f"{shown.split(' (')[0]} (check)"
    return shown


def copy_for_email(chat_id: str, text: str | None = None, filename: str = "", content: str = "") -> None:
    """Keep a copy of a message or file for Jay's email, if this run makes
    one (EMAIL_OUTBOX set) and the chat is one of Jay's. Never stops the
    Telegram send."""
    path = os.environ.get("EMAIL_OUTBOX", "")
    jays = {os.environ.get(v, "").strip() for v in JAYS_CHATS} - {""}
    if not path or str(chat_id).strip() not in jays:
        return
    rec = {"text": text} if text is not None else {"filename": filename, "content": content}
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as e:
        print(f"Copy for email not saved ({type(e).__name__})")


def _post(url: str, data: bytes, content_type: str) -> None:
    req = urllib.request.Request(url, data=data, headers={"Content-Type": content_type})
    urllib.request.urlopen(req, timeout=30)


def send_chunked(token: str, chat_id: str, body: str) -> int:
    """Split on blank lines (job boundaries) and send chunks under the
    4096-char Telegram limit. Returns number of messages sent."""
    if not body or "No new jobs" in body or "Safety cap tripped" in body:
        return 0
    copy_for_email(chat_id, text=body.strip())
    sent = 0
    chunk = ""

    def flush(c: str) -> None:
        nonlocal sent
        if not c.strip():
            return
        data = json.dumps({
            "chat_id": chat_id,
            "text": c.strip(),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }).encode()
        _post(f"https://api.telegram.org/bot{token}/sendMessage", data, "application/json")
        sent += 1
        time.sleep(0.5)

    for block in body.split("\n\n"):
        candidate = (chunk + "\n\n" + block).strip() if chunk else block
        if len(candidate) > 4000:
            flush(chunk)
            chunk = block
        else:
            chunk = candidate
    flush(chunk)
    return sent


def send_document(token: str, chat_id: str, filename: str, content: str) -> None:
    copy_for_email(chat_id, filename=filename, content=content)
    boundary = uuid.uuid4().hex
    parts = [
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat_id}\r\n".encode(),
        (f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; "
         f"filename=\"{filename}\"\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n").encode()
        + content.encode("utf-8") + b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ]
    _post(f"https://api.telegram.org/bot{token}/sendDocument", b"".join(parts),
          f"multipart/form-data; boundary={boundary}")


def prepare(name: str, body: str, tagger: Tagger) -> tuple[str, dict]:
    if name in TAGGED_PROFILES:
        return tagger.tag_digest(body, profile=name)
    return body, {}


BACKUP_NOTE = ("Note: today's tags come from the backup lists because the Sheet couldn't be read. "
               "Recent edits in the Sheet may be missing.")


def build_tagger(env=os.environ) -> tuple[Tagger, str]:
    """(Tagger, note). The Sheet wins: its Clients tab and the target rows
    on its Targets tab. The PLEXUS_CLIENTS and PLEXUS_TARGETS secrets are
    used only for a list the Sheet can't give (not set up, unreachable or
    an empty tab), and then the note says so. Never stops the digest."""
    clients_text, targets_text = env.get("PLEXUS_CLIENTS", ""), env.get("PLEXUS_TARGETS", "")
    from_sheet = []
    try:
        from sheet import open_sheet
        sheet = open_sheet(env)
        if sheet is not None:
            lines = sheet.client_lines()
            if lines:
                clients_text = "\n".join(lines)
                from_sheet.append("clients")
            names = sheet.target_names()
            if names:
                targets_text = "\n".join(names)
                from_sheet.append("targets")
    except Exception as e:  # never stop the digest over the Sheet
        print(f"Sheet not reachable ({type(e).__name__})")
    tagger = Tagger(clients_text, targets_text)
    where = {"clients": "the Sheet" if "clients" in from_sheet else "the backup list",
             "targets": "the Sheet" if "targets" in from_sheet else "the backup list"}
    print(f"Tag lists loaded: {len(tagger.clients)} client names from {where['clients']}, "
          f"{len(tagger.targets)} target names from {where['targets']}")
    return tagger, ("" if len(from_sheet) == 2 else BACKUP_NOTE)


def add_past_clients_to_watch_list(names: set[str]) -> None:
    """Jay, 15 Dec 2026: a past client joins the BD watcher's list the first
    time one of its roles reaches his Solana/Rust feed. Companies already on
    the Sheet are skipped, and so are closed clients. Counts only in the log."""
    if not names:
        return
    try:
        from sheet import SOURCE_FEED_PAST_CLIENT, merge_targets, open_sheet
        sheet = open_sheet()
        if sheet is None:
            return
        counts = merge_targets(sheet, [(SOURCE_FEED_PAST_CLIENT, sorted(names))])
        print(f"Watch list: {counts[f'added from {SOURCE_FEED_PAST_CLIENT}']} past client(s) "
              f"from today's feed added to the Sheet")
    except Exception as e:  # never stop the digest over the Sheet
        print(f"Sheet not reachable ({type(e).__name__}), past clients not added")


def main(folder: Path = Path(".")) -> int:
    token = os.environ.get("TELEGRAM_TOKEN", "")
    if not token:
        print("TELEGRAM_TOKEN not set, nothing sent")
        return 0
    tagger, note = build_tagger()
    past_clients: set[str] = set()
    for name, label, digest_file, chat_env in PROFILES:
        chat_id = os.environ.get(chat_env, "").strip()
        if not chat_id:
            print(f"  {label}: {chat_env} secret not set, skipping")
            continue
        path = folder / digest_file
        if not path.exists():
            print(f"  {label}: digest file missing ({digest_file}), skipping")
            continue
        body = path.read_text(encoding="utf-8").strip()
        try:
            text, counts = prepare(name, body, tagger)
            if note and name in TAGGED_PROFILES:
                text = f"{note}\n\n{text}"
            shown = tagger.last_names.get(TAG_PAST_CLIENT, set()) if name == "jay" else set()
            sent = send_chunked(token, chat_id, text)
            if sent:
                past_clients |= shown
            print(f"  {label}: sent in {sent} message(s)" if sent else f"  {label}: nothing to send")
            if counts:
                print("    tags: " + ", ".join(f"{n} {t.split(' (')[0]}" for t, n in sorted(counts.items())))
            backlog = folder / f"backlog_{name}.txt"
            if backlog.exists():
                content, _ = prepare(name, backlog.read_text(encoding="utf-8"), tagger)
                shown = tagger.last_names.get(TAG_PAST_CLIENT, set()) if name == "jay" else set()
                send_document(token, chat_id, f"{name}_backlog.txt", content)
                past_clients |= shown
                print(f"  {label}: backlog file sent")
            catch_up = folder / f"catch_up_{name}.txt"
            if catch_up.exists():
                content, _ = prepare(name, catch_up.read_text(encoding="utf-8"), tagger)
                send_document(token, chat_id, f"{name}_catch_up.txt", content)
                print(f"  {label}: catch-up file sent")
        except Exception as e:  # keep going for the other profiles
            print(f"  {label}: SEND FAILED: {type(e).__name__}")
    add_past_clients_to_watch_list(past_clients)
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")))
