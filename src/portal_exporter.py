"""Portal data exporter for the subscriber-only India Hackathon & News website."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
from typing import Any

from src import config
from src.curator import (
    _clean_headline,
    _clean_story_sentences,
    _format_deadline,
    _is_deadline_closing_soon,
    _is_india_item,
    _parse_iso_date,
    _region_tag_for_item,
    load_active_sponsor,
)
from src.validator import (
    _parse_datetime_utc,
    _parse_deadline_utc,
    normalize_url,
    validate_items,
)

logger = logging.getLogger(__name__)

_KNOWN_INDIA_CITIES: tuple[tuple[str, str], ...] = (
    ("bengaluru", "Bengaluru"),
    ("bangalore", "Bengaluru"),
    ("chennai", "Chennai"),
    ("hyderabad", "Hyderabad"),
    ("mumbai", "Mumbai"),
    ("new delhi", "New Delhi"),
    ("delhi", "Delhi NCR"),
    ("gurugram", "Delhi NCR"),
    ("gurgaon", "Delhi NCR"),
    ("noida", "Delhi NCR"),
    ("pune", "Pune"),
    ("kolkata", "Kolkata"),
    ("ahmedabad", "Ahmedabad"),
    ("kochi", "Kochi"),
    ("thiruvananthapuram", "Thiruvananthapuram"),
    ("jaipur", "Jaipur"),
    ("chandigarh", "Chandigarh"),
    ("indore", "Indore"),
    ("bhubaneswar", "Bhubaneswar"),
    ("guwahati", "Guwahati"),
    ("kanpur", "Kanpur"),
    ("kharagpur", "Kharagpur"),
    ("roorkee", "Roorkee"),
    ("sriharikota", "Sriharikota"),
)


def _extract_city_bucket(place: str, location: str, is_india: bool) -> str:
    combined = f"{place} {location}".lower()
    for token, city in _KNOWN_INDIA_CITIES:
        if token in combined:
            return city
    if "online" in combined or "remote" in combined or "virtual" in combined:
        return "Online · India" if is_india else "Online"
    if is_india:
        return "Pan-India"
    return "Global"


def _extract_mode(place: str, location: str, summary: str) -> str:
    combined = f"{place} {location} {summary}".lower()
    has_online = any(k in combined for k in ("online", "virtual", "remote"))
    has_hybrid = "hybrid" in combined
    has_city = any(token in combined for token, _ in _KNOWN_INDIA_CITIES)
    if has_hybrid or (has_online and has_city):
        return "Hybrid"
    if has_online and not has_city:
        return "Online"
    if has_city:
        return "In-Person"
    return "Online" if "online" in combined else "Hybrid"


def _is_within_date_window(entry: dict[str, Any], today_date: Any) -> bool:
    if not isinstance(entry, dict) or not entry.get("active", False):
        return False
    start = _parse_iso_date(entry.get("start_date"))
    end = _parse_iso_date(entry.get("end_date"))
    if start and today_date < start:
        return False
    if end and today_date > end:
        return False
    return True


def _load_portal_monetization(
    sponsors_path: str | Path = config.SPONSORS_PATH,
    now_utc: datetime | None = None,
) -> tuple[dict[str, str] | None, list[dict[str, Any]], list[dict[str, Any]]]:
    """Load active sponsor, featured hackathons, and partner deals from sponsors.json."""
    active_sponsor = load_active_sponsor(sponsors_path)
    target = Path(sponsors_path)
    if not target.exists():
        return active_sponsor, [], []

    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Failed reading portal monetization config from %s: %s", target, exc)
        return active_sponsor, [], []

    if not isinstance(raw, dict):
        return active_sponsor, [], []

    today = (now_utc or datetime.now(timezone.utc)).date()

    featured_hackathons: list[dict[str, Any]] = []
    for entry in raw.get("featured_hackathons") or []:
        if not _is_within_date_window(entry, today):
            continue
        title = str(entry.get("title") or entry.get("name") or "").strip()
        url = str(entry.get("url") or entry.get("cta_url") or "").strip()
        if not title or not url:
            continue
        place = str(entry.get("place") or entry.get("location") or "Pan-India").strip()
        location = str(entry.get("location") or place).strip()
        featured_hackathons.append(
            {
                "title": title,
                "url": url,
                "source": str(entry.get("source") or "Featured Partner").strip(),
                "category": "hackathon",
                "summary": str(entry.get("summary") or entry.get("description") or "").strip(),
                "deadline": str(entry.get("deadline") or "").strip() or None,
                "starts_at": str(entry.get("starts_at") or "").strip() or None,
                "ends_at": str(entry.get("ends_at") or "").strip() or None,
                "prize": str(entry.get("prize") or entry.get("prize_pool") or "").strip() or None,
                "location": location,
                "place": place,
                "region": "india",
                "is_featured": True,
                "badge": str(entry.get("badge") or "Featured").strip() or "Featured",
                "score": 10_000,
            }
        )

    partner_deals: list[dict[str, Any]] = []
    for entry in raw.get("partner_deals") or []:
        if not _is_within_date_window(entry, today):
            continue
        name = str(entry.get("name") or "").strip()
        cta_url = str(entry.get("cta_url") or entry.get("url") or "").strip()
        if not name or not cta_url:
            continue
        partner_deals.append(
            {
                "id": str(entry.get("id") or name.lower().replace(" ", "-")).strip(),
                "name": name,
                "tagline": str(entry.get("tagline") or "").strip(),
                "description": str(entry.get("description") or "").strip(),
                "perk_value": str(entry.get("perk_value") or "").strip(),
                "cta_text": str(entry.get("cta_text") or "Claim Partner Deal").strip(),
                "cta_url": cta_url,
                "badge": str(entry.get("badge") or "Partner Link").strip(),
            }
        )

    return active_sponsor, featured_hackathons, partner_deals


def _classify_hackathon_status(
    item: dict[str, Any],
    now_utc: datetime,
) -> tuple[str, str, bool]:
    """Return (status, status_label, is_closing_soon)."""
    raw_deadline = item.get("ends_at") or item.get("deadline")
    closing_soon = _is_deadline_closing_soon(raw_deadline, now_utc) or _is_deadline_closing_soon(
        item.get("deadline"), now_utc
    )

    starts_dt, starts_date_only = _parse_datetime_utc(item.get("starts_at"))
    ends_dt = _parse_deadline_utc(raw_deadline) if isinstance(raw_deadline, str) else None

    if starts_dt is not None:
        if starts_date_only:
            starts_dt = starts_dt.replace(hour=0, minute=0, second=0)
        if starts_dt <= now_utc and (ends_dt is None or ends_dt >= now_utc):
            return "happening_now", "Happening Now", closing_soon

    if closing_soon:
        return "closing_soon", "Closing Soon", True

    return "upcoming", "Upcoming", False


def _normalize_hackathon_card(
    item: dict[str, Any],
    now_utc: datetime,
) -> dict[str, Any]:
    title = _clean_headline(str(item.get("title") or ""))
    source = str(item.get("source") or "Hackathon").strip()
    is_india = _is_india_item(item) or source in {"Devfolio", "Unstop"}
    place = _region_tag_for_item(item)
    location = str(item.get("location") or place).strip()
    city = _extract_city_bucket(place, location, is_india)
    mode = _extract_mode(place, location, str(item.get("summary") or ""))

    raw_deadline = item.get("deadline") or item.get("ends_at")
    formatted_deadline = _format_deadline(raw_deadline)
    status, status_label, is_closing_soon = _classify_hackathon_status(item, now_utc)

    raw_summary = str(item.get("summary") or "").strip()
    summary = _clean_story_sentences(
        raw_summary,
        headline=title,
        source_name=source,
        region_tag=place,
        category="hackathon",
        max_sentences=2,
        max_chars=240,
        location=place,
    )

    deadline_dt = (
        _parse_deadline_utc(str(raw_deadline))
        if isinstance(raw_deadline, str) and raw_deadline.strip()
        else None
    )

    return {
        "title": title,
        "url": str(item.get("url") or "").strip(),
        "source": source,
        "place": place,
        "city": city,
        "mode": mode,
        "is_india": is_india,
        "status": status,
        "status_label": status_label,
        "is_closing_soon": is_closing_soon,
        "deadline": formatted_deadline,
        "deadline_iso": deadline_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if deadline_dt else None,
        "starts_at": item.get("starts_at"),
        "ends_at": item.get("ends_at"),
        "prize_pool": str(item.get("prize") or "").strip() or None,
        "summary": summary,
        "is_featured": bool(item.get("is_featured", False)),
        "badge": str(item.get("badge") or "").strip() or None,
        "score": int(item.get("score") or 0),
    }


def _collect_active_hackathons(
    validated_email_items: list[dict[str, Any]],
    all_raw_items: list[dict[str, Any]] | None,
    check_http: bool,
    featured_hackathons: list[dict[str, Any]],
    now_utc: datetime,
) -> list[dict[str, Any]]:
    """Gather all unexpired hackathons (ignoring sent_urls cache so ongoing events remain on web)."""
    raw_hackathons = [
        it
        for it in (all_raw_items if all_raw_items is not None else validated_email_items)
        if isinstance(it, dict) and str(it.get("category") or "").strip().lower() == "hackathon"
    ]

    verified_urls = {
        normalize_url(str(it.get("url") or ""))
        for it in validated_email_items
        if isinstance(it, dict) and it.get("url")
    }

    if all_raw_items is not None:
        if check_http:
            already_ok = [
                it for it in raw_hackathons if normalize_url(str(it.get("url") or "")) in verified_urls
            ]
            needs_check = [
                it for it in raw_hackathons if normalize_url(str(it.get("url") or "")) not in verified_urls
            ]
            validated_extra = validate_items(needs_check, sent_urls=set(), check_http=True)
            pool = validate_items(already_ok, sent_urls=set(), check_http=False) + validated_extra
        else:
            pool = validate_items(raw_hackathons, sent_urls=set(), check_http=False)
    else:
        pool = validate_items(raw_hackathons, sent_urls=set(), check_http=False)

    combined_raw = list(featured_hackathons) + pool
    deduped: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for raw in combined_raw:
        norm = normalize_url(str(raw.get("url") or ""))
        if not norm or norm in seen_urls:
            continue
        seen_urls.add(norm)
        deduped.append(_normalize_hackathon_card(raw, now_utc))

    status_rank = {"happening_now": 0, "closing_soon": 1, "upcoming": 2}
    max_iso = "9999-12-31T23:59:59Z"

    deduped.sort(
        key=lambda card: (
            0 if card["is_featured"] else 1,
            0 if card["is_india"] else 1,
            status_rank.get(card["status"], 3),
            card["deadline_iso"] or max_iso,
            -card["score"],
        )
    )
    return deduped


def _collect_portal_news(
    validated_email_items: list[dict[str, Any]],
    newsletter_data: dict[str, Any],
) -> list[dict[str, Any]]:
    """Build the full subscriber news list preserving curated generative components + extra validated news."""
    cards: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    hero = newsletter_data.get("hero_card")
    if isinstance(hero, dict) and hero.get("url"):
        norm = normalize_url(str(hero["url"]))
        if norm:
            seen_urls.add(norm)
            cards.append(
                {
                    "component_type": "hero_card",
                    "headline": hero.get("headline", ""),
                    "summary": hero.get("summary", ""),
                    "why_it_matters": hero.get("why_it_matters", ""),
                    "metric_badge": hero.get("metric_badge"),
                    "region_tag": hero.get("region_tag", "Pan-India"),
                    "source_name": hero.get("source_name", "Radar"),
                    "url": hero.get("url", ""),
                }
            )

    for m in newsletter_data.get("metric_cards") or []:
        if not isinstance(m, dict) or not m.get("url"):
            continue
        norm = normalize_url(str(m["url"]))
        if not norm or norm in seen_urls:
            continue
        seen_urls.add(norm)
        cards.append(
            {
                "component_type": "metric_card",
                "headline": m.get("headline", ""),
                "summary": m.get("one_line_hook", ""),
                "stat_value": m.get("stat_value", ""),
                "stat_label": m.get("stat_label", ""),
                "region_tag": m.get("region_tag", "Pan-India"),
                "source_name": m.get("source_name", "Radar"),
                "url": m.get("url", ""),
            }
        )

    for c in newsletter_data.get("compact_items") or []:
        if not isinstance(c, dict) or not c.get("url"):
            continue
        norm = normalize_url(str(c["url"]))
        if not norm or norm in seen_urls:
            continue
        seen_urls.add(norm)
        cards.append(
            {
                "component_type": "compact_item",
                "headline": c.get("headline", ""),
                "summary": c.get("one_line_hook", ""),
                "region_tag": c.get("region_tag", "Pan-India"),
                "source_name": c.get("source_name", "Radar"),
                "url": c.get("url", ""),
            }
        )

    for raw in validated_email_items:
        if len(cards) >= 18:
            break
        if not isinstance(raw, dict):
            continue
        cat = str(raw.get("category") or "").strip().lower()
        if cat not in {"tech", "science"}:
            continue
        url = str(raw.get("url") or "").strip()
        norm = normalize_url(url)
        if not norm or norm in seen_urls:
            continue
        seen_urls.add(norm)
        headline = _clean_headline(str(raw.get("title") or ""))
        source_name = str(raw.get("source") or "Industry Feed").strip()
        region_tag = _region_tag_for_item(raw)
        summary = _clean_story_sentences(
            str(raw.get("summary") or ""),
            headline=headline,
            source_name=source_name,
            region_tag=region_tag,
            category=cat,
            max_sentences=1,
            max_chars=220,
        )
        cards.append(
            {
                "component_type": "compact_item",
                "headline": headline,
                "summary": summary,
                "region_tag": region_tag,
                "source_name": source_name,
                "url": url,
            }
        )

    return cards


def build_portal_snapshot(
    *,
    validated_email_items: list[dict[str, Any]],
    newsletter_data: dict[str, Any],
    all_raw_items: list[dict[str, Any]] | None = None,
    check_http: bool = False,
    sponsors_path: str | Path = config.SPONSORS_PATH,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Build the complete portal JSON payload (protected subscriber view + sanitized public teaser)."""
    now = now_utc or datetime.now(timezone.utc)
    active_sponsor, featured_hackathons, partner_deals = _load_portal_monetization(
        sponsors_path=sponsors_path,
        now_utc=now,
    )

    hackathons = _collect_active_hackathons(
        validated_email_items=validated_email_items,
        all_raw_items=all_raw_items,
        check_http=check_http,
        featured_hackathons=featured_hackathons,
        now_utc=now,
    )
    news_feed = _collect_portal_news(validated_email_items, newsletter_data)

    india_hackathons = [h for h in hackathons if h["is_india"]]
    global_hackathons = [h for h in hackathons if not h["is_india"]]
    happening_now_count = sum(1 for h in hackathons if h["status"] == "happening_now")
    closing_soon_count = sum(1 for h in hackathons if h["is_closing_soon"])

    city_counts_map: dict[str, int] = {}
    for h in india_hackathons:
        city = h["city"]
        city_counts_map[city] = city_counts_map.get(city, 0) + 1
    city_counts = [
        {"city": city, "count": count}
        for city, count in sorted(city_counts_map.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    edition_date = str(
        newsletter_data.get("edition_date") or now.strftime("%B %d, %Y")
    ).strip()

    teaser = {
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "edition_date": edition_date,
        "issue_title": newsletter_data.get("issue_title", "Daily Tech, Science & Hackathon Radar"),
        "counts": {
            "total_hackathons": len(hackathons),
            "india_hackathons": len(india_hackathons),
            "global_hackathons": len(global_hackathons),
            "happening_now": happening_now_count,
            "closing_soon": closing_soon_count,
            "daily_signals": len(news_feed),
        },
        "cities": city_counts,
        "preview_hackathons": [
            {
                "title": h["title"],
                "source": h["source"],
                "place": h["place"],
                "city": h["city"],
                "mode": h["mode"],
                "status": h["status"],
                "status_label": h["status_label"],
                "deadline": h["deadline"],
                "prize_pool": h["prize_pool"],
                "is_featured": h["is_featured"],
            }
            for h in (india_hackathons or hackathons)[:4]
        ],
        "preview_signals": [
            {
                "component_type": n["component_type"],
                "headline": n["headline"],
                "region_tag": n["region_tag"],
                "source_name": n["source_name"],
            }
            for n in news_feed[:3]
        ],
        "active_sponsor": active_sponsor,
    }

    return {
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "edition_date": edition_date,
        "issue_title": newsletter_data.get("issue_title", "Daily Tech, Science & Hackathon Radar"),
        "intro_note": newsletter_data.get("intro_note", ""),
        "read_time_minutes": newsletter_data.get("read_time_minutes", 4),
        "total_signals": len(news_feed),
        "curated": {
            "hero_card": newsletter_data.get("hero_card"),
            "metric_cards": newsletter_data.get("metric_cards") or [],
            "compact_items": newsletter_data.get("compact_items") or [],
        },
        "news_feed": news_feed,
        "hackathons": hackathons,
        "counts": teaser["counts"],
        "cities": city_counts,
        "sponsor": active_sponsor,
        "partner_deals": partner_deals,
        "teaser": teaser,
    }


def write_portal_files(
    snapshot: dict[str, Any],
    *,
    snapshot_path: str | Path = config.PORTAL_SNAPSHOT_PATH,
    archive_path: str | Path = config.PORTAL_ARCHIVE_PATH,
    max_editions: int = config.MAX_ARCHIVE_EDITIONS,
) -> tuple[Path, Path]:
    """Persist portal_snapshot.json and update rolling issue archive.json."""
    snap_target = Path(snapshot_path)
    snap_target.parent.mkdir(parents=True, exist_ok=True)
    snap_target.write_text(
        json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    arch_target = Path(archive_path)
    arch_target.parent.mkdir(parents=True, exist_ok=True)
    editions: list[dict[str, Any]] = []
    if arch_target.exists():
        try:
            existing = json.loads(arch_target.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and isinstance(existing.get("editions"), list):
                editions = [e for e in existing["editions"] if isinstance(e, dict)]
        except Exception as exc:
            logger.warning("Failed reading existing archive from %s: %s", arch_target, exc)

    edition_entry = {
        "edition_date": snapshot.get("edition_date", ""),
        "generated_at": snapshot.get("generated_at", ""),
        "issue_title": snapshot.get("issue_title", ""),
        "intro_note": snapshot.get("intro_note", ""),
        "curated": snapshot.get("curated", {}),
        "total_signals": snapshot.get("total_signals", 0),
    }

    editions = [e for e in editions if e.get("edition_date") != edition_entry["edition_date"]]
    editions.insert(0, edition_entry)
    editions = editions[:max_editions]

    arch_payload = {
        "updated_at": snapshot.get("generated_at", ""),
        "editions": editions,
    }
    arch_target.write_text(
        json.dumps(arch_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return snap_target, arch_target
