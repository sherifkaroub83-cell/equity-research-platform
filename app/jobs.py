"""Market extraction jobs: run the normal Extract & Update for many companies, unattended.

* The company list is chosen once (all / missing or outdated / current directory filters) and snapshotted into
  market_job_item, so the scope and the progress counts never shift while the job runs.
* A manager thread per job hands queued companies to workers; at most MAX_WORKERS companies run at once across all
  jobs. Each worker executes the same run a company page starts (extract.create_company_run + extract._execute), so
  caching, validation, versioned re-extraction and extraction history behave exactly as for one company.
* Request limits, retry instructions and paused (blocked) sources live in net.py and are shared by every worker;
  the legacy disclosure engine runs one at a time and OCR two at a time.
* Pause stops new companies from starting and asks running ones to stop at the next stage boundary (a safe
  checkpoint: everything finished so far is saved); they go back to the queue and restart on Resume, where the saved
  documents, OCR and research make the repeated stages cheap. Cancel remaining leaves finished companies untouched.
* Everything is in the database, so closing the browser does not matter, and an application restart leaves the job
  'interrupted' with its unfinished companies queued again, waiting for Resume.
"""
import json
import threading
import time
import traceback
import uuid
from datetime import datetime, timezone

from . import db, extract, net
from .db import now_iso

MAX_WORKERS = 3
_slots = threading.BoundedSemaphore(MAX_WORKERS)
_managers = {}
_mlock = threading.Lock()
ACTIVE_JOB = ("running", "paused", "cancelling", "interrupted")
DONE_ITEM = ("updated", "unchanged", "partial", "failed", "skipped", "cancelled")

# "missing or outdated", per data domain (the same thresholds the company page uses for current / aging / stale)
RULES = {
    "prices": "no stored quote, or the latest quote is more than 4 days old and prices were not checked in the last 24 hours",
    "financials": "no extracted statements; a newer statement filing found but not extracted; the last check failed; "
                  "or the latest period ended more than 200 days ago and no check for new filings ran in the last 7 days",
    "company": "profile never checked or checked more than 90 days ago, or leadership never checked",
}


def _age_days(iso):
    if not iso:
        return None
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - d).total_seconds() / 86400


def _failed(fr):
    return bool(fr and fr.get("last_attempt") and (not fr.get("last_success") or fr["last_attempt"] > fr["last_success"]))


def needs(market, ids):
    """{issuer_id: [reason, ...]} for the issuers whose prices, financials or company information are missing or outdated."""
    from .server import COVERAGE_SQL
    ids = set(ids)
    q = {r["issuer_id"]: r["t"] for r in db.rows("""SELECT l.issuer_id, MAX(q.obs_time) t FROM quote q JOIN listing l ON l.id=q.listing_id
                                                   JOIN issuer i ON i.id=l.issuer_id WHERE i.market=? AND q.accepted=1 GROUP BY l.issuer_id""", (market,))}
    pe = {r["issuer_id"]: r["pe"] for r in db.rows("""SELECT f.issuer_id, MAX(f.period_end) pe FROM fin_fact f JOIN issuer i ON i.id=f.issuer_id
                                                    WHERE i.market=? AND COALESCE(f.review_status,'')<>'disputed' GROUP BY f.issuer_id""", (market,))}
    gap = {r["id"] for r in db.rows(f"SELECT i.id FROM issuer i WHERE i.market=? AND {COVERAGE_SQL['incomplete']}", (market,))}
    fr = {}
    for r in db.rows("SELECT f.* FROM freshness f JOIN issuer i ON i.id=f.issuer_id WHERE i.market=?", (market,)):
        fr.setdefault(r["issuer_id"], {})[r["domain"]] = r
    prof = {r["id"]: r["profile_checked_at"] for r in db.rows("SELECT id, profile_checked_at FROM issuer WHERE market=?", (market,))}
    out = {}
    for iid in ids:
        why = []
        f = fr.get(iid, {})
        a = _age_days(q.get(iid))
        if a is None:
            why.append("prices: no stored quote")
        elif a > 4 and not ((_age_days((f.get("prices") or {}).get("last_success")) or 99) < 1):
            why.append(f"prices: latest quote {a:.0f} days old")
        fin = f.get("financials")
        if iid not in pe:
            why.append("financials: none extracted")
        elif iid in gap:
            why.append("financials: newer filing found, not yet extracted")
        elif _failed(fin):
            why.append("financials: last check failed")
        else:
            pa = _age_days(pe[iid] + "T00:00:00Z")
            ca = _age_days((fin or {}).get("last_success"))
            if pa > 200 and (ca is None or ca > 7):
                why.append(f"financials: latest period {pe[iid]}" + (f", last checked {ca:.0f} days ago" if ca is not None else ", never checked for new filings"))
        pa = _age_days(prof.get(iid))
        if pa is None:
            why.append("company: profile never checked")
        elif pa > 90:
            why.append(f"company: profile checked {pa:.0f} days ago")
        elif not f.get("leadership"):
            why.append("company: leadership never checked")
        if why:
            out[iid] = why
    return out


def _candidates(market, selection, exchange=None, q=None, coverage=None):
    """Issuer rows in directory order. 'filters' applies the directory's search and coverage filter; every selection
    respects the exchange filter."""
    from .server import dir_where
    if selection == "filters":
        w, args = dir_where(market, q, exchange, coverage)
    else:
        w, args = dir_where(market, None, exchange, None)
    return db.rows(f"""SELECT i.id, i.name, MIN(l.ticker) ticker, (SELECT COUNT(*) FROM fin_fact f WHERE f.issuer_id=i.id) facts
                       FROM issuer i JOIN listing l ON l.issuer_id=i.id WHERE {w} GROUP BY i.id ORDER BY (facts>0) DESC, i.name""", args)


def _busy():
    """issuer_id -> job_id for companies queued or running in an unfinished job."""
    return {r["issuer_id"]: r["job_id"] for r in db.rows(
        f"""SELECT it.issuer_id, it.job_id FROM market_job_item it JOIN market_job j ON j.id=it.job_id
            WHERE j.status IN ({','.join('?' * len(ACTIVE_JOB))}) AND it.status IN ('queued','running')""", ACTIVE_JOB)}


def select(market, selection, exchange=None, q=None, coverage=None):
    rows = _candidates(market, selection, exchange, q, coverage)
    reasons = {}
    if selection == "stale":
        reasons = needs(market, [r["id"] for r in rows])
        rows = [r for r in rows if r["id"] in reasons]
    busy = _busy()
    inuse = [r for r in rows if r["id"] in busy]
    rows = [r for r in rows if r["id"] not in busy]
    return rows, reasons, inuse, busy


def preview(market, selection, exchange=None, q=None, coverage=None):
    rows, reasons, inuse, busy = select(market, selection, exchange, q, coverage)
    by = {"prices": 0, "financials": 0, "company": 0}
    for iid, why in reasons.items():
        for d in {w.split(":")[0] for w in why}:
            by[d] = by.get(d, 0) + 1
    return {"count": len(rows), "selection": selection, "exchange": exchange, "q": q, "coverage": coverage,
            "with_financials": sum(1 for r in rows if r["facts"]), "already_queued": len(inuse),
            "already_queued_jobs": sorted({busy[r["id"]] for r in inuse}), "by_domain": by if selection == "stale" else None,
            "rules": RULES if selection == "stale" else None, "sample": [r["name"] for r in rows[:6]]}


def create(market, selection, exchange=None, q=None, coverage=None, rng=None, concurrency=MAX_WORKERS, by=None):
    rows, reasons, inuse, busy = select(market, selection, exchange, q, coverage)
    if not rows:
        raise ValueError("No companies to queue" + (f" ({len(inuse)} already queued in another job)" if inuse else ""))
    jid = datetime.now(timezone.utc).strftime("J%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    t = now_iso()
    con = db.conn()
    with db.write_lock():
        con.execute("""INSERT INTO market_job(id,market,exchange,selection,filters,scope,rng_from,rng_to,status,total,concurrency,created_at,started_at,note)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (jid, market, exchange, selection, json.dumps({"q": q, "coverage": coverage, "exchange": exchange}),
                     "range" if rng else "latest", rng[0] if rng else None, rng[1] if rng else None, "running", len(rows),
                     max(1, min(int(concurrency), MAX_WORKERS)), t, t,
                     f"{len(inuse)} companies left out: already queued in another job" if inuse else None))
        con.executemany("INSERT INTO market_job_item(job_id,seq,issuer_id,name,ticker,status,reasons) VALUES(?,?,?,?,?,?,?)",
                        [(jid, i, r["id"], r["name"], r["ticker"], "queued", json.dumps(reasons.get(r["id"])) if r["id"] in reasons else None) for i, r in enumerate(rows)])
        con.commit()
    _event(jid, "create", by, companies=len(rows))
    _ensure_manager(jid)
    return jid


# ---------------------------------------------------------------------------------------------- execution
def _event(jid, action, by=None, **extra):
    """Audit trail of control actions, so it is always clear who paused, resumed or cancelled a job and when."""
    con = db.conn()
    with db.write_lock():
        r = con.execute("SELECT events FROM market_job WHERE id=?", (jid,)).fetchone()
        ev = json.loads(r[0] or "[]") if r else []
        ev.append({"at": now_iso(), "action": action, "by": by, **extra})
        con.execute("UPDATE market_job SET events=? WHERE id=?", (json.dumps(ev[-200:]), jid))
        con.commit()


def _job(jid):
    return db.row("SELECT * FROM market_job WHERE id=?", (jid,))


def _set(jid, **kw):
    con = db.conn()
    with db.write_lock():
        con.execute(f"UPDATE market_job SET {', '.join(k + '=?' for k in kw)} WHERE id=?", (*kw.values(), jid))
        con.commit()


def _item_set(jid, iid, **kw):
    con = db.conn()
    with db.write_lock():
        con.execute(f"UPDATE market_job_item SET {', '.join(k + '=?' for k in kw)} WHERE job_id=? AND issuer_id=?", (*kw.values(), jid, iid))
        con.commit()


def _claim(jid):
    con = db.conn()
    with db.write_lock():
        r = con.execute("SELECT issuer_id FROM market_job_item WHERE job_id=? AND status='queued' ORDER BY seq LIMIT 1", (jid,)).fetchone()
        if not r:
            return None
        con.execute("UPDATE market_job_item SET status='running', started_at=?, finished_at=NULL, attempts=attempts+1 WHERE job_id=? AND issuer_id=?", (now_iso(), jid, r[0]))
        con.commit()
    return db.row("SELECT * FROM market_job_item WHERE job_id=? AND issuer_id=?", (jid, r[0]))


def _ensure_manager(jid):
    if db.extraction_disabled():     # test instance: jobs can be created and inspected, but no worker starts
        return
    with _mlock:
        t = _managers.get(jid)
        if t and t.is_alive():
            return
        t = threading.Thread(target=_manage, args=(jid,), daemon=True, name=f"job-{jid}")
        _managers[jid] = t
        t.start()


def _manage(jid):
    workers = {}
    last = time.time()
    try:
        while True:
            job = _job(jid)
            if not job:
                return
            for iid in [k for k, w in workers.items() if not w.is_alive()]:
                workers.pop(iid)
            if job["status"] == "running":
                while len(workers) < job["concurrency"] and _fair(jid, len(workers)) and _slots.acquire(blocking=False):
                    it = _claim(jid)
                    if not it:
                        _slots.release()
                        break
                    w = threading.Thread(target=_work, args=(jid, it), daemon=True, name=f"job-{jid}-{it['issuer_id']}")
                    workers[it["issuer_id"]] = w
                    w.start()
            now = time.time()
            if workers:
                con = db.conn()
                with db.write_lock():
                    con.execute("UPDATE market_job SET active_seconds=active_seconds+? WHERE id=?", (now - last, jid))
                    con.commit()
            last = now
            if not workers:
                job = _job(jid)
                left = db.scalar("SELECT COUNT(*) FROM market_job_item WHERE job_id=? AND status IN ('queued','running')", (jid,))
                if job["status"] == "running" and not left:
                    _set(jid, status="done", finished_at=now_iso())
                    _event(jid, "finished", "worker")
                    return
                if job["status"] == "cancelling":
                    _set(jid, status="cancelled", finished_at=now_iso())
                    _event(jid, "cancelled", "worker")
                    return
                if job["status"] != "running":
                    return          # paused / cancelled / interrupted: nothing active any more
            time.sleep(1)
    except Exception:
        traceback.print_exc()
    finally:
        with _mlock:
            if _managers.get(jid) is threading.current_thread():
                _managers.pop(jid, None)


def _fair(jid, mine):
    """Share the worker slots between running jobs: each gets MAX_WORKERS // n; a job above its share may take a free
    slot only when no other job with queued companies is below its share (a large job cannot starve a small one)."""
    others = db.rows("""SELECT j.id, (SELECT COUNT(*) FROM market_job_item it WHERE it.job_id=j.id AND it.status='running') active
                        FROM market_job j WHERE j.status='running' AND j.id<>?
                        AND EXISTS (SELECT 1 FROM market_job_item it WHERE it.job_id=j.id AND it.status='queued')""", (jid,))
    share = max(1, MAX_WORKERS // (1 + len(others)))
    return mine < share or all(o["active"] >= share for o in others)


def _stop_reason(jid):
    st = db.scalar("SELECT status FROM market_job WHERE id=?", (jid,))
    return "market job paused" if st == "paused" else None


def _classify(rid):
    r = db.row("SELECT status, summary_text FROM extraction_run WHERE id=?", (rid,))
    if not r:
        return "failed", "run record missing"
    if r["status"] == "paused":
        return "queued", r["summary_text"]
    if r["status"] == "failed":
        return "failed", r["summary_text"]
    if r["status"] == "partial":
        return "partial", r["summary_text"]
    n = db.scalar("SELECT COUNT(*) FROM run_change WHERE run_id=? AND change IN ('added','changed')", (rid,))
    return ("updated" if n else "unchanged"), r["summary_text"]


def _work(jid, it):
    iid = it["issuer_id"]
    try:
        job = _job(jid)
        rng = (job["rng_from"], job["rng_to"]) if job["scope"] == "range" else None
        runs = json.loads(it["runs"] or "[]")
        try:
            res, new = extract.create_company_run(iid, rng, jid)
        except KeyError:
            _item_set(jid, iid, status="skipped", finished_at=now_iso(), result="Issuer no longer in the database")
            return
        if not new:
            # already being processed (company page, retry or another job): wait for that run instead of starting a second one
            rid = res
            runs.append(rid)
            _item_set(jid, iid, run_id=rid, runs=json.dumps(runs), result=f"Already being processed by run {rid} - joined it instead of starting a duplicate")
            while db.scalar("SELECT status FROM extraction_run WHERE id=?", (rid,)) in ("running", "queued"):
                time.sleep(2)
        else:
            run = res
            run.stop_check = lambda: _stop_reason(jid)
            run.listing_exchange = job["exchange"]
            rid = run.id
            runs.append(rid)
            _item_set(jid, iid, run_id=rid, runs=json.dumps(runs), result=None)
            extract._execute(run, iid)
        status, text = _classify(rid)
        if status == "queued" and _job(jid)["status"] == "cancelling":
            status = "cancelled"
        _item_set(jid, iid, status=status, finished_at=None if status == "queued" else now_iso(), result=(text or "")[:600])
    except Exception as e:
        traceback.print_exc()
        _item_set(jid, iid, status="failed", finished_at=now_iso(), result=f"Worker error: {str(e)[:300]}")
    finally:
        _slots.release()


# ---------------------------------------------------------------------------------------------- controls
def pause(jid, by=None):
    j = _job(jid)
    if not j:
        raise KeyError(jid)
    _event(jid, "pause", by, was=j["status"])
    if j["status"] == "running":
        _set(jid, status="paused", paused_at=now_iso())
    return get(jid)


def resume(jid, by=None):
    j = _job(jid)
    if not j:
        raise KeyError(jid)
    _event(jid, "resume", by, was=j["status"])
    if j["status"] in ("paused", "interrupted"):
        _set(jid, status="running", paused_at=None, finished_at=None)
        _ensure_manager(jid)
    return get(jid)


def cancel(jid, by=None):
    j = _job(jid)
    if not j:
        raise KeyError(jid)
    _event(jid, "cancel", by, was=j["status"])
    if j["status"] in ACTIVE_JOB:
        con = db.conn()
        with db.write_lock():
            con.execute("UPDATE market_job_item SET status='cancelled', finished_at=?, result=COALESCE(result || ' - ', '') || 'cancelled before it ran to completion' WHERE job_id=? AND status='queued'", (now_iso(), jid))
            running = con.execute("SELECT COUNT(*) FROM market_job_item WHERE job_id=? AND status='running'", (jid,)).fetchone()[0]
            con.execute("UPDATE market_job SET status=?, finished_at=? WHERE id=?", ("cancelling" if running else "cancelled", None if running else now_iso(), jid))
            con.commit()
        if running:
            _ensure_manager(jid)
    return get(jid)


def retry_failed(jid, by=None):
    j = _job(jid)
    if not j:
        raise KeyError(jid)
    if j["status"] == "cancelling":
        raise ValueError("The job is still cancelling")
    con = db.conn()
    with db.write_lock():
        n = con.execute("UPDATE market_job_item SET status='queued', finished_at=NULL, result='retry requested: ' || COALESCE(substr(result,1,200),'') WHERE job_id=? AND status IN ('failed','partial')", (jid,)).rowcount
        if n:
            con.execute("UPDATE market_job SET status='running', finished_at=NULL, paused_at=NULL WHERE id=?", (jid,))
        con.commit()
    _event(jid, "retry", by, was=j["status"], requeued=n)
    if n:
        _ensure_manager(jid)
    return {**get(jid), "requeued": n}


def recover():
    """At startup: jobs that were running are 'interrupted' (their companies queued again, waiting for Resume)."""
    con = db.conn()
    with db.write_lock():
        con.execute("""UPDATE market_job_item SET status='cancelled', finished_at=?, result='interrupted by an application restart while the job was cancelling'
                       WHERE status='running' AND job_id IN (SELECT id FROM market_job WHERE status='cancelling')""", (now_iso(),))
        con.execute("UPDATE market_job SET status='cancelled', finished_at=? WHERE status='cancelling'", (now_iso(),))
        con.execute("""UPDATE market_job_item SET status='queued', started_at=NULL,
                       result='interrupted by an application restart; saved stages are kept and the company runs again on Resume'
                       WHERE status='running'""")
        ids = [r[0] for r in con.execute("SELECT id FROM market_job WHERE status='running'")]
        n = con.execute("UPDATE market_job SET status='interrupted', note=COALESCE(note || '; ', '') || 'interrupted by an application restart at ' || ? WHERE status='running'", (now_iso(),)).rowcount
        con.commit()
    for jid in ids:
        _event(jid, "interrupted", "startup", detail="application restarted while the job was running")
    return n


# ---------------------------------------------------------------------------------------------- read
def _counts(jid):
    c = {r["status"]: r["n"] for r in db.rows("SELECT status, COUNT(*) n FROM market_job_item WHERE job_id=? GROUP BY status", (jid,))}
    c["successful"] = c.get("updated", 0) + c.get("unchanged", 0)
    return c


def get(jid, status=None, offset=0, limit=60):
    j = _job(jid)
    if not j:
        raise KeyError(jid)
    j["filters"] = json.loads(j["filters"] or "{}")
    j["events"] = json.loads(j.get("events") or "[]")
    j["counts"] = _counts(jid)
    j["done"] = sum(j["counts"].get(k, 0) for k in DONE_ITEM)
    end = j["finished_at"] or now_iso()
    j["elapsed_seconds"] = (datetime.fromisoformat(end.replace("Z", "+00:00")) - datetime.fromisoformat(j["started_at"].replace("Z", "+00:00"))).total_seconds()
    j["running"] = db.rows("""SELECT it.issuer_id, it.name, it.ticker, it.run_id, it.started_at,
                              (SELECT s.label FROM run_step s WHERE s.run_id=it.run_id AND s.status='running' ORDER BY s.seq LIMIT 1) step
                              FROM market_job_item it WHERE it.job_id=? AND it.status='running' ORDER BY it.started_at""", (jid,))
    w = "job_id=?" + (" AND status=?" if status else "")
    args = (jid, status) if status else (jid,)
    j["items_total"] = db.scalar(f"SELECT COUNT(*) FROM market_job_item WHERE {w}", args)
    j["items"] = db.rows(f"""SELECT issuer_id, name, ticker, status, reasons, run_id, runs, attempts, started_at, finished_at, result FROM market_job_item
                             WHERE {w} ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'queued' THEN 2 ELSE 1 END,
                             CASE WHEN status='queued' THEN seq END, finished_at DESC, seq LIMIT ? OFFSET ?""", (*args, limit, offset))
    for it in j["items"]:
        it["reasons"] = json.loads(it["reasons"] or "null")
        it["runs"] = json.loads(it["runs"] or "[]")
    j["paused_sources"] = net.host_status()
    j["worker_alive"] = bool(_managers.get(jid) and _managers[jid].is_alive())
    return j


def listing(limit=6):
    act = db.rows(f"SELECT id FROM market_job WHERE status IN ({','.join('?' * len(ACTIVE_JOB))}) ORDER BY created_at DESC", ACTIVE_JOB)
    rec = db.rows(f"SELECT id FROM market_job WHERE status NOT IN ({','.join('?' * len(ACTIVE_JOB))}) ORDER BY created_at DESC LIMIT ?", (*ACTIVE_JOB, limit))
    return {"active": [get(r["id"], limit=0) for r in act], "recent": [get(r["id"], limit=0) for r in rec]}
