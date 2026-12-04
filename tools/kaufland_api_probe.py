#!/usr/bin/env python3
# tools/kaufland_api_probe.py – Kaufland Seller API sondieren (nur lesend, GET)
#
# Prüft Zugang/Signatur und legt die ROHANTWORTEN von Kategorien, Attributen, Angeboten ("units"), Aufträgen
# und (optional) Produkten per EAN in logs/kaufland_api_probe_<ts>/ ab; dazu 00_zusammenfassung.txt
# (klein, zum Hochladen). Es wird NICHTS geschrieben oder geändert.
#
# Zugang: Konfiguration → Verbindungen → KAUFLAND_API (Client-Key, Secret-Key) – im Kaufland-Seller-Portal unter
# Shop-Einstellungen → API.
# Aufruf:   py tools\kaufland_api_probe.py [EAN1 EAN2 …]

import collections
import json
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _rows(data):
    if isinstance(data, dict):
        d = data.get("data")
        if isinstance(d, list):
            return d
        if isinstance(d, dict):
            return [d]
        for v in data.values():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                return v
    return data if isinstance(data, list) else []


def main():
    import config as _cfg
    try:
        from lib.config_editor import apply_overrides
        apply_overrides()
    except Exception:
        pass
    from lib.kaufland_api import KauflandClient, KauflandError
    try:
        c = KauflandClient(_cfg.CONNECTIONS.get("kaufland_api", {}))
    except KauflandError as e:
        sys.exit(str(e))
    out = os.path.join(_cfg.DIRS.get("logs", ROOT), f"kaufland_api_probe_{datetime.now():%Y%m%d_%H%M%S}")
    os.makedirs(out, exist_ok=True)
    print(f"Kaufland: {c.base}   Client-Key: {c.client_key[:4]}…   Ausgabe: {out}\n")
    lines = []

    def call(name, path, params=None):
        try:
            status, headers, body = c.get_raw(path, params)
        except Exception as e:
            print(f"✗ {name:<28} {path}  → {e}")
            lines.append(f"{name}: FEHLER {e}")
            return None
        text = body.decode("utf-8", "replace")
        with open(os.path.join(out, f"{name}.txt"), "w", encoding="utf-8") as f:
            f.write(f"GET {path} {params or ''}\nHTTP {status}\n\n{text}")
        data = None
        try:
            data = json.loads(text)
        except ValueError:
            pass
        rows = _rows(data)
        pag = data.get("pagination") if isinstance(data, dict) else None
        info = f"Schlüssel: {', '.join(list(data)[:6])}" if isinstance(data, dict) else ""
        info += f" | {len(rows)} Einträge" + (f" | Seitung {pag}" if pag else "")
        if status >= 400:
            info = text[:160].replace("\n", " ")
        print(f"{'✓' if status < 400 else '✗'} {name:<28} HTTP {status}  {info}")
        lines.append(f"{name}: HTTP {status}; {info}")
        if rows and isinstance(rows[0], dict):
            lines.append("     Felder: " + ", ".join(sorted(rows[0])[:40]))
        return data

    cats = call("01_categories", "/categories", {"limit": 5})
    found = call("02_categories_suche", "/categories", {"q": "Tinte", "limit": 10})
    rows = _rows(found) or _rows(cats)
    cid = None
    if rows and isinstance(rows[0], dict):
        cid = rows[0].get("id_category") or rows[0].get("id")
        lines.append(f"     Beispiel-Kategorie: {({k: v for k, v in rows[0].items() if not isinstance(v, (list, dict))})}")
    if cid:
        call("03_category_detail", f"/categories/{cid}")
        for i, emb in enumerate((["required_attributes", "optional_attributes"],
                                 ["required_attributes", "optional_attributes", "conditional_attributes"]), 4):
            d = call(f"0{i}_category_attribute", f"/categories/{cid}", {"embedded": emb})
            if isinstance(d, dict):
                obj = d.get("data") if isinstance(d.get("data"), dict) else d
                lines.append("     embedded=" + "+".join(emb) + " → " + ", ".join(
                    f"{k}({len(v)})" for k, v in obj.items() if isinstance(v, list))[:300])
                ra = obj.get("required_attributes") or []
                lines.append("     Pflichtattribute: " + ", ".join(str(x.get("name")) for x in ra if isinstance(x, dict)))
    call("06_info_storefront", "/info/storefront")
    call("07_attributes", "/attributes", {"limit": 20})
    call("07b_shared_set_farbe", "/attributes/351/shared-set", {"locale": "de-DE", "q": "Braun", "limit": 10})
    call("08_units_angebote", "/units", {"limit": 5})
    orders = call("09_orders", "/orders", {"limit": 20})
    ol = _rows(orders)
    if ol and isinstance(ol[0], dict):
        lines.append("     Auftragsstatus (erste Seite): " + str(dict(collections.Counter(
            str(o.get("status") or o.get("state")) for o in ol))))
    for i, ean in enumerate([a for a in sys.argv[1:] if a.isdigit()][:3], 1):
        call(f"1{i}_product_data_status", f"/product-data/status/{ean}")
        call(f"1{i}_product_by_ean", f"/products/ean/{ean}", {"embedded": ["category", "units"]})

    summary = "\n".join(lines)
    with open(os.path.join(out, "00_zusammenfassung.txt"), "w", encoding="utf-8") as f:
        f.write(summary + "\n")
    print(f"\nRohantworten und Zusammenfassung in {out}\nBitte 00_zusammenfassung.txt hochladen "
          f"(bei Bedarf auch 03/04/05/06).")


if __name__ == "__main__":
    main()
