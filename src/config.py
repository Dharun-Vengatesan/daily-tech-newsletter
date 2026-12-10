"""Configuration and environment settings for the newsletter pipeline."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# Paths
BASE_DIR: Path = Path(__file__).resolve().parent.parent
DATA_DIR: Path = BASE_DIR / "data"
TEMPLATES_DIR: Path = BASE_DIR / "templates"
SENT_URLS_PATH: Path = DATA_DIR / "sent_urls.json"
LAST_SEND_PATH: Path = DATA_DIR / "last_send.json"
SPONSORS_PATH: Path = DATA_DIR / "sponsors.json"
PORTAL_SNAPSHOT_PATH: Path = DATA_DIR / "portal_snapshot.json"
PORTAL_ARCHIVE_PATH: Path = DATA_DIR / "archive.json"
MAX_ARCHIVE_EDITIONS: int = 30

# Load environment variables from project .env if present
load_dotenv(dotenv_path=BASE_DIR / ".env")
load_dotenv()

# Thresholds & Limits
NEWS_MAX_AGE_HOURS: int = 24
MAX_TECH_STORIES: int = 5
MAX_SCIENCE_STORIES: int = 4
MAX_HACKATHONS: int = 4
HTTP_TIMEOUT_SECONDS: int = 10
MAX_SENT_URLS_HISTORY: int = 1000
HN_TOP_STORIES_LIMIT: int = 30

# HTTP Identity
USER_AGENT: str = (
    "DailyTechNewsletterBot/1.0 (+https://github.com/daily-tech-newsletter)"
)

# RSS Feeds (India-first blend ~70-80% + global breakthroughs)
TECH_RSS_FEEDS: list[dict[str, str]] = [
    {"name": "Inc42", "url": "https://inc42.com/feed/", "region": "india"},
    {"name": "YourStory", "url": "https://yourstory.com/feed", "region": "india"},
    {"name": "Analytics India Mag", "url": "https://analyticsindiamag.com/feed/", "region": "india"},
    {"name": "Livemint Tech", "url": "https://www.livemint.com/rss/technology", "region": "india"},
    {"name": "Indian Express Tech", "url": "https://indianexpress.com/section/technology/feed/", "region": "india"},
    {"name": "TechCrunch", "url": "https://techcrunch.com/feed/", "region": "global"},
    {"name": "Ars Technica", "url": "https://feeds.arstechnica.com/arstechnica/index", "region": "global"},
]

SCIENCE_RSS_FEEDS: list[dict[str, str]] = [
    {"name": "The Hindu Science", "url": "https://www.thehindu.com/sci-tech/science/feeder/default.rss", "region": "india"},
    {"name": "The Hindu Sci-Tech", "url": "https://www.thehindu.com/sci-tech/feeder/default.rss", "region": "india"},
    {"name": "ScienceDaily", "url": "https://www.sciencedaily.com/rss/all.xml", "region": "global"},
    {"name": "Phys.org", "url": "https://phys.org/rss-feed/", "region": "global"},
]

# API Endpoints
HN_TOP_STORIES_URL: str = "https://hacker-news.firebaseio.com/v0/topstories.json"
HN_ITEM_URL: str = "https://hacker-news.firebaseio.com/v0/item/{id}.json"
DEVFOLIO_HACKATHONS_URL: str = "https://api.devfolio.co/api/hackathons"
UNSTOP_HACKATHONS_URL: str = "https://unstop.com/api/public/opportunity/search-result"
DEVPOST_HACKATHONS_URL: str = "https://devpost.com/api/hackathons"
MLH_EVENTS_URL: str = "https://mlh.io/seasons/2026/events"
MLH_SEASONS_URL_TEMPLATE: str = "https://mlh.io/seasons/{year}/events"

# LLM Configuration
GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL: str = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip() or "llama-3.3-70b-versatile"
GROQ_API_URL: str = "https://api.groq.com/openai/v1/chat/completions"

# Email Delivery Configuration
EMAIL_PROVIDER: str = (os.getenv("EMAIL_PROVIDER", "brevo").strip() or "brevo").lower()
EMAIL_API_KEY: str = os.getenv("EMAIL_API_KEY", "").strip()
SENDER_EMAIL: str = os.getenv("SENDER_EMAIL", "").strip()
SENDER_NAME: str = os.getenv("SENDER_NAME", "Daily Tech Radar").strip() or "Daily Tech Radar"
AUDIENCE_ID: str = os.getenv("AUDIENCE_ID", "").strip()
UNSUBSCRIBE_URL: str = os.getenv("UNSUBSCRIBE_URL", "").strip()
DRY_RUN: bool = os.getenv("DRY_RUN", "false").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}


class Config:
    """Convenience container exposing configuration attributes."""

    BASE_DIR = BASE_DIR
    DATA_DIR = DATA_DIR
    TEMPLATES_DIR = TEMPLATES_DIR
    SENT_URLS_PATH = SENT_URLS_PATH
    LAST_SEND_PATH = LAST_SEND_PATH
    SPONSORS_PATH = SPONSORS_PATH
    PORTAL_SNAPSHOT_PATH = PORTAL_SNAPSHOT_PATH
    PORTAL_ARCHIVE_PATH = PORTAL_ARCHIVE_PATH
    MAX_ARCHIVE_EDITIONS = MAX_ARCHIVE_EDITIONS

    NEWS_MAX_AGE_HOURS = NEWS_MAX_AGE_HOURS
    MAX_TECH_STORIES = MAX_TECH_STORIES
    MAX_SCIENCE_STORIES = MAX_SCIENCE_STORIES
    MAX_HACKATHONS = MAX_HACKATHONS
    HTTP_TIMEOUT_SECONDS = HTTP_TIMEOUT_SECONDS
    MAX_SENT_URLS_HISTORY = MAX_SENT_URLS_HISTORY
    HN_TOP_STORIES_LIMIT = HN_TOP_STORIES_LIMIT
    USER_AGENT = USER_AGENT

    TECH_RSS_FEEDS = TECH_RSS_FEEDS
    SCIENCE_RSS_FEEDS = SCIENCE_RSS_FEEDS
    HN_TOP_STORIES_URL = HN_TOP_STORIES_URL
    HN_ITEM_URL = HN_ITEM_URL
    DEVFOLIO_HACKATHONS_URL = DEVFOLIO_HACKATHONS_URL
    UNSTOP_HACKATHONS_URL = UNSTOP_HACKATHONS_URL
    DEVPOST_HACKATHONS_URL = DEVPOST_HACKATHONS_URL
    MLH_EVENTS_URL = MLH_EVENTS_URL
    MLH_SEASONS_URL_TEMPLATE = MLH_SEASONS_URL_TEMPLATE

    GEMINI_API_KEY = GEMINI_API_KEY
    GEMINI_MODEL = GEMINI_MODEL
    GROQ_API_KEY = GROQ_API_KEY
    GROQ_MODEL = GROQ_MODEL
    GROQ_API_URL = GROQ_API_URL

    EMAIL_PROVIDER = EMAIL_PROVIDER
    EMAIL_API_KEY = EMAIL_API_KEY
    SENDER_EMAIL = SENDER_EMAIL
    SENDER_NAME = SENDER_NAME
    AUDIENCE_ID = AUDIENCE_ID
    UNSUBSCRIBE_URL = UNSUBSCRIBE_URL
    DRY_RUN = DRY_RUN
