#!/usr/bin/env python3
# tools/conrad_api_probe.py – Mirakl-API von Conrad sondieren (nur lesend)
#
# Ruft Version, Kategorien (H11), Attribute (PM11, mit und ohne Kategoriefilter) und Wertelisten
# (VL11) ab und legt die ROHANTWORTEN in logs/conrad_api_probe_<ts>/ ab. Damit lässt sich
# prüfen, ob Zugang und API-Key stimmen und wie die Antworten genau aufgebaut sind.
#
# Zugang: Konfiguration → Verbindungen → CONRAD_MIRAKL (Mirakl-URL, API-Key).
# Aufruf im Stammverzeichnis:   py tools\conrad_api_probe.py
# Es wird NICHTS geschrieben oder geändert – nur GET-Abfragen.

import json
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def main():
    import config as _cfg
    from lib.config_editor import apply_overrides
    apply_overrides()
    from lib.mirakl_api import MiraklClient, MiraklError, find_list
    cfg = _cfg.CONNECTIONS.get("conrad_mirakl", {})
    try:
        c = MiraklClient(cfg)
    except MiraklError as e:
        sys.exit(str(e))
    out = os.path.join(_cfg.DIRS.get("logs", ROOT), f"conrad_api_probe_{datetime.now():%Y%m%d_%H%M%S}")
    os.makedirs(out, exist_ok=True)
    print(f"Mirakl: {c.base}   Schlüssel: {c.key[:4]}…{c.key[-3:]}   Ausgabe: {out}\n")

    def call(name, path, params=None):
        try:
            status, headers, body = c.get_raw(path, params)
        except Exception as e:
            print(f"✗ {name:<28} {path}  → {e}")
            return None
        text = body.decode("utf-8", "replace")
        with open(os.path.join(out, f"{name}.txt"), "w", encoding="utf-8") as f:
            f.write(f"GET {path} {params or ''}\nHTTP {status}\n"
                    + "".join(f"{k}: {v}\n" for k, v in headers.items() if k.lower() in
                              ("content-type", "x-ratelimit-remaining", "retry-after", "date")) + "\n"
                    + text[:400000])
        data = None
        try:
            data = json.loads(text)
        except ValueError:
            pass
        info = ""
        if isinstance(data, dict):
            info = "Schlüssel: " + ", ".join(list(data)[:8])
            for lst in data.values():
                if isinstance(lst, list):
                    info += f" | {len(lst)} Einträge"
                    break
        elif isinstance(data, list):
            info = f"{len(data)} Einträge"
        print(f"{'✓' if status < 400 else '✗'} {name:<28} HTTP {status}  {info or text[:100]!r}")
        return data

    call("01_version", "/api/version")
    h = call("02_hierarchies", "/api/hierarchies")
    call("03_attributes_alle", "/api/products/attributes")
    leaf = None
    hl = find_list(h, "hierarchies") if h is not None else []
    parents = {x.get("parent_code") or x.get("parent") for x in hl if isinstance(x, dict)}
    for x in hl:
        if isinstance(x, dict) and x.get("code") not in parents:
            leaf = x.get("code")
            break
    if leaf:
        call("04_attributes_hierarchy", "/api/products/attributes", {"hierarchy": leaf})
        call("05_attributes_hierarchy_code", "/api/products/attributes", {"hierarchy_code": leaf})
    call("06_values_lists", "/api/values_lists")
    print(f"\nRohantworten liegen in {out}\nBitte den Ordner (ZIP) hochladen – dann passe ich die Auswertung an.")


if __name__ == "__main__":
    main()
