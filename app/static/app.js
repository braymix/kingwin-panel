// Kingwin Panel — vanilla JS + Chart.js (vendored). Niente script inline (CSP script-src 'self').
(function () {
  "use strict";
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const csrf = () => ($('meta[name="csrf-token"]') || {}).content || "";
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const cssVar = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();

  // --- toast ------------------------------------------------------------------------------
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
    try { data = await r.json(); } catch (_) { /* non JSON */ }
    return { status: r.status, data };
  }

  // --- grafici -----------------------------------------------------------------------------
  let loadChart = null, cpuChart = null, diskChart = null;
  const PALETTE = ["#8b5cf6", "#d946ef", "#22d3ee", "#fbbf24", "#34d399", "#fb7185", "#60a5fa", "#a3e635"];

  function fillGradient(hex, alphaTop) {
    return (ctx) => {
      const { chart } = ctx;
      const area = chart.chartArea;
      if (!area) return hex + "55";
      const g = chart.ctx.createLinearGradient(0, area.top, 0, area.bottom);
      g.addColorStop(0, hex + alphaTop);
      g.addColorStop(1, hex + "00");
      return g;
    };
  }

  function initCharts() {
    if (typeof Chart === "undefined") return;
    const violet = cssVar("--violet") || "#8b5cf6";
    const cyan = cssVar("--cyan") || "#22d3ee";
    const text = cssVar("--text") || "#eef2ff";
    const muted = cssVar("--muted") || "#8b93ad";
    const grid = "rgb(255 255 255 / .07)";
    const anim = { duration: reduced ? 0 : 350 };

    const lc = $("#chart-load");
    if (lc) {
      loadChart = new Chart(lc, {
        type: "line",
        data: {
          labels: [],
          datasets: [
            { label: "CPU %", data: [], borderColor: violet, backgroundColor: fillGradient(violet, "66"), fill: true, tension: 0.35, pointRadius: 0, borderWidth: 2.5 },
            { label: "RAM %", data: [], borderColor: cyan, backgroundColor: fillGradient(cyan, "4d"), fill: true, tension: 0.35, pointRadius: 0, borderWidth: 2.5 },
          ],
        },
        options: {
          responsive: true, maintainAspectRatio: false, animation: anim,
          interaction: { mode: "index", intersect: false },
          plugins: { legend: { labels: { color: text, boxWidth: 10, usePointStyle: true } }, tooltip: { callbacks: { label: (c) => ` ${c.dataset.label}: ${c.parsed.y}%` } } },
          scales: {
            x: { ticks: { color: muted, maxTicksLimit: 8 }, grid: { color: grid } },
            y: { min: 0, max: 100, ticks: { color: muted, callback: (v) => v + "%" }, grid: { color: grid } },
          },
        },
      });
    }

    const cc = $("#chart-cpu");
    if (cc) {
      cpuChart = new Chart(cc, {
        type: "bar",
        data: { labels: [], datasets: [{ label: "CPU %", data: [], backgroundColor: PALETTE.map((c) => c + "cc"), borderRadius: 6, maxBarThickness: 18 }] },
        options: {
          indexAxis: "y", responsive: true, maintainAspectRatio: false, animation: anim,
          plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => ` ${c.parsed.x}%` } } },
          scales: {
            x: { min: 0, ticks: { color: muted, callback: (v) => v + "%" }, grid: { color: grid } },
            y: { ticks: { color: text, autoSkip: false }, grid: { display: false } },
          },
        },
      });
    }

    const dc = $("#chart-disk");
    if (dc) {
      diskChart = new Chart(dc, {
        type: "doughnut",
        data: { labels: [], datasets: [{ data: [], backgroundColor: PALETTE, borderColor: "#070b16", borderWidth: 2, hoverOffset: 6 }] },
        options: {
          responsive: true, maintainAspectRatio: false, animation: anim, cutout: "62%",
          plugins: { legend: { position: "bottom", labels: { color: text, boxWidth: 10, usePointStyle: true } } },
        },
      });
    }
  }

  const fmtT = (t) => new Date(t * 1000).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const fmtBytes = (b) => (b >= 1e9 ? (b / 1e9).toFixed(1) + " GB" : b >= 1e6 ? (b / 1e6).toFixed(0) + " MB" : (b / 1e3).toFixed(0) + " KB");

  function updateCharts(metrics, appsData) {
    if (metrics && loadChart) {
      const s = metrics.samples.slice(-240); // ultimi 20 min a 5 s
      loadChart.data.labels = s.map((x) => fmtT(x.t));
      loadChart.data.datasets[0].data = s.map((x) => x.cpu);
      loadChart.data.datasets[1].data = s.map((x) => x.mem);
      loadChart.update("none");
      const last = s[s.length - 1];
      if (last) {
        const cpuEl = $("#kpi-cpu"), memEl = $("#kpi-mem");
        if (cpuEl) cpuEl.textContent = last.cpu.toFixed(1) + "%";
        if (memEl) memEl.textContent = last.mem.toFixed(1) + "%";
        if (cpuChart) {
          const entries = Object.entries(last.containers).sort((a, b) => b[1] - a[1]);
          cpuChart.data.labels = entries.map(([n]) => n);
          cpuChart.data.datasets[0].data = entries.map(([, v]) => v);
          cpuChart.update("none");
        }
      }
    }
    if (appsData) {
      const dk = $("#kpi-docker");
      if (dk) dk.textContent = "docker " + (appsData.server.version || "?");
      if (diskChart && appsData.server.df) {
        const df = appsData.server.df.filter((d) => d.bytes > 0);
        diskChart.data.labels = df.map((d) => d.Name);
        diskChart.data.datasets[0].data = df.map((d) => d.bytes);
        diskChart.options.plugins.tooltip = { callbacks: { label: (c) => ` ${c.label}: ${fmtBytes(c.parsed)}` } };
        diskChart.update("none");
      }
    }
  }

  // --- refresh pannello ---------------------------------------------------------------------
  const root = $("#panel-root");
  async function refresh() {
    if (!root) return;
    const [p, m, a] = await Promise.allSettled([
      fetch("/partials/apps", { headers: { Accept: "text/html" } }),
      fetch("/api/metrics", { headers: { Accept: "application/json" } }),
      fetch("/api/apps", { headers: { Accept: "application/json" } }),
    ]);
    if (p.status === "fulfilled" && p.value.ok) root.innerHTML = await p.value.text();
    const metrics = m.status === "fulfilled" && m.value.ok ? await m.value.json() : null;
    const appsData = a.status === "fulfilled" && a.value.ok ? await a.value.json() : null;
    updateCharts(metrics, appsData);
  }

  // --- live: start/stop del polling (ferma anche i grafici, come vuole la linea guida chart) -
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

  // --- conferma a due tocchi -----------------------------------------------------------------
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

  // --- azioni sulle app ------------------------------------------------------------------------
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

  // --- redeploy ---------------------------------------------------------------------------------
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

  // --- logs (overlay) ----------------------------------------------------------------------------
  const overlay = $("#log-overlay");
  const logView = $("#log-view");
  function closeLogs() { if (overlay) overlay.hidden = true; }
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-logs]");
    if (!btn) return;
    const name = btn.dataset.logs;
    $("#log-title").textContent = "Logs · " + name;
    overlay.hidden = false;
    logView.textContent = "caricamento…";
    try {
      const r = await fetch(`/api/logs/${encodeURIComponent(name)}?tail=300`);
      logView.textContent = r.ok ? await r.text() : `errore ${r.status}`;
    } catch (_) { logView.textContent = "rete non raggiungibile"; }
    logView.scrollTop = logView.scrollHeight;
  });
  const logClose = $("#log-close");
  if (logClose) logClose.addEventListener("click", closeLogs);
  if (overlay) overlay.addEventListener("click", (e) => { if (e.target === overlay) closeLogs(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeLogs(); });

  // --- jobs di deploy ------------------------------------------------------------------------------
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
        title.textContent = `${j.app} → ${j.tag}`;
        head.append(badge, title);
        li.appendChild(head);
        if (j.output && j.output.length) {
          const pre = document.createElement("pre");
          pre.className = "mono";
          pre.textContent = j.output.slice(-30).join("\n");
          li.appendChild(pre);
        }
        jobsEl.appendChild(li);
      }
    } catch (_) { /* */ }
  }

  // --- PWA: service worker + installazione ------------------------------------------------
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () =>
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {})
    );
  }
  let installEvent = null;
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    installEvent = e;
    const card = $("#install-card");
    if (card) card.hidden = false;
  });
  const installBtn = $("#install-btn");
  if (installBtn) {
    installBtn.addEventListener("click", async () => {
      if (!installEvent) return;
      installEvent.prompt();
      await installEvent.userChoice;
      installEvent = null;
      $("#install-card").hidden = true;
    });
  }
  const installDismiss = $("#install-dismiss");
  if (installDismiss) installDismiss.addEventListener("click", () => { $("#install-card").hidden = true; });
  // iOS non emette beforeinstallprompt: mostra subito il banner con le istruzioni.
  if (/iphone|ipad|ipod/i.test(navigator.userAgent) && !window.matchMedia("(display-mode: standalone)").matches) {
    const card = $("#install-card");
    if (card) card.hidden = false;
    const hint = $("#install-ios-hint");
    if (hint) hint.hidden = false;
    if (installBtn) installBtn.hidden = true;
  }

  initCharts();
  refresh();
  setLive(true);
  setInterval(pollJobs, 4000);
  pollJobs();
})();
