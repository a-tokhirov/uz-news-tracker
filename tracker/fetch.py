"""Reads news sources (RSS feeds and plain HTML listing pages) and article text."""
from __future__ import annotations

import hashlib
import html
import logging
import re
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import feedparser
import requests

log = logging.getLogger("fetch")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
_session = requests.Session()
_session.headers.update(
    {"User-Agent": UA, "Accept-Language": "ru,uz;q=0.9,en;q=0.8"}
)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    query = [(k, v) for k, v in parse_qsl(parts.query) if not k.lower().startswith("utm_")]
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(("https", host, path, urlencode(query), ""))


def strip_tracking(url: str) -> str:
    """Drop utm_* parameters but otherwise keep the link exactly as published."""
    parts = urlsplit(url.strip())
    query = [(k, v) for k, v in parse_qsl(parts.query) if not k.lower().startswith("utm_")]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def item_id(url: str) -> str:
    return hashlib.sha1(normalize_url(url).encode("utf-8")).hexdigest()[:16]


def clean_text(s: str | None, limit: int | None = None) -> str:
    s = s or ""
    for _ in range(2):  # some feeds double-escape their HTML
        s = html.unescape(s)
        s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if limit and len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0] + "…"
    return s


def http_get(url: str, timeout: int = 25, tries: int = 2) -> bytes:
    last = None
    for attempt in range(tries):
        try:
            r = _session.get(url, timeout=timeout)
            r.raise_for_status()
            return r.content
        except requests.RequestException as e:
            last = e
            time.sleep(2 * (attempt + 1))
    raise last  # type: ignore[misc]


def _read_source_bytes(src: dict, fixtures_dir: Path | None) -> bytes:
    if fixtures_dir:
        for ext in ("xml", "html"):
            p = fixtures_dir / f"{src['id']}.{ext}"
            if p.exists():
                return p.read_bytes()
        raise FileNotFoundError(f"no fixture for {src['id']}")
    return http_get(src["url"])


def _make_item(src: dict, url: str, title: str, snippet: str, published: datetime | None) -> dict:
    fetched = now_utc()
    return {
        "id": item_id(url),
        "url": strip_tracking(url),
        "source": src["id"],
        "source_name": src["name"],
        "lang": src.get("lang", "ru"),
        "title": clean_text(title, 300),
        "snippet": clean_text(snippet, 400),
        "published": iso(published or fetched),
        "collected": iso(fetched),
    }


def _parse_rss(src: dict, raw: bytes) -> list[dict]:
    feed = feedparser.parse(raw)
    if feed.bozo and not feed.entries:
        raise ValueError(f"unreadable feed: {feed.bozo_exception}")
    items = []
    for e in feed.entries:
        link = e.get("link")
        title = e.get("title")
        if not link or not title:
            continue
        t = e.get("published_parsed") or e.get("updated_parsed")
        published = datetime(*t[:6], tzinfo=timezone.utc) if t else None
        if published and published > now_utc():  # bad clocks on some sites
            published = now_utc()
        snippet = e.get("summary") or e.get("description") or ""
        items.append(_make_item(src, link, title, snippet, published))
    return items


class _LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join(self._text)))
            self._href = None


_MONTHS = {
    # Russian, Uzbek (Latin) and English month abbreviations -> month number
    "янв": 1, "фев": 2, "мар": 3, "апр": 4, "мая": 5, "май": 5, "июн": 6, "июл": 7,
    "авг": 8, "сен": 9, "окт": 10, "ноя": 11, "дек": 12,
    "yan": 1, "fev": 2, "iyn": 6, "iyl": 7, "avg": 8, "noy": 11, "dek": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7,
    "aug": 8, "sep": 9, "oct": 10, "okt": 10, "nov": 11, "dec": 12,
}
_DATE_IN_TEXT = re.compile(r"(\d{1,2})\s+([A-Za-zА-Яа-яЁё]{3,})\.?,?\s+(\d{4})")


def _date_from_text(text: str) -> tuple[datetime | None, str]:
    """Find a date like '26 окт 2026' in link text. Returns (date, text without the date)."""
    m = None
    for m in _DATE_IN_TEXT.finditer(text):
        pass  # keep the last match: listing pages put the date after the title
    if not m:
        return None, text
    month = _MONTHS.get(m.group(2)[:3].lower())
    if not month:
        return None, text
    try:
        d = datetime(int(m.group(3)), month, int(m.group(1)), 12, 0, tzinfo=timezone.utc)
    except ValueError:
        return None, text
    stripped = (text[: m.start()] + text[m.end():]).strip(" ·|-—")
    return d, stripped


def _parse_html(src: dict, raw: bytes) -> list[dict]:
    parser = _LinkParser()
    parser.feed(raw.decode("utf-8", errors="replace"))
    pattern = re.compile(src["link_pattern"])
    seen, items = set(), []
    for href, text in parser.links:
        if not href:
            continue
        full = urljoin(src["url"], href)
        if not pattern.search(urlsplit(full).path):
            continue
        published, title = _date_from_text(clean_text(text))
        if len(title) < 15 or full in seen:
            continue
        seen.add(full)
        items.append(_make_item(src, full, title, "", published))
        if len(items) >= 25:
            break
    return items


def fetch_source(src: dict, fixtures_dir: Path | None = None) -> list[dict]:
    raw = _read_source_bytes(src, fixtures_dir)
    if src["type"] == "rss":
        return _parse_rss(src, raw)
    if src["type"] == "html":
        return _parse_html(src, raw)
    raise ValueError(f"unknown source type {src['type']}")


def fetch_article_text(url: str, max_chars: int) -> str:
    """Full article text, or '' if the page can't be read."""
    try:
        import trafilatura

        raw = http_get(url, timeout=20, tries=1)
        text = trafilatura.extract(
            raw.decode("utf-8", errors="replace"),
            include_comments=False,
            include_tables=True,
            favor_precision=True,
        )
        return (text or "")[:max_chars]
    except Exception as e:  # noqa: BLE001 - article text is a nice-to-have
        log.info("could not read article %s: %s", url, e)
        return ""
