// Drive the real app in Chrome through the DevTools protocol (no extra packages; Node 22+ has WebSocket).
//   node scripts/browser/cdp.mjs launch                 start headless Chrome with a debugging port (kept running)
//   node scripts/browser/cdp.mjs run <steps.json> <outdir>
// steps: [{"open":"#/m/EG"}, {"newtab":"#/"}, {"closetab":true}, {"wait":1500}, {"until":"js expr", "timeout":60000},
//         {"click":"css"}, {"type":["css","text"]}, {"eval":"js"}, {"shot":"name", "full":true}, {"viewport":[390,844]}]
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";

const PORT = 9333, APP = process.env.CDP_APP || "http://127.0.0.1:8765/";   // CDP_APP=http://127.0.0.1:8766/ drives a test instance
const CH = path.join(os.homedir(), "AppData/Local/ms-playwright/chromium-1248/chrome-win64/chrome.exe");
const sleep = (ms) => new Promise(r => setTimeout(r, ms));

if (process.argv[2] === "launch") {
  const prof = path.join(os.tmpdir(), "erd-cdp-profile");
  const p = spawn(CH, ["--headless=new", "--disable-gpu", "--no-first-run", `--remote-debugging-port=${PORT}`, `--user-data-dir=${prof}`, "--window-size=1440,1000", "about:blank"], { detached: true, stdio: "ignore" });
  p.unref();
  await sleep(2500);
  console.log("chrome", p.pid);
  process.exit(0);
}

const [, , cmd, stepsFile, outdir] = process.argv;
const steps = JSON.parse(fs.readFileSync(stepsFile, "utf8"));
fs.mkdirSync(outdir, { recursive: true });

async function pageTarget() {
  const ts = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
  let t = ts.find(x => x.type === "page" && x.url.startsWith(APP)) || ts.find(x => x.type === "page");
  if (!t) t = await (await fetch(`http://127.0.0.1:${PORT}/json/new?${APP}`, { method: "PUT" })).json();
  return t;
}

class Tab {
  constructor(t) { this.t = t; this.id = 0; this.pending = new Map(); }
  async connect() {
    this.ws = new WebSocket(this.t.webSocketDebuggerUrl);
    await new Promise((res, rej) => { this.ws.onopen = res; this.ws.onerror = rej; });
    this.ws.onmessage = (m) => { const d = JSON.parse(m.data); if (d.id && this.pending.has(d.id)) { this.pending.get(d.id)(d); this.pending.delete(d.id); } };
    await this.send("Page.enable"); await this.send("Runtime.enable");
    await this.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
    return this;
  }
  send(method, params = {}) { const id = ++this.id; this.ws.send(JSON.stringify({ id, method, params })); return new Promise(r => this.pending.set(id, r)); }
  async eval(expr) {
    const r = await this.send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
    if (r.result && r.result.exceptionDetails) throw new Error("eval failed: " + JSON.stringify(r.result.exceptionDetails).slice(0, 400));
    return r.result && r.result.result ? r.result.result.value : undefined;
  }
  close() { try { this.ws.close(); } catch { } }
}

let tab = await new Tab(await pageTarget()).connect();
const log = [];
for (const s of steps) {
  const t0 = Date.now();
  if (s.open) { await tab.send("Page.navigate", { url: APP + s.open }); await sleep(1500); }
  if (s.newtab) { const t = await (await fetch(`http://127.0.0.1:${PORT}/json/new?${APP + s.newtab}`, { method: "PUT" })).json(); tab.close(); tab = await new Tab(t).connect(); await sleep(2500); }
  if (s.closetab) { const id = tab.t.id; tab.close(); await fetch(`http://127.0.0.1:${PORT}/json/close/${id}`); const left = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).filter(x => x.type === "page" && x.url.startsWith(APP)).length; log.push({ closed: id, app_tabs_left: left }); console.log("closed tab", id, "app tabs left:", left); if (s.keepclosed) continue; }
  if (s.viewport) { await tab.send("Emulation.setDeviceMetricsOverride", { width: s.viewport[0], height: s.viewport[1], deviceScaleFactor: 1, mobile: s.viewport[0] < 800 }); await sleep(600); }
  if (s.key) {   // real keyboard input: Tab, Enter, Escape, ArrowRight ...
    const K = { Tab: [9, "Tab"], Enter: [13, "Enter"], Escape: [27, "Escape"], ArrowRight: [39, "ArrowRight"], ArrowLeft: [37, "ArrowLeft"], " ": [32, "Space"] };
    const [code, name] = K[s.key] || [0, s.key];
    for (const type of ["rawKeyDown", "keyUp"]) await tab.send("Input.dispatchKeyEvent", { type, key: s.key, code: name, windowsVirtualKeyCode: code, nativeVirtualKeyCode: code, ...(s.key === "Enter" && type === "rawKeyDown" ? { text: String.fromCharCode(13) } : {}) });
    await sleep(250);
  }
  if (s.reload) { await tab.send("Page.reload", { ignoreCache: true }); await sleep(2000); }
  if (s.wait) await sleep(s.wait);
  if (s.until) {
    const end = Date.now() + (s.timeout || 60000); let ok = false;
    while (Date.now() < end) { try { if (await tab.eval(s.until)) { ok = true; break; } } catch { } await sleep(s.every || 1000); }
    console.log(ok ? "until ok" : "until TIMEOUT", s.until.slice(0, 90), Math.round((Date.now() - t0) / 1000) + "s");
    log.push({ until: s.until, ok, seconds: (Date.now() - t0) / 1000 });
  }
  if (s.type) { await tab.eval(`(()=>{const e=document.querySelector(${JSON.stringify(s.type[0])});e.focus();e.value=${JSON.stringify(s.type[1])};e.dispatchEvent(new Event('input',{bubbles:true}));return 1})()`); }
  if (s.click) { const ok = await tab.eval(`(()=>{const e=document.querySelector(${JSON.stringify(s.click)});if(!e)return false;e.click();return true})()`); console.log("click", s.click, ok); log.push({ click: s.click, ok }); }
  if (s.eval) { const v = await tab.eval(s.eval); console.log(s.label || "eval", typeof v === "string" ? v : JSON.stringify(v)); log.push({ eval: s.label || s.eval.slice(0, 60), value: v }); }
  if (s.shot) { const r = await tab.send("Page.captureScreenshot", { format: "png", captureBeyondViewport: !!s.full }); fs.writeFileSync(path.join(outdir, s.shot + ".png"), Buffer.from(r.result.data, "base64")); console.log("shot", s.shot); }
}
fs.appendFileSync(path.join(outdir, "browser-log.jsonl"), log.map(x => JSON.stringify({ at: new Date().toISOString(), file: path.basename(stepsFile), ...x })).join("\n") + "\n");
tab.close();
process.exit(0);
