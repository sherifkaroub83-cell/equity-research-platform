"""HTTP helper: polite per-host pacing, retry instructions, a shared circuit breaker, raw-response archive.

Every request in the app goes through get(), so these rules hold for one company run and for a market job with
several workers alike:
* pacing - a minimum gap between requests to the same host (HOST_GAP, default 1 s), shared by all threads;
* temporary failures (timeouts, connection resets, HTTP 429/502/503/504) are retried with backoff, honouring the
  server's Retry-After when it asks for a short wait;
* a host that asks for a long wait, answers with a bot-protection challenge, or keeps failing is paused for a while:
  further requests to it fail immediately with FetchError(status="blocked") instead of being sent, so one blocked
  provider cannot be hammered by hundreds of queued companies. host_status() lists paused hosts for the UI.
"""
import hashlib
import os
import re
import threading
import time

import httpx

from .db import ROOT

BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
RAW_DIR = os.path.join(ROOT, "data", "raw")

_host_last = {}
_lock = threading.Lock()
MIN_GAP = 1.0  # seconds between requests to the same host
# source-specific request limits (seconds between requests); SEC allows 10/s, the scraped data providers get more room
HOST_GAP = {"www.sec.gov": 0.15, "data.sec.gov": 0.15, "efts.sec.gov": 0.2,
            "query1.finance.yahoo.com": 0.6, "query2.finance.yahoo.com": 0.6,
            "stockanalysis.com": 1.5, "www.mubasher.info": 1.5, "news.google.com": 2.0}
RETRY_STATUS = {429, 502, 503, 504}
MAX_SHORT_WAIT = 30          # follow a Retry-After up to this many seconds; longer means the host is paused
FAIL_LIMIT = 3               # consecutive failed requests before a host is paused
PAUSE_FAILING = 10 * 60
PAUSE_CHALLENGE = 30 * 60
CHALLENGE = re.compile(r"_Incapsula_Resource|cf-browser-verification|challenge-platform|Just a moment\.\.\.|Attention Required", re.I)

_state = {}                  # host -> {"fails": n, "until": epoch, "reason": str, "since": epoch, "skipped": n}


class FetchError(Exception):
    def __init__(self, msg, status=None, url=None):
        super().__init__(msg)
        self.status = status
        self.url = url


def _pace(host):
    gap = HOST_GAP.get(host, MIN_GAP)
    with _lock:
        last = _host_last.get(host, 0)
        wait = gap - (time.time() - last)
        _host_last[host] = time.time() + max(wait, 0)
    if wait > 0:
        time.sleep(wait)


def _pause(host, seconds, reason):
    with _lock:
        s = _state.setdefault(host, {"fails": 0, "skipped": 0})
        s.update(until=time.time() + seconds, reason=reason, since=time.time())


def _ok(host):
    with _lock:
        s = _state.get(host)
        if s:
            s["fails"] = 0


def _failed(host, reason):
    with _lock:
        s = _state.setdefault(host, {"fails": 0, "skipped": 0})
        s["fails"] += 1
        n = s["fails"]
    if n >= FAIL_LIMIT:
        _pause(host, PAUSE_FAILING, f"{n} consecutive failures ({reason})")


def blocked(host):
    with _lock:
        s = _state.get(host)
        if s and s.get("until", 0) > time.time():
            s["skipped"] = s.get("skipped", 0) + 1
            return s
    return None


def host_status():
    now = time.time()
    with _lock:
        return [{"host": h, "reason": s.get("reason"), "until": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(s["until"])),
                 "seconds_left": int(s["until"] - now), "requests_not_sent": s.get("skipped", 0)}
                for h, s in _state.items() if s.get("until", 0) > now]


def _retry_after(r):
    v = r.headers.get("retry-after")
    if not v:
        return None
    try:
        return max(0, int(float(v)))
    except ValueError:
        from email.utils import parsedate_to_datetime
        try:
            return max(0, int(parsedate_to_datetime(v).timestamp() - time.time()))
        except Exception:
            return None


def get(url, headers=None, timeout=30, ua=None, accept=None, follow=True, retries=2, data=None):
    h = {"User-Agent": ua or BROWSER_UA, "Accept-Language": "en,ar;q=0.8"}
    if accept:
        h["Accept"] = accept
    if headers:
        h.update(headers)
    host = httpx.URL(url).host
    attempt = 0
    while True:
        b = blocked(host)
        if b:
            raise FetchError(f"{host} paused until {time.strftime('%H:%M', time.localtime(b['until']))} after {b['reason']} - request not sent", "blocked", url)
        _pace(host)
        try:
            r = (httpx.post(url, data=data, headers=h, timeout=timeout, follow_redirects=follow) if data is not None
                 else httpx.get(url, headers=h, timeout=timeout, follow_redirects=follow))
        except httpx.HTTPError as e:
            transient = isinstance(e, (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError))
            if transient and attempt < min(retries, 1):     # one quick retry; a dead host should not cost minutes
                attempt += 1
                time.sleep(3)
                continue
            _failed(host, type(e).__name__)
            raise FetchError(f"{type(e).__name__}: {e}", None, url)
        if r.status_code in (403, 503, 429) and len(r.content) < 20000 and CHALLENGE.search(r.text[:3000]):
            _pause(host, PAUSE_CHALLENGE, "a bot-protection challenge (not bypassed)")
            return r
        if r.status_code in RETRY_STATUS:
            ra = _retry_after(r)
            if ra is not None and ra > MAX_SHORT_WAIT:
                _pause(host, min(ra, 3600), f"HTTP {r.status_code} asking to retry after {ra} s")
                return r
            if attempt < retries:
                attempt += 1
                time.sleep(ra if ra is not None else (2, 6)[min(attempt - 1, 1)])
                continue
            _failed(host, f"HTTP {r.status_code}")
            return r
        _ok(host)
        return r


def post(url, data, **kw):
    """Form POST with the same pacing, retry and circuit-breaker rules as get()."""
    return get(url, data=data, **kw)


def sha(content: bytes):
    return hashlib.sha256(content).hexdigest()[:16]


def archive(provider, content: bytes, ext="html"):
    """Keep the raw response so a figure can be traced back to exactly what was read."""
    d = os.path.join(RAW_DIR, provider, time.strftime("%Y%m%d"))
    os.makedirs(d, exist_ok=True)
    h = sha(content)
    p = os.path.join(d, f"{h}.{ext}")
    if not os.path.exists(p):
        with open(p, "wb") as f:
            f.write(content)
    return os.path.relpath(p, ROOT), h
