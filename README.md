# Daily Tech, Science & Hackathon Radar

A **$0/month**, fully automated daily newsletter pipeline that fetches `<24h` tech & science stories plus active hackathons, validates live links and deduplicates history, curates & summarizes with **Gemini 2.5 Flash** (with Groq and deterministic fallbacks), renders a mobile-responsive HTML + plain-text email, and delivers every morning at **8:00 AM IST (02:30 UTC)** via **GitHub Actions** and **Brevo / Resend**.

---

## Architecture Overview

```text
  GitHub Actions (cron: '30 2 * * *' == 08:00 AM IST)
        │
        ▼
  1. Fetch (src/fetcher.py)
     ├── Tech RSS (TechCrunch, Ars Technica, MIT Tech Review, The Verge)
     ├── Science RSS (ScienceDaily, Phys.org, Quanta Magazine, Nature News)
     ├── Hacker News Firebase API
     └── Hackathons (Devpost API + MLH events)
        │
        ▼
  2. Validate & Deduplicate (src/validator.py)
     ├── Strip UTM params & compare against data/sent_urls.json
     ├── Enforce <24h recency (news) & unexpired deadlines (hackathons)
     └── Verify HTTP 200 status concurrently
        │
        ▼
  3. Curate & Summarize (src/curator.py)
     ├── Gemini 2.5 Flash structured JSON output (Primary)
     ├── Groq Chat Completions fallback (Optional)
     ├── Deterministic rule-based fallback (Zero-key offline mode)
     └── Inject active sponsor from data/sponsors.json
        │
        ▼
  4. Render & Deliver (src/renderer.py + src/mailer.py)
     ├── Jinja2 responsive table-based HTML + plain-text email
     ├── Brevo Campaigns API or Resend Broadcasts/Emails API
     └── Commit updated data/sent_urls.json back to repo
```

Subscriber signups are handled by a static landing page (`web/`) hosted on **GitHub Pages** or **Cloudflare Pages**, posting emails to a lightweight **Cloudflare Worker proxy** so your email provider API key is never exposed in client-side code.

---

## Zero-Cost Stack Breakdown

| Layer | Service | Free-Tier Allowance |
| :--- | :--- | :--- |
| **Scheduler & Compute** | GitHub Actions (`ubuntu-latest`) | 2,000 mins/month (public repos: unlimited) |
| **Primary LLM Curation** | Google Gemini API (`gemini-2.5-flash`) | Free tier rate-limited API access |
| **Fallback LLM (Optional)** | Groq API | Free developer tier |
| **Email Delivery** | Brevo *or* Resend | Brevo: 300 emails/day · Resend: 3,000 emails/month |
| **Landing Page Hosting** | GitHub Pages *or* Cloudflare Pages | Unlimited static hosting + HTTPS |
| **Signup API Proxy** | Cloudflare Workers | 100,000 requests/day |
| **URL History & Sponsors** | Git JSON (`data/sent_urls.json`, `data/sponsors.json`) | $0 (stored in repository) |

---

## Project Tree

```text
daily-tech-newsletter/
├── .github/
│   └── workflows/
│       └── daily_newsletter.yml   # Daily 08:00 AM IST cron + manual dry-run workflow
├── data/
│   ├── sent_urls.json             # Rolling deduplication cache (up to 1,000 URLs)
│   └── sponsors.json              # Optional scheduled sponsor/partner spotlight slots
├── src/
│   ├── __init__.py
│   ├── config.py                  # Feed URLs, thresholds, and env var loading
│   ├── fetcher.py                 # RSS, Hacker News, Devpost & MLH fetchers
│   ├── validator.py               # URL normalization, recency/deadline & HTTP 200 checks
│   ├── curator.py                 # Gemini / Groq / deterministic curation + sponsor picker
│   ├── renderer.py                # Jinja2 HTML + plain-text email renderer
│   └── mailer.py                  # Brevo & Resend delivery integrations
├── templates/
│   └── newsletter.html            # Responsive email template (Gmail/Outlook/Apple Mail)
├── web/
│   ├── index.html                 # Static subscriber landing page & sample issue preview
│   └── style.css                  # Responsive dark-editorial stylesheet
├── main.py                        # End-to-end CLI orchestrator
├── requirements.txt               # Python runtime & test dependencies
├── .env.example                   # Environment variable template
└── README.md                      # Setup and deployment guide
```

---

## Local Setup & Dry-Run Testing

### 1. Create a virtual environment & install dependencies

```bash
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1

pip install -r requirements.txt
```

### 2. Configure environment variables

```bash
cp .env.example .env
```

Edit `.env` and fill in your `GEMINI_API_KEY` (and email provider credentials when ready to send real emails).

### 3. Run locally in dry-run mode

Preview the full pipeline without sending any emails or modifying `data/sent_urls.json`:

```bash
python main.py --dry-run --output-html preview.html
```

Useful CLI flags supported by `main.py`:

- `--dry-run`: Run fetch, validate, curate, and render without sending emails or mutating `data/sent_urls.json`.
- `--output-html preview.html`: Write the rendered HTML newsletter to disk for browser inspection.
- `--skip-http-check`: Skip live HTTP 200 verification for fast offline/local testing.
- `--no-llm`: Force deterministic curation without calling Gemini or Groq.

Example offline fast preview:

```bash
python main.py --dry-run --no-llm --skip-http-check --output-html preview.html
```

---

## GitHub Actions & Secrets Configuration

The workflow in [`.github/workflows/daily_newsletter.yml`](.github/workflows/daily_newsletter.yml) runs automatically every day at `02:30 UTC` (**8:00 AM IST**) and supports manual runs via **Actions → Daily Tech, Science & Hackathon Radar → Run workflow** (including a `dry_run` checkbox that uploads `preview.html` as a workflow artifact).

Add the following secrets in your GitHub repository under **Settings → Secrets and variables → Actions**:

| Secret Name | Required | Description |
| :--- | :--- | :--- |
| `GEMINI_API_KEY` | Recommended | Google AI Studio API key for Gemini curation |
| `GROQ_API_KEY` | Optional | Groq API key used if Gemini is unavailable or rate-limited |
| `EMAIL_PROVIDER` | Yes | `brevo` or `resend` |
| `EMAIL_API_KEY` | Yes | API key from Brevo or Resend |
| `SENDER_EMAIL` | Yes | Verified sender email address |
| `SENDER_NAME` | Yes | Display name (e.g. `Daily Tech, Science & Hackathon Radar`) |
| `AUDIENCE_ID` | Yes | Brevo numeric List ID (e.g. `2`) or Resend Audience UUID |
| `UNSUBSCRIBE_URL` | Yes | Unsubscribe link or provider token (e.g. `{{unsubscribe}}` for Brevo) |

Make sure repository workflow permissions allow committing `data/sent_urls.json` (`permissions: contents: write` is already declared in the workflow file).

---

## Sponsor Slot Configuration (`data/sponsors.json`)

You can feature a community announcement, open-source project, or paid sponsor card in `data/sponsors.json`. Entries support optional date windows (`start_date` / `end_date` in `YYYY-MM-DD`) and an `active` flag:

```json
{
  "sponsors": [
    {
      "id": "community-spotlight-01",
      "active": true,
      "start_date": "2026-01-01",
      "end_date": "2026-12-31",
      "badge": "Community Spotlight",
      "name": "Build with Open Benchmarks",
      "tagline": "Reproducible eval harnesses for local coding agents",
      "description": "Share your weekend hackathon project or open dataset with fellow engineers.",
      "cta_text": "Submit a Project",
      "cta_url": "https://example.com/submit"
    }
  ]
}
```

If no entry is active for the current date, the Sponsor Spotlight block is omitted cleanly from the email.

---

## Deploying the Web Signup Page (`web/`) Securely

Because `web/index.html` is a static site, **never put `EMAIL_API_KEY` inside browser JavaScript**. Instead:

1. Host the `web/` directory on **GitHub Pages** or **Cloudflare Pages** (zero cost).
2. Deploy the lightweight **Cloudflare Worker** below to receive `POST /subscribe` requests and forward them to Brevo or Resend using Worker Secrets.
3. Set `data-api-url="https://your-worker.your-subdomain.workers.dev/subscribe"` on `#signup-form` in `web/index.html` (or override `window.RADAR_CONFIG.apiUrl`).

### Cloudflare Worker Signup Proxy Snippet

Create a Worker, add secrets `EMAIL_API_KEY` and `AUDIENCE_ID` (plus `ALLOWED_ORIGIN`, e.g. `https://yourusername.github.io`), and deploy:

```javascript
export default {
  async fetch(request, env) {
    const allowedOrigin = env.ALLOWED_ORIGIN || "*";
    const corsHeaders = {
      "Access-Control-Allow-Origin": allowedOrigin,
      "Access-Control-Allow-Methods": "POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type, Accept",
      "Content-Type": "application/json"
    };

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: corsHeaders });
    }

    if (request.method !== "POST") {
      return new Response(JSON.stringify({ error: "Method not allowed" }), {
        status: 405,
        headers: corsHeaders
      });
    }

    let body;
    try {
      body = await request.json();
    } catch {
      return new Response(JSON.stringify({ error: "Invalid JSON body" }), {
        status: 400,
        headers: corsHeaders
      });
    }

    const email = (body.email || "").trim().toLowerCase();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email)) {
      return new Response(JSON.stringify({ error: "Invalid email address" }), {
        status: 400,
        headers: corsHeaders
      });
    }

    // Option A: Brevo Contacts API (default)
    const provider = (env.EMAIL_PROVIDER || "brevo").toLowerCase();
    let apiRes;

    if (provider === "resend") {
      apiRes = await fetch(
        `https://api.resend.com/audiences/${env.AUDIENCE_ID}/contacts`,
        {
          method: "POST",
          headers: {
            Authorization: `Bearer ${env.EMAIL_API_KEY}`,
            "Content-Type": "application/json"
          },
          body: JSON.stringify({ email, unsubscribed: false })
        }
      );
    } else {
      apiRes = await fetch("https://api.brevo.com/v3/contacts", {
        method: "POST",
        headers: {
          "api-key": env.EMAIL_API_KEY,
          "Content-Type": "application/json"
        },
        body: JSON.stringify({
          email,
          listIds: [Number(env.AUDIENCE_ID)],
          updateEnabled: true
        })
      });
    }

    if (!apiRes.ok) {
      return new Response(
        JSON.stringify({ error: "Could not complete subscription. Please try again." }),
        { status: 502, headers: corsHeaders }
      );
    }

    return new Response(
      JSON.stringify({ message: "Subscribed! See you at 8:00 AM IST." }),
      { status: 200, headers: corsHeaders }
    );
  }
};
```

---

## License

MIT
