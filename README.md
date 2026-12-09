# Uzbekistan News Tracker

Reads Uzbek news sites every 30 minutes. An AI step drops the noise, translates and summarises
the economic, financial and infrastructure stories in English, and scores each one 1–10 for
importance to an investor. Output:

- **Instant email alert** for stories scored 8 or higher (CBU rate decisions, Eurobonds, IPOs,
  big privatisations and PPP/IFI deals, sovereign rating actions)
- **Daily digest email** at about 08:00 Tashkent time: the day in brief, the top stories with
  what each one means, what to watch, and everything else grouped by sector
- **Web archive** (GitHub Pages) with every relevant story, searchable and filterable

**Sources:** Gazeta.uz, Spot.uz, Kun.uz, UzDaily, Review.uz, Podrobno.uz, Kursiv Uzbekistan, UzA
and the CBU press page. Daryo.uz is switched off because it has no feed and builds its pages with JavaScript.

## How it works

```
every 30 min (GitHub Actions)
  read RSS feeds ──► new headlines only ──► Haiku screens them (relevant? category? score 1-10)
                                              │
                                   relevant (score ≥ 5)
                                              ▼
                        read full article ──► Haiku writes English summary + "why it matters"
                                              │
                      save to docs/data/articles.json ──► web archive
                      score ≥ 8 and < 6 h old ──► alert email (skips repeats of recent alerts)

every day ~08:00 Tashkent
  last 24 h of stories ──► Sonnet writes the digest ──► email + archive
```

## Cost

| Item | Cost |
|---|---|
| GitHub Actions + Pages | Free (needs a **public** repository) |
| Claude API | About **$2–4 a month**: ~300 headlines a day screened and ~80 articles read by Haiku 5.5, plus one Sonnet 5.5 digest a day |
| Email (Gmail) | Free |

The API is prepaid: $5 of credit lasts about 1.5–2 months. Each run's token use is recorded in
`docs/data/status.json` (`usage_last_run`).

Why the repository has to be public: on a private repo, GitHub's free plan gives 2,000 Actions
minutes a month, and this needs about 2,200 (48 runs × ~1.5 min × 30 days). GitHub Pages also
requires a paid plan for private repos. Nothing secret lives in the repository: the API key and
email password are stored as encrypted GitHub secrets. Don't put personal details in
`config/focus.md`, because anyone can read it.

---

## Setup (about 20 minutes)

### 1. Get an Anthropic API key
1. Go to <https://console.anthropic.com> and sign up.
2. **Billing** → add $5 of credit.
3. **API keys** → **Create key** → copy it (it starts with `sk-ant-`).

### 2. Create a Gmail app password (used to *send* the emails)
The emails can go **to** any address, including Outlook. Gmail is used only as the sender, because
Outlook.com has been phasing out password logins for scripts, so it will likely fail as a sender.

1. Google Account → **Security** → turn on **2-Step Verification** if it's off.
2. Open <https://myaccount.google.com/apppasswords> → name it `news tracker` → **Create**.
3. Copy the 16-character password (spaces don't matter).

### 3. Create the GitHub repository
1. Sign up at <https://github.com> if needed → **New repository** → name `uz-news-tracker`
   → **Public** → **Create repository**.
2. Click **uploading an existing file**, drag in **everything** from this folder, then **Commit changes**.
   - ⚠️ The `.github` folder is hidden on Mac. In Finder press **Cmd + Shift + .** to show it
     before dragging. Without it nothing runs. Check that `.github/workflows/collect.yml` exists in
     the repo afterwards.

### 4. Add the secrets
Repository → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**,
once for each:

| Name | Value |
|---|---|
| `ANTHROPIC_API_KEY` | the key from step 1 |
| `SMTP_USER` | your Gmail address, e.g. `yourname@gmail.com` |
| `SMTP_PASSWORD` | the 16-character app password from step 2 |
| `EMAIL_TO` | where the emails go, e.g. `a.tokhirov@outlook.com` (comma-separate several) |

### 5. Turn on the web archive
Repository → **Settings** → **Pages** → **Source: GitHub Actions**.

### 6. Start it
1. **Actions** tab → if asked, click **I understand my workflows, go ahead and enable them**.
2. Click **Collect news** → **Run workflow**. Wait 1–3 minutes for the green tick.
3. Click **Daily digest** → **Run workflow** to get a test digest email straight away.
4. The archive is at `https://YOUR-GITHUB-USERNAME.github.io/uz-news-tracker/`

From then on it runs by itself every 30 minutes, day and night.

---

## Changing what it does

All of these can be edited on github.com (open the file → pencil icon → **Commit changes**).
Changes apply from the next run.

| To change… | Edit |
|---|---|
| What counts as relevant, the importance scale, the watchlist of companies | `config/focus.md` (plain English) |
| Alert threshold, digest model, how strict the filter is | `config/settings.yaml` |
| Add or remove news sites | `config/sources.yaml` |
| Digest time | `cron` line in `.github/workflows/digest.yml` (times are in UTC; Tashkent = UTC+5) |

Common tweaks:
- **Too many alerts:** raise `alert_min` from 8 to 9. **No alerts at all:** set it to 11.
- **Archive too noisy:** raise `min_importance` from 5 to 6.
- **Adding a site:** find its RSS feed (usually `/rss` or `/feed`), check it opens in a browser,
  and copy an existing block in `sources.yaml`.

## When something breaks

- **GitHub emails you that a run failed:** open the run in the **Actions** tab and read the red step.
  - `ANTHROPIC_API_KEY is not set` or `authentication_error` → check the secret.
  - `credit balance is too low` → top up at console.anthropic.com.
  - `Username and Password not accepted` → redo the Gmail app password.
- **A site stops working:** the archive header shows "N sources failing"; click it to see which one
  and the error. Sites change their feeds now and then, and some block foreign servers. One broken
  source never stops the others.
- **The schedule stopped:** GitHub pauses scheduled workflows on repos with no activity for 60 days.
  The tracker commits data every run, which should count as activity. If GitHub ever emails that the
  workflow was disabled, re-enable it in the **Actions** tab.
- **Runs come late:** GitHub's scheduler often runs jobs 5–20 minutes late at busy times. That's
  normal and doesn't lose anything, because each run picks up everything new since the last one.

## Testing locally (optional)

```bash
pip install -r requirements.txt
python tests/test_offline.py          # fake feeds + fake AI: no internet, no API key, no cost
```

To do a real run on your own computer, set the same environment variables as the secrets above
and run `python collect.py`, then `python digest.py`. Without email secrets, the emails are written
to `out/` instead of being sent.
