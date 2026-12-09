"""HTML and plain-text newsletter renderer using Jinja2."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from jinja2 import Environment, FileSystemLoader, select_autoescape

_DEFAULT_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
_ALLOWED_SCHEMES = {"", "http", "https", "mailto"}


def _get_config_value(name: str, default: Any = None) -> Any:
    """Safely read a setting from src.config (module-level or Config object)."""
    try:
        from src import config as cfg
    except Exception:
        return default

    if hasattr(cfg, name):
        return getattr(cfg, name)
    config_obj = getattr(cfg, "Config", None) or getattr(cfg, "settings", None)
    if config_obj is not None and hasattr(config_obj, name):
        return getattr(config_obj, name)
    return default


def _sanitize_url(url: Any, fallback: str = "#") -> str:
    """Ensure URLs use safe schemes before inserting into email links."""
    if not isinstance(url, str):
        return fallback
    cleaned = url.strip()
    if not cleaned:
        return fallback
    scheme = urlparse(cleaned).scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        return fallback
    return cleaned


def _normalize_legacy_stories(stories: Any) -> list[dict[str, str]]:
    """Normalize legacy tech_stories/science_stories entries if passed directly."""
    if not isinstance(stories, list):
        return []
    normalized: list[dict[str, str]] = []
    for item in stories:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("headline") or "").strip()
        if not title:
            continue
        raw_url = item.get("url")
        url = _sanitize_url(raw_url, fallback="") if raw_url else ""
        normalized.append(
            {
                "title": title,
                "url": url,
                "source": str(item.get("source") or item.get("source_name") or "").strip(),
                "place": str(item.get("place") or item.get("region_tag") or "").strip(),
                "summary": str(item.get("summary") or "").strip(),
                "why_it_matters": str(item.get("why_it_matters") or "").strip(),
            }
        )
    return normalized


def _normalize_hero_card(hero: Any) -> dict[str, Any] | None:
    if not isinstance(hero, dict):
        return None
    headline = str(hero.get("headline") or hero.get("title") or "").strip()
    if not headline:
        return None
    raw_url = hero.get("url")
    url = _sanitize_url(raw_url, fallback="") if raw_url else ""
    metric_badge = str(hero.get("metric_badge") or "").strip() or None
    return {
        "component_type": "hero_card",
        "headline": headline,
        "summary": str(hero.get("summary") or "").strip(),
        "why_it_matters": str(hero.get("why_it_matters") or "").strip(),
        "metric_badge": metric_badge,
        "region_tag": str(hero.get("region_tag") or hero.get("place") or "Global").strip(),
        "source_name": str(hero.get("source_name") or hero.get("source") or "").strip(),
        "url": url,
    }


def _normalize_metric_cards(cards: Any) -> list[dict[str, str]]:
    if not isinstance(cards, list):
        return []
    normalized: list[dict[str, str]] = []
    for item in cards:
        if not isinstance(item, dict):
            continue
        headline = str(item.get("headline") or item.get("title") or "").strip()
        if not headline:
            continue
        raw_url = item.get("url")
        url = _sanitize_url(raw_url, fallback="") if raw_url else ""
        normalized.append(
            {
                "component_type": "metric_card",
                "stat_value": str(item.get("stat_value") or "").strip(),
                "stat_label": str(item.get("stat_label") or "").strip(),
                "headline": headline,
                "one_line_hook": str(
                    item.get("one_line_hook") or item.get("summary") or ""
                ).strip(),
                "region_tag": str(
                    item.get("region_tag") or item.get("place") or "Global"
                ).strip(),
                "source_name": str(
                    item.get("source_name") or item.get("source") or ""
                ).strip(),
                "url": url,
            }
        )
    return normalized


def _chunk_metric_rows(metric_cards: list[dict[str, str]]) -> list[list[dict[str, str]]]:
    """Group metric cards into pairs of two for email-safe 2-column Bento grid rows."""
    return [metric_cards[i : i + 2] for i in range(0, len(metric_cards), 2)]


def _normalize_compact_items(items: Any) -> list[dict[str, str]]:
    if not isinstance(items, list):
        return []
    normalized: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        headline = str(item.get("headline") or item.get("title") or "").strip()
        if not headline:
            continue
        raw_url = item.get("url")
        url = _sanitize_url(raw_url, fallback="") if raw_url else ""
        normalized.append(
            {
                "component_type": "compact_item",
                "headline": headline,
                "one_line_hook": str(
                    item.get("one_line_hook") or item.get("summary") or ""
                ).strip(),
                "region_tag": str(
                    item.get("region_tag") or item.get("place") or "Global"
                ).strip(),
                "source_name": str(
                    item.get("source_name") or item.get("source") or ""
                ).strip(),
                "url": url,
            }
        )
    return normalized


def _normalize_hackathons(hackathons: Any) -> list[dict[str, Any]]:
    if not isinstance(hackathons, list):
        return []
    normalized: list[dict[str, Any]] = []
    for item in hackathons:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        raw_url = item.get("url")
        url = _sanitize_url(raw_url, fallback="") if raw_url else ""
        prize_pool = str(item.get("prize_pool") or item.get("prize") or "").strip() or None
        normalized.append(
            {
                "title": title,
                "url": url,
                "source": str(item.get("source") or "").strip(),
                "deadline": str(item.get("deadline") or "").strip() or None,
                "location": str(item.get("location") or "").strip(),
                "prize_pool": prize_pool,
                "prize": prize_pool or "",
                "is_closing_soon": bool(item.get("is_closing_soon", False)),
                "summary": str(item.get("summary") or "").strip(),
            }
        )
    return normalized


def _normalize_sponsor(sponsor: Any) -> dict[str, str] | None:
    if not isinstance(sponsor, dict):
        return None
    name = str(sponsor.get("name") or "").strip()
    if not name:
        return None
    raw_cta_url = sponsor.get("cta_url")
    cta_url = _sanitize_url(raw_cta_url, fallback="") if raw_cta_url else ""
    return {
        "name": name,
        "tagline": str(sponsor.get("tagline") or "").strip(),
        "description": str(sponsor.get("description") or "").strip(),
        "cta_text": str(sponsor.get("cta_text") or "Learn More").strip(),
        "cta_url": cta_url,
        "badge": str(sponsor.get("badge") or "SPONSOR SPOTLIGHT").strip(),
    }


def _build_context(
    newsletter_data: dict[str, Any],
    unsubscribe_url: str | None = None,
) -> dict[str, Any]:
    data = newsletter_data if isinstance(newsletter_data, dict) else {}
    resolved_unsub = (
        unsubscribe_url
        or data.get("unsubscribe_url")
        or _get_config_value("UNSUBSCRIBE_URL", "")
        or "#unsubscribe"
    )

    hero_card = _normalize_hero_card(data.get("hero_card"))
    metric_cards = _normalize_metric_cards(data.get("metric_cards"))
    compact_items = _normalize_compact_items(data.get("compact_items"))

    # Legacy fallback when called with tech_stories / science_stories directly.
    if hero_card is None and not metric_cards and not compact_items:
        legacy_stories = _normalize_legacy_stories(
            data.get("tech_stories")
        ) + _normalize_legacy_stories(data.get("science_stories"))
        if legacy_stories:
            first = legacy_stories[0]
            hero_card = {
                "component_type": "hero_card",
                "headline": first["title"],
                "summary": first["summary"],
                "why_it_matters": first["why_it_matters"],
                "metric_badge": None,
                "region_tag": first["place"] or "Global",
                "source_name": first["source"],
                "url": first["url"],
            }
            compact_items = [
                {
                    "component_type": "compact_item",
                    "headline": story["title"],
                    "one_line_hook": story["summary"] or story["why_it_matters"],
                    "region_tag": story["place"] or "Global",
                    "source_name": story["source"],
                    "url": story["url"],
                }
                for story in legacy_stories[1:]
            ]

    hackathons = _normalize_hackathons(data.get("hackathons"))
    computed_signals = (
        (1 if hero_card else 0)
        + len(metric_cards)
        + len(compact_items)
        + len(hackathons)
    )

    raw_total_signals = data.get("total_signals")
    total_signals = (
        int(raw_total_signals)
        if isinstance(raw_total_signals, int) and raw_total_signals > 0
        else computed_signals
    )

    raw_read_time = data.get("read_time_minutes")
    read_time_minutes = (
        int(raw_read_time)
        if isinstance(raw_read_time, int) and raw_read_time > 0
        else max(1, (total_signals + 2) // 3)
    )

    return {
        "edition_date": str(data.get("edition_date") or "").strip(),
        "issue_title": str(data.get("issue_title") or "").strip(),
        "subject_line": str(data.get("subject_line") or "").strip(),
        "preview_text": str(data.get("preview_text") or "").strip(),
        "intro_note": str(data.get("intro_note") or "").strip(),
        "read_time_minutes": read_time_minutes,
        "total_signals": total_signals,
        "hero_card": hero_card,
        "metric_cards": metric_cards,
        "metric_rows": _chunk_metric_rows(metric_cards),
        "compact_items": compact_items,
        "hackathons": hackathons,
        "sponsor": _normalize_sponsor(data.get("sponsor")),
        "unsubscribe_url": _sanitize_url(resolved_unsub, fallback="#unsubscribe"),
    }


def _format_source_region(source_name: str, region_tag: str) -> str:
    parts = [p for p in (source_name, region_tag) if p]
    return f" [{' · '.join(parts)}]" if parts else ""


def _render_plain_text(ctx: dict[str, Any]) -> str:
    """Format a clean, readable plain-text email version for multipart MIME."""
    lines: list[str] = []
    header = "DAILY TECH, SCIENCE & HACKATHON RADAR"
    if ctx["edition_date"]:
        header = f"{header} — {ctx['edition_date']}"
    lines.append(header)
    lines.append("=" * min(len(header), 72))
    lines.append(
        f"{ctx['read_time_minutes']} MIN READ | {ctx['total_signals']} VERIFIED SIGNALS"
    )
    lines.append("")

    if ctx["issue_title"]:
        lines.append(ctx["issue_title"])
        lines.append("")

    if ctx["intro_note"]:
        lines.append(ctx["intro_note"])
        lines.append("")

    if ctx["hero_card"]:
        hero = ctx["hero_card"]
        lines.append("FEATURED HERO SIGNAL")
        lines.append("-" * 20)
        badge_prefix = f"[{hero['metric_badge']}] " if hero.get("metric_badge") else ""
        meta = _format_source_region(hero["source_name"], hero["region_tag"])
        lines.append(f"{badge_prefix}{hero['headline']}{meta}")
        if hero["summary"]:
            lines.append(hero["summary"])
        if hero["why_it_matters"]:
            lines.append(f"WHY IT MATTERS: {hero['why_it_matters']}")
        if hero["url"]:
            lines.append(f"Read full signal: {hero['url']}")
        lines.append("")

    if ctx["metric_cards"]:
        lines.append("KEY NUMBERS & METRICS")
        lines.append("-" * 21)
        for idx, card in enumerate(ctx["metric_cards"], start=1):
            stat_parts = [p for p in (card["stat_value"], card["stat_label"]) if p]
            stat_prefix = f"[{' — '.join(stat_parts)}] " if stat_parts else ""
            meta = _format_source_region(card["source_name"], card["region_tag"])
            lines.append(f"{idx}. {stat_prefix}{card['headline']}{meta}")
            if card["one_line_hook"]:
                lines.append(f"   {card['one_line_hook']}")
            if card["url"]:
                lines.append(f"   Link: {card['url']}")
            lines.append("")

    if ctx["compact_items"]:
        lines.append("SIGNAL RADAR")
        lines.append("-" * 12)
        for idx, item in enumerate(ctx["compact_items"], start=1):
            meta = _format_source_region(item["source_name"], item["region_tag"])
            lines.append(f"{idx}. {item['headline']}{meta}")
            if item["one_line_hook"]:
                lines.append(f"   {item['one_line_hook']}")
            if item["url"]:
                lines.append(f"   Link: {item['url']}")
            lines.append("")

    if ctx["hackathons"]:
        heading = "Upcoming Hackathons"
        lines.append(heading.upper())
        lines.append("-" * len(heading))
        for idx, hack in enumerate(ctx["hackathons"], start=1):
            urgency = "[CLOSING SOON] " if hack["is_closing_soon"] else ""
            source_tag = f" [{hack['source']}]" if hack["source"] else ""
            lines.append(f"{idx}. {urgency}{hack['title']}{source_tag}")
            meta_parts: list[str] = []
            if hack["location"]:
                meta_parts.append(f"Location: {hack['location']}")
            if hack["deadline"]:
                meta_parts.append(f"Deadline: {hack['deadline']}")
            if hack["prize_pool"]:
                meta_parts.append(f"Prize: {hack['prize_pool']}")
            if meta_parts:
                lines.append(f"   {' | '.join(meta_parts)}")
            if hack["summary"]:
                lines.append(f"   {hack['summary']}")
            if hack["url"]:
                lines.append(f"   Register: {hack['url']}")
            lines.append("")

    if ctx["sponsor"]:
        sponsor = ctx["sponsor"]
        badge = sponsor["badge"] or "SPONSOR SPOTLIGHT"
        lines.append(badge.upper())
        lines.append("-" * len(badge))
        lines.append(sponsor["name"])
        if sponsor["tagline"]:
            lines.append(sponsor["tagline"])
        if sponsor["description"]:
            lines.append(sponsor["description"])
        if sponsor["cta_url"]:
            lines.append(f"{sponsor['cta_text']}: {sponsor['cta_url']}")
        lines.append("")

    lines.append("---")
    lines.append("Delivered daily at 8:00 AM IST.")
    if ctx["unsubscribe_url"]:
        lines.append(f"Unsubscribe: {ctx['unsubscribe_url']}")

    return "\n".join(lines).strip() + "\n"


def render_newsletter(
    newsletter_data: dict[str, Any],
    template_dir: str | Path | None = None,
    unsubscribe_url: str | None = None,
) -> tuple[str, str]:
    """Render newsletter HTML and plain-text bodies from curated newsletter data.

    Returns:
        Tuple of ``(html_body, text_body)``.
    """
    resolved_dir = Path(
        template_dir
        or _get_config_value("TEMPLATES_DIR")
        or _DEFAULT_TEMPLATES_DIR
    )
    if not resolved_dir.exists():
        raise FileNotFoundError(f"Template directory does not exist: {resolved_dir}")

    env = Environment(
        loader=FileSystemLoader(str(resolved_dir)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    template = env.get_template("newsletter.html")
    context = _build_context(newsletter_data, unsubscribe_url=unsubscribe_url)

    html_body = template.render(**context)
    text_body = _render_plain_text(context)
    return html_body, text_body
