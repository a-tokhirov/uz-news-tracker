"""Morning digest. GitHub runs this several times each morning as a safety net (a scheduled run is
occasionally dropped by GitHub). The first run that sends successfully records it; later runs that
day see the record and stop, so exactly one digest arrives. A manual run (FORCE_DIGEST=true) always sends."""
from __future__ import annotations

import logging
import os
import sys
from datetime import timedelta
from zoneinfo import ZoneInfo

from tracker.ai import make_ai
from tracker.config import load_config, setup_logging
from tracker.fetch import iso, now_utc, parse_iso
from tracker.mailer import send_email
from tracker.render import render_digest, today_label
from tracker.store import Store, load_json

log = logging.getLogger("digest")


def ai_problem(status: dict, now) -> str | None:
    """A warning for the email if the AI step has been failing (e.g. credit ran out)."""
    err = status.get("api_error")
    if not err or parse_iso(err["at"]) < now - timedelta(hours=26):
        return None
    msg = err.get("message", "")
    if "credit" in msg.lower() or "billing" in msg.lower():
        return ("The Anthropic API credit has run out, so new stories are not being screened. "
                "Top up at console.anthropic.com → Billing; the tracker resumes on its own.")
    return f"The AI step has been failing since {err['at'][:16].replace('T', ' ')} UTC: {msg[:160]}"


def main() -> int:
    setup_logging()
    cfg = load_config()
    store = Store(cfg.data_dir, cfg.state_dir)
    now = now_utc()
    today = now.astimezone(ZoneInfo(cfg.timezone)).strftime("%Y-%m-%d")
    force = os.getenv("FORCE_DIGEST", "").lower() == "true"

    already = [d for d in load_json(store.digests_path, []) if d.get("date") == today and d.get("sent")]
    if already and not force:
        log.info("today's digest was already sent at %s; nothing to do", already[0].get("sent_at"))
        return 0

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

    warning = ai_problem(store.load_status(), now)
    subject, html, text = render_digest(digest, articles, date_label, cfg.timezone, cfg.pages_url, warning=warning)
    try:
        send_email(cfg, subject, html, text, tag=f"digest-{now:%Y%m%d}")
    except Exception as e:  # noqa: BLE001 - fail the run so GitHub retries at the next slot and emails you
        log.error("digest email failed: %s", e)
        return 2

    store.add_digest(
        {
            "date": today,
            "label": date_label,
            "created": iso(now),
            "sent": True,
            "sent_at": iso(now),
            "count": len(articles),
            "day_in_brief": (digest or {}).get("day_in_brief", ""),
            "top_stories": (digest or {}).get("top_stories", []),
            "numbers": (digest or {}).get("numbers", []),
            "watch": (digest or {}).get("watch", []),
        }
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
