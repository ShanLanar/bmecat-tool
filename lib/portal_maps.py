# lib/portal_maps.py – pflegbare "alt → neu"-Listen je Portal (Conrad, Kaufland, Netto)
#
# Drei Listen je Portal, alle als Textdateien in channels/ (Semikolon-getrennt, Zeilen mit # sind Kommentare):
#   Kategorien     <portal>_category_map.csv    unsere Kategorie (Code ODER Name) ; Kategorie im Portal
#   Merkmale       <portal>_feature_map.csv     unser Merkmal (FNAME)             ; Merkmal/Etikett im Portal
#   Merkmalwerte   <portal>_value_map.csv       Merkmal (oder *) ; alter Wert     ; neuer Wert
# Conrad nutzt für Merkmale weiterhin channels/conrad_feature_map.csv (bestehende Datei, gleiche Form).
#
# Die Listen haben Vorrang vor allen Automatiken (Gruppen-Automatik, eingebaute Merkmal-Zuordnung).

import csv
import io
import os
import shutil
from datetime import datetime

PORTALS = {
    "conrad":   "Conrad",
    "kaufland": "Kaufland",
    "otto":     "OTTO",
    "manomano": "ManoMano",
    "netto":    "Netto",
}

# Art → (Dateiname-Muster, Spaltenzahl, Spaltenüberschriften, Beschreibung)
KINDS = {
    "category": ("{p}_category_map.csv", 2, ("unsere Kategorie (Code oder Name)", "Kategorie im Portal"),
                 "unsere Kategorie → Produktgruppe/Kategorie des Portals. Alt = Code oder Name Ihrer Kategorie "
                 "(auch ein übergeordneter Knoten gilt für alle darunter), Neu = Gruppe im Portal."),
    "feature":  ("{p}_feature_map.csv", 2, ("unser Merkmal", "Merkmal im Portal"),
                 "Name unseres Merkmals (FNAME) → Merkmal-Etikett im Portal."),
    "value":    ("{p}_value_map.csv", 3, ("Merkmal (* = alle)", "alter Wert", "neuer Wert"),
                 "Merkmalwerte umschreiben, je Merkmal oder mit * für alle Merkmale."),
}

KIND_LABELS = {"category": "Kategorien", "feature": "Merkmale", "value": "Merkmalwerte"}


def file_for(base_dir: str, portal: str, kind: str) -> str:
    name = KINDS[kind][0].format(p=portal)
    if portal == "conrad" and kind == "feature":
        name = "conrad_feature_map.csv"                 # bestehende Datei weiterverwenden
    return os.path.join(base_dir, "channels", name)


def _read_text(path: str) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            with open(path, "r", encoding=enc, newline="") as f:
                return f.read()
        except UnicodeDecodeError:
            continue
    return ""


def parse_text(text: str, ncols: int) -> tuple:
    """(zeilen, probleme). zeilen = [[spalten]] ohne Kommentare/Leerzeilen/Kopfzeile; probleme = [(zeilennr, text)]."""
    rows, problems = [], []
    lines = [l for l in text.splitlines()]
    for no, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        cells = next(csv.reader([line], delimiter=";", quotechar='"'), [])
        cells = [c.strip() for c in cells]
        if len(cells) < ncols:
            problems.append((no, f"nur {len(cells)} von {ncols} Spalten (Trenner ist ';')"))
            continue
        if len(cells) > ncols:
            if all(not c for c in cells[ncols:]):
                cells = cells[:ncols]
            else:
                problems.append((no, f"{len(cells)} Spalten, erwartet {ncols} – Semikolon im Text? Dann den Text in \"…\" setzen"))
                continue
        if not cells[0] and not (ncols == 3 and cells[1]):
            problems.append((no, "erste Spalte ist leer"))
            continue
        if not cells[-1]:
            problems.append((no, "Ziel (letzte Spalte) ist leer"))
            continue
        rows.append(cells)
    return rows, problems


def load(base_dir: str, portal: str, kind: str) -> list:
    """Zeilen einer Liste; Kopfzeile (z. B. 'feature;label') wird übersprungen."""
    path = file_for(base_dir, portal, kind)
    if not os.path.exists(path):
        return []
    rows, _p = parse_text(_read_text(path), KINDS[kind][1])
    if rows and rows[0][0].lower() in ("feature", "merkmal", "alt", "supplier_category_code", "unsere kategorie"):
        rows = rows[1:]
    return rows


def load_text(base_dir: str, portal: str, kind: str) -> str:
    path = file_for(base_dir, portal, kind)
    if os.path.exists(path):
        return _read_text(path)
    heads = KINDS[kind][2]
    return f"# {KINDS[kind][3]}\n# Format (Semikolon): " + ";".join(heads) + "\n"


def save_text(base_dir: str, portal: str, kind: str, text: str) -> dict:
    """Prüft und speichert. Bei Problemen wird NICHT gespeichert. Alte Datei → .bak (einmal je Tag)."""
    rows, problems = parse_text(text, KINDS[kind][1])
    if problems:
        return {"ok": False, "problems": problems, "rows": len(rows)}
    seen, dups = {}, []
    for no, r in enumerate(rows):
        key = tuple(c.lower() for c in r[:-1])
        if key in seen and seen[key] != r[-1].lower():
            dups.append((key, seen[key], r[-1]))
        seen[key] = r[-1].lower()
    path = file_for(base_dir, portal, kind)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        bak = path + "." + datetime.now().strftime("%Y%m%d") + ".bak"
        if not os.path.exists(bak):
            shutil.copy2(path, bak)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        f.write(text if text.endswith("\n") else text + "\n")
    os.replace(tmp, path)
    return {"ok": True, "problems": [], "rows": len(rows), "conflicts": dups}


def export_presets(base_dir: str, portal: str) -> str:
    """Schreibt channels/<portal>_voreinstellungen.csv (eingebaute Umsetzungen + Automatik-Vorschläge) und gibt den Pfad zurück."""
    rows = []
    if portal == "conrad":
        from lib import conrad_export as ce
        rows += ce.preset_rows()
        auto = latest_report(base_dir, "conrad_auto_mapping.csv")
        if auto:
            with open(auto, "r", encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f, delimiter=";"):
                    if r.get("conrad_gruppe") and r.get("status") in ("SICHER", "PRÜFEN"):
                        rows.append((f"Kategorie → Produktgruppe (Automatik, {r['status']})",
                                     r.get("code", ""), r["conrad_gruppe"]))
    if not rows:
        raise ValueError(f"Für {PORTALS.get(portal, portal)} gibt es noch keine Voreinstellungen.")
    path = os.path.join(base_dir, "channels", f"{portal}_voreinstellungen.csv")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    f, path = open_report(path)
    with f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["bereich", "alt", "neu"])
        w.writerows(rows)
    return path


def preset_lines(portal: str, kind: str) -> list:
    """Voreinstellungen als alt;neu-Zeilen zum Einfügen in die Liste (nur Merkmale bei Conrad)."""
    if portal == "conrad" and kind == "feature":
        from lib import conrad_export as ce
        return [f"{k};{v}" if ";" not in v else f'{k};"{v}"' for k, v in ce._FEATURE_LABEL.items()]
    return []


def open_report(path: str):
    """Öffnet eine Berichtsdatei zum Schreiben. Ist sie gesperrt (z. B. in Excel geöffnet), wird neben ihr eine
    Datei mit Zeitstempel angelegt. Gibt (datei, tatsächlicher_pfad) zurück."""
    try:
        return open(path, "w", encoding="utf-8-sig", newline=""), path
    except PermissionError:
        root, ext = os.path.splitext(path)
        alt = f"{root}_{datetime.now():%H%M%S}{ext}"
        return open(alt, "w", encoding="utf-8-sig", newline=""), alt


def latest_report(base_dir: str, name: str) -> str:
    """Neueste Berichtsdatei: channels/<name>.csv oder channels/<name>_<zeit>.csv; '' wenn keine."""
    import glob
    stem = os.path.splitext(name)[0]
    cands = glob.glob(os.path.join(base_dir, "channels", stem + ".csv")) + \
        glob.glob(os.path.join(base_dir, "channels", stem + "_*.csv"))
    return max(cands, key=os.path.getmtime) if cands else ""


# ── Auswertung durch die Konverter ───────────────────────────────────────────

def upsert_lines(base_dir: str, portal: str, kind: str, lines: list, comment: str = "") -> dict:
    """Trägt Zeilen in eine Liste ein; vorhandene Einträge mit gleichem Schlüssel (alle Spalten außer der letzten) werden ersetzt."""
    ncols = KINDS[kind][1]

    def key(line):
        cells = next(csv.reader([line], delimiter=";", quotechar='"'), [])
        return tuple(c.strip().lower() for c in cells[:ncols - 1])
    new_keys = {key(l) for l in lines}
    keep = []
    for line in load_text(base_dir, portal, kind).splitlines():
        if line.strip() and not line.lstrip().startswith("#") and key(line) in new_keys:
            continue
        keep.append(line)
    if comment:
        keep.append(f"# {comment} {datetime.now():%Y-%m-%d %H:%M}")
    keep.extend(lines)
    return save_text(base_dir, portal, kind, "\n".join(keep) + "\n")


def category_map(base_dir: str, portal: str) -> dict:
    """{alt_klein: neu} (Code oder Name)."""
    return {r[0].lower(): r[1] for r in load(base_dir, portal, "category")}


def feature_map(base_dir: str, portal: str) -> dict:
    return {r[0]: r[1] for r in load(base_dir, portal, "feature")}


def value_map(base_dir: str, portal: str) -> dict:
    """{(merkmal_klein oder '*', alter_wert_klein): neuer_wert}"""
    out = {}
    for m, old, new in load(base_dir, portal, "value"):
        out[((m or "*").lower(), old.lower())] = new
    return out


def map_value(vmap: dict, feature: str, value: str) -> str:
    """Neuen Wert nach Liste, sonst unverändert."""
    v = value.lower()
    return vmap.get((feature.lower(), v)) or vmap.get(("*", v)) or value


def category_lookup(cmap: dict, path: list) -> str:
    """path = [(code, name), …] Wurzel→Blatt; Blatt zuerst, dann aufwärts; Code vor Name."""
    for code, name in reversed(path or []):
        for key in (code, name):
            hit = cmap.get((key or "").lower())
            if hit:
                return hit
    return ""
