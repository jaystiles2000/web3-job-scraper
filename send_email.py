#!/usr/bin/env python3
"""Email Jay a copy of what this run sent to his Telegram (build step 5,
Jay 16 Dec 2026: "in my inbox by 8:30 so I can use it for the day").

The workflow sets EMAIL_OUTBOX to a file on the runner. send_telegram.py
adds a copy of every message and file it sends to Jay's own chats (never
Hugo's). This script is the workflow's last step: it sends them as one
email from Jay's Gmail, signed in with an app password, to his work
address. A run that sent Jay nothing sends no email. Test runs send
nothing to Telegram, so they send no email either.

Secrets: GMAIL_ADDRESS, GMAIL_APP_PASSWORD and ALERT_EMAIL_TO (one
address, or several separated by commas). Until all three are set,
nothing is sent and the run still passes.

Prints counts only, never addresses, company names or tags: the Actions
log is public.

    python send_email.py "Job feed"
"""
from __future__ import annotations

import html
import json
import os
import re
import smtplib
import ssl
import sys
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path

SMTP_HOST, SMTP_PORT, SMTP_TIMEOUT = "smtp.gmail.com", 465, 30
# A bare link in a Telegram message, not one already inside a tag.
_BARE_LINK = re.compile(r'(?<![="\'>])(https?://[^\s<>"\']+)')
_TAG = re.compile(r"<[^>]+>")


def read_outbox(path: str) -> tuple[list[str], list[tuple[str, str]]]:
    """(messages, files) copied for the email during this run."""
    texts: list[str] = []
    files: list[tuple[str, str]] = []
    if not path or not Path(path).exists():
        return texts, files
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("text"):
            texts.append(rec["text"])
        elif rec.get("filename"):
            files.append((rec["filename"], rec.get("content", "")))
    return texts, files


def to_html(text: str) -> str:
    """Telegram's HTML (bold, italics, links, text already escaped) as email
    HTML: line breaks kept and bare links made clickable."""
    return _BARE_LINK.sub(r'<a href="\1">\1</a>', text).replace("\n", "<br>\n")


def to_plain(text: str) -> str:
    return html.unescape(_TAG.sub("", text))


def subject_for(label: str, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        now = now.astimezone(ZoneInfo("Europe/London"))
    except Exception:  # noqa: BLE001  no time zone data: UTC is the same as UK time in winter
        pass
    return f"{label}, {now:%a} {now.day} {now:%b %H:%M}"


def build_email(texts: list[str], files: list[tuple[str, str]], subject: str,
                sender: str, to: list[str]) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, sender, ", ".join(to)
    msg.set_content("\n\n----------\n\n".join(to_plain(t) for t in texts) or "Files attached.")
    blocks = "\n<hr>\n".join(f"<div>{to_html(t)}</div>" for t in texts) or "<div>Files attached.</div>"
    msg.add_alternative("<html><body style=\"font-family:Arial,Helvetica,sans-serif;font-size:14px;"
                        f"line-height:1.45\">\n{blocks}\n</body></html>", subtype="html")
    for name, content in files:
        msg.add_attachment(content.encode("utf-8"), maintype="text", subtype="plain", filename=name)
    return msg


def send(msg: EmailMessage, sender: str, password: str, smtp=smtplib.SMTP_SSL) -> None:
    with smtp(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT, context=ssl.create_default_context()) as s:
        s.login(sender, password)
        s.send_message(msg)


def main(argv: list[str] | None = None, env=os.environ, smtp=smtplib.SMTP_SSL) -> int:
    argv = sys.argv[1:] if argv is None else argv
    label = argv[0] if argv else "Alerts"
    texts, files = read_outbox(env.get("EMAIL_OUTBOX", ""))
    if not texts and not files:
        print("Email: nothing went to Jay's Telegram this run, so no email")
        return 0
    sender = env.get("GMAIL_ADDRESS", "").strip()
    password = env.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()   # Google shows it in 4 groups
    to = [a.strip() for a in env.get("ALERT_EMAIL_TO", "").split(",") if a.strip()]
    if not (sender and password and to):
        print("Email: GMAIL_ADDRESS, GMAIL_APP_PASSWORD or ALERT_EMAIL_TO not set, nothing sent")
        return 0
    try:
        send(build_email(texts, files, subject_for(label), sender, to), sender, password, smtp)
    except Exception as e:  # noqa: BLE001  the type only: a message could hold an address
        print(f"Email send failed ({type(e).__name__})")
        return 1
    print(f"Email sent: {len(texts)} message(s), {len(files)} file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
