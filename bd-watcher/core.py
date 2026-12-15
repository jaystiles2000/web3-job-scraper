"""Shared helpers for the BD watcher: settings, lanes and job ids.

The company list, careers pages and the watcher's memory live in Jay's
private Google Sheet (see sheet.py), not in this public repo.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

HERE = Path(__file__).parent
CONFIG_PATH = HERE / "config.yaml"


def load_config() -> dict:
    import yaml
    return yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}


def stable_job_id(source: str, board: str, external_id: str, title: str, url: str) -> str:
    """The same job gets the same id on every run. Uses the platform's own
    id when there is one, otherwise a short hash of the title and link."""
    if external_id and board:
        return f"{source}:{board}:{external_id}"
    h = hashlib.sha1(f"{source}|{title}|{url}".lower().encode()).hexdigest()[:16]
    return f"{source}:hash:{h}"


def classify_lane(title: str, lanes: dict) -> str:
    """First keyword found in the title wins. Returns the lane, or 'other'."""
    t = (title or "").lower()
    for lane_name, keywords in lanes.items():
        for kw in keywords:
            if kw in t:
                return lane_name
    return "other"


def angle_for(lane: str, title: str, angles: dict) -> str:
    template = angles.get(lane) or angles.get("other") or ""
    return template.replace("{title}", title)
