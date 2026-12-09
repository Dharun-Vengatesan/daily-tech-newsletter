"""Sponsor loading and LLM/deterministic newsletter curation module."""

from __future__ import annotations

from datetime import date, datetime, timezone
import json
import logging
from pathlib import Path
import re
from typing import Any

import requests

from src import config
from src.validator import normalize_url

logger = logging.getLogger(__name__)

_SPONSOR_FIELDS = ("name", "tagline", "description", "cta_text", "cta_url", "badge")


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


def _shorten_preview(text: str, max_chars: int = 210) -> str:
    """Trim a story summary to a crisp 1-2 sentence preview."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return ""
    # Take at most the first 2 sentences if concise
    sentences = re.split(r"(?<=[.!?])\s+", cleaned)
    if len(sentences) >= 2:
        two = f"{sentences[0]} {sentences[1]}".strip()
        if len(two) <= max_chars:
            return two
    if len(cleaned) <= max_chars:
        return cleaned
    cut = cleaned[: max_chars - 1].rsplit(" ", 1)[0].rstrip(".,;:")
    return f"{cut}..." if cut else f"{cleaned[: max_chars - 3]}..."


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


def _build_llm_prompt(items: list[dict[str, Any]], edition_date_label: str) -> str:
    """Build a compact prompt listing validated candidate items for curation."""
    tech = [it for it in items if it.get("category") == "tech"][:25]
    science = [it for it in items if it.get("category") == "science"][:20]
    hackathons = [it for it in items if it.get("category") == "hackathon"][:15]

    payload = {
        "edition_date": edition_date_label,
        "limits": {
            "tech_stories": config.MAX_TECH_STORIES,
            "science_stories": config.MAX_SCIENCE_STORIES,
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
        "Select the most impactful, non-redundant items strictly from the provided candidates.\n"
        "GEOGRAPHY RULE: Prioritize an India-first blend (~70-80% Indian tech, startups, AI, ISRO/Indian science, "
        "and India hackathons, complemented by 1-2 top global breakthroughs when impactful).\n"
        "PREVIEW RULE: Write each `summary` as a tight 1-2 sentence preview (max ~200 chars) so readers can skim and click the follow link.\n"
        "PLACE RULE: Set `place` on every story to a concise location badge (e.g., 'Bengaluru', 'ISRO · Sriharikota', 'IIT Madras · Chennai', 'Pan-India', or 'Global').\n"
        "CRITICAL RULE: Copy each selected item's `url` verbatim from the candidate list. "
        "NEVER invent, shorten, or alter any URL.\n\n"
        "Return a single JSON object with keys:\n"
        "- issue_title (string)\n"
        "- subject_line (string, concise and engaging, max 70 chars)\n"
        "- preview_text (string, max 120 chars)\n"
        "- intro_note (string, 2 crisp editorial sentences summarizing today's India + global highlights)\n"
        "- tech_stories: array of {title, url, source, place, summary} (up to limits.tech_stories)\n"
        "- science_stories: array of {title, url, source, place, summary} (up to limits.science_stories)\n"
        "- hackathons: array of {title, url, source, deadline, location, prize, summary} (up to limits.hackathons)\n\n"
        f"INPUT DATA:\n{json.dumps(payload, ensure_ascii=False)}"
    )


def _gemini_response_schema() -> dict[str, Any]:
    """Return the JSON schema used for Gemini structured outputs."""
    story_schema = {
        "type": "OBJECT",
        "properties": {
            "title": {"type": "STRING"},
            "url": {"type": "STRING"},
            "source": {"type": "STRING"},
            "place": {"type": "STRING"},
            "summary": {"type": "STRING"},
        },
        "required": ["title", "url", "source", "place", "summary"],
    }
    hackathon_schema = {
        "type": "OBJECT",
        "properties": {
            "title": {"type": "STRING"},
            "url": {"type": "STRING"},
            "source": {"type": "STRING"},
            "deadline": {"type": "STRING", "nullable": True},
            "location": {"type": "STRING", "nullable": True},
            "prize": {"type": "STRING", "nullable": True},
            "summary": {"type": "STRING"},
        },
        "required": ["title", "url", "source", "summary"],
    }
    return {
        "type": "OBJECT",
        "properties": {
            "issue_title": {"type": "STRING"},
            "subject_line": {"type": "STRING"},
            "preview_text": {"type": "STRING"},
            "intro_note": {"type": "STRING"},
            "tech_stories": {"type": "ARRAY", "items": story_schema},
            "science_stories": {"type": "ARRAY", "items": story_schema},
            "hackathons": {"type": "ARRAY", "items": hackathon_schema},
        },
        "required": [
            "issue_title",
            "subject_line",
            "preview_text",
            "intro_note",
            "tech_stories",
            "science_stories",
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
                        "content": "You are a precise tech and science newsletter editor. Respond only with valid JSON.",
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


def _sanitize_llm_output(
    llm_data: dict[str, Any],
    items: list[dict[str, Any]],
    edition_date: str,
    edition_label: str,
    sponsor: dict[str, str] | None,
) -> dict[str, Any] | None:
    """Validate LLM-selected entries against input items so no URL can be invented."""
    allowed = _build_allowed_lookup(items)
    used_urls: set[str] = set()

    def _clean_stories(entries: Any, limit: int) -> list[dict[str, str]]:
        cleaned: list[dict[str, str]] = []
        if not isinstance(entries, list):
            return cleaned
        for entry in entries:
            if len(cleaned) >= limit or not isinstance(entry, dict):
                break
            src_item = _resolve_candidate(entry.get("url"), allowed)
            if src_item is None:
                continue
            canonical_url = src_item["url"]
            if canonical_url in used_urls:
                continue
            used_urls.add(canonical_url)
            cleaned.append(
                {
                    "title": str(entry.get("title") or src_item["title"]).strip(),
                    "url": canonical_url,
                    "source": src_item["source"],
                    "place": str(
                        entry.get("place") or src_item.get("place") or "Global"
                    ).strip(),
                    "summary": _shorten_preview(
                        str(entry.get("summary") or src_item["summary"] or "").strip()
                    ),
                }
            )
        return cleaned

    def _clean_hackathons(entries: Any, limit: int) -> list[dict[str, Any]]:
        cleaned: list[dict[str, Any]] = []
        if not isinstance(entries, list):
            return cleaned
        for entry in entries:
            if len(cleaned) >= limit or not isinstance(entry, dict):
                break
            src_item = _resolve_candidate(entry.get("url"), allowed)
            if src_item is None:
                continue
            canonical_url = src_item["url"]
            if canonical_url in used_urls:
                continue
            used_urls.add(canonical_url)
            cleaned.append(
                {
                    "title": str(entry.get("title") or src_item["title"]).strip(),
                    "url": canonical_url,
                    "source": src_item["source"],
                    "deadline": _format_deadline(entry.get("deadline") or src_item.get("deadline")),
                    "location": str(
                        entry.get("location")
                        or src_item.get("location")
                        or src_item.get("place")
                        or "Pan-India"
                    ).strip(),
                    "prize": entry.get("prize") or src_item.get("prize"),
                    "summary": _shorten_preview(
                        str(entry.get("summary") or src_item["summary"] or "").strip(),
                        max_chars=180,
                    ),
                }
            )
        return cleaned

    tech_stories = _clean_stories(llm_data.get("tech_stories"), config.MAX_TECH_STORIES)
    science_stories = _clean_stories(
        llm_data.get("science_stories"), config.MAX_SCIENCE_STORIES
    )
    hackathons = _clean_hackathons(llm_data.get("hackathons"), config.MAX_HACKATHONS)

    if items and not (tech_stories or science_stories or hackathons):
        return None

    included_urls = [
        *[s["url"] for s in tech_stories],
        *[s["url"] for s in science_stories],
        *[h["url"] for h in hackathons],
    ]

    return {
        "edition_date": edition_date,
        "issue_title": str(
            llm_data.get("issue_title")
            or f"Daily Tech, Science & Hackathon Radar — {edition_label}"
        ).strip(),
        "subject_line": str(
            llm_data.get("subject_line")
            or f"Tech, Science & Hackathons ({edition_label})"
        ).strip(),
        "preview_text": str(
            llm_data.get("preview_text")
            or "Today's top engineering stories, science breakthroughs, and upcoming hackathons."
        ).strip(),
        "intro_note": str(
            llm_data.get("intro_note")
            or "Here is today's curated radar across software, science, and active hackathons."
        ).strip(),
        "tech_stories": tech_stories,
        "science_stories": science_stories,
        "hackathons": hackathons,
        "sponsor": sponsor,
        "included_urls": included_urls,
    }


def _is_india_item(item: dict[str, Any]) -> bool:
    region = str(item.get("region") or "").strip().lower()
    place = str(item.get("place") or "").strip().lower()
    if region == "india":
        return True
    if region == "global":
        return False
    return bool(place and place not in {"global", "online"})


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


def _deterministic_curate(
    items: list[dict[str, Any]],
    edition_date: str,
    edition_label: str,
    sponsor: dict[str, str] | None,
) -> dict[str, Any]:
    """Rule-based curation fallback requiring no external LLM API."""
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

    tech_stories = [
        {
            "title": it["title"],
            "url": it["url"],
            "source": it["source"],
            "place": str(it.get("place") or "Global"),
            "summary": _shorten_preview(it.get("summary") or f"Reported by {it['source']}."),
        }
        for it in tech_items
    ]
    science_stories = [
        {
            "title": it["title"],
            "url": it["url"],
            "source": it["source"],
            "place": str(it.get("place") or "Global"),
            "summary": _shorten_preview(it.get("summary") or f"Published by {it['source']}."),
        }
        for it in science_items
    ]
    hackathons = [
        {
            "title": it["title"],
            "url": it["url"],
            "source": it["source"],
            "deadline": _format_deadline(it.get("deadline")),
            "location": str(it.get("location") or it.get("place") or "Pan-India"),
            "prize": it.get("prize"),
            "summary": _shorten_preview(
                it.get("summary") or f"Open hackathon via {it['source']}.",
                max_chars=180,
            ),
        }
        for it in hackathon_items
    ]

    lead_title = (
        tech_stories[0]["title"]
        if tech_stories
        else (science_stories[0]["title"] if science_stories else "Today's Radar")
    )
    subject_lead = lead_title[:48].rstrip()
    subject_line = f"India Tech & Science Radar: {subject_lead}"
    if len(lead_title) > 48:
        subject_line += "..."

    included_urls = [
        *[s["url"] for s in tech_stories],
        *[s["url"] for s in science_stories],
        *[h["url"] for h in hackathons],
    ]

    return {
        "edition_date": edition_date,
        "issue_title": f"India Tech, Science & Hackathon Radar — {edition_label}",
        "subject_line": subject_line,
        "preview_text": (
            f"{len(tech_stories)} tech stories, {len(science_stories)} science updates, "
            f"and {len(hackathons)} open hackathons across India & global hubs."
        ),
        "intro_note": (
            f"Good morning! Today's India-first briefing highlights {len(tech_stories)} tech developments, "
            f"{len(science_stories)} science findings, and {len(hackathons)} active hackathons with verified links and places."
        ),
        "tech_stories": tech_stories,
        "science_stories": science_stories,
        "hackathons": hackathons,
        "sponsor": sponsor,
        "included_urls": included_urls,
    }


def curate_newsletter(
    items: list[dict[str, Any]],
    sponsors_path: str | Path = config.SPONSORS_PATH,
    use_llm: bool = True,
) -> dict[str, Any]:
    """Curate validated items into the structured newsletter dictionary."""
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
                llm_raw, items, edition_date, edition_label, sponsor
            )
            if sanitized is not None:
                return sanitized

    return _deterministic_curate(items, edition_date, edition_label, sponsor)
