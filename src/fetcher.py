"""Data fetching module for RSS feeds, Hacker News, and hackathons."""

from __future__ import annotations

import calendar
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
import json
import logging
import re
from typing import Any
from urllib.parse import urljoin

import feedparser
import requests

from src import config

logger = logging.getLogger(__name__)


class _TextExtractor(HTMLParser):
    """Lightweight stdlib HTML-to-text extractor."""

    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []
        self._skip_depth: int = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style"}:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style"} and self._skip_depth > 0:
            self._skip_depth -= 1
        elif tag.lower() in {"p", "br", "li", "div"}:
            self._parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = unescape("".join(self._parts))
        return re.sub(r"\s+", " ", raw).strip()


_VOID_HTML_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


class _MLHEventParser(HTMLParser):
    """Stdlib HTMLParser for extracting event cards and JSON-LD from MLH pages."""

    def __init__(self, base_url: str) -> None:
        super().__init__()
        self.base_url = base_url
        self.json_ld_blocks: list[str] = []
        self.card_events: list[dict[str, str]] = []

        self._in_json_ld = False
        self._json_ld_buf: list[str] = []

        self._card_depth = 0
        self._current_card: dict[str, str] | None = None
        self._active_field: str | None = None
        self._field_depth = 0
        self._field_buf: list[str] = []

    @staticmethod
    def _attr_map(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
        return {k.lower(): (v or "") for k, v in attrs}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr = self._attr_map(attrs)
        classes = set(attr.get("class", "").split())

        if tag_l == "script" and "ld+json" in attr.get("type", "").lower():
            self._in_json_ld = True
            self._json_ld_buf = []
            return

        if self._current_card is None:
            if "event" in classes or "event-wrapper" in classes:
                self._current_card = {"title": "", "url": "", "date": "", "location": ""}
                self._card_depth = 1
            return

        if tag_l in _VOID_HTML_TAGS:
            return

        self._card_depth += 1

        if tag_l == "a" and not self._current_card["url"]:
            href = attr.get("href", "").strip()
            if href and ("event-link" in classes or href.startswith("http")):
                self._current_card["url"] = urljoin(self.base_url, href)

        if self._active_field is None:
            if "event-name" in classes or attr.get("itemprop") == "name":
                self._active_field = "title"
                self._field_depth = 1
                self._field_buf = []
            elif "event-date" in classes:
                self._active_field = "date"
                self._field_depth = 1
                self._field_buf = []
            elif "event-location" in classes:
                self._active_field = "location"
                self._field_depth = 1
                self._field_buf = []
        else:
            self._field_depth += 1

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l == "script" and self._in_json_ld:
            self._in_json_ld = False
            self.json_ld_blocks.append("".join(self._json_ld_buf).strip())
            self._json_ld_buf = []
            return

        if self._current_card is None or tag_l in _VOID_HTML_TAGS:
            return

        if self._active_field is not None:
            self._field_depth -= 1
            if self._field_depth <= 0:
                text = re.sub(r"\s+", " ", unescape("".join(self._field_buf))).strip()
                if text and not self._current_card[self._active_field]:
                    self._current_card[self._active_field] = text
                self._active_field = None
                self._field_buf = []

        self._card_depth -= 1
        if self._card_depth <= 0:
            if self._current_card.get("title") and self._current_card.get("url"):
                self.card_events.append(self._current_card)
            self._current_card = None

    def handle_data(self, data: str) -> None:
        if self._in_json_ld:
            self._json_ld_buf.append(data)
        elif self._active_field is not None:
            self._field_buf.append(data)


def _strip_html(raw: str | None, max_len: int = 400) -> str:
    """Remove HTML tags, unescape entities, collapse whitespace, and truncate."""
    if not raw:
        return ""
    extractor = _TextExtractor()
    try:
        extractor.feed(raw)
        extractor.close()
        text = extractor.get_text()
    except Exception:
        text = re.sub(r"<[^>]+>", " ", unescape(raw))
        text = re.sub(r"\s+", " ", text).strip()

    if len(text) <= max_len:
        return text
    truncated = text[: max_len - 1].rsplit(" ", 1)[0].rstrip(".,;:")
    return f"{truncated}..." if truncated else f"{text[: max_len - 3]}..."


def _to_utc_iso(dt: datetime) -> str:
    """Convert a datetime (naive assumed UTC) to an ISO-8601 UTC string."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_feed_datetime(entry: Any) -> str:
    """Extract an ISO-8601 UTC timestamp from a feedparser entry."""
    for field in ("published_parsed", "updated_parsed"):
        parsed_struct = entry.get(field)
        if parsed_struct:
            try:
                ts = calendar.timegm(parsed_struct)
                return _to_utc_iso(datetime.fromtimestamp(ts, tz=timezone.utc))
            except (TypeError, ValueError, OverflowError):
                pass

    for field in ("published", "updated"):
        raw = entry.get(field)
        if raw and isinstance(raw, str):
            try:
                return _to_utc_iso(parsedate_to_datetime(raw))
            except (TypeError, ValueError):
                pass
            try:
                return _to_utc_iso(datetime.fromisoformat(raw.replace("Z", "+00:00")))
            except ValueError:
                pass
    return ""


_PLACE_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\b(?:isro|sriharikota|satish dhawan space centre)\b", "ISRO · Sriharikota"),
    (r"\b(?:iisc|indian institute of science)\b", "IISc · Bengaluru"),
    (r"\b(?:iit madras|iitm)\b", "IIT Madras · Chennai"),
    (r"\b(?:iit bombay|iitb)\b", "IIT Bombay · Mumbai"),
    (r"\b(?:iit delhi|iitd)\b", "IIT Delhi · New Delhi"),
    (r"\b(?:iit kanpur|iitk)\b", "IIT Kanpur"),
    (r"\b(?:iit kharagpur|iitkgp)\b", "IIT Kharagpur"),
    (r"\b(?:iit hyderabad|iith)\b", "IIT Hyderabad"),
    (r"\b(?:iit roorkee|iitr)\b", "IIT Roorkee"),
    (r"\b(?:drdo)\b", "DRDO · New Delhi"),
    (r"\b(?:bengaluru|bangalore)\b", "Bengaluru"),
    (r"\b(?:hyderabad)\b", "Hyderabad"),
    (r"\b(?:mumbai|bombay)\b", "Mumbai"),
    (r"\b(?:new delhi|delhi ncr|delhi)\b", "New Delhi"),
    (r"\b(?:gurugram|gurgaon)\b", "Gurugram"),
    (r"\b(?:noida)\b", "Noida"),
    (r"\b(?:pune)\b", "Pune"),
    (r"\b(?:chennai|madras)\b", "Chennai"),
    (r"\b(?:kolkata|calcutta)\b", "Kolkata"),
    (r"\b(?:ahmedabad)\b", "Ahmedabad"),
    (r"\b(?:kochi|cochin)\b", "Kochi"),
    (r"\b(?:thiruvananthapuram|trivandrum|vssc)\b", "Thiruvananthapuram"),
    (r"\b(?:jaipur)\b", "Jaipur"),
    (r"\b(?:chandigarh)\b", "Chandigarh"),
    (r"\b(?:indore)\b", "Indore"),
    (r"\b(?:bhubaneswar)\b", "Bhubaneswar"),
    (r"\b(?:guwahati)\b", "Guwahati"),
    (r"\b(?:meghalaya)\b", "Meghalaya"),
    (r"\b(?:karnataka)\b", "Karnataka"),
    (r"\b(?:maharashtra)\b", "Maharashtra"),
    (r"\b(?:tamil nadu)\b", "Tamil Nadu"),
    (r"\b(?:telangana)\b", "Telangana"),
    (r"\b(?:kerala)\b", "Kerala"),
    (r"\b(?:gujarat)\b", "Gujarat"),
    (r"\b(?:uttar pradesh)\b", "Uttar Pradesh"),
    (r"\b(?:rajasthan)\b", "Rajasthan"),
)

_INDIA_KEYWORDS_RE = re.compile(
    r"\b(?:india|indian|upi|rbi|npci|sebi|bhashini|ondc|digilocker|aadhaar|rupee|inr|crore|lakh|niti aayog|meity|csir)\b",
    re.IGNORECASE,
)


def extract_place(
    text: str,
    source: str = "",
    explicit_location: str | None = None,
    region: str = "",
) -> str:
    """Detect the primary Indian city/hub, Pan-India, or Global place label."""
    combined = f"{explicit_location or ''} {text}".strip()
    for pattern, label in _PLACE_PATTERNS:
        if re.search(pattern, combined, flags=re.IGNORECASE):
            return label

    if explicit_location and explicit_location.strip():
        loc = explicit_location.strip()
        if loc.lower() in {"online", "remote", "virtual"}:
            return "Online · India" if region == "india" else "Online"
        return loc

    if region == "india" or _INDIA_KEYWORDS_RE.search(combined) or source in {
        "Inc42",
        "YourStory",
        "Analytics India Mag",
        "Livemint Tech",
        "Indian Express Tech",
        "The Hindu Science",
        "The Hindu Sci-Tech",
        "Devfolio",
        "Unstop",
    }:
        return "Pan-India"

    return "Global"


def _build_item(
    *,
    title: str,
    url: str,
    source: str,
    category: str,
    published_at: str = "",
    summary: str = "",
    deadline: str | None = None,
    starts_at: str | None = None,
    ends_at: str | None = None,
    prize: str | None = None,
    location: str | None = None,
    place: str | None = None,
    region: str = "",
    score: int = 0,
) -> dict[str, Any]:
    """Create a normalized pipeline item dictionary."""
    resolved_place = (
        place.strip()
        if isinstance(place, str) and place.strip()
        else extract_place(
            f"{title} {summary}",
            source=source,
            explicit_location=location,
            region=region,
        )
    )
    resolved_region = region or ("global" if resolved_place in {"Global", "Online"} else "india")
    item: dict[str, Any] = {
        "title": title.strip(),
        "url": url.strip(),
        "source": source.strip(),
        "category": category,
        "published_at": published_at,
        "summary": summary.strip(),
        "deadline": deadline.strip() if isinstance(deadline, str) and deadline.strip() else None,
        "prize": prize.strip() if isinstance(prize, str) and prize.strip() else None,
        "location": location.strip() if isinstance(location, str) and location.strip() else None,
        "place": resolved_place,
        "region": resolved_region,
        "score": int(score),
    }
    if isinstance(starts_at, str) and starts_at.strip():
        item["starts_at"] = starts_at.strip()
    if isinstance(ends_at, str) and ends_at.strip():
        item["ends_at"] = ends_at.strip()
    return item


def _http_headers() -> dict[str, str]:
    return {"User-Agent": config.USER_AGENT}


def fetch_rss_feeds(
    tech_feeds: list[dict[str, str]] | None = None,
    science_feeds: list[dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch and normalize stories from configured Tech and Science RSS feeds."""
    feeds_to_fetch: list[tuple[str, dict[str, str]]] = [
        ("tech", f) for f in (tech_feeds if tech_feeds is not None else config.TECH_RSS_FEEDS)
    ] + [
        ("science", f) for f in (science_feeds if science_feeds is not None else config.SCIENCE_RSS_FEEDS)
    ]

    items: list[dict[str, Any]] = []
    session = requests.Session()
    session.headers.update(_http_headers())

    def _fetch_one(category: str, feed_cfg: dict[str, str]) -> list[dict[str, Any]]:
        name = feed_cfg.get("name", "RSS")
        url = feed_cfg.get("url", "")
        if not url:
            return []
        try:
            resp = session.get(url, timeout=config.HTTP_TIMEOUT_SECONDS)
            resp.raise_for_status()
            parsed = feedparser.parse(resp.content)
            feed_items: list[dict[str, Any]] = []
            for idx, entry in enumerate(parsed.entries[:25]):
                title = _strip_html(entry.get("title", ""), max_len=240)
                link = (entry.get("link") or "").strip()
                if not title or not link:
                    continue
                raw_summary = entry.get("summary") or entry.get("description") or ""
                if not raw_summary and entry.get("content"):
                    content_list = entry.get("content")
                    if isinstance(content_list, list) and content_list:
                        raw_summary = content_list[0].get("value", "")
                clean_summary = _strip_html(raw_summary, max_len=400)
                region = feed_cfg.get("region", "")
                place = extract_place(f"{title} {clean_summary}", source=name, region=region)
                base_score = max(10, 60 - idx)
                if region == "india" or place != "Global":
                    base_score += 45
                feed_items.append(
                    _build_item(
                        title=title,
                        url=link,
                        source=name,
                        category=category,
                        published_at=_parse_feed_datetime(entry),
                        summary=clean_summary,
                        place=place,
                        region=region or ("india" if place != "Global" else "global"),
                        score=base_score,
                    )
                )
            return feed_items
        except Exception as exc:
            logger.warning("Failed fetching %s RSS feed (%s): %s", name, url, exc)
            return []

    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(_fetch_one, cat, cfg) for cat, cfg in feeds_to_fetch]
            for fut in futures:
                items.extend(fut.result())
    finally:
        session.close()

    return items


def fetch_hacker_news(limit: int = config.HN_TOP_STORIES_LIMIT) -> list[dict[str, Any]]:
    """Fetch top stories from the Hacker News Firebase API."""
    items: list[dict[str, Any]] = []
    session = requests.Session()
    session.headers.update(_http_headers())

    try:
        resp = session.get(config.HN_TOP_STORIES_URL, timeout=config.HTTP_TIMEOUT_SECONDS)
        resp.raise_for_status()
        story_ids = resp.json()
        if not isinstance(story_ids, list):
            return []
        top_ids = story_ids[:limit]
    except Exception as exc:
        logger.warning("Failed fetching Hacker News top stories: %s", exc)
        session.close()
        return []

    def _fetch_item(story_id: int) -> dict[str, Any] | None:
        item_url = config.HN_ITEM_URL.format(id=story_id)
        try:
            r = session.get(item_url, timeout=config.HTTP_TIMEOUT_SECONDS)
            r.raise_for_status()
            data = r.json()
            if not isinstance(data, dict):
                return None
            if data.get("type") != "story" or data.get("deleted") or data.get("dead"):
                return None
            title = (data.get("title") or "").strip()
            if not title:
                return None
            link = (data.get("url") or f"https://news.ycombinator.com/item?id={story_id}").strip()
            ts = data.get("time")
            published_at = (
                _to_utc_iso(datetime.fromtimestamp(int(ts), tz=timezone.utc))
                if isinstance(ts, (int, float))
                else ""
            )
            summary = _strip_html(data.get("text"), max_len=350)
            if not summary:
                descendants = data.get("descendants", 0)
                summary = f"Trending on Hacker News ({data.get('score', 0)} points, {descendants} comments)."
            return _build_item(
                title=title,
                url=link,
                source="Hacker News",
                category="tech",
                published_at=published_at,
                summary=summary,
                score=int(data.get("score") or 0),
            )
        except Exception as exc:
            logger.warning("Failed fetching Hacker News item %s: %s", story_id, exc)
            return None

    try:
        with ThreadPoolExecutor(max_workers=10) as pool:
            for result in pool.map(_fetch_item, top_ids):
                if result is not None:
                    items.append(result)
    finally:
        session.close()

    return items


def _extract_devpost_deadline(raw: dict[str, Any]) -> str | None:
    """Extract a deadline string from a Devpost hackathon payload."""
    for key in ("submission_period_dates", "end_date", "deadline"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _fetch_devpost_hackathons(session: requests.Session) -> list[dict[str, Any]]:
    """Fetch open hackathons from the Devpost public API."""
    results: list[dict[str, Any]] = []
    try:
        resp = session.get(
            config.DEVPOST_HACKATHONS_URL,
            params={"status[]": "open"},
            timeout=config.HTTP_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        payload = resp.json()
        hackathons = payload.get("hackathons", []) if isinstance(payload, dict) else []
        for entry in hackathons[:25]:
            if not isinstance(entry, dict):
                continue
            if str(entry.get("open_state", "")).lower() in {"ended", "closed"}:
                continue
            title = _strip_html(entry.get("title"), max_len=200)
            url = (entry.get("url") or "").strip()
            if not title or not url:
                continue

            displayed_loc = entry.get("displayed_location")
            if isinstance(displayed_loc, dict):
                location = displayed_loc.get("location")
            elif isinstance(displayed_loc, str):
                location = displayed_loc
            else:
                location = "Online"

            prize = _strip_html(str(entry.get("prize_amount") or ""), max_len=80) or None
            themes = entry.get("themes") or []
            theme_names = [
                t.get("name", "") for t in themes if isinstance(t, dict) and t.get("name")
            ]
            summary = _strip_html(entry.get("tagline"), max_len=300)
            if not summary and theme_names:
                summary = f"Themes: {', '.join(theme_names[:4])}."
            elif not summary:
                summary = "Open hackathon listed on Devpost."

            reg_count = entry.get("registrations_count")
            score = int(reg_count) if isinstance(reg_count, (int, float)) else 50

            results.append(
                _build_item(
                    title=title,
                    url=url,
                    source="Devpost",
                    category="hackathon",
                    published_at="",
                    summary=summary,
                    deadline=_extract_devpost_deadline(entry),
                    starts_at=str(entry.get("start_date") or "").strip() or None,
                    ends_at=str(entry.get("end_date") or "").strip() or None,
                    prize=prize,
                    location=location,
                    score=score,
                )
            )
    except Exception as exc:
        logger.warning("Failed fetching Devpost hackathons: %s", exc)
    return results


def _parse_mlh_json_ld(block: str, base_url: str) -> list[dict[str, Any]]:
    """Extract hackathon items from a JSON-LD script block."""
    items: list[dict[str, Any]] = []
    try:
        data = json.loads(block)
    except json.JSONDecodeError:
        return items

    records = data if isinstance(data, list) else [data]
    for rec in records:
        if not isinstance(rec, dict):
            continue
        if rec.get("@type") != "Event":
            continue
        title = (rec.get("name") or "").strip()
        raw_url = (rec.get("url") or "").strip()
        url = urljoin(base_url, raw_url) if raw_url else ""
        if not title or not url:
            continue

        loc_data = rec.get("location")
        location = None
        if isinstance(loc_data, dict):
            addr = loc_data.get("address")
            if isinstance(addr, dict):
                parts = [addr.get("addressLocality"), addr.get("addressRegion"), addr.get("addressCountry")]
                location = ", ".join(p for p in parts if isinstance(p, str) and p.strip())
            if not location:
                location = loc_data.get("name")
        elif isinstance(loc_data, str):
            location = loc_data

        deadline = rec.get("endDate") or rec.get("startDate")
        items.append(
            _build_item(
                title=title,
                url=url,
                source="MLH",
                category="hackathon",
                published_at="",
                summary=_strip_html(rec.get("description"), max_len=300)
                or "Official Major League Hacking season event.",
                deadline=str(deadline) if deadline else None,
                starts_at=str(rec.get("startDate")) if rec.get("startDate") else None,
                ends_at=str(rec.get("endDate")) if rec.get("endDate") else None,
                prize=None,
                location=location or "See event page",
                score=80,
            )
        )
    return items


def _fetch_mlh_hackathons(session: requests.Session) -> list[dict[str, Any]]:
    """Fetch upcoming MLH events using stdlib HTML parsing."""
    current_year = datetime.now(timezone.utc).year
    candidate_urls = [config.MLH_EVENTS_URL]
    for yr in (current_year, current_year + 1):
        season_url = config.MLH_SEASONS_URL_TEMPLATE.format(year=yr)
        if season_url not in candidate_urls:
            candidate_urls.append(season_url)

    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for page_url in candidate_urls:
        try:
            resp = session.get(page_url, timeout=config.HTTP_TIMEOUT_SECONDS)
            if resp.status_code == 404:
                continue
            resp.raise_for_status()
            parser = _MLHEventParser(base_url=page_url)
            parser.feed(resp.text)
            parser.close()

            parsed_items: list[dict[str, Any]] = []
            for block in parser.json_ld_blocks:
                parsed_items.extend(_parse_mlh_json_ld(block, page_url))

            if not parsed_items:
                for card in parser.card_events:
                    parsed_items.append(
                        _build_item(
                            title=card["title"],
                            url=card["url"],
                            source="MLH",
                            category="hackathon",
                            published_at="",
                            summary="Official Major League Hacking season event.",
                            deadline=card.get("date") or None,
                            prize=None,
                            location=card.get("location") or "See event page",
                            score=80,
                        )
                    )

            for item in parsed_items:
                if item["url"] not in seen_urls:
                    seen_urls.add(item["url"])
                    items.append(item)
        except Exception as exc:
            logger.warning("Failed fetching MLH events (%s): %s", page_url, exc)

    return items[:25]


def _fetch_devfolio_hackathons(session: requests.Session) -> list[dict[str, Any]]:
    """Fetch upcoming hackathons from the Devfolio API (India-heavy developer platform)."""
    results: list[dict[str, Any]] = []
    api_url = getattr(config, "DEVFOLIO_HACKATHONS_URL", "https://api.devfolio.co/api/hackathons")
    try:
        resp = session.get(
            api_url,
            params={"filter": "all", "page": 1, "limit": 25},
            timeout=config.HTTP_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        payload = resp.json()
        hackathons = payload.get("result", []) if isinstance(payload, dict) else []
        for idx, entry in enumerate(hackathons):
            if not isinstance(entry, dict):
                continue
            title = _strip_html(entry.get("name"), max_len=200)
            slug = (entry.get("slug") or "").strip()
            setting = entry.get("hackathon_setting") or {}
            site = setting.get("site") if isinstance(setting, dict) else None
            url = (
                f"https://{slug}.devfolio.co/"
                if slug
                else (str(site).strip() if isinstance(site, str) and site.strip() else "")
            )
            if not title or not url:
                continue

            loc_parts = [
                p.strip()
                for p in (entry.get("city"), entry.get("state"), entry.get("country"))
                if isinstance(p, str) and p.strip()
            ]
            if loc_parts:
                location = ", ".join(loc_parts)
            elif isinstance(entry.get("location"), str) and entry["location"].strip():
                location = entry["location"].strip()
            elif entry.get("is_online"):
                location = "Online · India"
            else:
                location = "Pan-India"

            deadline = None
            if isinstance(setting, dict) and setting.get("reg_ends_at"):
                deadline = str(setting["reg_ends_at"])
            elif entry.get("ends_at"):
                deadline = str(entry["ends_at"])

            themes = entry.get("themes") or []
            theme_names = [
                t.get("name", "") for t in themes if isinstance(t, dict) and t.get("name")
            ]
            summary = (
                f"Themes: {', '.join(theme_names[:4])}."
                if theme_names
                else "Open developer hackathon hosted on Devfolio."
            )
            results.append(
                _build_item(
                    title=title,
                    url=url,
                    source="Devfolio",
                    category="hackathon",
                    published_at="",
                    summary=summary,
                    deadline=deadline,
                    starts_at=str(entry.get("starts_at") or "").strip() or None,
                    ends_at=str(entry.get("ends_at") or "").strip() or None,
                    prize=None,
                    location=location,
                    region="india",
                    score=120 - idx,
                )
            )
    except Exception as exc:
        logger.warning("Failed fetching Devfolio hackathons: %s", exc)
    return results


def _fetch_unstop_hackathons(session: requests.Session) -> list[dict[str, Any]]:
    """Fetch open hackathons from Unstop (India student & startup hackathons)."""
    results: list[dict[str, Any]] = []
    api_url = getattr(
        config,
        "UNSTOP_HACKATHONS_URL",
        "https://unstop.com/api/public/opportunity/search-result",
    )
    try:
        resp = session.get(
            api_url,
            params={
                "opportunity": "hackathons",
                "page": 1,
                "per_page": 25,
                "oppstatus": "open",
            },
            timeout=config.HTTP_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        payload = resp.json()
        data_obj = payload.get("data", {}) if isinstance(payload, dict) else {}
        hackathons = data_obj.get("data", []) if isinstance(data_obj, dict) else []
        for idx, entry in enumerate(hackathons):
            if not isinstance(entry, dict):
                continue
            title = _strip_html(entry.get("title"), max_len=200)
            public_url = (entry.get("public_url") or "").strip().lstrip("/")
            url = f"https://unstop.com/{public_url}" if public_url else ""
            if not title or not url:
                continue

            locs = entry.get("locations") or []
            loc_str = ""
            if isinstance(locs, list) and locs:
                first_loc = locs[0]
                if isinstance(first_loc, dict):
                    loc_parts = [
                        first_loc.get("city"),
                        first_loc.get("state"),
                        first_loc.get("country"),
                    ]
                    loc_str = ", ".join(
                        p.strip() for p in loc_parts if isinstance(p, str) and p.strip()
                    )
                elif isinstance(first_loc, str):
                    loc_str = first_loc.strip()
            if not loc_str:
                region_val = str(entry.get("region") or "").strip().lower()
                loc_str = "Online · India" if region_val == "online" else "Pan-India"

            prize = None
            prizes = entry.get("prizes") or []
            if isinstance(prizes, list) and prizes and isinstance(prizes[0], dict):
                first_p = prizes[0]
                if first_p.get("others"):
                    prize = _strip_html(str(first_p["others"]), max_len=65)
                elif first_p.get("cash"):
                    curr = first_p.get("currencyCode") or "INR"
                    prize = f"{curr} {first_p['cash']}"

            org = entry.get("organisation") or {}
            org_name = org.get("name", "").strip() if isinstance(org, dict) else ""
            summary = (
                f"Organized by {org_name} on Unstop."
                if org_name
                else "Open hackathon listed on Unstop."
            )
            deadline = entry.get("end_date") or entry.get("start_date")
            reg_count = entry.get("registerCount")
            score = 110 + min(int(reg_count or 0) // 50, 40) - idx
            results.append(
                _build_item(
                    title=title,
                    url=url,
                    source="Unstop",
                    category="hackathon",
                    published_at="",
                    summary=summary,
                    deadline=str(deadline) if deadline else None,
                    starts_at=str(entry.get("start_date") or "").strip() or None,
                    ends_at=str(entry.get("end_date") or "").strip() or None,
                    prize=prize,
                    location=loc_str,
                    region="india",
                    score=score,
                )
            )
    except Exception as exc:
        logger.warning("Failed fetching Unstop hackathons: %s", exc)
    return results


def fetch_hackathons() -> list[dict[str, Any]]:
    """Fetch upcoming hackathons from Devfolio, Unstop, Devpost, and MLH."""
    session = requests.Session()
    session.headers.update(_http_headers())
    try:
        devfolio_items = _fetch_devfolio_hackathons(session)
        unstop_items = _fetch_unstop_hackathons(session)
        devpost_items = _fetch_devpost_hackathons(session)
        mlh_items = _fetch_mlh_hackathons(session)
        return devfolio_items + unstop_items + devpost_items + mlh_items
    finally:
        session.close()


def fetch_all_items() -> list[dict[str, Any]]:
    """Fetch items from RSS feeds, Hacker News, and hackathon sources."""
    fetchers = (fetch_rss_feeds, fetch_hacker_news, fetch_hackathons)
    all_items: list[dict[str, Any]] = []

    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(fn) for fn in fetchers]
        for fut in futures:
            try:
                all_items.extend(fut.result())
            except Exception as exc:
                logger.warning("Fetcher failed unexpectedly: %s", exc)

    return all_items
