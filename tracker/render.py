"""Builds the alert and digest emails.

Style: plain newsletter. White page, one narrow column, big bold headlines, thin rules between
sections, blue underlined links, and the source's facts set off as an indented grey quote.
Inline styles only, so it renders the same in Gmail, Outlook and phone mail apps.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

from .config import CATEGORIES
from .fetch import parse_iso

FONT = "'Helvetica Neue',Helvetica,Arial,sans-serif"
INK = "#222222"
GREY = "#555555"
MUTED = "#888888"
LINK = "#0000ee"
RULE = f'<hr style="border:none;border-top:1px solid #333333;margin:34px 0 26px;">'
P = f'style="font-size:18px;line-height:1.6;color:{INK};margin:0 0 18px;"'
H2 = f'style="font-family:{FONT};font-size:28px;line-height:1.2;font-weight:700;color:{INK};margin:0 0 6px;"'
H3 = f'style="font-family:{FONT};font-size:19px;font-weight:700;color:{INK};margin:22px 0 8px;"'
META = f'style="font-size:14px;color:{MUTED};margin:0 0 16px;"'
QUOTE = f'style="font-size:17px;line-height:1.6;color:{GREY};margin:0 0 18px 0;padding:0 0 0 40px;"'
A = f'style="color:{LINK};text-decoration:underline;"'


def local_time(iso_s: str, tz: str, fmt: str = "%d %b, %H:%M") -> str:
    return parse_iso(iso_s).astimezone(ZoneInfo(tz)).strftime(fmt)


def _page(kicker: str, title: str, body: str, footer: str) -> str:
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body style="margin:0;padding:0;background:#ffffff;">
<div style="max-width:660px;margin:0 auto;padding:36px 20px 48px;font-family:{FONT};color:{INK};">
<div style="text-align:center;">
<div style="font-size:13px;letter-spacing:.14em;text-transform:uppercase;color:{GREY};font-weight:700;">{escape(kicker)}</div>
<div style="font-size:46px;line-height:1.05;font-weight:800;letter-spacing:-.02em;margin:10px 0 0;">{escape(title)}</div>
</div>
{RULE}
{body}
{RULE}
<p style="font-size:14px;line-height:1.6;color:{MUTED};margin:0;">{footer}</p>
</div></body></html>"""


def _meta(a: dict, tz: str) -> str:
    return (
        f"<p {META}>{escape(CATEGORIES.get(a['category'], ''))} · {local_time(a['published'], tz)} · "
        f"importance {a['importance']}/10</p>"
    )


def _story(a: dict, tz: str, headline: str | None = None, take: str | None = None, also: list | None = None) -> str:
    """One story, newsletter style: headline, 'Source reports:', grey quote, then the take."""
    src = f'<a href="{escape(a["url"])}" {A}>{escape(a["source_name"])}</a>'
    if also:  # one link per outlet, not one per article
        seen = {a["source_name"]}
        also = [x for x in also if not (x["source_name"] in seen or seen.add(x["source_name"]))]
    if also:
        src += " (also " + ", ".join(f'<a href="{escape(x["url"])}" {A}>{escape(x["source_name"])}</a>' for x in also) + ")"
    figs = ""
    if a.get("key_figures"):
        figs = f'<p {META}>Key figures: {escape(" · ".join(a["key_figures"]))}</p>'
    comment = take or a.get("why_it_matters") or ""
    return (
        f"<h2 {H2}>{escape(headline or a['title_en'])}</h2>{_meta(a, tz)}"
        f"<p {P}>{src} reports:</p>"
        f"<p {QUOTE}>{escape(a['summary_en'])}</p>"
        + (f"<p {P}>{escape(comment)}</p>" if comment else "")
        + figs
    )


def _footer(pages_url: str | None, extra: str) -> str:
    archive = f'<a href="{escape(pages_url)}" {A}>Full archive</a>. ' if pages_url else ""
    return f"{archive}{extra} Importance is scored 1-10 for an investor in Uzbekistan."


def render_alert(items: list[dict], tz: str, pages_url: str | None) -> tuple[str, str, str]:
    items = sorted(items, key=lambda a: -a["importance"])
    lead = items[0]
    subject = f"Alert: {lead['title_en']}" + (f" (+{len(items) - 1} more)" if len(items) > 1 else "")
    body = RULE.join(_story(a, tz) for a in items)
    when = datetime.now(ZoneInfo(tz)).strftime("%d %b, %H:%M")
    html = _page(f"Alert · {when}", "Uzbekistan Economy", body,
                 _footer(pages_url, "Alerts go out for stories scored 8 or higher."))
    text = "\n\n".join(
        f"{a['title_en']}\n{a['source_name']} reports: {a['summary_en']}\n{a.get('why_it_matters', '')}\n{a['url']}"
        for a in items
    )
    return subject, html, text


def render_digest(digest: dict | None, articles: list[dict], date_label: str, tz: str, pages_url: str | None,
                  warning: str | None = None):
    kicker = f"Daily digest · {date_label}"
    subject = f"Uzbekistan Economy: {date_label}"
    if not articles:
        body = f"<p {P}>Nothing relevant to the economy, markets or infrastructure in the last 24 hours.</p>"
        if warning:
            body = f'<p style="font-size:16px;line-height:1.5;color:#8a1c1c;background:#fdecea;padding:12px 14px;margin:0 0 22px;">&#9888; {escape(warning)}</p>' + body
        return subject + " (quiet day)", _page(kicker, "Uzbekistan Economy", body, _footer(pages_url, "")), \
            "No relevant stories in the last 24 hours."

    by_id = {a["id"]: a for a in articles}
    sections, text, used = [], [], set()
    banner = ""
    if warning:
        banner = (f'<p style="font-size:16px;line-height:1.5;color:#8a1c1c;background:#fdecea;'
                  f'padding:12px 14px;margin:0 0 22px;">&#9888; {escape(warning)}</p>')
        text.append("WARNING: " + warning)

    if digest and digest.get("day_in_brief"):
        sections.append(f"<h2 {H2}>Today</h2><p {P}>{escape(digest['day_in_brief'])}</p>")
        text.append(digest["day_in_brief"])

    numbers = (digest or {}).get("numbers") or []
    if numbers:
        rows = "".join(
            f'<tr><td style="padding:7px 14px 7px 0;font-size:19px;font-weight:800;white-space:nowrap;vertical-align:top;'
            f'color:{INK};border-bottom:1px solid #e5e5e5;">{escape(n.get("figure", ""))}</td>'
            f'<td style="padding:7px 0;font-size:16px;line-height:1.45;color:{GREY};border-bottom:1px solid #e5e5e5;">'
            f'{escape(n.get("meaning", ""))}</td></tr>'
            for n in numbers
        )
        sections.append(f'<h2 {H2}>Numbers of the day</h2><table style="border-collapse:collapse;width:100%;margin-top:8px;">{rows}</table>')
        text.append("Numbers: " + "; ".join(f"{n.get('figure')} {n.get('meaning')}" for n in numbers))

    top = (digest or {}).get("top_stories") or [
        {"id": a["id"]} for a in sorted(articles, key=lambda a: -a["importance"])[:7]
    ]
    for t in top:
        a = by_id.get(t.get("id"))
        if not a:
            continue
        also = [by_id[i] for i in t.get("also_ids", []) if i in by_id and i != a["id"]]
        used.add(a["id"])
        used.update(x["id"] for x in also)
        sections.append(_story(a, tz, headline=t.get("headline"), take=t.get("take"), also=also))
        text.append(f"{t.get('headline') or a['title_en']}\n{t.get('take') or a['summary_en']}\n{a['url']}")

    watch = (digest or {}).get("watch") or []
    if watch:
        lis = "".join(f'<li style="margin:0 0 8px;">{escape(w)}</li>' for w in watch)
        sections.append(f'<h2 {H2}>What to watch</h2><ul style="font-size:18px;line-height:1.6;padding-left:28px;margin:12px 0 0;">{lis}</ul>')
        text.append("What to watch: " + "; ".join(watch))

    rest = [a for a in articles if a["id"] not in used]
    if rest:
        groups = defaultdict(list)
        for a in rest:
            groups[a["category"]].append(a)
        parts = [f"<h2 {H2}>Everything else</h2>"]
        for cat in CATEGORIES:
            if cat not in groups:
                continue
            lis = "".join(
                f'<li style="margin:0 0 14px;"><a href="{escape(a["url"])}" {A}>{escape(a["title_en"])}</a>'
                f' <span style="color:{MUTED};font-size:14px;">{escape(a["source_name"])} · {a["importance"]}/10</span>'
                f'<div style="font-size:15px;line-height:1.5;color:{GREY};margin-top:3px;">{escape(a["summary_en"])}</div></li>'
                for a in sorted(groups[cat], key=lambda a: -a["importance"])
            )
            parts.append(f'<h3 {H3}>{escape(CATEGORIES[cat])}</h3><ul style="font-size:17px;line-height:1.5;padding-left:28px;margin:0;">{lis}</ul>')
            text.extend(f"- {a['title_en']} ({a['source_name']}) {a['url']}" for a in groups[cat])
        sections.append("".join(parts))

    html = _page(kicker, "Uzbekistan Economy", banner + RULE.join(sections),
                 _footer(pages_url, f"{len(articles)} relevant stories in the last 24 hours."))
    return subject, html, "\n\n".join(text)


def today_label(tz: str) -> str:
    return datetime.now(ZoneInfo(tz)).strftime("%a %d %b %Y")
