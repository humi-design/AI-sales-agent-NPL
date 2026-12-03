(function () {
  "use strict";

  function renderTestResult(kind, data, targetId) {
    const box = document.getElementById(targetId || ("testResult-" + kind));
    if (!box) { return; }
    box.classList.remove("d-none", "alert-success", "alert-danger", "alert-warning");
    const ok = data.ok === true;
    box.classList.add(ok ? "alert-success" : "alert-warning");
    const lines = [data.message || (ok ? "Connected." : "Connection failed.")];
    if (kind === "email") {
      lines.push("IMAP: " + ((data.imap && data.imap.message) || "unknown"));
      lines.push("SMTP: " + ((data.smtp && data.smtp.message) || "unknown"));
    }
    box.textContent = lines.join("\n");
    box.style.whiteSpace = "pre-line";
  }

  document.querySelectorAll("[data-test]").forEach(function (btn) {
    btn.addEventListener("click", async function () {
      const kind = btn.dataset.test;
      const targetId = btn.dataset.resultTarget || ("testResult-" + kind);
      NIRMAL.setBusy(btn, true, "Testing…");
      try {
        const data = await NIRMAL.api("/api/test/" + kind, { method: "POST" });
        renderTestResult(kind, data, targetId);
        NIRMAL.toast(data.message || "Connection test finished.", "ok");
      } catch (err) {
        const box = document.getElementById(targetId);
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
})();
