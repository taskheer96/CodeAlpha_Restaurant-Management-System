/* BistroOps shared frontend utilities (zero external dependencies) */
(function () {
  "use strict";

  function getCsrfToken() {
    const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function extractErrorMessage(data) {
    if (!data) return "Request failed. Please try again.";
    if (typeof data === "string") return data;
    if (data.detail) return Array.isArray(data.detail) ? data.detail.join(" ") : String(data.detail);
    const parts = [];
    for (const [key, val] of Object.entries(data)) {
      const text = Array.isArray(val)
        ? val.join(" ")
        : typeof val === "object"
        ? JSON.stringify(val)
        : String(val);
      parts.push(`${key.replace(/_/g, " ")}: ${text}`);
    }
    return parts.join(" · ") || "Validation error.";
  }

  async function apiFetch(url, options = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
    const method = (options.method || "GET").toUpperCase();
    if (method !== "GET" && method !== "HEAD" && method !== "OPTIONS") {
      headers["X-CSRFToken"] = getCsrfToken();
    }
    const res = await fetch(url, Object.assign({}, options, { headers, credentials: "same-origin" }));
    let body = null;
    const ct = res.headers.get("content-type") || "";
    if (ct.includes("application/json")) {
      body = await res.json();
    }
    if (!res.ok) {
      const err = new Error(extractErrorMessage(body));
      err.status = res.status;
      err.body = body;
      throw err;
    }
    return body;
  }

  function showToast(message, kind = "info", duration = 4500) {
    let wrap = document.getElementById("toast-container");
    if (!wrap) {
      wrap = document.createElement("div");
      wrap.id = "toast-container";
      wrap.className = "toast-container";
      document.body.appendChild(wrap);
    }
    const toast = document.createElement("div");
    toast.className = `toast ${kind}`;
    toast.setAttribute("role", kind === "error" ? "alert" : "status");
    toast.textContent = message;
    wrap.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = "0";
      toast.style.transition = "opacity 0.2s ease";
      setTimeout(() => toast.remove(), 220);
    }, duration);
  }

  function openModal(id) {
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.add("open");
    el.setAttribute("aria-hidden", "false");
    const firstInput = el.querySelector("input, select, textarea, button:not(.modal-close)");
    if (firstInput) setTimeout(() => firstInput.focus(), 40);
  }

  function closeModal(id) {
    const el = typeof id === "string" ? document.getElementById(id) : id;
    if (!el) return;
    el.classList.remove("open");
    el.setAttribute("aria-hidden", "true");
  }

  function initSidebar() {
    const stored = localStorage.getItem("bistroops.sidebar.collapsed");
    if (stored === "1" && window.innerWidth > 960) {
      document.body.classList.add("sidebar-collapsed");
    }

    const collapseBtn = document.getElementById("sidebar-collapse-btn");
    if (collapseBtn) {
      collapseBtn.addEventListener("click", () => {
        const collapsed = document.body.classList.toggle("sidebar-collapsed");
        localStorage.setItem("bistroops.sidebar.collapsed", collapsed ? "1" : "0");
      });
    }

    const mobileBtn = document.getElementById("mobile-menu-btn");
    const backdrop = document.getElementById("sidebar-backdrop");
    if (mobileBtn) {
      mobileBtn.addEventListener("click", () => {
        document.body.classList.toggle("mobile-nav-open");
      });
    }
    if (backdrop) {
      backdrop.addEventListener("click", () => {
        document.body.classList.remove("mobile-nav-open");
      });
    }
  }

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      document.querySelectorAll(".modal-overlay.open").forEach((m) => closeModal(m));
      document.body.classList.remove("mobile-nav-open");
    }
  });

  document.addEventListener("click", (e) => {
    if (e.target.classList && e.target.classList.contains("modal-overlay")) {
      closeModal(e.target);
    }
  });

  document.addEventListener("DOMContentLoaded", initSidebar);

  window.BistroOps = {
    getCsrfToken,
    escapeHtml,
    apiFetch,
    showToast,
    openModal,
    closeModal,
  };
  // Backwards-friendly global aliases
  window.apiFetch = apiFetch;
  window.showToast = showToast;
})();
