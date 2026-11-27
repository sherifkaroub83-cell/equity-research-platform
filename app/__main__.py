"""Launch: python -m app  (START.cmd does this and opens the browser)."""
import os
import socket
import sys
import threading
import time
import webbrowser
from datetime import datetime, timezone

import uvicorn

from . import db, extract, importer, markets, providers

PORT = int(os.environ.get("ERP_PORT", "8765"))


def _port_in_use(p):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) == 0


def _auto_refresh():
    """Refresh market data that is older than 6 hours, one market after another."""
    time.sleep(2)
    for m in ("EG", "SA", "AE", "US"):
        last = db.kv_get(f"market_refreshed:{m}")
        if last:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds()
            if age < 6 * 3600:
                continue
        rid, _ = markets.start_market_run(m)
        while db.scalar("SELECT status FROM extraction_run WHERE id=?", (rid,)) == "running":
            time.sleep(2)


def main():
    url = f"http://127.0.0.1:{PORT}/"
    if _port_in_use(PORT):
        print(f"Already running - opening {url}")
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        return
    db.init()
    providers.load_all()
    if not db.kv_get("legacy_import"):
        print("First start: importing existing data into data/research.db ...")
        print(importer.run())
    extract.recover_stale_runs()
    if "--no-auto" not in sys.argv:
        threading.Thread(target=_auto_refresh, daemon=True).start()
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"Equity Research Platform running at {url}  (close this window to stop)")
    from .server import app
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
