(function () {
  "use strict";

  const panel = document.getElementById("searchPanel");
  if (!panel) { return; }
  const form = document.getElementById("searchForm");
  const input = document.getElementById("searchQuery");
  const button = document.getElementById("searchButton");
  const filterButton = document.getElementById("filterSearchButton");
  const clearFiltersButton = document.getElementById("clearFiltersButton");
  const filterCountry = document.getElementById("filterCountry");
  const filterCategory = document.getElementById("filterCategory");
  const filterProduct = document.getElementById("filterProduct");
  const filterKeywords = document.getElementById("filterKeywords");
  const filterCount = document.getElementById("filterCount");
  const progress = document.getElementById("jobPanel");
  const resultsList = document.getElementById("resultsList");
  const statusText = document.getElementById("jobStatusText");
  const counters = document.getElementById("jobCounters");
  const interpreted = document.getElementById("jobInterpreted");
  const jobError = document.getElementById("jobError");
  const jobStages = document.getElementById("jobStages");
  const jobCurrent = document.getElementById("jobCurrent");
  const jobActivity = document.getElementById("jobActivity");
  const cancelButton = document.getElementById("cancelSearchButton");
  let jobId = panel.dataset.jobId ? Number(panel.dataset.jobId) : null;
  let timer = null;

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  function scoreClass(score) {
    if (score >= 75) { return "score-high"; }
    if (score >= 55) { return "score-medium"; }
    if (score >= 35) { return "score-low"; }
    return "score-none";
  }

  function outcomeBadge(result) {
    const map = {
      saved: ["green", "Saved as lead"],
      duplicate: ["outline", "Already in database"],
      low_relevance: ["amber", "Below auto-save threshold"],
      no_data: ["red", "Website unreadable"],
      unverified: ["amber", "Country unverified"],
      rejected: ["outline", "Rejected"],
      cancelled: ["outline", "Cancelled"],
      pending: ["outline", "Pending"]
    };
    const item = map[result.outcome] || ["outline", result.outcome || "Unknown"];
    return '<span class="pill ' + item[0] + '">' + esc(item[1]) + "</span>";
  }

  function renderResult(result) {
    const analysis = result.analysis || {};
    const company = result.company || {};
    const name = company.name || result.title || result.domain || "Unknown company";
    const country = analysis.country || company.country || "country unknown";
    const category = analysis.buyer_category || company.category || "category unclassified";
    const score = analysis.score || 0;
    const source = analysis.analysis_source === "groq" ? "Groq analysis" : "Heuristic pre-screen";
    const verification = analysis.verification_status || result.verification_status || company.verification_status || "unverified";
    const buyerStatus = analysis.buyer_status || result.buyer_status || company.buyer_status || "unverified";
    const reasons = (analysis.score_reasons || []).slice(0, 5);
    const missing = (analysis.missing_information || []).slice(0, 4);
    const actions = [];

    if (result.company_id) {
      actions.push('<a class="btn btn-xs btn-navy" href="/companies/' + result.company_id + '">Open company</a>');
      actions.push('<a class="btn btn-xs btn-outline-navy" href="/emails/new/' + result.company_id + '">Write email</a>');
    } else if (result.outcome !== "rejected") {
      actions.push('<button class="btn btn-xs btn-navy" data-save="' + result.id + '">Save company</button>');
      actions.push('<button class="btn btn-xs btn-outline-navy" data-reject="' + result.id + '">Reject</button>');
    }
    actions.push('<a class="btn btn-xs btn-quiet" href="' + esc(result.url) + '" target="_blank" rel="noopener noreferrer">Visit website ↗</a>');

    const detailRows = [];
    if (reasons.length) {
      detailRows.push('<div class="fact-label mt-2">Why this score</div><ul class="reason-list">' +
        reasons.map(function (r) { return "<li>" + esc(r) + "</li>"; }).join("") + "</ul>");
    }
    if (missing.length) {
      detailRows.push('<div class="fact-label mt-2">Missing information</div><ul class="reason-list">' +
        missing.map(function (r) { return "<li>" + esc(r) + "</li>"; }).join("") + "</ul>");
    }
    if (analysis.potential_purchasing_requirements) {
      detailRows.push('<div class="fact-label mt-2">Potential purchasing requirements</div><div class="small text-soft">' + esc(analysis.potential_purchasing_requirements) + "</div>");
    }
    if (analysis.product_compatibility) {
      detailRows.push('<div class="fact-label mt-2">Product compatibility</div><div class="small text-soft">' + esc(analysis.product_compatibility) + "</div>");
    }
    if (analysis.recommended_action) {
      detailRows.push('<div class="callout mt-2 py-2 px-3"><strong>Next step:</strong> ' + esc(analysis.recommended_action) + "</div>");
    }
    if (analysis.errors && analysis.errors.length) {
      detailRows.push('<div class="callout warn mt-2 py-2 px-3">' + esc(analysis.errors.join("; ")) + "</div>");
    }

    return '<div class="result-card" data-result-card="' + result.id + '">' +
      '<div class="result-head">' +
        '<div class="flex-grow-1">' +
          '<div class="result-name">' + esc(name) + "</div>" +
          '<div class="result-meta">' + esc(country) + " · " + esc(category) + " · " + esc(source) + "</div>" +
      '<div class="result-meta">Verification: ' + esc(verification) + " · Buyer: " + esc(buyerStatus) + "</div>" +
        "</div>" +
        '<span class="score-chip ' + scoreClass(score) + '">' + score + '<span class="max">/100</span></span>' +
      "</div>" +
      '<div class="result-summary">' + esc(analysis.summary || analysis.description || "No public description could be read.") + "</div>" +
      '<div class="mt-2 d-flex gap-2 flex-wrap align-items-center">' + outcomeBadge(result) +
        (company.qualification ? '<span class="pill blue">' + esc(company.qualification) + " fit</span>" : "") +
        (analysis.products_sold ? '<span class="pill">' + esc(analysis.products_sold.slice(0, 70)) + "</span>" : "") +
      "</div>" +
      detailRows.join("") +
      '<div class="result-actions">' + actions.join("") + "</div>" +
      "</div>";
  }

  function renderStages(job) {
    if (!jobStages) { return; }
    const stages = (job.progress && job.progress.stages) || [];
    jobStages.innerHTML = stages.map(function (stage) {
      const cls = stage.status === "completed" ? "done" :
        (stage.status === "failed" ? "failed" : (stage.status === "running" ? "active" : ""));
      return '<div class="search-stage ' + cls + '">' +
        '<span class="search-stage-dot"></span>' +
        '<span class="search-stage-label">' + esc(stage.label) +
        (stage.message ? '<span class="search-stage-message">' + esc(stage.message) + "</span>" : "") +
        "</span></div>";
    }).join("");
  }

  function renderActivity(job) {
    if (!jobActivity) { return; }
    const events = (job.events || []).slice(-120);
    if (!events.length) {
      jobActivity.innerHTML = '<div class="text-muted">No activity recorded yet.</div>';
      return;
    }
    jobActivity.innerHTML = events.map(function (event) {
      const level = event.level === "error" ? "error" : (event.level === "warning" ? "warning" : "");
      const when = event.created_at ? new Date(event.created_at).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", second: "2-digit"}) : "";
      return '<div class="activity-event ' + level + '"><span class="when">' + esc(when) + '</span><span class="message">' + esc(event.message) + "</span></div>";
    }).join("");
    jobActivity.scrollTop = jobActivity.scrollHeight;
  }

  function renderJob(job) {
    progress.classList.remove("d-none");
    const running = ["queued", "running", "cancelling"].indexOf(job.status) >= 0;
    const stageLabel = (job.progress && job.progress.stage_label) || "";
    statusText.innerHTML = running
      ? '<span class="spinner"></span> ' + esc(stageLabel || (job.status === "queued" ? "Queued…" : "Searching…"))
      : (job.status === "completed" ? "Search completed" : (job.status === "cancelled" ? "Search cancelled" : "Search failed"));

    renderStages(job);
    if (jobCurrent) {
      const bits = [];
      if (job.progress && job.progress.current_query) { bits.push("Searching: " + job.progress.current_query); }
      if (job.progress && job.progress.current_company) { bits.push("Company: " + job.progress.current_company); }
      if (!bits.length && job.progress && job.progress.stage_label) { bits.push(job.progress.stage_label); }
      const hasStageActivity = (job.progress && (job.progress.stages || []).some(function (stage) {
        return stage.status !== "pending";
      })) || false;
      jobCurrent.textContent = bits.join(" · ") || (
        (!hasStageActivity && job.status === "completed")
          ? "This search completed before live stage tracking was enabled. Results are shown below."
          : "Preparing search…"
      );
    }

    const countersData = job.counters || {};
    const counterItems = [
      ["Queries", countersData.queries_completed + " / " + countersData.queries_total],
      ["Raw results", countersData.total_results],
      ["Directories", countersData.directories_found],
      ["Data platforms", countersData.data_platforms_found],
      ["Company sites", countersData.company_sites_found],
      ["Researched", countersData.companies_researched],
      ["Verified locations", countersData.verified_companies],
      ["Qualified buyers", countersData.qualified_buyers],
      ["Duplicates", countersData.duplicates_removed]
    ];
    counters.innerHTML = counterItems.map(function (item) {
      return '<span class="pill outline">' + esc(item[0]) + ": " + esc(item[1] == null ? 0 : item[1]) + "</span>";
    }).join("") + (job.duration ? '<span class="pill outline">' + esc(job.duration) + "s</span>" : "") +
      '<span class="pill outline">' + esc(job.provider || "provider") + "</span>";

    const params = job.interpreted || {};
    const parts = [];
    if (params.countries && params.countries.length) { parts.push("Countries: " + params.countries.join(", ")); }
    if (params.buyer_categories && params.buyer_categories.length) { parts.push("Buyer types: " + params.buyer_categories.join(", ")); }
    if (params.product_keywords && params.product_keywords.length) { parts.push("Products: " + params.product_keywords.join(", ")); }
    if (params.notes) { parts.push(params.notes); }
    interpreted.innerHTML = parts.map(function (p) { return '<span class="pill">' + esc(p) + "</span>"; }).join(" ");
    interpreted.classList.toggle("d-none", parts.length === 0);

    if (job.error) {
      jobError.classList.remove("d-none");
      jobError.innerHTML = '<div class="alert alert-warning mb-0"><strong>Source notes:</strong> ' + esc(job.error).replace(/\n/g, "<br>") + "</div>";
    } else {
      jobError.classList.add("d-none");
    }
    renderActivity(job);

    if (cancelButton) {
      cancelButton.classList.toggle("d-none", !running || job.status === "cancelling");
      cancelButton.disabled = job.status === "cancelling";
      cancelButton.textContent = job.status === "cancelling" ? "Cancelling…" : "Cancel search";
    }

    const results = (job.results || []).filter(function (r) { return r.outcome !== "rejected"; });
    if (!running && results.length === 0) {
      resultsList.innerHTML = '<div class="empty dashed">' +
        '<div class="empty-icon">?</div><h3>No usable company results</h3>' +
        "<p>The search provider returned no accessible company pages for this request. Nothing has been added to the database. Try a broader query, another country, or a different search provider.</p>" +
        "</div>";
    } else {
      resultsList.innerHTML = results.map(renderResult).join("");
    }

    if (running) {
      timer = setTimeout(function () { poll(); }, 1800);
    }
  }

  async function poll() {
    if (!jobId) { return; }
    try {
      const data = await NIRMAL.api("/api/search-jobs/" + jobId, { method: "GET" });
      renderJob(data.job);
      if (data.job.status === "completed" || data.job.status === "failed") {
        const url = new URL(window.location.href);
        url.searchParams.set("job", jobId);
        window.history.replaceState({}, "", url.toString());
      }
    } catch (err) {
      NIRMAL.toast(err.message, "error");
      statusText.textContent = "Could not read search progress.";
    }
  }

  function startJob(id) {
    jobId = id;
    if (timer) { clearTimeout(timer); }
    progress.classList.remove("d-none");
    resultsList.innerHTML = "";
    poll();
  }

  function filterValues() {
    return {
      country: filterCountry ? filterCountry.value : "",
      buyer_category: filterCategory ? filterCategory.value : "",
      product_category: filterProduct ? filterProduct.value : "",
      keywords: filterKeywords ? filterKeywords.value.trim() : "",
      company_count: filterCount ? Number(filterCount.value || 10) : 10
    };
  }

  function clearFilters() {
    [filterCountry, filterCategory, filterProduct, filterKeywords].forEach(function (el) {
      if (el) { el.value = ""; }
    });
    if (filterCount) { filterCount.value = 10; }
  }

  async function runSearch() {
    const query = (input.value || "").trim();
    const filters = filterValues();
    const hasFilters = Boolean(filters.country || filters.buyer_category || filters.product_category || filters.keywords);
    if (query.length < 3 && !hasFilters) {
      NIRMAL.toast("Enter a search request or choose at least one filter.", "error");
      return;
    }
    const buttons = [button, filterButton].filter(Boolean);
    buttons.forEach(function (el) { NIRMAL.setBusy(el, true, "Starting…"); });
    try {
      const data = await NIRMAL.api("/api/buyers/search", {
        body: {
          query: query,
          country: filters.country,
          buyer_category: filters.buyer_category,
          product_category: filters.product_category,
          keywords: filters.keywords,
          company_count: filters.company_count
        }
      });
      NIRMAL.toast("Live search started. This can take a minute.", "ok");
      startJob(data.job_id);
    } catch (err) {
      NIRMAL.toast(err.message, "error");
      jobError.classList.remove("d-none");
      jobError.innerHTML = '<div class="alert alert-danger mb-0">' + esc(err.message) + "</div>";
    } finally {
      buttons.forEach(function (el) { NIRMAL.setBusy(el, false); });
    }
  }

  if (form) {
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      runSearch();
    });
  }
  if (filterButton) {
    filterButton.addEventListener("click", runSearch);
  }
  if (clearFiltersButton) {
    clearFiltersButton.addEventListener("click", clearFilters);
  }

  document.querySelectorAll(".example-chip").forEach(function (chip) {
    chip.addEventListener("click", function () {
      if (!input) { return; }
      clearFilters();
      input.value = chip.dataset.query || chip.textContent;
      input.focus();
    });
  });

  if (cancelButton) {
    cancelButton.addEventListener("click", async function () {
      if (!jobId) { return; }
      const proceed = await NIRMAL.confirm({
        title: "Cancel search?",
        body: "The search will stop after the current step. Already verified results remain available.",
        confirmLabel: "Cancel search",
        danger: true
      });
      if (!proceed) { return; }
      NIRMAL.setBusy(cancelButton, true, "Cancelling…");
      try {
        await NIRMAL.api("/api/search-jobs/" + jobId + "/cancel");
        NIRMAL.toast("Cancellation requested.", "ok");
        poll();
      } catch (err) {
        NIRMAL.toast(err.message, "error");
        NIRMAL.setBusy(cancelButton, false);
      }
    });
  }

  if (resultsList) {
    resultsList.addEventListener("click", async function (event) {
      const saveBtn = event.target.closest("[data-save]");
      const rejectBtn = event.target.closest("[data-reject]");
      if (saveBtn) {
        NIRMAL.setBusy(saveBtn, true, "Saving…");
        try {
          const data = await NIRMAL.api("/api/results/" + saveBtn.dataset.save + "/save");
          NIRMAL.toast(data.message, "ok");
          poll();
        } catch (err) {
          NIRMAL.toast(err.message, "error");
          NIRMAL.setBusy(saveBtn, false);
        }
      }
      if (rejectBtn) {
        NIRMAL.setBusy(rejectBtn, true, "Rejecting…");
        try {
          await NIRMAL.api("/api/results/" + rejectBtn.dataset.reject + "/reject");
          NIRMAL.toast("Result rejected.", "ok");
          poll();
        } catch (err) {
          NIRMAL.toast(err.message, "error");
          NIRMAL.setBusy(rejectBtn, false);
        }
      }
    });
  }

  if (jobId) { startJob(jobId); }
})();
