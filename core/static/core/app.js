// CourtCommand front-end helpers: theme, confirm dialogs, drag-and-drop on the court board, CSRF for fetch.
(function () {
  const root = document.documentElement;
  function applyTheme() {
    let t = null;
    try { t = localStorage.getItem("cc-theme"); } catch (e) {}
    const dark = t ? t === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
    root.classList.toggle("dark", dark);
  }
  applyTheme();
  window.ccToggleTheme = function () {
    const dark = !root.classList.contains("dark");
    root.classList.toggle("dark", dark);
    try { localStorage.setItem("cc-theme", dark ? "dark" : "light"); } catch (e) {}
  };

  window.ccCsrf = function () {
    const m = document.cookie.match(/csrftoken=([^;]+)/);
    return m ? m[1] : "";
  };

  // <form data-confirm="Title|Body|Button label|danger">: show a real dialog before submitting.
  document.addEventListener("submit", function (e) {
    const form = e.target;
    const spec = form.getAttribute("data-confirm");
    if (!spec || form.dataset.confirmed === "1") return;
    e.preventDefault();
    const [title, body, label, danger] = spec.split("|");
    const dlg = document.getElementById("cc-confirm");
    dlg.querySelector("[data-title]").textContent = title;
    dlg.querySelector("[data-body]").textContent = body || "";
    const ok = dlg.querySelector("[data-ok]");
    ok.textContent = label || "Confirm";
    ok.className = "btn " + (danger ? "btn-danger" : "btn-primary");
    ok.onclick = function () { dlg.close(); form.dataset.confirmed = "1"; form.requestSubmit ? form.requestSubmit(e.submitter) : form.submit(); };
    dlg.showModal();
  });

  document.addEventListener("click", function (e) {
    const btn = e.target.closest && e.target.closest("[data-confirm-button]");
    if (!btn) return;
    e.preventDefault();
    const [title, body, label, danger] = btn.getAttribute("data-confirm-button").split("|");
    const dlg = document.getElementById("cc-confirm");
    dlg.querySelector("[data-title]").textContent = title;
    dlg.querySelector("[data-body]").textContent = body || "";
    const ok = dlg.querySelector("[data-ok]");
    ok.textContent = label || "Confirm";
    ok.className = "btn " + (danger ? "btn-danger" : "btn-primary");
    ok.onclick = function () {
      dlg.close();
      const form = btn.form;
      if (btn.name) { const h = document.createElement("input"); h.type = "hidden"; h.name = btn.name; h.value = btn.value; form.appendChild(h); }
      form.submit();
    };
    dlg.showModal();
  });

  // Court board drag-and-drop (admin schedule tab).
  let dragId = null;
  document.addEventListener("dragstart", function (e) {
    const card = e.target.closest && e.target.closest("[data-match]");
    if (!card) return;
    dragId = card.dataset.match;
    e.dataTransfer.setData("text/plain", dragId);
  });
  document.addEventListener("dragover", function (e) {
    const cell = e.target.closest && e.target.closest("[data-cell]");
    if (cell && dragId) { e.preventDefault(); cell.classList.add("bg-primary/10"); }
  });
  document.addEventListener("dragleave", function (e) {
    const cell = e.target.closest && e.target.closest("[data-cell]");
    if (cell) cell.classList.remove("bg-primary/10");
  });
  document.addEventListener("drop", async function (e) {
    const cell = e.target.closest && e.target.closest("[data-cell]");
    if (!cell || !dragId) return;
    e.preventDefault();
    const onto = e.target.closest("[data-match]");
    const body = onto && onto.dataset.match !== dragId ? { swap_with: onto.dataset.match } : { court: cell.dataset.court, start: Number(cell.dataset.start) };
    const id = dragId; dragId = null;
    await fetch(`/admin/matches/${id}/move/`, { method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": ccCsrf() }, body: JSON.stringify(body) });
    window.location.reload();
  });

  // Share / copy buttons.
  window.ccShare = async function (path, title) {
    const url = window.location.origin + path;
    if (navigator.share) { try { await navigator.share({ title, url }); return; } catch (e) {} }
    try { await navigator.clipboard.writeText(url); ccToast("Link copied"); } catch (e) { prompt("Copy this link:", url); }
  };
  window.ccToast = function (text) {
    const box = document.getElementById("cc-toasts");
    const el = document.createElement("div");
    el.className = "cc-pop pointer-events-auto rounded-2xl bg-white/90 px-4 py-3 text-[15px] shadow-[0_8px_30px_rgba(0,0,0,.12)] ring-1 ring-black/5 backdrop-blur-xl dark:bg-slate-800/90";
    el.textContent = text;
    box.appendChild(el);
    setTimeout(() => el.remove(), 3500);
  };

  // ---- Installable app (PWA) ----
  const pwaOn = () => document.body && document.body.dataset.pwa === "on";
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      if (pwaOn()) navigator.serviceWorker.register("/sw.js").catch(() => {});
      else navigator.serviceWorker.getRegistrations().then((regs) => regs.forEach((r) => r.unregister())).catch(() => {});
    });
  }
  const standalone = window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;
  let deferredPrompt = null;
  function dismissed() { try { return localStorage.getItem("cc-install-dismissed") === "1"; } catch (e) { return true; } }
  function showInstall(kind) {
    const box = document.getElementById("cc-install");
    if (!box || !pwaOn() || standalone || dismissed()) return;
    // Only suggest installing to players and spectators (the people at the courts).
    if (!/^\/(play|watch)\//.test(location.pathname)) return;
    box.querySelector("[data-install-ios]").hidden = kind !== "ios";
    box.querySelector("[data-install-android]").hidden = kind !== "android";
    box.querySelector("[data-install-go]").hidden = kind !== "android";
    box.hidden = false;
  }
  document.addEventListener("click", async (e) => {
    if (e.target.closest("[data-install-close]")) {
      try { localStorage.setItem("cc-install-dismissed", "1"); } catch (err) {}
      document.getElementById("cc-install").hidden = true;
    }
    if (e.target.closest("[data-install-go]") && deferredPrompt) {
      deferredPrompt.prompt();
      await deferredPrompt.userChoice;
      deferredPrompt = null;
      document.getElementById("cc-install").hidden = true;
    }
  });
  window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); deferredPrompt = e; showInstall("android"); });
  document.addEventListener("DOMContentLoaded", () => {
    const ua = navigator.userAgent;
    const isIOS = !/Android/.test(ua) && (/iPhone|iPad|iPod/.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1));
    const isSafari = /Safari/.test(ua) && !/CriOS|FxiOS|EdgiOS|Chrome/.test(ua);
    if (isIOS && isSafari) setTimeout(() => { if (!deferredPrompt) showInstall("ios"); }, 1500);
  });
})();
