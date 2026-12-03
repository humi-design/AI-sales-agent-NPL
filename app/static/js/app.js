(function () {
  "use strict";

  const csrfMeta = document.querySelector('meta[name="csrf-token"]');
  const csrfToken = csrfMeta ? csrfMeta.content : "";

  function toast(message, type) {
    const stack = document.getElementById("toastStack");
    if (!stack) { return; }
    const el = document.createElement("div");
    el.className = "toast-msg " + (type === "error" ? "error" : type === "ok" ? "ok" : "");
    el.textContent = message;
    stack.appendChild(el);
    setTimeout(function () { el.remove(); }, 6000);
  }

  async function api(url, options) {
    const opts = Object.assign({ method: "POST", headers: {} }, options || {});
    opts.headers = Object.assign({ "X-CSRFToken": csrfToken, "Accept": "application/json" }, opts.headers || {});
    if (opts.body && typeof opts.body !== "string" && !(opts.body instanceof FormData)) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    let response;
    try {
      response = await fetch(url, opts);
    } catch (err) {
      throw new Error("Network error. Check the server and try again.");
    }
    let data = {};
    try { data = await response.json(); } catch (err) { data = {}; }
    if (!response.ok || data.ok === false) {
      throw new Error(data.error || data.message || ("Request failed (" + response.status + ")"));
    }
    return data;
  }

  function setBusy(button, busy, label) {
    if (!button) { return; }
    if (busy) {
      button.dataset.original = button.innerHTML;
      button.disabled = true;
      button.innerHTML = '<span class="spinner me-2" style="width:12px;height:12px;display:inline-block;vertical-align:-1px"></span>' + (label || "Working…");
    } else {
      button.disabled = false;
      if (button.dataset.original) { button.innerHTML = button.dataset.original; }
    }
  }

  let confirmResolver = null;
  function confirmDialog(opts) {
    const modalEl = document.getElementById("confirmModal");
    if (!modalEl || typeof bootstrap === "undefined") {
      return Promise.resolve(window.confirm((opts && opts.body) || "Are you sure?"));
    }
    const titleEl = document.getElementById("confirmTitle");
    const bodyEl = document.getElementById("confirmBody");
    const okBtn = document.getElementById("confirmOk");
    titleEl.textContent = (opts && opts.title) || "Please confirm";
    bodyEl.textContent = (opts && opts.body) || "Are you sure?";
    okBtn.textContent = (opts && opts.confirmLabel) || "Confirm";
    okBtn.className = "btn " + (opts && opts.danger ? "btn-danger-soft" : "btn-navy");
    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    return new Promise(function (resolve) {
      confirmResolver = resolve;
      modal.show();
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    const okBtn = document.getElementById("confirmOk");
    if (okBtn) {
      okBtn.addEventListener("click", function () {
        if (confirmResolver) { confirmResolver(true); confirmResolver = null; }
        bootstrap.Modal.getOrCreateInstance(document.getElementById("confirmModal")).hide();
      });
    }
    const modalEl = document.getElementById("confirmModal");
    if (modalEl) {
      modalEl.addEventListener("hidden.bs.modal", function () {
        if (confirmResolver) { confirmResolver(false); confirmResolver = null; }
      });
    }

    const toggle = document.getElementById("sidebarToggle");
    const sidebar = document.getElementById("sidebar");
    const backdrop = document.getElementById("sidebarBackdrop");
    if (toggle && sidebar) {
      toggle.addEventListener("click", function () {
        sidebar.classList.toggle("open");
        if (backdrop) { backdrop.classList.toggle("show"); }
      });
      if (backdrop) {
        backdrop.addEventListener("click", function () {
          sidebar.classList.remove("open");
          backdrop.classList.remove("show");
        });
      }
    }

    document.querySelectorAll("form[data-confirm]").forEach(function (form) {
      form.addEventListener("submit", async function (event) {
        if (form.dataset.confirmed === "1") { return; }
        event.preventDefault();
        const proceed = await confirmDialog({
          title: form.dataset.confirmTitle || "Please confirm",
          body: form.dataset.confirm,
          confirmLabel: form.dataset.confirmLabel || "Confirm",
          danger: form.dataset.confirmDanger === "1"
        });
        if (proceed) {
          form.dataset.confirmed = "1";
          form.submit();
        }
      });
    });
  });

  document.addEventListener("change", function (event) {
    if (event.target.matches("[data-auto-submit]") && event.target.form) {
      event.target.form.submit();
    }
  });

  document.addEventListener("click", function (event) {
    const trigger = event.target.closest("[data-click-target]");
    if (!trigger) { return; }
    const target = document.getElementById(trigger.dataset.clickTarget);
    if (target) { target.click(); }
  });

  window.NIRMAL = { api: api, toast: toast, setBusy: setBusy, confirm: confirmDialog, csrf: csrfToken };
})();
