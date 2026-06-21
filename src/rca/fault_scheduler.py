"""CLI entry for chaos mode — continuous random stress-ng faults."""
from __future__ import annotations

import argparse
import signal
import sys
import time

from rca.fault_injector import FAULT_TYPES, SERVICES, start_chaos, stop_chaos


def main() -> None:
    parser = argparse.ArgumentParser(description="Chaos mode: random stress-ng faults")
    parser.add_argument("--interval", type=float, default=25.0, help="seconds between faults")
    parser.add_argument("--duration", type=int, default=35, help="each fault duration (sec)")
    args = parser.parse_args()

    print(f"Chaos mode: random faults on {SERVICES}")
    print(f"Fault types: {FAULT_TYPES}")
    print(f"Interval: {args.interval}s | Duration: {args.duration}s per fault")
    print("Press Ctrl+C to stop.\n")

    start_chaos(args.interval, args.duration)

    def _stop(sig, frame):
        print("\nStopping chaos...")
        stop_chaos()
        sys.exit(0)

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    while True:
        time.sleep(1)


if __name__ == "__main__":
    main()
