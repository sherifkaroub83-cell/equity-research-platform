"""Re-capture the evidence screenshots from the running app (python scripts/browser/capture.py)."""
import os
import subprocess
import sys

CH = os.path.expanduser(r"~\AppData\Local\ms-playwright\chromium-1248\chrome-win64\chrome.exe")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "docs", "evidence", "2026-11-27")
BASE = "http://127.0.0.1:8765/"
SHOTS = [
    ("02-after-cleopatra-profile", "1440,1500", "#/c/EG-EGS729J1C018", 10000),
    ("02-after-juhayna-profile", "1440,1500", "#/c/EG-EGS30901C010", 10000),
    ("02-after-palmhills-profile", "1440,1500", "#/c/EG-EGS655L1C012", 10000),
    ("03-cleopatra-financial-coverage", "1440,2600", "#/c/EG-EGS729J1C018", 12000),
    ("03-palmhills-financial-coverage", "1440,2600", "#/c/EG-EGS655L1C012", 12000),
    ("04-extraction-result-cleopatra-first-run", "1440,1400", "#/c/EG-EGS729J1C018?run=20261126-225328-73b4cc", 10000),
    ("04-extraction-result-cleopatra-rerun-reuse", "1440,1400", "#/c/EG-EGS729J1C018?run=20261126-230403-0afbc1", 10000),
    ("05-source-trace-palmhills-total-assets-OCR", "1440,1100", "#/c/EG-EGS655L1C012?fact=977", 10000),
    ("05-source-trace-cleopatra-revenue", "1440,1100", "#/c/EG-EGS729J1C018?fact=899", 10000),
    ("06-extracted-lines-palmhills-FY2025", "1440,1500", "#/c/EG-EGS655L1C012?lines=222", 10000),
    ("07-egypt-market-coverage-filter", "1440,1500", "#/m/EG?cov=verified", 10000),
    ("07-egx30-constituents", "1440,2200", "#/i/EGX30", 10000),
]
only = set(sys.argv[1:])
for name, size, frag, budget in SHOTS:
    if only and name not in only:
        continue
    path = os.path.join(OUT, name + ".png")
    r = subprocess.run([CH, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--window-size={size}", f"--virtual-time-budget={budget}",
                        f"--screenshot={path}", BASE + frag], capture_output=True, text=True, timeout=120)
    print(name, "ok" if os.path.exists(path) else "FAILED")
