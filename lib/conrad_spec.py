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
    # Nur Spalten mit Anforderungsstufen sind Produktgruppen (neue Vorlagen haben z.B. eine
    # Spalte "Variantenachse" ohne Stufen – das ist keine Gruppe)
    cats = []
    for j, c in enumerate(hdr[4:], 4):
        if c and any(len(r) > j and r[j] in _LEVELS for r in rows[1:]):
            cats.append(c)
    cat_idx = [j for j, c in enumerate(hdr) if j >= 4 and c in cats]
    cat_cols = [hdr[j] for j in cat_idx]
    attributes, categories = {}, {c: {"required": [], "recommended": [], "optional": []} for c in cats}
    for r in rows[1:]:
        code = (r[0] or "").strip() if r and r[0] else ""
        if not code:
            continue
        attributes[code] = {"label": (r[1] or "").strip(), "description": (r[2] or "").strip(),
                            "example": "" if r[3] is None else str(r[3]).strip()}
        for cat, lvl in zip(cat_cols, [r[j] if len(r) > j else None for j in cat_idx]):
            if lvl == "REQUIRED":
                categories[cat]["required"].append(code)
            elif lvl == "RECOMMENDED":
                categories[cat]["recommended"].append(code)
            elif lvl == "OPTIONAL":
                categories[cat]["optional"].append(code)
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


# ── Mehrere Vorlagen zusammenführen / Abdeckung prüfen ───────────────────────

def merge_specs(base: dict, add: dict) -> dict:
    """
    Führt zwei Spezifikationen zusammen (z.B. mehrere Vorlagen-Downloads mit je
    anderen Produktgruppen). Produktgruppen und Wertelisten werden vereinigt,
    bei gleicher Gruppe gewinnt die neuere Vorlage (add).
    """
    out = {"template": ", ".join(x for x in (base.get("template"), add.get("template")) if x),
           "created": datetime.now().isoformat(timespec="seconds"),
           "attributes": dict(base.get("attributes", {})), "categories": dict(base.get("categories", {})),
           "lists": {k: list(v) for k, v in base.get("lists", {}).items()}}
    for code, a in add.get("attributes", {}).items():
        out["attributes"][code] = {**out["attributes"].get(code, {}), **a}
    out["categories"].update(add.get("categories", {}))
    for code, vals in add.get("lists", {}).items():
        seen = set(out["lists"].get(code, []))
        out["lists"].setdefault(code, []).extend(v for v in vals if v not in seen)
    for code, a in out["attributes"].items():
        a["n_values"] = len(out["lists"].get(code, []))
    return out


def mapping_categories(base_dir: str) -> dict:
    """{mirakl_conrad_category: Anzahl Zeilen} aus channel_category_mapping.csv und eclass_channel_mapping.csv."""
    import csv
    out: dict = {}
    for name in ("channel_category_mapping.csv", "eclass_channel_mapping.csv",
                 os.path.join("channels", "channel_category_mapping.csv"),
                 os.path.join("channels", "eclass_channel_mapping.csv")):
        path = os.path.join(base_dir, name)
        if not os.path.exists(path):
            continue
        for enc in ("utf-8-sig", "cp1252"):
            try:
                with open(path, "r", encoding=enc, newline="") as f:
                    lines = [l for l in f if l.strip() and not l.lstrip().startswith("#")]
                for row in csv.DictReader(lines, delimiter=";"):
                    c = (row.get("mirakl_conrad_category") or "").strip()
                    if c:
                        out[c] = out.get(c, 0) + 1
                break
            except UnicodeDecodeError:
                continue
    return out


def missing_categories(spec: dict, wanted: dict) -> dict:
    """Produktgruppen aus dem Mapping, die in der Spezifikation fehlen (→ weitere Vorlage laden)."""
    have = set(spec.get("categories", {}))
    lower = {c.lower() for c in have}
    return {c: n for c, n in wanted.items() if c not in have and c.lower() not in lower}


def diff_specs(old: dict, new: dict) -> dict:
    """
    Unterschiede zweier Spezifikationen (z.B. alte Vorlage vs. frisch geladene Vorlage):
      new_categories / removed_categories   Produktgruppen
      newly_required   {code: [gruppen]}    in der neuen Vorlage Pflicht, in der alten nicht
      no_longer_required                    umgekehrt
      new_attributes                        Codes, die es vorher nicht gab
      lists_changed    {code: (alt, neu)}   Werteliste hat eine andere Größe
    """
    oc, nc = old.get("categories", {}), new.get("categories", {})
    out = {"new_categories": sorted(set(nc) - set(oc)), "removed_categories": sorted(set(oc) - set(nc)),
           "newly_required": {}, "no_longer_required": {},
           "new_attributes": sorted(set(new.get("attributes", {})) - set(old.get("attributes", {}))),
           "lists_changed": {}}
    for cat in set(oc) & set(nc):
        o, n = set(oc[cat].get("required", [])), set(nc[cat].get("required", []))
        for code in n - o:
            out["newly_required"].setdefault(code, []).append(cat)
        for code in o - n:
            out["no_longer_required"].setdefault(code, []).append(cat)
    ol, nl = old.get("lists", {}), new.get("lists", {})
    for code in set(ol) & set(nl):
        if len(ol[code]) != len(nl[code]):
            out["lists_changed"][code] = (len(ol[code]), len(nl[code]))
    return out
