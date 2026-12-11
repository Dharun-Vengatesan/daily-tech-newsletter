"""Unit tests for the subscriber-only India portal exporter."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from src import curator
from src.portal_exporter import build_portal_snapshot, write_portal_files


def test_portal_keeps_already_emailed_active_hackathons_and_sanitizes_teaser(
    tmp_path: Path,
) -> None:
    # Keep anchor synced with wall clock because validator.validate_items uses utcnow.
    now = datetime.now(timezone.utc).replace(microsecond=0)
    sent_hack_url = "https://bengaluru-live.devfolio.co/"

    # Simulate raw items where the hackathon was already filtered out of `validated_email_items`
    # because it was previously emailed in sent_urls.json.
    all_raw_items = [
        {
            "title": "Bengaluru Live Buildathon",
            "url": sent_hack_url,
            "source": "Devfolio",
            "category": "hackathon",
            "summary": "Building AI agents in Bengaluru.",
            "starts_at": (now - timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "ends_at": (now + timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "deadline": (now + timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "prize": "₹5,00,000",
            "location": "Bengaluru, India",
            "place": "Bengaluru",
            "region": "india",
            "score": 120,
        },
        {
            "title": "IIT Madras Urgent Sprint",
            "url": "https://unstop.com/hackathons/iitm-urgent",
            "source": "Unstop",
            "category": "hackathon",
            "summary": "Campus fintech sprint.",
            "starts_at": (now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "deadline": (now + timedelta(hours=20)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "prize": "₹2,00,000",
            "location": "Chennai, India",
            "place": "IIT Madras · Chennai",
            "region": "india",
            "score": 90,
        },
        {
            "title": "Expired Old Hack",
            "url": "https://unstop.com/hackathons/old-expired",
            "source": "Unstop",
            "category": "hackathon",
            "summary": "Already ended.",
            "deadline": (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "location": "Mumbai, India",
            "region": "india",
            "score": 50,
        },
        {
            "title": "Bengaluru Robotics Raises $14.5M Series A",
            "url": "https://inc42.com/robotics-series-a",
            "source": "Inc42",
            "category": "tech",
            "published_at": (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "summary": "Robotics startup raises $14.5M in Bengaluru.",
            "place": "Bengaluru",
            "region": "india",
            "score": 300,
        },
    ]

    validated_email_items = [all_raw_items[3]]  # Hackathon omitted from email batch!
    newsletter_data = curator.curate_newsletter(validated_email_items, use_llm=False)

    sponsors_file = tmp_path / "sponsors.json"
    sponsors_file.write_text(
        json.dumps(
            {
                "sponsors": [
                    {
                        "active": True,
                        "start_date": "2025-01-01",
                        "end_date": "2030-12-31",
                        "name": "Radar Sponsor",
                        "tagline": "Dev tools",
                        "description": "Sponsored desc",
                        "cta_text": "Visit",
                        "cta_url": "https://sponsor.example.com",
                        "badge": "Sponsored",
                    }
                ],
                "featured_hackathons": [
                    {
                        "active": True,
                        "start_date": "2025-01-01",
                        "end_date": "2030-12-31",
                        "title": "Featured Hyderabad AI Cup",
                        "location": "Hyderabad, India",
                        "place": "Hyderabad",
                        "prize": "₹12,00,000",
                        "deadline": (now + timedelta(days=10)).strftime("%Y-%m-%d"),
                        "cta_url": "https://featured.example.com",
                    }
                ],
                "partner_deals": [
                    {
                        "active": True,
                        "start_date": "2025-01-01",
                        "end_date": "2030-12-31",
                        "name": "Cloud Credits",
                        "tagline": "$100 free hosting",
                        "description": "Partner link for builders.",
                        "cta_url": "https://partner.example.com",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    snapshot = build_portal_snapshot(
        validated_email_items=validated_email_items,
        newsletter_data=newsletter_data,
        all_raw_items=all_raw_items,
        check_http=False,
        sponsors_path=sponsors_file,
        now_utc=now,
    )

    hacks = snapshot["hackathons"]
    assert len(hacks) == 3  # Featured + Live + Urgent (Expired dropped!)
    assert hacks[0]["is_featured"] is True
    assert hacks[0]["title"] == "Featured Hyderabad AI Cup"
    assert hacks[1]["status"] == "happening_now"
    assert hacks[1]["url"] == sent_hack_url
    assert hacks[2]["status"] == "closing_soon"
    assert snapshot["counts"]["happening_now"] == 1
    assert snapshot["counts"]["closing_soon"] == 1
    assert len(snapshot["partner_deals"]) == 1

    # Verify public teaser never exposes any raw follow URLs
    teaser = snapshot["teaser"]
    for h in teaser["preview_hackathons"]:
        assert "url" not in h
    for s in teaser["preview_signals"]:
        assert "url" not in s


def test_write_portal_files_creates_snapshot_and_updates_rolling_archive(
    tmp_path: Path,
) -> None:
    snap_path = tmp_path / "portal_snapshot.json"
    arch_path = tmp_path / "archive.json"

    snapshot_day1 = {
        "generated_at": "2026-12-08T02:30:00Z",
        "edition_date": "December 08, 2026",
        "issue_title": "Day 1",
        "intro_note": "Intro 1",
        "curated": {"hero_card": None, "metric_cards": [], "compact_items": []},
        "total_signals": 5,
        "hackathons": [],
        "news_feed": [],
    }
    snapshot_day2 = {
        "generated_at": "2026-12-09T02:30:00Z",
        "edition_date": "December 09, 2026",
        "issue_title": "Day 2",
        "intro_note": "Intro 2",
        "curated": {"hero_card": None, "metric_cards": [], "compact_items": []},
        "total_signals": 7,
        "hackathons": [],
        "news_feed": [],
    }

    write_portal_files(snapshot_day1, snapshot_path=snap_path, archive_path=arch_path)
    write_portal_files(snapshot_day2, snapshot_path=snap_path, archive_path=arch_path)
    # Writing Day 2 again replaces rather than duplicates Day 2
    write_portal_files(snapshot_day2, snapshot_path=snap_path, archive_path=arch_path)

    archive_data = json.loads(arch_path.read_text(encoding="utf-8"))
    assert len(archive_data["editions"]) == 2
    assert archive_data["editions"][0]["edition_date"] == "December 09, 2026"
    assert archive_data["editions"][1]["edition_date"] == "December 08, 2026"
