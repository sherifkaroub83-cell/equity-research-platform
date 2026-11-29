"""Screenshot helper: python scripts/browser/capture_e.py <out_folder> <name> <WxH> <url_fragment> [budget_ms]"""
import os
import subprocess
import sys

CH = os.path.expanduser(r"~\AppData\Local\ms-playwright\chromium-1248\chrome-win64\chrome.exe")
out, name, size, frag = sys.argv[1:5]
budget = sys.argv[5] if len(sys.argv) > 5 else "15000"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
path = os.path.join(ROOT, "docs", "evidence", out, name + ".png")
os.makedirs(os.path.dirname(path), exist_ok=True)
if os.path.exists(path):
    os.remove(path)
try:
    subprocess.run([CH, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", f"--window-size={size}",
                    f"--virtual-time-budget={budget}", f"--screenshot={path}", "http://127.0.0.1:8765/" + frag], capture_output=True, timeout=150)
except subprocess.TimeoutExpired:
    pass
print(name, "ok" if os.path.exists(path) else "FAILED")
