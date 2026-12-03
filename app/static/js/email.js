(function () {
  "use strict";

  const editor = document.getElementById("emailEditor");
  if (!editor) { return; }
  const companyId = editor.dataset.companyId;
  const draftId = editor.dataset.draftId;
  const isNew = editor.dataset.isNew === "1";
  const subject = document.getElementById("subjectInput");
  const body = document.getElementById("bodyInput");
  const toEmail = document.getElementById("toEmailInput");
  const aiFlag = document.getElementById("aiGeneratedInput");
  const tone = document.getElementById("toneSelect");
  const bodyCount = document.getElementById("bodyCount");
  const form = document.getElementById("emailForm");
  let dirty = false;
  let submitting = false;

  function updateCount() {
    if (bodyCount && body) { bodyCount.textContent = body.value.length + " characters"; }
  }
  if (body) {
    body.addEventListener("input", function () { dirty = true; updateCount(); });
    updateCount();
  }
  [subject, toEmail].forEach(function (el) {
    if (el) { el.addEventListener("input", function () { dirty = true; }); }
  });
  if (form) {
    form.addEventListener("submit", function () { submitting = true; });
  }
  window.addEventListener("beforeunload", function (event) {
    if (dirty && !submitting) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  function applyResult(data) {
    if (subject) { subject.value = data.subject || ""; }
    if (body) { body.value = data.body || ""; }
    if (aiFlag) { aiFlag.value = "1"; }
    const badge = document.getElementById("aiBadge");
    if (badge) { badge.textContent = "Groq generated"; badge.className = "pill blue"; }
    dirty = true;
    updateCount();
  }

  const generateBtn = document.getElementById("generateEmailBtn");
  if (generateBtn) {
    generateBtn.addEventListener("click", async function () {
      NIRMAL.setBusy(generateBtn, true, "Generating…");
      try {
        const url = isNew ? "/api/emails/generate" : "/emails/" + draftId + "/generate";
        const data = await NIRMAL.api(url, {
          body: { company_id: companyId, tone: tone ? tone.value : "standard", to_email: toEmail ? toEmail.value : "" }
        });
        applyResult(data);
        NIRMAL.toast(data.message || "Email generated with Groq. Review and edit before sending.", "ok");
      } catch (err) {
        NIRMAL.toast(err.message, "error");
      } finally {
        NIRMAL.setBusy(generateBtn, false);
      }
    });
  }

  document.querySelectorAll("[data-rewrite]").forEach(function (btn) {
    btn.addEventListener("click", async function () {
      if (isNew) {
        NIRMAL.toast("Save the draft first, then use the rewrite buttons.", "error");
        return;
      }
      NIRMAL.setBusy(btn, true, "…");
      try {
        const data = await NIRMAL.api("/emails/" + draftId + "/rewrite", {
          body: { action: btn.dataset.rewrite }
        });
        applyResult(data);
        NIRMAL.toast(data.message, "ok");
      } catch (err) {
        NIRMAL.toast(err.message, "error");
      } finally {
        NIRMAL.setBusy(btn, false);
      }
    });
  });

  const sendModalEl = document.getElementById("sendModal");
  if (sendModalEl) {
    const reviewed = document.getElementById("reviewedCheckbox");
    const confirmBtn = document.getElementById("confirmSendBtn");
    const previewTo = document.getElementById("sendPreviewTo");
    const previewSubject = document.getElementById("sendPreviewSubject");
    const previewBody = document.getElementById("sendPreviewBody");

    sendModalEl.addEventListener("show.bs.modal", function () {
      if (previewTo) { previewTo.textContent = toEmail ? toEmail.value : ""; }
      if (previewSubject) { previewSubject.textContent = subject ? subject.value : ""; }
      if (previewBody) { previewBody.textContent = body ? body.value : ""; }
      const hiddenTo = document.getElementById("sendToInput");
      const hiddenSubject = document.getElementById("sendSubjectInput");
      const hiddenBody = document.getElementById("sendBodyInput");
      if (hiddenTo && toEmail) { hiddenTo.value = toEmail.value; }
      if (hiddenSubject && subject) { hiddenSubject.value = subject.value; }
      if (hiddenBody && body) { hiddenBody.value = body.value; }
      if (reviewed) { reviewed.checked = false; }
      if (confirmBtn) { confirmBtn.disabled = true; }
    });
    if (reviewed && confirmBtn) {
      reviewed.addEventListener("change", function () {
        const hasRecipient = toEmail && /^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/.test(toEmail.value.trim());
        confirmBtn.disabled = !(reviewed.checked && hasRecipient);
      });
    }
  }

  const mailboxForm = document.getElementById("mailboxForm");
  if (mailboxForm) {
    mailboxForm.addEventListener("submit", function () {
      NIRMAL.toast("Saving draft to the connected mailbox…", "ok");
    });
  }
})();
