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


def _normalize_stories(stories: Any) -> list[dict[str, str]]:
    if not isinstance(stories, list):
        return []
    normalized: list[dict[str, str]] = []
    for item in stories:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        raw_url = item.get("url")
        url = _sanitize_url(raw_url, fallback="") if raw_url else ""
        normalized.append(
            {
                "title": title,
                "url": url,
                "source": str(item.get("source") or "").strip(),
                "place": str(item.get("place") or "").strip(),
                "summary": str(item.get("summary") or "").strip(),
                "why_it_matters": str(item.get("why_it_matters") or "").strip(),
            }
        )
    return normalized


def _normalize_hackathons(hackathons: Any) -> list[dict[str, str]]:
    if not isinstance(hackathons, list):
        return []
    normalized: list[dict[str, str]] = []
    for item in hackathons:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        raw_url = item.get("url")
        url = _sanitize_url(raw_url, fallback="") if raw_url else ""
        normalized.append(
            {
                "title": title,
                "url": url,
                "source": str(item.get("source") or "").strip(),
                "deadline": str(item.get("deadline") or "").strip(),
                "location": str(item.get("location") or "").strip(),
                "prize": str(item.get("prize") or "").strip(),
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
    return {
        "edition_date": str(data.get("edition_date") or "").strip(),
        "issue_title": str(data.get("issue_title") or "").strip(),
        "subject_line": str(data.get("subject_line") or "").strip(),
        "preview_text": str(data.get("preview_text") or "").strip(),
        "intro_note": str(data.get("intro_note") or "").strip(),
        "tech_stories": _normalize_stories(data.get("tech_stories")),
        "science_stories": _normalize_stories(data.get("science_stories")),
        "hackathons": _normalize_hackathons(data.get("hackathons")),
        "sponsor": _normalize_sponsor(data.get("sponsor")),
        "unsubscribe_url": _sanitize_url(resolved_unsub, fallback="#unsubscribe"),
    }


def _render_plain_text(ctx: dict[str, Any]) -> str:
    """Format a clean, readable plain-text email version for multipart MIME."""
    lines: list[str] = []
    header = "DAILY TECH, SCIENCE & HACKATHON RADAR"
    if ctx["edition_date"]:
        header = f"{header} — {ctx['edition_date']}"
    lines.append(header)
    lines.append("=" * min(len(header), 72))

    if ctx["issue_title"]:
        lines.append(ctx["issue_title"])
        lines.append("")

    if ctx["intro_note"]:
        lines.append(ctx["intro_note"])
        lines.append("")

    def append_story_section(heading: str, stories: list[dict[str, str]]) -> None:
        if not stories:
            return
        lines.append(heading.upper())
        lines.append("-" * len(heading))
        for idx, story in enumerate(stories, start=1):
            meta_parts = [p for p in (story["source"], story["place"]) if p]
            meta_tag = f" [{' · '.join(meta_parts)}]" if meta_parts else ""
            lines.append(f"{idx}. {story['title']}{meta_tag}")
            if story["summary"]:
                lines.append(f"   {story['summary']}")
            if story["url"]:
                lines.append(f"   Read full story: {story['url']}")
            lines.append("")

    append_story_section("Tech News", ctx["tech_stories"])
    append_story_section("Science Breakthroughs", ctx["science_stories"])

    if ctx["hackathons"]:
        heading = "Upcoming Hackathons"
        lines.append(heading.upper())
        lines.append("-" * len(heading))
        for idx, hack in enumerate(ctx["hackathons"], start=1):
            source_tag = f" [{hack['source']}]" if hack["source"] else ""
            lines.append(f"{idx}. {hack['title']}{source_tag}")
            meta_parts: list[str] = []
            if hack["deadline"]:
                meta_parts.append(f"Deadline: {hack['deadline']}")
            if hack["location"]:
                meta_parts.append(f"Location: {hack['location']}")
            if hack["prize"]:
                meta_parts.append(f"Prize: {hack['prize']}")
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
