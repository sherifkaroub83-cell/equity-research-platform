/* Minimal interactive SVG charts: line/area with crosshair, markers and gap shading; sparklines. */
(function () {
  const NS = "http://www.w3.org/2000/svg";
  const el = (t, a, p) => { const e = document.createElementNS(NS, t); for (const k in a) e.setAttribute(k, a[k]); if (p) p.appendChild(e); return e; };
  const t = (d) => new Date(d + (d.length === 10 ? "T00:00:00Z" : "")).getTime();

  function niceTicks(min, max, n) {
    if (min === max) { min -= 1; max += 1; }
    const span = max - min, step0 = span / n, mag = Math.pow(10, Math.floor(Math.log10(step0)));
    const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => span / s <= n) || mag * 10;
    const out = []; for (let v = Math.ceil(min / step) * step; v <= max + 1e-9; v += step) out.push(+v.toFixed(10));
    return out;
  }
  const fmtAxis = (v) => Math.abs(v) >= 1e9 ? (v / 1e9).toFixed(1) + "B" : Math.abs(v) >= 1e6 ? (v / 1e6).toFixed(1) + "M" : Math.abs(v) >= 1e4 ? (v / 1e3).toFixed(0) + "k" : Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(2);
  const mon = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  function lineChart(host, series, opts) {
    opts = Object.assign({ height: 300, fmt: (v) => v.toLocaleString(undefined, { maximumFractionDigits: 2 }), markers: [], gaps: [], area: series.length === 1, rebase: false }, opts || {});
    host.innerHTML = ""; host.classList.add("chart");
    let S = series.filter(s => s.points && s.points.length);
    if (!S.length) { host.innerHTML = '<div class="empty">No stored history for this range.</div>'; return; }
    if (opts.rebase) S = S.map(s => { const b = s.points[0][1]; return Object.assign({}, s, { raw: s.points, points: s.points.map(p => [p[0], p[1] / b * 100]) }); });
    const W = host.clientWidth || 800, H = opts.height, m = { l: 8, r: 58, t: 12, b: 26 };
    const xs = S.flatMap(s => s.points.map(p => t(p[0]))), ys = S.flatMap(s => s.points.map(p => p[1]));
    let x0 = Math.min(...xs), x1 = Math.max(...xs); if (x0 === x1) { x0 -= 864e5; x1 += 864e5; }
    let y0 = Math.min(...ys), y1 = Math.max(...ys); const pad = (y1 - y0) * 0.08 || Math.abs(y1) * 0.02 || 1; y0 -= pad; y1 += pad;
    const X = (v) => m.l + (v - x0) / (x1 - x0) * (W - m.l - m.r), Y = (v) => m.t + (1 - (v - y0) / (y1 - y0)) * (H - m.t - m.b);
    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": opts.label || "chart" }, host);
    // grid
    for (const v of niceTicks(y0, y1, 5)) {
      el("line", { x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v), stroke: "#E2DACB", "stroke-width": 1 }, svg);
      const tx = el("text", { x: W - m.r + 6, y: Y(v) + 4, fill: "#6E6A62", "font-size": 11, "font-family": "var(--mono)" }, svg); tx.textContent = opts.rebase ? v.toFixed(0) : fmtAxis(v);
    }
    const spanDays = (x1 - x0) / 864e5, ticks = []; const d0 = new Date(x0);
    const stepM = spanDays > 1500 ? 12 : spanDays > 700 ? 6 : spanDays > 300 ? 2 : spanDays > 120 ? 1 : 0;
    if (stepM) { let d = new Date(Date.UTC(d0.getUTCFullYear(), d0.getUTCMonth() + 1, 1)); while (d.getTime() <= x1) { if (d.getUTCMonth() % stepM === 0) ticks.push(d.getTime()); d = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1)); } }
    else { for (let v = x0; v <= x1; v += 7 * 864e5) ticks.push(v); }
    for (const v of ticks) {
      const d = new Date(v), lab = stepM >= 12 || (stepM && d.getUTCMonth() === 0) ? String(d.getUTCFullYear()) : stepM ? mon[d.getUTCMonth()] : `${d.getUTCDate()} ${mon[d.getUTCMonth()]}`;
      el("line", { x1: X(v), x2: X(v), y1: H - m.b, y2: H - m.b + 4, stroke: "#B9B1A3" }, svg);
      const tx = el("text", { x: X(v), y: H - 8, fill: "#6E6A62", "font-size": 11, "text-anchor": "middle" }, svg); tx.textContent = lab;
    }
    el("line", { x1: m.l, x2: W - m.r, y1: H - m.b, y2: H - m.b, stroke: "#15191F", "stroke-width": 1 }, svg);
    // gaps (missing data, never interpolated)
    for (const g of opts.gaps || []) {
      const a = X(t(g.from)), b = X(t(g.to));
      if (b - a > 1) { el("rect", { x: a, y: m.t, width: b - a, height: H - m.t - m.b, fill: "url(#hatch)", opacity: .9 }, svg); }
    }
    const defs = el("defs", {}, svg);
    const pat = el("pattern", { id: "hatch", width: 6, height: 6, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, defs);
    el("rect", { width: 6, height: 6, fill: "#F1EADC" }, pat); el("line", { x1: 0, y1: 0, x2: 0, y2: 6, stroke: "#DCCFB8", "stroke-width": 2 }, pat);
    // series
    S.forEach((s, i) => {
      const col = s.color || ["#1E6B67", "#9A5B32", "#15191F", "#6B4E9B", "#A8842A", "#2E6FA8"][i % 6];
      // break the line where there are gaps
      const segs = []; let cur = [];
      s.points.forEach((p, j) => { if (j && (t(p[0]) - t(s.points[j - 1][0])) / 864e5 > 20) { segs.push(cur); cur = []; } cur.push(p); });
      segs.push(cur);
      segs.forEach(seg => {
        const d = seg.map((p, j) => (j ? "L" : "M") + X(t(p[0])).toFixed(1) + "," + Y(p[1]).toFixed(1)).join("");
        if (opts.area && seg.length > 1) {
          const g = el("linearGradient", { id: "ag" + i, x1: 0, x2: 0, y1: 0, y2: 1 }, defs);
          el("stop", { offset: "0%", "stop-color": col, "stop-opacity": .16 }, g); el("stop", { offset: "100%", "stop-color": col, "stop-opacity": 0 }, g);
          el("path", { d: d + `L${X(t(seg[seg.length - 1][0]))},${H - m.b}L${X(t(seg[0][0]))},${H - m.b}Z`, fill: `url(#ag${i})` }, svg);
        }
        el("path", { d, fill: "none", stroke: col, "stroke-width": s.width || 1.8, "stroke-linejoin": "round" }, svg);
        if (seg.length === 1) el("circle", { cx: X(t(seg[0][0])), cy: Y(seg[0][1]), r: 3, fill: col }, svg);
      });
      s._col = col;
    });
    // markers (corporate actions)
    for (const mk of opts.markers || []) {
      const x = X(t(mk.d)); if (x < m.l || x > W - m.r) continue;
      if ((mk.kind === "buy" || mk.kind === "sell") && mk.v != null) {        // simulated trades: a triangle at the trade price
        const y = Y(mk.v), up = mk.kind === "buy", col = up ? "#1E6B67" : "#B23A2C";
        const tri = el("path", { d: up ? `M${x},${y + 3} l-6,10 h12 z` : `M${x},${y - 3} l-6,-10 h12 z`, fill: col, stroke: "#fff", "stroke-width": 1 }, svg);
        const ti = el("title", {}, tri); ti.textContent = mk.label;
        continue;
      }
      el("line", { x1: x, x2: x, y1: H - m.b - 14, y2: H - m.b, stroke: mk.kind === "split" ? "#B23A2C" : "#9A5B32", "stroke-width": 1.4 }, svg);
      const c = el("circle", { cx: x, cy: H - m.b - 16, r: 4, fill: mk.kind === "split" ? "#B23A2C" : "#9A5B32" }, svg);
      const ti = el("title", {}, c); ti.textContent = mk.label;
    }
    // crosshair
    const vline = el("line", { y1: m.t, y2: H - m.b, stroke: "#15191F", "stroke-dasharray": "3 3", opacity: 0 }, svg);
    const dots = S.map(s => el("circle", { r: 4, fill: "#fff", stroke: s._col, "stroke-width": 2, opacity: 0 }, svg));
    const tip = document.createElement("div"); tip.className = "tip"; tip.hidden = true; host.appendChild(tip);
    const all = [...new Set(S.flatMap(s => s.points.map(p => p[0])))].sort();
    const idx = S.map(s => new Map(s.points.map((p, j) => [p[0], j])));
    const overlay = el("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent" }, svg);
    const move = (ev) => {
      const r = svg.getBoundingClientRect(), px = (ev.touches ? ev.touches[0].clientX : ev.clientX) - r.left, sx = px * W / r.width;
      const tv = x0 + (sx - m.l) / (W - m.l - m.r) * (x1 - x0);
      let lo = 0, hi = all.length - 1; while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (t(all[mid]) < tv) lo = mid; else hi = mid; }
      const d = Math.abs(t(all[lo]) - tv) < Math.abs(t(all[hi]) - tv) ? all[lo] : all[hi];
      const x = X(t(d)); vline.setAttribute("x1", x); vline.setAttribute("x2", x); vline.setAttribute("opacity", .5);
      let html = `<div style="color:#C9C1B2">${d}</div>`;
      S.forEach((s, i) => {
        const j = idx[i].get(d); if (j === undefined) { dots[i].setAttribute("opacity", 0); return; }
        const p = s.points[j]; dots[i].setAttribute("cx", x); dots[i].setAttribute("cy", Y(p[1])); dots[i].setAttribute("opacity", 1);
        const raw = s.raw ? s.raw[j][1] : p[1];
        html += `<div><span style="color:${s._col === "#15191F" ? "#ddd" : s._col}">■</span> ${s.name ? s.name + " " : ""}${opts.fmt(raw)}${opts.rebase ? ` <span style="color:#999">(${p[1].toFixed(1)})</span>` : ""}</div>`;
      });
      const mk = (opts.markers || []).find(k => k.d === d); if (mk) html += `<div style="color:#E8B58C">${mk.label}</div>`;
      tip.innerHTML = html; tip.hidden = false; tip.style.left = (x / W * r.width) + "px"; tip.style.top = (m.t + 8) + "px";
    };
    overlay.addEventListener("mousemove", move); overlay.addEventListener("touchmove", move, { passive: true });
    overlay.addEventListener("mouseleave", () => { tip.hidden = true; vline.setAttribute("opacity", 0); dots.forEach(d => d.setAttribute("opacity", 0)); });
  }

  function spark(points, w, h, col) {
    w = w || 120; h = h || 32;
    if (!points || points.length < 2) return `<svg width="${w}" height="${h}" aria-hidden="true"><text x="0" y="${h / 2 + 4}" font-size="10" fill="#A79F92">history accumulating</text></svg>`;
    const ys = points.map(p => p[1]), mn = Math.min(...ys), mx = Math.max(...ys), xs = points.map(p => t(p[0])), a = xs[0], b = xs[xs.length - 1];
    const up = ys[ys.length - 1] >= ys[0]; col = col || (up ? "#17724A" : "#B23A2C");
    const d = points.map((p, i) => (i ? "L" : "M") + ((xs[i] - a) / (b - a || 1) * (w - 2) + 1).toFixed(1) + "," + (h - 2 - (p[1] - mn) / (mx - mn || 1) * (h - 4)).toFixed(1)).join("");
    return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true"><path d="${d}" fill="none" stroke="${col}" stroke-width="1.5"/></svg>`;
  }
  /* Price line with an aligned share-volume histogram underneath. One x scale, crosshair, tooltip and zoom serve both
     panels: drag across either panel to zoom, double-click or "Reset zoom" to return. Bars: close at or above the
     previous stored close / below it / no previous close. A date with a price but no volume is drawn as a hatched
     stub (unknown), never as a zero bar; a reported zero is a flat line on the baseline. */
  function priceVolume(host, bars, opts) {
    opts = Object.assign({ height: 280, volHeight: 92, volume: true, fmt: (v) => v.toLocaleString(undefined, { maximumFractionDigits: 2 }), markers: [], gaps: [], label: "Price and volume", onZoom: null }, opts || {});
    host.innerHTML = ""; host.classList.add("chart", "pvchart");
    const all = (bars || []).filter(b => b.c != null);
    if (!all.length) { host.innerHTML = '<div class="empty">No stored history for this range.</div>'; return { setVolume() { }, reset() { } }; }
    const css = getComputedStyle(document.documentElement), cv = (n, f) => (css.getPropertyValue(n) || "").trim() || f;
    const C = { ink: cv("--ink", "#15191F"), up: cv("--teal", "#1E6B67"), down: cv("--loss", "#B23A2C"), rule: cv("--rule-2", "#E2DACB"), muted: cv("--muted", "#6E6A62"), axis: cv("--rule", "#B9B1A3") };
    const prev = new Map(); all.forEach((b, i) => { if (i) prev.set(b.d, all[i - 1].c); });
    const nf = (v, dp) => v == null ? "" : Number(v).toLocaleString(undefined, { maximumFractionDigits: dp == null ? 2 : dp });
    const vfmt = (v) => v >= 1e9 ? nf(v / 1e9, 2) + "B" : v >= 1e6 ? nf(v / 1e6, 2) + "M" : v >= 1e4 ? nf(v / 1e3, 1) + "k" : nf(v, 0);
    let dom = null, kIdx = null, lastW = 0, uid = "pv" + Math.random().toString(36).slice(2, 7);
    const ctl = {};

    function draw() {
      host.innerHTML = "";
      const vis = dom ? all.filter(b => t(b.d) >= dom[0] && t(b.d) <= dom[1]) : all;
      const showV = opts.volume, W = Math.max(280, host.clientWidth || 800); lastW = W;
      const m = { l: 8, r: 64, t: 12, b: 26 }, PH = opts.height, GAP = showV ? 26 : 0, VH = showV ? opts.volHeight : 0, H = m.t + PH + GAP + VH + m.b;
      const pTop = m.t, pBot = m.t + PH, vTop = pBot + GAP, vBot = vTop + VH;
      let x0 = t(vis[0].d), x1 = t(vis[vis.length - 1].d); if (x0 === x1) { x0 -= 864e5; x1 += 864e5; }
      const cs = vis.map(b => b.c); let y0 = Math.min(...cs), y1 = Math.max(...cs); const pad = (y1 - y0) * 0.08 || Math.abs(y1) * 0.02 || 1; y0 -= pad; y1 += pad;
      const pw = W - m.l - m.r, X = (v) => m.l + (v - x0) / (x1 - x0) * pw, Y = (v) => pTop + (1 - (v - y0) / (y1 - y0)) * PH;
      const vmax = Math.max(0, ...vis.map(b => b.v || 0)) || 1, VY = (v) => vBot - v / vmax * VH;
      const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, height: H, role: "img", tabindex: 0, "aria-label": opts.label + (showV ? " with share volume" : "") + `, ${vis[0].d} to ${vis[vis.length - 1].d}. Use the arrow keys to read each session.` }, host);
      const defs = el("defs", {}, svg);
      const pat = el("pattern", { id: uid + "h", width: 5, height: 5, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, defs);
      el("rect", { width: 5, height: 5, fill: "transparent" }, pat); el("line", { x1: 0, y1: 0, x2: 0, y2: 5, stroke: C.muted, "stroke-width": 1.4, opacity: .75 }, pat);
      const gpat = el("pattern", { id: uid + "g", width: 6, height: 6, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, defs);
      el("rect", { width: 6, height: 6, fill: "#F1EADC" }, gpat); el("line", { x1: 0, y1: 0, x2: 0, y2: 6, stroke: "#DCCFB8", "stroke-width": 2 }, gpat);
      // price grid and axis
      for (const v of niceTicks(y0, y1, 5)) {
        el("line", { x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v), stroke: C.rule, "stroke-width": 1 }, svg);
        const tx = el("text", { x: W - m.r + 6, y: Y(v) + 4, fill: C.muted, "font-size": 11, "font-family": "var(--mono)" }, svg); tx.textContent = fmtAxis(v);
      }
      el("line", { x1: m.l, x2: W - m.r, y1: pBot, y2: pBot, stroke: C.ink, "stroke-width": 1 }, svg);
      for (const g of opts.gaps || []) {
        const a = X(t(g.from)), b = X(t(g.to));
        if (b - a > 1) el("rect", { x: Math.max(m.l, a), y: pTop, width: Math.min(b, W - m.r) - Math.max(m.l, a), height: (showV ? vBot : pBot) - pTop, fill: `url(#${uid}g)`, opacity: .9 }, svg);
      }
      // price line, broken where more than 20 days are missing
      const segs = []; let cur = [];
      vis.forEach((b, j) => { if (j && (t(b.d) - t(vis[j - 1].d)) / 864e5 > 20) { segs.push(cur); cur = []; } cur.push(b); }); segs.push(cur);
      const ag = el("linearGradient", { id: uid + "a", x1: 0, x2: 0, y1: 0, y2: 1 }, defs);
      el("stop", { offset: "0%", "stop-color": C.ink, "stop-opacity": .10 }, ag); el("stop", { offset: "100%", "stop-color": C.ink, "stop-opacity": 0 }, ag);
      segs.forEach(seg => {
        if (!seg.length) return;
        const d = seg.map((b, j) => (j ? "L" : "M") + X(t(b.d)).toFixed(1) + "," + Y(b.c).toFixed(1)).join("");
        if (seg.length > 1) el("path", { d: d + `L${X(t(seg[seg.length - 1].d))},${pBot}L${X(t(seg[0].d))},${pBot}Z`, fill: `url(#${uid}a)` }, svg);
        el("path", { d, fill: "none", stroke: C.ink, "stroke-width": 1.6, "stroke-linejoin": "round" }, svg);
        if (seg.length === 1) el("circle", { cx: X(t(seg[0].d)), cy: Y(seg[0].c), r: 3, fill: C.ink }, svg);
      });
      for (const mk of opts.markers || []) {
        const x = X(t(mk.d)); if (x < m.l || x > W - m.r) continue;
        const col = mk.kind === "split" ? C.down : "#9A5B32";
        el("line", { x1: x, x2: x, y1: pBot - 14, y2: pBot, stroke: col, "stroke-width": 1.4 }, svg);
        const c = el("circle", { cx: x, cy: pBot - 16, r: 4, fill: col }, svg); el("title", {}, c).textContent = mk.label;
      }
      // volume panel
      if (showV) {
        const lab = el("text", { x: m.l, y: vTop - 8, fill: C.muted, "font-size": 11 }, svg); lab.textContent = "Volume (shares)";
        for (const v of niceTicks(0, vmax, 2)) {
          if (v > vmax * 1.001) continue;
          el("line", { x1: m.l, x2: W - m.r, y1: VY(v), y2: VY(v), stroke: C.rule, "stroke-width": 1 }, svg);
          const tx = el("text", { x: W - m.r + 6, y: VY(v) + 4, fill: C.muted, "font-size": 11, "font-family": "var(--mono)" }, svg); tx.textContent = v === 0 ? "0" : vfmt(v);
        }
        const bw = Math.max(1, Math.min(10, pw / vis.length * 0.72));
        for (const b of vis) {
          const x = X(t(b.d)) - bw / 2, p = prev.get(b.d);
          if (b.v == null) { el("rect", { x, y: vBot - 7, width: Math.max(bw, 2), height: 7, fill: `url(#${uid}h)` }, svg); continue; }
          if (b.v === 0) { el("rect", { x, y: vBot - 1.5, width: Math.max(bw, 2), height: 1.5, fill: C.muted }, svg); continue; }
          const col = p == null ? C.muted : b.c >= p ? C.up : C.down;
          el("rect", { x, y: VY(b.v), width: bw, height: Math.max(1, vBot - VY(b.v)), fill: col, opacity: b.prov ? .3 : .62 }, svg);
        }
        el("line", { x1: m.l, x2: W - m.r, y1: vBot, y2: vBot, stroke: C.ink, "stroke-width": 1 }, svg);
      }
      // x axis under the lowest panel
      const axY = showV ? vBot : pBot, spanDays = (x1 - x0) / 864e5, ticks = []; const d0 = new Date(x0);
      const stepM = spanDays > 1500 ? 12 : spanDays > 700 ? 6 : spanDays > 300 ? 2 : spanDays > 120 ? 1 : 0;
      if (stepM) { let d = new Date(Date.UTC(d0.getUTCFullYear(), d0.getUTCMonth() + 1, 1)); while (d.getTime() <= x1) { if (d.getUTCMonth() % stepM === 0) ticks.push(d.getTime()); d = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1)); } }
      else { const step = spanDays > 40 ? 7 : spanDays > 14 ? 3 : 1; for (let v = x0; v <= x1; v += step * 864e5) ticks.push(v); }
      const minGap = 44; let lastX = -1e9;
      for (const v of ticks) {
        const x = X(v); if (x - lastX < minGap) continue; lastX = x;
        const d = new Date(v), lab = stepM >= 12 || (stepM && d.getUTCMonth() === 0) ? String(d.getUTCFullYear()) : stepM ? mon[d.getUTCMonth()] : `${d.getUTCDate()} ${mon[d.getUTCMonth()]}`;
        el("line", { x1: x, x2: x, y1: axY, y2: axY + 4, stroke: C.axis }, svg);
        const tx = el("text", { x, y: axY + 17, fill: C.muted, "font-size": 11, "text-anchor": "middle" }, svg); tx.textContent = lab;
      }
      // crosshair, tooltip, zoom
      const vline = el("line", { y1: pTop, y2: axY, stroke: C.ink, "stroke-dasharray": "3 3", opacity: 0 }, svg);
      const dot = el("circle", { r: 4, fill: "#fff", stroke: C.ink, "stroke-width": 2, opacity: 0 }, svg);
      const sel = el("rect", { y: pTop, height: axY - pTop, fill: C.up, opacity: 0 }, svg);
      const overlay = el("rect", { x: m.l, y: pTop, width: pw, height: axY - pTop, fill: "transparent", style: "cursor:crosshair" }, svg);
      const tip = document.createElement("div"); tip.className = "tip pvtip"; tip.hidden = true; host.appendChild(tip);
      const nearest = (px) => {
        const tv = x0 + (px - m.l) / pw * (x1 - x0);
        let lo = 0, hi = vis.length - 1; while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (t(vis[mid].d) < tv) lo = mid; else hi = mid; }
        return Math.abs(t(vis[lo].d) - tv) <= Math.abs(t(vis[hi].d) - tv) ? lo : hi;
      };
      const show = (j) => {
        const b = vis[j], x = X(t(b.d)), r = svg.getBoundingClientRect();
        vline.setAttribute("x1", x); vline.setAttribute("x2", x); vline.setAttribute("opacity", .5);
        dot.setAttribute("cx", x); dot.setAttribute("cy", Y(b.c)); dot.setAttribute("opacity", 1);
        const ohlc = [["O", b.o], ["H", b.h], ["L", b.l], ["C", b.c]].filter(p => p[1] != null).map(p => `${p[0]} ${nf(p[1], 4)}`).join("  ");
        const vol = b.v == null ? `<span style="color:#E8B58C">Volume not reported</span>` : b.v === 0 ? `Volume 0 <span style="color:#A9A193">(reported zero)</span>`
          : `Volume ${nf(b.v, 0)}${b.vf ? ` <span style="color:#A9A193">(${nf(b.v_raw, 0)} as stored ×${nf(b.vf, 4)} for later splits)</span>` : ""}`;
        const extra = [b.t != null ? `Traded value ${b.tc || ""} ${vfmt(b.t)}` : "", b.n != null ? `${nf(b.n, 0)} trades` : ""].filter(Boolean).join(" · ");
        const mk = (opts.markers || []).find(k => k.d === b.d);
        tip.innerHTML = `<div style="color:#C9C1B2">${b.d}</div><div>${ohlc}${opts.currency ? " " + opts.currency : ""}</div><div>${vol}</div>${extra ? `<div>${extra}</div>` : ""}`
          + `<div style="color:#A9A193">source ${b.provider}${b.vp ? ` · volume from ${b.vp}` : ""}${b.prov ? " · provisional (retrieved before the close)" : ""}</div>${mk ? `<div style="color:#E8B58C">${mk.label}</div>` : ""}`;
        tip.hidden = false;
        const px = x / W * r.width, half = Math.min(170, r.width / 2);
        tip.style.left = Math.min(Math.max(px, half - 10), r.width - half + 10) + "px"; tip.style.top = (pTop / H * r.height + 4) + "px";
        kIdx = j;
      };
      const hide = () => { tip.hidden = true; vline.setAttribute("opacity", 0); dot.setAttribute("opacity", 0); };
      const sx = (ev) => { const r = svg.getBoundingClientRect(); return ((ev.touches ? ev.touches[0].clientX : ev.clientX) - r.left) * W / r.width; };
      let drag = null;
      overlay.addEventListener("mousedown", (ev) => { drag = sx(ev); ev.preventDefault(); });
      overlay.addEventListener("mousemove", (ev) => {
        const p = sx(ev); show(nearest(p));
        if (drag != null) { const a = Math.max(m.l, Math.min(drag, p)), b = Math.min(W - m.r, Math.max(drag, p)); sel.setAttribute("x", a); sel.setAttribute("width", b - a); sel.setAttribute("opacity", .12); }
      });
      const endDrag = (ev) => {
        if (drag == null) return; const p = sx(ev), a = Math.min(drag, p), b = Math.max(drag, p); drag = null; sel.setAttribute("opacity", 0);
        if (b - a < 8) return;
        const ia = nearest(a), ib = nearest(b); if (ib - ia < 2) return;
        dom = [t(vis[ia].d), t(vis[ib].d)]; kIdx = null; draw(); if (opts.onZoom) opts.onZoom(true, vis[ia].d, vis[ib].d);
      };
      overlay.addEventListener("mouseup", endDrag);
      overlay.addEventListener("mouseleave", (ev) => { if (drag != null) endDrag(ev); hide(); });
      overlay.addEventListener("dblclick", () => ctl.reset());
      overlay.addEventListener("touchmove", (ev) => show(nearest(sx(ev))), { passive: true });
      svg.addEventListener("keydown", (ev) => {
        if (ev.key === "ArrowLeft" || ev.key === "ArrowRight") { ev.preventDefault(); const j = kIdx == null ? vis.length - 1 : Math.max(0, Math.min(vis.length - 1, kIdx + (ev.key === "ArrowLeft" ? -1 : 1))); show(j); }
        else if (ev.key === "Escape") { hide(); kIdx = null; if (dom) ctl.reset(); }
      });
      svg.addEventListener("blur", hide);
    }
    ctl.setVolume = (on) => { opts.volume = !!on; draw(); };
    ctl.reset = () => { if (!dom) return; dom = null; kIdx = null; draw(); if (opts.onZoom) opts.onZoom(false); };
    draw();
    if (window.ResizeObserver) { let tm; const ro = new ResizeObserver(() => { clearTimeout(tm); tm = setTimeout(() => { if (!document.body.contains(host)) { ro.disconnect(); return; } if (Math.abs((host.clientWidth || 0) - lastW) > 4) draw(); }, 120); }); ro.observe(host); }
    return ctl;
  }

  window.Charts = { lineChart, spark, priceVolume };
})();
