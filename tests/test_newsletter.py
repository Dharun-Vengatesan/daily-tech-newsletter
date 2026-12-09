"""Comprehensive unit and integration tests for Daily Tech, Science & Hackathon Radar."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import sys
import types
from unittest.mock import MagicMock

import pytest
import requests

import main as cli_main
from src import config, curator, fetcher, mailer, renderer, validator


class _HtmlSanityParser(HTMLParser):
    """Lightweight HTML parser to verify rendered HTML structure."""

    def __init__(self) -> None:
        super().__init__()
        self.tags: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag.lower())


def _make_response(
    *,
    status_code: int = 200,
    json_data: object = None,
    text: str = "",
    content: bytes | None = None,
    json_error: bool = False,
) -> MagicMock:
    resp = MagicMock(spec=requests.Response)
    resp.status_code = status_code
    resp.ok = 200 <= status_code < 400
    resp.text = text
    if content is not None:
        resp.content = content
    elif text:
        resp.content = text.encode("utf-8")
    elif json_data is not None:
        resp.content = json.dumps(json_data).encode("utf-8")
    else:
        resp.content = b""
    if json_error:
        resp.json.side_effect = ValueError("Invalid JSON")
    else:
        resp.json.return_value = json_data
    if status_code >= 400:
        err = requests.HTTPError(f"HTTP {status_code}", response=resp)
        resp.raise_for_status.side_effect = err
    else:
        resp.raise_for_status.return_value = None
    return resp


# ---------------------------------------------------------------------------
# Validator tests
# ---------------------------------------------------------------------------


class TestValidator:
    def test_normalize_url_strips_tracking_and_trailing_slash(self) -> None:
        raw = "HTTPS://Example.COM/news/ai-launch/?utm_source=hn&keep=1&fbclid=xyz&utm_medium=email#top"
        assert validator.normalize_url(raw) == "https://example.com/news/ai-launch?keep=1"
        assert validator.normalize_url("https://example.com/") == "https://example.com"
        assert validator.normalize_url("javascript:alert(1)") == ""
        assert validator.normalize_url("") == ""

    def test_save_and_load_sent_urls_preserves_order_and_caps(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cache_path = tmp_path / "sent_urls.json"
        monkeypatch.setattr(config, "MAX_SENT_URLS_HISTORY", 3)

        validator.save_sent_urls(
            [
                "https://example.com/1?utm_source=rss",
                "https://example.com/2/",
                "https://example.com/1",  # duplicate after normalization
            ],
            path=cache_path,
        )
        loaded = validator.load_sent_urls(cache_path)
        assert loaded == {"https://example.com/1", "https://example.com/2"}

        # Saving a set preserves prior chronological order and caps at MAX_SENT_URLS_HISTORY
        validator.save_sent_urls(
            loaded | {"https://example.com/3", "https://example.com/4"},
            path=cache_path,
        )
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        assert len(payload["urls"]) == 3
        assert payload["urls"][0] == "https://example.com/2"
        assert set(payload["urls"]) == {
            "https://example.com/2",
            "https://example.com/3",
            "https://example.com/4",
        }

    def test_validate_items_freshness_deadlines_dedup_and_http(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        now = datetime.now(timezone.utc)
        fresh_iso = (now - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        stale_iso = (now - timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        future_date = (now + timedelta(days=20)).strftime("%Y-%m-%d")
        past_date = (now - timedelta(days=5)).strftime("%Y-%m-%d")

        items = [
            {
                "title": "Fresh Tech Story",
                "url": "https://tech.example.com/fresh?utm_source=rss",
                "source": "TechCrunch",
                "category": "tech",
                "published_at": fresh_iso,
                "score": 40,
            },
            {
                "title": "Fresh Tech Story Duplicate",
                "url": "https://tech.example.com/fresh/?utm_campaign=dup",
                "source": "Ars Technica",
                "category": "tech",
                "published_at": fresh_iso,
                "score": 99,
            },
            {
                "title": "Already Sent Tech Story",
                "url": "https://tech.example.com/already-sent?fbclid=123",
                "source": "HN",
                "category": "tech",
                "published_at": fresh_iso,
                "score": 120,
            },
            {
                "title": "Stale Science Story",
                "url": "https://science.example.com/old",
                "source": "Nature News",
                "category": "science",
                "published_at": stale_iso,
                "score": 80,
            },
            {
                "title": "Fresh Science Story",
                "url": "https://science.example.com/new",
                "source": "Quanta Magazine",
                "category": "science",
                "published_at": fresh_iso,
                "score": 70,
            },
            {
                "title": "Expired Hackathon",
                "url": "https://devpost.com/expired",
                "source": "Devpost",
                "category": "hackathon",
                "deadline": past_date,
                "score": 90,
            },
            {
                "title": "Upcoming Hackathon Range",
                "url": "https://devpost.com/upcoming",
                "source": "Devpost",
                "category": "hackathon",
                "deadline": f"{future_date}",
                "score": 85,
            },
            {
                "title": "Broken Link Story",
                "url": "https://broken.example.com/404",
                "source": "TechCrunch",
                "category": "tech",
                "published_at": fresh_iso,
                "score": 200,
            },
        ]

        def fake_head(url: str, **kwargs: object) -> MagicMock:
            if "broken.example.com" in url:
                return _make_response(status_code=404)
            if "science.example.com" in url:
                return _make_response(status_code=405)  # forces GET fallback
            return _make_response(status_code=200)

        def fake_get(url: str, **kwargs: object) -> MagicMock:
            ctx = MagicMock()
            ctx.__enter__.return_value = _make_response(
                status_code=200 if "science.example.com" in url else 500
            )
            ctx.__exit__.return_value = False
            return ctx

        monkeypatch.setattr(validator.requests, "head", fake_head)
        monkeypatch.setattr(validator.requests, "get", fake_get)

        sent = {"https://tech.example.com/already-sent"}
        result = validator.validate_items(items, sent_urls=sent, check_http=True)

        titles = [item["title"] for item in result]
        assert titles == [
            "Upcoming Hackathon Range",
            "Fresh Science Story",
            "Fresh Tech Story",
        ]

    def test_validate_items_hackathon_human_date_ranges(self) -> None:
        items = [
            {
                "title": "Past Range Hackathon",
                "url": "https://mlh.io/past-range",
                "source": "MLH",
                "category": "hackathon",
                "deadline": "Jan 10 - 12, 2020",
                "score": 50,
            },
            {
                "title": "Future Range Hackathon",
                "url": "https://mlh.io/future-range",
                "source": "MLH",
                "category": "hackathon",
                "deadline": "Nov 01 - Dec 15, 2099",
                "score": 50,
            },
        ]
        result = validator.validate_items(items, sent_urls=set(), check_http=False)
        assert [it["title"] for it in result] == ["Future Range Hackathon"]


# ---------------------------------------------------------------------------
# Fetcher tests
# ---------------------------------------------------------------------------


class TestFetcher:
    def test_fetch_rss_feeds_parses_and_handles_errors(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        now = datetime.now(timezone.utc)
        pub_rfc = now.strftime("%a, %d %b %Y %H:%M:%S +0000")
        rss_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0">
          <channel>
            <title>Test Tech Feed</title>
            <item>
              <title>AI Compiler &amp; Runtime Update</title>
              <link>https://tech.example.com/compiler</link>
              <pubDate>{pub_rfc}</pubDate>
              <description>&lt;p&gt;Faster &lt;b&gt;JIT&lt;/b&gt; execution.&lt;/p&gt;</description>
            </item>
          </channel>
        </rss>"""

        def fake_session_get(self: object, url: str, **kwargs: object) -> MagicMock:
            if "fail.example.com" in url:
                raise requests.Timeout("timed out")
            return _make_response(status_code=200, text=rss_xml)

        monkeypatch.setattr(fetcher.requests.Session, "get", fake_session_get)

        items = fetcher.fetch_rss_feeds(
            tech_feeds=[
                {"name": "GoodTech", "url": "https://good.example.com/rss"},
                {"name": "BadTech", "url": "https://fail.example.com/rss"},
            ],
            science_feeds=[{"name": "GoodSci", "url": "https://sci.example.com/rss"}],
        )

        assert len(items) == 2
        assert {it["category"] for it in items} == {"tech", "science"}
        tech_item = next(it for it in items if it["category"] == "tech")
        assert tech_item["title"] == "AI Compiler & Runtime Update"
        assert tech_item["summary"] == "Faster JIT execution."
        assert tech_item["published_at"].endswith("Z")

    def test_fetch_hacker_news_parses_and_skips_dead_items(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        now_ts = int(datetime.now(timezone.utc).timestamp())

        def fake_session_get(self: object, url: str, **kwargs: object) -> MagicMock:
            if url == config.HN_TOP_STORIES_URL:
                return _make_response(status_code=200, json_data=[101, 102, 103])
            if "101.json" in url:
                return _make_response(
                    status_code=200,
                    json_data={
                        "id": 101,
                        "type": "story",
                        "title": "Show HN: Local Zero-Copy DB",
                        "url": "https://db.example.com",
                        "time": now_ts,
                        "score": 250,
                        "descendants": 42,
                    },
                )
            if "102.json" in url:
                return _make_response(
                    status_code=200,
                    json_data={"id": 102, "type": "story", "dead": True, "title": "Dead"},
                )
            if "103.json" in url:
                return _make_response(
                    status_code=200,
                    json_data={
                        "id": 103,
                        "type": "story",
                        "title": "Ask HN: Best profiler?",
                        "text": "<p>Looking for advice.</p>",
                        "time": now_ts,
                        "score": 80,
                    },
                )
            raise requests.RequestException("unexpected url")

        monkeypatch.setattr(fetcher.requests.Session, "get", fake_session_get)
        items = fetcher.fetch_hacker_news(limit=3)
        assert len(items) == 2
        assert items[0]["url"] == "https://db.example.com"
        assert "250 points, 42 comments" in items[0]["summary"]
        assert items[1]["url"] == "https://news.ycombinator.com/item?id=103"
        assert items[1]["summary"] == "Looking for advice."

    def test_fetch_hackathons_devpost_and_mlh_with_void_tags(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        devpost_payload = {
            "hackathons": [
                {
                    "title": "Open Cloud Hack",
                    "url": "https://opencloud.devpost.com/",
                    "open_state": "open",
                    "displayed_location": {"location": "Online"},
                    "prize_amount": "<span>$25,000</span>",
                    "submission_period_dates": "Dec 01 - Dec 20, 2099",
                    "themes": [{"name": "AI"}, {"name": "DevTools"}],
                    "registrations_count": 500,
                },
                {
                    "title": "Closed Hack",
                    "url": "https://closed.devpost.com/",
                    "open_state": "ended",
                },
            ]
        }
        # Include unclosed <img> and <br> tags inside MLH event card to verify depth handling
        mlh_html = """
        <html><body>
          <div class="event">
            <a class="event-link" href="/events/hack-alpha">
              <div class="image-wrap"><img src="/alpha.png" alt="Alpha"></div>
              <h3 class="event-name">Hack Alpha</h3>
              <p class="event-date">Jan 15 - 17, 2099<br>Weekend</p>
              <div class="event-location"><span>Boston</span>, <span>MA</span></div>
            </a>
          </div>
          <div class="event">
            <a class="event-link" href="https://mlh.io/events/hack-beta">
              <img src="/beta.png">
              <h3 class="event-name">Hack Beta</h3>
              <p class="event-date">Feb 10 - 12, 2099</p>
              <div class="event-location">Online</div>
            </a>
          </div>
        </body></html>
        """

        def fake_session_get(self: object, url: str, **kwargs: object) -> MagicMock:
            if config.DEVPOST_HACKATHONS_URL in url:
                return _make_response(status_code=200, json_data=devpost_payload)
            if "mlh.io/seasons/2026/events" in url:
                return _make_response(status_code=200, text=mlh_html)
            return _make_response(status_code=404, text="Not Found")

        monkeypatch.setattr(fetcher.requests.Session, "get", fake_session_get)
        items = fetcher.fetch_hackathons()

        titles = [it["title"] for it in items]
        assert "Open Cloud Hack" in titles
        assert "Closed Hack" not in titles
        assert "Hack Alpha" in titles
        assert "Hack Beta" in titles

        alpha = next(it for it in items if it["title"] == "Hack Alpha")
        assert alpha["url"] == "https://mlh.io/events/hack-alpha"
        assert alpha["location"] == "Boston, MA"

    def test_extract_place_and_india_hackathons_devfolio_unstop(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert fetcher.extract_place("Bengaluru startup raises seed round", source="Inc42") == "Bengaluru"
        assert fetcher.extract_place("ISRO tests cryogenic engine", source="The Hindu Science") == "ISRO · Sriharikota"
        assert fetcher.extract_place("IIT Madras launches AI lab", source="Livemint Tech") == "IIT Madras · Chennai"
        assert fetcher.extract_place("New UPI security standard", source="TechCrunch") == "Pan-India"
        assert fetcher.extract_place("Linux kernel memory update", source="Ars Technica", region="global") == "Global"

        devfolio_payload = {
            "result": [
                {
                    "name": "Bengaluru AI Buildathon",
                    "slug": "blr-ai-build",
                    "city": "Bengaluru",
                    "state": "Karnataka",
                    "country": "India",
                    "is_online": False,
                    "ends_at": "2099-12-18T18:30:00.000Z",
                    "hackathon_setting": {"reg_ends_at": "2099-12-10T18:30:00.000Z"},
                    "themes": [{"name": "AI/ML"}],
                }
            ]
        }
        unstop_payload = {
            "data": {
                "data": [
                    {
                        "title": "Smart India FinTech Hack",
                        "public_url": "hackathons/smart-india-fintech-123",
                        "end_date": "2099-12-31T12:01:00+05:30",
                        "region": "online",
                        "organisation": {"name": "IIT Bombay"},
                        "prizes": [{"others": "INR 2,00,000 Pool"}],
                        "locations": [{"city": "Mumbai", "state": "Maharashtra", "country": "India"}],
                        "registerCount": 500,
                    }
                ]
            }
        }

        def fake_session_get(self: object, url: str, **kwargs: object) -> MagicMock:
            if config.DEVFOLIO_HACKATHONS_URL in url:
                return _make_response(status_code=200, json_data=devfolio_payload)
            if config.UNSTOP_HACKATHONS_URL in url:
                return _make_response(status_code=200, json_data=unstop_payload)
            return _make_response(status_code=404, text="Not Found")

        monkeypatch.setattr(fetcher.requests.Session, "get", fake_session_get)
        items = fetcher.fetch_hackathons()
        by_source = {it["source"]: it for it in items}
        assert by_source["Devfolio"]["url"] == "https://blr-ai-build.devfolio.co/"
        assert by_source["Devfolio"]["place"] == "Bengaluru"
        assert by_source["Unstop"]["url"] == "https://unstop.com/hackathons/smart-india-fintech-123"
        assert by_source["Unstop"]["place"] == "IIT Bombay · Mumbai"
        assert by_source["Unstop"]["prize"] == "INR 2,00,000 Pool"

    def test_fetch_hackathons_graceful_on_network_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def failing_get(self: object, url: str, **kwargs: object) -> MagicMock:
            raise requests.ConnectionError("offline")

        monkeypatch.setattr(fetcher.requests.Session, "get", failing_get)
        assert fetcher.fetch_hackathons() == []


# ---------------------------------------------------------------------------
# Curator tests
# ---------------------------------------------------------------------------


class TestCurator:
    def test_load_active_sponsor_from_repo_and_date_filtering(
        self, tmp_path: Path
    ) -> None:
        repo_sponsor = curator.load_active_sponsor(config.SPONSORS_PATH)
        assert repo_sponsor is not None
        assert repo_sponsor["name"] == "Daily Tech Radar Community"

        today = datetime.now(timezone.utc).date()
        sponsors_file = tmp_path / "sponsors.json"
        sponsors_file.write_text(
            json.dumps(
                {
                    "sponsors": [
                        {
                            "active": True,
                            "start_date": (today + timedelta(days=2)).isoformat(),
                            "end_date": (today + timedelta(days=10)).isoformat(),
                            "name": "Future Sponsor",
                            "cta_url": "https://future.example.com",
                        },
                        {
                            "active": True,
                            "start_date": (today - timedelta(days=5)).isoformat(),
                            "end_date": (today - timedelta(days=1)).isoformat(),
                            "name": "Expired Sponsor",
                            "cta_url": "https://expired.example.com",
                        },
                        {
                            "active": True,
                            "start_date": (today - timedelta(days=1)).isoformat(),
                            "end_date": (today + timedelta(days=1)).isoformat(),
                            "name": "Active Sponsor",
                            "tagline": "Ship faster",
                            "description": "Zero-config CI",
                            "cta_text": "Try Now",
                            "cta_url": "https://active.example.com",
                            "badge": "Sponsored",
                        },
                    ]
                }
            ),
            encoding="utf-8",
        )
        loaded = curator.load_active_sponsor(sponsors_file)
        assert loaded is not None
        assert loaded["name"] == "Active Sponsor"

    def test_curate_deterministic_fallback(self, tmp_path: Path) -> None:
        items = [
            {
                "title": "Tech One",
                "url": "https://tech.example.com/1",
                "source": "Hacker News",
                "category": "tech",
                "summary": "Summary 1",
                "score": 100,
            },
            {
                "title": "Science One",
                "url": "https://sci.example.com/1",
                "source": "Quanta Magazine",
                "category": "science",
                "summary": "Sci summary",
                "score": 70,
            },
            {
                "title": "Hack One",
                "url": "https://devpost.com/hack1",
                "source": "Devpost",
                "category": "hackathon",
                "deadline": "2099-05-01",
                "location": "Online",
                "prize": "$10,000",
                "summary": "Build AI tools.",
                "score": 50,
            },
        ]
        result = curator.curate_newsletter(
            items, sponsors_path=config.SPONSORS_PATH, use_llm=False
        )
        assert len(result["tech_stories"]) == 1
        assert len(result["science_stories"]) == 1
        assert len(result["hackathons"]) == 1
        assert "place" in result["tech_stories"][0]
        assert "why_it_matters" not in result["tech_stories"][0]
        assert result["sponsor"]["name"] == "Daily Tech Radar Community"
        assert set(result["included_urls"]) == {
            "https://tech.example.com/1",
            "https://sci.example.com/1",
            "https://devpost.com/hack1",
        }

    def test_curate_india_first_blend_and_short_preview(self) -> None:
        items = [
            {
                "title": f"India Story {i}",
                "url": f"https://inc42.com/india-{i}",
                "source": "Inc42",
                "category": "tech",
                "place": "Bengaluru",
                "region": "india",
                "summary": "First sentence here. Second sentence here. Third long sentence that should be trimmed out for brevity in the newsletter preview.",
                "score": 80 - i,
            }
            for i in range(4)
        ] + [
            {
                "title": f"Global Story {i}",
                "url": f"https://techcrunch.com/global-{i}",
                "source": "TechCrunch",
                "category": "tech",
                "place": "Global",
                "region": "global",
                "summary": "Global breakthrough.",
                "score": 95 - i,
            }
            for i in range(4)
        ]

        result = curator.curate_newsletter(items, use_llm=False)
        selected = result["tech_stories"]
        assert len(selected) == config.MAX_TECH_STORIES
        india_count = sum(1 for s in selected if s["place"] != "Global")
        assert india_count >= 3
        assert "Third long sentence" not in selected[0]["summary"]

    def test_curate_gemini_and_url_anti_hallucination_guard(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        items = [
            {
                "title": "Real Tech Item",
                "url": "https://real.example.com/post?utm_source=rss",
                "source": "Ars Technica",
                "category": "tech",
                "summary": "Real summary",
                "score": 90,
            }
        ]

        llm_payload = {
            "issue_title": "Morning AI Issue",
            "subject_line": "Real Tech & More",
            "preview_text": "Top picks",
            "intro_note": "Good morning builders.",
            "tech_stories": [
                {
                    "title": "Real Tech Item (Edited)",
                    "url": "https://real.example.com/post/",  # normalized match -> resolves to canonical URL
                    "source": "Invented Source",
                    "summary": "Crisp summary",
                    "why_it_matters": "Saves compute.",
                },
                {
                    "title": "Hallucinated Story",
                    "url": "https://hallucinated.example.com/fake",
                    "source": "Fake",
                    "summary": "Should be dropped",
                    "why_it_matters": "Never existed",
                },
            ],
            "science_stories": [],
            "hackathons": [],
        }

        fake_models = MagicMock()
        fake_models.generate_content.return_value = types.SimpleNamespace(
            text=json.dumps(llm_payload)
        )
        fake_client = MagicMock(models=fake_models)

        fake_genai_mod = types.ModuleType("google.genai")
        fake_genai_mod.Client = MagicMock(return_value=fake_client)
        fake_types_mod = types.ModuleType("google.genai.types")
        fake_types_mod.GenerateContentConfig = lambda **kw: kw
        fake_genai_mod.types = fake_types_mod
        fake_google_mod = types.ModuleType("google")
        fake_google_mod.genai = fake_genai_mod

        monkeypatch.setitem(sys.modules, "google", fake_google_mod)
        monkeypatch.setitem(sys.modules, "google.genai", fake_genai_mod)
        monkeypatch.setitem(sys.modules, "google.genai.types", fake_types_mod)
        monkeypatch.setattr(config, "GEMINI_API_KEY", "test-gemini-key")
        monkeypatch.setattr(config, "GROQ_API_KEY", "")

        result = curator.curate_newsletter(items, use_llm=True)
        assert result["subject_line"] == "Real Tech & More"
        assert len(result["tech_stories"]) == 1
        assert result["tech_stories"][0]["url"] == "https://real.example.com/post?utm_source=rss"
        assert result["tech_stories"][0]["source"] == "Ars Technica"

    def test_curate_falls_back_to_groq_and_rejects_all_hallucinated(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        items = [
            {
                "title": "Deterministic Tech",
                "url": "https://example.com/real",
                "source": "TechCrunch",
                "category": "tech",
                "summary": "Real story.",
                "score": 55,
            }
        ]
        monkeypatch.setattr(config, "GEMINI_API_KEY", "")
        monkeypatch.setattr(config, "GROQ_API_KEY", "test-groq-key")

        groq_json = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "issue_title": "Groq Curated",
                                "subject_line": "Groq Subject",
                                "preview_text": "Preview",
                                "intro_note": "Intro",
                                "tech_stories": [
                                    {
                                        "title": "Fake",
                                        "url": "https://not-in-candidates.example.com",
                                        "source": "Fake",
                                        "summary": "Fake",
                                        "why_it_matters": "Fake",
                                    }
                                ],
                                "science_stories": [],
                                "hackathons": [],
                            }
                        )
                    }
                }
            ]
        }

        monkeypatch.setattr(
            curator.requests,
            "post",
            lambda *args, **kwargs: _make_response(status_code=200, json_data=groq_json),
        )

        # All LLM URLs hallucinated -> _sanitize_llm_output returns None -> deterministic fallback
        result = curator.curate_newsletter(items, use_llm=True)
        assert result["tech_stories"][0]["url"] == "https://example.com/real"
        assert result["subject_line"].startswith("India Tech & Science Radar:")


# ---------------------------------------------------------------------------
# Renderer tests
# ---------------------------------------------------------------------------


class TestRenderer:
    def test_render_newsletter_html_text_sponsor_and_xss_escaping(self) -> None:
        data = {
            "edition_date": "2026-12-09",
            "issue_title": "Morning Brief <script>alert(1)</script>",
            "subject_line": "Daily Radar",
            "preview_text": "Top signals",
            "intro_note": "Hello & welcome!",
            "tech_stories": [
                {
                    "title": "<img src=x onerror=alert(1)>Kernel Patch",
                    "url": "https://kernel.example.com/patch",
                    "source": "Ars Technica",
                    "place": "Bengaluru",
                    "summary": "Faster I/O.",
                }
            ],
            "science_stories": [],
            "hackathons": [
                {
                    "title": "Global AI Sprint",
                    "url": "javascript:alert(1)",  # unsafe scheme -> sanitized away
                    "source": "Devpost",
                    "deadline": "2026-12-30",
                    "location": "Online",
                    "prize": "$50,000",
                    "summary": "Build agents.",
                }
            ],
            "sponsor": {
                "name": "Acme Tools",
                "tagline": "Deploy in seconds",
                "description": "Free tier for builders.",
                "cta_text": "Get Started",
                "cta_url": "https://acme.example.com",
                "badge": "Sponsor Spotlight",
            },
        }

        html_body, text_body = renderer.render_newsletter(
            data, unsubscribe_url="https://radar.example.com/unsub"
        )

        parser = _HtmlSanityParser()
        parser.feed(html_body)
        parser.close()
        assert "html" in parser.tags and "table" in parser.tags

        # XSS payload must be escaped, not raw
        assert "<script>alert(1)</script>" not in html_body
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_body
        assert "<img src=x onerror=alert(1)>" not in html_body
        assert "javascript:alert(1)" not in html_body

        # Empty science section omitted; tech, hackathon, sponsor, unsubscribe included
        assert "Tech News" in html_body
        assert "Bengaluru" in html_body
        assert "Read full story" in html_body
        assert "Why it matters" not in html_body
        assert "#04120c" in html_body and "#d4af37" in html_body
        assert "Science &amp; Research" not in html_body
        assert "Upcoming Hackathons" in html_body
        assert "Acme Tools" in html_body
        assert "https://radar.example.com/unsub" in html_body

        # Plain-text checks
        assert "TECH NEWS" in text_body
        assert "Bengaluru" in text_body
        assert "SCIENCE & RESEARCH" not in text_body
        assert "UPCOMING HACKATHONS" in text_body
        assert "ACME TOOLS" in text_body.upper()
        assert "Unsubscribe: https://radar.example.com/unsub" in text_body

    def test_render_newsletter_without_sponsor_or_hackathons(self) -> None:
        data = {
            "edition_date": "2026-12-09",
            "issue_title": "Minimal Issue",
            "tech_stories": [
                {
                    "title": "Solo Tech Item",
                    "url": "https://tech.example.com/solo",
                    "source": "HN",
                    "summary": "Summary.",
                    "why_it_matters": "Matters.",
                }
            ],
            "science_stories": [],
            "hackathons": [],
            "sponsor": None,
        }
        html_body, text_body = renderer.render_newsletter(data)
        assert "Solo Tech Item" in html_body
        assert "Upcoming Hackathons" not in html_body
        assert "SPONSOR SPOTLIGHT" not in html_body
        assert "SPONSOR SPOTLIGHT" not in text_body
        assert "UPCOMING HACKATHONS" not in text_body


# ---------------------------------------------------------------------------
# Mailer tests
# ---------------------------------------------------------------------------


class TestMailer:
    def test_dry_run_skips_http_requests(self, monkeypatch: pytest.MonkeyPatch) -> None:
        post_mock = MagicMock()
        monkeypatch.setattr(mailer.requests, "post", post_mock)
        monkeypatch.setattr(config, "EMAIL_PROVIDER", "brevo")

        result = mailer.send_newsletter(
            subject="Test Subject",
            html_body="<p>Hi</p>",
            text_body="Hi",
            dry_run=True,
        )
        assert result == {"status": "dry_run", "provider": "brevo", "subject": "Test Subject"}
        post_mock.assert_not_called()

    def test_brevo_campaign_create_and_send(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(config, "EMAIL_PROVIDER", "brevo")
        monkeypatch.setattr(config, "EMAIL_API_KEY", "xkeysib-secret-123")
        monkeypatch.setattr(config, "SENDER_EMAIL", "radar@example.com")
        monkeypatch.setattr(config, "SENDER_NAME", "Radar Bot")
        monkeypatch.setattr(config, "AUDIENCE_ID", "42")

        calls: list[tuple[str, dict]] = []

        def fake_post(url: str, **kwargs: object) -> MagicMock:
            calls.append((url, kwargs))
            if url == mailer.BREVO_CAMPAIGNS_URL:
                return _make_response(status_code=201, json_data={"id": 99})
            if url == f"{mailer.BREVO_CAMPAIGNS_URL}/99/sendNow":
                return _make_response(status_code=204, text="")
            raise AssertionError(f"Unexpected URL: {url}")

        monkeypatch.setattr(mailer.requests, "post", fake_post)
        res = mailer.send_newsletter("Daily Issue", "<h1>Hi</h1>", "Hi", dry_run=False)

        assert res == {
            "status": "sent",
            "provider": "brevo",
            "subject": "Daily Issue",
            "campaign_id": 99,
        }
        assert len(calls) == 2
        assert calls[0][1]["json"]["recipients"] == {"listIds": [42]}
        assert calls[0][1]["headers"]["api-key"] == "xkeysib-secret-123"

    def test_resend_broadcast_and_single_email_modes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(config, "EMAIL_PROVIDER", "resend")
        monkeypatch.setattr(config, "EMAIL_API_KEY", "re_secret_abc")
        monkeypatch.setattr(config, "SENDER_EMAIL", "radar@example.com")
        monkeypatch.setattr(config, "SENDER_NAME", "Radar")

        # 1) Audience UUID -> broadcast create + send
        monkeypatch.setattr(config, "AUDIENCE_ID", "aud-12345")
        broadcast_calls: list[str] = []

        def fake_broadcast_post(url: str, **kwargs: object) -> MagicMock:
            broadcast_calls.append(url)
            if url == mailer.RESEND_BROADCASTS_URL:
                return _make_response(status_code=200, json_data={"id": "bc_777"})
            if url == f"{mailer.RESEND_BROADCASTS_URL}/bc_777/send":
                return _make_response(status_code=200, json_data={"id": "bc_777"})
            raise AssertionError(url)

        monkeypatch.setattr(mailer.requests, "post", fake_broadcast_post)
        res_bc = mailer.send_newsletter("Issue", "<p>Body</p>", "Body", dry_run=False)
        assert res_bc["mode"] == "broadcast"
        assert res_bc["broadcast_id"] == "bc_777"
        assert len(broadcast_calls) == 2

        # 2) Email address in AUDIENCE_ID -> single email mode
        monkeypatch.setattr(config, "AUDIENCE_ID", "tester@example.com")
        monkeypatch.setattr(
            mailer.requests,
            "post",
            lambda url, **kw: _make_response(status_code=200, json_data={"id": "em_1"}),
        )
        res_em = mailer.send_newsletter("Issue", "<p>Body</p>", "Body", dry_run=False)
        assert res_em["mode"] == "email"
        assert res_em["email_id"] == "em_1"

    def test_mailer_redacts_api_key_in_errors(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        secret = "super-secret-api-key-999"
        monkeypatch.setattr(config, "EMAIL_PROVIDER", "brevo")
        monkeypatch.setattr(config, "EMAIL_API_KEY", secret)
        monkeypatch.setattr(config, "SENDER_EMAIL", "radar@example.com")
        monkeypatch.setattr(config, "AUDIENCE_ID", "5")

        def failing_post(url: str, **kwargs: object) -> MagicMock:
            return _make_response(
                status_code=401,
                json_data={"message": f"Invalid key {secret} provided"},
            )

        monkeypatch.setattr(mailer.requests, "post", failing_post)
        with pytest.raises(mailer.MailerError) as exc_info:
            mailer.send_newsletter("Subj", "<p>Hi</p>", "Hi", dry_run=False)

        assert secret not in str(exc_info.value)
        assert "[REDACTED]" in str(exc_info.value)


# ---------------------------------------------------------------------------
# End-to-end CLI orchestration tests (main.py)
# ---------------------------------------------------------------------------


class TestMainOrchestration:
    def test_end_to_end_dry_run_does_not_mutate_sent_urls_and_writes_preview(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sent_cache = tmp_path / "sent_urls.json"
        initial_cache = {"updated_at": None, "urls": ["https://old.example.com/item"]}
        sent_cache.write_text(json.dumps(initial_cache, indent=2) + "\n", encoding="utf-8")
        preview_file = tmp_path / "preview.html"

        monkeypatch.setattr(config, "SENT_URLS_PATH", sent_cache)
        monkeypatch.setattr(config, "DRY_RUN", False)

        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        sample_items = [
            {
                "title": "Rust Kernel Driver Merged",
                "url": "https://tech.example.com/rust-driver?utm_source=hn",
                "source": "Hacker News",
                "category": "tech",
                "published_at": now_iso,
                "summary": "Safe driver abstractions land upstream.",
                "score": 320,
            },
            {
                "title": "Room-Temp Optical Switch",
                "url": "https://science.example.com/optical",
                "source": "Nature News",
                "category": "science",
                "published_at": now_iso,
                "summary": "Ultra-low power photonic logic.",
                "score": 95,
            },
            {
                "title": "Global Builders Hackathon",
                "url": "https://devpost.com/global-builders",
                "source": "Devpost",
                "category": "hackathon",
                "published_at": "",
                "summary": "Open AI & systems sprint.",
                "deadline": "2099-12-01",
                "location": "Online",
                "prize": "$20,000",
                "score": 80,
            },
        ]

        monkeypatch.setattr(cli_main, "fetch_all_items", lambda: sample_items)
        # Ensure validator.load_sent_urls / save_sent_urls use tmp sent_cache via default arg binding
        monkeypatch.setattr(
            cli_main,
            "load_sent_urls",
            lambda: validator.load_sent_urls(sent_cache),
        )
        monkeypatch.setattr(
            cli_main,
            "save_sent_urls",
            lambda urls: validator.save_sent_urls(urls, sent_cache),
        )

        exit_code = cli_main.main(
            [
                "--dry-run",
                "--no-llm",
                "--skip-http-check",
                "--output-html",
                str(preview_file),
            ]
        )

        assert exit_code == 0
        assert preview_file.exists()
        html = preview_file.read_text(encoding="utf-8")
        assert "Rust Kernel Driver Merged" in html
        assert "Room-Temp Optical Switch" in html
        assert "Global Builders Hackathon" in html

        # Dry-run MUST NOT mutate sent_urls.json
        assert json.loads(sent_cache.read_text(encoding="utf-8")) == initial_cache

    def test_end_to_end_live_send_updates_sent_urls(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sent_cache = tmp_path / "sent_urls.json"
        sent_cache.write_text('{"updated_at": null, "urls": []}\n', encoding="utf-8")

        monkeypatch.setattr(config, "DRY_RUN", False)
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        sample_items = [
            {
                "title": "Live Delivered Story",
                "url": "https://tech.example.com/live?utm_medium=feed",
                "source": "TechCrunch",
                "category": "tech",
                "published_at": now_iso,
                "summary": "Delivered story.",
                "score": 50,
            }
        ]

        monkeypatch.setattr(cli_main, "fetch_all_items", lambda: sample_items)
        monkeypatch.setattr(
            cli_main,
            "load_sent_urls",
            lambda: validator.load_sent_urls(sent_cache),
        )
        monkeypatch.setattr(
            cli_main,
            "save_sent_urls",
            lambda urls: validator.save_sent_urls(urls, sent_cache),
        )
        monkeypatch.setattr(
            cli_main,
            "send_newsletter",
            lambda **kw: {"status": "sent", "provider": "brevo", "campaign_id": 1},
        )

        exit_code = cli_main.main(["--no-llm", "--skip-http-check"])
        assert exit_code == 0

        saved = json.loads(sent_cache.read_text(encoding="utf-8"))
        assert saved["urls"] == ["https://tech.example.com/live"]
