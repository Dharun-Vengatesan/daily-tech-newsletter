"""End-to-end orchestrator CLI for Daily Tech, Science & Hackathon Radar."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Any

from src.curator import curate_newsletter
from src.fetcher import fetch_all_items
from src.mailer import send_newsletter
from src.renderer import render_newsletter
from src.validator import load_sent_urls, save_sent_urls, validate_items

logger = logging.getLogger("daily_tech_newsletter")


def _configure_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _get_config_dry_run() -> bool:
    try:
        from src import config as cfg
    except Exception:
        return False

    val: Any = getattr(cfg, "DRY_RUN", None)
    if val is None:
        config_obj = getattr(cfg, "Config", None) or getattr(cfg, "settings", None)
        if config_obj is not None:
            val = getattr(config_obj, "DRY_RUN", False)
    if isinstance(val, str):
        return val.strip().lower() in {"1", "true", "yes", "on"}
    return bool(val)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fetch, validate, curate, render, and deliver the daily newsletter.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run fetch, validate, curate, and render without sending email or updating sent_urls.json.",
    )
    parser.add_argument(
        "--update-cache",
        action="store_true",
        help="Persist newly included URLs to sent_urls.json even when --dry-run is set.",
    )
    parser.add_argument(
        "--output-html",
        type=Path,
        default=None,
        metavar="PATH",
        help="Write rendered HTML preview to PATH.",
    )
    parser.add_argument(
        "--skip-http-check",
        action="store_true",
        help="Skip live HTTP 200 verification on candidate URLs for faster offline/dev runs.",
    )
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="Disable LLM curation and force deterministic fallback selection.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug logging.",
    )
    return parser.parse_args(argv)


def run_pipeline(args: argparse.Namespace) -> int:
    dry_run = bool(args.dry_run or _get_config_dry_run())
    logger.info(
        "Starting newsletter pipeline (dry_run=%s, check_http=%s, use_llm=%s)",
        dry_run,
        not args.skip_http_check,
        not args.no_llm,
    )

    sent_urls = load_sent_urls()
    logger.info("Loaded %d previously sent URLs from cache.", len(sent_urls))

    raw_items = fetch_all_items()
    logger.info("Fetched %d raw candidate items.", len(raw_items))

    validated_items = validate_items(
        raw_items,
        sent_urls=sent_urls,
        check_http=not args.skip_http_check,
    )
    logger.info("Validated %d eligible items.", len(validated_items))

    if not validated_items:
        logger.warning("No eligible items remained after validation; skipping newsletter send.")
        return 0

    newsletter_data = curate_newsletter(
        validated_items,
        use_llm=not args.no_llm,
    )

    tech_count = len(newsletter_data.get("tech_stories") or [])
    science_count = len(newsletter_data.get("science_stories") or [])
    hackathon_count = len(newsletter_data.get("hackathons") or [])
    if tech_count + science_count + hackathon_count == 0:
        logger.warning("Curated newsletter contains no stories or hackathons; skipping send.")
        return 0

    logger.info(
        "Curated newsletter: %d tech, %d science, %d hackathons (sponsor=%s)",
        tech_count,
        science_count,
        hackathon_count,
        bool(newsletter_data.get("sponsor")),
    )

    html_body, text_body = render_newsletter(newsletter_data)

    if args.output_html is not None:
        output_path = Path(args.output_html)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(html_body, encoding="utf-8")
        logger.info("Wrote HTML preview to %s", output_path)

    subject = str(
        newsletter_data.get("subject_line")
        or newsletter_data.get("issue_title")
        or f"Daily Tech, Science & Hackathon Radar — {newsletter_data.get('edition_date', '')}".strip(" —")
    ).strip()

    delivery_result = send_newsletter(
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        dry_run=dry_run,
    )
    logger.info("Delivery result: %s", delivery_result)

    included_urls = [
        str(url).strip()
        for url in (newsletter_data.get("included_urls") or [])
        if str(url).strip()
    ]

    should_update_cache = bool(included_urls) and (
        (not dry_run and delivery_result.get("status") == "sent")
        or (dry_run and args.update_cache)
    )
    if should_update_cache:
        merged_urls = set(sent_urls) | set(included_urls)
        save_sent_urls(merged_urls)
        logger.info("Updated sent_urls cache (+%d new URLs, total=%d).", len(included_urls), len(merged_urls))
    else:
        logger.info("Skipped sent_urls cache update (dry_run=%s, update_cache=%s).", dry_run, args.update_cache)

    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    _configure_logging(verbose=args.verbose)
    try:
        return run_pipeline(args)
    except Exception:
        logger.exception("Newsletter pipeline failed.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
