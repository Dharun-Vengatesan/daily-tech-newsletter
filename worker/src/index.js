/**
 * Cloudflare Worker: Subscriber-Only Auth Gate, Brevo Sync, & India Hackathon Portal API.
 * Stateless zero-database HMAC-SHA256 OTP + 30-day subscriber sessions.
 */

const BREVO_CONTACTS_URL = "https://api.brevo.com/v3/contacts";
const BREVO_SMTP_URL = "https://api.brevo.com/v3/smtp/email";
const SESSION_COOKIE_NAME = "radar_session";
const OTP_TTL_SECONDS = 600; // 10 minutes
const SESSION_TTL_SECONDS = 30 * 24 * 60 * 60; // 30 days
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
const encoder = new TextEncoder();

function base64UrlEncode(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let binary = "";
  for (let i = 0; i < arr.length; i += 1) {
    binary += String.fromCharCode(arr[i]);
  }
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function base64UrlDecode(str) {
  const padded = str.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (str.length % 4)) % 4);
  const binary = atob(padded);
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    out[i] = binary.charCodeAt(i);
  }
  return out;
}

async function importHmacKey(secret) {
  if (!secret || secret.length < 16) {
    throw new Error("AUTH_SECRET is not configured (minimum 16 characters required).");
  }
  return crypto.subtle.importKey(
    "raw",
    encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign", "verify"]
  );
}

async function signPayload(payloadObj, secret) {
  const payloadB64 = base64UrlEncode(encoder.encode(JSON.stringify(payloadObj)));
  const key = await importHmacKey(secret);
  const sig = await crypto.subtle.sign("HMAC", key, encoder.encode(payloadB64));
  return `${payloadB64}.${base64UrlEncode(sig)}`;
}

async function verifySignedToken(token, secret, expectedType) {
  if (!token || typeof token !== "string" || !token.includes(".")) {
    return null;
  }
  const parts = token.split(".");
  if (parts.length !== 2) {
    return null;
  }
  const [payloadB64, sigB64] = parts;
  try {
    const key = await importHmacKey(secret);
    const sigBytes = base64UrlDecode(sigB64);
    const ok = await crypto.subtle.verify("HMAC", key, sigBytes, encoder.encode(payloadB64));
    if (!ok) {
      return null;
    }
    const payload = JSON.parse(new TextDecoder().decode(base64UrlDecode(payloadB64)));
    if (!payload || payload.typ !== expectedType) {
      return null;
    }
    const nowSec = Math.floor(Date.now() / 1000);
    if (typeof payload.exp !== "number" || payload.exp < nowSec) {
      return null;
    }
    return payload;
  } catch {
    return null;
  }
}

function generateOtpCode() {
  const bytes = new Uint32Array(1);
  crypto.getRandomValues(bytes);
  return String(100000 + (bytes[0] % 900000));
}

function corsHeaders(request, env) {
  const origin = request.headers.get("Origin") || "";
  const allowed = (env.ALLOWED_ORIGIN || "").trim();
  let allowOrigin = allowed || "*";
  if (allowed === "*" && origin) {
    allowOrigin = origin;
  } else if (!allowed && origin) {
    allowOrigin = origin;
  }
  return {
    "Access-Control-Allow-Origin": allowOrigin,
    "Access-Control-Allow-Credentials": "true",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Accept, Authorization",
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
  };
}

function jsonResponse(request, env, data, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      ...corsHeaders(request, env),
      ...extraHeaders,
    },
  });
}

function parseCookies(headerValue) {
  const cookies = {};
  if (!headerValue) return cookies;
  for (const part of headerValue.split(";")) {
    const idx = part.indexOf("=");
    if (idx === -1) continue;
    const key = part.slice(0, idx).trim();
    const val = part.slice(idx + 1).trim();
    cookies[key] = decodeURIComponent(val);
  }
  return cookies;
}

function extractSessionToken(request) {
  const authHeader = request.headers.get("Authorization") || "";
  if (authHeader.toLowerCase().startsWith("bearer ")) {
    return authHeader.slice(7).trim();
  }
  const cookies = parseCookies(request.headers.get("Cookie"));
  return cookies[SESSION_COOKIE_NAME] || "";
}

async function readJsonBody(request) {
  try {
    return await request.json();
  } catch {
    return null;
  }
}

function sanitizeTeaserPayload(snapshot) {
  const rawTeaser = snapshot?.teaser || {};
  const previewHackathons = (rawTeaser.preview_hackathons || snapshot?.hackathons || [])
    .slice(0, 4)
    .map((h) => ({
      title: h.title || "",
      source: h.source || "",
      place: h.place || "Pan-India",
      city: h.city || "Pan-India",
      mode: h.mode || "Hybrid",
      status: h.status || "upcoming",
      status_label: h.status_label || "Upcoming",
      deadline: h.deadline || null,
      prize_pool: h.prize_pool || null,
      is_featured: Boolean(h.is_featured),
    }));

  const previewSignals = (rawTeaser.preview_signals || snapshot?.news_feed || [])
    .slice(0, 3)
    .map((n) => ({
      component_type: n.component_type || "compact_item",
      headline: n.headline || "",
      region_tag: n.region_tag || "Pan-India",
      source_name: n.source_name || "Radar",
    }));

  return {
    generated_at: rawTeaser.generated_at || snapshot?.generated_at || "",
    edition_date: rawTeaser.edition_date || snapshot?.edition_date || "",
    issue_title: rawTeaser.issue_title || snapshot?.issue_title || "Daily Tech, Science & Hackathon Radar",
    counts: rawTeaser.counts || snapshot?.counts || {
      total_hackathons: 0,
      india_hackathons: 0,
      global_hackathons: 0,
      happening_now: 0,
      closing_soon: 0,
      daily_signals: 0,
    },
    cities: rawTeaser.cities || snapshot?.cities || [],
    preview_hackathons: previewHackathons,
    preview_signals: previewSignals,
    active_sponsor: rawTeaser.active_sponsor || snapshot?.sponsor || null,
  };
}

async function fetchJsonResource(kvKey, url, env, fetchImpl) {
  if (env.PORTAL_KV && typeof env.PORTAL_KV.get === "function") {
    const kvVal = await env.PORTAL_KV.get(kvKey, "json");
    if (kvVal) return kvVal;
  }
  if (!url) return null;
  const headers = { Accept: "application/json" };
  if (env.GITHUB_TOKEN) {
    headers.Authorization = `Bearer ${env.GITHUB_TOKEN}`;
  }
  const resp = await fetchImpl(url, { headers });
  if (!resp.ok) {
    throw new Error(`Upstream portal feed returned HTTP ${resp.status}`);
  }
  return resp.json();
}

async function sendOtpEmail({ email, otp, isNewSignup, env, fetchImpl }) {
  const senderEmail = (env.SENDER_EMAIL || "").trim();
  if (!senderEmail || !env.EMAIL_API_KEY) {
    throw new Error("Worker secrets EMAIL_API_KEY and SENDER_EMAIL must be configured.");
  }

  const subject = `Your Radar India Access Code: ${otp}`;
  const heading = isNewSignup
    ? "Welcome to Radar India — verify your email to unlock the portal"
    : "Your Radar India subscriber login code";
  const htmlContent = `
    <div style="background:#04120c;color:#f3f8f4;font-family:Segoe UI,Arial,sans-serif;padding:28px;border-radius:14px;border:1px solid #d4af37;max-width:520px;margin:0 auto;">
      <p style="margin:0 0 8px;color:#34d399;font-size:12px;letter-spacing:1.4px;text-transform:uppercase;font-weight:700;">RADAR INDIA · SUBSCRIBER PORTAL</p>
      <h2 style="margin:0 0 14px;color:#f3f8f4;font-size:20px;">${heading}</h2>
      <p style="margin:0 0 18px;color:#a6c0b1;font-size:14px;line-height:1.5;">Enter this 6-digit verification code within 10 minutes to unlock full India hackathon links, deadlines, and daily tech &amp; science briefings:</p>
      <div style="background:#0b2619;border:1px solid #d4af37;border-radius:10px;padding:16px;text-align:center;margin:0 0 18px;">
        <span style="font-size:32px;font-weight:800;letter-spacing:8px;color:#f5c542;">${otp}</span>
      </div>
      <p style="margin:0;color:#7fa38f;font-size:12px;">If you did not request access to Radar India, you can safely ignore this email.</p>
    </div>
  `;

  const resp = await fetchImpl(BREVO_SMTP_URL, {
    method: "POST",
    headers: {
      "api-key": env.EMAIL_API_KEY,
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify({
      sender: {
        name: env.SENDER_NAME || "Daily Tech, Science & Hackathon Radar",
        email: senderEmail,
      },
      to: [{ email }],
      subject,
      htmlContent,
      textContent: `${heading}\n\nVerification Code: ${otp}\nExpires in 10 minutes.`,
    }),
  });

  if (!resp.ok) {
    const detail = await resp.text();
    throw new Error(`Brevo OTP send failed (${resp.status}): ${detail.slice(0, 200)}`);
  }
}

async function handleRegister(request, env, fetchImpl) {
  const body = await readJsonBody(request);
  const email = String(body?.email || "").trim().toLowerCase();
  const name = String(body?.name || "").trim().slice(0, 80);
  const city = String(body?.city || "").trim().slice(0, 60);

  if (!EMAIL_RE.test(email)) {
    return jsonResponse(request, env, { error: "Please enter a valid email address." }, 400);
  }
  if (!env.EMAIL_API_KEY || !env.AUDIENCE_ID) {
    return jsonResponse(request, env, { error: "Worker newsletter secrets are not configured." }, 500);
  }

  const attributes = {};
  if (name) attributes.FIRSTNAME = name;
  if (city) attributes.CITY = city;

  const brevoPayload = {
    email,
    listIds: [Number(env.AUDIENCE_ID)],
    updateEnabled: true,
    emailBlacklisted: false,
  };
  if (Object.keys(attributes).length > 0) {
    brevoPayload.attributes = attributes;
  }

  const addRes = await fetchImpl(BREVO_CONTACTS_URL, {
    method: "POST",
    headers: {
      "api-key": env.EMAIL_API_KEY,
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify(brevoPayload),
  });

  if (!addRes.ok) {
    const errText = await addRes.text();
    return jsonResponse(
      request,
      env,
      { error: `Failed adding subscriber (${addRes.status}): ${errText.slice(0, 160)}` },
      502
    );
  }

  const otp = generateOtpCode();
  const exp = Math.floor(Date.now() / 1000) + OTP_TTL_SECONDS;
  const challengeToken = await signPayload(
    { typ: "otp", email, otp, exp },
    env.AUTH_SECRET
  );

  await sendOtpEmail({ email, otp, isNewSignup: true, env, fetchImpl });

  return jsonResponse(request, env, {
    ok: true,
    requiresOtp: true,
    email,
    challengeToken,
    expiresInSeconds: OTP_TTL_SECONDS,
    message: "Subscribed to 8:00 AM IST Radar! Check your inbox for the 6-digit portal unlock code.",
  });
}

async function handleLogin(request, env, fetchImpl) {
  const body = await readJsonBody(request);
  const email = String(body?.email || "").trim().toLowerCase();
  if (!EMAIL_RE.test(email)) {
    return jsonResponse(request, env, { error: "Please enter a valid email address." }, 400);
  }
  if (!env.EMAIL_API_KEY || !env.AUDIENCE_ID) {
    return jsonResponse(request, env, { error: "Worker secrets are not configured." }, 500);
  }

  const contactRes = await fetchImpl(`${BREVO_CONTACTS_URL}/${encodeURIComponent(email)}`, {
    method: "GET",
    headers: {
      "api-key": env.EMAIL_API_KEY,
      Accept: "application/json",
    },
  });

  if (contactRes.status === 404) {
    return jsonResponse(
      request,
      env,
      { error: "This email is not subscribed yet. Register free on the New Subscriber tab to unlock access." },
      404
    );
  }
  if (!contactRes.ok) {
    return jsonResponse(request, env, { error: "Unable to verify subscriber status right now." }, 502);
  }

  const contact = await contactRes.json();
  const audienceNum = Number(env.AUDIENCE_ID);
  const listIds = Array.isArray(contact?.listIds) ? contact.listIds.map(Number) : [];
  if (contact?.emailBlacklisted || !listIds.includes(audienceNum)) {
    return jsonResponse(
      request,
      env,
      { error: "Subscription is inactive or unsubscribed. Re-register free to restore portal access." },
      403
    );
  }

  const otp = generateOtpCode();
  const exp = Math.floor(Date.now() / 1000) + OTP_TTL_SECONDS;
  const challengeToken = await signPayload(
    { typ: "otp", email, otp, exp },
    env.AUTH_SECRET
  );

  await sendOtpEmail({ email, otp, isNewSignup: false, env, fetchImpl });

  return jsonResponse(request, env, {
    ok: true,
    requiresOtp: true,
    email,
    challengeToken,
    expiresInSeconds: OTP_TTL_SECONDS,
    message: "Verification code sent! Enter the 6-digit code from your inbox.",
  });
}

async function handleVerifyOtp(request, env) {
  const body = await readJsonBody(request);
  const email = String(body?.email || "").trim().toLowerCase();
  const otp = String(body?.otp || "").trim();
  const challengeToken = String(body?.challengeToken || "").trim();

  if (!EMAIL_RE.test(email) || !/^\d{6}$/.test(otp) || !challengeToken) {
    return jsonResponse(request, env, { error: "Valid email and 6-digit verification code are required." }, 400);
  }

  const decoded = await verifySignedToken(challengeToken, env.AUTH_SECRET, "otp");
  if (!decoded || decoded.email !== email || decoded.otp !== otp) {
    return jsonResponse(request, env, { error: "Invalid or expired verification code." }, 401);
  }

  const exp = Math.floor(Date.now() / 1000) + SESSION_TTL_SECONDS;
  const sessionToken = await signPayload(
    { typ: "session", email, exp },
    env.AUTH_SECRET
  );

  const isHttps = request.url.startsWith("https://");
  const cookieAttrs = [
    `${SESSION_COOKIE_NAME}=${encodeURIComponent(sessionToken)}`,
    "Path=/",
    "HttpOnly",
    "SameSite=Lax",
    `Max-Age=${SESSION_TTL_SECONDS}`,
  ];
  if (isHttps) cookieAttrs.push("Secure");

  return jsonResponse(
    request,
    env,
    {
      ok: true,
      authenticated: true,
      subscriber: { email },
      sessionToken,
      message: "Subscriber portal unlocked!",
    },
    200,
    { "Set-Cookie": cookieAttrs.join("; ") }
  );
}

async function handleSponsorInquiry(request, env, fetchImpl) {
  const body = await readJsonBody(request);
  const name = String(body?.name || "").trim().slice(0, 100);
  const email = String(body?.email || "").trim().toLowerCase();
  const organization = String(body?.organization || "").trim().slice(0, 120);
  const packageType = String(body?.packageType || "Featured Hackathon Pin").trim().slice(0, 80);
  const targetUrl = String(body?.targetUrl || "").trim().slice(0, 300);
  const message = String(body?.message || "").trim().slice(0, 1500);

  if (!name || !EMAIL_RE.test(email) || !message) {
    return jsonResponse(request, env, { error: "Name, valid email, and details are required." }, 400);
  }

  const ownerEmail = (env.OWNER_EMAIL || env.SENDER_EMAIL || "").trim();
  const senderEmail = (env.SENDER_EMAIL || "").trim();
  if (!ownerEmail || !senderEmail || !env.EMAIL_API_KEY) {
    return jsonResponse(request, env, { error: "Sponsor inbox settings are not configured." }, 500);
  }

  const resp = await fetchImpl(BREVO_SMTP_URL, {
    method: "POST",
    headers: {
      "api-key": env.EMAIL_API_KEY,
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify({
      sender: { name: env.SENDER_NAME || "Radar India Portal", email: senderEmail },
      to: [{ email: ownerEmail }],
      replyTo: { email, name },
      subject: `[Radar India Monetization] ${packageType} inquiry from ${organization || name}`,
      textContent: [
        `Package: ${packageType}`,
        `Name: ${name}`,
        `Email: ${email}`,
        `Organization: ${organization || "N/A"}`,
        `URL: ${targetUrl || "N/A"}`,
        "",
        "Details:",
        message,
      ].join("\n"),
    }),
  });

  if (!resp.ok) {
    return jsonResponse(request, env, { error: "Could not deliver inquiry email right now." }, 502);
  }

  return jsonResponse(request, env, {
    ok: true,
    message: "Inquiry received! We'll reply within 24 hours with slot availability.",
  });
}

export async function handleRequest(request, env, fetchImpl = fetch) {
  const url = new URL(request.url);
  const path = url.pathname;

  if (path.startsWith("/api/") && request.method === "OPTIONS") {
    return new Response(null, { status: 204, headers: corsHeaders(request, env) });
  }

  try {
    if (path === "/api/health" && request.method === "GET") {
      return jsonResponse(request, env, { ok: true, service: "india-radar-portal" });
    }

    if (path === "/api/teaser" && request.method === "GET") {
      const snapshot = await fetchJsonResource("portal_snapshot", env.PORTAL_SNAPSHOT_URL, env, fetchImpl);
      return jsonResponse(request, env, sanitizeTeaserPayload(snapshot || {}));
    }

    if ((path === "/api/register" || path === "/subscribe") && request.method === "POST") {
      return await handleRegister(request, env, fetchImpl);
    }

    if (path === "/api/login" && request.method === "POST") {
      return await handleLogin(request, env, fetchImpl);
    }

    if (path === "/api/verify-otp" && request.method === "POST") {
      return await handleVerifyOtp(request, env);
    }

    if (path === "/api/session" && request.method === "GET") {
      const token = extractSessionToken(request);
      const session = await verifySignedToken(token, env.AUTH_SECRET, "session");
      if (!session) {
        return jsonResponse(request, env, { authenticated: false });
      }
      return jsonResponse(request, env, { authenticated: true, subscriber: { email: session.email } });
    }

    if (path === "/api/logout" && request.method === "POST") {
      return jsonResponse(
        request,
        env,
        { ok: true },
        200,
        { "Set-Cookie": `${SESSION_COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0` }
      );
    }

    if (path === "/api/portal" && request.method === "GET") {
      const token = extractSessionToken(request);
      const session = await verifySignedToken(token, env.AUTH_SECRET, "session");
      if (!session) {
        return jsonResponse(
          request,
          env,
          { error: "Subscriber authentication required. Register or sign in to view full portal." },
          401
        );
      }

      const [snapshot, archive] = await Promise.all([
        fetchJsonResource("portal_snapshot", env.PORTAL_SNAPSHOT_URL, env, fetchImpl),
        fetchJsonResource("archive", env.PORTAL_ARCHIVE_URL, env, fetchImpl).catch(() => null),
      ]);

      return jsonResponse(request, env, {
        ...(snapshot || {}),
        subscriber: { email: session.email },
        archive: archive?.editions || [],
      });
    }

    if (path === "/api/sponsor-inquiry" && request.method === "POST") {
      return await handleSponsorInquiry(request, env, fetchImpl);
    }

    if (path.startsWith("/api/")) {
      return jsonResponse(request, env, { error: "Not found" }, 404);
    }

    if (env.ASSETS && typeof env.ASSETS.fetch === "function") {
      return env.ASSETS.fetch(request);
    }

    return new Response("Not found", { status: 404 });
  } catch (err) {
    return jsonResponse(
      request,
      env,
      { error: err instanceof Error ? err.message : "Unexpected server error" },
      500
    );
  }
}

export async function handleScheduled(event, env, fetchImpl = fetch) {
  const token = (env.GITHUB_DISPATCH_TOKEN || env.GITHUB_TOKEN || "").trim();
  const repo = (env.GITHUB_REPO || "Dharun-Vengatesan/daily-tech-newsletter").trim();
  const workflowFile = (env.GITHUB_WORKFLOW_FILE || "daily_newsletter.yml").trim();
  const ref = (env.GITHUB_REF || "main").trim();

  if (!token) {
    return { triggered: false, reason: "GITHUB_DISPATCH_TOKEN not configured" };
  }

  const dispatchUrl = `https://api.github.com/repos/${repo}/actions/workflows/${workflowFile}/dispatches`;
  const resp = await fetchImpl(dispatchUrl, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
      "Content-Type": "application/json",
      "User-Agent": "IndiaRadarPortalWorker/1.0",
    },
    body: JSON.stringify({ ref, inputs: { dry_run: false } }),
  });

  if (!resp.ok) {
    const detail = await resp.text();
    throw new Error(`GitHub workflow_dispatch failed (${resp.status}): ${detail.slice(0, 200)}`);
  }

  return { triggered: true, repo, workflowFile, ref, cron: event?.cron || "" };
}

export default {
  async fetch(request, env) {
    return handleRequest(request, env, fetch);
  },
  async scheduled(event, env, ctx) {
    ctx.waitUntil(handleScheduled(event, env, fetch));
  },
};
