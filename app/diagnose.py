"""Diagnostics for a saved filing: re-run statement parsing on the stored PDF (cached OCR) and print
every row with its column, assessment and reason. Usage: python -m app.diagnose <filing_id> [statement]"""
import json
sys_reconf = None
import os
import sys

from . import db, net, statements as S
from .db import ROOT


def run(fid, only=None):
    sys.stdout.reconfigure(encoding="utf-8")
    f = db.row("SELECT * FROM filing WHERE id=?", (fid,))
    iss = db.row("SELECT * FROM issuer WHERE id=?", (f["issuer_id"],))
    path = os.path.join(ROOT, f["local_path"])
    h = net.sha(open(path, "rb").read())
    res = S.extract_document(path, h, [iss["name"]], fye=iss.get("fye_month") or 12)
    print(f"filing {fid} {f['title']} pages={res['pages']} identity={res['identity']}")
    for kind, sts in res["found"].items():
        if only and kind != only:
            continue
        for st in sts:
            q = S.assess(st)
            print(f"== {kind} page {st['page']} ocr={st['ocr']} scale={st['scale']}")
            for k, c in enumerate(st["columns"]):
                print(f"   col{k} {c['period_end']} {c['months']} verified={c['verified']} heading={c['heading'][-50:]!r} check={q[k]['ok']} {q[k]['msg'][:160]}")
            for i, r in enumerate(st["rows"]):
                vals = " | ".join(f"{k}:{r['vals'][k][1]}" + ("!" if i in q[k]['bad'] else "") + ("✓" if i in q[k].get('confirmed', ()) else "") for k in sorted(r["vals"]))
                print(f"   {i:>3} {(r.get('metric') or ''):<14} {r['label'][:60]:<60} {vals}")


if __name__ == "__main__":
    run(int(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else None)
