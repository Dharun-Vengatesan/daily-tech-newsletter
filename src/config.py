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
SPONSORS_PATH: Path = DATA_DIR / "sponsors.json"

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

# RSS Feeds
TECH_RSS_FEEDS: list[dict[str, str]] = [
    {"name": "TechCrunch", "url": "https://techcrunch.com/feed/"},
    {"name": "Ars Technica", "url": "https://feeds.arstechnica.com/arstechnica/index"},
    {"name": "The Verge", "url": "https://www.theverge.com/rss/index.xml"},
    {"name": "MIT Technology Review", "url": "https://www.technologyreview.com/feed/"},
]

SCIENCE_RSS_FEEDS: list[dict[str, str]] = [
    {"name": "ScienceDaily", "url": "https://www.sciencedaily.com/rss/all.xml"},
    {"name": "Phys.org", "url": "https://phys.org/rss-feed/"},
    {"name": "Quanta Magazine", "url": "https://api.quantamagazine.org/feed/"},
    {"name": "Nature News", "url": "https://www.nature.com/nature.rss"},
]

# API Endpoints
HN_TOP_STORIES_URL: str = "https://hacker-news.firebaseio.com/v0/topstories.json"
HN_ITEM_URL: str = "https://hacker-news.firebaseio.com/v0/item/{id}.json"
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
    SPONSORS_PATH = SPONSORS_PATH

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
