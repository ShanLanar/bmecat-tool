# lib/conrad_spec.py – Conrad-Spezifikation (Mirakl) aus der Importvorlage lesen
#
# Die Conrad-Vorlage "products-and-offers-…xlsx" enthält neben dem Reiter Data
# die Beschreibung der Marktplatz-Vorgaben:
#   Reiter "Columns"        je Attribut: Code, Etikett, Beschreibung, Beispielwert
#                           und je Produktgruppe REQUIRED / RECOMMENDED / OPTIONAL
#   Reiter "ReferenceData"  Wertelisten: je Spalte ein Attributcode, darunter die
#                           erlaubten Werte (z.B. 20.839 Marken, Einheiten, Steuerklassen)
#
# Dieses Modul liest beides in eine Spezifikation (conrad_spec.json), mit der
#   · Pflichtfelder je Produktgruppe bekannt sind,
#   · Werte gegen die erlaubten Listen geprüft werden können (Marke, Einheiten …),
#   · die Vorlagen-Beschränkung auf ~100 Produktgruppen keine Rolle mehr spielt,
#     sobald dieselbe Spezifikation später per Mirakl-API (H11/PM11/VL11) geholt wird.
#
# Spezifikation = {"template", "created", "attributes": {code: {...}},
#                  "categories": {gruppe: {"required": [...], "recommended": [...]}},
#                  "lists": {code: [werte]}}

import json
import os
import re
from datetime import datetime

_LEVELS = ("REQUIRED", "RECOMMENDED", "OPTIONAL")


def read_template(xlsx_path: str, progress_cb=None) -> dict:
    import openpyxl
    p = progress_cb or (lambda m, **kw: None)
    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    for name in ("Columns", "ReferenceData"):
        if name not in wb.sheetnames:
            raise ValueError(f"Reiter '{name}' fehlt in {os.path.basename(xlsx_path)} – "
                             f"keine Conrad-Vorlage? Gefunden: {wb.sheetnames}")

    # ── Columns: Attribute + Anforderungsmatrix ──────────────────────────────
    rows = list(wb["Columns"].iter_rows(values_only=True))
    hdr = rows[0]
    cats = [c for c in hdr[4:] if c]
    attributes, categories = {}, {c: {"required": [], "recommended": []} for c in cats}
    for r in rows[1:]:
        code = (r[0] or "").strip() if r and r[0] else ""
        if not code:
            continue
        attributes[code] = {"label": (r[1] or "").strip(), "description": (r[2] or "").strip(),
                            "example": "" if r[3] is None else str(r[3]).strip()}
        for cat, lvl in zip(cats, r[4:]):
            if lvl == "REQUIRED":
                categories[cat]["required"].append(code)
            elif lvl == "RECOMMENDED":
                categories[cat]["recommended"].append(code)
    p(f"Columns: {len(attributes)} Attribute, {len(categories)} Produktgruppen")

    # ── ReferenceData: Wertelisten je Attributcode ───────────────────────────
    lists: dict = {}
    codes = None
    for i, r in enumerate(wb["ReferenceData"].iter_rows(values_only=True)):
        if i == 0:
            codes = [(c or "").strip() if c else "" for c in r]
            lists = {c: [] for c in codes if c}
            continue
        for c, v in zip(codes, r):
            if c and v not in (None, ""):
                lists[c].append(str(v).strip())
    lists = {c: v for c, v in lists.items() if v}
    p(f"ReferenceData: {len(lists)} Wertelisten, größte {max((len(v) for v in lists.values()), default=0)} Werte")
    for code, a in attributes.items():
        a["n_values"] = len(lists.get(code, []))
    return {"template": os.path.basename(xlsx_path), "created": datetime.now().isoformat(timespec="seconds"),
            "attributes": attributes, "categories": categories, "lists": lists}


def save_spec(spec: dict, path: str):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False)
    os.replace(tmp, path)


def load_spec(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# ── Auswertung ───────────────────────────────────────────────────────────────

def required_for(spec: dict, category: str) -> list:
    return spec["categories"].get(category, {}).get("required", [])


def common_required(spec: dict) -> list:
    """Pflichtfelder, die in ALLEN Produktgruppen verlangt werden."""
    cats = list(spec["categories"].values())
    if not cats:
        return []
    common = set(cats[0]["required"])
    for c in cats[1:]:
        common &= set(c["required"])
    order = list(spec["attributes"])
    return sorted(common, key=order.index)


def check_value(spec: dict, code: str, value) -> str:
    """'' wenn ok, sonst Fehlertext. Prüft nur Attribute mit Werteliste."""
    lst = spec["lists"].get(code)
    if not lst or value in (None, ""):
        return ""
    v = str(value).strip()
    if v in lst:
        return ""
    low = {x.lower(): x for x in lst}
    if v.lower() in low:
        return f"Schreibweise: '{v}' → erlaubt ist '{low[v.lower()]}'"
    return f"'{v}' steht nicht in der Werteliste ({len(lst)} Werte)"


def write_report(spec: dict, out_dir: str) -> dict:
    """Schreibt zwei CSVs: Pflichtfelder je Gruppe und Attributkatalog."""
    import csv
    os.makedirs(out_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    attrs = spec["attributes"]
    p1 = os.path.join(out_dir, f"conrad_pflichtfelder_{ts}.csv")
    with open(p1, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["produktgruppe", "stufe", "code", "etikett", "werteliste", "beispiel"])
        for cat, d in spec["categories"].items():
            for lvl, key in (("PFLICHT", "required"), ("EMPFOHLEN", "recommended")):
                for code in d[key]:
                    a = attrs.get(code, {})
                    w.writerow([cat, lvl, code, a.get("label", ""),
                                a.get("n_values") or "", a.get("example", "")])
    p2 = os.path.join(out_dir, f"conrad_attribute_{ts}.csv")
    with open(p2, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["code", "etikett", "werte_in_liste", "pflicht_in_gruppen", "empfohlen_in_gruppen",
                    "beispiel", "beschreibung"])
        n_req, n_rec = {}, {}
        for d in spec["categories"].values():
            for c in d["required"]:
                n_req[c] = n_req.get(c, 0) + 1
            for c in d["recommended"]:
                n_rec[c] = n_rec.get(c, 0) + 1
        for code, a in attrs.items():
            w.writerow([code, a["label"], a.get("n_values") or "", n_req.get(code, ""), n_rec.get(code, ""),
                        a["example"], re.sub(r"\s+", " ", a["description"])])
    return {"pflichtfelder": p1, "attribute": p2}
