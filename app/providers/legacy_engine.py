"""Bridge to the existing Windows PowerShell extraction engine (engine/refresh.ps1).

The engine already handles three disclosure sources well, so it is reused rather than rewritten:
  - Saudi Exchange company profile tables (SA)
  - DFM financial-report disclosures: PDF download + text extraction (AE, DFM-listed)
  - Registered issuer investor-relations pages (config/issuer-sources.json): PDF discovery,
    text extraction and Windows OCR for scanned statements (EG)
It writes data/issuers/<id>.json; this module streams its progress lines and returns that file.
"""
import json
import os
import subprocess
import threading

from ..db import ROOT
from . import Provider, register


def registered_ir():
    p = os.path.join(ROOT, "config", "issuer-sources.json")
    try:
        with open(p, encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return {}


ENGINE_SLOT = threading.Semaphore(1)


@register
class LegacyEngine(Provider):
    id = "disclosures"
    name = "Disclosure extractor (exchange disclosures + issuer IR PDFs, with OCR)"
    trust = "issuer"
    capabilities = ("filings", "figures")
    markets = ("EG", "SA", "AE")
    homepage = ""
    terms = "Reads official exchange disclosure pages and issuer investor-relations documents."
    languages = ("en", "ar")

    def source_for(self, issuer_id, exchange_code):
        c = issuer_id[:2]
        reg = registered_ir().get(issuer_id)
        if c == "SA":
            sym = issuer_id[3:]
            return {"kind": "Saudi Exchange company profile (financial tables)", "trust": "exchange",
                    "url": f"https://www.saudiexchange.sa/wps/portal/saudiexchange/hidden/company-profile-main/?companySymbol={sym}"}
        if c == "AE" and exchange_code in ("AE-DFM", "AE-NASDAQDUBAI"):
            sym = issuer_id[3:]
            return {"kind": "DFM financial-report disclosures (PDF)", "trust": "exchange",
                    "url": f"https://www.dfm.ae/the-exchange/market-information/company/{sym}/reports/financial-reports"}
        if reg:
            return {"kind": reg.get("label") or "Issuer investor relations", "trust": "issuer", "url": reg.get("page"), "registration": reg}
        return None

    def run(self, issuer_id, on_line=None, timeout=1500):
        # one engine process at a time: it rewrites shared files (dashboard, roster caches) and has its own crawler
        with ENGINE_SLOT:
            return self._run(issuer_id, on_line, timeout)

    def _run(self, issuer_id, on_line=None, timeout=1500):
        ps = os.path.join(ROOT, "engine", "refresh.ps1")
        cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "RemoteSigned", "-File", ps, "company", issuer_id]
        p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines = []
        for raw in iter(p.stdout.readline, b""):
            try:
                line = raw.decode("utf-8")
            except UnicodeDecodeError:
                line = raw.decode("cp1252", errors="replace")
            line = line.rstrip()
            if not line:
                continue
            lines.append(line)
            if on_line:
                on_line(line)
        p.wait(timeout=timeout)
        path = os.path.join(ROOT, "data", "issuers", f"{issuer_id}.json")
        doc = None
        if os.path.exists(path):
            with open(path, encoding="utf-8-sig") as f:
                doc = json.load(f)
        return {"exit": p.returncode, "lines": lines, "doc": doc}
