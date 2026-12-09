"""Offline end-to-end test: fake feeds + keyword stand-in for the AI, no network, no API key.

Run:  python tests/test_offline.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

NOW = datetime.now(timezone.utc)

FEEDS = {
    "gazeta": [
        ("Синдаров победил Гукеша в свой день рождения", "Шахматы, матч за корону.", 1),
        ("В Узбекистане одобрили закон о долевом строительстве", "Деньги покупателей защитят эскроу-счета.", 2),
    ],
    "spot": [
        ("Объем золотовалютных резервов Узбекистана впервые за год упал ниже $60 млрд", "ЦБ опубликовал данные за ноябрь.", 1),
        ("С 2027 года все фермеры смогут получить бухгалтерские услуги бесплатно", "Новая программа.", 3),
        ("Tesla и SpaceX прекратили переговоры о слиянии", "Разногласия в цене.", 4),
    ],
    "kun": [
        ("Kiberfiribgarlar soxta xabarlar tarqatayotgani aniqlandi", "Kiberxavfsizlik.", 1),
    ],
    "uzdaily": [
        ("Gold heads towards $3,800 as copper tries to recover", "Metals markets.", 1),
        ("New Tashkent stadium cost rises to US$150 million", "Construction budget.", 2),
        ("Old story from last week about investment", "Should be filtered by age.", 24 * 6),
    ],
    "review": [("Активность на рынке недвижимости Узбекистана растёт", "Сделки растут.", 5)],
    "podrobno": [
        ("Бюджет на следующий год. Какие министерства получат больше всего денег?", "Бюджет 2027.", 1),
        ("В Узбекистане одобрили закон о долевом строительстве", "Дубль другого издания.", 2),
    ],
    "kursiv": [
        ("EBRD extends $100 million loan to Uzbek bank for SME lending", "Investment news.", 2),
        ("World Chess Championship: Gukesh must beat Sindarov twice", "Chess.", 1),
    ],
    "uza": [("Представители Узбекистана избраны в Азиатский гимнастический союз", "Спорт.", 2)],
}

CBU_HTML = """<html><body>
<a href="/ru/press_center/news/4793091/">Центральный банк выдал первую лицензию на исламскую банковскую деятельность</a>
<a href="/ru/press_center/news/4777415/">Информация Центрального банка о ставке</a>
<a href="/ru/about/">О банке</a>
</body></html>"""


def rss(source: str, entries) -> str:
    items = []
    for i, (title, desc, hours_ago) in enumerate(entries):
        pub = format_datetime(NOW - timedelta(hours=hours_ago))
        items.append(
            f"<item><title><![CDATA[{title}]]></title>"
            f"<link>https://www.{source}.uz/ru/2026/12/09/story-{i}/?utm_source=rss</link>"
            f"<description><![CDATA[<p>{desc}</p>]]></description><pubDate>{pub}</pubDate></item>"
        )
    return f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>{source}</title>{"".join(items)}</channel></rss>'


def run(script: str, env: dict) -> subprocess.CompletedProcess:
    p = subprocess.run([sys.executable, script], cwd=ROOT, env=env, capture_output=True, text=True)
    print(p.stderr[-3000:])
    return p


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="tracker-test-"))
    fx = tmp / "fixtures"
    fx.mkdir()
    for src, entries in FEEDS.items():
        (fx / f"{src}.xml").write_text(rss(src, entries), encoding="utf-8")
    (fx / "cbu.html").write_text(CBU_HTML, encoding="utf-8")

    env = dict(
        os.environ,
        TRACKER_MOCK="1",
        TRACKER_FIXTURES=str(fx),
        TRACKER_DATA_DIR=str(tmp / "data"),
        TRACKER_STATE_DIR=str(tmp / "state"),
    )

    p = run("collect.py", env)
    assert p.returncode == 0, "collect failed"
    articles = json.loads((tmp / "data" / "articles.json").read_text())
    titles = [a["title"] for a in articles]
    print(f"\n{len(articles)} relevant stories saved")
    assert any("резервов" in t for t in titles), "reserves story missing"
    assert not any("Синдаров" in t for t in titles), "chess story should be dropped"
    assert not any("Old story" in t for t in titles), "old story should be filtered by age"
    assert all("utm_" not in a["url"] for a in articles), "tracking parameters should be stripped"
    assert any(a["source"] == "kursiv" for a in articles), "Kursiv source not parsed"
    assert any(a["source"] == "cbu" for a in articles), "CBU html source not parsed"

    seen_before = json.loads((tmp / "state" / "seen.json").read_text())
    p = run("collect.py", env)  # second run: nothing new
    assert p.returncode == 0
    assert "nothing new" in p.stderr, "second run should find nothing new"
    assert json.loads((tmp / "state" / "seen.json").read_text()).keys() == seen_before.keys()

    status = json.loads((tmp / "data" / "status.json").read_text())
    assert all(s["ok"] for s in status["sources"].values()), status

    p = run("digest.py", env)
    assert p.returncode == 0, "digest failed"
    digests = json.loads((tmp / "data" / "digests.json").read_text())
    assert digests and digests[0]["count"] == len(articles)

    # a second scheduled run the same morning must not send again
    p = run("digest.py", env)
    assert p.returncode == 0 and "already sent" in p.stderr, "second digest run should skip"
    # a manual run always sends
    p = run("digest.py", dict(env, FORCE_DIGEST="true"))
    assert p.returncode == 0 and "already sent" not in p.stderr, "forced digest should send"

    # when the AI credit has run out, the digest carries a warning
    st = json.loads((tmp / "data" / "status.json").read_text())
    st["api_error"] = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "message": "Your credit balance is too low to access the Anthropic API."}
    (tmp / "data" / "status.json").write_text(json.dumps(st))
    for f in (ROOT / "out").glob("digest-*.html"):
        f.unlink()
    p = run("digest.py", dict(env, FORCE_DIGEST="true"))
    html = next((ROOT / "out").glob("digest-*.html")).read_text()
    assert "credit has run out" in html, "credit warning missing from digest"
    assert "Full archive" not in html, "emails should no longer link to a web page"

    out = ROOT / "out"
    emails = sorted(out.glob("*.html"))
    print("emails written:", [e.name for e in emails])
    assert any(e.name.startswith("digest-") for e in emails)
    assert any(e.name.startswith("alert-") for e in emails), "expected an alert for the $60bn reserves story"
    print(f"\nALL CHECKS PASSED. Test data in {tmp}")


if __name__ == "__main__":
    main()
