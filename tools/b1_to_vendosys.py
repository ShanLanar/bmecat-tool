#!/usr/bin/env python3
# tools/b1_to_vendosys.py – Artikelstamm aus SAP Business One (OITM-Export, Tab-getrennt) → je Artikel eine
# VENDOSYS_CAT-XML-Datei im Format des Tool-Exports (lib/db_exporter.py, Dateiname {product_id}_{Zeitstempel}.xml).
#
# Aufruf:
#   py tools\b1_to_vendosys.py OITM.txt --prices Preise.xls --supplier-name "Name" [--prefix BRG] [--out Ordner]
#        [--tax 19] [--price-quantity 100] [--group B1] [--only B0353,S0492]
# Spalten werden nach Namen gelesen (ItemCode, ItemName, ItmsGrpCod, CodeBars, CardCode, SuppCatNum, UserText,
# SWeight1/SWght1Unit, PurPackUn/PurPackMsr, SalUnitMsr, validFor, frozenFor, Canceled, Deleted, …); "NULL" = leer.
# Preisdatei (.xls/.xlsx/.csv): Spalten "Artikelnr.", "VK" und "Preiseinheit" (je Artikel; fehlt sie: --price-quantity). Nur lesend – schreibt nur in den Ausgabeordner.
# Gewichtseinheiten (B1 OWGT-Code): 1 = mg, 2 = g, 3 = kg.

import argparse
import csv
import os
import re
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_USERTEXT_KEYS = ["Format oder SA", "Maße", "Schnittform", "Verschlußart", "Fenster (Y/N)", "Material", "Größe", "Stellung",
                  "Fensterh.Druck Y/N", "Innendruck", "Inndruck", "Papierqualität", "Papierfarbe", "Grammatur", "Außendruck",
                  "Druckart", "Druckfarbe"]
_WEIGHT_UNIT = {"1": "mg", "2": "g", "3": "kg"}


def _clean(v) -> str:
    v = "" if v is None else str(v).strip()
    return "" if v.upper() == "NULL" else v


def _num(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _fmt(n: float) -> str:
    return f"{n:.6f}".rstrip("0").rstrip(".") or "0"


def parse_usertext(text: str) -> list:
    """'Format oder SA    :DL Maße   :110*220 mm …' → [(Name, Wert)] (leere Werte entfallen)."""
    text = (text or "").lstrip(". ")
    keys = sorted(_USERTEXT_KEYS, key=len, reverse=True)
    pat = re.compile(r"(?:(?<=\s)|^)(" + "|".join(re.escape(k) for k in keys) + r")\s*:\s*")
    hits = list(pat.finditer(text))
    out = []
    for i, m in enumerate(hits):
        end = hits[i + 1].start() if i + 1 < len(hits) else len(text)
        val = re.sub(r"\s+", " ", text[m.end():end]).strip()
        name = "Innendruck" if m.group(1) == "Inndruck" else m.group(1)
        if val:
            out.append((name, val))
    return out


def read_table(path: str) -> list:
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        return [{k: _clean(v) for k, v in row.items()} for row in csv.DictReader(f, delimiter="\t")]


def read_prices(path: str) -> dict:
    """{Artikelnr: (VK, Preiseinheit oder None)} aus .xls/.xlsx/.csv (Kopfzeile mit 'Artikelnr.', 'VK' und optional
    'Preiseinheit' wird gesucht)."""
    rows = []
    low = path.lower()
    if low.endswith(".xls"):
        import xlrd
        sh = xlrd.open_workbook(path).sheet_by_index(0)
        rows = [[sh.cell_value(r, c) for c in range(sh.ncols)] for r in range(sh.nrows)]
    elif low.endswith((".xlsx", ".xlsm")):
        import openpyxl
        rows = [list(r) for r in openpyxl.load_workbook(path, data_only=True).worksheets[0].iter_rows(values_only=True)]
    else:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            first = f.readline()
            f.seek(0)
            rows = list(csv.reader(f, delimiter=";" if first.count(";") >= first.count(",") else ","))
    out, ia, iv, iu = {}, None, None, None
    for r in rows:
        cells = [str(c).strip() if c is not None else "" for c in r]
        if ia is None:
            low_c = [c.lower() for c in cells]
            if any(c.startswith("artikelnr") for c in low_c) and "vk" in low_c:
                ia = next(i for i, c in enumerate(low_c) if c.startswith("artikelnr"))
                iv = low_c.index("vk")
                iu = next((i for i, c in enumerate(low_c) if c.startswith("preiseinheit")), None)
            continue
        if len(cells) > max(ia, iv) and cells[ia] and _num(cells[iv]) is not None:
            unit = _num(cells[iu]) if iu is not None and len(cells) > iu else None
            out[cells[ia]] = (round(_num(cells[iv]), 2), int(unit) if unit else None)
    return out


def to_article(row: dict, a: argparse.Namespace, prices: dict) -> dict:
    code = row["ItemCode"]
    feats = [{"fname": n, "fvalue": v, "funit": "", "fusage": 1, "forder": i + 1, "fsearchable": 1, "fselectable": 0}
             for i, (n, v) in enumerate(parse_usertext(row.get("UserText", "")))]
    w = _num(row.get("SWeight1"))
    if w:
        unit = _WEIGHT_UNIT.get(row.get("SWght1Unit", ""), "g")
        feats.append({"fname": "Gewicht", "fvalue": _fmt(w), "funit": unit, "fusage": 1, "forder": len(feats) + 1,
                      "fsearchable": 1, "fselectable": 0})
    pack = _num(row.get("PurPackUn"))
    if pack:
        feats.append({"fname": "Verpackungseinheit", "fvalue": f"{int(pack) if pack == int(pack) else pack} Stück je Karton",
                      "funit": "", "fusage": 1, "forder": len(feats) + 1, "fsearchable": 0, "fselectable": 0})
    online = row.get("validFor", "Y") != "N" and row.get("frozenFor", "N") != "Y" and row.get("Canceled", "N") != "Y" \
        and row.get("Deleted", "N") != "Y"
    price, unit = prices.get(code, (None, None))
    art = {"product_id": a.prefix + code, "supplier_pid": code, "supplier_name": a.supplier_name, "supplier_code": a.supplier_code,
           "supplier_alt_aid": row.get("SuppCatNum", ""), "ean": re.sub(r"\D", "", row.get("CodeBars", "")),
           "product_type": "SINGLE", "category": "", "description_short": row.get("ItemName", ""), "description_long": "",
           "manufacturer_aid": row.get("SuppCatNum", ""), "manufacturer_name": a.brand, "delivery_time": "",
           "keywords": [], "features": feats, "mimes": [], "references": [], "udx": [],
           "reference_feature_system": "", "reference_feature_group_id": "",
           "order_unit": "PCE", "content_unit": "PCE", "content_unit_amount": "", "no_cu_per_ou": "1",
           "price_quantity": str(unit or a.price_quantity), "quantity_min": "1", "quantity_interval": "1", "deposit": "",
           "price_type": "nrp", "price_amount": price, "price_currency": "EUR", "tax": a.tax, "lower_bound": 1,
           "valid_start_date": "", "valid_end_date": "", "online": 1 if online else 0, "active": 1, "searchable": 1,
           "catalog_group_id": a.catalog or a.group,
           "catalog_sub_group_id": a.catalog or f"{a.group}{row.get('ItmsGrpCod', '')}"}
    return art


def main():
    ap = argparse.ArgumentParser(description="B1-Artikelstamm → VENDOSYS_CAT-XML je Artikel")
    ap.add_argument("oitm")
    ap.add_argument("--prices", default="")
    ap.add_argument("--supplier-name", required=True)
    ap.add_argument("--supplier-code", default="")
    ap.add_argument("--brand", default="", help="Marke/Hersteller (MANUFACTURER_NAME)")
    ap.add_argument("--prefix", default="", help="Kürzel vor der Artikelnummer (product_id = Kürzel + ItemCode)")
    ap.add_argument("--out", default=os.path.join(ROOT, "export_b1"))
    ap.add_argument("--tax", type=int, default=19)
    ap.add_argument("--price-quantity", type=int, default=1, help="Preis gilt je n Stück, wenn die Preisliste keine Spalte 'Preiseinheit' hat")
    ap.add_argument("--group", default="B1", help="Wurzel der Katalogstruktur; Untergruppe = Wurzel + ItmsGrpCod")
    ap.add_argument("--catalog", default="", help="feste Katalog-/Kategorie-ID für alle Artikel (Gruppe = Untergruppe)")
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    from lib import db_exporter as dbe
    rows = [r for r in read_table(a.oitm) if r.get("ItemCode")]
    only = {x.strip() for x in a.only.split(",") if x.strip()}
    if only:
        rows = [r for r in rows if r["ItemCode"] in only]
    prices = read_prices(a.prices) if a.prices else {}
    os.makedirs(a.out, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    done, noprice = 0, []
    for r in rows:
        art = to_article(r, a, prices)
        if art["price_amount"] is None:
            noprice.append(r["ItemCode"])
        xml = dbe._render_article(art, {}, None, None, {})
        path = os.path.join(a.out, f"{dbe._safe_filename(art['product_id'])}_{ts}.xml")
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(xml)
        done += 1
        print(f"{os.path.basename(path)}  Preis: {art['price_amount']} je {art['price_quantity']}  online: {art['online']}")
    extra = sorted(set(prices) - {r['ItemCode'] for r in rows})
    print(f"{done} Dateien in {a.out}")
    if noprice:
        print("OHNE PREIS (kein Preisblock):", ", ".join(noprice))
    if extra:
        print("Preise ohne Artikelstamm (übersprungen):", ", ".join(extra))


if __name__ == "__main__":
    main()
