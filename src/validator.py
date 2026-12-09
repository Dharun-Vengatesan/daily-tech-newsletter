"""Validation, deduplication, freshness, and link verification module."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import logging
from pathlib import Path
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests

from src import config

logger = logging.getLogger(__name__)

_TRACKING_PARAM_EXACT = {"fbclid", "gclid", "mc_cid", "mc_eid"}


def normalize_url(url: str) -> str:
    """Normalize a URL by stripping tracking query params, fragments, and trailing slashes."""
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return ""

    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    if scheme not in {"http", "https"} or not netloc:
        return ""

    filtered_params = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAM_EXACT
    ]
    query = urlencode(filtered_params, doseq=True)
    path = parts.path.rstrip("/")
    return urlunsplit((scheme, netloc, path, query, ""))


def _normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def load_sent_urls(path: str | Path = config.SENT_URLS_PATH) -> set[str]:
    """Load previously sent URLs from JSON storage."""
    target = Path(path)
    if not target.exists():
        return set()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        raw_urls = data.get("urls", []) if isinstance(data, dict) else data
        if not isinstance(raw_urls, list):
            return set()
        return {
            norm
            for u in raw_urls
            if isinstance(u, str) and (norm := normalize_url(u))
        }
    except Exception as exc:
        logger.warning("Failed reading sent URLs from %s: %s", target, exc)
        return set()


def save_sent_urls(
    urls: set[str] | list[str],
    path: str | Path = config.SENT_URLS_PATH,
) -> None:
    """Persist sent URLs as JSON capped at MAX_SENT_URLS_HISTORY."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    ordered_input: list[str]
    if isinstance(urls, set):
        normalized_target = {
            norm for u in urls if isinstance(u, str) and (norm := normalize_url(u))
        }
        prior_order: list[str] = []
        if target.exists():
            try:
                existing = json.loads(target.read_text(encoding="utf-8"))
                raw_existing = existing.get("urls", []) if isinstance(existing, dict) else []
                if isinstance(raw_existing, list):
                    prior_order = [
                        norm
                        for u in raw_existing
                        if isinstance(u, str)
                        and (norm := normalize_url(u))
                        and norm in normalized_target
                    ]
            except Exception:
                prior_order = []
        prior_set = set(prior_order)
        new_urls = sorted(u for u in normalized_target if u not in prior_set)
        ordered_input = prior_order + new_urls
    else:
        ordered_input = list(urls)

    deduped: list[str] = []
    seen: set[str] = set()
    for u in ordered_input:
        if not isinstance(u, str):
            continue
        norm = normalize_url(u)
        if norm and norm not in seen:
            seen.add(norm)
            deduped.append(norm)

    if len(deduped) > config.MAX_SENT_URLS_HISTORY:
        deduped = deduped[-config.MAX_SENT_URLS_HISTORY :]

    payload = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "urls": deduped,
    }
    target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _parse_datetime_utc(raw: str | None) -> tuple[datetime | None, bool]:
    """Parse a date/datetime string into UTC datetime and a flag indicating date-only input."""
    if not raw or not isinstance(raw, str):
        return None, False
    text = raw.strip()
    if not text:
        return None, False

    # Date-only ISO format (YYYY-MM-DD)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            dt = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            return dt, True
        except ValueError:
            return None, False

    # ISO-8601 datetime
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt, False
    except ValueError:
        pass

    # RFC 2822
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt, False
    except (TypeError, ValueError):
        pass

    # Common human date formats
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y"):
        try:
            dt = datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
            return dt, True
        except ValueError:
            continue

    return None, False


def _parse_deadline_utc(deadline: str | None) -> datetime | None:
    """Parse a hackathon deadline (single date or range like 'Nov 01 - Dec 15, 2026')."""
    if not deadline or not isinstance(deadline, str):
        return None
    text = deadline.strip()
    if not text:
        return None

    dt, is_date_only = _parse_datetime_utc(text)
    if dt is not None:
        return dt.replace(hour=23, minute=59, second=59) if is_date_only else dt

    # Handle ranges such as "Nov 01 - Dec 15, 2026" or "Dec 12 - 14, 2026"
    range_match = re.search(
        r"-\s*([A-Za-z]+\s+\d{1,2},?\s+\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2},?\s+\d{4})",
        text,
    )
    if range_match:
        end_part = range_match.group(1).strip()
        # Handle "Dec 12 - 14, 2026" where month is on the left side
        if re.fullmatch(r"\d{1,2},?\s+\d{4}", end_part):
            month_match = re.match(r"([A-Za-z]+)\s+", text)
            if month_match:
                end_part = f"{month_match.group(1)} {end_part}"
        dt, is_date_only = _parse_datetime_utc(end_part)
        if dt is not None:
            return dt.replace(hour=23, minute=59, second=59) if is_date_only else dt

    return None


def _check_http_200(url: str, timeout: int) -> bool:
    """Verify a URL responds with HTTP 200 (HEAD first, fallback to GET stream on 403/405)."""
    headers = {"User-Agent": config.USER_AGENT}
    try:
        head_resp = requests.head(
            url, headers=headers, allow_redirects=True, timeout=timeout
        )
        if head_resp.status_code == 200:
            return True
        if head_resp.status_code not in {400, 403, 405, 501}:
            return False
    except requests.RequestException:
        pass

    try:
        with requests.get(
            url, headers=headers, allow_redirects=True, stream=True, timeout=timeout
        ) as get_resp:
            return get_resp.status_code == 200
    except requests.RequestException:
        return False


def _recency_timestamp(item: dict[str, Any]) -> float:
    dt, _ = _parse_datetime_utc(item.get("published_at"))
    return dt.timestamp() if dt is not None else 0.0


def validate_items(
    items: list[dict[str, Any]],
    sent_urls: set[str] | None = None,
    check_http: bool = True,
) -> list[dict[str, Any]]:
    """Filter, deduplicate, freshness-check, HTTP-verify, and rank items."""
    known_sent = (
        load_sent_urls()
        if sent_urls is None
        else {norm for u in sent_urls if isinstance(u, str) and (norm := normalize_url(u))}
    )

    now = datetime.now(timezone.utc)
    max_age = timedelta(hours=config.NEWS_MAX_AGE_HOURS)

    candidates: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()

    for item in items:
        if not isinstance(item, dict):
            continue
        title = (item.get("title") or "").strip()
        raw_url = (item.get("url") or "").strip()
        category = (item.get("category") or "").strip().lower()
        norm_url = normalize_url(raw_url)
        norm_title = _normalize_title(title)

        if not title or not norm_url or not norm_title:
            continue
        if norm_url in known_sent or norm_url in seen_urls or norm_title in seen_titles:
            continue

        if category in {"tech", "science"}:
            pub_dt, _ = _parse_datetime_utc(item.get("published_at"))
            if pub_dt is not None and (now - pub_dt) > max_age:
                continue
        elif category == "hackathon":
            deadline_dt = _parse_deadline_utc(item.get("deadline"))
            if deadline_dt is not None and deadline_dt < now:
                continue

        seen_urls.add(norm_url)
        seen_titles.add(norm_title)
        candidates.append(item)

    if check_http and candidates:
        timeout = min(config.HTTP_TIMEOUT_SECONDS, 6)
        with ThreadPoolExecutor(max_workers=10) as pool:
            statuses = list(
                pool.map(lambda it: _check_http_200(it["url"], timeout), candidates)
            )
        candidates = [it for it, ok in zip(candidates, statuses) if ok]

    candidates.sort(
        key=lambda it: (int(it.get("score") or 0), _recency_timestamp(it)),
        reverse=True,
    )
    return candidates
