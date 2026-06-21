"""Generate steady HTTP traffic against the live demo frontend."""
from __future__ import annotations

import json
import logging
import os
import time
import urllib.request

TARGET = os.environ.get("TARGET_URL", "http://frontend:8080/checkout")
INTERVAL = float(os.environ.get("INTERVAL_SEC", "0.5"))

logging.basicConfig(
    level=logging.INFO,
    format='{"time":%(asctime)s,"service":"loadgen","level":"%(levelname)s","message":"%(message)s"}',
    datefmt="%s",
)


def main():
    logging.info("loadgen -> %s every %.1fs", TARGET, INTERVAL)
    while True:
        t0 = time.time()
        status = "200"
        try:
            with urllib.request.urlopen(TARGET, timeout=5) as resp:
                status = str(resp.status)
        except Exception as exc:
            status = "500"
            logging.error("request failed: %s", exc)
        dur_ms = (time.time() - t0) * 1000
        logging.info(
            "trace request target=%s status=%s duration_ms=%.1f",
            TARGET, status, dur_ms,
        )
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
