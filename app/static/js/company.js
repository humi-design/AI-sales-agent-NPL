(function () {
  "use strict";

  const root = document.getElementById("companyDetail");
  if (!root) { return; }
  const companyId = root.dataset.companyId;

  const researchBtn = document.getElementById("researchBtn");
  if (researchBtn) {
    researchBtn.addEventListener("click", async function () {
      NIRMAL.setBusy(researchBtn, true, "Researching…");
      try {
        const data = await NIRMAL.api("/api/companies/" + companyId + "/research");
        NIRMAL.toast(data.message + " Reloading profile…", "ok");
        setTimeout(function () { window.location.reload(); }, 900);
      } catch (err) {
        NIRMAL.toast(err.message, "error");
        NIRMAL.setBusy(researchBtn, false);
      }
    });
  }

  const statusSelect = document.getElementById("leadStatusSelect");
  if (statusSelect) {
    statusSelect.addEventListener("change", async function () {
      const previous = statusSelect.dataset.current;
      statusSelect.disabled = true;
      try {
        const data = await NIRMAL.api("/api/companies/" + companyId + "/status", {
          body: { status: statusSelect.value }
        });
        statusSelect.dataset.current = data.status;
        const pill = document.getElementById("leadStatusPill");
        if (pill) { pill.textContent = data.status_label; }
        NIRMAL.toast(data.message, "ok");
      } catch (err) {
        statusSelect.value = previous;
        NIRMAL.toast(err.message, "error");
      } finally {
        statusSelect.disabled = false;
      }
    });
  }

  const notesForm = document.getElementById("notesForm");
  if (notesForm) {
    notesForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      const btn = notesForm.querySelector('[type="submit"]');
      NIRMAL.setBusy(btn, true, "Saving…");
      try {
        const payload = {};
        new FormData(notesForm).forEach(function (value, key) { payload[key] = value; });
        const data = await NIRMAL.api("/api/companies/" + companyId + "/notes", { body: payload });
        NIRMAL.toast(data.message, "ok");
      } catch (err) {
        NIRMAL.toast(err.message, "error");
      } finally {
        NIRMAL.setBusy(btn, false);
      }
    });
  }

  const followupForm = document.getElementById("followupForm");
  if (followupForm) {
    followupForm.addEventListener("submit", async function (event) {
      event.preventDefault();
      const btn = followupForm.querySelector('[type="submit"]');
      NIRMAL.setBusy(btn, true, "Scheduling…");
      try {
        const payload = {};
        new FormData(followupForm).forEach(function (value, key) { payload[key] = value; });
        const data = await NIRMAL.api("/api/companies/" + companyId + "/followup", { body: payload });
        NIRMAL.toast(data.message, "ok");
        setTimeout(function () { window.location.reload(); }, 700);
      } catch (err) {
        NIRMAL.toast(err.message, "error");
        NIRMAL.setBusy(btn, false);
      }
    });
  }

  root.querySelectorAll("[data-followup-done]").forEach(function (btn) {
    btn.addEventListener("click", async function () {
      NIRMAL.setBusy(btn, true, "…");
      try {
        await NIRMAL.api("/api/followups/" + btn.dataset.followupDone + "/done");
        NIRMAL.toast("Follow-up marked done.", "ok");
        setTimeout(function () { window.location.reload(); }, 500);
      } catch (err) {
        NIRMAL.toast(err.message, "error");
        NIRMAL.setBusy(btn, false);
      }
    });
  });

  root.querySelectorAll("[data-discovery-status]").forEach(function (btn) {
    btn.addEventListener("click", async function () {
      NIRMAL.setBusy(btn, true, "…");
      try {
        const data = await NIRMAL.api("/api/companies/" + companyId + "/discovery-status", {
          body: { status: btn.dataset.discoveryStatus }
        });
        NIRMAL.toast(data.message, "ok");
        setTimeout(function () { window.location.reload(); }, 500);
      } catch (err) {
        NIRMAL.toast(err.message, "error");
        NIRMAL.setBusy(btn, false);
      }
    });
  });

  root.querySelectorAll("[data-copy]").forEach(function (btn) {
    btn.addEventListener("click", async function () {
      try {
        await navigator.clipboard.writeText(btn.dataset.copy);
        NIRMAL.toast("Copied to clipboard.", "ok");
      } catch (err) {
        NIRMAL.toast("Could not copy. Select the text manually.", "error");
      }
    });
  });
})();
