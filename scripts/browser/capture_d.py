"""Screenshots for the Orascom diagnosis (python scripts/browser/capture_d.py [name ...]). The app must be running (START.cmd)."""
import os
import subprocess
import sys

CH = os.path.expanduser(r"~\AppData\Local\ms-playwright\chromium-1248\chrome-win64\chrome.exe")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "docs", "evidence", "2026-11-27d")
BASE = "http://127.0.0.1:8765/"
SHOTS = [
    ("03-orascom-after", "1440,2300", "#/c/EG-EGS95001C011"),
    ("04-orascom-run-v6-panel", "1440,1500", "#/c/EG-EGS95001C011?run=20261127-160432-9b98a9"),
    ("05-orascom-about-installation", "1440,1000", "#/c/EG-EGS95001C011?about=1"),
    ("06-orascom-first-fixed-run-panel", "1440,1700", "#/c/EG-EGS95001C011?run=20261127-150929-c00609"),
    ("07-egypt-directory-coverage-filters", "1440,1300", "#/m/EG?cov=verified"),
    ("08-abou-kir-after", "1440,1800", "#/c/EG-EGS38191C010"),
    ("09-orascom-full-page", "1440,6200", "#/c/EG-EGS95001C011"),
]
only = set(sys.argv[1:])
for name, size, frag in SHOTS:
    if only and name not in only:
        continue
    path = os.path.join(OUT, name + ".png")
    if os.path.exists(path):
        os.remove(path)          # never report an old file as a new capture
    try:
        subprocess.run([CH, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", f"--window-size={size}",
                        f"--virtual-time-budget={os.environ.get('SHOT_BUDGET', '15000')}", f"--screenshot={path}", BASE + frag], capture_output=True, text=True, timeout=150)
    except subprocess.TimeoutExpired:
        pass
    print(name, "ok" if os.path.exists(path) else "FAILED")
