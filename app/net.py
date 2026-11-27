"""HTTP helper: polite per-host pacing, identifiable user agent, raw-response archive."""
import hashlib
import os
import threading
import time

import httpx

from .db import ROOT

BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
RAW_DIR = os.path.join(ROOT, "data", "raw")

_host_last = {}
_lock = threading.Lock()
MIN_GAP = 1.0  # seconds between requests to the same host


class FetchError(Exception):
    def __init__(self, msg, status=None, url=None):
        super().__init__(msg)
        self.status = status
        self.url = url


def _pace(host):
    with _lock:
        last = _host_last.get(host, 0)
        wait = MIN_GAP - (time.time() - last)
        _host_last[host] = time.time() + max(wait, 0)
    if wait > 0:
        time.sleep(wait)


def get(url, headers=None, timeout=30, ua=None, accept=None, follow=True):
    h = {"User-Agent": ua or BROWSER_UA, "Accept-Language": "en,ar;q=0.8"}
    if accept:
        h["Accept"] = accept
    if headers:
        h.update(headers)
    host = httpx.URL(url).host
    _pace(host)
    try:
        r = httpx.get(url, headers=h, timeout=timeout, follow_redirects=follow)
    except httpx.HTTPError as e:
        raise FetchError(f"{type(e).__name__}: {e}", None, url)
    return r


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
