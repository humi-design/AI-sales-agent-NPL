(function () {
  "use strict";

  const presetsEl = document.getElementById("providerPresets");
  const providerSelect = document.getElementById("emailProvider");
  if (presetsEl && providerSelect) {
    let presets = {};
    try { presets = JSON.parse(presetsEl.textContent); } catch (err) { presets = {}; }
    providerSelect.addEventListener("change", function () {
      const preset = presets[providerSelect.value];
      if (!preset) { return; }
      const map = {
        imapHost: preset.imap_host, imapPort: preset.imap_port,
        smtpHost: preset.smtp_host, smtpPort: preset.smtp_port
      };
      Object.keys(map).forEach(function (id) {
        const el = document.getElementById(id);
        if (el && map[id]) { el.value = map[id]; }
      });
      const auth = document.getElementById("authMethod");
      if (auth && preset.auth_method) { auth.value = preset.auth_method; }
    });
  }

  function renderTestResult(kind, data) {
    const box = document.getElementById("testResult-" + kind);
    if (!box) { return; }
    box.classList.remove("d-none", "alert-success", "alert-danger", "alert-warning");
    const ok = data.ok === true;
    box.classList.add(ok ? "alert-success" : "alert-warning");
    const lines = [];
    if (kind === "email") {
      lines.push("IMAP: " + ((data.imap && data.imap.message) || "unknown"));
      lines.push("SMTP: " + ((data.smtp && data.smtp.message) || "unknown"));
    } else {
      lines.push(data.message || (ok ? "Connected." : "Connection failed."));
      if (data.model) { lines.push("Model: " + data.model); }
      if (data.provider) { lines.push("Provider: " + data.provider); }
      if (data.bot) { lines.push("Bot: @" + data.bot); }
      if (data.authorised_users && data.authorised_users.length) {
        lines.push("Authorised Telegram IDs: " + data.authorised_users.join(", "));
      }
    }
    box.textContent = lines.join("\n");
    box.style.whiteSpace = "pre-line";
  }

  document.querySelectorAll("[data-test]").forEach(function (btn) {
    btn.addEventListener("click", async function () {
      const kind = btn.dataset.test;
      NIRMAL.setBusy(btn, true, "Testing…");
      try {
        const data = await NIRMAL.api("/api/test/" + kind, { method: "POST" });
        renderTestResult(kind, data);
        NIRMAL.toast(data.message || "Connection test finished.", "ok");
      } catch (err) {
        const box = document.getElementById("testResult-" + kind);
        if (box) {
          box.classList.remove("d-none", "alert-success");
          box.classList.add("alert-warning");
          box.textContent = err.message;
        }
        NIRMAL.toast(err.message, "error");
      } finally {
        NIRMAL.setBusy(btn, false);
      }
    });
  });

  const loadModels = document.getElementById("loadModelsBtn");
  if (loadModels) {
    loadModels.addEventListener("click", async function () {
      NIRMAL.setBusy(loadModels, true, "Loading…");
      try {
        const data = await NIRMAL.api("/api/groq/models", { method: "GET" });
        const list = document.getElementById("groqModelList");
        if (list) {
          list.innerHTML = "";
          data.models.forEach(function (model) {
            const option = document.createElement("option");
            option.value = model;
            list.appendChild(option);
          });
        }
        NIRMAL.toast("Loaded " + data.models.length + " Groq models.", "ok");
      } catch (err) {
        NIRMAL.toast(err.message, "error");
      } finally {
        NIRMAL.setBusy(loadModels, false);
      }
    });
  }

  const togglePassword = document.getElementById("toggleEmailPassword");
  if (togglePassword) {
    togglePassword.addEventListener("click", function () {
      const input = document.getElementById("emailPassword");
      if (!input) { return; }
      input.type = input.type === "password" ? "text" : "password";
      togglePassword.textContent = input.type === "password" ? "Show" : "Hide";
    });
  }

  document.querySelectorAll("[data-copy]").forEach(function (btn) {
    btn.addEventListener("click", async function () {
      try {
        await navigator.clipboard.writeText(btn.dataset.copy);
        NIRMAL.toast("Copied to clipboard.", "ok");
      } catch (err) {
        NIRMAL.toast("Could not copy automatically.", "error");
      }
    });
  });
})();
