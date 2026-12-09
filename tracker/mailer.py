"""Sends email over SMTP (Gmail with an app password by default)."""
from __future__ import annotations

import logging
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from .config import Config

log = logging.getLogger("mail")


def send_email(cfg: Config, subject: str, html_body: str, text_body: str, tag: str) -> None:
    """Send, or in mock mode write the email to out/ instead."""
    if cfg.mock or not cfg.email_ready:
        cfg.out_dir.mkdir(parents=True, exist_ok=True)
        path = cfg.out_dir / f"{tag}.html"
        path.write_text(html_body, encoding="utf-8")
        why = "mock mode" if cfg.mock else "email secrets not set"
        log.warning("not sending email (%s); wrote %s", why, path)
        return

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr(("Uzbekistan News Tracker", cfg.email_from))
    msg["To"] = ", ".join(cfg.email_to)
    msg["Message-ID"] = make_msgid(domain="uz-news-tracker")
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    context = ssl.create_default_context()
    last = None
    for attempt in range(1, 4):  # up to 3 tries: 0 s, 20 s, 60 s
        try:
            if cfg.smtp_port == 465:
                with smtplib.SMTP_SSL(cfg.smtp_host, cfg.smtp_port, context=context, timeout=60) as s:
                    s.login(cfg.smtp_user, cfg.smtp_password)
                    s.send_message(msg)
            else:
                with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=60) as s:
                    s.starttls(context=context)
                    s.login(cfg.smtp_user, cfg.smtp_password)
                    s.send_message(msg)
            log.info("sent '%s' to %s", subject, ", ".join(cfg.email_to))
            return
        except smtplib.SMTPAuthenticationError:
            raise  # wrong password: retrying won't help
        except Exception as e:  # noqa: BLE001
            last = e
            log.warning("send attempt %d failed: %s", attempt, e)
            if attempt < 3:
                time.sleep(20 if attempt == 1 else 60)
    raise last  # type: ignore[misc]
