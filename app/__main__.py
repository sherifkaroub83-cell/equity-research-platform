"""Launch: python -m app  (START.cmd does this and opens the browser)."""
import os
import socket
import sys
import threading
import time
import webbrowser
from datetime import datetime, timezone

import uvicorn

from . import db, extract, importer, markets, providers

PORT = int(os.environ.get("ERP_PORT", "8765"))


def _port_in_use(p):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) == 0


def _auto_refresh():
    """Refresh market data that is older than 6 hours, one market after another."""
    time.sleep(2)
    for m in ("EG", "SA", "AE", "US"):
        last = db.kv_get(f"market_refreshed:{m}")
        if last:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds()
            if age < 6 * 3600:
                continue
        rid, _ = markets.start_market_run(m)
        while db.scalar("SELECT status FROM extraction_run WHERE id=?", (rid,)) == "running":
            time.sleep(2)


def _uae_roster():
    """One-time ADX directory import (a later start re-reads it only if it never succeeded)."""
    time.sleep(8)
    if db.kv_get("roster_coverage:AE-ADX"):
        return
    try:
        from . import uae
        rep = uae.import_adx()
        print(f"ADX directory imported: {rep['added_listings']} listings ({rep['added_issuers']} new companies, {len(rep['linked_existing_issuer'])} linked to companies already listed elsewhere)")
    except Exception as e:
        db.kv_set("roster_import_error:AE-ADX", {"at": db.now_iso(), "error": f"{type(e).__name__}: {e}"})


def _running_installation():
    """Ask whatever holds the port who it is. None = not this app or an older build without /api/about."""
    import json
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/about", timeout=5) as r:
            return json.loads(r.read())
    except Exception:
        return None


def _port_owner():
    try:
        import psutil
        for c in psutil.net_connections("tcp"):
            if c.laddr and c.laddr.port == PORT and c.status == psutil.CONN_LISTEN and c.pid:
                p = psutil.Process(c.pid)
                try:
                    cwd = p.cwd()
                except Exception:
                    cwd = None
                return {"pid": c.pid, "cmd": " ".join(p.cmdline()), "cwd": cwd}
    except Exception:
        pass
    return None


def _stop(pid):
    try:
        import psutil
        p = psutil.Process(pid)
        p.terminate()
        p.wait(10)
    except Exception:
        os.system(f"taskkill /PID {pid} /F >nul 2>nul")
    for _ in range(20):
        if not _port_in_use(PORT):
            return True
        time.sleep(0.5)
    return False


def _busy():
    """What the running copy is doing: (busy?, description). Unknown counts as busy - never restart blind."""
    import json
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/jobs", timeout=10) as r:
            jobs = json.loads(r.read())
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/runs?limit=40", timeout=10) as r:
            runs = json.loads(r.read())
    except Exception as e:
        return True, f"could not ask the running copy what it is doing ({type(e).__name__})"
    act = [j for j in jobs.get("active", []) if j.get("status") in ("running", "cancelling")]
    run = [r for r in runs if r.get("status") == "running"]
    if act or run:
        parts = [f"market job {j['id']} ({j.get('done', 0)}/{j.get('total', '?')} companies, {j['status']})" for j in act]
        if run and not act:
            parts.append(f"{len(run)} extraction run(s) in progress")
        return True, "; ".join(parts)
    return False, "idle"


def main():
    url = f"http://127.0.0.1:{PORT}/"
    here = os.path.normcase(os.path.abspath(db.ROOT))
    print(f"Project folder: {db.ROOT}\nDatabase:       {os.path.abspath(db.DB_PATH)}")
    if _port_in_use(PORT):
        from .server import BUILD
        about = _running_installation()
        owner = _port_owner()
        same_dir = (about and os.path.normcase(about["project_dir"]) == here) or \
                   (not about and owner and owner["cwd"] and os.path.normcase(owner["cwd"]) == here and " -m app" in owner["cmd"])
        if about and same_dir and about.get("build") == BUILD:
            print(f"Already running from this folder (build {BUILD}, PID {about['pid']}) - opening {url}")
            if "--no-browser" not in sys.argv:
                webbrowser.open(url)
            return
        if same_dir:
            busy, what = _busy()
            while busy and "--when-idle" in sys.argv:
                print(f"{datetime.now():%H:%M} waiting before activating the update: {what}")
                time.sleep(120)
                busy, what = _busy()
            if busy:
                print(f"An older copy of THIS app is running and is busy: {what}.")
                print("It was NOT restarted, so the extraction continues. The update will be activated by the next start once")
                print("the extraction has finished (or run scripts\\ACTIVATE-WHEN-IDLE.cmd to activate it automatically then).")
                if "--no-browser" not in sys.argv:
                    webbrowser.open(url)
                return
            pid = about["pid"] if about else owner["pid"]
            print(f"An older copy of THIS app is running (PID {pid}, build {about.get('build') if about else 'unknown - predates build ids'}). Restarting it with the current code ...")
            if not _stop(pid):
                print("Could not stop it. Close its window and run START.cmd again.")
                return 1
        else:
            print(f"Port {PORT} is used by another program, not this installation:")
            print(f"  {owner or 'process details unavailable'}" + (f"\n  it reports project folder {about['project_dir']}" if about else ""))
            print("Close that program (or set ERP_PORT to another port) and run START.cmd again. Nothing was stopped.")
            return 1
    db.init()
    providers.load_all()
    if not db.kv_get("legacy_import"):
        print("First start: importing existing data into data/research.db ...")
        print(importer.run())
    extract.recover_stale_runs()
    from . import jobs
    n = jobs.recover()
    if n:
        print(f"{n} market extraction job(s) were interrupted by the last shutdown - open the app and click Resume to continue.")
    if "--no-auto" not in sys.argv and not db.extraction_disabled():
        threading.Thread(target=_auto_refresh, daemon=True).start()
    if db.extraction_disabled():
        print("Extraction is DISABLED in this instance (ERP_EXTRACTION_DISABLED=1): company and market extraction requests are refused.")
    if "--no-feeds" not in sys.argv:
        from . import marketdata
        marketdata.start_background()      # gold, FX and IPOs: own schedule, independent of the extraction queue
    if "--no-prices" not in sys.argv:
        from . import prices
        prices.start_background()          # quotes and index levels: own schedule, independent of financial extraction
    if "--no-sim" not in sys.argv:
        from . import sim
        sim.start_background()             # simulation: pending orders, monthly contributions, valuation snapshots (own thread)
    if "--no-rosters" not in sys.argv:
        from . import rosters
        rosters.start_background()         # weekly company-list reconciliation, separate from prices and extraction
        threading.Thread(target=_uae_roster, daemon=True).start()
    def _warm_coverage():
        # the financial-coverage counts take ~0.5 s for the US dataset: compute them once in the background so the first
        # visit to a market page does not wait for them (they are cached until new figures or filings arrive)
        from . import server as _srv
        for mk in ("EG", "SA", "AE", "US"):
            try:
                _srv.coverage_counts(mk)
            except Exception:
                pass
    threading.Timer(3, _warm_coverage).start()
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"Equity Research Platform running at {url}  (close this window to stop)")
    from .server import app
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    sys.exit(main() or 0)
