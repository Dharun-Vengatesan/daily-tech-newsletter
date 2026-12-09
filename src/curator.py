"""Sponsor loading and Generative UI newsletter curation module."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import logging
from pathlib import Path
import re
from typing import Any

import requests

from src import config
from src.validator import _parse_deadline_utc, normalize_url

logger = logging.getLogger(__name__)

_SPONSOR_FIELDS = ("name", "tagline", "description", "cta_text", "cta_url", "badge")

_BANNED_BOILERPLATE_RE = re.compile(
    r"^(?:reported by|published by|open hackathon via|trending on hacker news)\b",
    re.IGNORECASE,
)
_RSS_TRAILER_RE = re.compile(
    r"(?:\s*The post\s+.+?\s+appeared first on\s+.+$|\s*\[\.\.\.\]|\s*(?:Read|Continue)\s+reading\.{0,3}$)",
    re.IGNORECASE,
)

# Metric extraction patterns (ordered from most specific currency/unit to general)
_INR_RE = re.compile(
    r"(?:₹|Rs\.?\s*|INR\s*)(\d+(?:[.,]\d+)?)\s*(Cr|Crore|Crores|Lakh|Lakhs|L|K|M|B)?\b",
    re.IGNORECASE,
)
_USD_RE = re.compile(
    r"\$\s*(\d+(?:[.,]\d+)?)\s*(billion|million|trillion|[BMKT])\b|\$\s*(\d+(?:[.,]\d+)?)\b",
    re.IGNORECASE,
)
_PCT_RE = re.compile(r"([+-]?\d+(?:[.,]\d+)?%)")
_UNIT_RE = re.compile(
    r"\b(\d+(?:[.,]\d+)?)\s*(dB|GW|MW|kW|GHz|MHz|TOPS|nm|ms|km|GB|TB|x)\b"
)


def _parse_iso_date(value: Any) -> date | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def load_active_sponsor(path: str | Path = config.SPONSORS_PATH) -> dict[str, str] | None:
    """Load an active sponsor matching today's UTC date window (with rotation)."""
    target = Path(path)
    if not target.exists():
        return None
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Failed reading sponsors from %s: %s", target, exc)
        return None

    records = raw.get("sponsors", []) if isinstance(raw, dict) else raw
    if not isinstance(records, list):
        return None

    today = datetime.now(timezone.utc).date()
    eligible: list[dict[str, str]] = []

    for entry in records:
        if not isinstance(entry, dict) or not entry.get("active", False):
            continue
        start = _parse_iso_date(entry.get("start_date"))
        end = _parse_iso_date(entry.get("end_date"))
        if start and today < start:
            continue
        if end and today > end:
            continue
        if not entry.get("name") or not entry.get("cta_url"):
            continue
        eligible.append(
            {
                "name": str(entry.get("name", "")).strip(),
                "tagline": str(entry.get("tagline", "")).strip(),
                "description": str(entry.get("description", "")).strip(),
                "cta_text": str(entry.get("cta_text", "Learn More")).strip() or "Learn More",
                "cta_url": str(entry.get("cta_url", "")).strip(),
                "badge": str(entry.get("badge", "Sponsored")).strip() or "Sponsored",
            }
        )

    if not eligible:
        return None
    return eligible[today.toordinal() % len(eligible)]


def _format_deadline(raw: Any) -> str | None:
    """Format ISO timestamps cleanly into human-readable dates like 'Dec 31, 2026'."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", text):
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            return dt.strftime("%b %d, %Y")
        except ValueError:
            pass
    return text


def _is_deadline_closing_soon(raw_deadline: Any, now_utc: datetime) -> bool:
    """Return True if the hackathon deadline falls within the next 48 hours."""
    if not isinstance(raw_deadline, str) or not raw_deadline.strip():
        return False
    deadline_dt = _parse_deadline_utc(raw_deadline)
    if deadline_dt is None:
        return False
    delta = deadline_dt - now_utc
    return timedelta(0) <= delta <= timedelta(hours=48)


def _deadline_sort_key(raw_deadline: Any, now_utc: datetime) -> tuple[bool, datetime]:
    """Return sort key prioritizing closing-soon items and earliest upcoming deadlines."""
    deadline_dt = _parse_deadline_utc(raw_deadline) if isinstance(raw_deadline, str) else None
    closing_soon = _is_deadline_closing_soon(raw_deadline, now_utc)
    max_dt = datetime.max.replace(tzinfo=timezone.utc)
    return (not closing_soon, deadline_dt or max_dt)


def _strip_ellipsis_and_boilerplate(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    cleaned = _RSS_TRAILER_RE.sub("", cleaned).strip()
    return cleaned


def _extract_complete_sentences(text: str) -> list[str]:
    """Return only complete grammatical sentences that do not end with ellipsis."""
    cleaned = _strip_ellipsis_and_boilerplate(text)
    if not cleaned or _BANNED_BOILERPLATE_RE.match(cleaned):
        return []

    raw_parts = re.split(r"(?<=[.!?])\s+", cleaned)
    complete: list[str] = []
    for part in raw_parts:
        s = part.strip()
        if not s:
            continue
        if "..." in s or "…" in s:
            continue
        if s[-1] not in ".!?":
            continue
        if len(s) >= 24:
            complete.append(s)
    return complete


def _clean_headline(headline: str) -> str:
    text = re.sub(r"\s+", " ", (headline or "")).strip()
    text = text.replace("...", "").replace("…", "").strip(" -:|")
    return text


def _synthesize_sentence(
    headline: str,
    source_name: str,
    region_tag: str,
    category: str = "tech",
    location: str | None = None,
) -> str:
    """Create a complete, non-truncated factual sentence without banned boilerplate."""
    clean_title = _clean_headline(headline).rstrip(".")
    region = (region_tag or "Global").strip()
    source = (source_name or "Industry Feed").strip()

    if category == "hackathon":
        loc = (location or region or "Online").strip()
        return (
            f"Builders in {loc} can compete in {clean_title} to prototype and ship "
            f"projects before submissions close."
        )
    if category == "science":
        return (
            f"New research covered in {source} examines {clean_title} and its "
            f"implications across {region} scientific communities."
        )
    return (
        f"{clean_title} highlights active engineering and product momentum across "
        f"{region} ecosystems, detailed in {source}."
    )


def _clean_story_sentences(
    raw_text: str,
    headline: str,
    source_name: str,
    region_tag: str,
    category: str = "tech",
    max_sentences: int = 1,
    max_chars: int = 260,
    location: str | None = None,
) -> str:
    """Produce clean, complete sentences with zero '...' truncation or boilerplate."""
    sentences = _extract_complete_sentences(raw_text)
    if sentences:
        picked: list[str] = []
        total_len = 0
        for s in sentences[:max_sentences]:
            extra = len(s) + (1 if picked else 0)
            if picked and total_len + extra > max_chars:
                break
            if not picked and len(s) > max_chars:
                break
            picked.append(s)
            total_len += extra
        if picked:
            return " ".join(picked)

    fallback = _synthesize_sentence(
        headline=headline,
        source_name=source_name,
        region_tag=region_tag,
        category=category,
        location=location,
    )
    if max_sentences >= 2:
        second = _synthesize_why_it_matters(headline, region_tag, category)
        return f"{fallback} {second}"
    return fallback


def _synthesize_why_it_matters(
    headline: str,
    region_tag: str,
    category: str = "tech",
) -> str:
    """Generate a crisp 1-sentence strategic or developer impact callout."""
    region = (region_tag or "Global").strip()
    if category == "science":
        return (
            f"This work expands practical research baselines in {region} and opens "
            f"new engineering pathways for downstream applications."
        )
    return (
        f"Teams building in {region} can watch how this milestone shifts tooling, "
        f"deployment economics, and ecosystem adoption."
    )


def _infer_stat_label(context: str, default_label: str) -> str:
    lower = context.lower()
    if any(k in lower for k in ("seed", "series a", "series b", "funding", "raise", "raised", "invest")):
        if "seed" in lower:
            return "Seed Funding"
        return "Funding Raised"
    if any(k in lower for k in ("valuation", "valued")):
        return "Valuation"
    if any(k in lower for k in ("revenue", "arr", "profit", "sales")):
        return "Revenue Metric"
    if any(k in lower for k in ("grant", "prize", "bounty")):
        return "Award Pool"
    if any(k in lower for k in ("speed", "faster", "latency", "throughput", "efficiency", "benchmark")):
        return "Benchmark Gain"
    if any(k in lower for k in ("capacity", "power", "solar", "battery", "grid")):
        return "Capacity Scale"
    return default_label


def _extract_metric(item: dict[str, Any]) -> tuple[str, str] | None:
    """Extract a concrete numeric metric (currency, %, unit, or high score) from an item."""
    combined = f"{item.get('title', '')} {item.get('summary', '')}".strip()

    inr_match = _INR_RE.search(combined)
    if inr_match:
        num = inr_match.group(1)
        unit = (inr_match.group(2) or "").strip()
        unit_norm = {
            "crore": "Cr",
            "crores": "Cr",
            "cr": "Cr",
            "lakh": "L",
            "lakhs": "L",
            "l": "L",
        }.get(unit.lower(), unit.upper())
        stat_val = f"₹{num} {unit_norm}".strip()
        return stat_val, _infer_stat_label(combined, "INR Milestone")

    usd_match = _USD_RE.search(combined)
    if usd_match:
        if usd_match.group(1):
            num = usd_match.group(1)
            unit_raw = (usd_match.group(2) or "").lower()
            unit_short = {
                "billion": "B",
                "b": "B",
                "million": "M",
                "m": "M",
                "trillion": "T",
                "t": "T",
                "k": "K",
            }.get(unit_raw, unit_raw.upper())
            stat_val = f"${num}{unit_short}"
        else:
            stat_val = f"${usd_match.group(3)}"
        return stat_val, _infer_stat_label(combined, "Capital & Scale")

    pct_match = _PCT_RE.search(combined)
    if pct_match:
        return pct_match.group(1), _infer_stat_label(combined, "Measured Change")

    unit_match = _UNIT_RE.search(combined)
    if unit_match:
        stat_val = f"{unit_match.group(1)}{unit_match.group(2)}"
        return stat_val, _infer_stat_label(combined, "Technical Spec")

    score = int(item.get("score") or 0)
    if score >= 100 and item.get("source") == "Hacker News":
        return f"{score} pts", "HN Engagement"

    return None


def _fallback_metric(item: dict[str, Any]) -> tuple[str, str]:
    """Generate a clean grounded fallback stat when fewer than 2 numeric stories exist."""
    score = int(item.get("score") or 0)
    if score > 0:
        return f"{score} pts", "Signal Score"
    region = str(item.get("place") or "").strip()
    if region and region.lower() != "global":
        return "24h", f"{region[:14]} Signal"
    return "<24h", "Verified Signal"


def _is_india_item(item: dict[str, Any]) -> bool:
    region = str(item.get("region") or "").strip().lower()
    place = str(item.get("place") or item.get("location") or "").strip().lower()
    if region == "india":
        return True
    if region == "global":
        return False
    return bool(place and place not in {"global", "online", "see event page"})


def _region_tag_for_item(item: dict[str, Any], override: Any = None) -> str:
    if isinstance(override, str) and override.strip():
        return override.strip()
    place = str(item.get("place") or item.get("location") or "").strip()
    if place and place.lower() != "see event page":
        return place
    return "Pan-India" if _is_india_item(item) else "Global"


def _select_india_blend(
    candidates: list[dict[str, Any]],
    limit: int,
    india_ratio: float = 0.75,
) -> list[dict[str, Any]]:
    """Select up to `limit` items aiming for ~75% India items and ~25% global highlights."""
    if limit <= 0 or not candidates:
        return []
    india_pool = [it for it in candidates if _is_india_item(it)]
    global_pool = [it for it in candidates if not _is_india_item(it)]

    if not india_pool or not global_pool:
        return candidates[:limit]

    india_target = min(len(india_pool), max(1, round(limit * india_ratio)))
    selected = india_pool[:india_target]
    remaining = limit - len(selected)
    if remaining > 0:
        selected.extend(global_pool[:remaining])
    remaining = limit - len(selected)
    if remaining > 0:
        selected.extend(india_pool[india_target : india_target + remaining])
    return selected


def _estimate_read_time(
    intro_note: str,
    hero_card: dict[str, Any] | None,
    metric_cards: list[dict[str, Any]],
    compact_items: list[dict[str, Any]],
    hackathons: list[dict[str, Any]],
) -> int:
    chunks = [intro_note]
    if hero_card:
        chunks.extend(
            [
                hero_card.get("headline", ""),
                hero_card.get("summary", ""),
                hero_card.get("why_it_matters", ""),
            ]
        )
    for card in metric_cards:
        chunks.extend([card.get("headline", ""), card.get("one_line_hook", "")])
    for item in compact_items:
        chunks.extend([item.get("headline", ""), item.get("one_line_hook", "")])
    for hack in hackathons:
        chunks.extend([hack.get("title", ""), hack.get("summary", "")])

    words = sum(len(str(chunk).split()) for chunk in chunks if chunk)
    if words == 0:
        return 1
    return max(2, min(8, (words + 179) // 180))


def _build_llm_prompt(items: list[dict[str, Any]], edition_date_label: str) -> str:
    """Build a compact prompt instructing the LLM on Generative UI Layout Selection."""
    tech = [it for it in items if it.get("category") == "tech"][:25]
    science = [it for it in items if it.get("category") == "science"][:20]
    hackathons = [it for it in items if it.get("category") == "hackathon"][:15]

    payload = {
        "edition_date": edition_date_label,
        "limits": {
            "total_stories": config.MAX_TECH_STORIES + config.MAX_SCIENCE_STORIES,
            "hero_card": 1,
            "metric_cards": "2 to 4 (prefer even count: 2 or 4)",
            "hackathons": config.MAX_HACKATHONS,
        },
        "candidates": {
            "tech": [
                {
                    "title": it["title"],
                    "url": it["url"],
                    "source": it["source"],
                    "place": it.get("place") or "Global",
                    "region": it.get("region") or "global",
                    "summary": it["summary"],
                    "score": it["score"],
                }
                for it in tech
            ],
            "science": [
                {
                    "title": it["title"],
                    "url": it["url"],
                    "source": it["source"],
                    "place": it.get("place") or "Global",
                    "region": it.get("region") or "global",
                    "summary": it["summary"],
                    "score": it["score"],
                }
                for it in science
            ],
            "hackathons": [
                {
                    "title": it["title"],
                    "url": it["url"],
                    "source": it["source"],
                    "deadline": it.get("deadline"),
                    "location": it.get("location") or it.get("place"),
                    "prize": it.get("prize"),
                    "summary": it["summary"],
                }
                for it in hackathons
            ],
        },
    }

    return (
        "You are the editor of 'Daily Tech, Science & Hackathon Radar (India Edition)'.\n"
        "Perform Generative UI Layout Selection across the provided candidates.\n"
        "GEOGRAPHY RULE: Maintain an India-first ~75% blend (~70-80% Indian tech, startups, AI, ISRO/Indian science, "
        "and India hackathons, complemented by 1-2 high-impact global breakthroughs).\n"
        "SYNTHESIS RULE: Rewrite every summary/hook into complete, crisp grammatical sentences. "
        "NEVER copy raw truncated '...' RSS strings and NEVER output 'Reported by X' or 'Published by X'.\n"
        "COMPONENT SELECTION RULES (`component_type` strict enum: 'hero_card' | 'metric_card' | 'compact_item'):\n"
        "1. `hero_card` (exactly 1 top breakthrough or highest-engagement story): "
        "{component_type: 'hero_card', headline, summary (2 complete sentences), "
        "why_it_matters (1-sentence strategic/developer impact callout), "
        "metric_badge (nullable short pill e.g. '938 HN Points' or 'Major Release'), "
        "region_tag (e.g. 'Pan-India', 'Global', 'Meghalaya'), source_name, url}.\n"
        "2. `metric_cards` (2 to 4 stories containing hard numbers, funding amounts, benchmarks, or percentages — prefer even count 2 or 4): "
        "array of {component_type: 'metric_card', stat_value (e.g. '$4.2M', '+25%', '45dB'), "
        "stat_label (2-4 word context e.g. 'Seed Funding • ₹38.87 Cr'), headline, "
        "one_line_hook (1 crisp sentence), region_tag, source_name, url}.\n"
        "3. `compact_items` (remaining tech/science news, policy alerts, quick updates): "
        "array of {component_type: 'compact_item', headline, one_line_hook (1 crisp factual sentence), "
        "region_tag, source_name, url}.\n"
        "4. `hackathons` (up to limits.hackathons, sorted with closing-soon first): "
        "array of {title, url, source, deadline, location, prize_pool (nullable string e.g. '$120,000'), "
        "is_closing_soon (bool: true if deadline is within 48h), summary}.\n"
        "CRITICAL RULE: Copy each selected item's `url` verbatim from the candidate list. "
        "NEVER invent, shorten, or alter any URL.\n\n"
        "Return a single JSON object with keys: issue_title, subject_line, preview_text, intro_note, "
        "hero_card, metric_cards, compact_items, hackathons.\n\n"
        f"INPUT DATA:\n{json.dumps(payload, ensure_ascii=False)}"
    )


def _gemini_response_schema() -> dict[str, Any]:
    """Return the JSON schema used for Gemini Generative UI structured outputs."""
    hero_schema = {
        "type": "OBJECT",
        "properties": {
            "component_type": {"type": "STRING", "enum": ["hero_card"]},
            "headline": {"type": "STRING"},
            "summary": {"type": "STRING"},
            "why_it_matters": {"type": "STRING"},
            "metric_badge": {"type": "STRING", "nullable": True},
            "region_tag": {"type": "STRING"},
            "source_name": {"type": "STRING"},
            "url": {"type": "STRING"},
        },
        "required": [
            "component_type",
            "headline",
            "summary",
            "why_it_matters",
            "region_tag",
            "source_name",
            "url",
        ],
    }
    metric_schema = {
        "type": "OBJECT",
        "properties": {
            "component_type": {"type": "STRING", "enum": ["metric_card"]},
            "stat_value": {"type": "STRING"},
            "stat_label": {"type": "STRING"},
            "headline": {"type": "STRING"},
            "one_line_hook": {"type": "STRING"},
            "region_tag": {"type": "STRING"},
            "source_name": {"type": "STRING"},
            "url": {"type": "STRING"},
        },
        "required": [
            "component_type",
            "stat_value",
            "stat_label",
            "headline",
            "one_line_hook",
            "region_tag",
            "source_name",
            "url",
        ],
    }
    compact_schema = {
        "type": "OBJECT",
        "properties": {
            "component_type": {"type": "STRING", "enum": ["compact_item"]},
            "headline": {"type": "STRING"},
            "one_line_hook": {"type": "STRING"},
            "region_tag": {"type": "STRING"},
            "source_name": {"type": "STRING"},
            "url": {"type": "STRING"},
        },
        "required": [
            "component_type",
            "headline",
            "one_line_hook",
            "region_tag",
            "source_name",
            "url",
        ],
    }
    hackathon_schema = {
        "type": "OBJECT",
        "properties": {
            "title": {"type": "STRING"},
            "url": {"type": "STRING"},
            "source": {"type": "STRING"},
            "deadline": {"type": "STRING", "nullable": True},
            "location": {"type": "STRING", "nullable": True},
            "prize_pool": {"type": "STRING", "nullable": True},
            "is_closing_soon": {"type": "BOOLEAN"},
            "summary": {"type": "STRING"},
        },
        "required": ["title", "url", "source", "is_closing_soon", "summary"],
    }
    return {
        "type": "OBJECT",
        "properties": {
            "issue_title": {"type": "STRING"},
            "subject_line": {"type": "STRING"},
            "preview_text": {"type": "STRING"},
            "intro_note": {"type": "STRING"},
            "hero_card": hero_schema,
            "metric_cards": {"type": "ARRAY", "items": metric_schema},
            "compact_items": {"type": "ARRAY", "items": compact_schema},
            "hackathons": {"type": "ARRAY", "items": hackathon_schema},
        },
        "required": [
            "issue_title",
            "subject_line",
            "preview_text",
            "intro_note",
            "hero_card",
            "metric_cards",
            "compact_items",
            "hackathons",
        ],
    }


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    """Parse JSON from raw LLM text, handling optional markdown code fences."""
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _call_gemini(prompt: str) -> dict[str, Any] | None:
    """Attempt newsletter curation via google-genai."""
    if not config.GEMINI_API_KEY:
        return None
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=config.GEMINI_API_KEY)
        response = client.models.generate_content(
            model=config.GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=_gemini_response_schema(),
                temperature=0.3,
            ),
        )
        text = getattr(response, "text", None) or ""
        return _extract_json_object(text)
    except Exception as exc:
        logger.warning("Gemini curation failed (%s); checking fallback.", exc)
        return None


def _call_groq(prompt: str) -> dict[str, Any] | None:
    """Attempt newsletter curation via Groq OpenAI-compatible HTTP endpoint."""
    if not config.GROQ_API_KEY:
        return None
    try:
        resp = requests.post(
            config.GROQ_API_URL,
            headers={
                "Authorization": f"Bearer {config.GROQ_API_KEY}",
                "Content-Type": "application/json",
                "User-Agent": config.USER_AGENT,
            },
            json={
                "model": config.GROQ_MODEL,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "You are a precise tech and science newsletter editor. "
                            "Respond only with valid JSON matching the requested schema."
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
                "response_format": {"type": "json_object"},
                "temperature": 0.3,
            },
            timeout=max(config.HTTP_TIMEOUT_SECONDS, 20),
        )
        resp.raise_for_status()
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        return _extract_json_object(content)
    except Exception as exc:
        logger.warning("Groq curation failed (%s); using deterministic fallback.", exc)
        return None


def _build_allowed_lookup(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    lookup: dict[str, dict[str, Any]] = {}
    for it in items:
        url = (it.get("url") or "").strip()
        if not url:
            continue
        lookup[url] = it
        norm = normalize_url(url)
        if norm:
            lookup[norm] = it
    return lookup


def _resolve_candidate(
    raw_url: Any, allowed: dict[str, dict[str, Any]]
) -> dict[str, Any] | None:
    if not isinstance(raw_url, str) or not raw_url.strip():
        return None
    stripped = raw_url.strip()
    if stripped in allowed:
        return allowed[stripped]
    norm = normalize_url(stripped)
    return allowed.get(norm) if norm else None


def _make_hero_card(
    src_item: dict[str, Any],
    entry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    entry = entry or {}
    headline = _clean_headline(str(entry.get("headline") or entry.get("title") or src_item["title"]))
    source_name = src_item["source"]
    region_tag = _region_tag_for_item(src_item, entry.get("region_tag") or entry.get("place"))
    category = str(src_item.get("category") or "tech")

    raw_summary = str(entry.get("summary") or entry.get("one_line_hook") or src_item.get("summary") or "")
    summary = _clean_story_sentences(
        raw_summary,
        headline=headline,
        source_name=source_name,
        region_tag=region_tag,
        category=category,
        max_sentences=2,
        max_chars=320,
    )

    raw_why = str(entry.get("why_it_matters") or "")
    why_sentences = _extract_complete_sentences(raw_why)
    why_it_matters = (
        why_sentences[0]
        if why_sentences
        else _synthesize_why_it_matters(headline, region_tag, category)
    )

    metric_badge = entry.get("metric_badge")
    if isinstance(metric_badge, str) and metric_badge.strip():
        badge: str | None = metric_badge.strip()
    else:
        extracted = _extract_metric(src_item)
        if extracted:
            badge = f"{extracted[0]} {extracted[1]}"
        elif int(src_item.get("score") or 0) >= 100:
            badge = f"{int(src_item['score'])} HN Points"
        else:
            badge = "Lead Signal"

    return {
        "component_type": "hero_card",
        "headline": headline,
        "summary": summary,
        "why_it_matters": why_it_matters,
        "metric_badge": badge,
        "region_tag": region_tag,
        "source_name": source_name,
        "url": src_item["url"],
    }


def _make_metric_card(
    src_item: dict[str, Any],
    entry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    entry = entry or {}
    headline = _clean_headline(str(entry.get("headline") or entry.get("title") or src_item["title"]))
    source_name = src_item["source"]
    region_tag = _region_tag_for_item(src_item, entry.get("region_tag") or entry.get("place"))
    category = str(src_item.get("category") or "tech")

    stat_value = str(entry.get("stat_value") or "").strip()
    stat_label = str(entry.get("stat_label") or "").strip()
    if not stat_value or not stat_label:
        extracted = _extract_metric(src_item) or _fallback_metric(src_item)
        if not stat_value:
            stat_value = extracted[0]
        if not stat_label:
            stat_label = extracted[1]

    raw_hook = str(entry.get("one_line_hook") or entry.get("summary") or src_item.get("summary") or "")
    one_line_hook = _clean_story_sentences(
        raw_hook,
        headline=headline,
        source_name=source_name,
        region_tag=region_tag,
        category=category,
        max_sentences=1,
        max_chars=190,
    )

    return {
        "component_type": "metric_card",
        "stat_value": stat_value,
        "stat_label": stat_label,
        "headline": headline,
        "one_line_hook": one_line_hook,
        "region_tag": region_tag,
        "source_name": source_name,
        "url": src_item["url"],
    }


def _make_compact_item(
    src_item: dict[str, Any],
    entry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    entry = entry or {}
    headline = _clean_headline(str(entry.get("headline") or entry.get("title") or src_item["title"]))
    source_name = src_item["source"]
    region_tag = _region_tag_for_item(src_item, entry.get("region_tag") or entry.get("place"))
    category = str(src_item.get("category") or "tech")

    raw_hook = str(entry.get("one_line_hook") or entry.get("summary") or src_item.get("summary") or "")
    one_line_hook = _clean_story_sentences(
        raw_hook,
        headline=headline,
        source_name=source_name,
        region_tag=region_tag,
        category=category,
        max_sentences=1,
        max_chars=200,
    )

    return {
        "component_type": "compact_item",
        "headline": headline,
        "one_line_hook": one_line_hook,
        "region_tag": region_tag,
        "source_name": source_name,
        "url": src_item["url"],
    }


def _rebalance_story_components(
    hero_card: dict[str, Any] | None,
    metric_cards: list[dict[str, Any]],
    compact_items: list[dict[str, Any]],
    allowed: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], list[dict[str, Any]]]:
    """Enforce Generative UI invariants: 1 hero_card and 2-4 even metric_cards when possible."""
    if hero_card is None:
        if metric_cards:
            promoted = metric_cards.pop(0)
            src_item = _resolve_candidate(promoted["url"], allowed)
            if src_item:
                hero_card = _make_hero_card(src_item, promoted)
        elif compact_items:
            promoted = compact_items.pop(0)
            src_item = _resolve_candidate(promoted["url"], allowed)
            if src_item:
                hero_card = _make_hero_card(src_item, promoted)

    # Cap metric_cards at 4, demoting extras to compact_items
    while len(metric_cards) > 4:
        extra = metric_cards.pop()
        src_item = _resolve_candidate(extra["url"], allowed)
        if src_item:
            compact_items.insert(0, _make_compact_item(src_item, extra))

    # Prefer even Bento grid counts (2 or 4)
    if len(metric_cards) == 3:
        promoted_idx = next(
            (
                idx
                for idx, comp in enumerate(compact_items)
                if (src := _resolve_candidate(comp["url"], allowed)) is not None
                and _extract_metric(src) is not None
            ),
            None,
        )
        if promoted_idx is not None:
            comp = compact_items.pop(promoted_idx)
            src_item = _resolve_candidate(comp["url"], allowed)
            if src_item:
                metric_cards.append(_make_metric_card(src_item, comp))
        else:
            extra = metric_cards.pop()
            src_item = _resolve_candidate(extra["url"], allowed)
            if src_item:
                compact_items.insert(0, _make_compact_item(src_item, extra))

    if len(metric_cards) == 1:
        if compact_items:
            # Prefer promoting a numeric compact item if available
            promoted_idx = next(
                (
                    idx
                    for idx, comp in enumerate(compact_items)
                    if (src := _resolve_candidate(comp["url"], allowed)) is not None
                    and _extract_metric(src) is not None
                ),
                0,
            )
            comp = compact_items.pop(promoted_idx)
            src_item = _resolve_candidate(comp["url"], allowed)
            if src_item:
                metric_cards.append(_make_metric_card(src_item, comp))
        else:
            extra = metric_cards.pop()
            src_item = _resolve_candidate(extra["url"], allowed)
            if src_item:
                compact_items.append(_make_compact_item(src_item, extra))

    if len(metric_cards) == 0 and len(compact_items) >= 2:
        for _ in range(2):
            comp = compact_items.pop(0)
            src_item = _resolve_candidate(comp["url"], allowed)
            if src_item:
                metric_cards.append(_make_metric_card(src_item, comp))

    return hero_card, metric_cards, compact_items


def _build_hackathon_entry(
    src_item: dict[str, Any],
    now_utc: datetime,
    entry: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], tuple[bool, datetime, int]]:
    entry = entry or {}
    raw_deadline = src_item.get("deadline") or entry.get("deadline")
    title = _clean_headline(str(entry.get("title") or src_item["title"]))
    location = str(
        entry.get("location")
        or src_item.get("location")
        or src_item.get("place")
        or "Pan-India"
    ).strip()
    prize_raw = entry.get("prize_pool") or entry.get("prize") or src_item.get("prize_pool") or src_item.get("prize")
    prize_pool = str(prize_raw).strip() if isinstance(prize_raw, str) and prize_raw.strip() else None
    is_closing_soon = _is_deadline_closing_soon(raw_deadline, now_utc)
    summary = _clean_story_sentences(
        str(entry.get("summary") or src_item.get("summary") or ""),
        headline=title,
        source_name=src_item["source"],
        region_tag=location,
        category="hackathon",
        max_sentences=1,
        max_chars=190,
        location=location,
    )
    record = {
        "title": title,
        "url": src_item["url"],
        "source": src_item["source"],
        "deadline": _format_deadline(raw_deadline),
        "location": location,
        "prize_pool": prize_pool,
        "is_closing_soon": is_closing_soon,
        "summary": summary,
    }
    urgent_flag, deadline_dt = _deadline_sort_key(raw_deadline, now_utc)
    return record, (urgent_flag, deadline_dt, -int(src_item.get("score") or 0))


def _sanitize_llm_output(
    llm_data: dict[str, Any],
    items: list[dict[str, Any]],
    edition_date: str,
    edition_label: str,
    sponsor: dict[str, str] | None,
    now_utc: datetime | None = None,
) -> dict[str, Any] | None:
    """Validate LLM-selected Generative UI entries against input items."""
    now_utc = now_utc or datetime.now(timezone.utc)
    allowed = _build_allowed_lookup(items)
    used_urls: set[str] = set()

    hero_card: dict[str, Any] | None = None
    metric_cards: list[dict[str, Any]] = []
    compact_items: list[dict[str, Any]] = []

    def _consume_hero(entry: Any) -> None:
        nonlocal hero_card
        if not isinstance(entry, dict):
            return
        src_item = _resolve_candidate(entry.get("url"), allowed)
        if src_item is None or src_item["url"] in used_urls:
            return
        used_urls.add(src_item["url"])
        if hero_card is None:
            hero_card = _make_hero_card(src_item, entry)
        else:
            compact_items.append(_make_compact_item(src_item, entry))

    def _consume_metric(entry: Any) -> None:
        if not isinstance(entry, dict):
            return
        src_item = _resolve_candidate(entry.get("url"), allowed)
        if src_item is None or src_item["url"] in used_urls:
            return
        used_urls.add(src_item["url"])
        metric_cards.append(_make_metric_card(src_item, entry))

    def _consume_compact(entry: Any) -> None:
        if not isinstance(entry, dict):
            return
        src_item = _resolve_candidate(entry.get("url"), allowed)
        if src_item is None or src_item["url"] in used_urls:
            return
        used_urls.add(src_item["url"])
        compact_items.append(_make_compact_item(src_item, entry))

    # Primary Generative UI fields
    raw_hero = llm_data.get("hero_card")
    if isinstance(raw_hero, list):
        for h in raw_hero:
            _consume_hero(h)
    else:
        _consume_hero(raw_hero)

    if isinstance(llm_data.get("metric_cards"), list):
        for m in llm_data["metric_cards"]:
            _consume_metric(m)

    if isinstance(llm_data.get("compact_items"), list):
        for c in llm_data["compact_items"]:
            _consume_compact(c)

    # Also support unified `stories` list or legacy `tech_stories`/`science_stories` if returned
    if isinstance(llm_data.get("stories"), list):
        for s in llm_data["stories"]:
            if not isinstance(s, dict):
                continue
            ctype = str(s.get("component_type") or "").strip().lower()
            if ctype == "hero_card":
                _consume_hero(s)
            elif ctype == "metric_card":
                _consume_metric(s)
            else:
                _consume_compact(s)

    for legacy_key in ("tech_stories", "science_stories"):
        if isinstance(llm_data.get(legacy_key), list):
            for s in llm_data[legacy_key]:
                _consume_compact(s)

    hero_card, metric_cards, compact_items = _rebalance_story_components(
        hero_card, metric_cards, compact_items, allowed
    )

    # Hackathons sorted by urgency
    hackathon_pairs: list[tuple[dict[str, Any], tuple[bool, datetime, int]]] = []
    if isinstance(llm_data.get("hackathons"), list):
        for entry in llm_data["hackathons"]:
            if len(hackathon_pairs) >= config.MAX_HACKATHONS or not isinstance(entry, dict):
                break
            src_item = _resolve_candidate(entry.get("url"), allowed)
            if src_item is None or src_item["url"] in used_urls:
                continue
            used_urls.add(src_item["url"])
            hackathon_pairs.append(_build_hackathon_entry(src_item, now_utc, entry))

    hackathon_pairs.sort(key=lambda pair: pair[1])
    hackathons = [pair[0] for pair in hackathon_pairs]

    if items and hero_card is None and not metric_cards and not compact_items and not hackathons:
        return None

    included_urls: list[str] = []
    if hero_card:
        included_urls.append(hero_card["url"])
    included_urls.extend(m["url"] for m in metric_cards)
    included_urls.extend(c["url"] for c in compact_items)
    included_urls.extend(h["url"] for h in hackathons)

    intro_note = str(
        llm_data.get("intro_note")
        or "Good morning! Today's India-first briefing distills high-signal engineering launches, scientific breakthroughs, and active hackathons."
    ).strip()

    return {
        "edition_date": edition_date,
        "issue_title": str(
            llm_data.get("issue_title")
            or f"India Tech, Science & Hackathon Radar — {edition_label}"
        ).strip(),
        "subject_line": str(
            llm_data.get("subject_line")
            or f"India Tech & Science Radar ({edition_label})"
        ).strip(),
        "preview_text": str(
            llm_data.get("preview_text")
            or "Today's top engineering signals, metrics, science breakthroughs, and urgent hackathons."
        ).strip(),
        "intro_note": intro_note,
        "read_time_minutes": _estimate_read_time(
            intro_note, hero_card, metric_cards, compact_items, hackathons
        ),
        "total_signals": len(included_urls),
        "hero_card": hero_card,
        "metric_cards": metric_cards,
        "compact_items": compact_items,
        "hackathons": hackathons,
        "sponsor": sponsor,
        "included_urls": included_urls,
    }


def _deterministic_curate(
    items: list[dict[str, Any]],
    edition_date: str,
    edition_label: str,
    sponsor: dict[str, str] | None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Rule-based Generative UI curation fallback requiring no external LLM API."""
    now_utc = now_utc or datetime.now(timezone.utc)
    sorted_items = sorted(
        items,
        key=lambda it: int(it.get("score") or 0),
        reverse=True,
    )

    tech_items = _select_india_blend(
        [it for it in sorted_items if it.get("category") == "tech"],
        config.MAX_TECH_STORIES,
    )
    science_items = _select_india_blend(
        [it for it in sorted_items if it.get("category") == "science"],
        config.MAX_SCIENCE_STORIES,
    )
    hackathon_items = _select_india_blend(
        [it for it in sorted_items if it.get("category") == "hackathon"],
        config.MAX_HACKATHONS,
    )

    story_pool = tech_items + science_items
    story_pool.sort(key=lambda it: int(it.get("score") or 0), reverse=True)

    hero_card: dict[str, Any] | None = None
    metric_cards: list[dict[str, Any]] = []
    compact_items: list[dict[str, Any]] = []

    if story_pool:
        # Pick top engagement/India-weighted lead story as hero_card
        hero_src = story_pool[0]
        hero_card = _make_hero_card(hero_src)
        remaining = story_pool[1:]

        numeric_items = [it for it in remaining if _extract_metric(it) is not None]
        non_numeric_items = [it for it in remaining if _extract_metric(it) is None]

        # Aim for 2 or 4 metric cards (even count for 2-column Bento grid)
        if len(numeric_items) >= 4:
            chosen_metrics = numeric_items[:4]
            compact_pool = numeric_items[4:] + non_numeric_items
        elif len(numeric_items) == 3:
            if len(remaining) >= 4 and non_numeric_items:
                chosen_metrics = numeric_items + [non_numeric_items[0]]
                compact_pool = non_numeric_items[1:]
            else:
                chosen_metrics = numeric_items[:2]
                compact_pool = [numeric_items[2]] + non_numeric_items
        elif len(numeric_items) == 2:
            chosen_metrics = numeric_items
            compact_pool = non_numeric_items
        elif len(remaining) >= 2:
            need = 2 - len(numeric_items)
            chosen_metrics = numeric_items + non_numeric_items[:need]
            compact_pool = non_numeric_items[need:]
        else:
            chosen_metrics = []
            compact_pool = remaining

        metric_cards = [_make_metric_card(it) for it in chosen_metrics]
        compact_items = [_make_compact_item(it) for it in compact_pool]

    hackathon_pairs = [_build_hackathon_entry(it, now_utc) for it in hackathon_items]
    hackathon_pairs.sort(key=lambda pair: pair[1])
    hackathons = [pair[0] for pair in hackathon_pairs]

    lead_title = (
        hero_card["headline"]
        if hero_card
        else (hackathons[0]["title"] if hackathons else "Today's Radar")
    )
    subject_lead = lead_title[:48].rstrip()
    subject_line = f"India Tech & Science Radar: {subject_lead}"
    if len(lead_title) > 48:
        subject_line += "..."

    included_urls: list[str] = []
    if hero_card:
        included_urls.append(hero_card["url"])
    included_urls.extend(m["url"] for m in metric_cards)
    included_urls.extend(c["url"] for c in compact_items)
    included_urls.extend(h["url"] for h in hackathons)

    story_count = (1 if hero_card else 0) + len(metric_cards) + len(compact_items)
    intro_note = (
        f"Good morning! Today's India-first briefing distills {story_count} curated tech and science "
        f"signals alongside {len(hackathons)} upcoming hackathons with verified links and deadlines."
    )

    return {
        "edition_date": edition_date,
        "issue_title": f"India Tech, Science & Hackathon Radar — {edition_label}",
        "subject_line": subject_line,
        "preview_text": (
            f"{story_count} verified tech & science signals and "
            f"{len(hackathons)} active hackathons across India & global hubs."
        ),
        "intro_note": intro_note,
        "read_time_minutes": _estimate_read_time(
            intro_note, hero_card, metric_cards, compact_items, hackathons
        ),
        "total_signals": len(included_urls),
        "hero_card": hero_card,
        "metric_cards": metric_cards,
        "compact_items": compact_items,
        "hackathons": hackathons,
        "sponsor": sponsor,
        "included_urls": included_urls,
    }


def curate_newsletter(
    items: list[dict[str, Any]],
    sponsors_path: str | Path = config.SPONSORS_PATH,
    use_llm: bool = True,
) -> dict[str, Any]:
    """Curate validated items into the Generative UI newsletter dictionary."""
    now_utc = datetime.now(timezone.utc)
    edition_date = now_utc.strftime("%Y-%m-%d")
    edition_label = now_utc.strftime("%b %d, %Y")
    sponsor = load_active_sponsor(sponsors_path)

    if use_llm and items:
        prompt = _build_llm_prompt(items, edition_label)
        llm_raw = _call_gemini(prompt)
        if llm_raw is None:
            llm_raw = _call_groq(prompt)
        if llm_raw is not None:
            sanitized = _sanitize_llm_output(
                llm_raw, items, edition_date, edition_label, sponsor, now_utc=now_utc
            )
            if sanitized is not None:
                return sanitized

    return _deterministic_curate(
        items, edition_date, edition_label, sponsor, now_utc=now_utc
    )
