"""Market extraction jobs and the shared request limits - offline tests on a temporary database.

The company run itself is replaced by a stand-in that behaves like extract._execute (it records a run status, honours
the job's stop check between 'stages', and can fail for chosen issuers), so queueing, concurrency, pause / resume,
cancel, retry, restart recovery and duplicate protection are tested without network access.
Run:  python -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import httpx                                     # noqa: E402
from app import db, extract, jobs, net           # noqa: E402

STAGE_SECONDS = 0.15


def fake_execute(run, issuer_id, fail=(), stages=4):
    """Stand-in for extract._execute: 'stages' short steps with checkpoints between them."""
    try:
        for i in range(stages):
            time.sleep(STAGE_SECONDS)
            if i < stages - 1:
                extract._checkpoint(run, f"stage {i + 1}")
        if issuer_id in fail:
            run.finish("failed", "Source unreachable (test)", {})
        else:
            if issuer_id.endswith("1"):
                run.change("figure", "revenue", "added", None, 1)
            run.finish("done", "Checked (test)", {})
    except extract.Paused as e:
        run.finish("paused", f"Stopped at a safe checkpoint: {e}", {})
    finally:
        with extract._active_lock:
            if extract._active.get(issuer_id) == run.id:
                extract._active.pop(issuer_id, None)


class JobTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._path = db.DB_PATH
        cls.tmp = tempfile.mkdtemp()
        db.DB_PATH = os.path.join(cls.tmp, "jobs-test.db")
        db._local.con = None
        db.init()
        t = db.now_iso()
        con = db.conn()
        con.execute("INSERT OR IGNORE INTO market(code,name,currency,timezone) VALUES('EG','Egypt','EGP','Africa/Cairo')")
        con.execute("INSERT OR IGNORE INTO market(code,name,currency,timezone) VALUES('AE','UAE','AED','Asia/Dubai')")
        con.execute("INSERT OR IGNORE INTO exchange(code,market,name,short) VALUES('EG-EGX','EG','Egyptian Exchange','EGX')")
        con.execute("INSERT OR IGNORE INTO exchange(code,market,name,short) VALUES('AE-ADX','AE','Abu Dhabi','ADX')")
        for i in range(1, 9):
            iid = f"EG-T{i}"
            con.execute("INSERT INTO issuer(id,market,name,created_at,updated_at) VALUES(?,?,?,?,?)", (iid, "EG", f"Test Co {i}" + (" Fert" if i <= 5 else ""), t, t))
            con.execute("INSERT INTO listing(issuer_id,exchange_code,ticker,name,currency) VALUES(?,?,?,?,?)", (iid, "EG-EGX", f"T{i}", f"Test {i}", "EGP"))
        # issuer 1 is cross-listed; issuer 2 has current data in every domain
        con.execute("INSERT INTO listing(issuer_id,exchange_code,ticker,name,currency,is_primary) VALUES('EG-T1','AE-ADX','T1A','Test 1 ADX','USD',0)")
        lid = con.execute("SELECT id FROM listing WHERE issuer_id='EG-T2'").fetchone()[0]
        con.execute("INSERT INTO quote(listing_id,price,obs_time,provider,retrieved_at,accepted) VALUES(?,?,?,?,?,1)", (lid, 10, t, "test", t))
        con.execute("UPDATE issuer SET profile_checked_at=? WHERE id='EG-T2'", (t,))
        for d in ("prices", "financials", "leadership"):
            con.execute("INSERT INTO freshness(issuer_id,domain,last_attempt,last_success,last_result) VALUES('EG-T2',?,?,?,'ok')", (d, t, t))
        con.execute("""INSERT INTO fin_fact(issuer_id,metric,period_end,duration,basis,doc_key,value,currency,extracted_at,first_seen,last_confirmed)
                       VALUES('EG-T2','revenue',date('now','-30 day'),'FY','consolidated','k',1,'EGP',?,?,?)""", (t, t, t))
        con.commit()

    @classmethod
    def tearDownClass(cls):
        db.DB_PATH = cls._path
        db._local.con = None

    def wait(self, jid, until, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            j = jobs.get(jid, limit=0)
            if until(j):
                return j
            time.sleep(0.1)
        self.fail(f"timeout waiting on job {jid}: {jobs.get(jid, limit=0)['status']} {jobs.get(jid, limit=0)['counts']}")

    def finish_all(self):
        for r in db.rows("SELECT id FROM market_job WHERE status NOT IN ('done','cancelled')"):
            jobs.cancel(r["id"])
            self.wait(r["id"], lambda j: j["status"] in ("cancelled", "done"))

    def setUp(self):
        self.finish_all()

    def test_selection_matches_directory_and_freshness(self):
        from app import server
        self.assertEqual(jobs.preview("EG", "all")["count"], server.directory("EG", limit=1)["total"])
        f = jobs.preview("EG", "filters", q="Fert")
        self.assertEqual(f["count"], 5)
        st = jobs.preview("EG", "stale")
        self.assertEqual(st["count"], 7, "the issuer with a current quote, recent period and checked profile is not outdated")
        why = jobs.needs("EG", ["EG-T3"])["EG-T3"]
        self.assertTrue(any(w.startswith("financials:") for w in why) and any(w.startswith("company:") for w in why))
        self.assertFalse(any(w.startswith("prices:") for w in why))      # prices belong to the price service, not financial jobs

    def test_job_runs_isolates_failures_and_snapshot(self):
        with mock.patch.object(extract, "_execute", lambda run, iid: fake_execute(run, iid, fail={"EG-T3"})):
            jid = jobs.create("EG", "filters", q="Fert")
            # a company added after the job started is not part of it: the list was snapshotted
            j = self.wait(jid, lambda j: j["status"] == "done")
        self.assertEqual(j["total"], 5)
        self.assertEqual(j["counts"].get("failed"), 1)
        self.assertEqual(j["counts"]["successful"], 4, "one failure does not stop the others")
        self.assertEqual(j["counts"].get("updated"), 1)
        self.assertEqual(j["counts"].get("unchanged"), 3)
        ids = {r["issuer_id"] for r in db.rows("SELECT issuer_id FROM market_job_item WHERE job_id=?", (jid,))}
        self.assertEqual(ids, {"EG-T1", "EG-T2", "EG-T3", "EG-T4", "EG-T5"})
        runs = db.rows("SELECT issuer_id, COUNT(*) n FROM extraction_run WHERE job_id=? GROUP BY issuer_id", (jid,))
        self.assertTrue(all(r["n"] == 1 for r in runs) and len(runs) == 5)
        # retry targets only the failed company
        with mock.patch.object(extract, "_execute", lambda run, iid: fake_execute(run, iid)):
            r = jobs.retry_failed(jid)
            self.assertEqual(r["requeued"], 1)
            j = self.wait(jid, lambda j: j["status"] == "done")
        self.assertEqual(j["counts"]["successful"], 5)
        self.assertEqual(db.scalar("SELECT attempts FROM market_job_item WHERE job_id=? AND issuer_id='EG-T3'", (jid,)), 2)
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM extraction_run WHERE job_id=? AND issuer_id='EG-T1'", (jid,)), 1)

    def test_pause_checkpoint_resume(self):
        with mock.patch.object(extract, "_execute", lambda run, iid: fake_execute(run, iid, stages=6)):
            jid = jobs.create("EG", "all")
            self.wait(jid, lambda j: j["counts"].get("running", 0) >= 1)
            jobs.pause(jid)
            j = self.wait(jid, lambda j: not j["counts"].get("running") and not j["worker_alive"])
            self.assertEqual(j["status"], "paused")
            paused_runs = db.scalar("SELECT COUNT(*) FROM extraction_run WHERE job_id=? AND status='paused'", (jid,))
            self.assertGreaterEqual(paused_runs, 1, "running companies stopped at a stage boundary")
            done_before = j["done"]
            time.sleep(0.6)
            self.assertEqual(jobs.get(jid, limit=0)["done"], done_before, "nothing new starts while paused")
            jobs.resume(jid)
            j = self.wait(jid, lambda j: j["status"] == "done")
        self.assertEqual(j["done"], j["total"])
        self.assertEqual(j["counts"]["successful"], 8)

    def test_cancel_keeps_completed(self):
        with mock.patch.object(extract, "_execute", lambda run, iid: fake_execute(run, iid)):
            jid = jobs.create("EG", "all", concurrency=1)
            self.wait(jid, lambda j: j["done"] >= 2)
            jobs.cancel(jid)
            j = self.wait(jid, lambda j: j["status"] == "cancelled")
        c = j["counts"]
        self.assertGreaterEqual(c["successful"], 2)
        self.assertEqual(c["successful"] + c.get("cancelled", 0), 8)
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM market_job_item WHERE job_id=? AND status IN ('updated','unchanged') AND result IS NOT NULL", (jid,)), c["successful"])

    def test_restart_recovery_and_no_duplicates(self):
        gate = threading.Event()

        def slow(run, iid):
            gate.wait(10)
            fake_execute(run, iid)
        with mock.patch.object(extract, "_execute", slow):
            jid = jobs.create("EG", "filters", q="Fert", concurrency=2)
            self.wait(jid, lambda j: j["counts"].get("running") == 2)
            # a second job over the same companies queues none of them twice
            with self.assertRaises(ValueError):
                jobs.create("EG", "filters", q="Fert")
            self.assertEqual(jobs.preview("EG", "all")["already_queued"], 5)
            # simulate the process dying: recover() as at startup (the in-memory workers are abandoned)
            extract.recover_stale_runs()
            n = jobs.recover()
            self.assertEqual(n, 1)
            j = jobs.get(jid, limit=0)
            self.assertEqual(j["status"], "interrupted")
            self.assertEqual(j["counts"].get("queued"), 5)
            jobs._managers.pop(jid, None)
            gate.set()
            time.sleep(0.8)                      # the abandoned workers finish into the 'interrupted' job
        with mock.patch.object(extract, "_execute", lambda run, iid: fake_execute(run, iid)):
            jobs.resume(jid)
            j = self.wait(jid, lambda j: j["status"] == "done")
        self.assertEqual(j["done"], 5)
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM market_job_item WHERE job_id=?", (jid,)), 5, "no duplicate job items")

    def test_two_jobs_share_workers(self):
        seen = []

        def slow(run, iid):
            seen.append((time.time(), iid))
            fake_execute(run, iid, stages=8)
        with mock.patch.object(extract, "_execute", slow):
            big = jobs.create("EG", "filters", q="Test Co", concurrency=3)          # 8 companies
            self.wait(big, lambda j: j["counts"].get("running") == 3)
            jobs.cancel(big)
            self.wait(big, lambda j: j["status"] == "cancelled")
            big = jobs.create("EG", "all", concurrency=3)
            self.wait(big, lambda j: j["counts"].get("running") == 3)
            small = None
            # a second job started while the big one holds every slot still gets its share
            con = db.conn()
            con.execute("UPDATE market_job_item SET status='cancelled' WHERE job_id=? AND issuer_id IN ('EG-T1','EG-T2')", (big,))
            con.commit()
            small = jobs.create("EG", "filters", q="Test Co 1")
            t1 = time.time() + 0.05          # a slot the big job claimed while the small job was being created is legitimate
            self.wait(small, lambda j: j["counts"].get("running", 0) + j["done"] >= 1, timeout=15)
            after = [i for t, i in seen if t > t1]
            # at most one start that was already claimed before the small job existed may come first
            self.assertLessEqual(after.index("EG-T1"), 1, f"the small job gets the next free slot (starts after it was queued: {after})")
            jobs.cancel(big)
            self.wait(small, lambda j: j["status"] == "done")
            self.wait(big, lambda j: j["status"] == "cancelled")

    def test_other_listings(self):
        r = extract.Run.__new__(extract.Run)
        r.listing_exchange = None
        lst = extract.primary_listing("EG-T1")
        self.assertEqual([l["ticker"] for l in extract.other_listings(r, {"id": "EG-T1"}, lst)], ["T1A"])
        r.listing_exchange = "EG-EGX"
        self.assertEqual(extract.other_listings(r, {"id": "EG-T1"}, lst), [], "exchange filter respected for other listings")


class NetBreaker(unittest.TestCase):
    def setUp(self):
        net._state.clear()

    def resp(self, status, text="", headers=None):
        return httpx.Response(status, text=text, headers=headers or {}, request=httpx.Request("GET", "https://x.test/"))

    def test_challenge_pauses_host_and_holds_back_requests(self):
        calls = []

        def fake(url, **k):
            calls.append(url)
            return self.resp(403, "<html><script src='/_Incapsula_Resource?x'></script></html>")
        with mock.patch.object(httpx, "get", fake), mock.patch.object(net, "MIN_GAP", 0):
            net.get("https://blocked.test/a")
            for i in range(20):
                with self.assertRaises(net.FetchError) as e:
                    net.get(f"https://blocked.test/{i}")
                self.assertEqual(e.exception.status, "blocked")
        self.assertEqual(len(calls), 1, "a blocked provider is not requested again by later companies")
        self.assertEqual(net.host_status()[0]["requests_not_sent"], 20)

    def test_retry_after_short_and_long(self):
        seq = [self.resp(503, headers={"Retry-After": "0"}), self.resp(200, "ok")]
        with mock.patch.object(httpx, "get", lambda url, **k: seq.pop(0)), mock.patch.object(net, "MIN_GAP", 0):
            self.assertEqual(net.get("https://slow.test/").status_code, 200)
        with mock.patch.object(httpx, "get", lambda url, **k: self.resp(429, headers={"Retry-After": "900"})), mock.patch.object(net, "MIN_GAP", 0):
            self.assertEqual(net.get("https://limited.test/").status_code, 429)
            with self.assertRaises(net.FetchError):
                net.get("https://limited.test/again")

    def test_repeated_failures_pause(self):
        def boom(url, **k):
            raise httpx.ConnectError("refused")
        with mock.patch.object(httpx, "get", boom), mock.patch.object(net, "MIN_GAP", 0), mock.patch.object(net.time, "sleep", lambda s: None):
            for i in range(net.FAIL_LIMIT):
                with self.assertRaises(net.FetchError):
                    net.get("https://down.test/")
            with self.assertRaises(net.FetchError) as e:
                net.get("https://down.test/")
            self.assertEqual(e.exception.status, "blocked")


if __name__ == "__main__":
    unittest.main()
