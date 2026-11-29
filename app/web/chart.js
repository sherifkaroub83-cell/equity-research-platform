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
  window.Charts = { lineChart, spark };
})();
