# lib/portal_review.py – Prüfliste für den Vertrieb (Excel) zur Kategorie-Zuordnung Conrad
#
# Die Gruppen-Automatik ordnet Kategorien zu; bei unsicheren Treffern (PRÜFEN / KEIN TREFFER) entscheidet am
# Ende ein Mensch mit Sortimentskenntnis. Diese Datei macht daraus eine Excel-Liste, die der Vertrieb
# ohne Technik ausfüllen kann:
#   Zeile = eine Kategorie, sortiert nach Artikelzahl (große zuerst), mit Beispielartikeln,
#   Vorschlag + 3 Alternativen und einer Spalte "Entscheidung" (Auswahlliste).
# Der Rückweg liest die Entscheidungen und trägt sie in die Kategorien-Liste ein (Reiter Portale → Conrad).

import csv
import os
from datetime import datetime

from lib import portal_maps as pm

DECISIONS = ["Vorschlag übernehmen", "Alternative 1", "Alternative 2", "Alternative 3", "Nicht bei Conrad verkaufen"]
_STATUS_ORDER = {"KEIN TREFFER": 0, "PRÜFEN": 1}


def _read_report(base_dir: str) -> list:
    path = pm.latest_report(base_dir, "conrad_auto_mapping.csv")
    if not path:
        raise ValueError("Noch kein Prüfbericht – zuerst im Reiter Portale → Conrad 'Automatik testen' laufen lassen.")
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, delimiter=";"))


def export_review(base_dir: str, coverage: float = 0.8, max_rows: int = 1500) -> dict:
    """Schreibt channels/conrad_pruefliste_<zeit>.xlsx. coverage = Anteil der unsicheren Artikel, der abgedeckt werden soll."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    rows = [r for r in _read_report(base_dir) if r["status"] in _STATUS_ORDER]
    rows.sort(key=lambda r: -int(r["artikel"] or 0))
    total = sum(int(r["artikel"] or 0) for r in rows)
    picked, acc = [], 0
    for r in rows:
        if len(picked) >= max_rows or (total and acc >= coverage * total):
            break
        picked.append(r)
        acc += int(r["artikel"] or 0)
    # Dateiweit: schon manuell zugeordnete Kategorien nicht erneut vorlegen
    done = pm.category_map(base_dir, "conrad")
    picked = [r for r in picked if (r.get("code") or "").lower() not in done]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Kategorien prüfen"
    head = ["Entscheidung", "Eigene Conrad-Gruppe (nur wenn keine Auswahl passt)", "Artikel", "Unsere Kategorie",
            "Beispielartikel", "Vorschlag Conrad", "Alternative 1", "Alternative 2", "Alternative 3", "Status", "Code"]
    ws.append(head)
    for r in picked:
        ex = (r.get("beispielartikel") or "").replace(" | ", "\n")
        ws.append(["", "", int(r["artikel"] or 0), r["kategorie"], ex, r.get("conrad_gruppe") or "(kein Vorschlag)",
                   r.get("alternative_1", ""), r.get("alternative_2", ""), r.get("alternative_3", ""),
                   r["status"], r["code"]])
    hdr_fill = PatternFill("solid", fgColor="2F3B52")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = hdr_fill
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for col, w in zip("ABCDEFGHIJK", (24, 34, 9, 46, 46, 46, 40, 40, 40, 14, 14)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
        row[0].fill = PatternFill("solid", fgColor="FFF2CC")
        row[1].fill = PatternFill("solid", fgColor="FFF2CC")
    ws.freeze_panes = "D2"
    ws.auto_filter.ref = f"A1:K{max(ws.max_row, 2)}"
    dv = DataValidation(type="list", formula1='"' + ",".join(DECISIONS) + '"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"A2:A{max(ws.max_row, 2)}")

    info = wb.create_sheet("Anleitung")
    for line in [
        "Prüfliste Conrad – Zuordnung unserer Kategorien zu Conrad-Produktgruppen",
        "",
        "Pro Zeile eine Kategorie aus unserem Sortiment, mit Beispielartikeln. Die Liste ist nach Artikelzahl sortiert:",
        "die oberen Zeilen bringen am meisten.",
        "",
        "Spalte A 'Entscheidung' (gelb) per Auswahlliste:",
        "  Vorschlag übernehmen        = die Gruppe in Spalte 'Vorschlag Conrad' ist richtig",
        "  Alternative 1 / 2 / 3       = eine der Gruppen aus den Alternativ-Spalten ist richtig",
        "  Nicht bei Conrad verkaufen  = Artikel dieser Kategorie nicht zu Conrad schicken",
        "Passt keine: in Spalte B die richtige Conrad-Gruppe eintragen (genau wie sie bei Conrad heißt,",
        "z. B. 'Office / Büroorganisation/Schreiben & Korrigieren/Textmarker'). Spalte B hat Vorrang vor Spalte A.",
        "Leer gelassene Zeilen bleiben bei der automatischen Zuordnung.",
        "",
        "Die ausgefüllte Datei wird im Tool unter Portale → Conrad → 'Prüfliste importieren' eingelesen.",
    ]:
        info.append([line])
    info.column_dimensions["A"].width = 120
    path = os.path.join(base_dir, "channels", f"conrad_pruefliste_{datetime.now():%Y%m%d_%H%M}.xlsx")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        wb.save(path)
    except PermissionError:
        path = path.replace(".xlsx", f"_{datetime.now():%S}.xlsx")
        wb.save(path)
    return {"path": path, "rows": len(picked), "articles": sum(int(r["artikel"] or 0) for r in picked),
            "unsure_total": total}


def import_review(base_dir: str, xlsx_path: str) -> dict:
    """Liest die ausgefüllte Prüfliste. Gibt {lines: [code;gruppe], problems: [...], counts} zurück (schreibt nichts)."""
    import openpyxl
    spec_path = os.path.join(base_dir, "channels", "conrad_spec.json")
    groups = {}
    if os.path.exists(spec_path):
        from lib import conrad_spec as cs
        groups = {g.lower(): g for g in cs.load_spec(spec_path).get("categories", {})}
    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    ws = wb["Kategorien prüfen"] if "Kategorien prüfen" in wb.sheetnames else wb.worksheets[0]
    it = ws.iter_rows(values_only=True)
    hdr = [str(h or "").strip() for h in next(it)]
    need = {"Entscheidung": None, "Eigene Conrad-Gruppe (nur wenn keine Auswahl passt)": None, "Vorschlag Conrad": None,
            "Alternative 1": None, "Alternative 2": None, "Alternative 3": None, "Code": None}
    for n in need:
        if n not in hdr:
            raise ValueError(f"Spalte '{n}' fehlt – bitte die vom Tool erzeugte Prüfliste verwenden.")
        need[n] = hdr.index(n)
    out = {"lines": [], "problems": [], "ok": 0, "own": 0, "excluded": 0, "skipped": 0}
    own_col = "Eigene Conrad-Gruppe (nur wenn keine Auswahl passt)"
    for no, row in enumerate(it, 2):
        code = str(row[need["Code"]] or "").strip()
        dec = str(row[need["Entscheidung"]] or "").strip()
        own = str(row[need[own_col]] or "").strip()
        if not code or (not dec and not own):
            out["skipped"] += 1
            continue
        if own:
            g = groups.get(own.lower())
            if groups and not g:
                out["problems"].append((no, f"Eigene Gruppe '{own}' gibt es bei Conrad nicht (Schreibweise prüfen)"))
                continue
            target = g or own
            out["own"] += 1
        elif dec == "Nicht bei Conrad verkaufen":
            target = "-"
            out["excluded"] += 1
        else:
            col = {"Vorschlag übernehmen": "Vorschlag Conrad", "Alternative 1": "Alternative 1",
                   "Alternative 2": "Alternative 2", "Alternative 3": "Alternative 3"}.get(dec)
            if not col:
                out["problems"].append((no, f"Unbekannte Entscheidung '{dec}'"))
                continue
            target = str(row[need[col]] or "").strip()
            if not target or target.startswith("(kein Vorschlag"):
                out["problems"].append((no, f"'{dec}' gewählt, aber diese Spalte ist leer"))
                continue
            out["ok"] += 1
        out["lines"].append(f'{code};"{target}"' if ";" in target else f"{code};{target}")
    return out


def apply_import(base_dir: str, result: dict) -> dict:
    """Trägt die importierten Zeilen in die Kategorien-Liste ein. Vorhandene Einträge gleicher Kategorie werden ersetzt."""
    text = pm.load_text(base_dir, "conrad", "category")
    keep = []
    new_codes = {l.split(";")[0].strip().lower() for l in result["lines"]}
    for line in text.splitlines():
        key = line.split(";")[0].strip().lower()
        if line.strip() and not line.lstrip().startswith("#") and key in new_codes:
            continue                                   # wird durch die Entscheidung der Prüfliste ersetzt
        keep.append(line)
    keep.append(f"# Prüfliste Vertrieb eingelesen {datetime.now():%Y-%m-%d %H:%M}")
    keep.extend(result["lines"])
    return pm.save_text(base_dir, "conrad", "category", "\n".join(keep) + "\n")
