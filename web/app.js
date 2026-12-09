(function () {
  "use strict";

  const SESSION_STORAGE_KEY = "radar_india_session_token";
  const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

  const state = {
    mode: "register", // "register" | "login"
    pendingEmail: "",
    challengeToken: "",
    sessionToken: localStorage.getItem(SESSION_STORAGE_KEY) || "",
    portalData: null,
    activeTab: "hackathons",
    hackFilters: {
      scope: "india",
      status: "all",
      city: "all",
      source: "all",
      search: "",
    },
  };

  // Elements
  const guestView = document.getElementById("guest-view");
  const portalView = document.getElementById("portal-view");
  const headerChip = document.getElementById("header-subscriber-chip");
  const headerEmail = document.getElementById("header-subscriber-email");
  const headerUnlockCta = document.getElementById("header-unlock-cta");
  const logoutBtn = document.getElementById("logout-btn");

  const tabRegister = document.getElementById("tab-register");
  const tabLogin = document.getElementById("tab-login");
  const registerExtraFields = document.getElementById("register-extra-fields");
  const authSubmitLabel = document.getElementById("auth-submit-label");

  const authRequestForm = document.getElementById("auth-request-form");
  const emailInput = document.getElementById("email-input");
  const nameInput = document.getElementById("name-input");
  const cityInput = document.getElementById("city-input");
  const submitBtn = document.getElementById("submit-btn");

  const otpVerifyForm = document.getElementById("otp-verify-form");
  const otpInput = document.getElementById("otp-input");
  const otpSentHint = document.getElementById("otp-sent-hint");
  const verifyOtpBtn = document.getElementById("verify-otp-btn");
  const backToEmailBtn = document.getElementById("back-to-email-btn");
  const resendOtpBtn = document.getElementById("resend-otp-btn");
  const feedbackEl = document.getElementById("form-feedback");

  const teaserList = document.getElementById("teaser-preview-list");
  const teaserEditionLabel = document.getElementById("teaser-edition-label");

  // Sponsor modal elements
  const sponsorModal = document.getElementById("sponsor-modal");
  const openSponsorBtn = document.getElementById("open-sponsor-modal-btn");
  const bannerSponsorBtn = document.getElementById("banner-sponsor-btn");
  const portalSponsorBtn = document.getElementById("portal-sponsor-btn");
  const closeSponsorBtn = document.getElementById("close-sponsor-modal-btn");
  const sponsorForm = document.getElementById("sponsor-inquiry-form");
  const spFeedback = document.getElementById("sp-feedback");

  function apiUrl(path) {
    const base = String((window.RADAR_CONFIG && window.RADAR_CONFIG.apiBaseUrl) || "").replace(/\/+$/, "");
    return `${base}${path}`;
  }

  function escapeHtml(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function setFeedback(targetEl, type, msg) {
    targetEl.className = "form-feedback" + (type ? ` is-${type}` : "");
    targetEl.textContent = msg;
  }

  function setBtnLoading(btn, isLoading) {
    if (!btn) return;
    btn.disabled = isLoading;
    btn.classList.toggle("is-loading", isLoading);
  }

  async function apiFetch(path, options = {}) {
    if (window.location.protocol === "file:" && !window.RADAR_CONFIG?.apiBaseUrl) {
      throw new Error(
        "Static file preview detected. Run `npm run dev` inside worker/ or deploy to Cloudflare to enable subscriber auth."
      );
    }

    const headers = {
      Accept: "application/json",
      ...(options.headers || {}),
    };
    if (options.body && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    if (state.sessionToken) {
      headers.Authorization = `Bearer ${state.sessionToken}`;
    }

    const resp = await fetch(apiUrl(path), {
      credentials: "include",
      ...options,
      headers,
    });

    let payload = {};
    try {
      payload = await resp.json();
    } catch {
      payload = {};
    }
    if (!resp.ok) {
      const err = new Error(payload.error || `Request failed (${resp.status})`);
      err.status = resp.status;
      throw err;
    }
    return payload;
  }

  function setAuthMode(mode) {
    state.mode = mode;
    const isReg = mode === "register";
    tabRegister.classList.toggle("is-active", isReg);
    tabLogin.classList.toggle("is-active", !isReg);
    tabRegister.setAttribute("aria-selected", String(isReg));
    tabLogin.setAttribute("aria-selected", String(!isReg));
    registerExtraFields.classList.toggle("hidden", !isReg);
    authSubmitLabel.textContent = isReg ? "Join & Send Code" : "Send Login Code";
    setFeedback(feedbackEl, "", "");
  }

  function showOtpStep(email, message) {
    state.pendingEmail = email;
    authRequestForm.classList.add("hidden");
    otpVerifyForm.classList.remove("hidden");
    otpSentHint.textContent = `Enter the 6-digit code sent to ${email}.`;
    setFeedback(feedbackEl, "success", message);
    otpInput.value = "";
    otpInput.focus();
  }

  function showEmailStep() {
    otpVerifyForm.classList.add("hidden");
    authRequestForm.classList.remove("hidden");
    setFeedback(feedbackEl, "", "");
  }

  function renderTeaser(teaser) {
    const counts = teaser.counts || {};
    document.getElementById("kpi-india-hacks").textContent = String(counts.india_hackathons ?? 0);
    document.getElementById("kpi-happening-now").textContent = String(counts.happening_now ?? 0);
    document.getElementById("kpi-closing-soon").textContent = String(counts.closing_soon ?? 0);
    document.getElementById("kpi-signals").textContent = String(counts.daily_signals ?? 0);

    if (teaser.edition_date) {
      teaserEditionLabel.textContent = `${teaser.edition_date} · Locked Preview`;
    }

    const hacks = teaser.preview_hackathons || [];
    const signals = teaser.preview_signals || [];
    if (!hacks.length && !signals.length) return;

    const blocks = [];
    hacks.slice(0, 2).forEach((h) => {
      blocks.push(`
        <section class="preview-section teaser-locked-card">
          <div class="section-tag tag-hack">&#127942; ${escapeHtml(h.status_label || "Upcoming")} &middot; ${escapeHtml(h.source || "India")}</div>
          <article class="preview-item">
            <div class="item-meta">
              <span class="source-tag">${escapeHtml(h.mode || "Hybrid")}</span>
              <span class="place-badge">&#128205; ${escapeHtml(h.place || h.city || "Pan-India")}</span>
            </div>
            <h3>${escapeHtml(h.title)}</h3>
            <div class="hack-badges">
              ${h.deadline ? `<span class="badge">&#9200; ${escapeHtml(h.deadline)}</span>` : ""}
              ${h.prize_pool ? `<span class="badge">&#127942; ${escapeHtml(h.prize_pool)}</span>` : ""}
            </div>
            <p class="teaser-blur">Full registration URL, eligibility criteria, and follow link unlock after free email verification.</p>
            <span class="lock-pill">&#128274; Subscriber-Only Link</span>
          </article>
        </section>
      `);
    });

    if (signals.length) {
      const topSig = signals[0];
      blocks.push(`
        <section class="preview-section teaser-locked-card">
          <div class="section-tag tag-tech">&#9889; TODAY'S BRIEFING SIGNAL</div>
          <article class="preview-item">
            <div class="item-meta">
              <span class="source-tag">${escapeHtml(topSig.source_name || "Radar")}</span>
              <span class="place-badge">&#128205; ${escapeHtml(topSig.region_tag || "Pan-India")}</span>
            </div>
            <h3>${escapeHtml(topSig.headline)}</h3>
            <p class="teaser-blur">Read the synthesized summary, why-it-matters impact box, and verified follow link inside.</p>
            <span class="lock-pill">&#128274; Register Free Above to Unlock</span>
          </article>
        </section>
      `);
    }

    teaserList.innerHTML = blocks.join("");
  }

  function renderHackathonsGrid() {
    const grid = document.getElementById("hackathons-grid");
    const all = state.portalData?.hackathons || [];
    const { scope, status, city, source, search } = state.hackFilters;
    const query = search.trim().toLowerCase();

    const filtered = all.filter((h) => {
      if (scope === "india" && !h.is_india) return false;
      if (status !== "all" && h.status !== status) return false;
      if (city !== "all" && h.city !== city) return false;
      if (source !== "all" && h.source !== source) return false;
      if (query) {
        const hay = `${h.title} ${h.place} ${h.city} ${h.summary} ${h.source}`.toLowerCase();
        if (!hay.includes(query)) return false;
      }
      return true;
    });

    if (!filtered.length) {
      grid.innerHTML = `
        <div class="portal-card" style="grid-column:1/-1;text-align:center;">
          <h3>No hackathons match these filters right now.</h3>
          <p>Try switching scope to All (India + Global) or clearing your city/search filters.</p>
        </div>
      `;
      return;
    }

    grid.innerHTML = filtered
      .map((h) => {
        const statusCls = `status-${escapeHtml(h.status || "upcoming")}`;
        return `
          <article class="portal-card ${h.is_featured ? "is-featured" : ""}">
            <div>
              <div class="item-meta">
                <span class="status-pill ${statusCls}">${escapeHtml(h.status_label || "Upcoming")}</span>
                ${h.is_featured ? `<span class="featured-badge">&#9733; Featured</span>` : ""}
                <span class="source-tag">${escapeHtml(h.source)}</span>
                <span class="place-badge">&#128205; ${escapeHtml(h.place || h.city)}</span>
              </div>
              <h3>${escapeHtml(h.title)}</h3>
              <div class="hack-badges" style="margin-bottom:10px;">
                <span class="badge">${escapeHtml(h.mode || "Hybrid")}</span>
                ${h.deadline ? `<span class="badge">&#9200; ${escapeHtml(h.deadline)}</span>` : ""}
                ${h.prize_pool ? `<span class="badge">&#127942; ${escapeHtml(h.prize_pool)}</span>` : ""}
              </div>
              <p>${escapeHtml(h.summary)}</p>
            </div>
            <div class="card-footer-row">
              <span style="font-size:0.78rem;color:var(--text-muted);">${h.is_india ? "India Ecosystem" : "Global"}</span>
              <a href="${escapeHtml(h.url)}" target="_blank" rel="noopener noreferrer" class="card-action-btn">
                Register / View &rarr;
              </a>
            </div>
          </article>
        `;
      })
      .join("");
  }

  function renderNewsSection(curated, newsFeed, heroEl, bentoEl, compactEl) {
    const hero = curated?.hero_card;
    if (hero && hero.headline) {
      heroEl.innerHTML = `
        <article class="hero-signal-card">
          <div class="item-meta">
            <span class="featured-badge">HERO SIGNAL</span>
            ${hero.metric_badge ? `<span class="badge">${escapeHtml(hero.metric_badge)}</span>` : ""}
            <span class="source-tag">${escapeHtml(hero.source_name || "Radar")}</span>
            <span class="place-badge">&#128205; ${escapeHtml(hero.region_tag || "Pan-India")}</span>
          </div>
          <h2 style="margin:10px 0 8px;font-size:1.38rem;">${escapeHtml(hero.headline)}</h2>
          <p style="margin:0;color:var(--text);">${escapeHtml(hero.summary)}</p>
          ${
            hero.why_it_matters
              ? `<div class="why-box"><strong>Why It Matters</strong>${escapeHtml(hero.why_it_matters)}</div>`
              : ""
          }
          <a href="${escapeHtml(hero.url)}" target="_blank" rel="noopener noreferrer" class="card-action-btn">
            Read Full Briefing &rarr;
          </a>
        </article>
      `;
    } else {
      heroEl.innerHTML = "";
    }

    const metrics = curated?.metric_cards || [];
    bentoEl.innerHTML = metrics
      .map(
        (m) => `
        <article class="portal-card">
          <div>
            <div class="item-meta">
              <span class="source-tag">${escapeHtml(m.source_name)}</span>
              <span class="place-badge">&#128205; ${escapeHtml(m.region_tag)}</span>
            </div>
            <div class="bento-stat-val" style="margin-top:10px;">${escapeHtml(m.stat_value)}</div>
            <div class="bento-stat-label">${escapeHtml(m.stat_label)}</div>
            <h3 style="margin-top:4px;">${escapeHtml(m.headline)}</h3>
            <p>${escapeHtml(m.one_line_hook)}</p>
          </div>
          <div class="card-footer-row">
            <a href="${escapeHtml(m.url)}" target="_blank" rel="noopener noreferrer" class="follow-link">
              Verify Source &rarr;
            </a>
          </div>
        </article>
      `
      )
      .join("");

    const shownUrls = new Set([
      ...(hero?.url ? [hero.url] : []),
      ...metrics.map((m) => m.url),
    ]);
    const compactRows = (newsFeed || []).filter((n) => !shownUrls.has(n.url));
    const fallbackCompact = compactRows.length ? compactRows : curated?.compact_items || [];

    compactEl.innerHTML = fallbackCompact
      .map(
        (c) => `
        <div class="compact-row">
          <div class="compact-row-body">
            <div class="item-meta">
              <span class="source-tag">${escapeHtml(c.source_name)}</span>
              <span class="place-badge">&#128205; ${escapeHtml(c.region_tag)}</span>
            </div>
            <h4>${escapeHtml(c.headline)}</h4>
            <p>${escapeHtml(c.summary || c.one_line_hook || "")}</p>
          </div>
          <a href="${escapeHtml(c.url)}" target="_blank" rel="noopener noreferrer" class="follow-link">
            Read Story &rarr;
          </a>
        </div>
      `
      )
      .join("");
  }

  function renderArchivePanel() {
    const editions = state.portalData?.archive || [];
    const select = document.getElementById("archive-select");
    const content = document.getElementById("archive-content");
    document.getElementById("count-tab-archive").textContent = String(editions.length);

    if (!editions.length) {
      select.innerHTML = `<option value="">No archived editions yet</option>`;
      content.innerHTML = `<div class="portal-card"><p>Past issues appear automatically after your daily GitHub Actions cron exports them.</p></div>`;
      return;
    }

    select.innerHTML = editions
      .map(
        (ed, idx) =>
          `<option value="${idx}">${escapeHtml(ed.edition_date)} — ${escapeHtml(ed.issue_title || "Daily Radar")}</option>`
      )
      .join("");

    const showEdition = (idx) => {
      const ed = editions[idx];
      if (!ed) return;
      content.innerHTML = `
        <div id="arch-hero"></div>
        <div id="arch-bento" class="bento-grid"></div>
        <div id="arch-compact" class="compact-list"></div>
      `;
      renderNewsSection(
        ed.curated || {},
        ed.curated?.compact_items || [],
        document.getElementById("arch-hero"),
        document.getElementById("arch-bento"),
        document.getElementById("arch-compact")
      );
    };

    select.onchange = () => showEdition(Number(select.value || 0));
    showEdition(0);
  }

  function renderPerksPanel() {
    const sponsorEl = document.getElementById("perks-sponsor-container");
    const dealsGrid = document.getElementById("perks-deals-grid");
    const sponsor = state.portalData?.sponsor;
    const deals = state.portalData?.partner_deals || [];

    if (sponsor) {
      sponsorEl.innerHTML = `
        <article class="hero-signal-card">
          <div class="item-meta">
            <span class="featured-badge">${escapeHtml(sponsor.badge || "Sponsored")}</span>
            <span class="source-tag">${escapeHtml(sponsor.name)}</span>
          </div>
          <h2 style="margin:10px 0 6px;">${escapeHtml(sponsor.tagline || sponsor.name)}</h2>
          <p style="margin:0 0 14px;color:var(--text-muted);">${escapeHtml(sponsor.description || "")}</p>
          <a href="${escapeHtml(sponsor.cta_url)}" target="_blank" rel="noopener noreferrer" class="card-action-btn">
            ${escapeHtml(sponsor.cta_text || "Learn More")} &rarr;
          </a>
        </article>
      `;
    } else {
      sponsorEl.innerHTML = "";
    }

    dealsGrid.innerHTML = deals
      .map(
        (d) => `
        <article class="portal-card">
          <div>
            <div class="item-meta">
              <span class="featured-badge">${escapeHtml(d.badge || "Partner Link")}</span>
              ${d.perk_value ? `<span class="badge">${escapeHtml(d.perk_value)}</span>` : ""}
            </div>
            <h3>${escapeHtml(d.name)}</h3>
            <p style="color:var(--emerald-bright);font-weight:600;margin-bottom:6px;">${escapeHtml(d.tagline)}</p>
            <p>${escapeHtml(d.description)}</p>
          </div>
          <div class="card-footer-row">
            <a href="${escapeHtml(d.cta_url)}" target="_blank" rel="noopener noreferrer" class="card-action-btn">
              ${escapeHtml(d.cta_text || "Claim Offer")} &rarr;
            </a>
          </div>
        </article>
      `
      )
      .join("");
  }

  function populateCityDropdown() {
    const select = document.getElementById("city-filter");
    const cities = state.portalData?.cities || [];
    const options = [`<option value="all">All Cities / Hubs</option>`];
    cities.forEach((c) => {
      options.push(`<option value="${escapeHtml(c.city)}">${escapeHtml(c.city)} (${c.count})</option>`);
    });
    select.innerHTML = options.join("");
    select.value = state.hackFilters.city;
  }

  function renderUnlockedPortal(data) {
    state.portalData = data;
    guestView.classList.add("hidden");
    portalView.classList.remove("hidden");
    headerUnlockCta.classList.add("hidden");
    headerChip.classList.remove("hidden");
    headerEmail.textContent = data.subscriber?.email || "Verified Subscriber";

    document.getElementById("portal-issue-title").textContent =
      data.issue_title || "India Hackathons & Daily Briefing";
    const hacksCount = (data.hackathons || []).length;
    const newsCount = (data.news_feed || []).length;
    document.getElementById("portal-meta-line").textContent =
      `${data.edition_date || "Today"} · ${hacksCount} active hackathons tracked · ${newsCount} verified news signals`;
    document.getElementById("count-tab-hacks").textContent = String(hacksCount);
    document.getElementById("count-tab-news").textContent = String(newsCount);

    populateCityDropdown();
    renderHackathonsGrid();
    renderNewsSection(
      data.curated || {},
      data.news_feed || [],
      document.getElementById("news-hero-container"),
      document.getElementById("news-bento-container"),
      document.getElementById("news-compact-container")
    );
    renderArchivePanel();
    renderPerksPanel();
  }

  async function tryUnlockPortal() {
    const data = await apiFetch("/api/portal");
    renderUnlockedPortal(data);
  }

  async function initializePortal() {
    try {
      const teaser = await apiFetch("/api/teaser");
      renderTeaser(teaser);
    } catch {
      // Static local view or unconfigured endpoint — keep default placeholder KPIs
    }

    try {
      const session = await apiFetch("/api/session");
      if (session?.authenticated) {
        await tryUnlockPortal();
      }
    } catch {
      // Remain on subscriber gate
    }
  }

  // Event Listeners: Auth Tabs & Forms
  tabRegister.addEventListener("click", () => setAuthMode("register"));
  tabLogin.addEventListener("click", () => setAuthMode("login"));
  backToEmailBtn.addEventListener("click", showEmailStep);

  async function submitAuthRequest() {
    const email = emailInput.value.trim().toLowerCase();
    if (!EMAIL_RE.test(email)) {
      setFeedback(feedbackEl, "error", "Please enter a valid email address.");
      emailInput.focus();
      return;
    }

    setBtnLoading(submitBtn, true);
    setFeedback(feedbackEl, "", "");
    try {
      const endpoint = state.mode === "register" ? "/api/register" : "/api/login";
      const payload =
        state.mode === "register"
          ? { email, name: nameInput.value.trim(), city: cityInput.value.trim() }
          : { email };
      const res = await apiFetch(endpoint, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.challengeToken = res.challengeToken || "";
      showOtpStep(email, res.message || "Verification code sent to your inbox.");
    } catch (err) {
      setFeedback(feedbackEl, "error", err.message || "Unable to start verification.");
    } finally {
      setBtnLoading(submitBtn, false);
    }
  }

  authRequestForm.addEventListener("submit", (e) => {
    e.preventDefault();
    submitAuthRequest();
  });

  resendOtpBtn.addEventListener("click", submitAuthRequest);

  otpVerifyForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const otp = otpInput.value.trim();
    if (!/^\d{6}$/.test(otp)) {
      setFeedback(feedbackEl, "error", "Enter the exact 6-digit code from your email.");
      otpInput.focus();
      return;
    }

    setBtnLoading(verifyOtpBtn, true);
    setFeedback(feedbackEl, "", "");
    try {
      const res = await apiFetch("/api/verify-otp", {
        method: "POST",
        body: JSON.stringify({
          email: state.pendingEmail,
          otp,
          challengeToken: state.challengeToken,
        }),
      });
      if (res.sessionToken) {
        state.sessionToken = res.sessionToken;
        localStorage.setItem(SESSION_STORAGE_KEY, res.sessionToken);
      }
      await tryUnlockPortal();
    } catch (err) {
      setFeedback(feedbackEl, "error", err.message || "Invalid or expired code.");
    } finally {
      setBtnLoading(verifyOtpBtn, false);
    }
  });

  logoutBtn.addEventListener("click", async () => {
    try {
      await apiFetch("/api/logout", { method: "POST" });
    } catch {
      // Ignore network errors during logout
    }
    state.sessionToken = "";
    localStorage.removeItem(SESSION_STORAGE_KEY);
    portalView.classList.add("hidden");
    guestView.classList.remove("hidden");
    headerChip.classList.add("hidden");
    headerUnlockCta.classList.remove("hidden");
    showEmailStep();
  });

  // Portal Navigation Tabs & Filters
  document.querySelectorAll(".portal-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.getAttribute("data-panel");
      document.querySelectorAll(".portal-tab").forEach((t) => t.classList.remove("is-active"));
      btn.classList.add("is-active");
      document.querySelectorAll(".portal-panel").forEach((p) => p.classList.add("hidden"));
      document.getElementById(`panel-${target}`).classList.remove("hidden");
    });
  });

  document.querySelectorAll("[data-scope]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-scope]").forEach((b) => b.classList.remove("is-active"));
      btn.classList.add("is-active");
      state.hackFilters.scope = btn.getAttribute("data-scope") || "india";
      renderHackathonsGrid();
    });
  });

  document.querySelectorAll("[data-status]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-status]").forEach((b) => b.classList.remove("is-active"));
      btn.classList.add("is-active");
      state.hackFilters.status = btn.getAttribute("data-status") || "all";
      renderHackathonsGrid();
    });
  });

  document.getElementById("city-filter").addEventListener("change", (e) => {
    state.hackFilters.city = e.target.value;
    renderHackathonsGrid();
  });

  document.getElementById("source-filter").addEventListener("change", (e) => {
    state.hackFilters.source = e.target.value;
    renderHackathonsGrid();
  });

  document.getElementById("search-hackathons").addEventListener("input", (e) => {
    state.hackFilters.search = e.target.value;
    renderHackathonsGrid();
  });

  document.getElementById("refresh-portal-btn").addEventListener("click", () => {
    tryUnlockPortal().catch(() => {});
  });

  // Monetization Modal
  function openSponsorModal() {
    sponsorModal.classList.remove("hidden");
    setFeedback(spFeedback, "", "");
  }

  function closeSponsorModal() {
    sponsorModal.classList.add("hidden");
  }

  [openSponsorBtn, bannerSponsorBtn, portalSponsorBtn].forEach((btn) => {
    if (btn) btn.addEventListener("click", openSponsorModal);
  });
  closeSponsorBtn.addEventListener("click", closeSponsorModal);
  sponsorModal.addEventListener("click", (e) => {
    if (e.target === sponsorModal) closeSponsorModal();
  });

  sponsorForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const submitSp = document.getElementById("sp-submit-btn");
    setBtnLoading(submitSp, true);
    setFeedback(spFeedback, "", "");
    try {
      const res = await apiFetch("/api/sponsor-inquiry", {
        method: "POST",
        body: JSON.stringify({
          name: document.getElementById("sp-name").value.trim(),
          email: document.getElementById("sp-email").value.trim(),
          organization: document.getElementById("sp-org").value.trim(),
          packageType: document.getElementById("sp-package").value,
          targetUrl: document.getElementById("sp-url").value.trim(),
          message: document.getElementById("sp-message").value.trim(),
        }),
      });
      sponsorForm.reset();
      setFeedback(spFeedback, "success", res.message || "Inquiry sent!");
    } catch (err) {
      setFeedback(spFeedback, "error", err.message || "Could not submit inquiry.");
    } finally {
      setBtnLoading(submitSp, false);
    }
  });

  initializePortal();
})();
