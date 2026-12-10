#!/usr/bin/env python3
# tools/otto_api_probe.py – OTTO Market API sondieren (nur lesend, GET): Token, Marken, Kategorien, ein paar Aufträge.
# Legt Rohantworten in logs/otto_api_probe_<ts>/ ab und schreibt 00_zusammenfassung.txt.
# Aufruf:  py tools\otto_api_probe.py
import json
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import config as _cfg  # noqa: E402
from lib.otto_api import OttoClient, OttoError  # noqa: E402


def main():
    out = os.path.join(_cfg.DIRS.get("logs", ROOT), f"otto_api_probe_{datetime.now():%Y%m%d_%H%M%S}")
    os.makedirs(out, exist_ok=True)
    lines = []

    def log(m):
        print(m)
        lines.append(m)

    try:
        c = OttoClient(_cfg.CONNECTIONS.get("otto_api", {}), timeout=60, retries=1)
    except OttoError as e:
        log(f"FEHLER: {e}")
        return 1
    for name, path, params in (("brands", "/v5/products/brands", {"limit": 50}),
                               ("categories", "/v5/products/categories", {"limit": 20}),
                               ("orders", "/v4/orders", {"limit": 5, "fulfillmentStatus": "PROCESSABLE"}),
                               ("orders_sent", "/v4/orders", {"limit": 5, "fulfillmentStatus": "SENT"})):
        try:
            data = c.get_json(path, params)
            with open(os.path.join(out, f"{name}.json"), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            n = {k: len(v) for k, v in data.items() if isinstance(v, list)} if isinstance(data, dict) else len(data)
            log(f"OK   {path} {params} -> {n}")
        except OttoError as e:
            log(f"FEHL {path}: {e}")
    with open(os.path.join(out, "00_zusammenfassung.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    log(f"Ablage: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
