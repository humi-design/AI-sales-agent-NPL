(function () {
  "use strict";

  document.querySelectorAll(".lead-status-select").forEach(function (select) {
    select.addEventListener("change", async function () {
      const leadId = select.dataset.leadId;
      const previous = select.dataset.current;
      select.disabled = true;
      try {
        const data = await NIRMAL.api("/api/leads/" + leadId + "/status", {
          body: { status: select.value }
        });
        select.dataset.current = data.status;
        NIRMAL.toast(data.message + " Reloading board…", "ok");
        setTimeout(function () { window.location.reload(); }, 650);
      } catch (err) {
        select.value = previous;
        NIRMAL.toast(err.message, "error");
      } finally {
        select.disabled = false;
      }
    });
  });
})();
