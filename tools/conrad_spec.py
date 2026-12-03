#!/usr/bin/env python3
# tools/conrad_spec.py – Conrad-Spezifikation aus der Importvorlage auslesen
#
# Aufruf im Stammverzeichnis:
#   py tools\conrad_spec.py "C:\...\neues Portal CONRAD products-and-offers-….xlsx"
#   py tools\conrad_spec.py VORLAGE.xlsx --check-db     # zusätzlich: Marken der Artikel-DB gegen Conrads Markenliste
#   py tools\conrad_spec.py V1.xlsx V2.xlsx V3.xlsx     # mehrere Vorlagen (je max. ~100 Produktgruppen) zusammenführen
#   py tools\conrad_spec.py NEUE.xlsx --add             # zu vorhandener channels/conrad_spec.json hinzufügen
#   (immer: Abgleich mit dem Mapping – welche Produktgruppen aus channel_category_mapping.csv fehlen noch)
#
# Schreibt:
#   channels/conrad_spec.json            Spezifikation (Pflichtfelder, Wertelisten) für den späteren Export
#   logs/conrad_pflichtfelder_<ts>.csv   Pflicht/empfohlene Felder je Produktgruppe
#   logs/conrad_attribute_<ts>.csv       Attributkatalog mit Beschreibung, Beispiel, Listengröße
#   logs/conrad_marken_<ts>.csv          (--check-db) Marken der DB: in Conrads Liste / nicht

import argparse
import csv
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("template", nargs="*", help="Vorlagen (.xlsx); entfällt mit --api")
    ap.add_argument("--api", action="store_true", help="Spezifikation direkt aus der Mirakl-API von Conrad holen")
    ap.add_argument("--per-hierarchy", action="store_true", help="(--api) Attribute je Kategorie einzeln abfragen")
    ap.add_argument("--limit", type=int, default=0, help="(--api --per-hierarchy) nur die ersten N Kategorien")
    ap.add_argument("--check-db", action="store_true")
    ap.add_argument("--add", action="store_true", help="zur vorhandenen Spezifikation hinzufügen statt ersetzen")
    args = ap.parse_args()

    import config as _cfg
    try:
        from lib.config_editor import apply_overrides
        apply_overrides()
    except Exception:
        pass
    from lib import conrad_spec as cs

    out = os.path.join(_cfg.BASE_DIR, "channels", "conrad_spec.json")
    previous = cs.load_spec(out) if os.path.exists(out) else None
    spec = previous if args.add and previous else None
    if args.api:
        from lib.mirakl_api import MiraklClient
        from lib.conrad_spec_api import build_spec
        client = MiraklClient(_cfg.CONNECTIONS.get("conrad_mirakl", {}), timeout=600)
        new = build_spec(client, progress_cb=lambda m, **k: print("  " + m),
                         per_hierarchy=args.per_hierarchy, limit=args.limit)
        spec = new if spec is None else cs.merge_specs(spec, new)
    elif not args.template:
        sys.exit("Bitte Vorlagen angeben oder --api verwenden.")
    for path in args.template:
        print(f"\n{os.path.basename(path)}:")
        new = cs.read_template(path, progress_cb=lambda m, **k: print("  " + m))
        spec = new if spec is None else cs.merge_specs(spec, new)
    if previous and not args.add:
        d = cs.diff_specs(previous, spec)
        print(f"\nVergleich mit der bisherigen Spezifikation ({previous.get('template', '?')}):")
        print(f"  Produktgruppen neu: {len(d['new_categories'])}, entfallen: {len(d['removed_categories'])}")
        print(f"  neue Attribute: {len(d['new_attributes'])}, Wertelisten mit anderer Größe: {len(d['lists_changed'])}")
        if d["newly_required"]:
            print("  NEUE PFLICHTFELDER:")
            for code, cats in sorted(d["newly_required"].items(), key=lambda kv: -len(kv[1])):
                lbl = spec["attributes"].get(code, {}).get("label", code)
                print(f"    {lbl} ({code}) – in {len(cats)} Produktgruppen")
        if d["no_longer_required"]:
            print(f"  nicht mehr Pflicht: {', '.join(spec['attributes'].get(c, {}).get('label', c) for c in d['no_longer_required'])}")
        if not (d["newly_required"] or d["no_longer_required"] or d["new_attributes"]):
            print("  Pflichtfelder und Attribute unverändert.")
    cs.save_spec(spec, out)
    print(f"\nSpezifikation: {len(spec['categories'])} Produktgruppen, {len(spec['attributes'])} Attribute")
    wanted = cs.mapping_categories(_cfg.BASE_DIR)
    if wanted:
        miss = cs.missing_categories(spec, wanted)
        print(f"Mapping: {len(wanted)} Conrad-Produktgruppen verwendet, {len(miss)} davon fehlen in der Spezifikation"
              + (" – bitte im Seller-Portal eine weitere Vorlage mit diesen Gruppen laden und mit --add einlesen:" if miss else "."))
        for c, n in sorted(miss.items(), key=lambda kv: -kv[1]):
            print(f"  {n:>5} Zeilen  {c}")
    else:
        print("Mapping: keine mirakl_conrad_category in channel_category_mapping.csv gefunden.")
    rep = cs.write_report(spec, _cfg.DIRS.get("logs", os.path.join(_cfg.BASE_DIR, "logs")))
    common = cs.common_required(spec)
    print(f"\nPflichtfelder in ALLEN {len(spec['categories'])} Produktgruppen ({len(common)}):")
    for c in common:
        a = spec["attributes"][c]
        print(f"  {c:<40} {a['label']}" + (f"   [Liste: {a['n_values']} Werte]" if a.get("n_values") else ""))
    print(f"\nGeschrieben: {out}\n  {rep['pflichtfelder']}\n  {rep['attribute']}")

    if args.check_db:
        from lib.article_db import open_db
        brands = set(spec["lists"].get("ATT.GLOBAL.Brandname", []))
        low = {b.lower() for b in brands}
        con = open_db(_cfg.DB_PATH)
        rows = con.execute("""
            SELECT s.supplier_name, a.manufacturer_name AS brand, COUNT(*) AS n
            FROM articles a JOIN suppliers s ON s.id = a.supplier_id
            WHERE a.active = 1 GROUP BY s.supplier_name, a.manufacturer_name""").fetchall()
        con.close()
        path = os.path.join(_cfg.DIRS.get("logs", "."), f"conrad_marken_{datetime.now():%Y%m%d_%H%M%S}.csv")
        tot = ok = 0
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["lieferant", "marke", "artikel", "status", "conrad_schreibweise"])
            for r in sorted(rows, key=lambda r: -r["n"]):
                b = (r["brand"] or "").strip()
                if b in brands:
                    st, hint = "ok", ""
                elif b.lower() in low:
                    st, hint = "Schreibweise", next(x for x in brands if x.lower() == b.lower())
                else:
                    st, hint = "nicht in Liste", ""
                tot += r["n"]
                ok += r["n"] if st == "ok" else 0
                w.writerow([r["supplier_name"], b, r["n"], st, hint])
        print(f"\nMarken-Abgleich: {ok} von {tot} aktiven Artikeln haben eine Marke aus Conrads Liste → {path}")


if __name__ == "__main__":
    main()
