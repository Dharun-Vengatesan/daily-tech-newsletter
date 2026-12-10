"""End-to-end orchestrator CLI for Daily Tech, Science & Hackathon Radar."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import logging
import sys
from pathlib import Path
from typing import Any

from src.curator import curate_newsletter
from src.fetcher import fetch_all_items
from src.mailer import send_newsletter
from src.portal_exporter import build_portal_snapshot, write_portal_files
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


IST = timezone(timedelta(hours=5, minutes=30))


def _today_ist() -> str:
    """Return today's date in IST as YYYY-MM-DD."""
    return datetime.now(timezone.utc).astimezone(IST).date().isoformat()


def _last_send_path() -> Path:
    """Resolve the last-send marker path from live config (tests may patch it)."""
    try:
        from src import config as cfg
    except Exception:
        return Path("data") / "last_send.json"
    return Path(getattr(cfg, "LAST_SEND_PATH", Path("data") / "last_send.json"))


def _load_last_send_date() -> str:
    """Read the IST date of the last successful send, or an empty string."""
    target = _last_send_path()
    if not target.exists():
        return ""
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return ""
    if isinstance(data, dict):
        value = data.get("last_sent_date")
        return value.strip() if isinstance(value, str) else ""
    return ""


def _save_last_send(subject: str) -> None:
    """Record today's IST date after a successful delivery."""
    target = _last_send_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "last_sent_date": _today_ist(),
        "sent_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "subject": subject,
    }
    target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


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


def _dry_run_mock_items() -> list[dict[str, Any]]:
    """Build deterministic mock candidates when --dry-run runs offline with no live items."""
    now_utc = datetime.now(timezone.utc)
    published_iso = (now_utc - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    urgent_deadline = (now_utc + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    upcoming_deadline = (now_utc + timedelta(days=21)).strftime("%Y-%m-%d")

    return [
        {
            "title": "India Semiconductor Mission Clears Open-Source RISC-V Edge AI SoC Tape-Out in Bengaluru",
            "url": "https://example.com/india-riscv-edge-soc",
            "source": "MIT Technology Review",
            "category": "tech",
            "published_at": published_iso,
            "summary": (
                "Engineers in Bengaluru completed tape-out for a low-power RISC-V edge inference "
                "chip designed for industrial IoT and multilingual voice workloads. Initial silicon "
                "validation targets domestic telecom and smart-grid deployments later this year."
            ),
            "deadline": None,
            "prize": None,
            "location": "Bengaluru, India",
            "score": 950,
        },
        {
            "title": "Bengaluru Robotics Startup Raises $14.5M Series A for Autonomous Warehouse Cobots",
            "url": "https://example.com/bengaluru-robotics-series-a",
            "source": "TechCrunch",
            "category": "tech",
            "published_at": published_iso,
            "summary": (
                "The $14.5M round expands vision-guided picking fleets across 18 fulfillment hubs "
                "in Pune, Chennai, and Hyderabad."
            ),
            "deadline": None,
            "prize": None,
            "location": "Bengaluru, India",
            "score": 820,
        },
        {
            "title": "IIT Madras Researchers Boost Sodium-Ion Battery Energy Density by +28% Using Carbon Anodes",
            "url": "https://example.com/iit-madras-sodium-battery",
            "source": "ScienceDaily",
            "category": "science",
            "published_at": published_iso,
            "summary": (
                "Lab prototypes retained +28% higher energy density over 1,200 fast-charge cycles "
                "without cobalt or lithium."
            ),
            "deadline": None,
            "prize": None,
            "location": "Chennai, India",
            "score": 790,
        },
        {
            "title": "ISRO Thermal Imaging Payload Achieves 42 dB Signal Clarity Over Himalayan Glaciers",
            "url": "https://example.com/isro-himalayan-thermal-42db",
            "source": "Phys.org",
            "category": "science",
            "published_at": published_iso,
            "summary": (
                "Calibration passes recorded 42 dB signal-to-noise performance for early glacial "
                "lake outburst monitoring across Himachal Pradesh and Uttarakhand."
            ),
            "deadline": None,
            "prize": None,
            "location": "Himalayas, India",
            "score": 760,
        },
        {
            "title": "Hyderabad Cloud Lab Cuts LLM Quantization Latency by 37% on Consumer GPUs",
            "url": "https://example.com/hyderabad-llm-quantization-37pct",
            "source": "Hacker News",
            "category": "tech",
            "published_at": published_iso,
            "summary": (
                "Mixed-precision INT4 kernels reduced token generation latency by 37% in open "
                "benchmarks across 8B and 14B parameter models."
            ),
            "deadline": None,
            "prize": None,
            "location": "Hyderabad, India",
            "score": 730,
        },
        {
            "title": "UPI Cross-Border Merchant Settlement Pilot Expands to Seven New Corridors",
            "url": "https://example.com/upi-cross-border-pilot",
            "source": "Ars Technica",
            "category": "tech",
            "published_at": published_iso,
            "summary": (
                "Real-time QR settlement rails now support instant FX conversion for small software "
                "exporters and digital storefronts."
            ),
            "deadline": None,
            "prize": None,
            "location": "Mumbai, India",
            "score": 680,
        },
        {
            "title": "Western Ghats Bioacoustics Survey Maps Endemic Amphibian Calls With Edge Sensors",
            "url": "https://example.com/western-ghats-bioacoustics",
            "source": "Nature News",
            "category": "science",
            "published_at": published_iso,
            "summary": (
                "Solar-powered acoustic nodes across Kerala and Karnataka identified three "
                "previously unrecorded seasonal breeding habitats."
            ),
            "deadline": None,
            "prize": None,
            "location": "Kerala, India",
            "score": 640,
        },
        {
            "title": "Open-Weight Indic Speech Benchmark Adds 14 Regional Languages for Voice Agents",
            "url": "https://example.com/indic-speech-benchmark",
            "source": "The Verge",
            "category": "tech",
            "published_at": published_iso,
            "summary": (
                "The public evaluation suite measures code-mixed ASR accuracy under noisy street "
                "and call-center acoustics."
            ),
            "deadline": None,
            "prize": None,
            "location": "Pan-India",
            "score": 610,
        },
        {
            "title": "Bengaluru AI Systems Sprint 2026",
            "url": "https://example.com/hackathons/bengaluru-ai-sprint",
            "source": "Devpost",
            "category": "hackathon",
            "published_at": published_iso,
            "summary": (
                "48-hour build sprint focused on local-first AI agents, Indic voice interfaces, "
                "and developer productivity tooling."
            ),
            "deadline": urgent_deadline,
            "prize": "₹15,00,000",
            "location": "Bengaluru / Hybrid",
            "score": 900,
        },
        {
            "title": "Global Climate & Grid Resilience Hack",
            "url": "https://example.com/hackathons/climate-grid-hack",
            "source": "MLH",
            "category": "hackathon",
            "published_at": published_iso,
            "summary": (
                "Build open-source forecasting models and microgrid optimization dashboards "
                "using satellite telemetry and public weather APIs."
            ),
            "deadline": upcoming_deadline,
            "prize": "$50,000",
            "location": "Online / Global",
            "score": 780,
        },
    ]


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
        "--export-portal",
        action="store_true",
        help="Export portal_snapshot.json and archive.json for the subscriber-only website.",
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
        "--force-send",
        action="store_true",
        help="Send even if today's issue was already sent (bypasses the duplicate-send guard).",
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

    if not dry_run and not args.force_send:
        already_sent_on = _load_last_send_date()
        if already_sent_on == _today_ist():
            logger.info(
                "Skipping run: today's issue was already sent (last_sent_date=%s IST). "
                "Use --force-send to send again.",
                already_sent_on,
            )
            return 0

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
        if dry_run:
            logger.warning(
                "No eligible live items remained after validation; using offline dry-run mock items."
            )
            validated_items = _dry_run_mock_items()
        else:
            logger.warning("No eligible items remained after validation; skipping newsletter send.")
            return 0

    newsletter_data = curate_newsletter(
        validated_items,
        use_llm=not args.no_llm,
    )

    hero_count = 1 if newsletter_data.get("hero_card") else 0
    metric_count = len(newsletter_data.get("metric_cards") or [])
    compact_count = len(newsletter_data.get("compact_items") or [])
    hackathon_count = len(newsletter_data.get("hackathons") or [])
    legacy_count = len(newsletter_data.get("tech_stories") or []) + len(
        newsletter_data.get("science_stories") or []
    )
    if hero_count + metric_count + compact_count + hackathon_count + legacy_count == 0:
        logger.warning("Curated newsletter contains no signals or hackathons; skipping send.")
        return 0

    logger.info(
        "Curated newsletter: hero=%d, metric_cards=%d, compact_items=%d, hackathons=%d, sponsor=%s",
        hero_count,
        metric_count,
        compact_count,
        hackathon_count,
        bool(newsletter_data.get("sponsor")),
    )

    html_body, text_body = render_newsletter(newsletter_data)

    if args.output_html is not None:
        output_path = Path(args.output_html)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(html_body, encoding="utf-8")
        logger.info("Wrote HTML preview to %s", output_path)

    if getattr(args, "export_portal", False):
        snapshot = build_portal_snapshot(
            validated_email_items=validated_items,
            newsletter_data=newsletter_data,
            all_raw_items=raw_items if raw_items else validated_items,
            check_http=not args.skip_http_check,
        )
        snap_path, arch_path = write_portal_files(snapshot)
        logger.info(
            "Exported portal data to %s and %s (hackathons=%d, news=%d)",
            snap_path,
            arch_path,
            len(snapshot.get("hackathons") or []),
            len(snapshot.get("news_feed") or []),
        )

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

    if not dry_run and delivery_result.get("status") == "sent":
        _save_last_send(subject)
        logger.info("Recorded last send date %s (IST) in %s", _today_ist(), _last_send_path())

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
