"""Screenshots for the 27 Nov 2026 research / retry / Arabic session (python scripts/browser/capture_b.py [name ...])."""
import os
import subprocess
import sys

CH = os.path.expanduser(r"~\AppData\Local\ms-playwright\chromium-1248\chrome-win64\chrome.exe")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "docs", "evidence", "2026-11-27b")
BASE = "http://127.0.0.1:8765/"
SHOTS = [
    ("02-ibnsina-after-top", "1440,1600", "#/c/EG-EGS512O1C012"),
    ("03-juhayna-status-and-research", "1440,4200", "#/c/EG-EGS30901C010"),
    ("04-retry-cleopatra-FY2025", "1440,1100", "#/c/EG-EGS729J1C018?run=20261127-085258-a0cb7b"),
    ("05-retry-juhayna-Q3-english-corrections", "1440,1100", "#/c/EG-EGS30901C010?run=20261127-091335-cf52d5"),
    ("06-retry-juhayna-Q3-arabic", "1440,1100", "#/c/EG-EGS30901C010?run=20261127-091420-af9a65"),
    ("07-juhayna-Q3-arabic-extracted-lines", "1440,1500", "#/c/EG-EGS30901C010?lines=293"),
    ("08-egypt-directory-coverage-filters", "1440,1300", "#/m/EG?cov=verified"),
    ("09-ibnsina-research-run", "1440,1300", "#/c/EG-EGS512O1C012?run=20261127-091031-ac81a1"),
]
only = set(sys.argv[1:])
for name, size, frag in SHOTS:
    if only and name not in only:
        continue
    path = os.path.join(OUT, name + ".png")
    subprocess.run([CH, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--window-size={size}", "--virtual-time-budget=12000",
                    f"--screenshot={path}", BASE + frag], capture_output=True, text=True, timeout=150)
    print(name, "ok" if os.path.exists(path) else "FAILED")
