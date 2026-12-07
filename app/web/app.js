/* Equity Research Desk - single-page UI over the local API. No build step, no external assets. */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => [...(r || document).querySelectorAll(s)];
  const view = $("#view");
  // share counts and money amounts in compact form (k, m, bn); the caller names the unit or currency
  const vfmt = (v) => v == null ? "—" : Math.abs(v) >= 1e9 ? (v / 1e9).toFixed(2) + "bn" : Math.abs(v) >= 1e6 ? (v / 1e6).toFixed(2) + "m" : Math.abs(v) >= 1e4 ? (v / 1e3).toFixed(1) + "k" : Number(v).toLocaleString("en-US", { maximumFractionDigits: 0 });
  const TZ = { EG: "Africa/Cairo", SA: "Asia/Riyadh", AE: "Asia/Dubai", US: "America/New_York" };
  const MKT = { EG: "Egypt", SA: "Saudi Arabia", AE: "UAE", US: "USA" };
  const N = (x) => Array.isArray(x) ? x.length : x && typeof x === "object" ? (x.n || 0) : (x || 0);   // list or {n} summary
  const api = async (p, opt) => { const r = await fetch("/api" + p, opt); if (!r.ok) throw new Error(`${r.status} ${p}`); return r.json(); };
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const hasAr = (s) => /[؀-ۿ]/.test(s || "");

  // ------------------------------------------------------------------ formatting
  const fmt = {
    n(v, d = 2) { return v == null || isNaN(v) ? "—" : Number(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }); },
    big(v, cur) {
      if (v == null) return "—";
      const a = Math.abs(v); let s;
      if (a >= 1e12) s = (v / 1e12).toFixed(2) + "tn"; else if (a >= 1e9) s = (v / 1e9).toFixed(2) + "bn"; else if (a >= 1e6) s = (v / 1e6).toFixed(1) + "m"; else if (a >= 1e3) s = (v / 1e3).toFixed(1) + "k"; else s = v.toFixed(2);
      return (cur ? cur + " " : "") + s;
    },
    stmt(v) { if (v == null) return null; const a = Math.abs(v) / 1e6; const s = a >= 100 ? a.toLocaleString("en-US", { maximumFractionDigits: 0 }) : a.toLocaleString("en-US", { maximumFractionDigits: 1 }); return v < 0 ? `(${s})` : s; },
    pct(v, d = 2) { if (v == null || isNaN(v)) return "—"; return (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(d) + "%"; },
    chg(v, d = 2) { if (v == null || isNaN(v)) return "—"; return (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }); },
    arrow(v) { return v == null ? "" : v > 0 ? "▲" : v < 0 ? "▼" : "■"; },
    cls(v) { return v == null ? "flat" : v > 0 ? "up" : v < 0 ? "down" : "flat"; },
    when(iso, tz) {
      if (!iso) return "—";
      const d = new Date(iso.length === 10 ? iso + "T00:00:00Z" : iso);
      if (iso.length === 10 || /T00:00:00Z$/.test(iso)) return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
      return d.toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: tz || undefined, timeZoneName: tz ? "short" : undefined });
    },
    ago(iso) {
      if (!iso) return "never";
      if (iso.length === 10 || /T00:00:00Z$/.test(iso)) return "price date " + new Date(iso.slice(0, 10) + "T00:00:00Z").toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
      const s = (Date.now() - new Date(iso.length === 10 ? iso + "T12:00:00Z" : iso).getTime()) / 1000;
      if (s < 90) return "just now"; if (s < 3600) return Math.round(s / 60) + " min ago"; if (s < 86400 * 1.5) return Math.round(s / 3600) + " h ago";
      if (s < 86400 * 60) return Math.round(s / 86400) + " days ago"; if (s < 86400 * 730) return Math.round(s / 86400 / 30) + " months ago"; return Math.round(s / 86400 / 365) + " years ago";
    },
    date(d) { return d ? new Date(String(d).slice(0, 10) + "T00:00:00Z").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }) : "—"; },
  };
  const chgHTML = (chg, pct, d = 2) => `<span class="${fmt.cls(chg ?? pct)}">${fmt.arrow(chg ?? pct)} ${chg != null ? fmt.chg(chg, d) : ""}${pct != null ? ` (${fmt.pct(pct)})` : ""}</span>`;
  const freshTag = (iso, maxDays) => { if (!iso) return '<span class="tag bad">no data</span>'; const age = (Date.now() - new Date(iso).getTime()) / 864e5; return age <= (maxDays || 4) ? '<span class="tag ok">current</span>' : age <= (maxDays || 4) * 8 ? '<span class="tag warn">aging</span>' : '<span class="tag bad">stale</span>'; };

  // ------------------------------------------------------------------ compare tray
  const cmp = {
    get() { try { return JSON.parse(localStorage.getItem("cmp") || "[]"); } catch { return []; } },
    set(a) { localStorage.setItem("cmp", JSON.stringify(a.slice(0, 6))); this.paint(); },
    add(id) { const a = this.get(); if (!a.includes(id)) a.push(id); this.set(a); },
    del(id) { this.set(this.get().filter(x => x !== id)); },
    has(id) { return this.get().includes(id); },
    paint() { $("#cmpcount").textContent = this.get().length || ""; },
  };

  // ------------------------------------------------------------------ drawer
  const drawer = {
    open(title, html) { $("#drawer-title").innerHTML = title; $("#drawer-body").innerHTML = html; $("#drawer").classList.add("open"); $("#drawer").setAttribute("aria-hidden", "false"); $("#scrim").hidden = false; },
    close() { $("#drawer").classList.remove("open"); $("#drawer").setAttribute("aria-hidden", "true"); $("#scrim").hidden = true; runView.stop(); jobView.stop(); },
  };
  $("#drawer-x").onclick = () => drawer.close();
  $("#scrim").onclick = () => drawer.close();
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") { drawer.close(); $("#qres").hidden = true; }
    if (e.key === "/" && document.activeElement.tagName !== "INPUT") { e.preventDefault(); $("#q").focus(); }
  });

  // ------------------------------------------------------------------ run progress (live)
  const STATUS = { ok: "done", unchanged: "no change", failed: "failed", skipped: "skipped", running: "working", pending: "waiting", rejected: "rejected" };
  const runView = {
    timer: null, id: null,
    stop() { clearTimeout(this.timer); this.timer = null; this.id = null; },
    async show(id) {
      this.stop(); this.id = id; jobView.stop();
      drawer.open('<div class="kicker">Extraction run</div><h3 id="rv-t">Loading…</h3>', '<div class="skel" style="width:60%"></div>');
      await this.tick();
    },
    async tick() {
      const id = this.id; if (!id) return;
      let r; try { r = await api("/runs/" + id); } catch { return; }
      if (id !== this.id) return;
      const done = r.steps.filter(s => !["pending", "running"].includes(s.status)).length;
      const pct = Math.round(done / Math.max(r.steps.length, 1) * 100);
      const title = r.issuer ? `<a href="#/c/${r.issuer.id}">${esc(r.issuer.name)}</a>` : esc(r.scope.replace("market:", "Market refresh · "));
      $("#drawer-title").innerHTML = `<div class="kicker">${r.status === "running" ? "Extraction in progress" : "Extraction run"} · ${esc(r.id)}</div><h3>${title}</h3><div class="small muted">Started ${fmt.when(r.started_at)}${r.finished_at ? " · finished " + fmt.when(r.finished_at) : ""}</div>`;
      const tally = {}; r.tally.forEach(t => { tally[t.domain] = tally[t.domain] || {}; tally[t.domain][t.change] = t.n; });
      const steps = r.steps.map(s => `<li class="step ${s.status}"><span class="ic">${s.status === "ok" ? "✓" : s.status === "unchanged" ? "=" : s.status === "failed" ? "!" : s.status === "rejected" ? "×" : ""}</span>
        <div><div class="lbl">${esc(s.label)}<span class="st">${STATUS[s.status] || s.status}</span></div>
        ${s.detail ? `<div class="dt">${esc(s.detail)}</div>` : ""}
        ${s.url ? `<div class="u"><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.url.length > 90 ? s.url.slice(0, 90) + "…" : s.url)}</a></div>` : ""}</div></li>`).join("");
      const changes = r.changes.filter(c => c.change !== "unchanged").slice(0, 120);
      const unchangedN = r.changes.filter(c => c.change === "unchanged").length;
      const chHTML = changes.length || unchangedN ? `<h3 style="margin-top:18px">What changed</h3>
        <div class="row wrap small" style="gap:6px;margin:6px 0 8px">${Object.entries(tally).map(([d, o]) => Object.entries(o).map(([c, n]) => `<span class="tag ${c === "added" ? "ok" : c === "changed" ? "copper" : c === "conflict" || c === "rejected" ? "warn" : ""}">${d} · ${c} ${n}</span>`).join("")).join("")}</div>
        <table class="tbl chg-list"><tbody>${changes.map(c => `<tr><td><span class="tag ${c.change === "added" ? "ok" : c.change === "changed" ? "copper" : "warn"}">${c.change}</span></td><td>${esc(c.domain)}</td><td>${esc(c.item)}${c.ref ? `<div class="tiny muted">${esc(String(c.ref).slice(0, 140))}</div>` : ""}</td><td class="n">${c.old_value != null ? esc(numish(c.old_value)) + " → " : ""}${c.new_value != null ? esc(numish(c.new_value)) : ""}</td></tr>`).join("")}
        ${unchangedN ? `<tr><td colspan="4" class="muted small">${unchangedN} items re-confirmed unchanged (no duplicates created)</td></tr>` : ""}</tbody></table>` : "";
      $("#drawer-body").innerHTML = `${r.status === "running" ? `<div class="small muted">You can keep browsing - this panel and the Activity button track the run.</div>` : ""}
        <div class="progress"><span style="width:${r.status === "running" ? Math.max(pct, 4) : 100}%"></span></div>
        <div class="small muted" style="margin-top:4px">${r.status === "running" ? `${done} of ${r.steps.length} stages finished` : `${r.steps.length} stages finished`} ·
          ${["ok", "unchanged", "failed", "skipped", "rejected"].map(k => [k, r.steps.filter(s => s.status === k).length]).filter(x => x[1]).map(([k, n]) => `<span class="tag ${k === "ok" ? "ok" : k === "failed" || k === "rejected" ? "bad" : k === "skipped" ? "warn" : ""}">${n} ${{ ok: "succeeded", unchanged: "unchanged", failed: "failed", skipped: "skipped", rejected: "rejected" }[k]}</span>`).join(" ")}</div>
        ${r.status !== "running" && r.steps.some(s => ["failed", "skipped", "rejected"].includes(s.status)) ? `<div class="note ${r.steps.some(s => s.status === "failed") ? "bad" : ""} small" style="margin-top:8px"><b>Not completed in this run</b><br>${r.steps.filter(s => ["failed", "skipped", "rejected"].includes(s.status)).map(s => `<b>${esc(STATUS[s.status] || s.status)}</b> · ${esc(s.label.split("·")[0].trim())}: ${esc((s.detail || "").slice(0, 220))}`).join("<br>")}</div>` : ""}
        ${r.summary_text ? `<div class="summary ${r.status === "partial" ? "partial" : r.status === "failed" ? "failed" : ""}">${esc(r.summary_text)}</div>` : ""}
        ${(r.summary && r.summary.failed && r.summary.failed.length) ? `<div class="note bad small" style="margin-top:8px"><b>Failed checks</b> - previously verified data is kept and still shown:<br>${r.summary.failed.map(esc).join("<br>")}</div>` : ""}
        <ul class="steps">${steps}</ul>${chHTML}`;
      if (r.status === "running") {
        this.timer = setTimeout(() => this.tick(), 1200);
        // a historical queue publishes each filing as it is saved: refresh coverage on the company page while it runs
        if (r.issuer && location.hash.startsWith("#/c/" + r.issuer.id) && Date.now() - (this.covAt || 0) > 6000) { this.covAt = Date.now(); coverageView(r.issuer.id); statusView(r.issuer.id); }
      }
      else { activity.poll(); if (r.issuer && location.hash.startsWith("#/c/" + r.issuer.id)) router(true); }
    },
  };
  const numish = (s) => { const v = Number(s); return isNaN(v) || String(s).trim() === "" ? String(s).slice(0, 60) : Math.abs(v) >= 1e5 ? fmt.big(v) : fmt.n(v, Math.abs(v) < 100 ? 2 : 0); };

  // ------------------------------------------------------------------ activity (any running run)
  const activity = {
    t: null,
    async poll() {
      clearTimeout(this.t);
      let runs = []; try { runs = await api("/runs?limit=12"); } catch { }
      const running = runs.filter(r => r.status === "running");
      $("#rundot").hidden = !running.length;
      this.runs = runs;
      this.t = setTimeout(() => this.poll(), running.length ? 2500 : 15000);
    },
    show() {
      const rs = this.runs || [];
      drawer.open('<div class="kicker">Activity</div><h3>Recent extraction runs</h3>', rs.length ? `<table class="tbl"><tbody>${rs.map(r => `<tr class="click" data-run="${r.id}"><td><span class="tag ${r.status === "done" ? "ok" : r.status === "running" ? "copper" : r.status === "partial" || r.status === "paused" ? "warn" : "bad"}">${r.status}</span></td><td><b>${esc(r.name || r.scope)}</b><div class="small muted">${esc(r.summary_text || "in progress…")}</div></td><td class="n small">${fmt.ago(r.started_at)}</td></tr>`).join("")}</tbody></table>` : '<div class="empty">No runs yet.</div>');
      $$("[data-run]", $("#drawer-body")).forEach(tr => tr.onclick = () => runView.show(tr.dataset.run));
    },
  };
  $("#runsbtn").onclick = () => activity.show();

  // ------------------------------------------------------------------ market extraction jobs (persistent panel, survives navigation and reopening)
  const JST = { running: ["running", "copper"], paused: ["paused", "warn"], cancelling: ["cancelling", "warn"], cancelled: ["cancelled", ""], done: ["finished", "ok"], interrupted: ["interrupted - Resume to continue", "bad"] };
  const ITEM = { queued: ["queued", ""], running: ["running", "copper"], updated: ["updated", "ok"], unchanged: ["checked, no change", "teal"], partial: ["incomplete", "warn"], failed: ["failed", "bad"], skipped: ["skipped", ""], cancelled: ["cancelled", ""] };
  const dur = (s) => { s = Math.max(0, Math.round(s || 0)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60; return h ? `${h} h ${m} min` : m ? `${m} min ${x} s` : `${x} s`; };
  const jobTitle = (j) => `${MKT[j.market] || j.market}${j.exchange ? " · " + esc(j.exchange.split("-")[1]) : ""}`;
  const jobScope = (j) => j.scope === "range" ? `reports ${j.rng_from}-${j.rng_to}` : "latest reports";
  const jobSel = (j) => ({ all: "all companies", stale: "missing or outdated data", filters: "directory filters" + (j.filters && (j.filters.q || j.filters.coverage) ? ` (${[j.filters.q ? "“" + esc(j.filters.q) + "”" : "", j.filters.coverage ? esc(j.filters.coverage) : ""].filter(Boolean).join(", ")})` : "") })[j.selection] || j.selection;
  const jobAct = async (id, a) => { try { await api(`/jobs/${id}/${a}`, { method: "POST" }); } catch (e) { alert("Could not " + a + ": " + e.message); } jobsPanel.poll(); if (jobView.id === id) jobView.tick(); };
  const jobsPanel = {
    t: null, data: null, prevRunning: new Set(), prevDone: {},
    dismissed() { try { return JSON.parse(localStorage.getItem("jobs.dismissed") || "[]"); } catch { return []; } },
    collapsed() { return localStorage.getItem("jobs.collapsed") === "1"; },
    async poll() {
      clearTimeout(this.t);
      let d; try { d = await api("/jobs"); } catch { this.t = setTimeout(() => this.poll(), 10000); return; }
      this.data = d; this.render(); this.sync(d);
      this.t = setTimeout(() => this.poll(), d.active.some(j => ["running", "cancelling"].includes(j.status)) ? 3000 : 20000);
    },
    shown() { const d = this.data || { active: [], recent: [] }, dis = this.dismissed(); return [...d.active, ...d.recent.filter(j => !dis.includes(j.id)).slice(0, 1)]; },
    card(j) {
      const c = j.counts, pct = Math.round(j.done / Math.max(j.total, 1) * 100), st = JST[j.status] || [j.status, ""];
      const active = ["running", "paused", "cancelling", "interrupted"].includes(j.status);
      const retryN = (c.failed || 0) + (c.partial || 0);
      const chips = [["queued", c.queued], ["running", c.running], ["successful", c.successful, "ok", `${c.updated || 0} updated, ${c.unchanged || 0} checked with no change`], ["incomplete", c.partial, "warn", "some stages failed or a statement was not fully extracted"], ["failed", c.failed, "bad", "retrieval failed"], ["skipped", c.skipped], ["cancelled", c.cancelled]]
        .filter(x => x[1]).map(([k, n, cls, tip]) => `<span class="tag ${cls || ""}" ${tip ? `title="${tip}"` : ""}>${n} ${k}</span>`).join(" ");
      return `<div class="jcard" data-job="${j.id}">
        <div class="row between"><div><div class="kicker">Market extraction · ${jobTitle(j)}</div>
          <div class="small" style="margin-top:3px"><b class="num">${j.done}</b> of <b class="num">${j.total}</b> companies · ${jobScope(j)} · ${jobSel(j)}</div></div>
          <span class="tag ${st[1]}">${st[0]}</span></div>
        <div class="progress" style="margin:8px 0 6px"><span style="width:${Math.max(pct, j.done ? 3 : 1)}%"></span></div>
        ${j.running.length ? `<div class="small jnow">${j.running.map(r => `<div><span class="spin dark"></span> <a href="#/c/${r.issuer_id}">${esc(r.name)}</a> <span class="muted">${esc((r.step || "starting").split("·")[0].trim())}</span></div>`).join("")}</div>` : ""}
        <div class="row wrap" style="gap:4px;margin-top:6px">${chips}</div>
        <div class="tiny muted" style="margin-top:6px">Started ${esc(fmt.when(j.started_at))} · elapsed ${dur(j.elapsed_seconds)}${j.active_seconds ? ` (processing ${dur(j.active_seconds)})` : ""}${j.status === "paused" && c.running ? " · waiting for running companies to reach a safe checkpoint" : ""}</div>
        ${j.paused_sources && j.paused_sources.length ? `<div class="tiny" style="margin-top:4px;color:var(--warn)">Paused sources (not requested again until): ${j.paused_sources.map(p => `${esc(p.host)} - ${esc(p.reason)} - ${esc(p.until.slice(11, 16))}${p.requests_not_sent ? `, ${p.requests_not_sent} requests held back` : ""}`).join("; ")}</div>` : ""}
        ${j.note ? `<div class="tiny muted" style="margin-top:4px">${esc(j.note)}</div>` : ""}
        <div class="row wrap" style="gap:6px;margin-top:8px">
          ${j.status === "running" ? `<button class="btn sm" data-ja="pause">❚❚ Pause</button>` : ""}
          ${["paused", "interrupted"].includes(j.status) ? `<button class="btn sm primary" data-ja="resume">▶ Resume</button>` : ""}
          ${active && j.status !== "cancelling" && (c.queued || c.running) ? `<button class="btn sm ghost" data-ja="cancel">Cancel remaining</button>` : ""}
          ${retryN && j.status !== "cancelling" ? `<button class="btn sm ghost" data-ja="retry" title="Queue the failed and incomplete companies again">Retry failed (${retryN})</button>` : ""}
          <button class="btn sm ghost" data-jd="1">Company results</button>
          ${!active ? `<button class="btn sm ghost" data-jx="1" title="Hide this finished job (it stays in the database)">Dismiss</button>` : ""}</div></div>`;
    },
    render() {
      const host = $("#jobpanel"), jobs = this.shown();
      if (!jobs.length) { host.hidden = true; return; }
      host.hidden = false;
      const col = this.collapsed();
      const a = jobs[0];
      host.innerHTML = `<div class="jp-head"><button class="jp-tog" aria-expanded="${!col}">${col ? "▸" : "▾"} Market extraction${jobs.length > 1 ? "s" : ""}</button>
        <span class="small muted">${col ? `${esc(jobTitle(a))}: ${a.done}/${a.total} · ${(JST[a.status] || [a.status])[0]}` : ""}</span></div>${col ? "" : jobs.map(j => this.card(j)).join("")}`;
      $(".jp-tog", host).onclick = () => { localStorage.setItem("jobs.collapsed", col ? "0" : "1"); this.render(); };
      $$("[data-ja]", host).forEach(b => b.onclick = () => {
        const id = b.closest("[data-job]").dataset.job, act = b.dataset.ja;
        if (act === "cancel" && !confirm("Cancel the companies that have not started yet? Completed results are kept; companies already running finish first.")) return;
        b.disabled = true; jobAct(id, act);
      });
      $$("[data-jd]", host).forEach(b => b.onclick = () => jobView.show(b.closest("[data-job]").dataset.job));
      $$("[data-jx]", host).forEach(b => b.onclick = () => { localStorage.setItem("jobs.dismissed", JSON.stringify([...this.dismissed(), b.closest("[data-job]").dataset.job].slice(-50))); this.render(); });
    },
    sync(d) {
      // keep pages current while a job saves results: the company being shown, and the market's coverage counts
      const running = new Set(d.active.flatMap(j => j.running.map(r => r.issuer_id)));
      const m = location.hash.match(/^#\/c\/([^?]+)/), cur = m && decodeURIComponent(m[1]);
      if (cur && this.prevRunning.has(cur) && !running.has(cur) && !runView.id) router(true);
      const mm = location.hash.match(/^#\/m\/(\w+)/);
      d.active.concat(d.recent).forEach(j => {
        if (this.prevDone[j.id] != null && this.prevDone[j.id] !== j.done && mm && mm[1].toUpperCase() === j.market) marketCoverage(j.market);
        this.prevDone[j.id] = j.done;
      });
      this.prevRunning = running;
    },
  };

  const jobView = {
    id: null, timer: null, status: "",
    stop() { clearTimeout(this.timer); this.timer = null; this.id = null; },
    async show(id, status) { this.stop(); this.id = id; this.status = status || ""; this.limit = 200; drawer.open('<div class="kicker">Market extraction</div><h3>Loading…</h3>', '<div class="skel" style="width:60%"></div>'); await this.tick(); },
    async tick() {
      const id = this.id; if (!id) return;
      let j; try { j = await api(`/jobs/${id}?limit=${this.limit}${this.status ? "&status=" + this.status : ""}`); } catch { return; }
      if (id !== this.id) return;
      const c = j.counts;
      $("#drawer-title").innerHTML = `<div class="kicker">Market extraction · ${esc(j.id)}</div><h3>${jobTitle(j)} · ${j.total} companies</h3><div class="small muted">${jobScope(j)} · ${jobSel(j)} · started ${esc(fmt.when(j.started_at))}${j.finished_at ? " · finished " + esc(fmt.when(j.finished_at)) : ""} · <span class="tag ${(JST[j.status] || ["", ""])[1]}">${(JST[j.status] || [j.status])[0]}</span></div>`;
      const seg = [["", "All", j.total], ...Object.keys(ITEM).map(k => [k, ITEM[k][0], c[k] || 0]).filter(x => x[2])];
      const rows = j.items.map(it => `<tr><td><span class="tag ${ITEM[it.status] ? ITEM[it.status][1] : ""}">${ITEM[it.status] ? ITEM[it.status][0] : esc(it.status)}</span>${it.attempts > 1 ? `<div class="tiny muted">${it.attempts} attempts</div>` : ""}</td>
        <td><a href="#/c/${it.issuer_id}">${esc(it.name)}</a> <span class="mono tiny muted">${esc(it.ticker || "")}</span>
          ${it.reasons ? `<div class="tiny muted">selected: ${esc(it.reasons.join("; "))}</div>` : ""}
          ${it.result ? `<div class="tiny">${esc(it.result.slice(0, 260))}</div>` : ""}</td>
        <td class="small n">${it.run_id ? `<a href="#" data-run="${it.run_id}">run</a>` : ""}${it.finished_at && it.started_at ? `<div class="tiny muted">${dur((new Date(it.finished_at) - new Date(it.started_at)) / 1000)}</div>` : ""}</td></tr>`).join("");
      $("#drawer-body").innerHTML = `<div class="small muted">Each company runs the normal Extract Financials. Click a company for its profile, or <i>run</i> for its stages and changes.</div>
        <div class="seg" id="jseg" style="margin:10px 0;flex-wrap:wrap">${seg.map(([k, l, n]) => `<button class="${k === this.status ? "on" : ""}" data-s="${k}">${l} ${n}</button>`).join("")}</div>
        <table class="tbl small"><tbody>${rows || '<tr><td class="muted">No companies with this status.</td></tr>'}</tbody></table>
        ${j.items_total > j.items.length ? `<button class="btn sm ghost" id="jmore" style="margin-top:8px">Show more (${j.items_total - j.items.length} not shown)</button>` : ""}
        ${j.events && j.events.length ? `<h3 style="margin-top:18px">Job history</h3><table class="tbl small"><tbody>${j.events.slice().reverse().map(e => `<tr><td class="small">${esc(fmt.when(e.at))}</td><td><b>${esc(e.action)}</b>${e.was ? ` <span class="muted">(was ${esc(e.was)})</span>` : ""}${e.requeued != null ? ` · ${e.requeued} requeued` : ""}${e.companies ? ` · ${e.companies} companies` : ""}</td><td class="tiny muted">${esc(e.by || "")}</td></tr>`).join("")}</tbody></table>` : ""}`;
      $$("#jseg button").forEach(b => b.onclick = () => { this.status = b.dataset.s; this.tick(); });
      $$("[data-run]", $("#drawer-body")).forEach(a => a.onclick = (e) => { e.preventDefault(); runView.show(a.dataset.run); });
      if ($("#jmore")) $("#jmore").onclick = () => { this.limit += 300; this.tick(); };
      clearTimeout(this.timer);
      if (["running", "cancelling"].includes(j.status)) this.timer = setTimeout(() => this.tick(), 4000);
    },
  };

  async function marketCoverage(code) {
    const el = $("#mcov"); if (!el) return;
    try { el.innerHTML = coverageLine(await api(`/market/${code}/coverage`)); } catch { }
  }
  const coverageLine = (cv) => `Financial statements: <b class="num">${cv.verified}</b> checked · <b class="num">${cv.partial}</b> partial · <b class="num">${cv.incomplete}</b> with a newer filing pending · <b class="num">${cv.filings + cv.listing}</b> without extracted figures`;

  async function openMarketJob(code, m, f) {
    const exName = f.ex ? (m.exchanges.find(e => e.code === f.ex) || {}).short || f.ex : null;
    const hasF = !!(f.q || f.cov);
    const years = [...Array(12)].map((_, i) => new Date().getFullYear() - i);
    const wrap = document.createElement("div");
    wrap.className = "jdlg-wrap";
    wrap.innerHTML = `<div class="jdlg card" role="dialog" aria-modal="true" aria-labelledby="jdlg-t">
      <div class="row between"><div><div class="kicker">Extract market</div><h3 id="jdlg-t" style="margin:4px 0 0">${esc(m.name)}${exName ? " · " + esc(exName) : ""}</h3></div><button class="x" id="jdlg-x" aria-label="Close">×</button></div>
      ${m.exchanges.length > 1 ? `<div class="small muted" style="margin-top:4px">Exchange: <b>${exName ? esc(exName) + " only" : "all exchanges"}</b> (the directory's exchange filter)</div>` : ""}
      <fieldset class="jopts"><legend class="small muted">Companies</legend>
        <label><input type="radio" name="jsel" value="all" ${!hasF ? "checked" : ""}> All companies in this market <b class="num" data-n="all">…</b></label>
        <label><input type="radio" name="jsel" value="stale"> Companies with missing or outdated data <b class="num" data-n="stale">…</b>
          <div class="tiny muted" id="jstale">Checked separately for prices, financial filings and company information.</div></label>
        <label><input type="radio" name="jsel" value="filters" ${hasF ? "checked" : ""}> Companies matching the current directory filters <b class="num" data-n="filters">…</b>
          <div class="tiny muted">${hasF ? [f.q ? `search “${esc(f.q)}”` : "", f.cov ? `coverage: ${esc(f.cov)}` : ""].filter(Boolean).join(" · ") : "no search or coverage filter set - same as all companies"}</div></label>
      </fieldset>
      <div class="xscope small" style="justify-content:flex-start">Scope <select id="jscope"><option value="latest">Latest reports</option><option value="range">Historical range…</option></select>
        <span id="jrange" hidden>from <select id="jfrom">${years.map(y => `<option ${y === new Date().getFullYear() - 2 ? "selected" : ""}>${y}</option>`).join("")}</select> to <select id="jto">${years.map(y => `<option>${y}</option>`).join("")}</select></span></div>
      <div class="tiny muted" style="margin-top:8px">Each company runs the normal Extract Financials - prices, financial statements, profile and leadership${code === "EG" ? ", research" : ""}. Up to 3 companies at a time; documents already read by the current extractor are not downloaded or OCR'd again. You can keep browsing or close this tab; the job continues while the app is running.</div>
      <div class="tiny" id="jbusy" style="margin-top:6px;color:var(--warn)"></div>
      <div class="row between" style="margin-top:12px"><span class="small muted" id="jsum"></span><button class="btn primary" id="jgo" disabled>Start</button></div></div>`;
    document.body.appendChild(wrap);
    const close = () => wrap.remove();
    $("#jdlg-x", wrap).onclick = close;
    wrap.onclick = (e) => { if (e.target === wrap) close(); };
    wrap.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
    $("#jscope", wrap).onchange = () => { $("#jrange", wrap).hidden = $("#jscope", wrap).value !== "range"; };
    const body = (sel) => ({ selection: sel, exchange: f.ex || null, q: f.q || null, coverage: f.cov || null });
    const pv = {};
    const paint = () => {
      const sel = $("input[name=jsel]:checked", wrap).value, p = pv[sel];
      $("#jgo", wrap).disabled = !p || !p.count;
      $("#jgo", wrap).textContent = p ? `Queue ${p.count.toLocaleString()} compan${p.count === 1 ? "y" : "ies"}` : "Start";
      $("#jsum", wrap).textContent = p ? `${p.count.toLocaleString()} included${p.with_financials ? ` · ${p.with_financials.toLocaleString()} already have financials` : ""}` : "counting…";
      $("#jbusy", wrap).textContent = p && p.already_queued ? `${p.already_queued} matching compan${p.already_queued === 1 ? "y is" : "ies are"} already queued in another unfinished job and will not be queued twice.` : "";
    };
    $$("input[name=jsel]", wrap).forEach(r => r.onchange = paint);
    await Promise.all(["all", "stale", "filters"].map(async (sel) => {
      try { pv[sel] = await api(`/market/${code}/jobs/preview`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body(sel)) }); } catch { pv[sel] = null; }
      const el = $(`[data-n=${sel}]`, wrap); if (el) el.textContent = pv[sel] ? pv[sel].count.toLocaleString() : "?";
      if (sel === "stale" && pv.stale && pv.stale.by_domain) {
        const b = pv.stale.by_domain, r = pv.stale.rules;
        $("#jstale", wrap).innerHTML = `Prices ${b.prices} · financials ${b.financials} · company information ${b.company}. <span title="${esc(Object.entries(r).map(([k, v]) => k + ": " + v).join("\n"))}" style="text-decoration:underline dotted">Rules</span>: prices older than 4 days; financials missing, a newer filing not extracted, a failed check, or a period over 200 days old not checked for 7 days; profile older than 90 days.`;
      }
      paint();
    }));
    $("#jgo", wrap).onclick = async () => {
      const sel = $("input[name=jsel]:checked", wrap).value;
      const b = body(sel);
      if ($("#jscope", wrap).value === "range") Object.assign(b, { scope: "range", from: +$("#jfrom", wrap).value, to: +$("#jto", wrap).value }); else b.scope = "latest";
      $("#jgo", wrap).disabled = true; $("#jgo", wrap).innerHTML = '<span class="spin"></span> Queuing…';
      try { await api(`/market/${code}/jobs`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }); }
      catch (e) { alert("Could not start: " + e.message); paint(); return; }
      close(); localStorage.setItem("jobs.collapsed", "0"); jobsPanel.poll();
    };
    $("#jgo", wrap).focus();
  }

  // ------------------------------------------------------------------ ticker
  async function ticker() {
    let items = []; try { items = await api("/ticker"); } catch { }
    const html = items.map(it => `<a class="tk-item" href="${it.kind === "index" ? "#/i/" + it.id : "#/c/" + it.id}" title="${esc(it.provider)} · observed ${esc(fmt.when(it.obs_time, TZ[it.market]))}">
      <b>${esc(it.symbol)}</b><span class="num">${fmt.n(it.value, it.value > 1000 ? 2 : 2)}</span><span class="num ${fmt.cls(it.change_pct)}">${fmt.arrow(it.change_pct)} ${fmt.pct(it.change_pct)}</span><span class="age">${esc(fmt.ago(it.obs_time))}</span></a>`).join("");
    $("#tktrack").innerHTML = items.length ? html + html : '<span class="tk-item">No stored observations yet - open a market and refresh.</span>';
    $("#tktrack").style.animationDuration = Math.max(40, items.length * 5) + "s";
  }
  $("#tkpause").onclick = function () { const p = this.getAttribute("aria-pressed") !== "true"; this.setAttribute("aria-pressed", p); $("#ticker").classList.toggle("paused", p); this.textContent = p ? "▶" : "❚❚"; this.title = p ? "Resume ticker" : "Pause ticker"; };

  // ------------------------------------------------------------------ search
  let qT = null, qSel = -1;
  $("#q").addEventListener("input", e => { clearTimeout(qT); const v = e.target.value.trim(); if (!v) { $("#qres").hidden = true; return; } qT = setTimeout(() => search(v), 140); });
  $("#q").addEventListener("keydown", e => {
    const links = $$("#qres a"); if (!links.length) return;
    if (e.key === "ArrowDown") { qSel = Math.min(qSel + 1, links.length - 1); e.preventDefault(); }
    else if (e.key === "ArrowUp") { qSel = Math.max(qSel - 1, 0); e.preventDefault(); }
    else if (e.key === "Enter") { (links[qSel] || links[0]).click(); return; } else return;
    links.forEach((a, i) => a.classList.toggle("sel", i === qSel));
  });
  document.addEventListener("click", e => { if (!e.target.closest(".search")) $("#qres").hidden = true; });
  async function search(v) {
    const mk = (location.hash.match(/^#\/(?:m|ipos)\/(\w+)/) || location.hash.match(/^#\/c\/(EG|SA|AE|US)-/) || [])[1] || "";
    const r = await api("/search?q=" + encodeURIComponent(v) + (mk ? "&market=" + mk : "")); qSel = -1;
    const box = $("#qres");
    box.innerHTML = (r.indices.length ? `<div class="grp">Indices</div>` + r.indices.map(i => `<a href="#/i/${i.id}"><b>${esc(i.short)}</b><span class="muted small">${esc(i.name)} · ${MKT[i.market]}</span></a>`).join("") : "") +
      (r.companies.length ? `<div class="grp">Companies</div>` + r.companies.map(c => `<a href="#/c/${c.id}"><b>${esc(c.ticker || "—")}</b><span>${esc(c.name)}${c.matched_alias && c.matched_alias !== c.name && c.matched_alias !== c.name_ar ? `<span class="tiny muted" style="display:block">matches “${esc(c.matched_alias)}”</span>` : ""}</span>${c.name_ar ? `<span class="ar small muted">${esc(c.name_ar)}</span>` : ""}<span class="muted small" style="margin-left:auto;text-align:right;white-space:nowrap">${esc(MKT[c.market] || c.market)} · ${esc(c.exchange_code.split("-")[1])}${c.segment && /SME/.test(c.segment) ? " SMEs" : ""}${c.listing_status && c.listing_status !== "listed" ? ` <span class="tag warn">${esc(c.listing_status)}</span>` : ""}</span></a>`).join("") : "") ||
      '<div class="grp">No matches</div>';
    box.hidden = false;
    $$("a", box).forEach(a => a.addEventListener("click", () => { box.hidden = true; $("#q").value = ""; }));
  }

  // ------------------------------------------------------------------ shared pieces
  const logoHTML = (iss, size) => iss.has_logo ? `<div class="logo" style="${size ? `width:${size}px;height:${size}px` : ""}"><img src="/api/company/${iss.id}/logo" alt="${esc(iss.name)} logo" onerror="this.parentNode.outerHTML='<div class=&quot;logo mono&quot;>${esc(initials(iss.name))}</div>'"></div>` : `<div class="logo mono" style="${size ? `width:${size}px;height:${size}px;font-size:${size / 3}px` : ""}" aria-hidden="true">${esc(initials(iss.name))}</div>`;
  const initials = (n) => (n || "?").replace(/\(.*?\)/g, "").split(/\s+/).filter(w => w && !/^(the|of|for|and|&|co\.?|company|s\.a\.e\.?)$/i.test(w)).slice(0, 2).map(w => w[0]).join("").toUpperCase();

  function indexCard(ix, minor) {
    const q = ix.latest;
    return `<a class="card icard ${minor ? "minor" : ""}" href="#/i/${ix.id}">
      <div class="row between"><div><div class="kicker">${esc(ix.exchange ? ix.exchange.short : ix.index_provider.split(",")[0])}</div><h3 style="margin-top:4px">${esc(ix.short)}</h3></div>${minor ? "" : Charts.spark(ix.spark, 110, 36)}</div>
      ${q ? `<div class="lvl">${fmt.n(q.value)}</div><div class="chg">${chgHTML(q.change, q.change_pct)}</div>` : `<div class="lvl muted">—</div><div class="small muted">No observation stored yet</div>`}
      <div class="meta"><span>${q ? esc(fmt.when(q.obs_time, TZ[ix.market])) : ""}</span><span>${q ? esc(q.provider) : ""}</span></div></a>`;
  }

  // ------------------------------------------------------------------ views
  async function viewHome() {
    const ms = await api("/markets");
    const runs = await api("/runs?limit=6");
    view.innerHTML = `<section class="hero"><div><div class="kicker">Markets · Indices · Companies</div><h1 style="margin-top:8px">Research Egypt, Saudi Arabia, the UAE and the US from one desk.</h1>
      <p>Every price, index level and financial figure on these pages is stored in a local database with its source, observation time and extraction time. Pick a market to begin.</p></div>
      <div class="small muted">${ms.map(m => `${esc(m.name)}: ${m.exchanges.reduce((a, e) => a + e.listings, 0).toLocaleString()} listed securities, ${m.with_financials} with extracted financials`).join("<br>")}</div></section>
      <div class="mkts">${ms.map(m => `<a class="card mkt" href="#/m/${m.code}"><div class="row between"><div><div class="kicker">${m.code} · ${m.currency}</div><h2 style="margin-top:6px">${esc(m.name)}</h2></div><span class="muted small">${m.refreshed ? "refreshed " + fmt.ago(m.refreshed) : "not refreshed yet"}</span></div>
        ${m.indices.filter(i => i.featured).slice(0, 4).map(i => `<div class="mrow"><b>${esc(i.short)}</b><span class="num">${i.latest ? fmt.n(i.latest.value) : "—"}</span><span class="num ${fmt.cls(i.latest && i.latest.change_pct)}" style="min-width:80px;text-align:right">${i.latest ? fmt.arrow(i.latest.change_pct) + " " + fmt.pct(i.latest.change_pct) : ""}</span></div>`).join("")}
      </a>`).join("")}</div>
      <div class="layout2 section"><div><div class="sh"><h2>Recent extraction runs</h2><span class="small muted">every run is logged with its sources and changes</span></div>
        ${runs.length ? `<table class="tbl"><tbody>${runs.map(r => `<tr class="click" data-run="${r.id}"><td style="width:90px"><span class="tag ${r.status === "done" ? "ok" : r.status === "running" ? "copper" : r.status === "partial" || r.status === "paused" ? "warn" : "bad"}">${r.status}</span></td><td><b>${esc(r.name || r.scope.replace("market:", "Market · "))}</b><div class="small muted">${esc(r.summary_text || "in progress…")}</div></td><td class="n small muted">${fmt.ago(r.started_at)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">No runs yet. Open a company and click <b>Extract Financials</b>.</div>`}</div>
        <div><div class="sh" style="display:flex;justify-content:space-between;border-bottom:2px solid var(--ink);padding-bottom:6px;margin-bottom:10px"><h2>News & announcements</h2></div><div class="news" id="homenews"></div></div></div>`;
    $$("[data-run]").forEach(tr => tr.onclick = () => runView.show(tr.dataset.run));
    newsPanel($("#homenews"), "ALL", 12);
  }

  async function newsPanel(host, market, limit, all) {
    const d = await api(`/news?market=${market}&limit=${limit || 25}${all ? "&all=1" : ""}`), items = d.items || d;
    const REL = { disclosure: ["Disclosure", "copper"], markets: ["Markets & business", ""], general: ["Business", ""], offtopic: ["Off-topic", "warn"] };
    host.innerHTML = (items.length ? `<ul>${items.map(n => `<li><a class="t" href="${esc(n.url)}" target="_blank" rel="noopener" ${hasAr(n.title) ? 'dir="rtl" lang="ar"' : ""}>${esc(n.title)}</a>
      <div class="m"><span>${esc(n.publisher)}</span><span>${n.published_at ? esc(fmt.when(n.published_at)) : "time not published"}</span><span class="tag ${n.kind === "announcement" ? "copper" : n.kind === "regulator" ? "teal" : ""}" title="${esc(n.relevance_reason || "")}">${esc(n.kind === "news" && n.relevance ? REL[n.relevance][0] : n.kind)}</span>${n.market ? `<span>${MKT[n.market] || n.market}</span>` : ""}</div></li>`).join("")}</ul>` : `<div class="empty small">No business or market news stored yet for this market.</div>`)
      + (d.hidden || all ? `<div class="tiny muted newsrule" style="margin-top:8px" title="${esc(d.rule || "")}">${all ? "Showing every item, off-topic ones included." : `${d.hidden} lifestyle, entertainment or off-topic ${d.hidden === 1 ? "item" : "items"} hidden.`} <button class="linkbtn" id="newsall">${all ? "Hide off-topic items" : "Show them"}</button></div>` : "");
    const b = host.querySelector("#newsall");
    if (b) b.onclick = () => newsPanel(host, market, limit, !all);
  }

  // ------------------------------------------------------------------ page timers (cleared on every navigation)
  const page = { timers: [], every(fn, ms) { const t = setInterval(fn, ms); this.timers.push(t); return t; }, clear() { this.timers.forEach(clearInterval); this.timers = []; } };
  const MSTATE = { open: "Open", "pre-open": "Pre-open", closed: "Closed" };
  const shortDate = (d) => d ? new Date(d.slice(0, 10) + "T00:00:00Z").toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" }) : "—";
  const decimalsFor = (v) => Math.abs(v) >= 1000 ? 2 : Math.abs(v) >= 1 ? 2 : 4;

  function clockHTML(st) {
    if (!st) return "";
    const z = st.timezone, now = new Date();
    const t = now.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: z });
    const nxt = st.state !== "open" && st.next_open ? `Next open ${new Date(st.next_open).toLocaleString("en-GB", { weekday: "short", hour: "2-digit", minute: "2-digit", timeZone: z })}` : `Session ${st.hours}`;
    return `<span class="mstate ${st.state}"><i aria-hidden="true"></i>${esc(st.label)}</span><time datetime="${esc(st.local_time)}" title="Local time, ${esc(z)}">${t}</time><span class="muted">${esc(z.split("/")[1].replace("_", " "))} · ${esc(nxt)}</span>`;
  }

  // ------------------------------------------------------------------ index band
  function sparkSVG(pts, w = 220, h = 46) {
    const ys = pts.map(p => p[1]), lo = Math.min(...ys), hi = Math.max(...ys), sp = hi - lo || 1;
    const xy = pts.map((p, i) => [i / (pts.length - 1) * (w - 4) + 2, h - 4 - (p[1] - lo) / sp * (h - 8)]);
    const d = xy.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join(" ");
    const last = xy[xy.length - 1];
    return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true"><path d="${d} L ${last[0].toFixed(1)} ${h} L 2 ${h} Z" fill="rgba(199,206,220,.10)"/><path d="${d}" fill="none" stroke="#C7CEDC" stroke-width="1.5" vector-effect="non-scaling-stroke" stroke-linejoin="round"/><circle cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="2.6" fill="#fff"/></svg>`;
  }

  function ixCard(ix) {
    const q = ix.latest, st = ix.market_status, sp = ix.spark1m;
    const dateOnly = q && /T00:00:00Z$/.test(q.obs_time);
    const when = q ? (dateOnly ? `Price date ${shortDate(q.obs_time)}` : `${q.obs_kind && /intraday|delayed/i.test(q.obs_kind) ? "Delayed" : "Close"} ${new Date(q.obs_time).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: TZ[ix.market] })}`) : "";
    const chg = q && q.change_pct != null ? q.change_pct : null;
    const label = `${ix.short}${q ? `, ${fmt.n(q.value, 2)}, ${chg == null ? "change unknown" : (chg >= 0 ? "up " : "down ") + Math.abs(chg).toFixed(2) + " percent on the previous close"}` : ", no level stored"}. Open index details and constituents.`;
    return `<a class="ix" href="#/i/${ix.id}" aria-label="${esc(label)}">
      <div class="ix-top"><span class="ix-name" title="${esc(ix.name)}">${esc(ix.short)}</span><span class="ix-ex">${esc(ix.exchange ? ix.exchange.short : ix.index_provider.split(",")[0].split("(")[0].trim())}</span></div>
      <div class="ix-lvl">${q ? fmt.n(q.value, decimalsFor(q.value)) : "—"}</div>
      <div class="ix-chg">${q ? (chg == null ? `<span class="flat">change unknown</span>` : `<span class="${fmt.cls(chg)}">${fmt.arrow(chg)} ${q.change != null ? fmt.chg(q.change, 2) : ""}</span><span class="${fmt.cls(chg)}">${fmt.pct(chg)}</span><span class="per">vs previous close</span>`) : `<span class="flat">No level stored yet</span>`}</div>
      ${sp ? `<div class="ix-spark" title="Daily closes ${esc(fmt.date(sp.from))} to ${esc(fmt.date(sp.to))}">${sparkSVG(sp.points)}<div class="lab"><span>1-month trend <b>${sp.pct >= 0 ? "+" : "−"}${Math.abs(sp.pct).toFixed(1)}%</b></span><span>${shortDate(sp.from)} – ${shortDate(sp.to)}</span></div></div>`
        : `<div class="ix-nospark">${ix.history && ix.history.n ? `Only ${ix.history.n} daily level${ix.history.n > 1 ? "s" : ""} stored - a trend needs a month` : "No daily history stored yet"}</div>`}
      <div class="ix-foot"><span>${esc(when)}${q ? " · " + esc(q.provider) : ""}</span><span>${st ? esc(MSTATE[st.state] || st.state) : ""}</span></div></a>`;
  }
  const ixMinor = (ix) => { const q = ix.latest, c = q && q.change_pct; return `<a class="ixm" href="#/i/${ix.id}"><b>${esc(ix.short)}</b><span class="num">${q ? fmt.n(q.value, 2) : "—"}</span>${c != null ? `<span class="num ${fmt.cls(c)}">${fmt.arrow(c)} ${fmt.pct(c)}</span>` : ""}</a>`; };

  // ------------------------------------------------------------------ gold, FX, IPO
  const tzWhen = (iso, tz) => iso ? (iso.length === 10 ? fmt.date(iso) : fmt.when(iso, tz)) : "—";
  const pendingNote = (what) => `<div class="small muted" style="margin-top:10px">${what} activate after the next restart of the app.</div>`;
  const refreshLine = (st, label) => {
    if (!st) return `<div class="tiny muted" style="margin-top:6px">${label}: not refreshed yet</div>`;
    const failed = st.ok === false;
    return `<div class="tiny ${failed ? "" : "muted"}" style="margin-top:6px;${failed ? "color:var(--loss)" : ""}">${failed ? `<b>Last refresh failed</b> ${esc(fmt.ago(st.last_attempt))}${st.last_success ? ` · last successful ${esc(fmt.ago(st.last_success))}` : " · no successful refresh yet"}` : `Checked ${esc(fmt.ago(st.last_success || st.last_attempt))} · ${esc(label)}`}</div>`;
  };
  const srcFails = (st) => st && st.sources ? st.sources.filter(s => !s.ok) : [];
  const KARAT_PREF = "gold.karat.";

  async function goldCard(host, code) {
    host.classList.add("snapgold");
    let g; try { g = await api(`/market/${code}/gold`); } catch (e) { host.innerHTML = `<h3 class="snap-h">Gold</h3>${pendingNote("Gold prices")}`; return; }
    const tz = TZ[code];
    let k = +(localStorage.getItem(KARAT_PREF + code) || g.default_karat);
    if (!g.karats[k]) k = g.default_karat;
    const paint = () => {
      const kk = g.karats[k] || {}, b = kk.best, cur = g.currency;
      const sel = `<div class="seg karat" role="radiogroup" aria-label="Gold purity">${Object.keys(g.karats).sort((a, b2) => b2 - a).map(x => `<button role="radio" aria-checked="${+x === k}" class="${+x === k ? "on" : ""}" data-k="${x}" title="${x} karat = ${(x / 24 * 100).toFixed(1)}% gold${+x === g.default_karat ? " (usual purity in this market)" : ""}">${x}K</button>`).join("")}</div>`;
      let body;
      if (!b) {
        const st = g.status;
        body = `<div class="snap-v muted">—</div><div class="small muted">${st && st.ok === false ? "The last refresh failed and no earlier price is stored." : "No price stored yet - the first refresh runs shortly after start-up."}</div>`;
      } else {
        const dealer = b.basis === "dealer-quote", calc = b.basis === "calculated";
        const main = dealer ? b.sell : b.value;
        const ch = b.change;
        const basis = calc ? `Calculated from spot gold and FX - indicative metal value` : dealer ? `Published dealer price · ${esc(b.provider_name.split(" (")[0])}` : `Published retail rate · ${esc(b.provider_name.split(" (")[0])}`;
        const inp = b.inputs;
        body = `<div class="basis ${calc ? "calc" : ""}" style="margin-top:12px"><i aria-hidden="true"></i>${basis}${b.stale ? ' <span class="tag warn">stale</span>' : ""}</div>
          <div class="snap-v">${fmt.n(main, main >= 1000 ? 0 : 2)}<span class="snap-u">${esc(cur)} per gram</span></div>
          <div class="small" style="color:var(--ink-2)">${dealer ? `What you pay · the dealer buys back at <b class="num">${fmt.n(b.buy, 2)}</b>` : calc ? `${k}K is ${k}/24 fine gold · no making charges, VAT or dealer margin` : `Retail rate published for ${esc(fmt.date(b.obs_time))}`}</div>
          <div class="small" style="margin-top:6px">${ch ? `<span class="${fmt.cls(ch.pct)}">${fmt.arrow(ch.pct)} ${fmt.pct(ch.pct)}</span> <span class="muted">vs ${esc(tzWhen(ch.vs_time, tz))}, same source and purity</span>`
            : `<span class="muted">No earlier price from the same source and purity to compare yet${b.note_data && b.note_data.source_change ? ` · the source itself shows ${esc(b.note_data.source_change)}` : ""}</span>`}</div>
          ${!calc ? `<div class="tiny muted" style="margin-top:4px">Making charges: ${b.making_included == null ? "not stated by the source" : b.making_included ? "included" : "excluded"} · VAT: ${b.vat_included == null ? "not stated" : b.vat_included ? "included" : "excluded"}</div>` : ""}
          ${inp ? `<details class="tiny" style="margin-top:6px"><summary>How it is calculated</summary><div class="muted" style="margin-top:4px">Spot ${fmt.n(inp.spot.usd_per_oz, 2)} USD per troy ounce (<a href="${esc(inp.spot.url)}" target="_blank" rel="noopener">${esc(inp.spot.provider)}</a>, ${esc(tzWhen(inp.spot.obs_time, tz))})${inp.fx ? ` × ${fmt.n(inp.fx.usd_to_local, 4)} ${esc(cur)} per USD (<a href="${esc(inp.fx.url)}" target="_blank" rel="noopener">${esc(inp.fx.provider)}</a>, ${esc(tzWhen(inp.fx.obs_time, tz))})` : ""} ÷ ${g.troy_ounce_g} g × ${k}/24</div></details>` : ""}
          <div class="snap-f"><span>${b.source_url ? `<a href="${esc(b.source_url)}" target="_blank" rel="noopener">${esc(b.provider_name.split(" (")[0])}</a>` : "This desk"}</span><span>${b.provider === "edahab" ? "read" : "as of"} ${esc(tzWhen(b.obs_time, tz))}</span></div>
          ${kk.all.length > 1 ? `<div class="tiny muted" style="margin-top:4px">Also stored: ${kk.all.filter(o => o.basis !== b.basis).map(o => `${esc(o.basis_label.toLowerCase())} ${fmt.n(o.sell ?? o.value, 2)}`).join(" · ")}</div>` : ""}`;
      }
      const fails = srcFails(g.status).filter(s => ({ EG: ["isagha", "edahab"], AE: ["djg"] }[code] || []).includes(s.provider));
      host.innerHTML = `<div class="row between" style="align-items:flex-start;gap:8px"><div><h3 class="snap-h">Gold</h3><div class="kicker" style="margin-top:3px">per gram in ${esc(g.currency)}</div></div>${sel}</div>${body}
        ${fails.length && b && b.basis === "calculated" ? `<div class="tiny" style="margin-top:6px;color:var(--warn)">No local published price right now (${fails.map(f => esc(f.provider)).join(", ")}): showing the calculated value.</div>` : ""}
        ${code === "SA" && b && b.basis === "calculated" ? `<div class="tiny muted" style="margin-top:6px">No reliable local retail board was found for Saudi Arabia, so the value is calculated.</div>` : ""}
        ${refreshLine(g.status, `every ${g.interval_minutes} min`)}`;
      $$(".karat button", host).forEach(btn => {
        btn.onclick = () => { k = +btn.dataset.k; localStorage.setItem(KARAT_PREF + code, k); paint(); $(`.karat [data-k="${k}"]`, host).focus(); };
        btn.onkeydown = (e) => { if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return; e.preventDefault(); const ks = Object.keys(g.karats).sort((a, b2) => b2 - a).map(Number); const i = ks.indexOf(k) + (e.key === "ArrowRight" ? 1 : -1); k = ks[(i + ks.length) % ks.length]; localStorage.setItem(KARAT_PREF + code, k); paint(); $(`.karat [data-k="${k}"]`, host).focus(); };
      });
    };
    paint();
  }

  async function fxCard(host, code) {
    host.classList.add("snapfx");
    let f; try { f = await api(`/market/${code}/fx`); } catch (e) { host.innerHTML = `<h3 class="snap-h">US dollar</h3>${pendingNote("Exchange rates")}`; return; }
    const tz = TZ[code];
    if (f.is_base) {
      host.innerHTML = `<h3 class="snap-h">US dollar</h3><div class="kicker" style="margin-top:3px">the base currency of this market</div>
        <div class="small" style="margin-top:12px;color:var(--ink-2)">US prices are quoted in dollars, so there is no local conversion. The desk's other markets, in the same direction:</div>
        <table class="tbl fxmini" style="margin-top:8px"><tbody>${f.others.map(o => `<tr><td class="small muted">1 USD =</td><td class="n"><b class="num" style="font-size:16px">${o.obs ? fmt.n(o.obs.mid, 4) : "—"}</b> ${o.quote}</td><td class="tiny muted">${o.obs ? `${esc(o.obs.rate_type === "official-buy-sell" ? "official mid" : "market rate")}, ${esc(tzWhen(o.obs.obs_time, tz))}` : "not stored yet"}</td></tr>`).join("")}</tbody></table>
        ${refreshLine(f.status, "hourly")}`;
      return;
    }
    const off = f.rates.find(r => r.rate_type === "official-buy-sell"), mkt = f.rates.find(r => r.rate_type === "market-composite");
    const main = off || mkt;
    const other = (r) => `<div class="fxrow"><div class="row between" style="gap:8px"><span class="small">${r.rate_type === "official-buy-sell" ? "Central bank official rate" : "Market rate, daily composite"}</span><b class="num" style="font-size:15px">${fmt.n(r.mid, 4)}</b></div>
      <div class="tiny muted">${r.buy != null ? `buy ${fmt.n(r.buy, 4)} · sell ${fmt.n(r.sell, 4)} · ` : ""}<a href="${esc(r.source_url)}" target="_blank" rel="noopener">${esc(r.provider_name.split(" - ")[0].split(" (")[0])}</a>, ${r.obs_time.length === 10 ? "rates for " : ""}${esc(tzWhen(r.obs_time, tz))}${r.stale ? " · stale" : ""}</div></div>`;
    host.innerHTML = `<h3 class="snap-h">US dollar</h3><div class="kicker" style="margin-top:3px">exchange rate in ${esc(MKT[code])}</div>
      ${main ? `<div class="fxdir" style="margin-top:12px">1 USD =</div><div class="snap-v" style="margin-top:2px">${fmt.n(main.mid, 4)}<span class="snap-u">${esc(f.quote)}</span></div>
        <div class="small" style="color:var(--ink-2)">${main.rate_type === "official-buy-sell" ? `Central bank official rate (published reference), mid of buy ${fmt.n(main.buy, 4)} and sell ${fmt.n(main.sell, 4)}` : "Market rate, daily composite of market sources"}</div>
        <div class="small" style="margin-top:4px">${main.change ? `<span class="${fmt.cls(main.change.pct)}">${fmt.arrow(main.change.pct)} ${fmt.pct(main.change.pct, 3)}</span> <span class="muted">vs ${esc(tzWhen(main.change.vs_time, tz))}, same source and rate type</span>` : `<span class="muted">${main.obs_time.length === 10 ? "Rates for" : "As of"} ${esc(tzWhen(main.obs_time, tz))} · no earlier rate of the same type to compare</span>`}</div>`
        : `<div class="snap-v muted">—</div><div class="small muted">No rate stored yet.</div>`}
      ${f.peg ? `<div class="fxrow"><div class="row between" style="gap:8px"><span class="small">Official peg (published reference)</span><b class="num" style="font-size:15px">${fmt.n(f.peg.rate, 4)}</b></div><div class="tiny muted">fixed since ${esc(f.peg.since)} · <a href="${esc(f.peg.url)}" target="_blank" rel="noopener">${esc(f.peg.label.split(" - ")[1] || "central bank")}</a></div></div>` : ""}
      ${f.rates.filter(r => r !== main).map(other).join("")}
      <div style="margin-top:auto">${refreshLine(f.status, "hourly")}</div>`;
  }

  const IPO_TAG = { open: "ok", upcoming: "teal", pricing: "copper", listed: "", postponed: "warn", withdrawn: "bad", cancelled: "bad" };
  async function ipoCard(host, code) {
    host.classList.add("snapipo");
    let d; try { d = await api(`/market/${code}/ipos`); } catch (e) { host.innerHTML = `<div style="padding:16px 18px"><h3 class="snap-h">IPOs</h3>${pendingNote("IPO listings")}</div>`; return; }
    const c = d.counts, open = d.items.filter(o => o.status === "open"), up = d.items.filter(o => o.status === "upcoming"), failed = d.status && d.status.ok === false;
    const cal = (iso, lbl) => iso && iso.length === 10 ? `<div class="ipo-cal" aria-hidden="true"><div class="m">${new Date(iso + "T00:00:00Z").toLocaleDateString("en-GB", { month: "short", timeZone: "UTC" })}</div><div class="d">${+iso.slice(8)}</div></div>` : `<div class="ipo-cal" aria-hidden="true"><div class="m">${lbl}</div><div class="d">?</div></div>`;
    let head;
    if (open.length) {
      const o = open[0];
      head = `<div class="row" style="gap:10px;align-items:baseline;margin-top:12px"><span class="ipo-open-n">${open.length}</span><span class="small"><b>subscription${open.length > 1 ? "s" : ""} open</b> now</span></div>
        <div class="ipo-next">${cal(o.sub_close, "Close")}<div class="small"><b>${esc(o.name)}</b><div class="muted">Subscription closes ${esc(fmt.date(o.sub_close))}${o.sub_close_time ? ` at ${esc(o.sub_close_time)}` : ""}, ${esc(d.tz.split("/")[1].replace("_", " "))} time${o.sub_close_time ? "" : " (cutoff time not published)"}</div></div></div>`;
    } else if (up.length) {
      const o = up[0], dt = code === "US" ? o.listing_date : (o.sub_open || o.listing_date);
      head = `<div class="small" style="margin-top:12px"><b>No subscription open</b> · ${up.length} upcoming</div>
        <div class="ipo-next">${cal(dt, code === "US" ? "Price" : "Next")}<div class="small"><b>${esc(o.name)}</b>${o.kind !== "IPO" ? ` <span class="tag">${esc(o.kind)}</span>` : ""}<div class="muted">${code === "US" ? `expected to price and trade ${esc(fmt.date(o.listing_date))}` : o.sub_open ? `subscription opens ${esc(fmt.date(o.sub_open))}` : o.listing_date ? `listing expected ${esc(o.listing_date.length === 7 ? new Date(o.listing_date + "-01T00:00:00Z").toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" }) : fmt.date(o.listing_date))}` : "dates not announced"}</div></div></div>`;
    } else if (failed && !d.items.length) {
      head = `<div class="small" style="margin-top:12px;color:var(--loss)"><b>The IPO sources could not be read</b></div><div class="small muted">This is not the same as no IPOs. Last successful check: ${d.status.last_success ? esc(fmt.when(d.status.last_success, TZ[code])) : "never"}.</div>`;
    } else {
      const last = d.items.find(o => o.status === "listed");
      head = `<div class="small" style="margin-top:12px"><b>No open or upcoming offerings</b> <span class="muted">as of ${esc(fmt.date(d.today))}</span></div>
        ${!last && code === "SA" ? `<div class="ipo-next" style="grid-template-columns:1fr"><div class="small"><b>Partial coverage</b><div class="muted">The Saudi Exchange and CMA calendars cannot be read automatically, so offerings are entered from issuer announcements and named reports. Recent IPO headlines are on the IPO page.</div></div></div>` : ""}
        ${last ? `<div class="ipo-next">${cal(last.listing_date, "Listed")}<div class="small"><b>${esc(last.name)}</b><div class="muted">latest listing${last.exchange_short ? " on " + esc(last.exchange_short) : ""}, ${esc(fmt.date(last.listing_date))}${last.price_final != null ? ` at ${esc(last.currency || "")} ${fmt.n(last.price_final, 2)}` : ""}</div></div></div>` : ""}`;
    }
    const cover = code === "US" ? "US calendar, refreshed automatically" : `Official documents and named reports, checked ${d.register_check ? esc(fmt.date(d.register_check.at)) : "—"}`;
    host.innerHTML = `<a class="snap-link" href="#/ipos/${code}" aria-label="IPOs in ${esc(MKT[code])}: ${open.length} subscriptions open, ${up.length} upcoming. Open the IPO page">
      <h3 class="snap-h">IPOs</h3><div class="kicker" style="margin-top:3px">offerings in ${esc(MKT[code])}</div>${head}
      <div class="row wrap" style="gap:5px;margin-top:10px">${["pricing", "listed", "withdrawn", "postponed"].filter(s => c[s]).map(s => `<span class="tag ${IPO_TAG[s]}">${c[s]} ${esc(d.labels[s].toLowerCase())}</span>`).join("")}</div>
      <div class="tiny muted" style="margin-top:8px">${esc(cover)}${failed ? ' · <span style="color:var(--loss)">last refresh failed</span>' : ""}</div>
      <div class="ipo-more"><span>Open the IPO page</span><span aria-hidden="true">›</span></div></a>`;
  }

  function exchangesSection(m) {
    if (m.exchanges.length < 2 || !Array.isArray(m.exchanges[0].indices)) return "";   // older server: section appears after the restart
    const total = m.directory_total;
    const covTag = (cv) => !cv ? '<span class="tag">no roster record</span>' : cv.status === "complete" ? '<span class="tag ok">complete roster</span>' : cv.status === "partial" ? '<span class="tag warn">partial roster</span>' : `<span class="tag bad">${esc(cv.status || "not retrieved")}</span>`;
    return `<div class="section" id="exsec"><div class="sh"><h2>Exchanges &amp; coverage</h2><span class="small muted">company directories, indices and how complete each roster is</span></div>
      <div class="excards">
        <button class="card excard on" data-exf=""><div class="kicker">All ${esc(m.code === "AE" ? "UAE" : m.name)}</div><div class="exn"><span class="num">${(total ?? m.exchanges.reduce((a, e) => a + e.listings, 0)).toLocaleString()}</span> companies</div><div class="tiny muted">every exchange; a company listed on two exchanges is counted once</div></button>
        ${m.exchanges.map(e => `<button class="card excard" data-exf="${e.code}"><div class="row between"><div class="kicker">${esc(e.short)}</div>${covTag(e.coverage)}</div>
          <div class="small" style="margin-top:3px"><b>${esc(e.name)}</b></div>
          <div class="exn"><span class="num">${e.listings.toLocaleString()}</span> companies${e.cross_listings ? ` <span class="tiny muted">(incl. ${e.cross_listings} cross-listed from another market)</span>` : ""}</div>
          ${e.indices.length ? `<div class="tiny">Indices: ${e.indices.map(i => `<a href="#/i/${i.id}" onclick="event.stopPropagation()">${esc(i.short)}</a>`).join(" · ")}</div>` : `<div class="tiny muted">No index tracked for this exchange</div>`}
          ${e.coverage && e.coverage.segments ? `<div class="tiny muted">Segments: ${e.coverage.segments.map(esc).join(", ")}</div>` : ""}
          <div class="tiny muted" style="margin-top:4px">Roster: ${e.roster_url ? `<a href="${esc(e.roster_url)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">${esc(e.roster_source || "source")}</a>` : esc(e.roster_source || "not retrieved")}${e.roster_at ? ` · ${esc(fmt.when(e.roster_at))}` : ""}</div>
          ${e.coverage && (e.coverage.note) ? `<div class="tiny muted" style="margin-top:3px">${esc(e.coverage.note)}</div>` : ""}</button>`).join("")}
      </div></div>`;
  }

  // ------------------------------------------------------------------ IPO pages
  function ipoPrice(o) {
    const c = o.currency || "";
    if (o.price_final != null) return `<b class="num">${fmt.n(o.price_final, 2)}</b> ${esc(c)}${o.price_low != null ? ` <span class="tiny muted">(range ${fmt.n(o.price_low, 2)}-${fmt.n(o.price_high, 2)})</span>` : ""}`;
    if (o.price_low != null) return o.price_low === o.price_high ? `<b class="num">${fmt.n(o.price_low, 2)}</b> ${esc(c)} <span class="tiny muted">indicative</span>` : `<b class="num">${fmt.n(o.price_low, 2)}-${fmt.n(o.price_high, 2)}</b> ${esc(c)} <span class="tiny muted">range</span>`;
    return '<span class="na">not yet published</span>';
  }
  const dstat = (o, f) => { const s = (o.dates_status || {})[f]; return s ? `<span class="tag ${s === "confirmed" ? "ok" : /tentative|differ/.test(s) ? "warn" : ""}">${esc(s)}</span>` : ""; };
  const ipoDate = (d) => !d ? '<span class="na">not announced</span>' : d.length === 7 ? esc(new Date(d + "-01T00:00:00Z").toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" })) : esc(fmt.date(d));
  const ipoWindow = (o, tz) => o.market === "US" ? '<span class="tiny muted">no public subscription window (book-built)</span>' : (o.sub_open || o.sub_close) ? `${o.sub_open ? ipoDate(o.sub_open) : '<span class="na">opening date not found</span>'} → ${ipoDate(o.sub_close)}${o.sub_close ? (o.sub_close_time ? ` ${esc(o.sub_close_time)} ${esc(tz)}` : ` <span class="tiny muted">(date only; cutoff time not published)</span>`) : ""}` : '<span class="na">not announced</span>';

  async function viewIpos(code, params) {
    code = code.toUpperCase();
    let d;
    try { d = await api(`/market/${code}/ipos`); }
    catch (e) { view.innerHTML = `<section class="hero"><div><div class="kicker"><a href="#/m/${code}">${MKT[code]}</a> · IPOs</div><h1 style="margin-top:8px">${MKT[code]} IPOs</h1></div></section><div class="note" style="margin-top:16px">The IPO pages are installed but activate after the next restart of the app - this running copy predates them. It is activated by the first restart after the current extraction has finished (START.cmd will not restart the app while an extraction is running).</div>`; return; }
    const st = params.s || "";
    const items = d.items.filter(o => !st || o.status === st || (st === "off" && ["postponed", "withdrawn", "cancelled"].includes(o.status)));
    const failed = d.status && d.status.ok === false;
    const segs = [["", "All", d.items.length], ["open", d.labels.open, d.counts.open], ["upcoming", d.labels.upcoming, d.counts.upcoming], ["pricing", d.labels.pricing, d.counts.pricing], ["listed", d.labels.listed, d.counts.listed], ["off", "Postponed / withdrawn", d.counts.postponed + d.counts.withdrawn + d.counts.cancelled]];
    const rows = items.map(o => `<a class="card ipo-row" href="#/ipo/${encodeURIComponent(o.id)}">
        ${o.has_logo ? `<div class="logo" style="width:40px;height:40px"><img src="/api/company/${o.issuer_id}/logo" alt=""></div>` : `<div class="logo mono" style="width:40px;height:40px;font-size:13px" aria-hidden="true">${esc(initials(o.name))}</div>`}
        <div class="ipo-main"><div class="row" style="gap:8px;flex-wrap:wrap"><b>${esc(o.name)}</b>${o.ticker ? `<span class="mono tiny muted">${esc(o.ticker)}</span>` : ""}<span class="tag ${IPO_TAG[o.status] || ""}">${esc(o.status_label)}</span>${o.kind !== "IPO" ? `<span class="tag">${esc(o.kind)}</span>` : ""}${o.news_since_check && o.news_since_check.length ? `<span class="tag warn" title="headlines about price, dates or listing published after the last check">news since last check</span>` : ""}</div>
          <div class="tiny muted">${esc([o.exchange_short, o.sector].filter(Boolean).join(" · ") || "exchange not stated")}</div></div>
        <div class="ipo-col"><div class="tiny muted">Price</div><div class="small">${ipoPrice(o)}</div></div>
        <div class="ipo-col hide-sm"><div class="tiny muted">${code === "US" ? "Expected / first trade" : "Subscription"}</div><div class="small">${code === "US" ? ipoDate(o.listing_date) + " " + dstat(o, "listing_date") : ipoWindow(o, d.tz)}</div></div>
        <div class="ipo-col hide-sm"><div class="tiny muted">${o.status === "listed" ? "Listed" : "Listing"}</div><div class="small">${ipoDate(o.listing_date)} ${code === "US" ? "" : dstat(o, "listing_date")}</div></div></a>`).join("");
    const emptyMsg = failed ? `<div class="note bad">The last IPO refresh failed (${esc(fmt.ago(d.status.last_attempt))}): ${esc(d.status.detail.slice(0, 300))}. This is <b>not</b> a finding of “no IPOs”${d.status.last_success ? `; the offerings below are from the last successful check, ${esc(fmt.when(d.status.last_success))}` : ""}.</div>` : "";
    view.innerHTML = `<section class="hero"><div><div class="kicker"><a href="#/m/${code}">${MKT[code]}</a> · IPOs</div><h1 style="margin-top:8px">${MKT[code]} IPOs</h1>
      <p>Initial public offerings only - rights issues, tender offers and secondary placements are excluded. Status is worked out from the published dates in ${esc(d.tz)} time.</p></div>
      <div class="small muted" style="text-align:right">${esc(d.source_kind)}<br>${d.register_check ? `Register checked ${esc(fmt.date(d.register_check.at))}<br>` : ""}${d.status ? `Last refresh ${esc(fmt.ago(d.status.last_attempt))}${failed ? ' · <b style="color:var(--loss)">failed</b>' : ""}${d.status.last_success ? ` · last successful ${esc(fmt.when(d.status.last_success, TZ[code]))}` : ""}` : "Not refreshed yet"}</div></section>
      ${emptyMsg}
      <div class="row between wrap" style="margin:16px 0 10px;gap:10px"><div class="seg" id="iposeg">${segs.map(([k, l, n]) => `<button class="${k === st ? "on" : ""}" data-s="${k}">${esc(l)} <span class="num">${n}</span></button>`).join("")}</div>
        <details class="small"><summary>How statuses are defined</summary><dl class="defs">${Object.entries(d.definitions).map(([k, v]) => `<dt>${esc(d.labels[k])}</dt><dd>${esc(v)}</dd>`).join("")}</dl></details></div>
      <div class="ipo-list">${rows || `<div class="empty">${!st && !d.items.length ? (failed ? `No offerings are stored from earlier successful checks either. Retry later; until a refresh succeeds this page cannot say whether ${MKT[code]} has any IPOs.` : `No IPO is open, upcoming or listed in the last 90 days in ${MKT[code]} according to the sources checked. This is a checked result, not a missing one - see the note below on which official sources could be read.`) : st === "open" ? `No subscription is open in ${MKT[code]} as of ${esc(fmt.date(d.today))}.` : "No offerings with this status."}${d.status && d.status.last_success ? ` Last successful check ${esc(fmt.when(d.status.last_success, TZ[code]))}.` : ""}${d.items.length && st ? ` <a href="#/ipos/${code}">Show all ${d.items.length}</a> (upcoming and recent listings).` : ""}</div>`}</div>
      ${d.register_check ? `<div class="small muted" style="margin-top:10px">${esc(d.register_check.note)}</div>` : ""}
      ${d.excluded && d.excluded.length ? `<div class="small muted" style="margin-top:6px">Not IPOs (excluded): ${d.excluded.map(e => `${e.url ? `<a href="${esc(e.url)}" target="_blank" rel="noopener">${esc(e.name)}</a>` : esc(e.name)} - ${esc(e.reason)}`).join("; ")}</div>` : ""}
      ${d.leads && d.leads.length ? `<div class="section"><div class="sh"><h2>Unverified leads</h2><span class="small muted">recent headlines mentioning IPOs in ${MKT[code]} - not offerings until confirmed by an official or named source</span></div>
        <div class="news"><ul>${d.leads.map(n => `<li><a class="t" href="${esc(n.url)}" target="_blank" rel="noopener">${esc(n.title)}</a><div class="m"><span>${esc(n.publisher || "")}</span><span>${n.published_at ? esc(fmt.when(n.published_at)) : "time not published"}</span></div></li>`).join("")}</ul></div></div>` : ""}`;
    $$("#iposeg button").forEach(b => b.onclick = () => { location.hash = `#/ipos/${code}${b.dataset.s ? "?s=" + b.dataset.s : ""}`; });
  }

  async function viewIpo(id) {
    let o;
    try { o = await api(`/ipo/${encodeURIComponent(id)}`); } catch (e) { view.innerHTML = `<div class="note bad">Offering not found (${esc(e.message)}).</div>`; return; }
    const tz = o.tz, us = o.market === "US";
    const fact = (k, v) => `<div class="ipo-fact"><div class="k">${k}</div><div class="v">${v}</div></div>`;
    view.innerHTML = `<section class="co-head">${o.has_logo ? `<div class="logo"><img src="/api/company/${o.issuer_id}/logo" alt="${esc(o.name)} logo"></div>` : `<div class="logo mono" aria-hidden="true">${esc(initials(o.name))}</div>`}
      <div class="co-names"><div class="kicker"><a href="#/m/${o.market}">${MKT[o.market]}</a> · <a href="#/ipos/${o.market}">IPOs</a></div>
        <h1 style="margin-top:6px">${esc(o.name)}</h1>
        <div class="co-ids"><span class="tag ${IPO_TAG[o.status] || ""}">${esc(o.status_label)}</span><span class="tag">${esc(o.kind)}</span>${o.ticker ? `<span class="mono"><b>${esc(o.ticker)}</b></span>` : ""}${o.exchange_short ? `<span class="sep">|</span><span>${esc(o.exchange_short)}</span>` : ""}${o.sector ? `<span class="sep">|</span><span>${esc(o.sector)}</span>` : ""}</div>
        <div class="co-desc">${o.summary ? esc(o.summary) : '<span class="muted">No business summary recorded for this offering.</span>'}</div>
        ${o.issuer_id ? `<div class="small" style="margin-top:6px"><a href="#/c/${o.issuer_id}">Company page in this desk ›</a></div>` : ""}</div></section>
      ${o.news_since_check && o.news_since_check.length ? `<div class="note" style="margin-top:14px"><b>Headlines since this entry was last checked (${esc(fmt.date(o.checked))})</b> may change its price, dates or status - confirm against the issuer or exchange:<br>${o.news_since_check.slice(0, 4).map(n => `<a href="${esc(n.url)}" target="_blank" rel="noopener">${esc(n.title)}</a> <span class="tiny muted">${esc(n.publisher || "")}, ${esc(fmt.when(n.published_at))}</span>`).join("<br>")}</div>` : ""}
      <div class="section"><div class="sh"><h2>Offering details</h2><span class="small muted">as published · dates in ${esc(tz)} time</span></div>
        <div class="ipo-facts">
          ${fact("Status", `<span class="tag ${IPO_TAG[o.status] || ""}">${esc(o.status_label)}</span><div class="tiny muted" style="margin-top:4px">${esc(o.definitions[o.status] || "")}</div>`)}
          ${fact("Intended exchange", esc(o.exchange_short ? `${o.exchange_short}` : "not stated"))}
          ${fact(o.price_final != null ? "Final offer price" : "Offer price", ipoPrice(o))}
          ${fact("Shares offered", o.shares_offered ? `<span class="num">${Number(o.shares_offered).toLocaleString()}</span>` : '<span class="na">not disclosed</span>')}
          ${fact("Offer size", o.offer_size ? `<span class="num">${fmt.big(o.offer_size, o.currency)}</span>${o.price_final == null && !us ? ' <span class="tiny muted">at range</span>' : ""}` : (o.price_low != null && o.shares_offered && o.price_final == null ? `<span class="num">${fmt.big(o.price_low * o.shares_offered, o.currency)} - ${fmt.big(o.price_high * o.shares_offered)}</span> <span class="tiny muted">at the range</span>` : '<span class="na">not disclosed</span>'))}
          ${us ? fact("Subscription window", '<span class="small">None published - US IPOs are marketed in a roadshow and priced by the underwriters the evening before trading.</span>') :
            fact("Subscription opens", `${ipoDate(o.sub_open)} ${dstat(o, "sub_open")}`) + fact("Subscription closes", `${ipoDate(o.sub_close)} ${dstat(o, "sub_close")}${o.sub_close ? `<div class="tiny muted">${o.sub_close_time ? `cutoff ${esc(o.sub_close_time)} ${esc(tz)}` : "date known; cutoff time not published"}</div>` : ""}`)}
          ${o.pricing_date ? fact("Pricing", `${ipoDate(o.pricing_date)} ${dstat(o, "pricing_date")}`) : ""}
          ${fact(us ? "First trade (listing)" : "Listing", `${ipoDate(o.listing_date)} ${dstat(o, "listing_date")}`)}
        </div>
        ${o.eligibility && o.eligibility.length ? `<h3 style="margin-top:18px">Who can subscribe</h3><ul class="small">${o.eligibility.map(e => `<li>${esc(e)}</li>`).join("")}</ul>` : (us ? "" : '<div class="small muted" style="margin-top:10px">Retail / institutional eligibility not published in the sources found.</div>')}
        ${o.notes ? `<div class="small muted" style="margin-top:10px">${esc(o.notes)}</div>` : ""}</div>
      <div class="layout2 section"><div>
        <div class="sh"><h2>Prospectus &amp; official announcements</h2></div>
        ${o.documents && o.documents.length ? `<ul class="small">${o.documents.map(x => `<li><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.label)}</a> <span class="tiny muted">${esc(x.publisher || "")}${x.date ? ", " + esc(fmt.date(x.date)) : ""}</span></li>`).join("")}</ul>` : `<div class="small muted">No prospectus or official announcement could be retrieved${o.market === "EG" ? " (egx.com.eg and fra.gov.eg block automated access)" : o.market === "SA" ? " (saudiexchange.sa and cma.gov.sa block automated access)" : ""}. Status and dates come from the sources listed below.</div>`}
        <div class="sh" style="margin-top:18px"><h2>Sources for status and dates</h2></div>
        <table class="tbl small"><tbody>${(o.sources || []).map(s => `<tr><td><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.label)}</a></td><td><span class="tag ${/exchange|regulator|issuer/.test(s.kind) ? "teal" : ""}">${esc(s.kind)}</span></td><td class="tiny muted">${s.checked ? "checked " + esc(fmt.when(s.checked)) : ""}</td></tr>`).join("")}</tbody></table></div>
        <div><div class="sh" style="display:flex;justify-content:space-between;border-bottom:2px solid var(--ink);padding-bottom:6px;margin-bottom:10px"><h2>Related news</h2><span class="small muted">${o.news.length} stories</span></div>
          <div class="news">${o.news.length ? `<ul>${o.news.map(n => `<li><a class="t" href="${esc(n.url)}" target="_blank" rel="noopener">${esc(n.title)}</a><div class="m"><span>${esc(n.publisher || "publisher not given")}</span><span>${n.published_at ? esc(fmt.when(n.published_at)) : "time not published"}</span></div></li>`).join("")}</ul>` : '<div class="empty small">No related coverage stored yet.</div>'}</div>
          <div class="tiny muted" style="margin-top:6px">Headlines found by news search, deduplicated by title; open at the publisher.</div></div></div>`;
  }

  // ------------------------------------------------------------------ price bar (independent price service)
  function priceBar(host, code, getEx, onUpdated) {
    let ps = null, jobId = null, jobTimer = null;
    const exName = (ex) => ex ? ex.split("-")[1].replace("NASDAQDUBAI", "Nasdaq Dubai") : null;
    const render = () => {
      if (!ps) { host.innerHTML = `<div class="pb-meta">Price service activates after the next restart of the app.</div>`; return; }
      const ex = getEx();
      const fr = Object.entries(ps.freshness).filter(([e]) => !ex || e === ex).map(([, v]) => v);
      const sum = (k) => fr.reduce((a, v) => a + (v[k] || 0), 0);
      const n = sum("n"), cur = sum("current"), stale = sum("stale"), miss = sum("missing");
      const j = ps.active_job, lj = ps.last_job, s = ps.settings;
      const lastTxt = lj ? `Last refresh ${fmt.ago(lj.finished_at || lj.started_at)}: ${lj.counts.priced != null ? `${lj.counts.priced.toLocaleString()} of ${lj.listings.toLocaleString()} priced in ${Math.round(lj.seconds)} s` : esc(lj.note || lj.status)}${lj.status === "failed" ? " (failed - stored prices kept)" : ""}` : "Not refreshed yet";
      const providersTxt = lj ? Object.entries(lj.providers).map(([p, v]) => `${p} ${v.requests} request${v.requests === 1 ? "" : "s"}${v.failed_requests ? `, ${v.failed_requests} failed` : ""}`).join(" · ") : "";
      host.innerHTML = `<div class="pb-fresh" aria-live="polite">
          <span><span class="big">${cur.toLocaleString()}</span> <span class="lab">current</span></span>
          <span title="From an older session than the latest one"><span class="big ${stale ? "warnnum" : ""}">${stale.toLocaleString()}</span> <span class="lab">older session</span></span>
          <span title="No price stored: no ticker resolved yet, or no provider answered"><span class="big">${miss.toLocaleString()}</span> <span class="lab">no price</span></span></div>
        <div class="pb-meta">${j ? `<span class="pb-run"><span class="spin dark" aria-hidden="true"></span>Refreshing prices · ${Math.round(j.seconds)} s</span>` : esc(lastTxt)}${providersTxt && !j ? `<span class="scope">${esc(providersTxt)}</span>` : ""}
          <span class="scope">Covers all ${n.toLocaleString()} ${ex ? exName(ex) : esc(MKT[code])} listings, whatever page or search is shown, plus index levels.</span></div>
        <div class="pb-ctl"><label class="switch" title="Every ${s.open_minutes}${code === "US" ? " (15 for the USA)" : ""} min while the exchange is open, every ${s.closed_hours} h when closed"><input type="checkbox" id="pbauto" ${s.auto ? "checked" : ""}> Auto-refresh</label>
          <button class="btn teal" id="pbgo" ${j ? "disabled" : ""}>${j ? '<span class="spin"></span> Refreshing…' : "Refresh prices"}</button></div>`;
      $("#pbgo", host).onclick = go;
      $("#pbauto", host).onchange = async (e) => { ps.settings = await api("/prices/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ auto: e.target.checked }) }); render(); };
    };
    const state = async () => { try { ps = await api(`/market/${code}/prices`); } catch { ps = null; } render(); if (ps && ps.active_job) track(ps.active_job.id); };
    const track = (id) => {
      if (jobTimer && jobId === id) return;
      jobId = id; clearInterval(jobTimer);
      jobTimer = page.every(async () => {
        let jb; try { jb = await api(`/prices/job/${id}`); } catch { return; }
        if (ps) ps.active_job = jb.status === "running" ? jb : null;
        if (jb.status !== "running") { clearInterval(jobTimer); jobTimer = null; jobId = null; await state(); onUpdated(); }
        else render();
      }, 2000);
    };
    async function go() {
      const ex = getEx();
      $("#pbgo", host).disabled = true;
      try { const r = await api(`/market/${code}/prices/refresh${ex ? "?exchange=" + ex : ""}`, { method: "POST" }); if (ps) ps.active_job = r.job; render(); track(r.job_id); }
      catch (e) { alert("Could not start the price refresh: " + e.message); render(); }
    }
    state();
    page.every(state, 60000);
    return { render, state };
  }

  // ------------------------------------------------------------------ company list (directory reconciliation)
  const INST = { equity: "shares", "equity-class": "other share classes", "depositary-receipt": "depositary receipts", preferred: "preferred", etf: "ETFs", fund: "funds", reit: "REITs", warrant: "warrants", right: "rights", unit: "units", debt: "bonds / sukuk", test: "test symbols", other: "unclassified" };
  async function rosterPanel(host, code, onSeg, onDone) {
    let d; try { d = await api(`/market/${code}/roster`); } catch { host.innerHTML = ""; return; }
    let timer = null;
    const paint = () => {
      const last = d.last, rep = last ? last.report : null, good = d.last_success;
      const exs = Object.entries(d.counts).filter(([, v]) => v.issuers || v.listings);
      const totalCo = exs.reduce((a, [, v]) => a + (v.issuers || 0), 0);
      const srcTxt = rep ? rep.sources.map(x => `${x.source}${x.ok ? "" : " (failed)"}`).join(", ") : "";
      const incomplete = [];
      if (rep) {
        rep.sources.filter(x => !x.ok && !/sme/.test(x.source)).forEach(x => incomplete.push(`${x.source} not read: ${x.error}`));
        if (code === "EG" && rep.sources.some(x => /sme/.test(x.source) && !x.ok)) incomplete.push("To import the whole SMEs market, open https://www.egx.com.eg/en/nilex.aspx in a browser and save it (Ctrl+S) into data\\inbox as EGX-SME-<date>.html");
        if (code === "AE" && !(d.coverage && d.coverage.segments)) incomplete.push("ADX: third-party lists only (ADX's own list is token-protected); segment per company unknown");
        (rep.notes || []).forEach(n => incomplete.push(n));
      }
      const segs = d.segments || [], cov = d.coverage, defs = d.count_defs || {};
      const checked = last ? `Last checked ${esc(fmt.when(last.finished_at))}${last.ok ? "" : " (check incomplete)"}` : "Not checked yet";
      const badge = cov ? (cov.complete ? '<span class="tag ok">Complete coverage</span>' : '<span class="tag warn">Partial coverage</span>') : "";
      const extra = (v) => [v.classes ? `${v.classes} additional share ${v.classes === 1 ? "line" : "lines"}` : "", v.drs ? `${v.drs} depositary receipts` : "", v.inactive ? `${v.inactive} inactive` : "", v.no_ticker ? `${v.no_ticker} without ticker` : ""].filter(Boolean).join(" · ");
      const nonCo = (v) => {
        const o = Object.entries(v.instruments_in_main_source || {}).filter(([k]) => k !== "equity").map(([k, n]) => [INST[k] || k, n]);
        Object.entries(v.instruments_sme_page || {}).filter(([k]) => k !== "equity").forEach(([k, n]) => o.push([`${INST[k] || k} (SMEs market watch)`, n]));
        return o.sort((a, b) => b[1] - a[1]).map(([k, n]) => `${n.toLocaleString()} ${k}`).join(" · ");
      };
      host.innerHTML = `<div class="rp-head"><div><b>Company list</b> ${badge} <span class="muted small">${checked}${srcTxt ? ` · sources: ${esc(srcTxt)}` : ""}</span></div>
          <div class="row" style="gap:8px">${last ? `<button class="btn sm ghost" id="rprep">Reconciliation report</button>` : ""}<button class="btn sm" id="rpgo" ${d.running ? "disabled" : ""} title="Download the exchange lists again and reconcile them with the directory (prices and financials are not touched)">${d.running ? '<span class="spin dark"></span> Checking…' : "Refresh company list"}</button></div></div>
        <div class="small muted" style="margin-top:4px">${esc(d.universe)} ${esc(d.not_companies)}</div>
        <div class="rp-grid">${exs.map(([ex, v]) => `<div><div class="small"><b>${esc(ex.split("-")[1].replace("NASDAQDUBAI", "Nasdaq Dubai").replace("NYSEAMERICAN", "NYSE American").replace("NYSEARCA", "NYSE Arca"))}</b></div>
          <div title="${esc(defs.companies || "")}"><span class="num" style="font-size:18px">${(v.issuers || 0).toLocaleString()}</span> <span class="small muted">companies</span></div>
          <div class="tiny muted" title="${esc(defs.listings || "")}">${(v.listings || 0).toLocaleString()} listings${extra(v) ? ` (${esc(extra(v))})` : ""}</div>
          ${nonCo(v) ? `<div class="tiny muted" title="${esc(defs.instruments || "")}">Not companies, on the exchange's lists: ${esc(nonCo(v))}</div>` : ""}</div>`).join("")}</div>
        ${cov && cov.segments && cov.segments.length ? `<div class="rp-cov">${cov.segments.map(x => `<span class="tag ${x.complete ? "ok" : "warn"}">${x.complete ? "complete" : "partial"}</span><span><b>${esc(x.segment)}</b> <span class="muted">${esc(x.basis)}</span></span>`).join("")}</div>` : ""}
        ${rep ? `<div class="small" style="margin-top:6px">Last check: <b>${N(rep.added)}</b> added · <b>${N(rep.updated)}</b> updated · <b>${N(rep.status_changes)}</b> confirmed status changes · <b>${N(rep.unmatched)}</b> unresolved · <b>${Object.values(rep.missing || {}).reduce((a, x) => a + N(x), 0)}</b> not confirmed by any source${rep.primaries_fixed ? ` · ${rep.primaries_fixed} companies made visible` : ""}${N(rep.share_classes_attached) ? ` · ${N(rep.share_classes_attached)} share lines attached to their company` : ""}</div>` : ""}
        ${incomplete.length ? `<div class="tiny" style="margin-top:4px;color:var(--warn)">${incomplete.map(esc).join(" · ")}</div>` : ""}
        ${Object.keys(defs).length ? `<details class="rp-defs"><summary class="muted">How these counts are defined</summary><dl>${Object.entries(defs).map(([k, v]) => `<dt>${esc(k.replace("_", " ").replace(/^./, c => c.toUpperCase()))}</dt><dd>${esc(v)}</dd>`).join("")}</dl></details>` : ""}
        ${segs.length > 1 ? `<div class="seg" id="rpseg" style="margin-top:8px;flex-wrap:wrap" role="group" aria-label="Segment"><button class="on" data-seg="">All segments ${(d.total || totalCo).toLocaleString()}</button>${segs.map(x => `<button data-seg="${esc(x.segment)}" ${x.segment === "Unclassified" ? 'title="No source states the segment of these companies"' : ""}>${esc(x.segment.split(" (")[0].replace("Not on the EGX main-market page", "Not on the main-market page"))} ${x.n.toLocaleString()}</button>`).join("")}</div>` : ""}`;
      $("#rpgo", host).onclick = async () => { await api(`/market/${code}/roster/refresh`, { method: "POST" }); d.running = true; paint(); poll(); };
      if ($("#rprep", host)) $("#rprep", host).onclick = () => rosterReport(last.id);
      $$("#rpseg button", host).forEach(b => b.onclick = () => { $$("#rpseg button", host).forEach(x => x.classList.toggle("on", x === b)); onSeg(b.dataset.seg); });
    };
    const poll = () => { clearInterval(timer); timer = page.every(async () => { const n = await api(`/market/${code}/roster`); if (!n.running) { clearInterval(timer); d = n; paint(); onDone(); } }, 3000); };
    paint();
    if (d.running) poll();
  }
  async function rosterReport(cid) {
    drawer.open('<div class="kicker">Company list</div><h3>Reconciliation report</h3>', '<div class="skel" style="width:60%"></div>');
    const c = await api(`/roster/check/${cid}`), r = c.report;
    const list = (title, rows, fmtRow, note) => rows && rows.length ? `<h3 style="margin-top:16px">${title} <span class="muted small">${rows.length}</span></h3>${note ? `<div class="tiny muted">${note}</div>` : ""}<table class="tbl small"><tbody>${rows.slice(0, 400).map(fmtRow).join("")}</tbody></table>` : "";
    $("#drawer-title").innerHTML = `<div class="kicker">Company list · ${esc(MKT[c.market] || c.market)}</div><h3>Reconciliation report</h3><div class="small muted">Check ${c.id} · ${esc(c.trigger)} · ${esc(fmt.when(c.started_at))} · ${r.seconds} s · ${c.ok ? '<span class="tag ok">completed</span>' : '<span class="tag bad">failed - directory unchanged</span>'}</div>`;
    $("#drawer-body").innerHTML = `<table class="tbl small"><thead><tr><th>Source</th><th>Kind</th><th class="n">Rows</th><th>As of</th></tr></thead><tbody>${r.sources.map(x => `<tr><td>${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.source)}</a>` : esc(x.source)}</td><td>${esc(x.kind)}</td><td class="n">${x.ok ? (x.rows || 0).toLocaleString() : '<span class="tag bad">failed</span>'}</td><td class="tiny">${esc(x.as_of || x.error || "")}</td></tr>`).join("")}</tbody></table>
      ${(r.notes || []).map(n => `<div class="note small" style="margin-top:8px">${esc(n)}</div>`).join("")}
      ${list("Added", r.added, a => `<tr><td><a href="#/c/${a.issuer_id}">${esc(a.name)}</a> <span class="mono tiny">${esc(a.ticker || a.isin || "")}</span></td><td class="tiny muted">${esc(a.exchange)}${a.segment ? " · " + esc(a.segment) : ""}</td><td class="tiny">${esc(a.why)}</td></tr>`)}
      ${list("Confirmed status changes", r.status_changes, x => `<tr><td>${esc(x.name)} <span class="mono tiny">${esc(x.ticker || "")}</span></td><td>${esc(x.to)}</td><td class="tiny muted">${esc(x.evidence)}</td></tr>`)}
      ${r.sme ? `<h3 style="margin-top:16px">SMEs market (Nile) <span class="muted small">${r.sme.official_rows} rows on the official market watch</span></h3>
        <div class="tiny muted">The EGX market watch lists the securities that traded in one session; companies without trades or suspended that day are absent, so the segment stays marked partial.</div>
        <table class="tbl small"><tbody>${r.sme.companies.map(c => `<tr><td><a href="#/c/${esc(c.issuer_id || "")}">${esc(c.name)}</a></td><td class="mono tiny">${esc(c.ticker || "")} ${esc(c.isin || "ISIN not established")}</td><td class="n tiny">close ${c.close ?? ""} · ${c.trades ?? ""} trades</td></tr>`).join("")}
        ${r.sme.rights.map(x => `<tr><td>${esc(x.name)}</td><td class="tiny">right of <a href="#/c/${esc(x.parent_issuer || "")}">${esc(x.parent)}</a></td><td class="tiny muted">instrument, not a company</td></tr>`).join("")}
        ${r.sme.tagged_not_on_page.map(x => `<tr><td>${esc(x.name)}</td><td class="mono tiny">${esc(x.ticker)}</td><td class="tiny muted">SMEs market per two current directories; did not trade in the captured session</td></tr>`).join("")}
        ${r.sme.conflicts.map(x => `<tr><td>${esc(x.name)}</td><td class="mono tiny">${esc(x.ticker)}</td><td class="tiny">${esc(x.note)}</td></tr>`).join("")}</tbody></table>` : ""}
      ${list("Share lines attached to their company", r.share_classes_attached, x => `<tr><td>${esc(x.line)} <span class="mono tiny">${esc(x.isin)}</span></td><td class="tiny">now a listing of ${esc(x.parent)} (${esc(x.parent_isin)})</td></tr>`, "USD trading lines and preferred lines are share classes of an existing company, not separate companies.")}
      ${list("Search aliases removed", r.aliases_removed, x => `<tr><td>${esc(x.alias)}</td><td class="tiny muted">${esc(x.issuer_id)} · ${esc(x.why)}</td></tr>`)}
      ${["missing ticker", "uncertain identity", "unknown segment", "not in any current directory (likely delisted)", undefined].map(cat => list(`Unresolved · ${cat || "other"}`, r.unmatched.filter(u => u.category === cat), u => `<tr><td>${esc(u.name)} <span class="mono tiny">${esc(u.ticker || u.isin || u.key || "")}${u.ticker_from_openfigi ? " · OpenFIGI " + esc(u.ticker_from_openfigi) : ""}</span></td><td class="tiny muted">${esc(u.source)} · ${esc(u.exchange)}</td><td class="tiny">${esc(u.reason)}</td></tr>`, cat === "not in any current directory (likely delisted)" ? "In a third-party list that still carries delisted securities, but in no current directory (e.g. Ezz Steel, delisted from EGX on 13 Mar 2025). Not added." : "Not added until identified.")).join("")}
      ${Object.entries(r.missing || {}).map(([ex, rows]) => list(`Not confirmed by any source this run · ${ex}`, rows, m => `<tr><td>${esc(m.name)} <span class="mono tiny">${esc(m.ticker || m.isin || "")}</span></td><td class="tiny muted">kept as listed - a missing row is not evidence of delisting</td></tr>`)).join("")}
      ${list("Tickers awaiting an ISIN check", (r.ticker_candidates || []), x => `<tr><td>${esc(x.name || "")}</td><td class="mono tiny">${esc(x.candidate || "")}</td><td class="tiny muted">${esc(x.note || "")}</td></tr>`)}
      ${list("Updated", r.updated, u => `<tr><td>${esc(u.name)} <span class="mono tiny">${esc(u.ticker || "")}</span></td><td class="tiny">${esc(u.fields.join(", "))}</td></tr>`)}`;
  }

  // ------------------------------------------------------------------ market page
  // The page shell (with skeletons sized like the real sections) is drawn at once; every section then loads on its own:
  // header + indices + exchanges (/market), directory (/directory), coverage chips (/coverage, cached server-side),
  // company list, price bar, gold / FX / IPO cards and news. A slow or failed section never holds up another one.
  // The last loaded view of each market is kept in memory, so returning to a market paints immediately and refreshes
  // in the background. Requests carry a sequence number so a late answer never overwrites a newer selection.
  const mcache = {};
  let viewTok = 0;
  const apiT = async (p, ms = 20000) => {
    const ac = new AbortController(), t = setTimeout(() => ac.abort(), ms);
    try { const r = await fetch("/api" + p, { signal: ac.signal }); if (!r.ok) throw new Error(`${r.status} ${p}`); return await r.json(); }
    catch (e) { throw new Error(e.name === "AbortError" ? `timed out after ${Math.round(ms / 1000)} s` : e.message); }
    finally { clearTimeout(t); }
  };
  const SK = (w, h, extra) => `<span class="sk" style="width:${w};height:${h}px${extra ? ";" + extra : ""}"></span>`;
  const skIndex = () => `<div class="ix ix-sk" aria-hidden="true">${SK("38%", 11)}${SK("62%", 30, "margin-top:12px")}${SK("44%", 12, "margin-top:8px")}${SK("100%", 46, "margin-top:auto")}${SK("56%", 10, "margin-top:8px")}</div>`;
  const skRows = (n) => Array.from({ length: n }, (_, i) => `<tr class="skrow" aria-hidden="true"><td>${SK(170 + (i * 37) % 120 + "px", 14)}${SK(90 + (i * 23) % 60 + "px", 10, "margin-top:6px")}</td>
      <td>${SK("44px", 13)}${SK("30px", 9, "margin-top:5px")}</td><td class="hide-sm">${SK(90 + (i * 29) % 70 + "px", 12)}</td>
      <td class="n">${SK("56px", 14, "margin-left:auto")}${SK("74px", 9, "margin:5px 0 0 auto")}</td><td class="n">${SK("54px", 14, "margin-left:auto")}${SK("36px", 9, "margin:5px 0 0 auto")}</td>
      <td class="n hide-sm">${SK("128px", 18, "margin-left:auto;border-radius:9px")}</td></tr>`).join("");
  const skNews = (n) => `<ul aria-hidden="true">${Array.from({ length: n }, (_, i) => `<li>${SK("94%", 15)}${SK(55 + (i * 13) % 35 + "%", 15, "margin-top:5px")}${SK("48%", 10, "margin-top:8px")}</li>`).join("")}</ul>`;
  const skSnap = () => `<div aria-hidden="true">${SK("36%", 15)}${SK("58%", 34, "margin-top:16px")}${SK("42%", 12, "margin-top:10px")}${SK("100%", 12, "margin-top:auto")}${SK("88%", 12, "margin-top:8px")}${SK("70%", 12, "margin-top:8px")}</div>`;
  const skChips = (n) => `<div class="seg sk-seg" aria-hidden="true">${Array.from({ length: n }, (_, i) => SK(70 + (i * 23) % 60 + "px", 16, "margin:7px 10px")).join("")}</div>`;
  const failNote = (what, msg, id) => `<div class="loadfail" role="alert"><span>${esc(what)}: ${esc(msg)}</span> <button class="btn sm" data-retry="${id}">Retry</button></div>`;
  const staleNote = (what, at, msg, id) => `<span class="stalenote" role="status" title="${esc(msg)}">Couldn't refresh ${esc(what)} - showing data loaded ${esc(fmt.ago(at))} <button class="linkbtn" data-retry="${id}">Retry</button></span>`;

  async function viewMarket(code, params) {
    params = params || {};
    const tok = ++viewTok, alive = () => tok === viewTok && document.body.contains(root);
    const C = mcache[code] || (mcache[code] = {});
    const saved = JSON.parse(sessionStorage.getItem("dir." + code) || "{}");
    const st = { q: "", ex: params.ex || saved.ex || "", cov: params.cov || "", sort: params.sort || saved.sort || "default", act: localStorage.getItem("dir.act") === "1" };
    if (/^(volume|turnover)_/.test(st.sort)) st.act = true;
    let m = C.m || null, total = m ? m.directory_total : null;
    const nIdx = m ? Math.max(1, m.indices.filter(i => i.featured).length) : 4;
    view.innerHTML = `<div id="mroot"><section class="mhead" id="mhead" aria-busy="${m ? "false" : "true"}"></section>
      <section class="pricebar" id="pricebar" aria-label="Price service">${SK("120px", 14)}${SK("min(560px,100%)", 12)}${SK("140px", 30, "border-radius:6px")}</section>
      <section aria-label="Principal indices"><div class="iband" id="iband" aria-busy="${m ? "false" : "true"}">${Array.from({ length: nIdx }, skIndex).join("")}</div>
        <div id="ixminorw"></div>
        <div class="ixnote">Daily change compares the latest level with the previous session's close; the sparkline shows one month of daily closes. Select an index for its history and constituents.</div></section>
      <div class="snap" aria-label="Gold, currency and IPOs"><div class="card snapcard" id="snapgold" aria-busy="true">${skSnap()}</div><div class="card snapcard" id="snapfx" aria-busy="true">${skSnap()}</div><div class="card snapcard" id="snapipo" aria-busy="true"><div style="padding:16px 18px;display:flex;flex-direction:column;flex:1">${skSnap()}</div></div></div>
      <div id="exsecw" style="${C.exH ? `min-height:${C.exH}px` : ""}">${C.exHTML || ""}</div>
      <div class="layout2 section" id="dirsec"><div class="dir"><div class="sh"><h2>Company directory</h2><span class="small muted" id="dircount" aria-live="polite">${SK("150px", 12, "display:inline-block;vertical-align:middle")}</span><span class="updating" id="dirupd" hidden>Updating…</span></div>
        <div class="small muted" id="mcov" style="margin:-4px 0 10px;min-height:18px">${C.cov ? coverageLine(C.cov) : SK("62%", 12)}</div>
        <div id="rosterpanel" class="rosterpanel" aria-label="Company list coverage" aria-busy="true" style="min-height:${C.rpH || 96}px">${SK("30%", 14)}${SK("80%", 11, "margin-top:10px")}${SK("64%", 11, "margin-top:6px")}</div>
        <div class="dir-tools"><input id="dirq" type="search" placeholder="Filter by name, ticker or ISIN (English or Arabic)" aria-label="Filter the directory">
          <div class="chips" role="group" aria-label="Movers and most active"><button class="chip" data-sortchip="change_desc" aria-pressed="false"><span class="up" aria-hidden="true">▲</span> Top gainers</button><button class="chip" data-sortchip="change_asc" aria-pressed="false"><span class="down" aria-hidden="true">▼</span> Top losers</button>
            <button class="chip" data-sortchip="volume_desc" aria-pressed="false" title="Current session, most shares traded first">Most active by volume</button><button class="chip" data-sortchip="turnover_desc" aria-pressed="false" title="Current session, largest traded value first (one currency)">Most active by traded value</button>
            <button class="chip" id="actcols" aria-pressed="false" title="Show the volume and traded-value columns">Activity columns</button></div>
          <div id="direxw"></div></div>
        <div id="dircovw" style="margin-bottom:10px">${C.cov ? "" : skChips(6)}</div>
        <div id="actbasis" class="actbasis small" hidden></div>
        <div id="dirfail"></div>
        <div class="card" style="max-height:760px;overflow:auto;position:relative" id="dirbox"><table class="tbl dirtbl" id="dirtbl"><thead><tr><th>Company</th><th>Ticker</th><th class="hide-sm">Sector</th><th class="n">Last price</th>
          <th class="n sortable" id="thchg" aria-sort="none"><div class="thwrap"><button class="sortbtn" id="chgsort" title="Sort by daily change">Change <span class="ind" aria-hidden="true"></span></button><button class="info" id="chginfo" aria-expanded="false" aria-controls="chgpop" aria-label="How change is calculated">i</button></div></th>
          <th class="n actcol sortable" id="thvol" aria-sort="none"><button class="sortbtn" data-sortcol="volume_desc" title="Sort by session volume (current session first)">Volume <span class="ind" aria-hidden="true">↕</span></button></th>
          <th class="n actcol sortable" id="thval" aria-sort="none"><button class="sortbtn" data-sortcol="turnover_desc" title="Sort by traded value (current session, one currency)">Traded value <span class="ind" aria-hidden="true">↕</span></button></th>
          <th class="n hide-sm">Financials</th></tr></thead><tbody id="dirbody" aria-busy="true">${skRows(12)}</tbody></table>
          <div class="pop" id="chgpop" role="dialog" aria-label="How change is calculated" hidden>
            <b>Change compares the latest available price with the previous trading session's close.</b>
            <div class="formula">Change % = (Latest price − Previous close) ÷ Previous close × 100</div>
            For example, a latest price of 110 against a previous close of 100 is <b>+10%</b>.
            <p>Delayed quotes (about 15 minutes) compare today's latest trade with the last session's close; end-of-day quotes compare that session's close with the session before it. The session date is shown under the price.</p>
            <p>The previous close is the provider's own, on the same basis as the price, so share splits do not create false moves. With no meaningful previous close (missing or zero) the change is shown as unavailable. Quotes from an older session are listed after today's movers and never lead them. Movement since the last refresh is a different figure and is never shown as change.</p></div></div>
        <div class="row between small muted" style="margin-top:8px"><span id="dirfoot"></span><span><span class="reordered" id="reord"></span> <button class="btn sm ghost" id="dirmore" hidden>Show more</button></span></div></div>
        <div><div class="sh" style="display:flex;justify-content:space-between;border-bottom:1px solid var(--rule);padding-bottom:8px;margin-bottom:10px"><h2>News &amp; announcements</h2><span class="small muted">${MKT[code]}</span></div><div class="news" id="mnews" aria-busy="true">${skNews(6)}</div></div></div></div>`;
    const root = $("#mroot");

    // ---- header, indices, exchanges (from /market; painted from memory first when available)
    let mst = C.mst || null;
    const paintHead = (err) => {
      const h = $("#mhead");
      if (!m) {
        h.innerHTML = `<div><h1 class="mtitle">${esc(MKT[code] || code)}</h1><div class="msub">${err ? "" : SK("360px", 14)}</div>${err ? failNote("Market data could not be loaded", err, "meta") : ""}</div>
          <div class="mhead-r"><div class="mclock" id="mclock">${clockHTML(mst)}</div><div class="mhead-actions">${SK("150px", 34, "border-radius:6px")}${SK("190px", 34, "border-radius:6px")}</div></div>`;
        if (err) { $("#iband").innerHTML = `<div class="ix ix-sk" style="grid-column:1/-1;min-height:0;color:#E9EDF5">Index levels could not be loaded.</div>`; $("#iband").setAttribute("aria-busy", "false"); }
        return;
      }
      h.setAttribute("aria-busy", "false");
      h.innerHTML = `<div><h1 class="mtitle">${esc(m.name)}</h1>
          <div class="msub">${m.exchanges.map(e => `<span><b>${esc(e.short)}</b> ${esc(e.name)}</span>`).join("")}<span>${total.toLocaleString()} companies · prices in ${esc(m.currency)}</span></div>
          ${err ? staleNote("market data", C.mAt, err, "meta") : ""}</div>
        <div class="mhead-r"><div class="mclock" id="mclock">${clockHTML(mst)}</div>
          <div class="mhead-actions"><button class="btn" id="mjob" title="Extract financial statements, filings, profiles and leadership for many companies, unattended">Extract Financials…</button>
            <button class="btn ghost" id="mrefresh" title="Index membership changes and news feeds for this market">Update membership &amp; news</button></div>
          <div class="tiny muted">${m.last_run ? `Membership &amp; news ${fmt.ago(m.last_run.started_at)} · <a href="#" data-run="${m.last_run.id}">details</a>` : "Membership &amp; news not checked yet"}</div></div>`;
      $("#mjob").onclick = () => openMarketJob(code, m, { q: st.q, ex: st.ex, cov: st.cov });
      $("#mrefresh").onclick = async () => { const r = await api(`/market/${code}/refresh`, { method: "POST" }); runView.show(r.run_id); activity.poll(); };
      $$("[data-run]", h).forEach(a => a.onclick = (e) => { e.preventDefault(); runView.show(a.dataset.run); });
      if (!document.querySelector("#iband .ix:focus")) {
        const featured = m.indices.filter(i => i.featured), minor = m.indices.filter(i => !i.featured);
        $("#iband").innerHTML = featured.map(ixCard).join(""); $("#iband").setAttribute("aria-busy", "false");
        $("#ixminorw").innerHTML = minor.length ? `<div class="ixminor">${minor.map(ixMinor).join("")}</div>` : "";
      }
      const exw = $("#exsecw"); exw.innerHTML = exchangesSection(m); exw.style.minHeight = ""; C.exHTML = exw.innerHTML; C.exH = exw.offsetHeight;
      $$("#exsec [data-exf]").forEach(b => b.onclick = () => { setEx(b.dataset.exf); $("#dirsec").scrollIntoView({ behavior: "smooth", block: "start" }); });
      $("#direxw").innerHTML = m.exchanges.length > 1 ? `<div class="seg" id="direx" role="group" aria-label="Exchange"><button data-ex="">All</button>${m.exchanges.map(e => `<button data-ex="${e.code}">${esc(e.short)}</button>`).join("")}</div>` : "";
      $$("#direx button").forEach(b => b.onclick = () => setEx(b.dataset.ex));
      $("#dirfoot").textContent = m.exchanges.map(e => `${e.short} main list: ${e.roster_source || "not retrieved"}${e.roster_at ? ` · company list last checked ${fmt.when(e.roster_at)}` : ""}`).join(" · ");
      paintSort(); paintCount();
    };
    const loadMeta = async () => {
      try {
        const nm = await apiT("/market/" + code);
        if (!alive()) return;
        m = C.m = nm; C.mAt = new Date().toISOString(); total = m.directory_total; paintHead();
      } catch (e) { if (alive()) paintHead(e.message); }
    };
    const loadClock = async () => { try { const p = await apiT(`/market/${code}/prices`, 10000); mst = C.mst = p.status; if (alive() && $("#mclock")) $("#mclock").innerHTML = clockHTML(mst); } catch { } };

    // ---- coverage chips (cached on the server; separate so they never hold up the page)
    const paintCov = () => {
      const cv = C.cov; if (!cv || !alive()) return;
      $("#mcov").innerHTML = coverageLine(cv);
      $("#dircovw").innerHTML = `<div class="seg" id="dircov" style="flex-wrap:wrap" role="group" aria-label="Financial coverage"><button data-cov="">All</button><button data-cov="verified" title="At least one complete statement extracted and checked">Statements checked ${cv.verified}</button><button data-cov="partial">Partial figures ${cv.partial}</button><button data-cov="incomplete">Newer filing pending ${cv.incomplete}</button><button data-cov="filings">Filings, nothing extracted ${cv.filings}</button><button data-cov="listing">Listing only ${cv.listing}</button></div>`;
      $$("#dircov button").forEach(b => b.onclick = () => { st.cov = b.dataset.cov; load(true); });
      paintSort();
    };
    const loadCov = async () => {
      try { C.cov = await apiT(`/market/${code}/coverage`, 30000); paintCov(); }
      catch (e) { if (alive() && !C.cov) { $("#dircovw").innerHTML = ""; $("#mcov").textContent = "Financial coverage counts could not be loaded."; } }
    };

    // ---- directory: server-side sort over the whole filtered set, then pagination
    let off = 0, seenOld = false, seenNone = false, seenCcy = false, since = null, needResort = false, dirSeq = 0, lastTotal = null, hasRows = false, mccy = null, actSess = null;
    const paintBasis = () => {
      const b = $("#actbasis"); if (!b) return;
      const on = /^(volume|turnover)_/.test(st.sort);
      b.hidden = !on && !st.act;
      if (b.hidden) return;
      const ss = Object.entries(actSess || {}).filter(([e]) => !st.ex || e === st.ex);
      const uniq = [...new Map(ss.map(([e, x]) => [x.session + x.state, x])).values()];
      b.innerHTML = `<b>${on ? (st.sort === "volume_desc" ? "Most active by volume" : "Most active by traded value") : "Activity columns"}</b> · ranked session ${uniq.map(x => `${esc(fmt.date(x.session))} (${x.state === "open" ? "open: running totals so far" : "totals final from " + new Date(x.final_after).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: TZ[code] })})`).join(", ") || "—"}.
        Activity from other sessions is listed after it, never ranked with it${st.sort === "turnover_desc" && mccy ? `; traded value is ranked in ${esc(mccy)} only` : ""}. Volume counts shares and traded value is money, each as published by the source. High activity is not a buy or sell recommendation.`;
    };
    const paintAct = () => { $("#dirtbl").classList.toggle("showact", st.act); const b = $("#actcols"); if (b) b.setAttribute("aria-pressed", String(st.act)); paintBasis(); };
    const persist = () => sessionStorage.setItem("dir." + code, JSON.stringify({ ex: st.ex, sort: st.sort }));
    const dirKey = () => JSON.stringify([st.q, st.ex, st.cov, st.seg || "", st.sort]);
    const quoteCells = (c) => {
      const px = c.price != null ? `<span class="v">${fmt.n(c.price, decimalsFor(c.price))}</span><span class="s">${esc(c.currency || "")} · ${c.trade_date ? shortDate(c.trade_date) : ""}${c.qstate && c.qstate.state === "delayed" ? " · " + new Date(c.obs_time).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: TZ[code] }) : c.qstate && c.qstate.state === "previous_close" ? " · prev. close" : c.stale ? " · older session" : ""}</span>` : `<span class="na" title="No price stored: ${c.ticker ? "no provider answered for this ticker yet" : "no ticker resolved yet"}">no price</span>`;
      const ch = c.change_pct != null ? `<span class="p ${fmt.cls(c.change_pct)}">${fmt.arrow(c.change_pct)} ${fmt.pct(c.change_pct)}</span><span class="a">${fmt.chg(c.change, decimalsFor(c.price || 1))}</span>`
        : c.price != null ? `<span class="na" title="No meaningful previous close (missing or zero), so the change is unavailable">unavailable</span>` : "";
      const tip = c.price != null ? `${c.qstate ? c.qstate.label + " (" + c.qstate.detail + ") · " : ""}${c.quote_type || ""} · ${c.provider}${c.obs_inferred ? " · session date only" : ` · observed ${fmt.when(c.obs_time, TZ[code])}`}${c.prev_close ? ` · previous close ${fmt.n(c.prev_close, decimalsFor(c.prev_close))}` : ""}` : "";
      return [px, ch, tip];
    };
    const actCells = (c) => {
      const when = c.activity_session ? `${shortDate(c.activity_session)} · ${c.act_current ? (c.activity_status === "final" ? "final" : "so far") : "older session"}` : "";
      const noTitle = (k) => c.price == null ? "No price observation stored" : c.activity_provider || c.provider ? `${c.activity_provider || c.provider} gives no ${k} for this listing` : "No observation";
      const vol = c.volume != null ? `<span class="v ${c.act_current ? "" : "muted"}">${vfmt(c.volume)}</span><span class="s">${esc(when)}</span>` : `<span class="na" title="${esc(noTitle("share volume"))}">—</span>`;
      const val = c.turnover != null ? `<span class="v ${c.act_current ? "" : "muted"}">${vfmt(c.turnover)}</span><span class="s">${esc(c.turnover_ccy || "")}${when ? " · " + esc(when) : ""}</span>` : `<span class="na" title="${esc(noTitle("traded value"))}">—</span>`;
      return [vol, val];
    };
    const rowHTML = (c) => { const [px, ch, tip] = quoteCells(c), [av, at] = actCells(c);
      return `<tr class="click ${c.stale ? "stale" : ""}" data-c="${c.id}" data-lid="${c.listing_id}"><td>${c.ticker ? `<button class="btn sm rowtrade" data-tr="${c.listing_id}" title="Simulated order with virtual money">Trade</button>` : ""}<a href="#/c/${c.id}"><b>${esc(c.name)}</b></a>${c.name_ar ? `<div class="ar small muted">${esc(c.name_ar)}</div>` : ""}</td>
        <td class="mono">${esc(c.ticker || "—")}<div class="tiny muted">${esc(c.exchange_code.split("-")[1].replace("NASDAQDUBAI", "Nasdaq Dubai"))}${c.segment && /SME/.test(c.segment) ? " · SMEs" : ""}</div>${c.listing_status && c.listing_status !== "listed" ? `<span class="tag warn" title="${esc(c.status_note || "")}">${esc(c.listing_status)}</span>` : ""}</td><td class="small hide-sm">${esc(c.sector || "")}</td>
        <td class="n pxcell" title="${esc(tip)}">${px}</td><td class="n chgcell">${ch}</td><td class="n actcol actcell">${av}</td><td class="n actcol actcell">${at}</td>
        <td class="n hide-sm">${c.facts ? `<span class="tag teal" title="latest period ${esc(c.fin_latest || "")}">${c.facts} figures · to ${esc((c.fin_latest || "").slice(0, 7))}</span>` : c.filings ? `<span class="tag warn">${c.filings} filings located</span>` : '<span class="na">Financials not yet extracted</span>'}</td></tr>`; };
    const divider = (c) => `<tr class="olddiv"><td colspan="8">${c.change_pct == null ? "No change available: no price yet, or no meaningful previous close" : "Older sessions: not ranked with the latest session's movers"}</td></tr>`;
    const actDivider = (txt) => `<tr class="olddiv"><td colspan="8">${txt}</td></tr>`;
    const paintSort = () => {
      const th = $("#thchg"), s = st.sort; if (!th) return;
      th.setAttribute("aria-sort", s === "change_desc" ? "descending" : s === "change_asc" ? "ascending" : "none");
      $(".ind", th).textContent = s === "change_desc" ? "▼" : s === "change_asc" ? "▲" : "↕";
      $$("[data-sortchip]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.sortchip === s)));
      [["#thvol", "volume_desc"], ["#thval", "turnover_desc"]].forEach(([id, k]) => { const h = $(id); if (h) { h.setAttribute("aria-sort", s === k ? "descending" : "none"); $(".ind", h).textContent = s === k ? "▼" : "↕"; } });
      $$("#direx button").forEach(x => x.classList.toggle("on", x.dataset.ex === st.ex));
      $$("#dircov button").forEach(x => x.classList.toggle("on", x.dataset.cov === st.cov));
      $$("#exsec [data-exf]").forEach(x => x.classList.toggle("on", x.dataset.exf === st.ex));
    };
    const filtered = () => !!(st.q || st.ex || st.cov || st.seg);
    const paintCount = () => {
      if (lastTotal == null || !$("#dircount")) return;
      const all = total ?? (filtered() ? null : lastTotal);
      $("#dircount").textContent = `${filtered() ? (all != null ? `Showing ${lastTotal.toLocaleString()} of ${all.toLocaleString()} companies` : `Showing ${lastTotal.toLocaleString()} companies`) : `${lastTotal.toLocaleString()} companies`}${st.q ? ` matching “${st.q}”` : ""}${st.seg ? ` · ${st.seg}` : ""}${st.sort === "change_desc" ? " · biggest gains first" : st.sort === "change_asc" ? " · biggest losses first" : st.sort === "volume_desc" ? " · most shares traded first" : st.sort === "turnover_desc" ? " · largest traded value first" : ""}`;
    };
    const bindRows = () => { $$("#dirbody tr[data-c]").forEach(tr => tr.onclick = (e) => { if (e.target.tagName !== "A" && !e.target.closest("button")) location.hash = "#/c/" + tr.dataset.c; });
      $$("#dirbody [data-tr]").forEach(b => b.onclick = (e) => { e.stopPropagation(); openTicket(+b.dataset.tr); }); };
    const emptyRow = (html) => `<tr class="emptyrow"><td colspan="8"><div class="empty" style="padding:28px 12px">${html}</div></td></tr>`;
    const load = async (reset, keep) => {
      const seq = ++dirSeq, key = dirKey();
      if (reset) {
        if (!hasRows && C.dir && C.dir.key === key) {            // a view of this exact selection is in memory: paint it now
          $("#dirbody").innerHTML = C.dir.html; lastTotal = C.dir.total; off = C.dir.off; hasRows = true; bindRows(); paintCount(); $("#dirmore").hidden = off >= lastTotal;
        }
        if (hasRows) { $("#dirupd").hidden = false; $("#dirbody").setAttribute("aria-busy", "true"); }
        else { $("#dirbody").innerHTML = skRows(12); $("#dirbody").setAttribute("aria-busy", "true"); }
      }
      const limit = keep ? Math.max(80, keep) : 80, from = reset ? 0 : off;
      let r;
      try { r = await apiT(`/directory?market=${code}&limit=${limit}&offset=${from}&sort=${st.sort}${st.q ? "&q=" + encodeURIComponent(st.q) : ""}${st.ex ? "&exchange=" + st.ex : ""}${st.cov ? "&coverage=" + st.cov : ""}${st.seg ? "&segment=" + encodeURIComponent(st.seg) : ""}`, 25000); }
      catch (e) {
        if (seq !== dirSeq || !alive()) return;
        $("#dirupd").hidden = true; $("#dirbody").setAttribute("aria-busy", "false");
        if (hasRows && reset && C.dir && C.dir.key === key) $("#dirfail").innerHTML = staleNote("the directory", C.dir.at, e.message, "dir");
        else if (hasRows && !reset) $("#dirfail").innerHTML = failNote("More companies could not be loaded", e.message, "more");
        else { $("#dirbody").innerHTML = emptyRow(`The directory could not be loaded (${esc(e.message)}). <button class="btn sm" data-retry="dir">Retry</button>`); hasRows = false; $("#dircount").textContent = ""; }
        bindRetry();
        return;
      }
      if (seq !== dirSeq || !alive()) return;                     // a newer selection has been requested since
      if (reset) { off = 0; seenOld = false; seenNone = false; seenCcy = false; }
      mccy = r.currency || mccy; actSess = r.activity_sessions || actSess; paintBasis();
      let html = "";
      const vkey = st.sort === "volume_desc" ? "volume" : st.sort === "turnover_desc" ? "turnover" : null;
      for (const c of r.rows) {
        if (st.sort.startsWith("change")) {
          if (!seenOld && c.stale && c.change_pct != null) { html += divider(c); seenOld = true; }
          if (!seenNone && c.change_pct == null) { html += divider(c); seenNone = true; }
        } else if (vkey) {
          if (!seenCcy && vkey === "turnover" && c.turnover != null && c.act_current && mccy && c.turnover_ccy !== mccy) { html += actDivider(`Traded value in other currencies: listed separately, not compared with ${esc(mccy)} values`); seenCcy = true; }
          if (!seenOld && c[vkey] != null && !c.act_current) { html += actDivider("Activity from an older session: not ranked with the current session"); seenOld = true; }
          if (!seenNone && c[vkey] == null) { html += actDivider(vkey === "turnover" ? "No traded value stored: the source does not publish it for these listings, or no observation yet" : "No session volume stored: no observation yet, or the source gives no volume"); seenNone = true; }
        }
        html += rowHTML(c);
      }
      if (!r.total) html = filtered() ? emptyRow(`No companies match the current filters. <button class="btn sm" id="dirclear">Clear filters</button>`)
        : emptyRow(`No companies are stored for this market yet. Use <b>Refresh company list</b> above to import the exchange's list.`);
      if (reset) $("#dirbody").innerHTML = html; else $("#dirbody").insertAdjacentHTML("beforeend", html);
      $("#dirbody").setAttribute("aria-busy", "false"); $("#dirupd").hidden = true; $("#dirfail").innerHTML = "";
      hasRows = r.total > 0; lastTotal = r.total; off = from + r.rows.length;
      if (!filtered() && total == null) total = r.total;
      paintCount(); $("#dirmore").hidden = off >= r.total;
      if (reset && r.total) C.dir = { key, html: $("#dirbody").innerHTML, total: r.total, off, at: new Date().toISOString() };
      bindRows(); paintSort();
      if (window.performance && !performance.getEntriesByName("dir-rows").length) performance.mark("dir-rows");
      const clr = $("#dirclear"); if (clr) clr.onclick = () => { st.q = ""; st.cov = ""; st.seg = ""; $("#dirq").value = ""; setEx(""); };
    };
    const bindRetry = () => { };
    root.addEventListener("click", (e) => {
      const b = e.target.closest("[data-retry]"); if (!b) return;
      const w = b.dataset.retry, box = b.closest(".loadfail,.stalenote");
      if (box) box.outerHTML = ""; else b.disabled = true;
      if (w === "dir") { load(true); if (!m) { paintHead(); loadMeta(); } } else if (w === "more") load(false); else if (w === "meta") { paintHead(); loadMeta(); }
      else if (w === "news") { $("#mnews").innerHTML = skNews(6); newsPanel($("#mnews"), code, 30).catch(er => { $("#mnews").innerHTML = failNote("News could not be loaded", er.message, "news"); }); }
    });
    const setSort = (s) => { st.sort = s; persist(); load(true); };
    const setEx = (x) => { st.ex = x; persist(); bar.render(); load(true); };
    $("#chgsort").onclick = () => setSort(st.sort === "change_desc" ? "change_asc" : st.sort === "change_asc" ? "default" : "change_desc");
    $$("[data-sortchip]").forEach(b => b.onclick = () => { const k = b.dataset.sortchip; if (/^(volume|turnover)_/.test(k) && st.sort !== k) { st.act = true; localStorage.setItem("dir.act", "1"); paintAct(); } setSort(st.sort === k ? "default" : k); });
    $$("[data-sortcol]").forEach(b => b.onclick = () => setSort(st.sort === b.dataset.sortcol ? "default" : b.dataset.sortcol));
    $("#actcols").onclick = () => { st.act = !st.act; localStorage.setItem("dir.act", st.act ? "1" : "0"); if (!st.act && /^(volume|turnover)_/.test(st.sort)) { setSort("default"); } paintAct(); };
    const pop = $("#chgpop"), ib = $("#chginfo");
    const showPop = (on) => { pop.hidden = !on; ib.setAttribute("aria-expanded", String(on)); if (on) { const r = ib.getBoundingClientRect(), br = $("#dirbox").getBoundingClientRect(); pop.style.top = (r.bottom - br.top + $("#dirbox").scrollTop + 6) + "px"; pop.style.right = "8px"; } };
    ib.onclick = (e) => { e.stopPropagation(); showPop(pop.hidden); };
    ib.onkeydown = (e) => { if (e.key === "Escape") showPop(false); };
    document.addEventListener("click", (e) => { if (alive() && !pop.hidden && !pop.contains(e.target)) showPop(false); });
    let dT; $("#dirq").oninput = (e) => { clearTimeout(dT); dT = setTimeout(() => { st.q = e.target.value.trim(); load(true); }, 180); };
    $("#dirmore").onclick = () => load(false);

    // ---- live updates: values change in place; rows re-order only when nobody is interacting with the table
    const interacting = () => $("#dirbox").matches(":hover") || $("#dirsec").contains(document.activeElement) || !pop.hidden;
    const sync = async () => {
      let d; try { d = await apiT(`/market/${code}/quotes${since ? "?since=" + encodeURIComponent(since) : ""}`, 20000); } catch { return; }
      if (!alive()) return;
      const first = !since; since = d.now;
      if (m && !document.querySelector("#iband .ix:focus") && d.indices.length) $("#iband").innerHTML = d.indices.filter(i => i.featured).map(ixCard).join("");
      if (first) return;
      let changed = 0;
      for (const q of d.quotes) {
        const tr = $(`#dirbody tr[data-lid="${q.listing_id}"]`);
        if (!tr) continue;
        const tds = tr.children, [px, ch, tip] = quoteCells({ ...q, ticker: true }), [av, at] = actCells(q);
        const actChanged = tds[5].innerHTML !== av || tds[6].innerHTML !== at;
        if (actChanged) { tds[5].innerHTML = av; tds[6].innerHTML = at; }
        if (tds[3].innerHTML !== px || tds[4].innerHTML !== ch) { tds[3].innerHTML = px; tds[4].innerHTML = ch; tds[3].title = tip; tr.classList.toggle("stale", !!q.stale); tr.classList.remove("flash"); void tr.offsetWidth; tr.classList.add("flash"); changed++; }
        else if (actChanged && /^(volume|turnover)_/.test(st.sort)) changed++;
      }
      if (changed && (st.sort.startsWith("change") || /^(volume|turnover)_/.test(st.sort))) needResort = true;
    };
    page.every(() => { if (alive() && needResort && !interacting()) { needResort = false; load(true, off); $("#reord").textContent = "Order updated with new prices"; setTimeout(() => { const e = $("#reord"); if (e) e.textContent = ""; }, 4000); } }, 2000);
    page.every(loadClock, 30000);

    // ---- start everything at once; each section replaces its own skeleton
    paintHead(); paintSort(); paintAct();
    load(true); loadMeta(); loadClock(); loadCov();
    const bar = priceBar($("#pricebar"), code, () => st.ex, () => { sync(); loadCov(); });
    rosterPanel($("#rosterpanel"), code, (seg) => { st.seg = seg; load(true); }, () => load(true)).then(() => { const rp = $("#rosterpanel"); if (rp && alive()) { rp.setAttribute("aria-busy", "false"); rp.style.minHeight = ""; C.rpH = rp.offsetHeight; } });
    sync(); page.every(sync, 20000);
    const done = (id) => () => { const e = $(id); if (e) e.setAttribute("aria-busy", "false"); };
    goldCard($("#snapgold"), code).finally(done("#snapgold")); fxCard($("#snapfx"), code).finally(done("#snapfx")); ipoCard($("#snapipo"), code).finally(done("#snapipo"));
    newsPanel($("#mnews"), code, 30).catch(e => { const n = $("#mnews"); if (n && alive()) n.innerHTML = failNote("News could not be loaded", e.message, "news"); }).finally(done("#mnews"));
    if (params.sec) setTimeout(() => { const el = document.getElementById(params.sec); if (el) el.scrollIntoView(); }, 1200);
  }

  async function viewIndex(id, range) {
    range = range || "1Y";
    const ix = await api(`/index/${id}?range=${range}`);
    const q = ix.latest, mem = ix.membership;
    const nominal = ix.nominal_constituents;
    const memNote = !mem ? `<div class="note">No constituent list from a provider-published source is stored for ${esc(ix.short)}.
        ${ix.market === "SA" ? "The Saudi Exchange's index constituent files are not reachable for automated download from this desk (saudiexchange.sa answers 'Access Denied' to scripted requests)." : ix.market === "AE" ? (ix.id === "FADGI" ? "FTSE Russell publishes ADX index constituents for licensees; ADX's own API requires a website-issued token. No permitted public file was found." : "DFM does not publish a downloadable constituent file for this index.") : id === "DJIA" ? "S&P Dow Jones Indices blocks automated access to its pages; no secondary table was parsed for the Dow." : "No permitted source has been registered."}
        Membership is <b>not</b> inferred from the exchange directory.</div>` : "";
    view.innerHTML = `<section class="idx-head"><div><div class="kicker"><a href="#/m/${ix.market}">${MKT[ix.market]}</a> · Index</div><h1 style="margin-top:8px">${esc(ix.name)}</h1>
      <div class="co-ids"><span><b>Provider</b> ${esc(ix.index_provider)}</span>${ix.exchange ? `<span class="sep">|</span><span><b>Exchange</b> ${esc(ix.exchange.name)}</span>` : ""}<span class="sep">|</span><span><b>Weighting</b> ${esc(ix.weighting || "not documented")}</span>${nominal ? `<span class="sep">|</span><span><b>Constituents</b> ${nominal}</span>` : ""}</div>
      <p class="co-desc">${esc(ix.description || "")} ${ix.methodology_url ? `<a class="small" href="${esc(ix.methodology_url)}" target="_blank" rel="noopener">Methodology / provider page ↗</a>` : ""}</p></div>
      <div class="pricebox">${q ? `<div class="px">${fmt.n(q.value)}</div><div class="pchg">${chgHTML(q.change, q.change_pct)}</div><div class="pmeta">Observed ${esc(fmt.when(q.obs_time, TZ[ix.market]))} · ${esc(q.obs_kind || "")} · source: ${q.source_url ? `<a href="${esc(q.source_url)}" target="_blank" rel="noopener">${esc(q.provider)}</a>` : esc(q.provider)}</div>` : `<div class="px muted">—</div><div class="pmeta">No level stored yet. Use “Refresh market data” on the ${MKT[ix.market]} page.</div>`}</div></section>
      <div class="section"><div class="chart-bar"><div class="perf">${["1M", "3M", "YTD", "1Y", "3Y", "5Y"].map(k => `<div><div class="t">${k}</div><div class="v ${fmt.cls(ix.performance[k])}">${ix.performance[k] != null ? fmt.pct(ix.performance[k], 1) : "—"}</div></div>`).join("")}</div>
        <div class="seg" id="rng">${["1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "MAX"].map(r => `<button class="${r === range ? "on" : ""}" data-r="${r}">${r}</button>`).join("")}</div></div>
        <div class="card card-b"><div id="ichart"></div>
        <div class="small muted" style="margin-top:8px">Level history stored: ${ix.level_sources.map(s => `<b>${esc(s.provider)}</b> ${s.n} daily levels ${fmt.date(s.first)} → ${fmt.date(s.last)}${s.url ? ` (<a href="${esc(s.url)}" target="_blank" rel="noopener">source</a>)` : ""}`).join(" · ") || "none"}.
        ${ix.history && ix.history.n < 60 ? ` <span class="tag warn">Partial history</span> The licensed long history for ${esc(ix.short)} is not available from the reachable providers (Yahoo returns only the latest bar for this series); the series grows with each stored daily observation.` : ""}</div></div></div>
      <div class="section"><div class="sh"><h2>Constituents</h2><span class="small muted">${mem ? (mem.kind === "snapshot" ? `snapshot as of ${fmt.date(mem.as_of)}` : `from dated review notices, ${fmt.date(mem.first)} → ${fmt.date(mem.as_of)}`) : "not available"}</span></div>
        ${memNote}
        ${mem ? membershipHTML(ix, mem) : ""}</div>`;
    const lv = ix.levels.map(l => [l.d, l.c]);
    Charts.lineChart($("#ichart"), [{ name: ix.short, points: lv, color: "#1E6B67" }], { height: 320, label: ix.name + " history" });
    $$("#rng button").forEach(b => b.onclick = () => { location.hash = `#/i/${id}?range=${b.dataset.r}`; });
    if (mem) wireMembership(ix, mem);
  }

  function membershipHTML(ix, mem) {
    const n = mem.current.length, nominal = ix.nominal_constituents;
    const partial = mem.kind === "events" && nominal && n < nominal;
    return `<div class="memgrid">
      <div>${mem.kind === "events" ? `<section class="memcov" aria-label="Membership coverage">
          <div class="memcov-head"><b>${n}${nominal ? ` of ${nominal}` : ""} constituents confirmed</b>${nominal ? `<span class="small muted">${Math.round(n / nominal * 100)}% · from official review notices</span>` : ""}</div>
          ${nominal ? `<div class="coverage-bar" role="progressbar" aria-label="Constituents confirmed" aria-valuemin="0" aria-valuemax="${nominal}" aria-valuenow="${n}" aria-valuetext="${n} of ${nominal}"><span style="width:${Math.min(100, n / nominal * 100)}%"></span></div>` : ""}
          <p class="small">${partial ? `Only members named in the dated notices are listed; the other ${nominal - n} are not guessed.` : "Every current member is named in the dated notices."} ${ix.weighting ? esc(ix.weighting.replace(/\.\s*$/, "")) + (/Equal/i.test(ix.weighting) ? ` - each member's target weight at rebalance is 1/${nominal}.` : ". Weights are not published in the notices.") : ""}</p>
          <details class="memcov-more"><summary>About this coverage</summary><div class="small">
            <p>Membership comes from the official review notices listed alongside: a company counts as a current member only if the latest notice that mentions it added it to this index.</p>
            ${partial ? `<p>The remaining ${nominal - n} members joined before ${fmt.date(mem.first)} and have not changed since, so they do not appear in these notices. They are <b>not</b> guessed from the exchange directory.</p>` : ""}
            ${nominal ? `<p>Membership coverage: ${n} / ${nominal} (${Math.round(n / nominal * 100)}%).</p>` : ""}</div></details></section>` :
        `<div class="note small" style="margin-bottom:10px"><b>Secondary source.</b> ${n} constituents from a dated table (${esc(mem.documents[0].label)}), matched to listings by SEC CIK. Weights are not published there.</div>`}
        <input id="memq" type="search" placeholder="Search constituents" style="width:100%;padding:8px 10px;border:1px solid var(--rule);border-radius:4px;background:var(--card);font:inherit;margin-bottom:8px">
        ${constituentActivityHTML(ix)}
        <div class="card" style="max-height:640px;overflow:auto"><table class="tbl"><thead><tr><th>Company</th><th>Ticker</th><th>${mem.kind === "events" ? "Member since (notice)" : "As of"}</th><th class="n">Last price</th><th class="n">Change</th><th class="n hide-sm" title="The constituent's own session volume (shares), as published by its source">Volume</th><th class="n hide-sm" title="The constituent's own traded value, as published by its source">Traded value</th><th class="n hide-sm">Financials</th></tr></thead>
        <tbody id="membody">${mem.current.map(c => `<tr class="${c.issuer_id ? "click" : ""}" data-c="${c.issuer_id || ""}" data-s="${esc((c.name + " " + (c.ticker || "") + " " + c.name_in_source).toLowerCase())}">
          <td>${c.issuer_id ? `<a href="#/c/${c.issuer_id}"><b>${esc(c.name)}</b></a>` : `<b>${esc(c.name_in_source)}</b> <span class="tag warn" title="${esc(c.match)}">not matched to a listing</span>`}${c.name_ar ? `<div class="ar small muted">${esc(c.name_ar)}</div>` : ""}${c.name_in_source !== c.name && c.issuer_id ? `<div class="tiny muted" title="${esc(c.match)}">in notice: ${esc(c.name_in_source)}</div>` : ""}</td>
          <td class="mono">${esc(c.ticker || "—")}</td><td class="small">${fmt.date(c.last_date)}${c.history.length > 1 ? `<div class="tiny muted">${c.history.map(h => `${h.action} ${h.date}`).join(" · ")}</div>` : ""}${c.history[0].note ? `<div class="tiny muted">${esc(c.history[0].note)}</div>` : ""}</td>
          <td class="n">${c.price != null ? fmt.n(c.price) : '<span class="na">not retrieved</span>'}${c.trade_date ? `<div class="tiny muted">${fmt.date(c.trade_date)}</div>` : ""}</td><td class="n">${c.change_pct != null ? `<span class="${fmt.cls(c.change_pct)}">${fmt.arrow(c.change_pct)} ${fmt.pct(c.change_pct)}</span>` : ""}</td>
          <td class="n hide-sm">${c.volume != null ? `${vfmt(c.volume)}<div class="tiny muted">${shortDate(c.activity_session)}</div>` : '<span class="na">—</span>'}</td>
          <td class="n hide-sm">${c.turnover != null ? `${vfmt(c.turnover)}<div class="tiny muted">${esc(c.turnover_ccy || "")}</div>` : '<span class="na" title="not published by this constituent\'s source">—</span>'}</td>
          <td class="n hide-sm">${c.facts ? `<span class="tag teal">${c.facts}</span>` : '<span class="na">—</span>'}</td></tr>`).join("")}</tbody></table></div>
        ${mem.former.length ? `<details style="margin-top:12px"><summary class="small"><b>${mem.former.length} former constituents</b> removed in these notices</summary><table class="tbl small" style="margin-top:6px"><tbody>${mem.former.map(c => `<tr><td>${c.issuer_id ? `<a href="#/c/${c.issuer_id}">${esc(c.name)}</a>` : esc(c.name_in_source)}</td><td class="small muted">${c.history.map(h => `${h.action} ${h.date}`).join(" · ")}</td></tr>`).join("")}</tbody></table></details>` : ""}
      </div>
      <div><div class="card"><div class="card-h"><h3>Membership sources</h3></div><div class="card-b small">${mem.documents.map(d => `<div style="padding:8px 0;border-bottom:1px solid var(--rule-2)"><b>Effective ${fmt.date(d.effective)}</b>${d.announced ? ` · announced ${fmt.date(d.announced)}` : ""}<div><a href="${esc(d.url)}" target="_blank" rel="noopener">${esc(d.label)}</a></div></div>`).join("")}
        <div class="muted" style="margin-top:8px">Index levels and membership come from different sources and dates: levels from ${esc((ix.level_sources || []).map(s => s.provider).join(", ") || "—")}, membership from the documents above.</div></div></div></div></div>`;
  }
  // An index has no traded shares of its own. This is a sum calculated here from each constituent's own observation,
  // shown only with a published constituent list and with the share of members it covers.
  function constituentActivityHTML(ix) {
    const a = ix.constituent_activity;
    if (!a || !a.with_value) return "";
    const known = a.listed_members, nom = a.nominal;
    return `<div class="note small cact" role="note"><b>Constituent traded value (calculated) · ${esc(fmt.date(a.session))}</b>
      <div class="cact-v num">${esc(a.currency || "")} ${vfmt(a.turnover)}</div>
      <div>Sum of the traded value of the <b>${a.with_value}</b> listed constituent${a.with_value > 1 ? "s" : ""} with an observation for this session${a.final ? " (final session totals)" : " (some totals are still running)"}, from ${esc(a.providers.join(", ") || "their sources")}.
      ${a.membership_complete ? "" : `Membership is incomplete: ${known}${nom ? ` of ${nom}` : ""} constituents are known, so this understates the index's full activity.`}
      ${known > a.with_value ? `${known - a.with_value} known constituent${known - a.with_value > 1 ? "s have" : " has"} no observation for this session and ${known - a.with_value > 1 ? "are" : "is"} left out. ` : ""}
      It is not a figure published by ${esc(ix.index_provider || "the index provider")}; share volumes of different companies are not added, and indices that overlap are not summed into a market total.</div></div>`;
  }
  function wireMembership() {
    $("#memq").oninput = (e) => { const v = e.target.value.toLowerCase(); $$("#membody tr").forEach(tr => tr.hidden = v && !tr.dataset.s.includes(v)); };
    $$("#membody tr[data-c]").forEach(tr => { if (tr.dataset.c) tr.onclick = (e) => { if (e.target.tagName !== "A") location.hash = "#/c/" + tr.dataset.c; }; });
  }

  // ------------------------------------------------------------------ company
  // ------------------------------------------------------------------ KPI cards
  const KPI_SLOTS = {
    operating: [["rev", "Revenue"], ["np", "Net profit to shareholders"], ["opm", "Operating margin"], ["cfo", "Operating cash flow"]],
    bank: [["np", "Net profit to shareholders"], ["nii", "Net interest income"], ["assets", "Total assets"], ["eq", "Shareholders' equity"]],
  };
  // compact amount split into parts, so the currency and the unit are typeset apart from the figure
  function kpiParts(v) {
    const a = Math.abs(v);
    const [d, u] = a >= 1e12 ? [1e12, "tn"] : a >= 1e9 ? [1e9, "bn"] : a >= 1e6 ? [1e6, "m"] : a >= 1e3 ? [1e3, "k"] : [1, ""];
    const x = a / d;
    const num = x.toLocaleString("en-US", { minimumFractionDigits: x >= 100 ? 0 : x >= 10 ? 1 : 2, maximumFractionDigits: x >= 100 ? 0 : x >= 10 ? 1 : 2 });
    return { sign: v < 0 ? "−" : "", num, unit: u };
  }
  const qLabel = (pe) => `Q${Math.ceil(+pe.slice(5, 7) / 3)} ${pe.slice(0, 4)}`;
  function kpiPeriod(p) {
    if (!p) return p;
    const m = /^Q to (\d{4}-\d\d)-\d\d$/.exec(p);
    if (m) return qLabel(m[1]);
    const a = /^at (\d{4}-\d\d-\d\d)$/.exec(p);
    return a ? "at " + fmt.date(a[1]) : p;
  }
  function kpiCard(c, per) {
    if (c.period && /^Q to /.test(c.period) && c.prior_period && /^3M /.test(c.prior_period)) c = { ...c, prior_period: qLabel((+c.period_end.slice(0, 4) - 1) + c.period_end.slice(4)) };
    c = { ...c, period: kpiPeriod(c.period) };
    if (c.missing) return `<div class="card kpi kpi-empty" aria-label="${esc(c.label)}: not available"><div class="kpi-top"><span class="k">${esc(c.label)}</span><span class="kpi-per">${esc(per)}</span></div>
      <div class="v"><span class="kpi-num muted">—</span></div><div class="kpi-chg"><span class="muted">Not in the stored filings for this period</span></div><div class="s"><a href="#" class="kpi-why" onclick="event.preventDefault();window.__openData&&window.__openData('covsec-s')">Why? See coverage ›</a></div></div>`;
    const pct = c.kind === "pct";
    let valueHTML, full;
    if (pct) { valueHTML = `<span class="kpi-num ${c.value < 0 ? "neg" : ""}">${c.value < 0 ? "−" : ""}${fmt.n(Math.abs(c.value), 1)}</span><span class="kpi-unit">%</span>`; full = fmt.n(c.value, 2) + "%"; }
    else { const p = kpiParts(c.value); valueHTML = `<span class="kpi-cur">${esc(c.currency || "")}</span><span class="kpi-num ${c.value < 0 ? "neg" : ""}">${p.sign}${p.num}</span><span class="kpi-unit">${p.unit}</span>`; full = `${c.currency || ""} ${Number(c.value).toLocaleString("en-US", { maximumFractionDigits: 0 })}`; }
    let chg;
    if (c.prior == null) chg = `<span class="muted">No comparable prior period stored</span>`;
    else if (pct) { const dpp = c.value - c.prior; chg = `<span class="chgpill ${fmt.cls(dpp)}" aria-label="${dpp >= 0 ? "up" : "down"} ${Math.abs(dpp).toFixed(1)} percentage points">${fmt.arrow(dpp)} ${fmt.chg(dpp, 1)} pp</span><span class="kpi-vs">vs ${esc(c.prior_period)} (${fmt.n(c.prior, 1)}%)</span>`; }
    else if (c.change_pct != null) chg = `<span class="chgpill ${fmt.cls(c.change_pct)}" aria-label="${c.change_pct >= 0 ? "up" : "down"} ${Math.abs(c.change_pct).toFixed(1)} percent">${fmt.arrow(c.change_pct)} ${fmt.pct(c.change_pct, 1)}</span><span class="kpi-vs">vs ${esc(c.prior_period)} (${fmt.big(c.prior)})</span>`;
    else chg = `<span class="chgpill flat" title="a percentage change is not meaningful when the earlier value is zero or negative">n/m</span><span class="kpi-vs">vs ${esc(c.prior_period)} (${fmt.big(c.prior)}) · change ${fmt.big(c.value - c.prior)}</span>`;
    const trace = c.fact_id ? `<span class="kpi-trace">Trace ›</span>` : c.url ? `<a class="kpi-trace" href="${esc(c.url)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">Source ›</a>` : "";
    const src = c.method ? esc(c.method) : `${c.definition ? esc(c.definition) + " · " : ""}${esc(c.source || "")}${c.page ? " · p." + c.page : ""}`;
    return `<div class="card kpi${c.fact_id ? " kpi-click" : ""}" ${c.fact_id ? `data-fact="${c.fact_id}" role="button" tabindex="0" aria-label="${esc(c.label)} ${esc(full)}, ${esc(c.period || per)}. Trace to source"` : ""}>
      <div class="kpi-top"><span class="k">${esc(c.label)}</span><span class="kpi-per">${esc(c.period || per)}</span></div>
      <div class="v" title="${esc(full)}">${valueHTML}</div>
      <div class="kpi-chg">${chg}</div>
      <div class="s"><span class="kpi-src" title="${src}">${src || "&nbsp;"}</span>${trace}</div></div>`;
  }

  async function viewCompany(id, params) {
    const d = await api("/company/" + id);
    const iss = d.issuer, l = d.listings[0], q = d.quote, cov = d.coverage;
    const tz = TZ[iss.market];
    const kp = d.kpis;
    const running = d.active_run;
    const delay = q ? (q.delay || "delayed") : null;
    const desc = iss.description;
    const ds = iss.description_source;
    const qs = q && q.state ? q.state : null;
    const QSC = { live: "ok", delayed: "ok", session_close: "teal", previous_close: "warn", stale: "bad", unavailable: "bad" };
    const qtLabel = q ? (q.obs_inferred ? `Session ${fmt.date(q.trade_date)} · the source gives the session date only` : `Session ${fmt.date(q.trade_date)} · source time ${fmt.when(q.obs_time, tz)}`) : "";
    const checkLine = q && q.checked_at ? (/^newer observation/.test(q.check_result || "") ? `Checked ${fmt.ago(q.checked_at)}: newer observation stored`
      : /^no newer/.test(q.check_result || "") ? `Checked ${fmt.ago(q.checked_at)}. Latest available from this source remains ${q.obs_inferred ? "the close of " + fmt.date(q.trade_date) : fmt.when(q.obs_time, tz)}${/failed/.test(q.check_result) ? " (a provider failed this time - hover for details)" : ""}`
      : `Checked ${fmt.ago(q.checked_at)}. No source returned a newer observation${/failed/.test(q.check_result || "") ? " (a provider failed)" : ""}; latest available remains ${q.obs_inferred ? "the close of " + fmt.date(q.trade_date) : fmt.when(q.obs_time, tz)} from ${q.provider}`) : "";
    const pxBlock = q ? `<div class="kicker">${esc(l.exchange_short)} ${esc(l.ticker || "")} · last price</div>
      <div class="px">${fmt.n(q.price, decimalsFor(q.price))}<small>${esc(q.currency)}</small></div>
      <div class="pchg">${q.change_pct != null ? chgHTML(q.change, q.change_pct) : '<span class="muted small">change unavailable (no meaningful previous close)</span>'} <span class="small muted" style="font-family:var(--sans)">vs previous close ${q.prev_close != null ? fmt.n(q.prev_close, decimalsFor(q.prev_close)) : "—"}</span></div>
      <div class="pmeta"><span class="qtype">${qs ? `<span class="tag ${QSC[qs.state] || ""}" title="${esc(qs.detail)}">${esc(qs.label)}</span> ` : ""}${esc(qtLabel)}</span></div>
      <div class="pmeta">${esc(q.quote_type || "")} · ${q.source_url ? `<a href="${esc(q.source_url)}" target="_blank" rel="noopener">${esc(q.provider)}</a>` : esc(q.provider)} · retrieved ${esc(fmt.when(q.retrieved_at, tz))}</div>
      ${checkLine ? `<div class="pmeta" id="pxcheck" title="${esc(q.check_result || "")}">${esc(checkLine)}</div>` : ""}
      ${qs && qs.state === "previous_close" ? `<div class="pmeta" style="color:var(--warn)">${esc(qs.detail)}</div>` : ""}
      ${d.market_cap ? `<div class="pmeta">Market cap <b class="num">${fmt.big(d.market_cap.value, d.market_cap.currency)}</b> <span title="${esc(d.market_cap.source || "")}">(${esc(d.market_cap.method)})</span></div>` : ""}` :
      `<div class="kicker">Price</div><div class="px muted">—</div><div class="pmeta">${d.last_bar ? `Last stored close ${fmt.n(d.last_bar.close)} on ${fmt.date(d.last_bar.d)} (${esc(d.last_bar.provider)})` : l && l.ticker ? "No price stored yet - refresh the price below." : "No ticker resolved yet - Extract Financials resolves it from the issuer's own pages; prices follow automatically."}</div>`;
    d.rejected_quotes = d.rejected_quotes.filter(r => !q || !r.trade_date || r.trade_date >= (q.trade_date || ""));   // only rejections that bear on the current price
    const rej = d.rejected_quotes.length ? `<div class="pmeta"><span class="tag warn">validation</span> ${d.rejected_quotes.map(r => `${esc(r.provider)} quote ${fmt.n(r.price)} rejected: ${esc(r.reject_reason)}`).join("; ")}</div>` : "";
    view.innerHTML = `<section class="co-head">${logoHTML(iss)}
      <div class="co-names"><div class="kicker"><a href="#/m/${iss.market}">${MKT[iss.market]}</a>${d.memberships.filter(m => m.last_action !== "remove").map(m => ` · <a href="#/i/${m.index_id}">${esc(m.short)}</a>`).join("")}</div>
        <h1 style="margin-top:6px">${esc(iss.name)}</h1>${iss.name_ar ? `<span class="ar" lang="ar">${esc(iss.name_ar)}</span>` : ""}
        <div class="co-ids"><span class="mono"><b>${esc(l ? l.ticker || "no ticker" : "")}</b></span><span class="sep">|</span><span>${esc(l ? l.exchange_name : "")}</span>${l && l.isin ? `<span class="sep">|</span><span class="mono small">ISIN ${esc(l.isin)}</span>` : ""}${iss.sector ? `<span class="sep">|</span><span>${esc(iss.sector)}</span>` : ""}${iss.industry ? `<span class="sep">|</span><span class="small">${esc(iss.industry)}</span>` : ""}<span class="tag">${esc(iss.kind)}</span>${iss.reporting_currency && l && iss.reporting_currency !== l.currency ? `<span class="tag copper">reports in ${esc(iss.reporting_currency)}</span>` : ""}</div>
        <div class="co-desc">${desc ? esc(desc.length > 520 ? desc.slice(0, 520).replace(/\s\S*$/, "") + "…" : desc) + (ds ? ` <span class="src">- ${esc(ds.provider === "manual" ? "saved analysis (hand-written)" : ds.label)}${ds.url ? `, <a href="${esc(ds.url)}" target="_blank" rel="noopener">source</a>` : ""}</span>` : "") : `<span class="muted">No business description stored yet.</span>`}</div>
        ${iss.website ? `<div class="small" style="margin-top:6px"><a href="${esc(iss.website.startsWith("http") ? iss.website : "https://" + iss.website)}" target="_blank" rel="noopener">${esc(iss.website)} ↗</a>${iss.employees ? ` · ${iss.employees.toLocaleString()} employees` : ""}${iss.founded ? ` · founded ${esc(iss.founded)}` : ""}</div>` : ""}</div>
      <div class="pricebox">${pxBlock}${rej}
        <div class="simhold" id="simhold"></div>
        <div class="actions"><button class="btn sm" id="tradebtn" ${l && l.ticker ? "" : "disabled"} title="Simulated order with virtual money">Trade</button><button class="btn ghost sm" id="pxbtn" ${l && l.ticker ? "" : "disabled"} title="Refresh this company's price now (prices also refresh automatically)">Refresh price</button>
          <button class="btn primary" id="xbtn" title="Statements, filings, company profile and leadership${iss.market === "EG" ? ", plus research cross-checks from trusted Arabic and English sources" : ""}. Prices are refreshed separately.">${running ? '<span class="spin"></span> Extraction running - view progress' : "Extract Financials"}</button>
          <button class="btn" id="cmpadd">${cmp.has(id) ? "✓ In comparison" : "+ Compare"}</button></div>
        <div class="xscope small" title="What Extract Financials should read: the latest annual and interim reports, or every annual and interim report in a range of years">
          Scope <select id="xscope"><option value="latest">Latest reports</option><option value="range">Historical range…</option></select>
          <span id="xrange" hidden>from <select id="xfrom">${[...Array(12)].map((_, i) => new Date().getFullYear() - i).map(y => `<option ${y === new Date().getFullYear() - 2 ? "selected" : ""}>${y}</option>`).join("")}</select>
          to <select id="xto">${[...Array(12)].map((_, i) => new Date().getFullYear() - i).map(y => `<option>${y}</option>`).join("")}</select></span></div>
        <div class="tiny muted" title="${esc([...new Set(d.plan.filter(p => p.provider).map(p => p.label.split("·").pop().trim()))].join("; "))}">Reads ${d.plan.filter(p => p.provider && p.stage !== "save").length} sources: filings, statements, profile and leadership${iss.market === "EG" ? ", plus research cross-checks" : ""}</div></div></section>
      <nav class="tabs" role="tablist" aria-label="Company sections"><button role="tab" id="tb-over" aria-controls="tab-over" aria-selected="true">Overview</button><button role="tab" id="tb-data" aria-controls="tab-data" aria-selected="false" tabindex="-1">Data &amp; sources<span class="cnt" id="datacnt" hidden></span></button></nav>
      <div id="tab-over" role="tabpanel" aria-labelledby="tb-over">
      <div class="section" id="kpis"></div>
      <div class="section" id="actsec" aria-labelledby="acth"><div class="sh"><h2 id="acth">Trading activity</h2><span class="small muted" id="actnote">shares traded, traded value and trades in the latest session · from the price service</span></div>
        <div id="actbody" aria-busy="true"><div class="acts">${[0, 1, 2, 3, 4].map(() => `<div class="act">${SK("60%", 10)}${SK("70%", 22, "margin-top:12px")}${SK("80%", 10, "margin-top:10px")}</div>`).join("")}</div></div></div>
      <div class="section"><div class="sh"><h2>Price history</h2><span class="small muted" id="pxnote"></span></div>
        <div class="chart-bar"><div class="legend" id="pxlegend"></div><div class="pxctl"><button class="btn sm ghost" id="pxzoom" hidden title="Show the whole range again (or double-click the chart)">Reset zoom<span class="tiny muted" id="pxzoomlab"></span></button>
          <button class="chip" id="pxvol" aria-pressed="${localStorage.getItem("pv.volume") === "0" ? "false" : "true"}" title="Show or hide the share-volume panel">Volume</button>
          <div class="seg" id="prng">${["1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "MAX"].map(r => `<button class="${r === (params.range || "1Y") ? "on" : ""}" data-r="${r}">${r}</button>`).join("")}</div></div></div>
        <div class="card card-b"><div id="pchart"></div><div class="small muted" id="pxsrc" style="margin-top:8px"></div></div></div>
      <div class="section"><div class="sh"><h2>Financial statements</h2><span class="small muted" id="stnote"></span></div><div class="covsum" id="covsum"><span class="muted">Checking coverage…</span></div><div id="stmts"><div class="skel" style="width:40%"></div></div></div>
      <div class="section" id="leadership"><div class="sh"><h2>Leadership</h2><span class="small muted">chair, chief executive, board and executives · sourced; dates as published</span></div><div id="people"></div></div>
      </div>
      <div id="tab-data" role="tabpanel" aria-labelledby="tb-data" hidden>
      <div id="statussec"><div class="skel" style="width:60%;margin-top:14px"></div></div>
      <div class="section" id="covsec-s"><div class="sh"><h2>Financial coverage</h2><span class="small muted">which statements are stored for each reporting period · open the original filing or the extracted lines · retry an extraction</span></div><div id="covsec"><div class="skel" style="width:50%"></div></div></div>
      <div class="layout2 section"><div><div class="sh"><h2>Filings &amp; documents</h2><span class="small muted">${d.filings.length} on record</span></div><div id="filings"></div></div>
        <div><div class="sh" style="display:flex;justify-content:space-between;border-bottom:2px solid var(--ink);padding-bottom:6px;margin-bottom:10px"><h2>Extraction history</h2></div><div id="runs"></div></div></div>
      <div class="section"><div class="sh"><h2>Research &amp; cross-checks</h2><span class="small muted">outside sources · each figure kept with the sentence it came from</span></div><div id="researchsec"></div></div>
      <div class="section"><div class="sh"><h2>Reporting sources</h2><span class="small muted">where statements are discovered · saved with the evidence for the match</span></div><div id="repsrc"></div></div>
      <div class="section"><div class="sh"><h2>Sources</h2><span class="small muted">every source record behind this page</span></div><div id="srcs"></div></div>
      </div>`;
    const tab = (which, focus) => {
      ["over", "data"].forEach(t => { const on = t === which; $("#tb-" + t).setAttribute("aria-selected", String(on)); $("#tb-" + t).tabIndex = on ? 0 : -1; $("#tab-" + t).hidden = !on; });
      if (focus) $("#tb-" + which).focus();
      const u = new URL(location.href); const h = location.hash.replace(/([?&])tab=[^&]*&?/, "$1").replace(/[?&]$/, "");
      history.replaceState(null, "", u.pathname + h + (which === "data" ? (h.includes("?") ? "&" : "?") + "tab=data" : ""));
    };
    $("#tb-over").onclick = () => tab("over"); $("#tb-data").onclick = () => tab("data");
    $$(".tabs [role=tab]").forEach(b => b.onkeydown = (e) => { if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); tab(b.id === "tb-over" ? "data" : "over", true); } });
    window.__openData = (sec) => { tab("data"); if (sec) setTimeout(() => { const el = document.getElementById(sec); if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); }, 60); };
    const DATA_SECS = ["covsec", "covsec-s", "statussec", "filings", "runs", "researchsec", "repsrc", "srcs"];
    if (params.tab === "data" || DATA_SECS.includes(params.sec)) tab("data");
    $("#tradebtn").onclick = () => openTicket(l.id);
    simApi(`/sim/held/${l.id}`).then(list => { const h = $("#simhold"); if (h && list.length) h.innerHTML = list.map(x => `<a href="#/sim/${esc(x.id)}/p/${l.id}">${Number(x.qty).toLocaleString()} shares in ${esc(x.name)} ›</a>`).join("<br>"); }).catch(() => { });
    $("#pxbtn").onclick = async () => {
      const b = $("#pxbtn"); b.disabled = true; b.innerHTML = '<span class="spin dark"></span> Refreshing…';
      try { const r = await api(`/company/${id}/prices/refresh`, { method: "POST" });
        for (let i = 0; i < 30; i++) { await new Promise(res => setTimeout(res, 1500)); const jb = await api(`/prices/job/${r.job_id}`); if (jb.status !== "running") break; }
        router(true);
      } catch (e) { b.disabled = false; b.textContent = "Refresh price"; alert(e.message); }
    };

    $("#xscope").onchange = () => { $("#xrange").hidden = $("#xscope").value !== "range"; };
    $("#xbtn").onclick = async () => {
      const body = $("#xscope").value === "range" ? { scope: "range", from: +$("#xfrom").value, to: +$("#xto").value } : { scope: "latest" };
      const r = await api(`/company/${id}/extract`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      runView.show(r.run_id); activity.poll();
      $("#xbtn").innerHTML = '<span class="spin"></span> Extraction running - view progress';
    };
    $("#cmpadd").onclick = () => { if (cmp.has(id)) location.hash = "#/compare"; else { cmp.add(id); $("#cmpadd").textContent = "✓ In comparison"; } };

    // KPIs
    const kh = kp.groups.length ? kp.groups.map((g, gi) => {
      const per = g.duration === "FY" ? "FY" + g.period_end.slice(0, 4) : kpiPeriod(g.cards[0].period);
      const have = Object.fromEntries(g.cards.map(c => [c.key, c]));
      const slots = (KPI_SLOTS[kp.kind === "bank" ? "bank" : "operating"]).map(([key, label]) => have[key] || { key, label, missing: true });
      const extra = gi === 0 && d.market_cap ? [{ key: "mcap", label: "Market cap", value: d.market_cap.value, currency: d.market_cap.currency, kind: "amount", period: `at ${fmt.date(q && q.trade_date)}`, method: d.market_cap.method }] : [];
      return `<div class="period-h"><b>${g.duration === "FY" ? "Full year " + g.period_end.slice(0, 4) : `${esc(per)} · interim to ${fmt.date(g.period_end)}`}</b><span class="small muted">${g.duration === "FY" ? "annual" : g.duration === "Q" ? "quarter" : "year to date"} · change vs the same period a year earlier where reported</span></div>
      <div class="kpis">${slots.concat(extra).map(c => kpiCard(c, per)).join("")}</div>`;
    }).join("") :
      (d.fact_count ? `<div class="empty">${d.fact_count} financial figure${d.fact_count > 1 ? "s are" : " is"} stored, but not the lines key indicators need (revenue and profit for the same period). See <b>Financial coverage</b> below for which statements are complete.</div>` :
      `<div class="empty">No financial figures are stored for this issuer yet. ${d.plan.some(p => p.stage === "figures" && p.provider) ? "Click <b>Extract Financials</b> to read its statements." : "No repeatable statement source is registered for this issuer - see the extraction plan in the run panel."}</div>`);
    $("#kpis").innerHTML = `<div class="sh"><h2>Key indicators</h2><span class="small muted">${kp.kind === "bank" ? "bank measures" : "operating-company measures"} · select a card to trace it to its filing, page and line</span></div>` + kh;
    $$("#kpis [data-fact]").forEach(c => { const go = () => traceFact(c.dataset.fact); c.onclick = go; c.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } }; });

    priceChart(id, params.range || "1Y");
    activityView(id, iss, l);
    $$("#prng button").forEach(b => b.onclick = () => { $$("#prng button").forEach(x => x.classList.toggle("on", x === b)); priceChart(id, b.dataset.r); });
    $("#pxvol").onclick = () => { const on = $("#pxvol").getAttribute("aria-pressed") !== "true"; $("#pxvol").setAttribute("aria-pressed", String(on)); localStorage.setItem("pv.volume", on ? "1" : "0"); if (pvChart) pvChart.setVolume(on); paintPxLegend(); };
    $("#pxzoom").onclick = () => { if (pvChart) pvChart.reset(); };
    statusView(id);
    researchView(id);
    statementsView(id);
    coverageView(id);
    sourcesView(id);
    peopleView(d);
    $("#filings").innerHTML = d.filings.length ? `<div class="card" style="max-height:460px;overflow:auto"><table class="tbl"><thead><tr><th>Document</th><th>Period</th><th>Published</th><th>First seen</th></tr></thead><tbody>${d.filings.map(f => `<tr><td><a href="${esc(f.url)}" target="_blank" rel="noopener">${esc(f.title || f.form)}</a><div class="tiny muted">${esc(f.form || "")} · ${esc(f.basis || "")} · ${esc(f.status || "")}</div></td><td class="small">${fmt.date(f.period_end)}</td><td class="small">${f.published_at ? esc(String(f.published_at).slice(0, 10)) : '<span class="na">not stated</span>'}</td><td class="small muted">${fmt.ago(f.first_seen)}</td></tr>`).join("")}</tbody></table></div>` : '<div class="empty">No filings located yet.</div>';
    $("#runs").innerHTML = d.runs.length ? `<table class="tbl"><tbody>${d.runs.map(r => `<tr class="click" data-run="${r.id}"><td><span class="tag ${r.status === "done" ? "ok" : r.status === "running" ? "copper" : r.status === "partial" || r.status === "paused" ? "warn" : "bad"}">${r.status}</span>${r.scope === "legacy-import" ? '<div class="tiny muted">earlier engine</div>' : ""}</td><td class="small">${esc(r.summary_text || "in progress…")}</td><td class="n tiny muted">${fmt.when(r.started_at)}</td></tr>`).join("")}</tbody></table>` : '<div class="empty small">No runs yet.</div>';
    $$("#runs [data-run]").forEach(tr => tr.onclick = () => { if (!tr.dataset.run.startsWith("legacy")) runView.show(tr.dataset.run); });
    $("#srcs").innerHTML = `<div class="card"><table class="tbl small"><thead><tr><th>Provider</th><th>Kind</th><th>Source</th><th>Retrieved</th></tr></thead><tbody>${d.sources.map(s => `<tr><td><b>${esc(s.provider)}</b></td><td>${esc(s.kind)}</td><td>${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.label || s.url)}</a>` : esc(s.label || "")}</td><td class="muted">${fmt.when(s.retrieved_at)}</td></tr>`).join("")}</tbody></table></div>`;
    // a finished run re-renders this page (router(true)); re-opening the same run from the link would loop forever
    if (params.run && runView.id !== params.run && runView.shownFromLink !== params.run) { runView.shownFromLink = params.run; runView.show(params.run); }
    if (params.fact) setTimeout(() => traceFact(params.fact), 300);
    if (params.lines) setTimeout(() => linesView(params.lines), 300);
    if (params.sec) setTimeout(() => { const el = document.getElementById(params.sec); if (el) el.scrollIntoView(); }, 1500);
  }

  // ------------------------------------------------------------------ trading activity
  const SRC = { egx: "EGX market watch (official)", "egx-market-watch": "EGX SMEs market watch (official)", yahoo: "Yahoo Finance", stockanalysis: "stockanalysis.com" };
  async function activityView(id, iss, l) {
    const host = $("#actbody"); if (!host) return;
    let a;
    try { a = await api(`/company/${id}/activity`); }
    catch (e) { host.innerHTML = failNote("Trading activity could not be loaded", e.message, "act"); host.setAttribute("aria-busy", "false"); const rb = host.querySelector("[data-retry]"); if (rb) rb.onclick = () => activityView(id, iss, l); return; }
    if (!$("#actbody")) return;
    const s = a.session, tz = TZ[iss.market], cur = a.currency || "";
    if (!s) { host.innerHTML = `<div class="empty">${a.notes.map(esc).join(" ")}</div>`; host.setAttribute("aria-busy", "false"); return; }
    const miss = (k) => `<div class="v na-v">not available</div><div class="s">${esc(a.missing[k] || "")}</div>`;
    const sess = `${shortDate(s.session)}${s.stale ? " · older session" : s.status === "final" ? " · final" : " · so far"}`;
    const adv = a.adv;
    const advTile = adv && adv.avg != null ? `<div class="v num">${vfmt(adv.avg)}</div><div class="s">shares · ${adv.n} of ${adv.of} sessions, ${shortDate(adv.first)} – ${shortDate(adv.last)}${adv.zero_sessions ? ` · ${adv.zero_sessions} with zero volume` : ""}</div>`
      : `<div class="v na-v">insufficient history</div><div class="s">${adv ? `${adv.n} of the ${adv.of} sessions before ${shortDate(s.session)} have a stored volume` : ""}</div>`;
    let ratioTile;
    if (a.ratio != null) {
      const pos = Math.min(100, a.ratio / 3 * 100);
      ratioTile = `<div class="k">${a.ratio_kind === "so_far" ? "Volume so far / 20-day daily average" : "Relative volume"}</div><div class="v num">${a.ratio.toFixed(2)}×</div>
        <div class="rvbar" aria-hidden="true"><span class="avg" style="left:${100 / 3}%"></span><span class="mk ${a.ratio_kind === "so_far" ? "sofar" : ""}" style="left:${pos}%"></span></div>
        <div class="s">${a.ratio_kind === "so_far" ? "running total against full-day averages; not time-adjusted" : "completed session ÷ average of the 20 sessions before it"}</div>`;
    } else ratioTile = `<div class="k">Relative volume</div><div class="v na-v">${s.volume == null ? "no session volume" : "insufficient history"}</div><div class="s">${adv && s.volume != null ? `needs at least 10 of the 20 preceding sessions; ${adv.n} stored` : ""}</div>`;
    const src = s.source_url ? `<a href="${esc(s.source_url)}" target="_blank" rel="noopener">${esc(SRC[s.provider] || s.provider)}</a>` : esc(SRC[s.provider] || s.provider);
    host.innerHTML = `<div class="acts">
        <div class="act"><div class="k">Session volume</div>${s.volume != null ? `<div class="v num" title="${Number(s.volume).toLocaleString("en-US")} shares">${vfmt(s.volume)}</div><div class="s">shares · ${esc(sess)}${s.volume === 0 ? " · reported zero" : ""}</div>` : miss("volume")}</div>
        <div class="act"><div class="k">Traded value</div>${s.turnover != null ? `<div class="v num" title="${esc(s.turnover_ccy || "")} ${Number(s.turnover).toLocaleString("en-US")}"><span class="cur">${esc(s.turnover_ccy || "")}</span>${vfmt(s.turnover)}</div><div class="s">as published · ${esc(sess)}${s.turnover_ccy && cur && s.turnover_ccy !== cur ? ` · reported in ${esc(s.turnover_ccy)}; the line trades in ${esc(cur)}` : ""}</div>` : miss("turnover")}</div>
        <div class="act"><div class="k">Trades</div>${s.trades != null ? `<div class="v num">${Number(s.trades).toLocaleString("en-US")}</div><div class="s">executed trades · ${esc(sess)}</div>` : miss("trades")}</div>
        <div class="act"><div class="k">20-session average volume</div>${advTile}</div>
        <div class="act act-rv">${ratioTile}</div></div>
      <div class="actmeta small"><span class="tag ${s.stale ? "warn" : s.status === "final" ? "teal" : "ok"}">${esc(s.status_label || "")}</span> <span>Session ${esc(fmt.date(s.session))}</span><span>source ${src}</span>${s.obs_time ? `<span>observed ${esc(fmt.when(s.obs_time, tz))}</span>` : "<span>from the stored daily history</span>"}${s.basis ? `<span>${esc(s.basis)}</span>` : ""}</div>
      ${a.notes.length ? `<ul class="actnotes small">${a.notes.map(n => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
      <div class="tiny muted actfoot">Volume counts shares; traded value is money and comes only from the source, never price × volume. Session totals are cumulative snapshots and are never added together. Activity describes trading interest; it is not a buy or sell signal.</div>`;
    host.setAttribute("aria-busy", "false");
  }

  let pvChart = null, pvData = null;
  const paintPxLegend = () => {
    const p = pvData; if (!p || !$("#pxlegend")) return;
    const on = $("#pxvol") && $("#pxvol").getAttribute("aria-pressed") === "true", vol = p.volume || {};
    $("#pxlegend").innerHTML = `<span><i style="background:var(--ink)"></i>Close</span>${on ? `<span><i class="sw up"></i>Volume, close ≥ previous close</span><span><i class="sw down"></i>close below it</span>${vol.missing_n ? `<span><i class="sw nv"></i>No volume reported (not zero)</span>` : ""}` : ""}${p.actions.length ? `<span><i style="background:#9A5B32;height:8px;width:8px;border-radius:50%"></i>Dividend ex-date</span>` : ""}${p.actions.some(a => a.kind === "split") ? `<span><i style="background:var(--loss);height:8px;width:8px;border-radius:50%"></i>Split</span>` : ""}${p.gaps.length ? `<span><i style="background:#DCCFB8;height:8px"></i>No data (not interpolated)</span>` : ""}`;
  };
  async function priceChart(id, range, again) {
    const p = await api(`/company/${id}/prices?range=${range}`);
    if (!$("#pchart")) return;
    api(`/company/${id}/history`).then(h => {
      if (!h || again) return;
      const gap = !h.bars || (h.missing_sessions || 0) > 1, volGap = h.volume_missing || h.provisional;
      if (!gap && !volGap) return;
      api(`/company/${id}/history?queue=1`).then((q) => {
        if (!q || !q.queued) return;                                       // missing volume is asked for again at most once a day
        const n = $("#pxnote"); if (n) n.insertAdjacentHTML("beforeend", ` · <span class="pb-run"><span class="spin dark"></span>${!h.bars ? "fetching daily history" : gap ? `fetching ${h.missing_sessions} missing session${h.missing_sessions > 1 ? "s" : ""}` : "re-checking sessions without volume"}</span>`);
        setTimeout(() => { if ($("#pchart")) priceChart(id, range, true); }, 9000);
      });
    }).catch(() => { });
    pvData = p;
    const on = $("#pxvol").getAttribute("aria-pressed") === "true";
    $("#pxzoom").hidden = true;
    pvChart = Charts.priceVolume($("#pchart"), p.bars, {
      height: 280, volHeight: 92, volume: on, currency: p.currency, gaps: p.gaps, label: `${range} closes in ${p.currency}`,
      markers: p.actions.map(a => ({ d: a.d, kind: a.kind, label: a.kind === "split" ? `Split ${a.detail}` : `Dividend ${fmt.n(a.value, 3)} ${p.currency} (ex-date)` })),
      onZoom: (z, a, b) => { $("#pxzoom").hidden = !z; $("#pxzoomlab").textContent = z ? ` ${shortDate(a)} – ${shortDate(b)}` : ""; },
    });
    const pts = p.bars.filter(b => b.c != null);
    const ret = pts.length > 1 ? (pts[pts.length - 1].c / pts[0].c - 1) * 100 : null;
    $("#pxnote").innerHTML = pts.length ? `${range}: <span class="${fmt.cls(ret)}">${fmt.arrow(ret)} ${fmt.pct(ret, 1)}</span> · closes in ${esc(p.currency)}${p.splits.length ? ", on the current share basis" : ""} · drag across the chart to zoom` : "";
    paintPxLegend();
    const v = p.volume || {};
    $("#pxsrc").innerHTML = `${p.splits.length ? `Share basis: provider histories arrive already adjusted for the splits known when they were retrieved; official EGX session figures are as traded. Splits recorded after a bar was retrieved (${p.splits.map(x => `${fmt.date(x.d)} ×${x.value}`).join(", ")}) are applied here: prices divided, volumes multiplied${p.split_adjusted ? ` (${p.split_adjusted} bars in this range)` : ""}. ` : ""}Not adjusted for cash dividends (ex-dates marked). `
      + `Volume: ${(v.with_volume || 0).toLocaleString()} of ${(v.dates || 0).toLocaleString()} sessions in this range have a reported share volume${v.missing_n ? `; ${v.missing_n.toLocaleString()} without one are hatched, not drawn as zero` : ""}${v.zero ? `; ${v.zero} reported zero` : ""}${v.from_other_provider ? `; ${v.from_other_provider} take their volume from a second provider (named in the tooltip)` : ""}. `
      + `Sources: ${p.sources.map(s => `<b>${esc(s.provider)}</b> ${s.n.toLocaleString()} bars ${fmt.date(s.first)} → ${fmt.date(s.last)}${s.with_volume != null && s.with_volume < s.n ? ` (${s.with_volume.toLocaleString()} with volume)` : ""}${s.url ? ` (<a href="${esc(s.url)}" target="_blank" rel="noopener">source</a>)` : ""}`).join(" · ") || "none"}. Where providers overlap, the official EGX session record is used first, then the exchange-current provider.`
      + ((p.reviews || []).filter(r => r.status !== "ok").map(r => `<div class="note ${r.status === "rejected" ? "bad" : "warn"} small" style="margin-top:6px"><b>${esc(r.provider)} series ${esc(r.status)}</b>${r.status === "rejected" || r.status === "unresolved" ? " - kept, not charted" : " - charted"} (${r.n_bars.toLocaleString()} bars ${fmt.date(r.first_bar)} → ${fmt.date(r.last_bar)}, reviewed ${fmt.ago(r.decided_at)}): ${r.reasons.map(esc).join("; ")}</div>`).join(""));
  }

  async function statementsView(id) {
    const s = await api(`/company/${id}/statements`);
    let mode = s.annual.periods.length ? "annual" : "interim";
    const render = () => {
      const blk = s[mode];
      const periods = mode === "annual" ? blk.periods.map(p => ({ label: "FY" + p.slice(0, 4), sub: fmt.date(p) })) : blk.periods.map(p => ({ label: p.label.split(" to ")[0], sub: fmt.date(p.period_end) }));
      if (!blk.sections.length) { $("#stmtbody").innerHTML = `<div class="empty">No ${mode} figures stored.</div>`; return; }
      const cur = (blk.sections[0].rows[0].cells.find(c => c && c.currency) || {}).currency || "";
      $("#stmtbody").innerHTML = `<div class="card" style="overflow:auto"><table class="tbl fin"><thead><tr><th>${esc(cur)} millions</th>${periods.map(p => `<th class="n">${esc(p.label)}<div class="tiny muted" style="text-transform:none;letter-spacing:0">${esc(p.sub)}</div></th>`).join("")}</tr></thead><tbody>
        ${blk.sections.map(sec => `<tr class="sec"><td colspan="${periods.length + 1}">${esc(sec.title)}</td></tr>` + sec.rows.map(r => `<tr><td class="lbl">${esc(r.label)}</td>${r.cells.map(c => !c ? `<td class="n"><span class="na" title="Not reported in the stored documents">n/a</span></td>` : c.missing ? `<td class="n"><span class="na" title="${esc(c.missing)}">not found</span></td>` :
          `<td class="n" data-fact="${c.id}" title="${esc((c.doc || "") + (c.page ? " · page " + c.page : "") + (c.note ? " · " + c.note : ""))}">${fmt.stmt(c.value)}${c.status === "disputed" ? '<span class="cellflag" style="color:var(--loss)">?</span>' : c.status === "restated" ? '<span class="cellflag">R</span>' : c.status === "conflict" ? '<span class="cellflag" style="color:var(--loss)">!</span>' : c.ocr ? '<span class="cellflag" style="color:var(--muted)">ocr</span>' : c.status === "corroborated" ? '<span class="cellflag" style="color:var(--gain)">✓</span>' : ""}</td>`).join("")}</tr>`).join("")).join("")}
        </tbody></table></div>
        <div class="small muted" style="margin-top:8px">Basis: ${esc(s.preferred_basis)}. Click any figure to trace it to its document, page and line. <span class="cellflag" style="color:var(--gain)">✓</span> corroborated by another document · <span class="cellflag">R</span> restated later · <span class="cellflag" style="color:var(--loss)">!</span> conflict kept for review · <span class="cellflag" style="color:var(--loss)">?</span> disputed by a later extraction (kept until a validated value replaces it) · <span class="cellflag" style="color:var(--muted)">ocr</span> read from a scanned page · <i>n/a</i> not reported (never shown as zero).</div>
        ${s.conflicts.length ? `<div class="note bad small" style="margin-top:8px"><b>${s.conflicts.length} figure${s.conflicts.length > 1 ? "s" : ""} with conflicting sources</b>: ${s.conflicts.map(c => `${esc(c.metric)} ${esc(c.period_end)} - ${fmt.big(c.values[0])} vs ${fmt.big(c.values[1])}`).join("; ")}</div>` : ""}`;
      $$("#stmtbody [data-fact]").forEach(td => td.onclick = () => traceFact(td.dataset.fact));
    };
    $("#stmts").innerHTML = `<div class="row between" style="margin-bottom:10px"><div class="seg" id="stmode"><button data-m="annual" class="${mode === "annual" ? "on" : ""}">Annual</button><button data-m="interim" class="${mode === "interim" ? "on" : ""}">Interim</button></div>
      <span class="small muted">${Object.entries(s.counts).map(([k, v]) => `${v} ${k}`).join(" · ")}</span></div><div id="stmtbody"></div><div id="ratios"></div>`;
    $$("#stmode button").forEach(b => b.onclick = () => { mode = b.dataset.m; $$("#stmode button").forEach(x => x.classList.toggle("on", x === b)); render(); });
    render();
    $("#stnote").textContent = `${s.annual.periods.length} annual and ${s.interim.periods.length} interim periods stored`;
  }

  function peopleView(d) {
    const ppl = d.people.filter(p => p.current), former = d.people.filter(p => !p.current);
    const isCEO = (p) => /chief executive|ceo|managing director/i.test(p.role), isChair = (p) => /chair/i.test(p.role);
    const ceo = ppl.find(isCEO), chair = ppl.find(isChair);
    const card = (p, tag) => `<div class="card person"><div class="role">${esc(tag || p.role)}</div><div class="nm">${esc(p.person)}</div>
      <div class="small muted" style="margin-bottom:6px">${esc(p.role)}${p.since ? ` · since ${esc(p.since.length === 7 ? fmt.date(p.since + "-01").replace(/^1 /, "") : fmt.date(p.since))}` : ""}${p.until ? ` · until ${fmt.date(p.until)}` : ""}</div>
      ${p.bio ? `<div class="bio">${esc(p.bio.length > 640 ? p.bio.slice(0, 640).replace(/\s\S*$/, "") + "…" : p.bio)}</div><div class="tiny" style="margin-top:6px"><a href="${esc(p.bio_source_url)}" target="_blank" rel="noopener">Official biography ↗</a></div>` : `<div class="small muted">No biography stored.</div>`}
      <div class="tiny muted" style="margin-top:8px;border-top:1px solid var(--rule-2);padding-top:6px">Source: ${p.source_url ? `<a href="${esc(p.source_url)}" target="_blank" rel="noopener">${esc(p.source_label || "link")}</a>` : esc(p.source_label || "")}${p.as_of ? ` · as of ${esc(p.as_of)}` : ""} · confirmed ${fmt.ago(p.last_confirmed)}
      ${p.also && p.also.length ? `<br>Also listed by ${p.also.map(a => `${esc(a.label)} (“${esc(a.role)}”${a.as_of ? `, ${esc(a.as_of)}` : ""})`).join("; ")}` : ""}</div></div>`;
    const lead = [];
    if (ceo && chair && ceo === chair) lead.push(card(ceo, "Chair & Chief Executive (combined role)"));
    else { if (chair) lead.push(card(chair, "Chair")); if (ceo) lead.push(card(ceo, "Chief Executive")); }
    const others = ppl.filter(p => p !== ceo && p !== chair);
    const gs = d.governance;
    const searched = gs ? `<div class="tiny muted" style="margin-top:6px">Last search ${fmt.ago(gs.at)}: ${gs.pages_searched.length} issuer page${gs.pages_searched.length === 1 ? "" : "s"}${gs.annual_report ? `, <a href="${esc(gs.annual_report)}" target="_blank" rel="noopener">annual report</a>` : ", no annual report found"}${gs.press_term ? `, press search “${esc(gs.press_term)}”` : ""}.</div>` : "";
    $("#people").innerHTML = `<div class="people">${lead.join("") || `<div class="empty">${gs ? "No usable source found in this search for the chair or chief executive." : "No chair or chief executive on record - Extract Financials searches the issuer's governance pages, annual report and appointment announcements."}${searched}</div>`}</div>
        ${!chair && ceo ? `<div class="small muted" style="margin-top:8px">Chair not identified in the stored sources.</div>` : ""}
        ${!ceo && chair ? `<div class="small muted" style="margin-top:8px">Chief executive not identified in the stored sources.</div>` : ""}
        ${others.length ? `<table class="tbl small" style="margin-top:12px"><thead><tr><th>Board &amp; executives</th><th>Role</th><th>Since (effective)</th><th>Evidence</th></tr></thead><tbody>${others.map(p => `<tr><td><b>${esc(p.person)}</b></td><td>${esc(p.role)}</td><td>${p.since ? fmt.date(p.since) : '<span class="muted">not stated</span>'}</td><td class="muted">${p.source_url ? `<a href="${esc(p.source_url)}" target="_blank" rel="noopener">${esc(p.source_label || "source")}</a>` : esc(p.source_label || "")}${p.as_of ? ` · evidence dated ${esc(p.as_of)}` : ""}</td></tr>`).join("")}</tbody></table>` : ""}
        ${lead.length || others.length ? searched : ""}
        ${former.length ? `<div class="small" style="margin-top:12px"><b>Leadership changes:</b> ${former.map(p => `${esc(p.person)} (${esc(p.role)})${p.until ? ` until ${fmt.date(p.until)}` : ""} - <a href="${esc(p.source_url)}" target="_blank" rel="noopener">source</a>`).join("; ")}</div>` : ""}`;
  }

  // ------------------------------------------------------------------ financial coverage, reporting sources, original lines
  const STMT = { income: "Income statement", balance: "Balance sheet", cashflow: "Cash flow" };
  const COVTAG = {
    extracted: ['ok', "✓ extracted"], "extracted-flags": ['ok', "✓ extracted · some lines flagged"], review: ['warn', "awaiting review"], partial: ['warn', "◐ partial - core lines missing"], missing: ['', "missing"],
  };
  async function coverageView(id) {
    const c = await api(`/company/${id}/coverage`);
    const host = $("#covsec");
    if (!c.periods.length) { host.innerHTML = '<div class="empty">No reporting periods on record yet. <b>Extract Financials</b> looks for the issuer\'s statements.</div>'; return; }
    host.innerHTML = `<div class="card" style="overflow:auto"><table class="tbl"><thead><tr><th>Period</th><th>Status</th>${Object.values(STMT).map(s => `<th>${s}</th>`).join("")}<th>Source document</th></tr></thead><tbody>
      ${c.periods.map(p => {
        const f = p.filing, note = f && typeof f.extract_note === "object" ? f.extract_note : null;
        const lbl = p.kind === "annual" ? `FY${p.period_end.slice(0, 4)}` : `Interim to ${fmt.date(p.period_end)}`;
        return `<tr><td><b>${lbl}</b><div class="tiny muted">${p.kind === "annual" ? "annual" : "interim"} · period end ${fmt.date(p.period_end)}</div></td>
          <td><span class="tag ${p.status === "complete" ? "ok" : p.status === "partial" ? "teal" : p.status === "awaiting review" ? "warn" : p.status === "missing" ? "bad" : ""}">${esc(p.status)}</span></td>
          ${Object.keys(STMT).map(k => { const s = p.statements[k]; const [cls, txt] = COVTAG[s.status] || ["", s.status];
            return `<td><span class="tag ${cls}">${txt}</span>${s.ocr ? ' <span class="tag">OCR</span>' : ""}${s.page ? `<div class="tiny muted">page ${s.page}${s.flagged ? ` · ${s.flagged} values flagged` : ""}</div>` : ""}${s.metrics.length ? `<div class="tiny muted">${s.metrics.slice(0, 5).join(", ")}</div>` : ""}</td>`; }).join("")}
          <td class="small">${f ? `<a href="${esc(f.url)}" target="_blank" rel="noopener">${esc(f.title || f.form || "document")}</a>
            <div class="tiny muted">${f.consolidated === 1 ? "consolidated" : f.consolidated === 0 ? "standalone" : ""}${f.audit ? " · " + esc(f.audit) : ""}${f.language === "ar" ? " · Arabic" : ""}${f.published_at ? " · published " + esc(String(f.published_at).slice(0, 10)) : " · publication date not stated"} · first seen ${fmt.ago(f.first_seen)}</div>
            <div class="row wrap" style="gap:6px;margin-top:4px">${f.local_path ? `<a class="btn sm ghost" href="/api/filing/${f.id}/pdf" target="_blank" rel="noopener">Saved PDF</a>` : ""}${f.extract_status && f.extract_status !== "not attempted" ? `<a class="btn sm ghost" href="#" data-lines="${f.id}">Extracted lines</a>` : ""}${f.extract_status !== "extracted" ? `<button class="btn sm" data-retry="${f.id}">${!f.extract_status || f.extract_status === "not attempted" ? "Extract" : "Retry extraction"}</button>` : ""}<span class="tag ${f.extract_status === "extracted" ? "ok" : f.extract_status === "partial" ? "teal" : f.extract_status === "needs review" || f.extract_status === "failed" ? "warn" : ""}">${esc(f.extract_status || "")}</span></div>
            ${note && note.identity ? `<div class="tiny muted">identity: ${esc(String(note.identity).slice(0, 120))}</div>` : ""}${p.other_documents ? `<div class="tiny muted">+${p.other_documents} other document(s) for this period</div>` : ""}` : '<span class="na">no document located</span>'}</td></tr>`;
      }).join("")}</tbody></table></div>
      <div class="small muted" style="margin-top:6px">“Extracted” = values in columns whose heading (year, period end, period length) was verified; values that failed a statement relationship or OCR values no relationship could confirm stay “awaiting review” and never feed the KPIs. A statement that could not be read is shown as missing - never as zero.</div>`;
    $$("[data-lines]", host).forEach(a => a.onclick = (e) => { e.preventDefault(); linesView(a.dataset.lines); });
    $$("[data-retry]", host).forEach(b => b.onclick = () => retryFiling(b.dataset.retry));
  }

  async function sourcesView(id) {
    const r = await api(`/company/${id}/sources`);
    const host = $("#repsrc");
    const rows = r.sources.map(s => `<tr><td><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.url.length > 80 ? s.url.slice(0, 80) + "…" : s.url)}</a><div class="tiny muted">${esc(s.kind)}${s.evidence && s.evidence.domain_evidence ? ` · linked from ${esc(s.evidence.domain_evidence.linked_from)} as “${esc(s.evidence.domain_evidence.anchor || "")}”` : ""}${s.evidence && s.evidence.website_verified_by ? " · " + esc(s.evidence.website_verified_by) : ""}${s.evidence && s.evidence.supplied_by ? " · supplied by you" : ""}</div></td>
      <td><span class="tag ${s.status === "verified" ? "ok" : s.status === "user" ? "teal" : s.status === "needs-review" ? "warn" : ""}">${esc(s.status)}</span></td><td class="n">${s.docs_found ?? "—"}</td>
      <td class="small muted">${s.last_verified ? "verified " + fmt.ago(s.last_verified) : s.last_checked ? "checked " + fmt.ago(s.last_checked) : "not yet checked"}${s.last_error ? `<div class="tiny" style="color:var(--loss)">${esc(s.last_error)}</div>` : ""}</td></tr>`).join("");
    host.innerHTML = `${r.configured ? `<div class="note info small" style="margin-bottom:8px">Configured override: <a href="${esc(r.configured.url)}" target="_blank" rel="noopener">${esc(r.configured.label)}</a> (config/issuer-sources.json) - used instead of discovery.</div>` : ""}
      ${rows ? `<div class="card"><table class="tbl small"><thead><tr><th>Source page</th><th>Status</th><th class="n">Documents</th><th>Checked</th></tr></thead><tbody>${rows}</tbody></table></div>` : `<div class="empty small">No reporting source saved yet. Extract Financials discovers one from the company's verified website.</div>`}
      <form id="srcform" class="row wrap" style="margin-top:10px;gap:8px"><input id="srcurl" type="url" required placeholder="Supply an investor-relations page or report URL (checked first on the next run)" style="flex:1;min-width:280px;padding:8px 10px;border:1px solid var(--rule);border-radius:4px;background:var(--card);font:inherit"><button class="btn sm" type="submit">Save URL</button><span class="small muted" id="srcmsg"></span></form>`;
    $("#srcform").onsubmit = async (e) => {
      e.preventDefault();
      const res = await fetch(`/api/company/${id}/sources`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url: $("#srcurl").value }) });
      $("#srcmsg").textContent = res.ok ? "Saved - click Extract Financials to use it." : "Could not save: " + (await res.text());
      if (res.ok) sourcesView(id);
    };
  }

  async function linesView(fid) {
    const r = await api(`/filing/${fid}/lines`);
    const f = r.filing, note = typeof f.extract_note === "object" ? f.extract_note : {};
    const body = Object.entries(r.statements).map(([k, st]) => {
      const cols = Object.entries(st.columns).sort((a, b) => a[0] - b[0]);
      const sn = note.statements && note.statements[k];
      return `<h3 style="margin-top:16px">${STMT[k]} <span class="small muted">· page ${st.pages.join(", ")}${sn && sn.ocr ? " · OCR" : ""}</span></h3>
        ${sn && sn.checks && sn.checks.length ? `<div class="tiny muted" style="margin:4px 0">${sn.checks.map(esc).join("<br>")}</div>` : ""}
        <div style="overflow:auto"><table class="tbl small fin"><thead><tr><th>Line as printed</th><th>Mapped to</th>${cols.map(([i, c]) => `<th class="n" title="${esc(c.heading || "")}">${c.period_end ? esc(c.period_end) : "unverified"}${c.months ? `<div class="tiny muted" style="text-transform:none">${c.months}M</div>` : ""}</th>`).join("")}</tr></thead><tbody>
        ${st.rows.map(rw => `<tr><td>${esc(rw.label)}</td><td class="tiny muted">${esc(rw.metric || "")}</td>${cols.map(([i]) => { const c = rw.cells[i]; if (!c) return '<td class="n"></td>';
          return `<td class="n" title="${esc((c.note || "accepted") + " · as printed: " + c.raw)}" style="${c.status === "accepted" ? "" : "background:var(--warn-bg)"}">${fmt.n(c.value / 1e6, 1)}${c.status !== "accepted" ? '<span class="cellflag">?</span>' : ""}</td>`; }).join("")}</tr>`).join("")}</tbody></table></div>`;
    }).join("");
    drawer.open(`<div class="kicker">Extracted lines</div><h3>${esc(f.title || "")}</h3><div class="small muted">${f.pages || "?"} pages · ${esc(f.extract_status || "")} · <a href="${esc(f.url)}" target="_blank" rel="noopener">original</a>${f.local_path ? ` · <a href="/api/filing/${f.id}/pdf" target="_blank" rel="noopener">saved copy</a>` : ""}</div>`,
      `<div class="small muted">Values in millions of the reporting currency. Highlighted cells are flagged (hover for the reason) and are not used as financial figures. Labels are kept exactly as printed.</div>
       ${note.identity ? `<div class="small" style="margin-top:6px">Entity check: ${esc(note.identity)}</div>` : ""}${body || '<div class="empty">No lines stored for this document.</div>'}`);
  }


  // ------------------------------------------------------------------ status summary, research, retry, review
  const STL = { income: "income statement", balance: "balance sheet", cashflow: "cash flow" };
  async function statusView(id) {
    const s = await api(`/company/${id}/status`);
    const host = $("#statussec");
    if (!host) return;
    const lf = s.latest_found, le = s.latest_extracted, g = s.gap, fr = s.freshness;
    const per = (pe, m) => pe ? (m === 12 ? `FY${pe.slice(0, 4)}` : `${m ? m + "M" : "period"} to ${fmt.date(pe)}`) : "—";
    const stTags = (o) => o ? Object.entries(o).map(([k, v]) => `<span class="tag ${v === "extracted" ? "ok" : v === "partial" || v === "disputed" ? "warn" : "bad"}" title="${v === "partial" ? "some lines stored, not enough for a complete statement" : v}">${v === "extracted" ? "✓" : v === "partial" ? "◐" : v === "disputed" ? "?" : "✗"} ${STL[k]}${v === "partial" ? " (partial)" : ""}</span>`).join(" ") : "";
    const cell = (t, main, sub, tag) => `<div><div class="t"><span>${t}</span>${tag || ""}</div><div class="v">${main}</div><div class="tiny muted">${sub}</div></div>`;
    const STATE = { current: "ok", aging: "warn", stale: "bad", "no data": "bad", Live: "ok", Stale: "bad", "Previous close": "warn", "Session close": "teal", "Last delayed quote": "teal", "Last quote of session": "teal", "Timestamp unavailable": "bad" };
    const pst = fr.prices;
    if (pst.state && /^Delayed/.test(pst.state)) STATE[pst.state] = "ok";
    const stTag = (f) => `<span class="tag ${STATE[f.state] || ""}">${esc(f.state)}</span>${f.last_check_failed ? ' <span class="tag bad" title="' + esc(f.error || f.result || "") + '">last check failed</span>' : ""}`;
    const checks = (f) => [f.last_attempt ? `last checked ${fmt.ago(f.last_attempt)}${f.result ? " (" + esc(f.result) + ")" : ""}` : "never checked",
                           f.last_success && f.last_success !== f.last_attempt ? `last successful ${fmt.ago(f.last_success)}` : ""].filter(Boolean).join(" · ");
    host.innerHTML = `
      ${g ? `<div class="note" style="margin:14px 0 0"><b>Newer filing not fully extracted:</b> ${per(g.period_end, g.months)} statements were found ${g.filings[0] && g.filings[0].published_at ? "(published " + esc(String(g.filings[0].published_at).slice(0, 10)) + ")" : g.filings[0] ? "(first seen " + fmt.ago(g.filings[0].first_seen) + ")" : ""} - ${stTags(g.statements)}.
        <span class="row wrap" style="gap:6px;margin-top:6px;display:inline-flex">${g.filings.map(f => `<button class="btn sm" data-retry="${f.id}">Retry extraction · ${esc((f.title || "").replace(/^Q\d \d{4} - /, ""))}</button>`).join("")}</span></div>` : ""}
      <div class="fresh" style="grid-template-columns:repeat(4,1fr)">
        ${cell("Prices", pst.data_date ? (pst.obs_inferred ? `session ${esc(fmt.date(pst.trade_date))} (date only)` : `source time ${esc(fmt.when(pst.data_date, TZ[pst.market] || undefined))}`) + `<div class="tiny muted">${esc(pst.detail || "")}</div>` : "no quote stored",
               pst.data_date ? `${esc(pst.provider)} · ${esc(pst.quote_type || "")} · retrieved ${fmt.ago(pst.retrieved_at)} · ${checks(pst)}` : checks(pst), stTag(pst))}
        ${cell("Financials", le.period_end ? `latest complete: <b>${per(le.period_end, le.period_end.slice(5) === "12-31" ? 12 : null)}</b> ${stTags(le.statements)}` : `no complete statement extracted${s.facts ? ` (${s.facts} figure${s.facts > 1 ? "s" : ""} stored)` : ""}`,
               `${s.latest_partial ? `partial: ${per(s.latest_partial.period_end)} ${stTags(s.latest_partial.statements)} · ` : ""}${lf ? `latest found: ${per(lf.period_end, lf.months)}${lf.published_at ? ", published " + esc(String(lf.published_at).slice(0, 10)) : ", publication date not stated"}` : "no filing found"} · ${s.facts} figures${s.disputed ? `, ${s.disputed} disputed` : ""}${s.reviewed ? `, ${s.reviewed} reviewed by a person` : ""} · ${checks(fr.financials)}`,
               stTag(fr.financials))}
        ${cell("Ownership", fr.ownership.named_holders ? `${fr.ownership.named_holders} named holders` : fr.ownership.items ? "aggregate splits only (no named holders)" : "no ownership data found", checks(fr.ownership), stTag(fr.ownership))}
        ${cell("Leadership", fr.leadership.people ? `${fr.leadership.people} people on record` : "none on record", fr.leadership.data_date ? `last confirmed ${fmt.ago(fr.leadership.data_date)}` : checks(fr.leadership), stTag(fr.leadership))}
      </div>`;
    $$("[data-retry]", host).forEach(b => b.onclick = () => retryFiling(b.dataset.retry));
    const cs = $("#covsum");
    if (cs) {
      const issues = (g ? 1 : 0) + (fr.financials.last_check_failed ? 1 : 0);
      cs.innerHTML = `<span>${le.period_end ? `Latest complete statements <b>${per(le.period_end, le.period_end.slice(5) === "12-31" ? 12 : null)}</b>` : `<b>No complete statement extracted yet</b>${s.facts ? ` (${s.facts} figures stored)` : ""}`}</span>
        ${g ? `<span class="tag warn">newer filing pending: ${per(g.period_end, g.months)}</span>` : ""}
        ${fr.financials.last_check_failed ? '<span class="tag bad">last extraction failed</span>' : ""}
        <span class="muted">${fr.financials.last_attempt ? "checked " + fmt.ago(fr.financials.last_attempt) : "never checked"}</span>
        <a href="#" class="lnk" id="covlink">Coverage details, filings and retries ›</a>`;
      $("#covlink").onclick = (e) => { e.preventDefault(); window.__openData && window.__openData("covsec-s"); };
      const b = $("#datacnt"); if (b) { b.hidden = !issues; b.textContent = issues; b.title = `${issues} item${issues === 1 ? "" : "s"} to review`; }
    }
    const al = s.aliases.find(a => a.kind === "legal") || s.aliases[0];
    if (al && !$(".co-names .ar")) {
      const h1 = $(".co-names h1");
      if (h1) h1.insertAdjacentHTML("afterend", `<span class="ar" lang="ar">${esc(al.alias)}</span> <span class="tag teal" title="${esc(JSON.stringify(al.evidence).slice(0, 400))}">verified ${al.kind === "legal" ? "Arabic legal name" : "Arabic brand"}</span>`);
    }
  }

  async function retryFiling(fid) {
    const r = await api(`/filing/${fid}/retry`, { method: "POST" });
    runView.show(r.run_id); activity.poll();
  }

  async function researchView(id) {
    const r = await api(`/company/${id}/research`);
    const host = $("#researchsec");
    if (!host) return;
    const res = r.items.filter(i => i.topic === "results"), own = r.items.filter(i => i.topic === "ownership"), ann = r.items.filter(i => i.topic === "announcement");
    const press = res.filter(i => i.source_trust !== "data-provider"), prov = res.filter(i => i.source_trust === "data-provider");
    const stc = (s) => s === "consistent" ? "ok" : s === "conflict" ? "bad" : s && s.startsWith("differs") ? "copper" : s === "new" ? "teal" : "";
    const lab = { npOwners: "net profit to owners", revenue: "revenue", grossProfit: "gross profit", opProfit: "operating profit", ebitda: "EBITDA" };
    const tbl = (rows, showQuote) => `<table class="tbl small"><thead><tr><th>Figure</th><th>Period</th><th class="n">Value</th><th>Kind</th><th>Check against statements</th><th>Source</th></tr></thead><tbody>${rows.map(i => `<tr>
        <td>${esc(lab[i.field] || i.field)}</td><td>${esc(i.period || "")}</td><td class="n">${esc(i.value_text || "")}</td>
        <td><span class="tag ${i.value_kind === "estimate" ? "warn" : ""}">${esc(i.value_kind)}</span></td>
        <td><span class="tag ${stc(i.status)}">${esc(i.status)}</span><div class="tiny muted">${esc(i.compare_note || "")}</div></td>
        <td><a href="${esc(i.source_url)}" target="_blank" rel="noopener">${esc(i.source_name || "source")}</a>${i.published_at ? `<div class="tiny muted">${esc(String(i.published_at).slice(0, 10))}</div>` : ""}
          ${showQuote ? `<details><summary class="tiny">evidence</summary><div class="tiny" ${hasAr(i.quote) ? 'dir="rtl" lang="ar"' : ""}>“${esc(i.quote || "")}”</div><div class="tiny muted">found via ${esc(i.found_via || "")}</div></details>` : ""}</td></tr>`).join("")}</tbody></table>`;
    const counts = (rows) => ["conflict", "consistent", "new", "differs (definition)"].map(s => [s, rows.filter(i => i.status === s).length]).filter(x => x[1]).map(([s, n]) => `<span class="tag ${stc(s)}">${n} ${s}</span>`).join(" ");
    host.innerHTML = r.items.length || r.corrections.length ? `
      <details ${press.length ? "open" : ""}><summary><b>Financial press</b> · ${press.length} figures from opened articles ${counts(press)}</summary>${press.length ? tbl(press, true) : '<div class="empty small">No figures found in press articles that name the company.</div>'}</details>
      <details><summary><b>Data provider cross-check</b> · ${prov.length} observations (S&amp;P Global Market Intelligence via Stock Analysis) ${counts(prov)}</summary>${tbl(prov.slice(0, 40), false)}</details>
      <details><summary><b>Ownership signals</b> · ${own.length}</summary>${own.length ? `<table class="tbl small"><tbody>${own.map(i => `<tr><td>${esc(i.field)}</td><td class="n">${esc(i.value_text)}</td><td class="muted">${esc(i.compare_note || "")}</td><td><a href="${esc(i.source_url)}" target="_blank" rel="noopener">${esc(i.source_name)}</a></td></tr>`).join("")}</tbody></table>` : ""}</details>
      <details><summary><b>Announcements &amp; headlines</b> · ${ann.length}</summary><table class="tbl small"><tbody>${ann.slice(0, 30).map(i => `<tr><td ${hasAr(i.value_text) ? 'dir="rtl" lang="ar"' : ""}><a href="${esc(i.source_url)}" target="_blank" rel="noopener">${esc(i.value_text || "")}</a></td><td class="tiny muted">${esc(i.source_name || "")} · ${esc(String(i.published_at || "").slice(0, 16))}</td><td><span class="tag ${i.status === "lead" ? "" : "teal"}">${i.status === "lead" ? "headline lead" : "article opened"}</span></td></tr>`).join("")}</tbody></table></details>
      ${r.corrections.length ? `<details><summary><b>Corrections log</b> · ${r.corrections.length}</summary><table class="tbl small"><tbody>${r.corrections.map(c => `<tr><td><span class="tag ${c.action === "corrected" ? "copper" : c.action === "retracted" ? "bad" : "warn"}">${esc(c.action)}</span></td><td>${esc(c.metric)} ${esc(c.duration || "")} ${esc(c.period_end || "")}</td><td class="n">${c.old_value != null ? fmt.n(c.old_value, 0) : "—"} → ${c.new_value != null ? fmt.n(c.new_value, 0) : "—"}</td><td class="tiny">${esc(c.reason || "")}</td><td class="tiny muted">${fmt.ago(c.at)}</td></tr>`).join("")}</tbody></table></details>` : ""}` :
      `<div class="empty small">No outside research stored yet. Extract Financials searches trusted Arabic and English financial sites and data providers.</div>`;
  }


  async function traceFact(fid) {
    const f = await api("/fact/" + fid);
    const fl = f.filing;
    setTimeout(() => {
      $$("[data-lines]", $("#drawer-body")).forEach(a => a.onclick = (e) => { e.preventDefault(); linesView(a.dataset.lines); });
      $$("[data-review]", $("#drawer-body")).forEach(b => b.onclick = async () => {
        await fetch(`/api/fact/${fid}/review`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: b.dataset.review || null }) });
        traceFact(fid);
      });
    }, 0);
    drawer.open(`<div class="kicker">Trace a figure</div><h3>${esc(f.label || f.metric)}</h3><div class="small muted">${esc(f.fiscal_period || f.duration)} · period ${esc(f.period_start || "")}${f.period_start ? " → " : ""}${esc(f.period_end)}</div>`,
      `<div style="font:600 30px var(--mono);margin:6px 0 12px">${fmt.n(f.value, 0)} <span style="font:14px var(--sans);color:var(--muted)">${esc(f.currency)}</span></div>
      <dl class="kv">
        <dt>As reported</dt><dd class="mono">${fmt.n(f.value / (f.scale_reported || 1), 0)} × ${(f.scale_reported || 1).toLocaleString()} (${f.scale_reported === 1000 ? "thousands" : f.scale_reported === 1e6 ? "millions" : "units"})</dd>
        <dt>Basis</dt><dd>${esc(f.basis)}${f.comparative ? " · comparative column of a later filing" : ""}</dd>
        <dt>Document</dt><dd>${fl ? `<a href="${esc(fl.url)}" target="_blank" rel="noopener">${esc(fl.title || fl.form)}</a><div class="tiny muted">${esc(fl.form || "")}${fl.published_at ? " · published " + esc(fl.published_at) : ""}</div>` : f.source_url ? `<a href="${esc(f.source_url)}" target="_blank" rel="noopener">${esc(f.source_url.slice(0, 80))}</a>` : "—"}</dd>
        <dt>Page / table</dt><dd>${f.page ? `<b>PDF page ${f.page}</b> - ` : ""}${esc(f.table_ref || "—")}${f.pdf_url ? `<div style="margin-top:6px"><a class="btn sm" href="${f.pdf_url}" target="_blank" rel="noopener">Open saved PDF at page ${f.page} ↗</a> <a class="btn sm ghost" href="#" data-lines="${f.filing.id}">Show all extracted lines</a></div>` : ""}</dd>
        <dt>Kind</dt><dd><span class="tag">${esc(f.value_kind || "published")}</span> ${f.value_kind === "calculated" ? "calculated from stored published lines" : "as published in the document"}</dd>
        <dt>Method</dt><dd>${esc(f.method || "—")}${f.ocr ? ' <span class="tag warn">OCR - check against the filing</span>' : ""}</dd>
        <dt>Review</dt><dd>${f.review_status === "disputed" ? `<span class="tag warn">disputed</span> ${esc(f.review_note || "")}` : f.review_status === "reviewed" ? `<span class="tag ok">reviewed by a person</span> ${fmt.when(f.reviewed_at)}` : f.review_status === "rejected" ? `<span class="tag bad">rejected by a person</span>` : '<span class="tag">automated checks only</span>'}
          <div class="row" style="gap:6px;margin-top:6px"><button class="btn sm" data-review="reviewed">Mark reviewed</button><button class="btn sm ghost" data-review="rejected">Reject</button>${f.review_status && f.review_status !== "disputed" ? '<button class="btn sm ghost" data-review="">Clear</button>' : ""}</div></dd>
        <dt>Extracted</dt><dd>${fmt.when(f.extracted_at)}</dd>
        <dt>First seen</dt><dd>${fmt.when(f.first_seen)}</dd>
        <dt>Last confirmed</dt><dd>${fmt.when(f.last_confirmed)} <span class="tiny muted">(re-read from its document; a quote refresh never changes this)</span></dd>
        ${f.note ? `<dt>Note</dt><dd>${esc(f.note)}</dd>` : ""}
        ${f.source ? `<dt>Source record</dt><dd class="small">#${f.source.id} · ${esc(f.source.provider)} · ${esc(f.source.label || "")} · ${fmt.when(f.source.retrieved_at)}</dd>` : ""}
        ${f.local_docs && f.local_docs.length ? `<dt>Local copy</dt><dd class="small mono">${esc(f.local_docs.join(", "))} <span class="muted">(downloaded copy kept for audit)</span></dd>` : ""}
      </dl>
      ${f.others.length ? `<h3 style="margin-top:18px">Other observations of this figure</h3><table class="tbl small"><tbody>${f.others.map(o => `<tr><td class="n">${fmt.n(o.value, 0)}</td><td>${esc(o.basis)}${o.comparative ? " · comparative" : ""}</td><td>${esc(o.title || o.doc_key.slice(0, 70))}${o.page ? " · p." + o.page : ""}</td></tr>`).join("")}</tbody></table>` : ""}`);
  }

  // ------------------------------------------------------------------ compare
  async function viewCompare(params) {
    let ids = params.ids ? params.ids.split(",") : cmp.get();
    if (params.ids) cmp.set(ids);
    view.innerHTML = `<section class="hero"><div><div class="kicker">Compare</div><h1 style="margin-top:8px">Side-by-side, on equivalent periods</h1><p>Figures are aligned on fiscal years every company reports, shown in each company's reporting currency. Ratios use one definition for all companies. Click a value to see its document.</p></div>
      <div><div class="search" style="max-width:none"><input id="cmpq" type="search" placeholder="Add a company…" style="background:var(--card);color:var(--ink);border-color:var(--rule)"><div id="cmpres" class="qres" hidden></div></div><div class="row wrap" id="chips" style="margin-top:10px;gap:6px"></div></div></section><div id="cmpbody" class="section"></div>`;
    const chips = () => { $("#chips").innerHTML = cmp.get().map(i => `<span class="chip" data-id="${i}">${esc(i)}<button aria-label="remove">×</button></span>`).join("") || '<span class="small muted">Nothing selected yet. Use “+ Compare” on a company page or search here.</span>'; $$("#chips .chip button").forEach(b => b.onclick = () => { cmp.del(b.parentNode.dataset.id); location.hash = "#/compare?ids=" + cmp.get().join(","); }); };
    chips();
    let t; $("#cmpq").oninput = (e) => { clearTimeout(t); const v = e.target.value.trim(); if (!v) { $("#cmpres").hidden = true; return; } t = setTimeout(async () => { const r = await api("/search?q=" + encodeURIComponent(v)); $("#cmpres").innerHTML = r.companies.map(c => `<a href="#" data-id="${c.id}"><b>${esc(c.ticker || "—")}</b> ${esc(c.name)}<span class="muted small" style="margin-left:auto">${esc(c.exchange_code)}</span></a>`).join("") || '<div class="grp">No matches</div>'; $("#cmpres").hidden = false; $$("#cmpres a").forEach(a => a.onclick = (ev) => { ev.preventDefault(); cmp.add(a.dataset.id); location.hash = "#/compare?ids=" + cmp.get().join(","); }); }, 150); };
    ids = cmp.get();
    if (!ids.length) { $("#cmpbody").innerHTML = '<div class="empty">Add two or more companies to compare.</div>'; return; }
    const r = await api("/compare?ids=" + ids.join(","));
    const cs = r.companies;
    names = Object.fromEntries(cs.map(c => [c.issuer.id, c.issuer.name]));
    $$("#chips .chip").forEach(ch => { const c = cs.find(x => x.issuer.id === ch.dataset.id); if (c) ch.firstChild.textContent = (c.ticker ? c.ticker + " · " : "") + c.issuer.name; });
    const yr = r.common_years[0];
    const multiCur = r.currencies.length > 1;
    const val = (c, y, m) => (c.years[y] || {})[m];
    const cell = (v, kind) => v ? `<td class="n" data-fact="${v.fact_id}" style="cursor:pointer" title="${esc(v.doc || "")}">${kind === "pct" ? fmt.n(v.value, 1) + "%" : fmt.big(v.value, v.currency)}${v.status === "restated" ? '<span class="cellflag">R</span>' : ""}</td>` : `<td class="n"><span class="na">not reported</span></td>`;
    const rat = (c, y, k) => { const x = (c.ratios || []).find(z => z.period_end.slice(0, 4) === y); return x && x[k] != null ? x[k] : null; };
    const rows = (y) => [
      ["Revenue", c => cell(val(c, y, "revenue"))], ["Operating profit", c => cell(val(c, y, "opProfit"))], ["Net profit to shareholders", c => cell(val(c, y, "npOwners"))],
      ["Operating cash flow", c => cell(val(c, y, "cfo"))], ["Capital expenditure", c => cell(val(c, y, "capex"))], ["Total assets", c => cell(val(c, y, "assets"))], ["Shareholders' equity", c => cell(val(c, y, "equity"))],
      ["Operating margin", c => pctCell(rat(c, y, "op_margin"))], ["Net margin", c => pctCell(rat(c, y, "net_margin"))], ["Capex / revenue", c => pctCell(rat(c, y, "capex_intensity"))], ["Return on equity (year-end equity)", c => pctCell(rat(c, y, "roe"))],
    ];
    const pctCell = (v) => v == null ? `<td class="n"><span class="na">—</span></td>` : `<td class="n">${fmt.n(v, 1)}%</td>`;
    $("#cmpbody").innerHTML = `
      <div class="card" style="overflow:auto"><table class="tbl cmp-table"><thead><tr><th></th>${cs.map(c => `<th class="n"><div class="cmp-head"><a href="#/c/${c.issuer.id}" style="text-transform:none;letter-spacing:0;font-size:13px;color:var(--ink)">${esc(c.issuer.name)}</a><span class="tiny">${esc(c.ticker || "")} · ${esc((c.exchange || "").split("-")[1] || "")} · ${esc(c.issuer.reporting_currency || "")}</span></div></th>`).join("")}</tr></thead><tbody>
        <tr class="sec"><td colspan="${cs.length + 1}">Market</td></tr>
        <tr><td>Last price</td>${cs.map(c => `<td class="n">${c.quote ? fmt.n(c.quote.price) + " " + esc(c.quote.currency) + `<div class="tiny muted">${fmt.date(c.quote.trade_date)} · ${esc(c.quote.provider)}</div>` : '<span class="na">not retrieved</span>'}</td>`).join("")}</tr>
        <tr><td>Change vs previous close</td>${cs.map(c => `<td class="n">${c.quote ? chgHTML(null, c.quote.change_pct) : "—"}</td>`).join("")}</tr>
        <tr><td>1-year price return</td>${cs.map(c => `<td class="n ${fmt.cls(c.return_1y)}">${c.return_1y != null ? fmt.arrow(c.return_1y) + " " + fmt.pct(c.return_1y, 1) : '<span class="na">insufficient history</span>'}</td>`).join("")}</tr>
        <tr><td>Market capitalisation</td>${cs.map(c => `<td class="n">${c.market_cap ? fmt.big(c.market_cap.value, c.market_cap.currency) + `<div class="tiny muted">${esc(c.market_cap.method)}</div>` : '<span class="na">—</span>'}</td>`).join("")}</tr>
        <tr><td>P/E (market cap ÷ FY${yr || "?"} net profit)</td>${cs.map(c => { const np = yr && val(c, yr, "npOwners"); const ok = np && c.market_cap && np.currency === c.market_cap.currency && np.value > 0; return `<td class="n">${ok ? fmt.n(c.market_cap.value / np.value, 1) + "×" : `<span class="na">${np && c.market_cap && np.currency !== c.market_cap.currency ? "currency differs" : "—"}</span>`}</td>`; }).join("")}</tr>
        ${(r.common_years.length ? r.common_years.slice(0, 3) : r.years.slice(0, 2)).map(y => `<tr class="sec"><td colspan="${cs.length + 1}">Fiscal year ${y}${r.common_years.includes(y) ? "" : " (not reported by all)"}</td></tr>` + rows(y).map(([lab, f]) => `<tr><td>${lab}</td>${cs.map(f).join("")}</tr>`).join("")).join("")}
      </tbody></table></div>
      ${multiCur ? `<div class="note small" style="margin-top:10px">Companies report in different currencies (${r.currencies.join(", ")}). Amounts are shown in each reporting currency and not converted; compare ratios across currencies.</div>` : ""}
      <div class="small muted" style="margin-top:8px">Periods: fiscal years ending ${cs.map(c => `${esc(c.issuer.name)} - month ${c.issuer.fye_month || "?"}`).join(", ")}. Operating margin = operating profit ÷ revenue; net margin = net profit attributable to shareholders ÷ revenue; ROE uses year-end equity.</div>
      <div class="section"><div class="sh"><h2>Price performance, rebased to 100</h2><span class="small muted">last ~12 months of stored closes</span></div><div class="card card-b"><div class="legend" id="cmplegend"></div><div id="cmpchart"></div></div></div>`;
    $$("#cmpbody [data-fact]").forEach(td => td.onclick = () => traceFact(td.dataset.fact));
    const cols = ["#1E6B67", "#9A5B32", "#15191F", "#6B4E9B", "#A8842A", "#2E6FA8"];
    const minD = cs.filter(c => c.spark.length).map(c => c.spark[0][0]).sort().pop();
    Charts.lineChart($("#cmpchart"), cs.map((c, i) => ({ name: c.ticker || c.issuer.name, color: cols[i], points: c.spark.filter(p => p[0] >= minD) })), { rebase: true, height: 300, area: false });
    $("#cmplegend").innerHTML = cs.map((c, i) => `<span><i style="background:${cols[i]}"></i>${esc(c.ticker || c.issuer.name)}</span>`).join("");
  }
  let names = {};

  async function viewSources() {
    const ps = await api("/providers");
    view.innerHTML = `<section class="hero"><div><div class="kicker">Sources & coverage</div><h1 style="margin-top:8px">Where the data comes from</h1><p>Providers are registered by capability and market. Adding a provider module makes it available to every screen without changes to the interface.</p></div></section>
      <div class="section"><div class="card"><table class="tbl"><thead><tr><th>Provider</th><th>Trust</th><th>Supplies</th><th>Markets</th><th>Terms / notes</th></tr></thead><tbody>${ps.map(p => `<tr><td><b>${esc(p.name)}</b>${p.homepage ? `<div class="tiny"><a href="${esc(p.homepage)}" target="_blank" rel="noopener">${esc(p.homepage)}</a></div>` : ""}</td><td><span class="tag ${["exchange", "regulator", "issuer", "index-provider"].includes(p.trust) ? "teal" : p.trust === "reference" ? "warn" : ""}">${esc(p.trustLabel)}</span></td><td class="small">${p.capabilities.join(", ")}</td><td class="small">${p.markets.join(" ")}</td><td class="small muted">${esc(p.terms)}</td></tr>`).join("")}</tbody></table></div></div>`;
  }

  // ------------------------------------------------------------------ about the desk and its creator (#/about)
  // Static, approved text and contact links only: no form, no backend. Distinct from the footer's
  // "About this installation" drawer, which shows the running copy's folder, build and database.
  const ABOUT_CONTACTS = [
    { kind: "mail", href: "mailto:SherifKaroub83@gmail.com", label: "Email", value: "SherifKaroub83@gmail.com", aria: "Email Sherif Karoub at SherifKaroub83@gmail.com" },
    { kind: "wa", href: "https://wa.me/966565318694", label: "WhatsApp · Saudi Arabia", value: "+966 56 531 8694", flag: "sa", aria: "WhatsApp Sherif Karoub, Saudi Arabia number +966 56 531 8694 (opens in a new tab)" },
    { kind: "wa", href: "https://wa.me/201095253921", label: "WhatsApp · Egypt", value: "+20 109 525 3921", flag: "eg", aria: "WhatsApp Sherif Karoub, Egypt number +20 109 525 3921 (opens in a new tab)" },
    { kind: "in", href: "https://www.linkedin.com/in/sherif-karoub/", label: "LinkedIn", value: "linkedin.com/in/sherif-karoub", aria: "Sherif Karoub on LinkedIn (opens in a new tab)" },
  ];
  const ABOUT_ICONS = {
    mail: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5.5" width="18" height="13" rx="2.5" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="m4 7.5 8 6 8-6" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></svg>',
    wa: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.2a8.8 8.8 0 0 0-7.6 13.2L3.3 20.7l4.4-1.1A8.8 8.8 0 1 0 12 3.2z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><path d="M9.2 7.9c.3-.1.6 0 .7.3l.8 1.8c.1.3 0 .5-.2.7l-.6.6a7 7 0 0 0 2.9 2.9l.6-.6c.2-.2.5-.3.7-.2l1.8.8c.3.1.4.4.3.7-.3 1-1.2 1.6-2.2 1.5A7.6 7.6 0 0 1 7.6 10c-.1-1 .5-1.9 1.6-2.1z" fill="currentColor"/></svg>',
    in: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="3.5" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M7.6 10.2v6.3M7.6 7.4v.1M11.2 16.5v-6.3m0 2.9c0-1.7 1-2.9 2.5-2.9s2.3 1 2.3 2.8v3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
  };
  function viewAboutPage() {
    const contact = (c) => `<li><a class="ab-contact" href="${c.href}"${c.kind === "mail" ? "" : ' target="_blank" rel="noopener noreferrer"'} aria-label="${esc(c.aria)}">
        <span class="ab-cic ab-${c.kind}">${ABOUT_ICONS[c.kind]}</span>
        <span class="ab-ctext"><span class="ab-clabel">${c.flag ? `<img src="/static/flags/${c.flag}.svg" alt="" width="18" height="12">` : ""}${esc(c.label)}</span><span class="ab-cvalue">${esc(c.value)}</span></span>
        <svg class="ab-go" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></a></li>`;
    const flags = [["eg", "Egypt"], ["sa", "Saudi Arabia"], ["ae", "UAE"], ["us", "United States"]];
    view.innerHTML = `<article class="ab" aria-labelledby="abh" data-title="About">
      <header class="ab-hero">
        <div class="kicker ab-kick">About</div>
        <h1 id="abh">Equity Research Desk</h1>
        <p class="ab-lede">Equity Research Desk brings market information, company financials, comparisons and investment simulations together for Egypt, Saudi Arabia, the UAE and the United States. It aims to make financial information easier to explore, understand and trace back to its sources.</p>
        <ul class="ab-mkts" aria-label="Markets covered">${flags.map(([f, n]) => `<li><img src="/static/flags/${f}.svg" alt="" width="21" height="14">${n}</li>`).join("")}</ul>
      </header>
      <div class="ab-grid">
        <div class="ab-main">
          <section class="ab-sec" aria-labelledby="abvibe">
            <h2 id="abvibe">Built with vibe coding</h2>
            <p>This system was built through vibe coding: using AI-assisted development to turn financial experience and product ideas into a working application. Its development combines human direction, financial judgment and iterative testing with AI assistance.</p>
          </section>
          <section class="ab-sec ab-creator" aria-labelledby="abme">
            <h2 id="abme">About the creator</h2>
            <div class="ab-person"><span class="ab-mono" aria-hidden="true">SK</span><div><div class="ab-name">Sherif Karoub</div><div class="ab-role">Finance professional · Riyadh</div></div></div>
            <p>Sherif Karoub is an Egyptian finance professional based in Riyadh, with experience in financial management, budgeting and business analysis. He is pursuing an MBA focused on AI applications in business and enjoys turning financial ideas into practical tools, which is how this desk came about.</p>
          </section>
        </div>
        <aside class="ab-side" aria-labelledby="abcontact">
          <section class="ab-card">
            <h2 id="abcontact">Get in touch</h2>
            <p class="ab-cname">Sherif Karoub</p>
            <ul class="ab-contacts">${ABOUT_CONTACTS.map(contact).join("")}</ul>
          </section>
        </aside>
      </div>
      <p class="ab-note" role="note">Market data may be delayed or incomplete. Simulations use virtual money, and nothing here is investment advice. The software was written with AI assistance and financial figures are extracted automatically, so check important numbers against the original documents. Technical details of this copy are under <a href="#" id="abinstall">About this installation</a>.</p>
    </article>`;
    $("#abinstall").onclick = (e) => { e.preventDefault(); aboutView(); };
  }

  // ------------------------------------------------------------------ router
  // ------------------------------------------------------------------ navigation shell: glass sidebar
  // Expanded (icons + labels) or collapsed (icon rail with tooltips), remembered in localStorage; on narrow screens an
  // overlay drawer. Research market (#/m/..) and the active simulation wallet are separate contexts: the header chip
  // always shows the simulation and wallet that will receive orders.
  const sb = {
    el: $("#sidebar"),
    narrow: () => window.matchMedia("(max-width: 900px)").matches,
    collapsed: () => document.documentElement.classList.contains("sb-collapsed"),
    setCollapsed(on) {
      document.documentElement.classList.toggle("sb-collapsed", on);
      try { localStorage.setItem("nav.collapsed", on ? "1" : "0"); } catch { }
      const b = $("#sbtoggle"); b.setAttribute("aria-expanded", String(!on)); b.setAttribute("aria-label", on ? "Expand navigation" : "Collapse navigation");
      tipHide();
    },
    open() { document.documentElement.classList.add("sb-open"); $("#sbscrim").hidden = false; $("#sbopen").setAttribute("aria-expanded", "true"); const f = $(".sb-nav a, .sb-nav button", this.el); if (f) f.focus(); },
    close() { document.documentElement.classList.remove("sb-open"); $("#sbscrim").hidden = true; $("#sbopen").setAttribute("aria-expanded", "false"); },
    mark(parts) {
      tipHide();
      const key = parts[0] === "m" ? "m-" + (parts[1] || "").toUpperCase() : (parts[0] === "sims" || parts[0] === "sim") ? "sims" : parts[0] || "";
      $$(".sb-nav [data-nav]").forEach(a => { const on = a.dataset.nav === key; a.classList.toggle("on", on); if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
      if (this.narrow()) this.close();
    },
  };
  const tipFly = $("#tipfly");
  const tipShow = (el) => { if (!sb.collapsed() || sb.narrow()) return; const r = el.getBoundingClientRect(); tipFly.textContent = el.dataset.tip; tipFly.hidden = false; tipFly.style.top = (r.top + r.height / 2) + "px"; tipFly.style.left = (r.right + 10) + "px"; };
  const tipHide = () => { tipFly.hidden = true; };
  window.addEventListener("scroll", () => tipHide(), { passive: true });
  $("#sidebar .sb-nav").addEventListener("scroll", () => tipHide(), { passive: true });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") tipHide(); });
  $$("#sidebar [data-tip]").forEach(el => { el.addEventListener("mouseenter", () => tipShow(el)); el.addEventListener("mouseleave", tipHide); el.addEventListener("focus", () => tipShow(el)); el.addEventListener("blur", tipHide); });
  $("#sbtoggle").onclick = () => sb.narrow() ? sb.close() : sb.setCollapsed(!sb.collapsed());
  $("#sbtoggle").setAttribute("aria-expanded", String(!sb.collapsed()));
  $("#sbtoggle").setAttribute("aria-label", sb.collapsed() ? "Expand navigation" : "Collapse navigation");
  $("#sbopen").onclick = () => sb.open();
  $("#sbscrim").onclick = () => sb.close();
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && document.documentElement.classList.contains("sb-open")) sb.close();
    if (e.key === "[" && e.ctrlKey) { e.preventDefault(); sb.setCollapsed(!sb.collapsed()); }
  });
  // arrow keys move between navigation items (Home / End jump)
  $("#sidebar").addEventListener("keydown", (e) => {
    const items = $$(".sb-nav a, .sb-nav button, .sb-user", $("#sidebar")), i = items.indexOf(document.activeElement);
    if (i < 0) return;
    const go = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: items.length - 1 }[e.key];
    if (go === undefined) return;
    e.preventDefault(); items[(go + items.length) % items.length].focus();
  });
  $("#sbsettings").onclick = () => {
    drawer.open('<div class="kicker">Local user</div><h3>Settings</h3>', `
      <div class="small muted">This desk is a single-user local installation: simulations and preferences belong to the local user of this computer.</div>
      <div class="setlist"><label class="chk"><input type="checkbox" id="setsb" ${sb.collapsed() ? "checked" : ""}> Collapse the navigation to an icon rail <span class="tiny muted">(Ctrl + [)</span></label>
      <label class="chk"><input type="checkbox" id="settk" ${$("#ticker").classList.contains("paused") ? "checked" : ""}> Pause the market ticker</label></div>
      <div class="row" style="gap:8px;margin-top:14px"><a class="btn" href="#/sims">My Simulations</a><button class="btn ghost" id="setabout">About this installation</button></div>`);
    $("#setsb").onchange = (e) => sb.setCollapsed(e.target.checked);
    $("#settk").onchange = () => $("#tkpause").click();
    $("#setabout").onclick = () => $("#aboutlink").click();
  };

  // ------------------------------------------------------------------ investment simulations (virtual money)
  // My Simulations (#/sims), setup (#/sims/new, #/sims/<id>/setup), dashboard (#/sim/<id>, #/sim/<id>/<market>),
  // holding view (#/sim/<id>/p/<listing>), order ticket (drawer). Every number comes from /api/sims (app/sim.py);
  // amounts arrive as exact decimal text and are only formatted here.
  const SIMM = { EG: ["Egypt", "EGP", "EGX"], SA: ["Saudi Arabia", "SAR", "Tadawul · Nomu"], AE: ["UAE", "AED", "ADX · DFM · Nasdaq Dubai"], US: ["USA", "USD", "NYSE · Nasdaq · Cboe"] };
  const MKTS = ["EG", "SA", "AE", "US"];
  const simCache = {};
  const simApi = async (p, body) => {
    const r = await fetch("/api" + p, body !== undefined ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || `${r.status} ${p}`);
    return d;
  };
  const num = (v) => v == null ? null : Number(v);
  const money = (v, c, d = 2) => v == null ? "—" : `${c ? c + " " : ""}${fmt.n(num(v), d)}`;
  const signed = (v, c) => v == null ? "—" : `<span class="${fmt.cls(num(v))}">${num(v) > 0 ? "+" : num(v) < 0 ? "−" : ""}${c ? c + " " : ""}${fmt.n(Math.abs(num(v)))}</span>`;
  const pctS = (v) => v == null ? "—" : `<span class="${fmt.cls(num(v))}">${fmt.pct(num(v))}</span>`;
  const qtyS = (v) => v == null ? "—" : Number(v).toLocaleString("en-US", { maximumFractionDigits: 4 });
  const codeChip = (m, on) => `<span class="mchip ${on ? "on" : ""}" title="${esc(SIMM[m][0])}">${m}</span>`;
  const qstateTag = (q) => q && q.state ? `<span class="tag ${({ live: "ok", delayed: "ok", session_close: "teal", previous_close: "warn", stale: "bad", unavailable: "bad" })[q.state.state] || ""}" title="${esc(q.state.detail)}">${esc(q.state.label)}</span>` : "";
  const ORDST = { pending: ["waiting", "copper"], filled: ["filled", "ok"], cancelled: ["cancelled", ""], rejected: ["rejected", "bad"], expired: ["expired", "warn"] };
  const orderDesc = (o) => `${o.side === "buy" ? "Buy" : "Sell"} ${qtyS(o.qty)} · ${o.type === "market" ? "market" : o.type === "limit" ? "limit " + fmt.n(num(o.limit_price), 2) : "stop " + fmt.n(num(o.stop_price), 2)} · ${o.tif === "day" ? `day (${fmt.date(o.session_date)})` : "good till cancelled"}`;
  const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random());
  const clearSimCache = () => Object.keys(simCache).forEach(k => delete simCache[k]);
  const SIMHELP = `<details class="simhelp"><summary>How the simulation works</summary><div class="small">
      <p><b>Virtual money, simulated fills.</b> No order leaves this application. An order can only be filled by a price observed <i>after</i> you submitted it, for the same listing and in its trading currency. Each fill records the observation, its time, source and the rule applied.</p>
      <p><b>Delayed and end-of-day data.</b> Egyptian main-market prices are the EGX market watch, about 15 minutes behind; a market order placed while EGX is open fills at the first observation made after submission (usually 15–20 minutes later). Listings priced only from end-of-day sources fill at the close of the session they execute in (<i>end-of-day simulation</i>). Daily highs and lows are never used.</p>
      <p><b>Order types.</b> Market: first eligible observation. Limit: a buy fills only at or below its limit, a sell at or above, at the observed price. Stop: triggers when an observation reaches the stop and fills at that observation's price, so a gap fills at the gapped price. Day orders live for one session; good-till-cancelled orders for 90 days.</p>
      <p><b>Market wallets.</b> Each selected market has its own wallet in its own currency. Orders draw only on the wallet of the listing's market; money never moves between markets on its own. A listing quoted in another currency (e.g. USD on Nasdaq Dubai) needs a sub-balance in that wallet, funded by an explicit conversion whose rate and cost are shown first.</p>
      <p><b>Assumptions.</b> Whole shares; full fills; no bid/ask spread (the sources publish none); fees, slippage and FX spread are this simulation's assumptions, not a brokerage schedule. Changes apply from the moment you save them and are kept in the history.</p>
      <p><b>Returns.</b> Investment gain = value − money you added (opening budgets, monthly top-ups, deposits − withdrawals). Return % uses the Modified Dietz method, so contributions never count as performance. "All markets" converts every wallet at the dated FX rates shown.</p>
      <p><b>Contributions.</b> Credited at 00:00 Riyadh time (UTC+3) on the chosen day; a day beyond a month's end uses its last day; missed months are credited once when the app starts again.</p>
      <p><b>Corporate actions.</b> Whole-number splits and cash dividends from the stored price history are applied to shares held before their date; anything else is listed for review.</p></div></details>`;

  // ---- active simulation context (header chip)
  let simCtx = null;
  async function loadSimCtx() {
    try { const d = await simApi("/sims"); simCtx = d; paintSimCtx(); const n = d.simulations.length; const b = $("#sbsimcount"); b.hidden = !n; b.textContent = n; } catch { }
  }
  function paintSimCtx() {
    const host = $("#simctx"); if (!host || !simCtx) return;
    const a = simCtx.active, act = simCtx.simulations.filter(s => s.status === "active");
    host.innerHTML = a ? `<button class="ctxchip" id="ctxbtn" aria-haspopup="true" aria-expanded="false" title="Orders go to this simulation and wallet"><span class="ctx-dot" aria-hidden="true"></span><span class="ctx-k">Simulation</span><b>${esc(a.name)}</b>${a.market ? `<span class="ctx-w">${a.market} wallet</span>` : ""}</button>`
      : `<a class="ctxchip ghost" href="#/sims">${act.length ? "Choose a simulation" : "Start a simulation"}</a>`;
    const b = $("#ctxbtn"); if (!b) return;
    b.onclick = (e) => {
      e.stopPropagation();
      let m = $("#ctxmenu"); if (m) { m.remove(); b.setAttribute("aria-expanded", "false"); return; }
      m = document.createElement("div"); m.id = "ctxmenu"; m.className = "ctxmenu"; m.setAttribute("role", "menu");
      m.innerHTML = `<div class="tiny muted" style="padding:6px 12px">Switch simulation</div>${act.map(s => `<button role="menuitem" data-s="${esc(s.id)}" class="${s.id === a.sim ? "on" : ""}"><b>${esc(s.name)}</b><span>${s.markets.map(x => x).join(" · ")}</span></button>`).join("")}
        <a role="menuitem" href="#/sim/${esc(a.sim)}${a.market ? "/" + a.market : ""}">Open dashboard</a><a role="menuitem" href="#/sims">My Simulations</a>`;
      host.appendChild(m); b.setAttribute("aria-expanded", "true");
      const f = $("button,a", m); if (f) f.focus();
      $$("[data-s]", m).forEach(x => x.onclick = async () => { await simApi("/sims/active", { sim: x.dataset.s }); m.remove(); await loadSimCtx(); clearSimCache(); if (location.hash.startsWith("#/sim/")) location.hash = "#/sim/" + x.dataset.s; });
      $$("a", m).forEach(x => x.addEventListener("click", () => m.remove()));
      setTimeout(() => document.addEventListener("click", function off(ev) { if (!m.contains(ev.target)) { m.remove(); b.setAttribute("aria-expanded", "false"); document.removeEventListener("click", off); } }), 0);
    };
  }
  const setActive = async (sid, market) => { try { await simApi("/sims/active", { sim: sid, market: market || null }); await loadSimCtx(); } catch { } };

  // ---- My Simulations
  async function viewSims() {
    view.innerHTML = `<div class="sims"><section class="sims-head"><div><div class="kicker">Simulation · virtual money</div><h1>My Simulations</h1>
        <p class="sims-sub">Practise strategies with virtual money. Each simulation keeps its own market wallets, orders, contributions and history.</p></div>
        <a class="btn primary big" href="#/sims/new"><span aria-hidden="true">＋</span> New Simulation</a></section><div id="simslist" aria-busy="true">${simsSkeleton()}</div></div>`;
    let d; try { d = await simApi("/sims"); } catch (e) { $("#simslist").innerHTML = `<div class="loadfail">Simulations could not be loaded: ${esc(e.message)} <button class="btn sm" onclick="location.reload()">Retry</button></div>`; return; }
    simCtx = d; paintSimCtx();
    const host = $("#simslist"); host.setAttribute("aria-busy", "false");
    if (!d.simulations.length) { host.innerHTML = simsEmpty(); return; }
    const act = d.simulations.filter(s => s.status === "active");
    host.innerHTML = `<div class="simcards">${d.simulations.map(s => simCard(s, d.active)).join("")}</div>
      ${act.length > 1 ? `<section class="section"><div class="sh"><h2>Compare strategies</h2><span class="small muted">return is contribution-aware (Modified Dietz); values in each simulation's reporting currency</span></div>
        <div class="card"><table class="tbl"><thead><tr><th>Simulation</th><th>Markets</th><th class="n">Value</th><th class="n">Money added</th><th class="n">Investment gain</th><th class="n">Return</th><th class="n">Positions</th></tr></thead><tbody>
        ${act.slice().sort((a, b) => num(b.return_pct || 0) - num(a.return_pct || 0)).map(s => `<tr class="click" data-open="${esc(s.id)}"><td><b>${esc(s.name)}</b><div class="tiny muted">since ${fmt.date(s.started_at)}</div></td><td>${s.markets.map(m => codeChip(m)).join("")}</td><td class="n num">${money(s.value, s.reporting_currency)}</td><td class="n num">${money(s.contributions, s.reporting_currency)}</td><td class="n num">${signed(s.gain, s.reporting_currency)}</td><td class="n num">${pctS(s.return_pct)}</td><td class="n num">${s.positions ?? "—"}</td></tr>`).join("")}</tbody></table></div></section>` : ""}`;
    $$("[data-open]", host).forEach(x => x.onclick = (e) => { if (e.target.closest("button,a")) return; location.hash = "#/sim/" + x.dataset.open; });
    $$("[data-spark]", host).forEach(x => { const s = d.simulations.find(y => y.id === x.dataset.spark); if (s && s.spark && s.spark.length > 1) x.innerHTML = Charts.spark(s.spark, 220, 40, num(s.gain) < 0 ? "#B3261E" : "#0D6B66"); });
    $$("[data-act]", host).forEach(b => b.onclick = async (e) => {
      e.stopPropagation(); const id = b.dataset.id, s = d.simulations.find(y => y.id === id);
      try {
        if (b.dataset.act === "rename") { const n = prompt("Rename simulation", s.name); if (n && n.trim()) { await simApi(`/sims/${id}/rename`, { name: n.trim() }); } }
        if (b.dataset.act === "duplicate") { const c = await simApi(`/sims/${id}/duplicate`, {}); location.hash = `#/sims/${c.id}/setup`; return; }
        if (b.dataset.act === "delete" && confirm(`Delete the draft “${s.name}”? It has no money or orders.`)) await simApi(`/sims/${id}/delete`, {});
        loadSimCtx(); viewSims();
      } catch (er) { alert(er.message); }
    });
  }
  const simsSkeleton = () => `<div class="simcards">${Array.from({ length: 3 }, () => `<div class="simcard" aria-hidden="true">${SK("60%", 20)}${SK("40%", 12, "margin-top:10px")}${SK("70%", 34, "margin-top:22px")}${SK("100%", 40, "margin-top:14px")}${SK("50%", 12, "margin-top:14px")}</div>`).join("")}</div>`;
  const simsEmpty = () => `<section class="simintro"><div><h2>Try an investment strategy without risking money.</h2>
      <p>Choose the markets you want to invest in, give each one a starting budget and an optional monthly top-up, then trade real listings at prices observed by this desk.</p>
      <ol class="steps"><li><b>Pick markets</b><span>Egypt, Saudi Arabia, the UAE and the USA - each gets its own wallet in its own currency.</span></li>
        <li><b>Set budgets</b><span>Starting money and monthly contributions per market.</span></li>
        <li><b>Name it and start</b><span>Review the conditions, press Start Simulation, then trade from any company page.</span></li></ol>
      <a class="btn primary big" href="#/sims/new">Create your first simulation</a></div>
      <div class="simintro-art" aria-hidden="true"><div class="ia-card"><span class="mchip on">EG</span><b>EGP 100,000</b><i style="width:72%"></i></div><div class="ia-card"><span class="mchip on">US</span><b>USD 5,000</b><i style="width:46%"></i></div><div class="ia-card"><span class="mchip on">SA</span><b>SAR 25,000</b><i style="width:58%"></i></div></div></section>`;
  function simCard(s, active) {
    const cur = active && active.sim === s.id;
    if (s.status === "draft") {
      const mk = Object.keys((s.setup || {}).markets || {});
      return `<article class="simcard draft"><div class="row between"><span class="tag warn">Draft</span><span class="tiny muted">saved ${esc(fmt.ago(s.updated_at || s.created_at))}</span></div>
        <h3>${esc(s.name)}</h3><div class="mchips">${mk.length ? mk.map(m => codeChip(m)).join("") : '<span class="tiny muted">no markets yet</span>'}</div>
        <div class="small muted" style="margin:12px 0 auto">${mk.map(m => `${SIMM[m][1]} ${fmt.n(num(s.setup.markets[m].budget), 0)}`).join(" · ") || "Setup not finished"}. No money is funded until you start it.</div>
        <div class="row simcard-actions"><a class="btn primary sm" href="#/sims/${esc(s.id)}/setup">Continue setup</a><button class="btn ghost sm" data-act="duplicate" data-id="${esc(s.id)}">Duplicate</button><button class="btn ghost sm" data-act="delete" data-id="${esc(s.id)}">Delete</button></div></article>`;
    }
    return `<article class="simcard ${cur ? "current" : ""}" data-open="${esc(s.id)}" tabindex="0"><div class="row between"><span class="tag ok">Active</span>${cur ? '<span class="tag teal">Current</span>' : `<span class="tiny muted">since ${fmt.date(s.started_at)}</span>`}</div>
      <h3>${esc(s.name)}</h3><div class="mchips">${s.markets.map(m => codeChip(m)).join("")}</div>
      <div class="simcard-v"><span class="num">${s.value != null ? fmt.n(num(s.value)) : "—"}</span><small>${esc(s.reporting_currency || "")}</small></div>
      <div class="small">${s.return_pct != null ? pctS(s.return_pct) : "—"} return · gain ${signed(s.gain, s.reporting_currency)}</div>
      <div class="simcard-spark" data-spark="${esc(s.id)}"></div>
      <div class="tiny muted">${s.positions || 0} position${s.positions === 1 ? "" : "s"} · ${s.open_orders || 0} order${s.open_orders === 1 ? "" : "s"} waiting · started ${fmt.date(s.started_at)}${s.limitations ? ` · ${s.limitations} valuation limit${s.limitations > 1 ? "s" : ""}` : ""}</div>
      <div class="row simcard-actions"><a class="btn primary sm" href="#/sim/${esc(s.id)}">Open</a><button class="btn ghost sm" data-act="rename" data-id="${esc(s.id)}">Rename</button><button class="btn ghost sm" data-act="duplicate" data-id="${esc(s.id)}">Duplicate setup</button></div></article>`;
  }

  // ---- setup flow (draft -> review -> Start Simulation)
  async function viewSimSetup(id, params) {
    let defs; try { defs = await simApi("/sims"); } catch (e) { view.innerHTML = `<div class="loadfail">${esc(e.message)}</div>`; return; }
    let draft = null;
    if (id) { try { draft = await simApi(`/sims/${id}`); } catch (e) { view.innerHTML = `<div class="loadfail">Simulation not found.</div>`; return; } if (draft.status !== "draft") { location.hash = "#/sim/" + id; return; } }
    const today = new Date().toISOString().slice(0, 10);
    const base = draft ? draft.setup : null;
    const st = {
      id: draft ? draft.id : null, step: draft ? 2 : (params.m ? 2 : 1), name: base ? base.name : "",
      markets: base ? JSON.parse(JSON.stringify(base.markets)) : (params.m && SIMM[params.m] ? { [params.m]: null } : {}),
      settings: base ? JSON.parse(JSON.stringify(base.settings)) : JSON.parse(JSON.stringify(defs.default_settings)),
    };
    MKTS.forEach(m => { if (m in st.markets && !st.markets[m]) st.markets[m] = { budget: defs.markets.find(x => x.code === m).suggested_budget, monthly: { amount: "0", day: 1, start_date: today, enabled: false } }; });
    const STEPS = ["Markets", "Budgets", "Name & conditions", "Review"];
    const body = () => ({ name: st.name || "Untitled simulation", markets: st.markets, settings: st.settings });
    const save = async () => { const r = st.id ? await simApi(`/sims/${st.id}/draft`, body()) : await simApi("/sims", body()); st.id = r.id; if (!id) history.replaceState(null, "", `#/sims/${r.id}/setup`); return r; };
    const paint = () => {
      const sel = MKTS.filter(m => m in st.markets);
      view.innerHTML = `<div class="setup"><div class="kicker"><a href="#/sims">My Simulations</a> · ${st.id ? "draft" : "new simulation"}</div>
        <h1>${esc(st.name || "New simulation")}</h1>
        <ol class="stepper" aria-label="Setup steps">${STEPS.map((s, i) => `<li class="${i + 1 === st.step ? "on" : i + 1 < st.step ? "done" : ""}" ${i + 1 === st.step ? 'aria-current="step"' : ""}><button data-step="${i + 1}" ${i + 1 > 1 && !sel.length ? "disabled" : ""}><span>${i + 1 < st.step ? "✓" : i + 1}</span>${s}</button></li>`).join("")}</ol>
        <div class="setup-body card" id="setupbody">${[step1, step2, step3, step4][st.step - 1](sel)}</div>
        <div class="setup-foot"><div class="small muted" id="setupmsg" aria-live="polite">${st.id ? "Draft saved - you can leave and continue later. Drafts hold no money, orders or scheduled deposits." : "Nothing is saved until you press Save draft or continue."}</div>
          <div class="row" style="gap:8px">${st.step > 1 ? '<button class="btn ghost" id="setback">Back</button>' : ""}<button class="btn" id="setsave">Save draft</button>
          ${st.step < 4 ? `<button class="btn primary" id="setnext" ${!sel.length ? "disabled" : ""}>Continue</button>` : '<button class="btn primary big" id="setstart">Start Simulation</button>'}</div></div></div>`;
      bind(sel);
    };
    const step1 = () => `<h2>Which markets will this simulation invest in?</h2><p class="small muted">Each market gets its own wallet in its own currency. Money stays in its market; you can add more later.</p>
      <div class="mtiles" role="group" aria-label="Markets">${MKTS.map(m => `<button class="mtile ${m in st.markets ? "on" : ""}" data-m="${m}" aria-pressed="${m in st.markets}"><span class="mchip ${m in st.markets ? "on" : ""}">${m}</span><b>${SIMM[m][0]}</b><span class="tiny muted">${SIMM[m][2]}</span><span class="mt-ccy">${SIMM[m][1]} wallet</span><span class="mt-check" aria-hidden="true">✓</span></button>`).join("")}</div>`;
    const step2 = (sel) => `<h2>Starting budget and monthly top-up</h2><p class="small muted">Budgets are in each wallet's currency. Monthly top-ups are optional virtual contributions, credited at 00:00 Riyadh time; a day after a month's end uses its last day.</p>
      ${sel.map(m => { const v = st.markets[m], mo = v.monthly; return `<div class="budrow"><div class="budm">${codeChip(m, true)}<div><b>${SIMM[m][0]}</b><div class="tiny muted">${SIMM[m][1]} wallet</div></div></div>
        <label>Starting budget<span class="inwrap"><i>${SIMM[m][1]}</i><input data-b="${m}" inputmode="decimal" value="${esc(v.budget)}"></span></label>
        <label class="chk"><input type="checkbox" data-me="${m}" ${mo.enabled ? "checked" : ""}> Monthly top-up</label>
        <label>Amount<span class="inwrap"><i>${SIMM[m][1]}</i><input data-ma="${m}" inputmode="decimal" value="${esc(num(mo.amount) ? mo.amount : "")}" placeholder="0" ${mo.enabled ? "" : "disabled"}></span></label>
        <label>Day<input data-md="${m}" type="number" min="1" max="31" value="${esc(mo.day)}" ${mo.enabled ? "" : "disabled"}></label>
        <label>From<input data-ms="${m}" type="date" min="${today}" value="${esc(mo.start_date && mo.start_date >= today ? mo.start_date : today)}" ${mo.enabled ? "" : "disabled"}></label></div>`; }).join("")}`;
    const step3 = (sel) => `<h2>Name and conditions</h2>
      <label class="bigfield">Simulation name<input id="setname" maxlength="80" value="${esc(st.name)}" placeholder="e.g. Egypt dividend strategy"></label>
      <div class="condgrid"><div><h3>Fees</h3><p class="tiny muted">Per trade, % of value with an optional minimum - a simulation assumption, not a brokerage schedule.</p>
        ${sel.map(m => `<div class="feerow">${codeChip(m, true)}<label>Fee %<input data-fp="${m}" inputmode="decimal" value="${esc(st.settings.fees[m].pct)}"></label><label>Minimum (${SIMM[m][1]})<input data-fm="${m}" inputmode="decimal" value="${esc(st.settings.fees[m].min)}"></label></div>`).join("")}</div>
        <div><h3>Execution</h3><label>Slippage (basis points)<input id="setslip" inputmode="decimal" value="${esc(st.settings.slippage_bps)}"></label>
        <label>FX spread for conversions %<input id="setfx" inputmode="decimal" value="${esc(st.settings.fx_spread_pct)}"></label>
        <label>Reporting currency for "All markets"<select id="setrc">${["EGP", "SAR", "AED", "USD"].map(c => `<option ${c === st.settings.reporting_currency ? "selected" : ""}>${c}</option>`).join("")}</select></label>
        <div class="tiny muted" style="margin-top:8px"><b>Quote execution:</b> orders fill only from prices observed after submission - delayed intraday where the desk has them (EGX), otherwise the session close (end-of-day simulation). Whole shares, full fills, no bid/ask spread.</div></div></div>`;
    const step4 = (sel) => `<h2>Review</h2><div class="review"><div class="rv-name"><span class="tiny muted">Simulation</span><b>${esc(st.name || "Untitled simulation")}</b></div>
      <table class="tbl"><thead><tr><th>Wallet</th><th class="n">Starting budget</th><th>Monthly top-up</th><th class="n">Fee</th></tr></thead><tbody>
      ${sel.map(m => { const v = st.markets[m], mo = v.monthly; return `<tr><td>${codeChip(m, true)} ${SIMM[m][0]}</td><td class="n num">${money(v.budget, SIMM[m][1])}</td><td>${mo.enabled && num(mo.amount) > 0 ? `${money(mo.amount, SIMM[m][1])} on day ${mo.day}, from ${fmt.date(mo.start_date)}` : '<span class="muted">none</span>'}</td><td class="n">${esc(st.settings.fees[m].pct)}%${num(st.settings.fees[m].min) ? ` (min ${esc(st.settings.fees[m].min)})` : ""}</td></tr>`; }).join("")}</tbody></table>
      <div class="rv-cond small"><span>Slippage <b>${esc(st.settings.slippage_bps)} bps</b></span><span>FX spread <b>${esc(st.settings.fx_spread_pct)}%</b></span><span>Reporting currency <b>${esc(st.settings.reporting_currency)}</b></span><span>Execution <b>prices observed after submission</b></span></div>
      <div class="note small">Starting funds each wallet once with its budget; the start time is recorded and orders can be placed right away. Opening budgets stay in the history as they are; later cash changes are dated entries.</div></div>`;
    const collect = () => {
      const n = $("#setname"); if (n) st.name = n.value.trim();
      $$("[data-b]").forEach(i => st.markets[i.dataset.b].budget = i.value.trim());
      $$("[data-me]").forEach(i => st.markets[i.dataset.me].monthly.enabled = i.checked);
      $$("[data-ma]").forEach(i => st.markets[i.dataset.ma].monthly.amount = i.value.trim() || "0");
      $$("[data-md]").forEach(i => st.markets[i.dataset.md].monthly.day = +i.value || 1);
      $$("[data-ms]").forEach(i => st.markets[i.dataset.ms].monthly.start_date = i.value);
      $$("[data-fp]").forEach(i => st.settings.fees[i.dataset.fp].pct = i.value.trim());
      $$("[data-fm]").forEach(i => st.settings.fees[i.dataset.fm].min = i.value.trim());
      if ($("#setslip")) st.settings.slippage_bps = $("#setslip").value.trim();
      if ($("#setfx")) st.settings.fx_spread_pct = $("#setfx").value.trim();
      if ($("#setrc")) st.settings.reporting_currency = $("#setrc").value;
    };
    const msg = (t, bad) => { const e = $("#setupmsg"); e.textContent = t; e.classList.toggle("bad-t", !!bad); };
    const go = async (step) => { collect(); if (step > st.step) { try { await save(); } catch (e) { msg(e.message, true); return; } } st.step = step; paint(); const h = $("#setupbody h2"); if (h) { h.setAttribute("tabindex", "-1"); h.focus(); } };
    const bind = () => {
      $$(".mtile").forEach(b => b.onclick = () => { const m = b.dataset.m; if (m in st.markets) delete st.markets[m]; else st.markets[m] = { budget: defs.markets.find(x => x.code === m).suggested_budget, monthly: { amount: "0", day: 1, start_date: today, enabled: false } }; paint(); });
      $$("[data-me]").forEach(i => i.onchange = () => { collect(); paint(); });
      $$("[data-step]").forEach(b => b.onclick = () => go(+b.dataset.step));
      if ($("#setback")) $("#setback").onclick = () => { collect(); st.step--; paint(); };
      if ($("#setnext")) $("#setnext").onclick = () => go(st.step + 1);
      $("#setsave").onclick = async () => { collect(); try { await save(); msg("Draft saved " + new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }) + ". It holds no money, orders or scheduled deposits until you start it."); loadSimCtx(); } catch (e) { msg(e.message, true); } };
      if ($("#setname")) $("#setname").oninput = (e) => { st.name = e.target.value; $(".setup h1").textContent = st.name || "New simulation"; };
      if ($("#setstart")) $("#setstart").onclick = async () => {
        const b = $("#setstart"); b.disabled = true; b.innerHTML = '<span class="spin"></span> Starting…';
        try { await save(); const r = await simApi(`/sims/${st.id}/start`, {}); await setActive(r.id, r.markets.length === 1 ? r.markets[0] : null); clearSimCache(); location.hash = "#/sim/" + r.id + (r.markets.length === 1 ? "/" + r.markets[0] : ""); }
        catch (e) { msg(e.message, true); b.disabled = false; b.textContent = "Start Simulation"; }
      };
    };
    paint();
  }

  // ---- order ticket: which simulation and wallet receives the order is always visible
  async function openTicket(lid, preset) {
    preset = preset || {};
    drawer.open('<div class="kicker">Simulated order</div><h3>Order ticket</h3>', `${SK("60%", 20)}${SK("90%", 12, "margin-top:12px")}${SK("70%", 12, "margin-top:8px")}`);
    let t;
    try { t = await simApi(`/sim/ticket/${lid}${preset.sim ? "?sim=" + encodeURIComponent(preset.sim) : ""}`); } catch (e) { $("#drawer-body").innerHTML = `<div class="loadfail">Order ticket could not be loaded: ${esc(e.message)}</div>`; return; }
    const L = t.listing, q = t.quote, key = newKey();
    $("#drawer-title").innerHTML = `<div class="kicker">Simulated order · virtual money</div><h3>${esc(L.issuer_name)}</h3><div class="small muted">${esc(L.ticker || "")} · ${esc(L.exchange_name || L.exchange_code)} · trades in ${esc(L.currency)}</div>`;
    const el = t.eligible;
    if (!t.supported) { $("#drawer-body").innerHTML = `<div class="note">This listing trades in ${esc(L.currency)}, which the simulation does not support.</div>`; return; }
    if (!el.simulations.length) {
      $("#drawer-body").innerHTML = `<div class="tk-none"><div class="tk-none-ic" aria-hidden="true">${codeChip(L.market, true)}</div><h3>No active simulation trades in ${esc(el.market_name)}</h3>
        <p class="small muted">Orders go to a simulation's ${esc(el.market_name)} wallet. ${simCtx && simCtx.simulations.some(s => s.status === "active") ? "Your active simulations do not include this market." : "You have no active simulation yet."}</p>
        <a class="btn primary" href="#/sims/new?m=${L.market}">Create a simulation with ${esc(el.market_name)}</a> <a class="btn ghost" href="#/sims">My Simulations</a></div>`;
      $$("#drawer-body a").forEach(a => a.addEventListener("click", () => drawer.close())); return;
    }
    if (!t.sim) {
      $("#drawer-body").innerHTML = `<div class="tk-pick"><h3>Which simulation should receive this order?</h3><p class="small muted">These simulations have a ${esc(el.market_name)} wallet.</p>
        ${el.simulations.map(s => `<button class="tk-simopt" data-s="${esc(s.id)}"><b>${esc(s.name)}</b><span>${esc(el.market_name)} wallet</span></button>`).join("")}</div>`;
      $$("[data-s]").forEach(b => b.onclick = async () => { await setActive(b.dataset.s, L.market); openTicket(lid, { ...preset, sim: b.dataset.s }); }); return;
    }
    const S = t.sim, W = S.wallet, bal = (c) => (W.balances.find(b => b.currency === c) || { cash: "0", reserved: "0", available: "0" });
    const held = S.position ? num(S.position.qty) : 0, sellable = S.position ? num(S.position.qty) - num(S.position.reserved_qty) : 0;
    const st = { side: preset.side || "buy", type: "market", tif: "day", qty: preset.qty || "", limit: "", stop: "" };
    let pv = null, pT;
    const body = () => ({ listing_id: L.id, side: st.side, qty: st.qty, type: st.type, tif: st.tif, limit_price: st.limit, stop_price: st.stop, client_key: key });
    const dest = () => `<div class="tk-dest"><div><span class="tiny muted">Simulation</span>${el.simulations.length > 1 ? `<select id="tksim" aria-label="Simulation receiving the order">${el.simulations.map(s => `<option value="${esc(s.id)}" ${s.id === S.id ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select>` : `<b>${esc(S.name)}</b>`}</div>
        <div><span class="tiny muted">Wallet</span><b>${codeChip(W.market, true)} ${esc(W.name)}</b><span class="tiny">${W.sub_balance ? `${esc(W.currency)} sub-balance ${money(bal(W.currency).available)} · ${esc(W.base)} ${money(bal(W.base).available)}` : `${money(bal(W.currency).available, W.currency)} available`}</span></div></div>`;
    const form = () => {
      $("#drawer-body").innerHTML = `${dest()}
        <div class="tq">${q ? `<div class="tq-px num">${fmt.n(q.price, decimalsFor(q.price))} <small>${esc(L.currency)}</small></div>
          <div class="small">${qstateTag(q)} ${q.obs_inferred ? `session ${fmt.date(q.trade_date)} (date only)` : `observed ${esc(fmt.when(q.obs_time, TZ[L.market]))}`}</div>
          <div class="tiny muted">${esc(q.quote_type || "")} · ${q.source_url ? `<a href="${esc(q.source_url)}" target="_blank" rel="noopener">${esc(q.provider)}</a>` : esc(q.provider)} · ${esc(t.policy.mode)}</div>` : '<div class="muted">No price observation stored yet - a limit order can still be placed.</div>'}
          <button class="btn sm ghost tq-watch" id="tkwatch" aria-pressed="${S.watching}">${S.watching ? "★ Watching" : "☆ Watch"}</button></div>
        <div class="tk-row"><span class="tk-l">Side</span><div class="seg" id="tkside"><button data-v="buy">Buy</button><button data-v="sell" ${held ? "" : "disabled title='This simulation holds no shares of this listing'"}>Sell</button></div></div>
        <div class="tk-row"><label class="tk-l" for="tkqty">Quantity</label><div><input id="tkqty" class="tk-in" inputmode="numeric" value="${esc(st.qty)}" placeholder="shares" autocomplete="off">
          <span class="tiny muted">${st.side === "sell" ? `${qtyS(sellable)} sellable of ${qtyS(held)} held${sellable ? ' · <button class="linkbtn" id="tkall">sell all</button>' : ""}` : "whole shares"}</span></div></div>
        <div class="tk-row"><span class="tk-l">Order type</span><div class="seg" id="tktype"><button data-v="market">Market</button><button data-v="limit">Limit</button><button data-v="stop">Stop</button></div></div>
        <div class="tk-row" ${st.type === "market" ? "hidden" : ""}><label class="tk-l" for="tkpx">${st.type === "stop" ? "Stop price" : "Limit price"}</label><div><input id="tkpx" class="tk-in" inputmode="decimal" value="${esc(st.type === "stop" ? st.stop : st.limit)}" placeholder="${esc(L.currency)}">
          <span class="tiny muted">${st.type === "limit" ? (st.side === "buy" ? "fills only at or below this price" : "fills only at or above this price") : (st.side === "buy" ? "buys at the first observed price at or above the stop" : "sells at the first observed price at or below the stop")}</span></div></div>
        <div class="tk-row"><span class="tk-l">Validity</span><div class="seg" id="tktif"><button data-v="day">Day</button><button data-v="gtc">Good till cancelled</button></div></div>
        <div class="tk-est" id="tkest" aria-live="polite"><div class="muted small">Enter a quantity to see the estimate.</div></div>
        <div class="tiny muted" style="margin:10px 0">${esc(t.policy.text)} Fee assumption ${esc(S.fees ? S.fees.pct : "0")}% · slippage ${esc(S.slippage_bps)} bps.</div>
        <div class="row" style="gap:8px"><button class="btn primary" id="tkrev" disabled>Review order</button><button class="btn ghost" id="tkcancel">Close</button></div>`;
      if ($("#tksim")) $("#tksim").onchange = async (e) => { await setActive(e.target.value, L.market); openTicket(lid, { ...preset, sim: e.target.value, side: st.side, qty: st.qty }); };
      $$("#tkside button").forEach(b => { b.classList.toggle("on", b.dataset.v === st.side); b.onclick = () => { if (b.disabled) return; st.side = b.dataset.v; form(); estimate(); }; });
      $$("#tktype button").forEach(b => { b.classList.toggle("on", b.dataset.v === st.type); b.onclick = () => { st.type = b.dataset.v; form(); estimate(); }; });
      $$("#tktif button").forEach(b => { b.classList.toggle("on", b.dataset.v === st.tif); b.onclick = () => { st.tif = b.dataset.v; form(); estimate(); }; });
      $("#tkqty").oninput = (e) => { st.qty = e.target.value.trim(); estimate(); };
      if ($("#tkpx")) $("#tkpx").oninput = (e) => { if (st.type === "stop") st.stop = e.target.value.trim(); else st.limit = e.target.value.trim(); estimate(); };
      if ($("#tkall")) $("#tkall").onclick = () => { st.qty = String(sellable); form(); estimate(); };
      $("#tkcancel").onclick = () => drawer.close();
      $("#tkwatch").onclick = async () => { S.watching = !S.watching; await simApi(`/sims/${S.id}/watch/${L.id}`, { on: S.watching }); $("#tkwatch").textContent = S.watching ? "★ Watching" : "☆ Watch"; $("#tkwatch").setAttribute("aria-pressed", S.watching); };
      $("#tkrev").onclick = () => review();
      paintEst();
    };
    const paintEst = () => {
      const e = $("#tkest"), b = $("#tkrev"); if (!e) return;
      if (!pv) { b.disabled = true; return; }
      if (pv.error) { e.innerHTML = `<div class="tk-problem">${esc(pv.error)}</div>`; b.disabled = true; return; }
      const buy = pv.side === "buy", c = pv.listing.currency;
      e.innerHTML = `<dl class="tk-dl"><dt>Estimated value</dt><dd class="num">${money(pv.gross, c)}<span class="tiny muted"> at ${fmt.n(num(pv.est_price), 4)}${pv.type === "market" ? " (latest price)" : ""}</span></dd>
          <dt>Fee <span class="tiny muted">assumption ${esc(pv.fee_rule ? pv.fee_rule.pct + "%" : "")}</span></dt><dd class="num">${money(pv.fee, c)}</dd>
          <dt>${buy ? "Estimated cost" : "Estimated proceeds"}</dt><dd class="num"><b>${money(pv.total, c)}</b></dd>
          ${buy ? `<dt>Reserved now</dt><dd class="num">${money(pv.reserve, c)}</dd><dt>Available in ${esc(pv.wallet.name)} (${esc(c)})</dt><dd class="num">${money(pv.available, c)}</dd>` : `<dt>Sellable shares</dt><dd class="num">${qtyS(pv.sellable)}</dd>`}</dl>
        ${pv.problems.map(p => `<div class="tk-problem">${esc(p)}</div>`).join("")}
        ${(pv.fx_options || []).map(o => `<div class="tk-fx"><div class="small"><b>Fund the ${esc(o.to)} sub-balance of this ${esc(pv.wallet.name)} wallet</b></div><button class="btn sm" data-fx='${esc(JSON.stringify({ market: o.market, from: o.from, to: o.to, to_amount: o.to_amount }))}'>Convert ${money(o.from_amount, o.from)} → ${money(o.to_amount, o.to)}</button>
          <div class="tiny muted">rate ${esc(o.rate)} ${esc(o.to)} per ${esc(o.from)} (mid ${esc(o.mid)}) · spread cost ${money(o.cost, o.cost_currency)} (${esc(o.spread_pct)}% assumption) · ${o.sources.map(x => `${esc(x.provider)} ${esc(String(x.obs_time || "").slice(0, 16))}`).join(", ")}</div></div>`).join("")}
        ${pv.note ? `<div class="tiny" style="color:var(--warn);margin-top:6px">${esc(pv.note)}</div>` : ""}`;
      b.disabled = !!pv.problems.length;
      $$("[data-fx]", e).forEach(x => x.onclick = async () => { x.disabled = true; try { await simApi(`/sims/${S.id}/fx`, { ...JSON.parse(x.dataset.fx), client_key: key + ":fx" }); clearSimCache(); estimate(true); } catch (er) { alert(er.message); x.disabled = false; } });
    };
    const estimate = (now) => {
      clearTimeout(pT);
      if (!st.qty) { pv = null; const e = $("#tkest"); if (e) e.innerHTML = '<div class="muted small">Enter a quantity to see the estimate.</div>'; paintEst(); return; }
      pT = setTimeout(async () => { try { pv = await simApi(`/sims/${S.id}/orders/preview`, body()); } catch (e) { pv = { error: e.message }; } paintEst(); }, now ? 0 : 220);
    };
    const review = () => {
      const buy = pv.side === "buy", c = pv.listing.currency;
      $("#drawer-body").innerHTML = `<div class="tk-review"><div class="kicker">Review your simulated order</div>
          <h3 style="margin:6px 0 2px">${buy ? "Buy" : "Sell"} ${qtyS(pv.qty)} ${esc(pv.listing.ticker)} ${pv.type === "market" ? "at market" : pv.type === "limit" ? `limit ${fmt.n(num(pv.limit_price), 4)}` : `stop ${fmt.n(num(pv.stop_price), 4)}`}</h3>
          <div class="small muted">${esc(pv.listing.name)} · ${pv.tif === "day" ? `day order for the session of ${fmt.date(pv.session_date)}` : "good till cancelled (up to 90 days)"}</div>
          <div class="tk-dest tight"><div><span class="tiny muted">Simulation</span><b>${esc(pv.simulation.name)}</b></div><div><span class="tiny muted">Wallet</span><b>${codeChip(pv.wallet.market, true)} ${esc(pv.wallet.name)} · ${esc(c)}</b></div></div>
          <dl class="tk-dl" style="margin-top:12px"><dt>Estimated ${buy ? "cost" : "proceeds"}</dt><dd class="num"><b>${money(pv.total, c)}</b></dd><dt>Fee (assumption)</dt><dd class="num">${money(pv.fee, c)}</dd>
            ${buy ? `<dt>${esc(c)} in this wallet now</dt><dd class="num">${money(pv.cash, c)} cash · ${money(pv.available, c)} available</dd><dt>After submitting</dt><dd class="num">${money(num(pv.available) - num(pv.reserve), c)} available · ${money(num(pv.reserved) + num(pv.reserve), c)} reserved</dd>`
                  : `<dt>Shares</dt><dd class="num">${qtyS(pv.sellable)} sellable → ${qtyS(num(pv.sellable) - num(pv.qty))} after this order</dd>`}</dl>
          <div class="note small" style="margin-top:10px">${esc(pv.policy.text)} ${pv.type === "market" ? "The final price can differ from the estimate." : ""}</div>
          <div class="row" style="gap:8px;margin-top:14px"><button class="btn primary" id="tksubmit">Submit simulated order</button><button class="btn ghost" id="tkback">Back</button></div></div>`;
      $("#tkback").onclick = () => { form(); estimate(true); };
      $("#tksubmit").onclick = async () => {
        const b = $("#tksubmit"); b.disabled = true; b.innerHTML = '<span class="spin"></span> Submitting…';
        let o; try { o = await simApi(`/sims/${S.id}/orders`, body()); } catch (e) { b.disabled = false; b.textContent = "Submit simulated order"; alert(e.message); return; }
        clearSimCache(); setActive(S.id, L.market);
        $("#drawer-body").innerHTML = `<div class="tk-done"><div class="tk-done-ic ${o.status === "rejected" ? "bad" : ""}" aria-hidden="true">${o.status === "rejected" ? "!" : "✓"}</div>
            <h3>${o.status === "pending" ? "Order placed - waiting for an eligible price" : o.status === "rejected" ? "Order rejected" : "Order " + esc(o.status)}</h3>
            <div class="small">${esc(orderDesc(o))} ${esc(o.ticker || "")} · ${esc(S.name)} · ${esc(W.name)} wallet${o.duplicate ? " · already submitted (this ticket was sent before)" : ""}</div>
            ${o.reason ? `<div class="tk-problem">${esc(o.reason)}</div>` : ""}
            <div class="small muted" style="margin-top:8px">${o.status === "pending" ? "It fills on the first price observed after now that meets its conditions; the portfolio updates in the background." : ""}</div>
            <div class="row" style="gap:8px;margin-top:14px"><a class="btn primary" href="#/sim/${esc(S.id)}/p/${L.id}">View position &amp; orders</a><a class="btn ghost" href="#/sim/${esc(S.id)}/${W.market}">${esc(W.name)} wallet</a></div></div>`;
        $$("#drawer-body a").forEach(a => a.addEventListener("click", () => drawer.close()));
      };
    };
    form();
    if (st.qty) estimate(true);
  }

  // ---- dashboard: one simulation, "All markets" or one market wallet
  async function viewSim(id, market, params) {
    if (!id) {                                         // #/sim (older links): the active simulation, else My Simulations
      let a = null; try { a = await simApi("/sims/active"); } catch { }
      location.replace(a && a.sim ? `#/sim/${a.sim}${a.market ? "/" + a.market : ""}` : "#/sims"); return;
    }
    market = market && SIMM[market] ? market : null;
    const ccy = market ? "" : (params.ccy || "");
    const key = `${id}:${market || "all"}:${ccy}`;
    view.innerHTML = `<div id="simroot" class="sim">${simCache[key] ? "" : `${SK("200px", 12)}${SK("360px", 40, "margin-top:12px")}<div class="walletrow" style="margin-top:20px">${Array.from({ length: 3 }, () => `<div class="card wallet">${SK("50%", 12)}${SK("70%", 26, "margin-top:10px")}${SK("90%", 10, "margin-top:12px")}</div>`).join("")}</div>`}</div>`;
    const root = $("#simroot");
    const load = async () => Promise.all([simApi(`/sims/${id}/summary?${market ? "market=" + market : ""}${ccy ? "&ccy=" + ccy : ""}`), simApi(`/sims/${id}/history?${market ? "market=" + market : ""}${ccy ? "&ccy=" + ccy : ""}`),
      simApi(`/sims/${id}/activity?limit=30${market ? "&market=" + market : ""}`), simApi(`/sims/${id}/watchlist`), simApi("/sims")]);
    const paint = (r) => { if (!document.body.contains(root) || document.querySelector("#simroot :focus")) return; root.innerHTML = simDash(r[0], r[1], r[2], r[3], r[4], market); bindDash(r[0], r[1], market); };
    if (simCache[key]) paint(simCache[key]);
    try { const r = await load(); simCache[key] = r; if (r[0].simulation.status === "draft") { location.replace(`#/sims/${id}/setup`); return; }
      if (!market && r[0].simulation.markets.length === 1) { location.replace(`#/sim/${id}/${r[0].simulation.markets[0]}`); return; }   // one wallet: its own view
      if (!simCtx || !simCtx.active || simCtx.active.sim !== id || (market && simCtx.active.market !== market)) setActive(id, market || (simCtx && simCtx.active && simCtx.active.sim === id ? simCtx.active.market : null));
      root.innerHTML = ""; paint(r);
    } catch (e) { if (!simCache[key]) root.innerHTML = `<div class="loadfail">This simulation could not be loaded: ${esc(e.message)} <a class="btn sm" href="#/sims">My Simulations</a></div>`; }
    page.every(async () => { try { const r = await load(); simCache[key] = r; paint(r); } catch { } }, 30000);
  }

  function simDash(d, h, act, wl, all, market) {
    const S = d.simulation, rc = d.reporting_currency, nw = num(d.net_worth), ct = num(d.contributions), g = num(d.investment_gain);
    const hold = d.holdings.filter(x => x.open), w0 = market ? d.wallets[0] : null;
    const split = Math.max(0, Math.min(100, ct / Math.max(nw, ct, 1) * 100));
    const others = all.simulations.filter(x => x.status === "active" && x.id !== S.id);
    const tabs = `<nav class="mtabs" aria-label="Wallets of this simulation">${S.markets.length > 1 ? `<a href="#/sim/${esc(S.id)}" class="${market ? "" : "on"}" ${market ? "" : 'aria-current="page"'}>All markets</a>` : ""}${S.markets.map(m => `<a href="#/sim/${esc(S.id)}/${m}" class="${m === market ? "on" : ""}" ${m === market ? 'aria-current="page"' : ""}>${codeChip(m, m === market)} ${SIMM[m][0]}</a>`).join("")}</nav>`;
    return `<section class="simtop"><div><div class="kicker"><a href="#/sims">My Simulations</a> · simulation · virtual money</div>
          <h1 class="simname"><span id="simnm">${esc(S.name)}</span> <button class="iconbtn" id="simrename" aria-label="Rename simulation" title="Rename">✎</button></h1>
          <div class="small muted">Started ${esc(fmt.when(S.started_at))} · ${S.markets.map(m => SIMM[m][0]).join(", ")}</div></div>
        <div class="simswitch">${others.length ? `<label class="tiny muted" for="simsw">Switch simulation</label><select id="simsw"><option value="">${esc(S.name)}</option>${others.map(o => `<option value="${esc(o.id)}">${esc(o.name)}</option>`).join("")}</select>` : ""}
          <a class="btn sm ghost" href="#/sims/new">＋ New</a></div></section>
      ${tabs}
      ${d.limitations.length ? `<div class="simlimit" role="status"><b>Valuation limits</b> ${d.limitations.map(esc).join(" · ")}</div>` : ""}
      <section class="simhero"><div>
          <div class="kicker">${market ? `${esc(SIMM[market][0])} wallet · ${esc(rc)}` : `All selected markets · reported in ${esc(rc)}`}</div>
          <div class="simnw"><span class="num">${fmt.n(nw)}</span><small>${esc(rc)}</small></div>
          <div class="small muted">${market ? `Cash ${money(d.cash, rc)} + holdings ${money(d.holdings_value, rc)}` : `Cash ${money(d.cash, rc)} + holdings ${money(d.holdings_value, rc)}`} · valued ${esc(fmt.when(d.valued_at))}</div>
          ${market ? `<div class="avail">${w0.balances.map(b => `<span><b class="num">${money(b.available, b.currency)}</b> available${num(b.reserved) ? ` · ${money(b.reserved, b.currency)} reserved` : ""}</span>`).join("")}</div>
            <div class="row" style="gap:8px;margin-top:12px;flex-wrap:wrap"><a class="btn primary" href="#/m/${market}">Browse ${esc(SIMM[market][0])} stocks</a><button class="btn" data-contrib="${market}">Monthly top-up</button><button class="btn ghost" data-cash="${market}">Add or withdraw cash</button>${market === "AE" || market === "EG" ? `<button class="btn ghost" data-convert="${market}">Convert inside wallet</button>` : ""}</div>`
          : `<div class="seg" id="simrc" role="group" aria-label="Reporting currency" style="margin-top:10px">${["EGP", "SAR", "AED", "USD"].map(c => `<button data-c="${c}" class="${c === rc ? "on" : ""}">${c}</button>`).join("")}</div>
            <div class="tiny muted" style="margin-top:6px">FX basis: ${Object.entries(d.fx).filter(([c, f]) => c !== "USD" && f).map(([c, f]) => `${c} ${f.rate_per_usd}/USD (${esc(f.provider)}, ${esc(String(f.obs_time).slice(0, 10))})`).join(" · ")}. Each wallet keeps its own currency; this total only converts them for reporting.</div>`}</div>
        <div class="simsplit">
          <div class="row between small"><span>Money added <b class="num">${money(d.contributions, rc)}</b></span><span>Investment gain ${signed(d.investment_gain, rc)}</span></div>
          <div class="splitbar" role="img" aria-label="Money added ${fmt.n(ct)} and investment gain ${fmt.n(g)} ${rc}"><i style="width:${split}%"></i>${g > 0 ? `<b style="width:${100 - split}%"></b>` : ""}</div>
          <div class="simkpis"><div><div class="t">Return since start</div><div class="v">${d.performance ? pctS(d.performance.return_pct) : "—"}</div><div class="tiny muted">contribution-aware</div></div>
            <div><div class="t">Unrealized</div><div class="v">${signed(d.unrealized, rc)}</div></div><div><div class="t">Realized + dividends</div><div class="v">${signed(d.realized, rc)}</div></div></div>
          ${market ? `<div class="tiny muted">Opening budget ${money(w0.opening, w0.base)} · top-ups ${money(w0.monthly_total, w0.base)}${num(w0.adjustments) ? ` · cash adjustments ${signed(w0.adjustments, w0.base)}` : ""}${num(w0.transfers) ? ` · transfers between wallets ${signed(w0.transfers, w0.base)}` : ""}</div>` : '<div class="tiny muted">Money added (opening budgets, top-ups, deposits − withdrawals) is never counted as a return.</div>'}</div></section>
      ${market ? "" : `<section class="walletrow" aria-label="Market wallets">${d.wallets.map(w => { const c = d.contributions_plan.find(x => x.market === w.market) || {}; return `<a class="card wallet" href="#/sim/${esc(S.id)}/${w.market}"><div class="row between"><span class="wname">${codeChip(w.market, true)} ${esc(w.name)} wallet</span><span class="tiny muted">${esc(w.base)}</span></div>
          <div class="wv num">${fmt.n(num(w.value_rc))} <small>${esc(rc)}</small></div>
          <div class="tiny">${w.balances.map(b => `${money(b.available, b.currency)} available`).join(" · ")}</div>
          <div class="tiny ${fmt.cls(num(w.gain_rc))}" style="margin-top:4px">gain ${signed(w.gain_rc, rc)}</div>
          <div class="tiny muted" style="margin-top:6px">${c.enabled && num(c.amount) > 0 ? `Top-up ${money(c.amount, w.base)} on day ${c.day} · next ${c.next ? fmt.date(c.next) : "—"}` : "No monthly top-up"}</div></a>`; }).join("")}</section>`}
      ${market && d.contributions_plan[0] ? `<div class="small muted" style="margin-top:10px">${(() => { const c = d.contributions_plan[0]; return c.enabled && num(c.amount) > 0 ? `Monthly top-up ${money(c.amount, c.currency)} on day ${c.day} · next ${c.next ? fmt.date(c.next) : "—"} · ${money(c.credited, c.currency)} credited so far` : "No monthly top-up set for this wallet."; })()}</div>` : ""}
      <section class="section"><div class="sh"><h2>Holdings</h2><span class="small muted">${hold.length} position${hold.length === 1 ? "" : "s"} · average cost</span></div>
        ${hold.length ? `<div class="card" style="overflow:auto"><table class="tbl simtbl"><thead><tr><th>Company</th><th class="n">Shares</th><th class="n">Avg cost</th><th class="n">Price</th><th class="n">Value</th><th class="n">Unrealized</th><th class="n">Weight</th><th></th></tr></thead><tbody>
          ${hold.map(x => `<tr class="click" data-pos="${x.listing_id}"><td><a href="#/sim/${esc(S.id)}/p/${x.listing_id}"><b>${esc(x.name)}</b></a><div class="tiny muted">${esc(x.ticker)} · ${esc(x.exchange_short || x.exchange_code)} · ${codeChip(x.market)} wallet · ${esc(x.currency)}</div></td>
            <td class="n num">${qtyS(x.qty)}${num(x.reserved_qty) ? `<div class="tiny muted">${qtyS(x.reserved_qty)} in sell orders</div>` : ""}</td><td class="n num">${fmt.n(num(x.avg_cost), 4)}</td>
            <td class="n num">${x.price != null ? fmt.n(num(x.price), decimalsFor(num(x.price))) : "—"}<div class="tiny">${x.quote ? qstateTag(x.quote) : '<span class="tag bad">no price</span>'}</div></td>
            <td class="n num">${x.value != null ? money(x.value, x.currency) : '<span class="na">not valued</span>'}</td><td class="n num">${signed(x.unrealized)}<div class="tiny">${pctS(x.unrealized_pct)}</div></td>
            <td class="n num">${x.weight_pct != null ? x.weight_pct + "%" : "—"}</td><td class="n"><button class="btn sm" data-trade="${x.listing_id}">Trade</button></td></tr>`).join("")}</tbody></table></div>`
          : `<div class="empty simempty"><b>Nothing bought yet${market ? ` in the ${esc(SIMM[market][0])} wallet` : ""}.</b> Browse eligible stocks, open one and press <b>Trade</b> - the order goes to this simulation's wallet for that market.
              <div class="row" style="gap:8px;justify-content:center;margin-top:12px">${(market ? [market] : S.markets).map(m => `<a class="btn sm primary" href="#/m/${m}">Browse ${SIMM[m][0]}</a>`).join("")}</div></div>`}</section>
      <section class="section"><div class="sh"><h2>Orders waiting</h2><span class="small muted">filled only by prices observed after submission</span></div>
        ${d.open_orders.length ? `<div class="card"><table class="tbl"><tbody>${d.open_orders.map(o => `<tr><td><a href="#/sim/${esc(S.id)}/p/${o.listing_id}"><b>${esc(o.ticker)}</b></a> <span class="small">${esc(orderDesc(o))}</span><div class="tiny muted">${codeChip(o.market)} wallet · placed ${esc(fmt.when(o.created_at))} · reserved ${o.side === "buy" ? money(o.reserved_cash, o.currency) : qtyS(o.qty) + " shares"}</div></td><td class="n"><button class="btn sm ghost" data-cancel="${o.id}">Cancel</button></td></tr>`).join("")}</tbody></table></div>` : '<div class="empty small">No orders waiting.</div>'}</section>
      <div class="layout2 section"><div><div class="sh"><h2>Value over time</h2><span class="small muted">recorded history · ${esc(rc)}${market ? "" : " at current FX"}</span></div><div class="card card-b"><div id="simchart"></div></div></div>
        <div><div class="sh"><h2>Allocation</h2></div><div class="seg" id="simalloc" style="margin-bottom:8px">${[["market", "Market"], ["currency", "Currency"], ["sector", "Sector"], ["company", "Company"]].map(([k, v], i) => `<button data-a="${k}" class="${i === 0 ? "on" : ""}">${v}</button>`).join("")}</div><div id="simallocb"></div>
          ${d.concentration ? `<div class="conc ${d.concentration.level}"><b>Concentration: ${esc(d.concentration.level)}</b> <span class="small">largest position ${esc(d.concentration.top)} is ${d.concentration.top_pct_net_worth}% of ${market ? "this wallet" : "the simulation"}${d.concentration.effective_positions ? ` · ${d.concentration.positions} positions behave like ${d.concentration.effective_positions} equal ones` : ""}</span></div>` : ""}</div></div>
      <div class="layout2 section"><div><div class="sh"><h2>Recent activity</h2></div><ol class="timeline">${act.map(a => `<li class="tl-${esc(a.kind)}"><span class="tl-when">${esc(fmt.when(a.at))}</span><span class="tl-what">${a.market && !market ? codeChip(a.market) + " " : ""}${esc(a.text || a.kind)}${a.amount && num(a.amount) ? ` <b class="num ${fmt.cls(num(a.amount))}">${num(a.amount) > 0 ? "+" : ""}${fmt.n(num(a.amount))} ${esc(a.currency)}</b>` : ""}</span></li>`).join("") || '<li class="muted small">Nothing yet.</li>'}</ol>
          <div class="sh" style="margin-top:18px"><h2>News at companies you hold</h2></div>${d.holdings_news.length ? `<ul class="newsmini">${d.holdings_news.map(n => `<li><a href="${esc(n.url)}" target="_blank" rel="noopener">${esc(n.title)}</a><div class="tiny muted">${esc(n.ticker || "")} · ${esc(n.publisher)} · ${n.published_at ? esc(fmt.when(n.published_at)) : ""}</div></li>`).join("")}</ul>` : '<div class="empty small">No stored news for your holdings yet.</div>'}</div>
        <div><div class="sh"><h2>Watchlist</h2><span class="small muted">add from any order ticket</span></div>${wl.length ? `<table class="tbl"><tbody>${wl.map(w => `<tr><td><a href="#/c/${esc(w.issuer_id)}"><b>${esc(w.ticker)}</b></a><div class="tiny muted">${esc(w.name)}</div></td><td class="n num">${w.quote ? fmt.n(w.quote.price, decimalsFor(w.quote.price)) + " " + esc(w.currency) : "—"}<div class="tiny">${w.quote && w.quote.change_pct != null ? pctS(w.quote.change_pct) : ""}</div></td><td class="n"><button class="btn sm" data-trade="${w.listing_id}">Trade</button></td></tr>`).join("")}</tbody></table>` : '<div class="empty small">Empty. Use ☆ Watch in an order ticket.</div>'}</div></div>
      <section class="section simfoot"><details><summary>Transactions${market ? ` - ${esc(SIMM[market][0])} wallet` : ""}</summary><div id="simledger">${SK("40%", 12)}</div></details>
        ${market ? "" : `<details id="simsettings"><summary>Conditions - fees, slippage and FX assumptions (changes apply from now on)</summary><div class="simset">${S.markets.map(m => `<label>${codeChip(m, true)} fee %<input data-fee="${m}" value="${esc(d.settings.fees[m].pct)}" inputmode="decimal"></label><label>min<input data-feemin="${m}" value="${esc(d.settings.fees[m].min)}" inputmode="decimal"></label>`).join("")}
          <label>Slippage (bps)<input id="setslip" value="${esc(d.settings.slippage_bps)}" inputmode="decimal"></label><label>FX spread %<input id="setfx" value="${esc(d.settings.fx_spread_pct)}" inputmode="decimal"></label>
          <button class="btn sm" id="setsave">Save conditions</button><span class="tiny muted" id="setmsg">Simulation assumptions, not a brokerage schedule. Earlier fills keep the conditions they were made under.</span></div><div id="simaudit"></div></details>`}
        ${SIMHELP}</section>`;
  }

  function bindDash(d, h, market) {
    const S = d.simulation, rc = d.reporting_currency, root = $("#simroot");
    if ($("#simsw")) $("#simsw").onchange = (e) => { if (e.target.value) location.hash = "#/sim/" + e.target.value; };
    $("#simrename").onclick = async () => { const n = prompt("Rename simulation", S.name); if (n && n.trim()) { try { await simApi(`/sims/${S.id}/rename`, { name: n.trim() }); clearSimCache(); loadSimCtx(); router(true); } catch (e) { alert(e.message); } } };
    $$("#simrc button").forEach(b => b.onclick = () => { location.hash = `#/sim/${S.id}?ccy=${b.dataset.c}`; });
    $$("[data-trade]", root).forEach(b => b.onclick = (e) => { e.stopPropagation(); openTicket(+b.dataset.trade, { sim: S.id }); });
    $$("tr[data-pos]", root).forEach(tr => tr.onclick = (e) => { if (!e.target.closest("a,button")) location.hash = `#/sim/${S.id}/p/${tr.dataset.pos}`; });
    $$("[data-cancel]", root).forEach(b => b.onclick = async () => { b.disabled = true; try { await simApi(`/sims/${S.id}/orders/${b.dataset.cancel}/cancel`, {}); clearSimCache(); router(true); } catch (e) { alert(e.message); b.disabled = false; } });
    $$("[data-contrib]", root).forEach(b => b.onclick = () => contribEditor(d, b.dataset.contrib));
    $$("[data-convert]", root).forEach(b => b.onclick = () => convertEditor(d, b.dataset.convert));
    $$("[data-cash]", root).forEach(b => b.onclick = () => cashEditor(d, b.dataset.cash));
    const alloc = (k) => { const rows = d.allocation[k] || [], tot = rows.reduce((a, r) => a + num(r[1]), 0) || 1;
      $("#simallocb").innerHTML = rows.length ? rows.slice(0, 10).map(r => `<div class="abar"><div class="row between small"><span>${esc(r[0])}</span><span class="num">${fmt.n(num(r[1]) / tot * 100, 1)}% · ${fmt.big(num(r[1]), rc)}</span></div><i style="width:${num(r[1]) / tot * 100}%"></i></div>`).join("") : '<div class="empty small">Nothing to allocate yet.</div>'; };
    $$("#simalloc button").forEach(b => b.onclick = () => { $$("#simalloc button").forEach(x => x.classList.toggle("on", x === b)); alloc(b.dataset.a); });
    alloc("market");
    const el = $("#simchart"), dedup = (a) => [...new Map(a.map(x => [x[0], x])).values()];
    const pts = dedup(h.points.map(p => [p.at.slice(0, 10), num(p.net_worth)])), cts = dedup(h.points.map(p => [p.at.slice(0, 10), num(p.contributions)]));
    if (pts.length < 2) el.innerHTML = `<div class="empty small">History starts when the simulation started (${esc(fmt.date(S.started_at))}). A valuation is recorded daily and after every fill, deposit and conversion; the chart appears from the second day.</div>`;
    else Charts.lineChart(el, [{ name: "Value", points: pts, color: "#16233F", width: 1.8 }, { name: "Money added", points: cts, color: "#C9A54E", width: 1.2 }], { height: 240, area: false, fmt: v => fmt.n(v) + " " + rc, label: "Value over time" });
    const led = $("#simledger").closest("details");
    led.addEventListener("toggle", async () => { if (!led.open || led.dataset.done) return; led.dataset.done = 1; const L = await simApi(`/sims/${S.id}/ledger${market ? "?market=" + market : ""}`);
      $("#simledger").innerHTML = L.length ? `<div style="max-height:420px;overflow:auto"><table class="tbl small"><thead><tr><th>When</th><th>Wallet</th><th>Kind</th><th>Description</th><th class="n">Amount</th><th class="n">Balance</th></tr></thead><tbody>${L.map(r => `<tr><td class="tiny">${esc(fmt.when(r.at))}${r.effective_date !== r.at.slice(0, 10) ? `<div class="muted">for ${esc(r.effective_date)}</div>` : ""}</td><td>${r.market ? codeChip(r.market) : ""}</td><td><span class="tag">${esc(r.kind.replace("_", " "))}</span></td><td>${esc(r.note || "")}</td><td class="n num">${signed(r.amount, r.currency)}</td><td class="n num tiny">${fmt.n(num(r.balance_after))} ${esc(r.currency)}</td></tr>`).join("")}</tbody></table></div>` : '<div class="empty small">No transactions yet.</div>'; });
    if ($("#setsave")) {
      $("#setsave").onclick = async () => {
        const fees = {}; $$("[data-fee]").forEach(i => { fees[i.dataset.fee] = { pct: i.value, min: $(`[data-feemin="${i.dataset.fee}"]`).value }; });
        try { await simApi(`/sims/${S.id}/settings`, { fees, slippage_bps: $("#setslip").value, fx_spread_pct: $("#setfx").value }); $("#setmsg").textContent = "Saved. New estimates and fills use these conditions; earlier fills keep theirs."; paintAudit(); } catch (e) { $("#setmsg").textContent = e.message; }
      };
      const paintAudit = async () => { const A = (await simApi(`/sims/${S.id}/audit`)).filter(a => ["settings", "contribution_plan", "renamed", "cash_adjustment", "started", "migrated"].includes(a.kind));
        $("#simaudit").innerHTML = A.length ? `<div class="tiny muted" style="margin-top:6px">Change history</div><ul class="newsmini">${A.map(a => `<li class="small"><span class="tiny muted">${esc(fmt.when(a.at))}</span> ${esc({ settings: "Conditions changed", contribution_plan: `Monthly top-up changed (${a.detail.market || ""})`, renamed: `Renamed to “${a.detail.to}”`, cash_adjustment: `Cash ${num(a.detail.amount) > 0 ? "added" : "withdrawn"}: ${a.detail.amount} ${a.detail.currency}`, started: "Simulation started", migrated: "Moved into My Simulations" }[a.kind] || a.kind)}</li>`).join("")}</ul>` : ""; };
      $("#simsettings").addEventListener("toggle", () => { if ($("#simsettings").open) paintAudit(); });
    }
  }

  function contribEditor(d, m) {
    const c = d.contributions_plan.find(x => x.market === m) || { amount: "0", day: 1, enabled: 0 }, ccy = SIMM[m][1], today = new Date().toISOString().slice(0, 10), S = d.simulation;
    drawer.open(`<div class="kicker">${esc(S.name)} · ${esc(SIMM[m][0])} wallet</div><h3>Monthly virtual top-up</h3>`,
      `<div class="small muted">Money you add to the ${esc(ccy)} wallet every month - never counted as a return. Changes apply to future months; credited months stay as they are and the change is kept in the history.</div>
       <div class="simform"><label>Amount (${esc(ccy)})<input id="ctamt" inputmode="decimal" value="${esc(num(c.amount) ? c.amount : "")}" placeholder="0"></label>
       <label>Day of month<input id="ctday" type="number" min="1" max="31" value="${esc(c.day)}"></label>
       <label>Start date<input id="ctstart" type="date" value="${esc(c.start_date && c.start_date > today ? c.start_date : today)}" min="${today}"></label>
       <label class="chk"><input id="cten" type="checkbox" ${c.enabled ? "checked" : ""}> Enabled</label></div>
       <div class="tiny muted">Credited at 00:00 Riyadh time (UTC+3). A day after the end of a month uses its last day. Missed months are credited once when the app starts again, dated to their scheduled day.</div>
       <div class="row" style="gap:8px;margin-top:12px"><button class="btn primary" id="ctsave">Save top-up</button><span class="small" id="ctmsg"></span></div>`);
    $("#ctsave").onclick = async () => {
      try { const r = await simApi(`/sims/${S.id}/contributions/${m}`, { amount: $("#ctamt").value || "0", day: $("#ctday").value, start_date: $("#ctstart").value, enabled: $("#cten").checked });
        const x = r.find(y => y.market === m); $("#ctmsg").textContent = x.next ? `Saved. Next contribution ${fmt.date(x.next)}.` : "Saved. No contribution scheduled."; clearSimCache(); router(true);
      } catch (e) { $("#ctmsg").textContent = e.message; }
    };
  }
  function cashEditor(d, m) {
    const ccy = SIMM[m][1], S = d.simulation, key = newKey();
    drawer.open(`<div class="kicker">${esc(S.name)} · ${esc(SIMM[m][0])} wallet</div><h3>Add or withdraw cash</h3>`,
      `<div class="small muted">A dated cash movement in the ${esc(ccy)} wallet. It counts as money added (or taken out), never as a return. Opening budgets stay unchanged in the history.</div>
       <div class="simform"><label>Amount (${esc(ccy)})<input id="cashamt" inputmode="decimal" placeholder="e.g. 5000 or -2000"></label><label style="flex:1">Note<input id="cashnote" placeholder="optional" style="width:100%"></label></div>
       <div class="row" style="gap:8px"><button class="btn primary" id="cashgo">Record</button><span class="small" id="cashmsg"></span></div>`);
    $("#cashgo").onclick = async () => { $("#cashgo").disabled = true; try { await simApi(`/sims/${S.id}/cash`, { market: m, amount: $("#cashamt").value, note: $("#cashnote").value, client_key: key }); $("#cashmsg").textContent = "Recorded."; clearSimCache(); router(true); } catch (e) { $("#cashmsg").textContent = e.message; $("#cashgo").disabled = false; } };
  }
  function convertEditor(d, m) {
    const base = SIMM[m][1], S = d.simulation, key = newKey(), opts = ["EGP", "SAR", "AED", "USD"].filter(c => c !== base);
    drawer.open(`<div class="kicker">${esc(S.name)} · ${esc(SIMM[m][0])} wallet</div><h3>Convert inside this wallet</h3>`,
      `<div class="small muted">Funds a currency sub-balance of the ${esc(SIMM[m][0])} wallet (for example USD for a USD-quoted listing). Money stays in this market's wallet. The stored mid rate is used minus the ${esc(d.settings.fx_spread_pct)}% spread assumption.</div>
       <div class="simform"><label>From<select id="cvfrom"><option>${base}</option>${opts.map(c => `<option>${c}</option>`).join("")}</select></label><label>To<select id="cvto">${opts.map(c => `<option>${c}</option>`).join("")}<option>${base}</option></select></label><label>Amount to spend<input id="cvamt" inputmode="decimal" placeholder="0"></label></div>
       <div id="cvq" class="small" aria-live="polite"></div><div class="row" style="gap:8px;margin-top:12px"><button class="btn primary" id="cvgo" disabled>Convert</button><span class="small" id="cvmsg"></span></div>`);
    let T;
    const quote = () => { clearTimeout(T); T = setTimeout(async () => { const a = $("#cvamt").value.trim(); if (!a) { $("#cvq").innerHTML = ""; $("#cvgo").disabled = true; return; }
      try { const qv = await simApi(`/sims/${S.id}/fx?market=${m}&frm=${$("#cvfrom").value}&to=${$("#cvto").value}&from_amount=${encodeURIComponent(a)}`);
        $("#cvq").innerHTML = `You receive <b>${money(qv.to_amount, qv.to)}</b> · rate ${esc(qv.rate)} (mid ${esc(qv.mid)}) · spread cost ${money(qv.cost, qv.cost_currency)} · ${qv.sources.map(x => `${esc(x.provider)} ${esc(x.rate_type)} ${esc(String(x.obs_time || "").slice(0, 16))}`).join(", ")}`; $("#cvgo").disabled = false; }
      catch (e) { $("#cvq").textContent = e.message; $("#cvgo").disabled = true; } }, 200); };
    $("#cvamt").oninput = quote; $("#cvto").onchange = quote; $("#cvfrom").onchange = quote;
    $("#cvgo").onclick = async () => { $("#cvgo").disabled = true; try { await simApi(`/sims/${S.id}/fx`, { market: m, from: $("#cvfrom").value, to: $("#cvto").value, from_amount: $("#cvamt").value, client_key: key }); $("#cvmsg").textContent = "Converted."; clearSimCache(); router(true); } catch (e) { $("#cvmsg").textContent = e.message; $("#cvgo").disabled = false; } };
  }

  // ---- holding view (one simulation)
  async function viewSimPosition(id, lid) {
    if (!id) { let a = null; try { a = await simApi("/sims/active"); } catch { } location.replace(a && a.sim ? `#/sim/${a.sim}/p/${lid}` : "#/sims"); return; }
    view.innerHTML = `<div class="sim" id="posroot">${SK("180px", 12)}${SK("360px", 34, "margin-top:12px")}<div class="poskpis">${Array.from({ length: 8 }, () => `<div>${SK("60%", 10)}${SK("80%", 20, "margin-top:8px")}</div>`).join("")}</div>${SK("100%", 260, "margin-top:18px")}</div>`;
    let d; try { d = await simApi(`/sims/${id}/position/${lid}`); } catch (e) { $("#posroot").innerHTML = `<div class="loadfail">Position could not be loaded: ${esc(e.message)}</div>`; return; }
    const L = d.listing, p = d.position, c = L.currency, q = d.quote, S = d.simulation;
    const k = (t, v, sub) => `<div><div class="t">${t}</div><div class="v num">${v}</div>${sub ? `<div class="tiny muted">${sub}</div>` : ""}</div>`;
    $("#posroot").innerHTML = `<div class="kicker"><a href="#/sims">My Simulations</a> · <a href="#/sim/${esc(S.id)}">${esc(S.name)}</a> · <a href="#/sim/${esc(S.id)}/${L.market}">${esc(SIMM[L.market] ? SIMM[L.market][0] : L.market)} wallet</a> · position</div>
      <div class="poshead"><div><h1>${esc(L.issuer_name)}</h1><div class="co-ids"><span class="mono"><b>${esc(L.ticker || "")}</b></span><span class="sep">|</span><span>${esc(L.exchange_name || L.exchange_code)}</span><span class="sep">|</span><span>${esc(c)}</span>${L.sector ? `<span class="sep">|</span><span>${esc(L.sector)}</span>` : ""}</div>
        <div class="small" style="margin-top:6px"><a href="#/c/${esc(L.issuer_id)}">Company page &amp; financials ›</a> · <a href="#/c/${esc(L.issuer_id)}?sec=tab-data">Data &amp; sources ›</a></div></div>
        <div class="row" style="gap:8px">${d.in_simulation ? `<button class="btn primary" id="pbuy">Buy</button><button class="btn" id="psell" ${p && num(p.sellable) > 0 ? "" : "disabled"}>Sell</button>` : `<span class="small muted">${esc(S.name)} has no wallet for this market</span>`}</div></div>
      <div class="poskpis">${k("Shares held", p ? qtyS(p.qty) : "0", p && num(p.reserved_qty) ? `${qtyS(p.reserved_qty)} reserved for sell orders` : "")}
        ${k("Average cost", p && p.avg_cost ? fmt.n(num(p.avg_cost), 4) : "—", "fees included")}${k("Cost basis", p ? money(p.cost, c) : "—")}
        ${k("Current price", q ? fmt.n(q.price, decimalsFor(q.price)) : "—", q ? `${qstateTag(q)} ${q.obs_inferred ? fmt.date(q.trade_date) : esc(fmt.when(q.obs_time, TZ[L.market]))}` : "")}
        ${k("Market value", p && p.value != null ? money(p.value, c) : "—")}${k("Unrealized", p ? signed(p.unrealized, c) : "—", p && p.unrealized_pct != null ? pctS(p.unrealized_pct) : "")}
        ${k("Realized", p ? signed(p.realized, c) : "—")}${k("Dividends", p ? money(p.dividends, c) : "—")}${k("Of the simulation", p && p.nw_pct != null ? p.nw_pct + "%" : "—", `value ${money(d.net_worth, d.reporting_currency)}`)}</div>
      <div class="section"><div class="sh"><h2>Price and your trades</h2></div><div class="seg" id="posrng" style="margin-bottom:8px">${["1M", "3M", "6M", "1Y", "3Y"].map(r => `<button data-r="${r}" class="${r === "6M" ? "on" : ""}">${r}</button>`).join("")}</div><div class="card card-b"><div id="poschart"></div><div class="tiny muted" id="poschartsrc" style="margin-top:6px"></div></div></div>
      <div class="layout2 section"><div>
        <div class="sh"><h2>Orders</h2><span class="small muted">waiting, filled, cancelled, rejected and expired</span></div>
        ${d.orders.length ? `<div class="card"><table class="tbl small"><tbody>${d.orders.map(o => `<tr><td><span class="tag ${ORDST[o.status][1]}">${ORDST[o.status][0]}</span></td><td>${esc(orderDesc(o))}<div class="tiny muted">placed ${esc(fmt.when(o.created_at))}${o.reason ? " · " + esc(o.reason) : ""}</div></td><td class="n">${o.status === "pending" ? `<button class="btn sm ghost" data-cancel="${o.id}">Cancel</button>` : o.trade ? `<span class="num">${fmt.n(num(o.trade.price), 4)}</span>` : ""}</td></tr>`).join("")}</tbody></table></div>` : '<div class="empty small">No orders for this listing in this simulation.</div>'}
        <div class="sh" style="margin-top:18px"><h2>Executed trades</h2><span class="small muted">each fill with the observation that supports it</span></div>
        ${d.trades.length ? `<div class="card" style="overflow:auto"><table class="tbl small"><thead><tr><th>When</th><th>Trade</th><th class="n">Price</th><th class="n">Fee</th><th>Supporting observation</th></tr></thead><tbody>${d.trades.slice().reverse().map(t => `<tr><td class="tiny">${esc(fmt.when(t.at))}</td><td>${t.side === "buy" ? "Bought" : "Sold"} ${qtyS(t.qty)}${t.realized != null ? `<div class="tiny">realized ${signed(t.realized, c)}</div>` : ""}</td><td class="n num">${fmt.n(num(t.price), 4)}</td><td class="n num">${fmt.n(num(t.fee))}</td><td class="tiny">${esc(t.quote_provider)} · ${esc(t.quote_type || "")} · observed ${esc(fmt.when(t.quote_obs_time, TZ[L.market]))} (session ${esc(t.quote_trade_date || "")}) · ${esc(t.mode)}<div class="muted">${esc(t.rule)}</div></td></tr>`).join("")}</tbody></table></div>` : '<div class="empty small">No trades yet.</div>'}
        <div class="sh" style="margin-top:18px"><h2>Cash movements</h2></div>
        ${d.cash.length ? `<table class="tbl small"><tbody>${d.cash.map(r => `<tr><td class="tiny">${esc(fmt.when(r.at))}</td><td><span class="tag">${esc(r.kind)}</span></td><td>${esc(r.note || "")}</td><td class="n num">${signed(r.amount, r.currency)}</td></tr>`).join("")}</tbody></table>` : '<div class="empty small">None yet.</div>'}</div>
        <div><div class="sh"><h2>My note</h2><span class="small muted">private, kept with the position</span></div>
        ${p ? `<textarea id="posnotetx" class="posnote" rows="5" placeholder="Why you hold it, what would change your mind…">${esc(p.note || "")}</textarea><div class="row between" style="margin-top:6px"><span class="tiny muted" id="posnotemsg">${p.note_at ? "saved " + esc(fmt.ago(p.note_at)) : ""}</span><button class="btn sm" id="posnotesave">Save note</button></div>` : '<div class="empty small">Notes are kept with positions you hold or have held.</div>'}
        <div class="sh" style="margin-top:18px"><h2>News &amp; announcements</h2></div>
        ${d.news.length ? `<ul class="newsmini">${d.news.map(n => `<li><a href="${esc(n.url)}" target="_blank" rel="noopener">${esc(n.title)}</a><div class="tiny muted">${esc(n.publisher)} · ${n.published_at ? esc(fmt.when(n.published_at)) : ""} · ${esc(n.kind)}</div></li>`).join("")}</ul>` : '<div class="empty small">No stored news for this company.</div>'}
        <div class="sh" style="margin-top:18px"><h2>Corporate actions</h2></div>
        ${d.corporate_actions.length ? `<ul class="newsmini">${d.corporate_actions.map(a => { const s = d.sim_actions.find(x => x.d === a.d && x.kind === a.kind); return `<li>${esc(a.d)} · ${esc(a.detail || a.kind)} <span class="tiny muted">(${esc(a.provider)})</span> ${s ? `<span class="tag ${s.status === "applied" ? "ok" : "warn"}">${esc(s.status)}</span>` : '<span class="tiny muted">before your position / not yet effective</span>'}</li>`; }).join("")}</ul>` : '<div class="empty small">No splits or dividends stored for this listing.</div>'}
        <div class="tiny muted" style="margin-top:8px">${esc(d.policy.text)}</div></div></div>`;
    if ($("#pbuy")) { $("#pbuy").onclick = () => openTicket(L.id, { side: "buy", sim: S.id }); $("#psell").onclick = () => openTicket(L.id, { side: "sell", sim: S.id }); }
    $$("[data-cancel]", $("#posroot")).forEach(b => b.onclick = async () => { b.disabled = true; try { await simApi(`/sims/${S.id}/orders/${b.dataset.cancel}/cancel`, {}); clearSimCache(); router(true); } catch (e) { alert(e.message); b.disabled = false; } });
    if ($("#posnotesave")) $("#posnotesave").onclick = async () => { try { await simApi(`/sims/${S.id}/position/${L.id}/note`, { note: $("#posnotetx").value }); $("#posnotemsg").textContent = "saved just now"; } catch (e) { $("#posnotemsg").textContent = e.message; } };
    const chart = async (range) => {
      const pr = await api(`/company/${L.issuer_id}/prices?range=${range}`);
      const pts = pr.bars.map(b => [b.d, b.c]);
      Charts.lineChart($("#poschart"), [{ name: "", points: pts, color: "#16233F", width: 1.6 }], {
        height: 280, fmt: v => fmt.n(v) + " " + pr.currency, gaps: pr.gaps, label: `${L.ticker} price with your trades`,
        markers: [...pr.actions.map(a => ({ d: a.d, kind: a.kind, label: a.kind === "split" ? `Split ${a.detail}` : `Dividend ${fmt.n(a.value, 3)} (ex-date)` })), ...d.markers.filter(m => !pts.length || m.d >= pts[0][0])],
      });
      $("#poschartsrc").textContent = `Closes ${pr.splits.length ? "adjusted for splits" : "as traded"}; trade markers use the same adjustment, placed on the session of the observation that filled them. ▲ buy ▼ sell.`;
    };
    $$("#posrng button").forEach(b => b.onclick = () => { $$("#posrng button").forEach(x => x.classList.toggle("on", x === b)); chart(b.dataset.r); });
    chart("6M").catch(() => { $("#poschart").innerHTML = '<div class="empty small">No stored price history for this listing yet.</div>'; });
  }

  loadSimCtx();

  async function router(soft) {
    const h = location.hash.slice(1) || "/";
    const [path, qs] = h.split("?");
    const params = Object.fromEntries(new URLSearchParams(qs || ""));
    page.clear();
    const parts = path.split("/").filter(Boolean);
    sb.mark(parts);
    if (!soft) { view.innerHTML = '<div class="skel" style="width:40%;height:28px;margin-bottom:14px"></div><div class="skel" style="width:70%"></div>'; window.scrollTo(0, 0); }
    const y = window.scrollY;
    try {
      if (!parts.length) await viewHome();
      else if (parts[0] === "m") await viewMarket(parts[1].toUpperCase(), params);
      else if (parts[0] === "i") await viewIndex(decodeURIComponent(parts[1]), params.range);
      else if (parts[0] === "c") await viewCompany(decodeURIComponent(parts[1]), params);
      else if (parts[0] === "ipos") await viewIpos(parts[1], params);
      else if (parts[0] === "ipo") await viewIpo(decodeURIComponent(parts[1]));
      else if (parts[0] === "compare") await viewCompare(params);
      else if (parts[0] === "sims") await (parts[1] === "new" ? viewSimSetup(null, params) : parts[2] === "setup" ? viewSimSetup(decodeURIComponent(parts[1]), params) : viewSims());
      else if (parts[0] === "sim") await (!parts[1] ? viewSim(null) : parts[1] === "p" ? viewSimPosition(null, +parts[2]) : parts[2] === "p" ? viewSimPosition(decodeURIComponent(parts[1]), +parts[3]) : viewSim(decodeURIComponent(parts[1]), parts[2], params));
      else if (parts[0] === "sources") await viewSources();
      else if (parts[0] === "about") viewAboutPage();
      else view.innerHTML = '<div class="empty">Not found.</div>';
      if (soft) window.scrollTo(0, y);
      const ttl = view.querySelector("[data-title]") ? view.querySelector("[data-title]").dataset.title : view.querySelector("h1") ? view.querySelector("h1").textContent : "";
      document.title = (ttl ? ttl + " · " : "") + "Equity Research Desk";
    } catch (e) { console.error(e); view.innerHTML = `<div class="note bad">Could not load this page: ${esc(e.message)}</div>`; }
  }
  window.addEventListener("hashchange", () => router());

  // ------------------------------------------------------------------ about this installation
  const PAGE_BUILD = document.body.dataset.build || "unknown";
  async function aboutView() {
    const a = await api("/about");
    const row = (k, v, mono) => `<dt>${k}</dt><dd${mono ? ' class="num" style="word-break:break-all"' : ""}>${v}</dd>`;
    drawer.open(`<div class="kicker">About this installation</div><h3>${esc(a.app)}</h3><div class="small muted">read from the running server just now</div>`,
      `<dl class="kv">
        ${row("Version", `${esc(a.version)} · build <b>${esc(a.build)}</b> · extractor v${esc(a.extractor_version)}`)}
        ${row("This page", PAGE_BUILD === a.build ? `<span class="tag ok">current</span> build ${esc(PAGE_BUILD)}` : `<span class="tag bad">outdated</span> page build ${esc(PAGE_BUILD)} - <a href="#" onclick="location.reload();return false">reload</a>`)}
        ${row("Server started", `${esc(fmt.when(a.started_at))} <span class="muted">(${fmt.ago(a.started_at)})</span>`)}
        ${row("Project folder", esc(a.project_dir), true)}
        ${row("Database", esc(a.database) + (a.database_overridden ? ' <span class="tag warn">set by ERP_DB</span>' : ""), true)}
        ${row("Web files", esc(a.web_dir), true)}
        ${row("Process", `PID ${esc(a.pid)} · port ${esc(a.port)}`)}
        ${row("Python", esc(a.python), true)}
      </dl>`);
  }
  $("#aboutlink").onclick = (e) => { e.preventDefault(); aboutView(); };
  async function buildCheck() {
    try {
      const a = await api("/about");
      $("#foot-build").textContent = `build ${a.build} · ${a.database}`;
      if (a.build !== PAGE_BUILD && !$("#stalebar")) {
        document.body.insertAdjacentHTML("afterbegin", `<div id="stalebar" class="note bad" style="margin:0;border-radius:0;text-align:center">This tab is running an older version of the app (build ${esc(PAGE_BUILD)}; server has ${esc(a.build)}). <a href="#" onclick="location.reload();return false"><b>Reload</b></a></div>`);
      }
    } catch (e) { /* server stopped - the run/ticker panels already report that */ }
  }
  cmp.paint(); router(); ticker(); activity.poll(); jobsPanel.poll(); buildCheck();
  if (/[?&]about=1/.test(location.hash)) aboutView();
  setInterval(ticker, 60000);
  setInterval(buildCheck, 60000);
  setInterval(ticker, 60000);   // same stored quotes as the tables and cards
})();
