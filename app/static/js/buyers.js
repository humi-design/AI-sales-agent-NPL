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
      rejected: ["outline", "Rejected"],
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

  function renderJob(job) {
    progress.classList.remove("d-none");
    const running = job.status === "queued" || job.status === "running";
    statusText.innerHTML = running
      ? '<span class="spinner"></span> ' + (job.status === "queued" ? "Queued…" : "Searching public sources, reading company websites and scoring relevance…")
      : (job.status === "completed" ? "Search completed" : "Search failed");
    counters.innerHTML =
      (job.max_companies ? '<span class="pill outline">Target ' + job.max_companies + " companies</span>" : "") +
      '<span class="pill outline">' + job.results_found + " raw results</span>" +
      '<span class="pill outline">' + job.companies_found + " companies researched</span>" +
      '<span class="pill green">' + job.new_companies + " new qualified</span>" +
      (job.duration ? '<span class="pill outline">' + job.duration + "s</span>" : "") +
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

    const results = (job.results || []).filter(function (r) { return r.outcome !== "rejected"; });
    if (job.status === "completed" && results.length === 0) {
      resultsList.innerHTML = '<div class="empty dashed">' +
        '<div class="empty-icon">?</div><h3>No usable company results</h3>' +
        "<p>The search provider returned no accessible company pages for this request. Nothing has been added to the database. Try a broader query, another country, or a different search provider.</p>" +
        "</div>";
    } else {
      resultsList.innerHTML = results.map(renderResult).join("");
    }

    if (running) {
      timer = setTimeout(function () { poll(); }, 2200);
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
