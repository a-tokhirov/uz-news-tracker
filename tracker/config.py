"""Loads settings, sources and the relevance brief; reads secrets from the environment."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

CATEGORIES = {  # internal key -> desk name shown on the page and in emails
    "macro_monetary": "Economy & Rates",
    "banking_capital_markets": "Banks & Markets",
    "fiscal_regulation": "Budget & Policy",
    "investment_ifis": "Deals & Investment",
    "infrastructure_energy": "Infrastructure & Energy",
    "corporates_privatization": "Companies & Privatization",
    "trade_industry": "Trade & Industry",
    "global_markets": "Global",
    "other": "Other",
}


@dataclass
class Config:
    timezone: str
    models: dict
    archive_min: int
    min_importance: int
    deep_min: int
    alert_min: int
    alert_max_age_hours: int
    batch_size: int
    max_item_age_days: int
    archive_days: int
    article_chars: int
    sources: list
    focus: str
    # secrets / environment
    anthropic_key: str | None = None
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465
    smtp_user: str | None = None
    smtp_password: str | None = None
    email_from: str | None = None
    email_to: list = field(default_factory=list)
    pages_url: str | None = None
    mock: bool = False
    fixtures_dir: Path | None = None
    # paths
    data_dir: Path = ROOT / "docs" / "data"
    state_dir: Path = ROOT / "state"
    out_dir: Path = ROOT / "out"

    @property
    def email_ready(self) -> bool:
        return bool(self.smtp_user and self.smtp_password and self.email_to)


def _pages_url_from_env() -> str | None:
    explicit = os.getenv("PAGES_URL")
    if explicit:
        return explicit.rstrip("/") + "/"
    repo = os.getenv("GITHUB_REPOSITORY")  # set automatically inside GitHub Actions
    if repo and "/" in repo:
        owner, name = repo.split("/", 1)
        return f"https://{owner.lower()}.github.io/{name}/"
    return None


def load_config() -> Config:
    settings = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    sources = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))["sources"]
    focus = (ROOT / "config" / "focus.md").read_text(encoding="utf-8")
    th = settings["thresholds"]

    mock = os.getenv("TRACKER_MOCK") == "1"
    fixtures = os.getenv("TRACKER_FIXTURES")
    smtp_user = os.getenv("SMTP_USER") or None
    cfg = Config(
        timezone=settings.get("timezone", "Asia/Tashkent"),
        models=settings["models"],
        archive_min=int(th.get("archive_min", th["min_importance"])),
        min_importance=int(th["min_importance"]),
        deep_min=int(th["deep_min"]),
        alert_min=int(th["alert_min"]),
        alert_max_age_hours=int(th["alert_max_age_hours"]),
        batch_size=int(settings.get("batch_size", 30)),
        max_item_age_days=int(settings.get("max_item_age_days", 3)),
        archive_days=int(settings.get("archive_days", 365)),
        article_chars=int(settings.get("article_chars", 6000)),
        sources=[s for s in sources if s.get("enabled", True)],
        focus=focus,
        anthropic_key=os.getenv("ANTHROPIC_API_KEY") or None,
        smtp_host=os.getenv("SMTP_HOST") or "smtp.gmail.com",
        smtp_port=int(os.getenv("SMTP_PORT") or 465),
        smtp_user=smtp_user,
        smtp_password=os.getenv("SMTP_PASSWORD") or None,
        email_from=os.getenv("EMAIL_FROM") or smtp_user,
        email_to=[a.strip() for a in (os.getenv("EMAIL_TO") or "").split(",") if a.strip()],
        pages_url=_pages_url_from_env(),
        mock=mock,
        fixtures_dir=Path(fixtures) if fixtures else None,
    )
    if os.getenv("TRACKER_DATA_DIR"):
        cfg.data_dir = Path(os.environ["TRACKER_DATA_DIR"])
    if os.getenv("TRACKER_STATE_DIR"):
        cfg.state_dir = Path(os.environ["TRACKER_STATE_DIR"])
    return cfg


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    for noisy in ("httpx", "urllib3", "trafilatura", "charset_normalizer"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
