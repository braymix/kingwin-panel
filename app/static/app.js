// Kingwin Panel — vanilla JS, niente script inline (CSP script-src 'self').
(function () {
  "use strict";
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const csrf = () => ($('meta[name="csrf-token"]') || {}).content || "";

  // --- toast -------------------------------------------------------------------------------
  const toastEl = $("#toast");
  let toastTimer = null;
  function toast(msg, kind) {
    if (!toastEl) return;
    toastEl.textContent = msg;
    toastEl.className = "toast " + (kind || "");
    toastEl.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toastEl.hidden = true; }, 5000);
  }

  async function postJSON(url, body) {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRF-Token": csrf() },
      body: JSON.stringify(body || {}),
    });
    let data = {};
    try { data = await r.json(); } catch (_) { /* risposta non JSON */ }
    return { status: r.status, data };
  }

  // --- refresh del pannello (KPI + card app) ----------------------------------------------
  const root = $("#panel-root");
  async function refresh() {
    if (!root) return;
    try {
      const r = await fetch("/partials/apps", { headers: { Accept: "text/html" } });
      if (r.ok) root.innerHTML = await r.text();
    } catch (_) { /* offline: resta l'ultimo stato */ }
  }

  // --- live: start/stop del polling ---------------------------------------------------------
  const toggle = $("#live-toggle");
  let timer = null;
  let live = true;
  function setLive(on) {
    live = on;
    if (on) { if (!timer) timer = setInterval(refresh, 5000); }
    else { clearInterval(timer); timer = null; }
    document.body.classList.toggle("live-off", !on);
    if (toggle) {
      toggle.setAttribute("aria-pressed", String(on));
      $(".live-label", toggle).textContent = on ? "Pausa" : "Riprendi";
    }
  }
  if (toggle) toggle.addEventListener("click", () => setLive(!live));
  setLive(true);

  // --- conferma a due tocchi ---------------------------------------------------------------
  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-confirm]");
    if (!btn || btn.classList.contains("confirming")) return;
    e.preventDefault();
    e.stopPropagation();
    const label = btn.textContent;
    btn.classList.add("confirming");
    btn.textContent = "Tocca di nuovo";
    btn.title = btn.dataset.confirm;
    setTimeout(() => { btn.classList.remove("confirming"); btn.textContent = label; }, 4000);
  }, true);

  // --- azioni sulle app ---------------------------------------------------------------------
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-action]");
    if (!btn || btn.classList.contains("confirming")) return;
    btn.disabled = true;
    const app = btn.dataset.app;
    const action = btn.dataset.action;
    const { status, data } = await postJSON(`/api/apps/${encodeURIComponent(app)}/action`, { action });
    if (data.ok) toast(`${app}: ${action} eseguito`, "ok");
    else toast(`${app}: ${action} non riuscito — ${data.error || status}`, "err");
    btn.disabled = false;
    refresh();
  });

  // --- redeploy -----------------------------------------------------------------------------
  document.addEventListener("submit", async (e) => {
    const form = e.target.closest("[data-redeploy]");
    if (!form) return;
    e.preventDefault();
    const app = form.dataset.redeploy;
    const tag = new FormData(form).get("tag");
    const { status, data } = await postJSON(`/api/apps/${encodeURIComponent(app)}/redeploy`, { tag });
    if (data.ok) { toast(`${app}: redeploy avviato (${data.tag})`, "ok"); pollJobs(); }
    else toast(`${app}: redeploy non avviato — ${data.error || status}`, "err");
    refresh();
  });

  // --- logs ----------------------------------------------------------------------------------
  const logCard = $("#log-card");
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-logs]");
    if (!btn) return;
    const name = btn.dataset.logs;
    $("#log-title").textContent = "Logs · " + name;
    logCard.hidden = false;
    $("#log-view").textContent = "caricamento…";
    try {
      const r = await fetch(`/api/logs/${encodeURIComponent(name)}?tail=300`);
      $("#log-view").textContent = r.ok ? await r.text() : `errore ${r.status}`;
    } catch (_) { $("#log-view").textContent = "rete non raggiungibile"; }
    $("#log-view").scrollTop = $("#log-view").scrollHeight;
    logCard.scrollIntoView({ behavior: "smooth", block: "start" });
  });
  const logClose = $("#log-close");
  if (logClose) logClose.addEventListener("click", () => { logCard.hidden = true; });

  // --- jobs di deploy ------------------------------------------------------------------------
  const jobsEl = $("#jobs");
  async function pollJobs() {
    if (!jobsEl) return;
    try {
      const r = await fetch("/api/jobs", { headers: { Accept: "application/json" } });
      if (!r.ok) return;
      const { jobs } = await r.json();
      jobsEl.innerHTML = "";
      if (!jobs.length) { jobsEl.innerHTML = '<li class="muted small">Nessun deploy recente.</li>'; return; }
      for (const j of jobs) {
        const li = document.createElement("li");
        li.className = "job";
        const head = document.createElement("div");
        head.className = "job-head";
        const badge = document.createElement("span");
        badge.className = "badge st-" + (j.status === "done" ? "running" : j.status === "error" ? "stopped" : "mixed");
        badge.textContent = j.status;
        const title = document.createElement("span");
        title.innerHTML = "";
        title.textContent = `${j.app} → ${j.tag}`;
        head.append(badge, title);
        li.appendChild(head);
        if (j.output && j.output.length) {
          const pre = document.createElement("pre");
          pre.textContent = j.output.slice(-30).join("\n");
          li.appendChild(pre);
        }
        jobsEl.appendChild(li);
      }
    } catch (_) { /* */ }
  }
  setInterval(pollJobs, 4000);
  pollJobs();
})();
