"""Runs every 30 minutes: read sources -> screen new headlines -> analyse relevant
articles -> save to the archive -> email an alert for high-importance stories."""
from __future__ import annotations

import logging
import sys
from datetime import timedelta

from tracker.ai import clean_tool_output, make_ai
from tracker.config import load_config, setup_logging
from tracker.fetch import _date_from_text, fetch_article_text, fetch_source, iso, now_utc, parse_iso
from tracker.mailer import send_email
from tracker.render import render_alert
from tracker.store import Store

log = logging.getLogger("collect")


def repair(a: dict, html_ids: set) -> dict:
    """Fix stories saved by older versions: spilled AI markup, and undated items from
    HTML listing pages whose real date is in the headline."""
    a = clean_tool_output(a)
    if a.get("source") in html_ids:
        d, title = _date_from_text(a.get("title", ""))
        if d:
            a["published"], a["title"] = iso(d), title
    return a


def chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i : i + n]


def main() -> int:
    setup_logging()
    cfg = load_config()
    store = Store(cfg.data_dir, cfg.state_dir)
    seen = store.load_seen()
    status = store.load_status()
    status.setdefault("sources", {})
    run_started = now_utc()
    exit_code = 0

    # 1. read every source ---------------------------------------------------------
    cutoff = run_started - timedelta(days=cfg.max_item_age_days)
    new_items, batch_ids = [], set()
    for src in cfg.sources:
        st = status["sources"].setdefault(src["id"], {"name": src["name"]})
        st["name"] = src["name"]
        try:
            items = fetch_source(src, cfg.fixtures_dir)
            st.update(ok=True, last_ok=iso(run_started), items=len(items), error=None)
        except Exception as e:  # noqa: BLE001 - one broken site must not stop the rest
            st.update(ok=False, last_error_at=iso(run_started), error=str(e)[:200])
            log.warning("source %s failed: %s", src["id"], e)
            continue
        fresh = [
            it for it in items
            if it["id"] not in seen and it["id"] not in batch_ids and parse_iso(it["published"]) >= cutoff
        ]
        batch_ids.update(it["id"] for it in fresh)
        new_items.extend(fresh)
        log.info("%-9s %2d items, %2d new", src["id"], len(items), len(fresh))

    status["last_run"] = iso(run_started)
    if not new_items:
        log.info("nothing new")
        status["last_run_new"] = 0
        store.save_status(status)
        return 0

    # 2. screen headlines in batches ------------------------------------------------
    ai = make_ai(cfg)
    relevant = []
    api_failed = False
    try:
        for batch in chunks(new_items, cfg.batch_size):
            try:
                results = ai.classify(batch)
            except Exception as e:  # noqa: BLE001
                log.error("classification failed, will retry these next run: %s", e)
                status["api_error"] = {"at": iso(run_started), "message": str(e)[:300]}
                api_failed = True  # reported once a day in the digest, not as a failed run every 30 min
                break
            for it in batch:
                r = results.get(it["id"])
                seen[it["id"]] = iso(run_started)  # paid for (or dropped by the model): don't redo
                if not r:
                    log.warning("model skipped item %s", it["id"])
                    continue
                if r.get("relevant") and int(r.get("importance", 0)) >= cfg.archive_min:
                    it.update(
                        category=r.get("category", "other"),
                        importance=int(r["importance"]),
                        title_en=r.get("title_en") or it["title"],
                        summary_en=r.get("summary_en") or it["snippet"],
                        why_it_matters="",
                        key_figures=[],
                        entities=[],
                    )
                    relevant.append(it)
        log.info("%d new headlines, %d relevant", len(new_items), len(relevant))
        if not api_failed:
            status.pop("api_error", None)

        # 3. read and analyse relevant articles ---------------------------------------
        recent_alerts = store.load_alerts()
        recent_titles = [a["title_en"] for a in recent_alerts]
        # stories from the last 48 h, so the AI can say "this is the same event as story X"
        recent_cut = run_started - timedelta(hours=48)
        recent_stories = [
            (a["id"], a["title_en"]) for a in store.load_articles()
            if parse_iso(a["collected"]) >= recent_cut and a["importance"] >= cfg.deep_min
        ][:150]
        known_ids = {i for i, _ in recent_stories}
        for it in relevant:
            if it["importance"] < cfg.deep_min:
                continue
            text = "" if cfg.fixtures_dir else fetch_article_text(it["url"], cfg.article_chars)
            try:
                a = ai.analyze(it, text, recent_titles, recent_stories)
            except Exception as e:  # noqa: BLE001 - keep the headline-level summary
                log.warning("analysis failed for %s: %s", it["url"], e)
                continue
            it.update(
                title_en=a.get("title_en") or it["title_en"],
                summary_en=a.get("summary_en") or it["summary_en"],
                why_it_matters=a.get("why_it_matters", ""),
                key_figures=a.get("key_figures", [])[:4],
                entities=a.get("entities", [])[:6],
                category=a.get("category", it["category"]),
                importance=int(a.get("importance", it["importance"])),
                full_text=bool(text),
            )
            it["_repeat"] = bool(a.get("repeat_of_recent_alert"))
            same = (a.get("same_event_as") or "").strip()
            if same in known_ids and same != it["id"]:
                it["same_event_as"] = same
            recent_stories.insert(0, (it["id"], it["title_en"]))  # later stories in this run can link to it
            known_ids.add(it["id"])

        # 4. save ------------------------------------------------------------------------
        keep = [it for it in relevant if it["importance"] >= cfg.archive_min]
        records = [{k: v for k, v in it.items() if not k.startswith("_")} for it in keep]
        html_ids = {s["id"] for s in cfg.sources if s["type"] == "html"}
        total = store.add_articles(records, cfg.archive_days, fix=lambda a: repair(a, html_ids))
        log.info("archive now holds %d stories", total)

        # 5. alerts ---------------------------------------------------------------------
        alert_cut = run_started - timedelta(hours=cfg.alert_max_age_hours)
        alerts = [
            it for it in keep
            if it["importance"] >= cfg.alert_min
            and not it.get("_repeat")
            and parse_iso(it["published"]) >= alert_cut
        ]
        if alerts:
            subject, html, text = render_alert(alerts, cfg.timezone, cfg.pages_url)
            try:
                send_email(cfg, subject, html, text, tag=f"alert-{run_started:%Y%m%d-%H%M}")
                recent_alerts.extend({"id": a["id"], "title_en": a["title_en"], "sent": iso(run_started)} for a in alerts)
                store.save_alerts(recent_alerts)
            except Exception as e:  # noqa: BLE001
                log.error("alert email failed: %s", e)
                status["last_email_error"] = f"{iso(run_started)}: {e}"[:300]
                exit_code = 2
    finally:
        store.save_seen(seen)
        status["last_run_new"] = len(new_items)
        status["last_run_relevant"] = len(relevant)
        status["usage_last_run"] = getattr(ai, "usage", {})
        store.save_status(status)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
