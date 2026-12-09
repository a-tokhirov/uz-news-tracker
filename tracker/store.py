"""JSON files that hold the tracker's memory between runs.

state/seen.json       ids of every story already looked at (so nothing is paid for twice)
state/alerts.json     alerts sent recently (so the same event isn't alerted twice)
docs/data/articles.json   relevant stories, shown on the web archive
docs/data/digests.json    daily digests, shown on the web archive
docs/data/status.json     health of each source and of the last run
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import timedelta
from pathlib import Path

from .fetch import now_utc, parse_iso


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path: Path, data, compact: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        if compact:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


class Store:
    def __init__(self, data_dir: Path, state_dir: Path):
        self.data_dir = data_dir
        self.state_dir = state_dir
        self.seen_path = state_dir / "seen.json"
        self.alerts_path = state_dir / "alerts.json"
        self.articles_path = data_dir / "articles.json"
        self.digests_path = data_dir / "digests.json"
        self.status_path = data_dir / "status.json"

    # seen ids -------------------------------------------------------------
    def load_seen(self) -> dict:
        return load_json(self.seen_path, {})

    def save_seen(self, seen: dict, keep_days: int = 30) -> None:
        cutoff = now_utc() - timedelta(days=keep_days)
        seen = {k: v for k, v in seen.items() if parse_iso(v) >= cutoff}
        save_json(self.seen_path, seen, compact=True)

    # alerts -----------------------------------------------------------------
    def load_alerts(self) -> list:
        cutoff = now_utc() - timedelta(days=3)
        return [a for a in load_json(self.alerts_path, []) if parse_iso(a["sent"]) >= cutoff]

    def save_alerts(self, alerts: list) -> None:
        save_json(self.alerts_path, alerts)

    # articles ---------------------------------------------------------------
    def load_articles(self) -> list:
        return load_json(self.articles_path, [])

    def add_articles(self, new: list, archive_days: int, fix=None) -> int:
        """Merge new stories into the archive. `fix`, if given, is applied to every stored story
        (used to repair older entries when the cleaning rules improve)."""
        stored = self.load_articles()
        if fix:
            stored = [fix(a) for a in stored]
        articles = {a["id"]: a for a in stored}
        for a in new:
            articles[a["id"]] = a
        cutoff = now_utc() - timedelta(days=archive_days)
        kept = [a for a in articles.values() if parse_iso(a["published"]) >= cutoff]
        kept.sort(key=lambda a: a["published"], reverse=True)
        save_json(self.articles_path, kept, compact=True)
        return len(kept)

    # digests ----------------------------------------------------------------
    def add_digest(self, digest: dict, keep: int = 90) -> None:
        digests = [d for d in load_json(self.digests_path, []) if d.get("date") != digest["date"]]
        digests.insert(0, digest)
        save_json(self.digests_path, digests[:keep])

    # status -----------------------------------------------------------------
    def load_status(self) -> dict:
        return load_json(self.status_path, {"sources": {}})

    def save_status(self, status: dict) -> None:
        save_json(self.status_path, status)
