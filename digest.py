"""Runs once a day (about 08:00 Tashkent): writes and emails the digest of the last 24 hours."""
from __future__ import annotations

import logging
import sys
from datetime import timedelta
from zoneinfo import ZoneInfo

from tracker.ai import make_ai
from tracker.config import load_config, setup_logging
from tracker.fetch import iso, now_utc, parse_iso
from tracker.mailer import send_email
from tracker.render import render_digest, today_label
from tracker.store import Store

log = logging.getLogger("digest")


def main() -> int:
    setup_logging()
    cfg = load_config()
    store = Store(cfg.data_dir, cfg.state_dir)
    now = now_utc()
    since = now - timedelta(hours=24)
    articles = [
        a for a in store.load_articles()
        if parse_iso(a["collected"]) >= since
        and parse_iso(a["published"]) >= now - timedelta(hours=48)  # skip old items found late
        and a["importance"] >= cfg.min_importance
    ]
    articles.sort(key=lambda a: (-a["importance"], a["published"]))
    date_label = today_label(cfg.timezone)
    log.info("%d stories in the last 24 hours", len(articles))

    digest = None
    if articles:
        try:
            digest = make_ai(cfg).digest(articles, date_label)
        except Exception as e:  # noqa: BLE001 - still send the list without the AI summary
            log.error("digest writing failed, sending plain list: %s", e)

    subject, html, text = render_digest(digest, articles, date_label, cfg.timezone, cfg.pages_url)
    exit_code = 0
    try:
        send_email(cfg, subject, html, text, tag=f"digest-{now:%Y%m%d}")
    except Exception as e:  # noqa: BLE001
        log.error("digest email failed: %s", e)
        exit_code = 2

    store.add_digest(
        {
            "date": now.astimezone(ZoneInfo(cfg.timezone)).strftime("%Y-%m-%d"),
            "label": date_label,
            "created": iso(now),
            "count": len(articles),
            "day_in_brief": (digest or {}).get("day_in_brief", ""),
            "top_stories": (digest or {}).get("top_stories", []),
            "watch": (digest or {}).get("watch", []),
        }
    )
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
