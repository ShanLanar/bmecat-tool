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
                    + text)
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

    a_h1 = a_h2 = None
    call("01_version", "/api/version")
    h = call("02_hierarchies", "/api/hierarchies")
    a_all = call("03_attributes_alle", "/api/products/attributes")
    leaf = None
    hl = find_list(h, "hierarchies") if h is not None else []
    parents = {x.get("parent_code") or x.get("parent") for x in hl if isinstance(x, dict)}
    for x in hl:
        if isinstance(x, dict) and x.get("code") not in parents:
            leaf = x.get("code")
            break
    if leaf:
        a_h1 = call("04_attributes_hierarchy", "/api/products/attributes", {"hierarchy": leaf})
        a_h2 = call("05_attributes_hierarchy_code", "/api/products/attributes", {"hierarchy_code": leaf})
    v = call("06_values_lists", "/api/values_lists")
    offers = call("07_offers", "/api/offers", {"max": 100})            # nur lesen: aktuell eingestellte Angebote
    orders = call("08_orders", "/api/orders", {"max": 20})             # nur lesen: Aufträge (Leserecht nötig)
    eans = [a for a in sys.argv[1:] if a.isdigit()]
    prods = call("09_products_by_ean", "/api/products",                # nur lesen: Conrad-Katalog per EAN (P31)
                 {"product_references": ",".join(f"EAN|{e}" for e in eans)}) if eans else None
    variants = []
    if eans:                                                           # Schreibweisen/Wege, falls EAN|… nichts findet
        e0 = eans[0]
        status_enc, _h, body_enc = c.get_raw("/api/products", {"product_references": "EAN%7C" + e0})   # absichtlich kodiert (Vergleich)
        try:
            n_enc = len(find_list(json.loads(body_enc.decode("utf-8", "replace")), "products"))
        except ValueError:
            n_enc = -1
        variants.append(f"09a_kodiert(EAN%7C…): HTTP {status_enc}, {n_enc} Produkt(e)")
        for name, path, params in (
                ("09b_ean14", "/api/products", {"product_references": "EAN|" + e0.zfill(14)}),
                ("09c_gtin", "/api/products", {"product_references": "GTIN|" + e0}),
                ("09d_mpn_leer", "/api/products", {"product_references": "EAN|" + e0, "with_variants": "true"}),
                ("09e_offers_pro_produkt", "/api/products/offers", {"product_references": "EAN|" + e0}),
                ("09f_offers_product_ids", "/api/products/offers", {"product_ids": "EAN|" + e0})):
            d = call(name, path, params)
            n = len(find_list(d, "products")) if isinstance(d, dict) else 0
            variants.append(f"{name}: {n} Produkt(e)")
    # ── Auswertung der Antworten (klein, zum Hochladen) ──────────────────────
    import collections
    from lib.conrad_spec_api import parse_hierarchies, parse_attributes, parse_value_lists
    lines = []
    ph = parse_hierarchies(h) if h is not None else []
    ch = collections.Counter(x["parent"] for x in ph)
    leaves = [x for x in ph if not ch.get(x["code"])]
    lines.append(f"H11: {len(ph)} Kategorien, {len(leaves)} Blätter, Beispiel: {ph[:3]}")
    lines.append(f"     Ebenen: {dict(collections.Counter(str(x['level']) for x in ph))}")
    for name, d in (("alle", a_all), ("hierarchy", a_h1), ("hierarchy_code", a_h2)):
        if d is None:
            continue
        at = parse_attributes(d)
        lines.append(f"PM11 {name}: {len(at)} Attribute, Stufen {dict(collections.Counter(x['level'] for x in at))}, "
                     f"verschiedene hierarchy_code: {len(set(x['hierarchy'] for x in at))} "
                     f"(Beispiele {sorted(set(x['hierarchy'] for x in at))[:8]}), "
                     f"eindeutige Codes {len(set(x['code'] for x in at))}")
        lines.append("     Pflicht: " + ", ".join(sorted({x['code'] for x in at if x['level'] == 'REQUIRED'})[:30]))
    if a_all is not None and a_h1 is not None:
        sa = {(x["code"], x["level"], x["hierarchy"]) for x in parse_attributes(a_all)}
        sb = {(x["code"], x["level"], x["hierarchy"]) for x in parse_attributes(a_h1)}
        lines.append(f"PM11 Filter wirkt: {'JA' if sa != sb else 'NEIN (identisch mit ungefiltert)'}; "
                     f"nur ungefiltert: {len(sa - sb)}, nur gefiltert: {len(sb - sa)}")
    vl = parse_value_lists(v) if v is not None else {}
    lines.append(f"VL11: {len(vl)} Listen, größte: {sorted(((len(x), k) for k, x in vl.items()), reverse=True)[:5]}")
    if isinstance(offers, dict):
        ol = find_list(offers, "offers")
        lines.append(f"OF21 (aktuelle Angebote): insgesamt {offers.get('total_count', len(ol))}, erste Seite {len(ol)}")
        cc = collections.Counter((o.get("category_code"), o.get("category_label")) for o in ol if isinstance(o, dict))
        lines.append(f"     Kategorien der Angebote (erste Seite): {cc.most_common(8)}")
        if ol and isinstance(ol[0], dict):
            lines.append("     Felder eines Angebots: " + ", ".join(sorted(ol[0])[:40]))
    if isinstance(orders, dict):
        olst = find_list(orders, "orders")
        lines.append(f"OR11 (Aufträge): insgesamt {orders.get('total_count', len(olst))}, Status der ersten Seite: "
                     f"{dict(collections.Counter(o.get('order_state') for o in olst if isinstance(o, dict)))}")
        if olst and isinstance(olst[0], dict):
            lines.append("     Felder eines Auftrags: " + ", ".join(sorted(olst[0])[:40]))
    if isinstance(prods, dict):
        pl = find_list(prods, "products")
        lines.append(f"P31 (Produkte per EAN, {len(eans)} gefragt): {len(pl)} gefunden")
        if pl and isinstance(pl[0], dict):
            lines.append("     Felder eines Produkts: " + ", ".join(sorted(pl[0])[:40]))
            lines.append("     Beispiel Kategorie-Felder: " + str({k: pl[0][k] for k in pl[0] if "categor" in k.lower()}))
    if variants:
        lines.append("Varianten der Produktabfrage: " + "; ".join(variants))
    summary = "\n".join(lines)
    print("\n" + summary)
    with open(os.path.join(out, "00_zusammenfassung.txt"), "w", encoding="utf-8") as f:
        f.write(summary + "\n")
    print(f"\nRohantworten liegen in {out}\nBitte nur 00_zusammenfassung.txt (und 02_hierarchies.txt) hochladen.")


if __name__ == "__main__":
    main()
