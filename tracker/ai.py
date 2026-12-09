"""The AI layer: classify headlines, analyse full articles, write the daily digest.

All three calls force the model to answer through a tool with a JSON schema, so the
output is always machine-readable.
"""
from __future__ import annotations

import json
import logging
import re

from .config import CATEGORIES, Config

log = logging.getLogger("ai")

CATEGORY_KEYS = list(CATEGORIES.keys())

# --------------------------------------------------------------------------- schemas
CLASSIFY_TOOL = {
    "name": "record_classifications",
    "description": "Record a relevance decision for EVERY news item provided, in the same order.",
    "input_schema": {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "relevant": {"type": "boolean"},
                        "category": {"type": "string", "enum": CATEGORY_KEYS},
                        "importance": {"type": "integer", "minimum": 1, "maximum": 10},
                        "title_en": {
                            "type": "string",
                            "description": "Plain English headline. Only when relevant.",
                        },
                        "summary_en": {
                            "type": "string",
                            "description": "One factual English sentence from the title and snippet. Only when relevant.",
                        },
                    },
                    "required": ["id", "relevant", "category", "importance"],
                },
            }
        },
        "required": ["items"],
    },
}

ANALYZE_TOOL = {
    "name": "record_analysis",
    "description": "Record the analysis of one news article.",
    "input_schema": {
        "type": "object",
        "properties": {
            "title_en": {"type": "string", "description": "Clear, specific English headline, at most 14 words."},
            "summary_en": {
                "type": "string",
                "description": "2-3 sentences, at most 70 words: what happened, with the key numbers, parties and dates.",
            },
            "why_it_matters": {
                "type": "string",
                "description": "One or two sentences, at most 50 words, on the consequence for investors, deal flow, "
                "rates, valuations or the sector. Concrete, no filler. Empty string if there is none.",
            },
            "key_figures": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Up to 4 key figures, e.g. '$350m loan', 'rate cut to 13.5%'.",
            },
            "entities": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Companies, banks, government bodies and investors that the story is about (max 6). "
                "Use short standard names (e.g. 'Ministry of Economy and Finance', 'CBU', 'EBRD'). "
                "Never list the news outlet that published the story.",
            },
            "category": {"type": "string", "enum": CATEGORY_KEYS},
            "importance": {"type": "integer", "minimum": 1, "maximum": 10},
            "repeat_of_recent_alert": {
                "type": "boolean",
                "description": "True if this story reports the same event as one of the recent alerts listed.",
            },
            "same_event_as": {
                "type": "string",
                "description": "If one of the recent archive stories listed reports the SAME event or announcement "
                "(not merely the same topic), its id. Otherwise an empty string.",
            },
        },
        "required": [
            "title_en", "summary_en", "why_it_matters", "key_figures",
            "entities", "category", "importance", "repeat_of_recent_alert", "same_event_as",
        ],
    },
}

DIGEST_TOOL = {
    "name": "record_digest",
    "description": "Record the daily digest.",
    "input_schema": {
        "type": "object",
        "properties": {
            "day_in_brief": {
                "type": "string",
                "description": "6-8 sentences (120-180 words): the day's economic and financial picture for Uzbekistan. "
                "Lead with what matters most, connect related stories (e.g. budget, debt and reserves), and end "
                "with what it means for investors. No filler.",
            },
            "top_stories": {
                "type": "array",
                "maxItems": 8,
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "description": "id of the best article for this story"},
                        "also_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "ids of other articles covering the same event",
                        },
                        "headline": {"type": "string"},
                        "take": {
                            "type": "string",
                            "description": "3-4 sentences (60-90 words): what happened with the key numbers, the context "
                            "(why now, what came before), who gains or loses, and what it means for investors, "
                            "deal flow or the sector.",
                        },
                    },
                    "required": ["id", "headline", "take"],
                },
            },
            "numbers": {
                "type": "array",
                "maxItems": 8,
                "items": {
                    "type": "object",
                    "properties": {
                        "figure": {"type": "string", "description": "the number, e.g. '$58.7bn', '2.7% of GDP'"},
                        "meaning": {"type": "string", "description": "what it is, in under 15 words"},
                    },
                    "required": ["figure", "meaning"],
                },
                "description": "5-8 key figures from today's stories, most important first.",
            },
            "watch": {
                "type": "array",
                "maxItems": 5,
                "items": {"type": "string"},
                "description": "Up to 5 items (one sentence each) worth watching next: pending decisions, upcoming data, "
                "open questions raised by today's news.",
            },
        },
        "required": ["day_in_brief", "top_stories", "numbers", "watch"],
    },
}

CLASSIFY_RULES = """You screen Uzbek, Russian and English news headlines for the reader described above.
For each item decide whether it is relevant, pick one category, and score importance 1-10 using the scale.
relevant=true for ANY story with a real economic, financial, business or infrastructure angle for Uzbekistan,
even a minor one (minor ones simply get a low score of 3-4). relevant=false only for stories with no such angle
(sport, culture, crime, accidents, general politics): give those category "other", importance 1-2, and leave
title_en/summary_en out.
Relevant items: write title_en (plain English headline) and summary_en (one factual sentence).
Do not invent facts that are not in the title or snippet. Return every id you were given."""

ANALYZE_RULES = """You analyse one news article for the reader described above.
Write in plain, precise English. Use only facts in the article; keep numbers, currencies and dates exact.
Re-score importance with the scale now that you have the full text.
why_it_matters must be specific (who gains or loses, effect on rates, funding, valuations, deal pipeline);
if the story has no real consequence, say so briefly or leave it empty."""

DIGEST_RULES = """You write the daily morning digest for the reader described above from the stories
collected in the last 24 hours. Merge stories that cover the same event (list the extra ids in also_ids).
Pick 5 to 8 top stories (fewer on a quiet day), ordered by importance to an investor. Be direct; no filler, no hype,
no generic statements. Use only facts from the stories given."""


def _system(cfg: Config, rules: str) -> str:
    return f"{cfg.focus}\n\n---\n\n{rules}"


_LEAK_SPLIT = re.compile(r'</parameter>\s*<parameter name="([a-z_]+)">', re.I)
_LEAK_TAG = re.compile(r"</?(parameter|invoke|antml)[^>]*>", re.I)


def clean_tool_output(d):
    """Occasionally the model spills its own markup into a text field, e.g.
    summary_en = 'Facts...</parameter> <parameter name="why_it_matters">Comment...'.
    Move each spilled part into the field it names (if that field is empty) and strip the tags."""
    if isinstance(d, list):
        return [clean_tool_output(x) for x in d]
    if not isinstance(d, dict):
        return d
    out = dict(d)
    for key, val in d.items():
        if isinstance(val, str) and "parameter" in val:
            parts = _LEAK_SPLIT.split(val)  # [own text, name1, text1, name2, text2, ...]
            out[key] = parts[0]
            for name, text in zip(parts[1::2], parts[2::2]):
                if name in out and not out.get(name):
                    out[name] = text
        elif isinstance(val, (dict, list)):
            out[key] = clean_tool_output(val)
    for key, val in out.items():
        if isinstance(val, str):
            out[key] = _LEAK_TAG.sub("", val).strip()
        elif isinstance(val, list):
            out[key] = [_LEAK_TAG.sub("", v).strip() if isinstance(v, str) else v for v in val]
    return out


# --------------------------------------------------------------------------- real client
class ClaudeAI:
    def __init__(self, cfg: Config):
        import anthropic

        if not cfg.anthropic_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set")
        self.cfg = cfg
        self.client = anthropic.Anthropic(api_key=cfg.anthropic_key, max_retries=4, timeout=120)
        self.usage = {"input_tokens": 0, "output_tokens": 0}

    def _call(self, model: str, system: str, tool: dict, user: str, max_tokens: int) -> dict:
        import anthropic

        args = dict(model=model, max_tokens=max_tokens, tools=[tool], messages=[{"role": "user", "content": user}])
        try:
            resp = self.client.messages.create(
                system=system, tool_choice={"type": "tool", "name": tool["name"]}, **args
            )
        except anthropic.BadRequestError as e:
            # Some models (e.g. Sonnet 5.5) don't accept a forced tool choice. Ask instead.
            if "tool_choice" not in str(e):
                raise
            resp = self.client.messages.create(
                system=system + f"\n\nAnswer ONLY by calling the {tool['name']} tool. Do not reply in plain text.",
                tool_choice={"type": "auto"},
                **args,
            )
        self.usage["input_tokens"] += resp.usage.input_tokens
        self.usage["output_tokens"] += resp.usage.output_tokens
        for block in resp.content:
            if block.type == "tool_use":
                return clean_tool_output(block.input)
        raise RuntimeError(f"model returned no tool call (stop_reason={resp.stop_reason})")

    def classify(self, items: list[dict]) -> dict[str, dict]:
        lines = [
            json.dumps(
                {"id": it["id"], "source": it["source_name"], "title": it["title"], "snippet": it["snippet"][:250]},
                ensure_ascii=False,
            )
            for it in items
        ]
        out = self._call(
            self.cfg.models["classify"],
            _system(self.cfg, CLASSIFY_RULES),
            CLASSIFY_TOOL,
            "Items (one JSON object per line):\n" + "\n".join(lines),
            max_tokens=200 + 120 * len(items),
        )
        return {r["id"]: r for r in out.get("items", []) if "id" in r}

    def analyze(self, item: dict, text: str, recent_alerts: list[str], recent_stories: list[tuple] = ()) -> dict:
        recent = "\n".join(f"- {t}" for t in recent_alerts) or "(none)"
        archive = "\n".join(f"{i} | {t}" for i, t in recent_stories) or "(none)"
        body = text or f"(Full text unavailable. Snippet:) {item['snippet']}"
        user = (
            f"Source: {item['source_name']}\nPublished: {item['published']}\n"
            f"Original headline: {item['title']}\n\nArticle text:\n{body}\n\n"
            f"Recent alerts already sent:\n{recent}\n\n"
            f"Recent archive stories (id | headline):\n{archive}"
        )
        return self._call(
            self.cfg.models["analyze"], _system(self.cfg, ANALYZE_RULES), ANALYZE_TOOL, user, max_tokens=1200
        )

    def digest(self, articles: list[dict], date_label: str) -> dict:
        lines = [
            json.dumps(
                {
                    "id": a["id"],
                    "source": a["source_name"],
                    "category": a["category"],
                    "importance": a["importance"],
                    "title": a["title_en"],
                    "summary": a["summary_en"],
                    "why": a.get("why_it_matters", ""),
                },
                ensure_ascii=False,
            )
            for a in articles
        ]
        user = f"Digest date: {date_label}\nStories (one JSON object per line):\n" + "\n".join(lines)
        return self._call(
            self.cfg.models["digest"], _system(self.cfg, DIGEST_RULES), DIGEST_TOOL, user, max_tokens=12000
        )


# --------------------------------------------------------------------------- offline stand-in
class MockAI:
    """Keyword-based stand-in used for offline tests (TRACKER_MOCK=1). No API calls."""

    KEYWORDS = {
        "macro_monetary": r"резерв|инфляц|ставк|ввп|reserve|inflation|rate|gdp|cbu|центральн|markaziy bank",
        "banking_capital_markets": r"банк|bank|облигац|bond|ipo|бирж|exchange|акци",
        "infrastructure_energy": r"электростан|солнечн|ветр|plant|solar|energy|энерг|дорог|railway|стадион|stadium|строител",
        "investment_ifis": r"инвест|invest|adb|ebrd|ifc|world bank|кредит|loan|заём",
        "fiscal_regulation": r"закон|налог|бюджет|budget|tax|law|указ|бухгалтер",
        "trade_industry": r"экспорт|импорт|export|import|завод|factory|gold|золот|copper|мед[ьи]",
    }

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.usage = {"input_tokens": 0, "output_tokens": 0}

    def _cat(self, text: str) -> str | None:
        t = text.lower()
        for cat, pat in self.KEYWORDS.items():
            if re.search(pat, t):
                return cat
        return None

    def classify(self, items: list[dict]) -> dict[str, dict]:
        out = {}
        for it in items:
            cat = self._cat(it["title"] + " " + it["snippet"])
            imp = 4 if not cat else (8 if re.search(r"\$|млрд|billion|млн|million", it["title"], re.I) else 6)
            out[it["id"]] = {
                "id": it["id"],
                "relevant": bool(cat),
                "category": cat or "other",
                "importance": imp,
                "title_en": f"[EN] {it['title']}" if cat else None,
                "summary_en": it["snippet"][:160] if cat else None,
            }
        return out

    def analyze(self, item: dict, text: str, recent_alerts: list[str], recent_stories: list[tuple] = ()) -> dict:
        same = next((i for i, t in recent_stories if t[:25] == (item.get("title_en") or "")[:25]), "")
        return {
            "same_event_as": same,
            "title_en": item.get("title_en") or item["title"],
            "summary_en": (text or item["snippet"])[:220],
            "why_it_matters": "Mock analysis: would explain the consequence for investors.",
            "key_figures": re.findall(r"\$\s?\d[\d.,]*\s?\w*", item["title"])[:3],
            "entities": [],
            "category": item["category"],
            "importance": item["importance"],
            "repeat_of_recent_alert": any(item["title"][:30] in a for a in recent_alerts),
        }

    def digest(self, articles: list[dict], date_label: str) -> dict:
        top = sorted(articles, key=lambda a: -a["importance"])[:5]
        return {
            "day_in_brief": f"Mock digest for {date_label}: {len(articles)} relevant stories collected.",
            "top_stories": [{"id": a["id"], "headline": a["title_en"], "take": a["summary_en"]} for a in top],
            "numbers": [{"figure": "$1bn", "meaning": "Mock figure"}],
            "watch": ["Mock watch item"],
        }


def make_ai(cfg: Config):
    return MockAI(cfg) if cfg.mock else ClaudeAI(cfg)
