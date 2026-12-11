import test from "node:test";
import assert from "node:assert/strict";
import { handleRequest, handleScheduled } from "../src/index.js";

const BASE_ENV = {
  EMAIL_API_KEY: "test-brevo-api-key",
  AUDIENCE_ID: "2",
  SENDER_EMAIL: "radar@example.com",
  OWNER_EMAIL: "owner@example.com",
  SENDER_NAME: "Radar India",
  AUTH_SECRET: "super-secret-signing-key-for-tests-1234",
  PORTAL_SNAPSHOT_URL: "https://example.com/portal_snapshot.json",
  PORTAL_ARCHIVE_URL: "https://example.com/archive.json",
};

const SAMPLE_SNAPSHOT = {
  generated_at: "2026-12-09T06:00:00Z",
  edition_date: "December 09, 2026",
  issue_title: "India DeepTech & Hackathons",
  intro_note: "Morning briefing.",
  read_time_minutes: 4,
  total_signals: 1,
  counts: {
    total_hackathons: 1,
    india_hackathons: 1,
    global_hackathons: 0,
    happening_now: 1,
    closing_soon: 0,
    daily_signals: 1,
  },
  cities: [{ city: "Bengaluru", count: 1 }],
  hackathons: [
    {
      title: "Bengaluru Agentic Sprint",
      url: "https://bengaluru-sprint.devfolio.co/",
      source: "Devfolio",
      place: "Bengaluru",
      city: "Bengaluru",
      mode: "In-Person",
      is_india: true,
      status: "happening_now",
      status_label: "Happening Now",
      deadline: "Dec 12, 2026",
      prize_pool: "₹5,00,000",
    },
  ],
  news_feed: [
    {
      component_type: "hero_card",
      headline: "RISC-V Edge AI Silicon Clears Tape-Out",
      summary: "Indian engineers completed validation.",
      why_it_matters: "Cuts inference cost.",
      region_tag: "Bengaluru",
      source_name: "Inc42",
      url: "https://inc42.com/example-riscv",
    },
  ],
  teaser: {
    edition_date: "December 09, 2026",
    counts: {
      total_hackathons: 1,
      india_hackathons: 1,
      global_hackathons: 0,
      happening_now: 1,
      closing_soon: 0,
      daily_signals: 1,
    },
    cities: [{ city: "Bengaluru", count: 1 }],
    preview_hackathons: [
      {
        title: "Bengaluru Agentic Sprint",
        url: "https://should-be-stripped.example.com",
        city: "Bengaluru",
        status_label: "Happening Now",
      },
    ],
    preview_signals: [
      {
        headline: "RISC-V Edge AI Silicon Clears Tape-Out",
        url: "https://should-be-stripped.example.com",
      },
    ],
  },
};

test("GET /api/teaser strips URLs and exposes safe public counts", async () => {
  const mockFetch = async () =>
    new Response(JSON.stringify(SAMPLE_SNAPSHOT), { status: 200 });

  const req = new Request("https://radar.example.com/api/teaser");
  const res = await handleRequest(req, BASE_ENV, mockFetch);
  assert.equal(res.status, 200);
  const body = await res.json();
  assert.equal(body.counts.india_hackathons, 1);
  assert.equal(body.preview_hackathons[0].title, "Bengaluru Agentic Sprint");
  assert.equal("url" in body.preview_hackathons[0], false);
  assert.equal("url" in body.preview_signals[0], false);
});

test("GET /api/portal returns 401 for unauthenticated visitors", async () => {
  const req = new Request("https://radar.example.com/api/portal");
  const res = await handleRequest(req, BASE_ENV, async () => new Response("{}"));
  assert.equal(res.status, 401);
});

test("Full registration -> OTP verification -> authenticated /api/portal flow", async () => {
  let sentOtpHtml = "";
  let createdContactPayload = null;

  const mockFetch = async (url, init = {}) => {
    const u = String(url);
    if (u.includes("/v3/contacts") && init.method === "POST") {
      createdContactPayload = JSON.parse(init.body);
      return new Response(JSON.stringify({ id: 99 }), { status: 201 });
    }
    if (u.includes("/v3/smtp/email")) {
      const payload = JSON.parse(init.body);
      sentOtpHtml = payload.textContent || payload.htmlContent || "";
      return new Response(JSON.stringify({ messageId: "msg-1" }), { status: 201 });
    }
    if (u.includes("portal_snapshot.json")) {
      return new Response(JSON.stringify(SAMPLE_SNAPSHOT), { status: 200 });
    }
    if (u.includes("archive.json")) {
      return new Response(JSON.stringify({ editions: [{ edition_date: "December 09, 2026" }] }), {
        status: 200,
      });
    }
    return new Response("Not Found", { status: 404 });
  };

  // 1. Register
  const regReq = new Request("https://radar.example.com/api/register", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: "Aarav@Example.com", name: "Aarav", city: "Bengaluru" }),
  });
  const regRes = await handleRequest(regReq, BASE_ENV, mockFetch);
  assert.equal(regRes.status, 200);
  const regJson = await regRes.json();
  assert.equal(regJson.requiresOtp, true);
  assert.ok(regJson.challengeToken);
  assert.deepEqual(createdContactPayload.listIds, [2]);
  assert.equal(createdContactPayload.email, "aarav@example.com");

  const otpMatch = sentOtpHtml.match(/Verification Code:\s*(\d{6})/);
  assert.ok(otpMatch, "OTP should be emailed via Brevo");
  const otp = otpMatch[1];

  // 2. Wrong OTP fails
  const badVerify = await handleRequest(
    new Request("https://radar.example.com/api/verify-otp", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        email: "aarav@example.com",
        otp: "000000",
        challengeToken: regJson.challengeToken,
      }),
    }),
    BASE_ENV,
    mockFetch
  );
  assert.equal(badVerify.status, 401);

  // 3. Correct OTP succeeds & issues cookie + sessionToken
  const goodVerify = await handleRequest(
    new Request("https://radar.example.com/api/verify-otp", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        email: "aarav@example.com",
        otp,
        challengeToken: regJson.challengeToken,
      }),
    }),
    BASE_ENV,
    mockFetch
  );
  assert.equal(goodVerify.status, 200);
  const setCookie = goodVerify.headers.get("Set-Cookie") || "";
  assert.ok(setCookie.includes("radar_session="));
  assert.ok(setCookie.includes("HttpOnly"));
  const verifyJson = await goodVerify.json();
  assert.ok(verifyJson.sessionToken);

  // 4. Authenticated /api/portal returns full URLs & archive
  const cookiePair = setCookie.split(";")[0];
  const portalRes = await handleRequest(
    new Request("https://radar.example.com/api/portal", {
      headers: { Cookie: cookiePair },
    }),
    BASE_ENV,
    mockFetch
  );
  assert.equal(portalRes.status, 200);
  const portalJson = await portalRes.json();
  assert.equal(portalJson.subscriber.email, "aarav@example.com");
  assert.equal(portalJson.hackathons[0].url, "https://bengaluru-sprint.devfolio.co/");
  assert.equal(portalJson.archive.length, 1);
});

test("POST /api/login blocks non-subscribers and emails OTP to active subscribers", async () => {
  const mockFetch = async (url, init = {}) => {
    const u = String(url);
    if (u.includes("missing%40example.com")) {
      return new Response(JSON.stringify({ message: "Contact does not exist" }), { status: 404 });
    }
    if (u.includes("active%40example.com")) {
      return new Response(
        JSON.stringify({ email: "active@example.com", listIds: [2], emailBlacklisted: false }),
        { status: 200 }
      );
    }
    if (u.includes("/v3/smtp/email")) {
      return new Response(JSON.stringify({ messageId: "otp-2" }), { status: 201 });
    }
    return new Response("Not Found", { status: 404 });
  };

  const missingRes = await handleRequest(
    new Request("https://radar.example.com/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: "missing@example.com" }),
    }),
    BASE_ENV,
    mockFetch
  );
  assert.equal(missingRes.status, 404);

  const okRes = await handleRequest(
    new Request("https://radar.example.com/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: "active@example.com" }),
    }),
    BASE_ENV,
    mockFetch
  );
  assert.equal(okRes.status, 200);
  const okJson = await okRes.json();
  assert.equal(okJson.requiresOtp, true);
});

test("handleScheduled triggers GitHub workflow_dispatch when GITHUB_DISPATCH_TOKEN is set", async () => {
  const skipped = await handleScheduled({ cron: "30 2 * * *" }, BASE_ENV, async () => {
    throw new Error("Should not fetch without token");
  });
  assert.equal(skipped.triggered, false);

  let calledUrl = "";
  let calledPayload = null;
  const result = await handleScheduled(
    { cron: "30 2 * * *" },
    {
      ...BASE_ENV,
      GITHUB_DISPATCH_TOKEN: "ghp-test-dispatch-token",
      GITHUB_REPO: "Dharun-Vengatesan/daily-tech-newsletter",
      GITHUB_WORKFLOW_FILE: "daily_newsletter.yml",
      GITHUB_REF: "main",
    },
    async (url, init = {}) => {
      calledUrl = String(url);
      calledPayload = JSON.parse(init.body);
      return new Response(null, { status: 204 });
    }
  );
  assert.equal(result.triggered, true);
  assert.equal(
    calledUrl,
    "https://api.github.com/repos/Dharun-Vengatesan/daily-tech-newsletter/actions/workflows/daily_newsletter.yml/dispatches"
  );
  assert.deepEqual(calledPayload, { ref: "main", inputs: { dry_run: false } });
});
