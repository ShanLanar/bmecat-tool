# lib/db_postprocess.py – Post-Processing vor dem VENDOSYS-Export
#
# Regeln werden aus CSV-Dateien im BASE_DIR geladen (alle optional).
#
# Dateien:
#   postprocess_blacklist.csv      – product_id/supplier_pid (Wildcards: *GRATIS*)
#   postprocess_offline.csv        – product_id/supplier_pid (Wildcards) die weiter
#                                     exportiert werden, aber mit ONLINE=0 (im
#                                     Gegensatz zur Blacklist: Artikel bleibt im Shop
#                                     erhalten, z.B. für URL/SEO/Bestellhistorie,
#                                     wird nur als nicht verkäuflich markiert)
#   postprocess_fname_blacklist.csv– FNAME-Werte die nicht exportiert werden (Wildcards: *Marke*)
#   postprocess_features.csv       – Zusätzliche Features pro Artikel (z.B. Maße/Gewicht vom Lieferanten)
#   postprocess_brands.csv         – Marken umbenennen: alt;neu;kuerzel (MANUFACTURER_NAME +
#                                     Features Marke/Hersteller; Wildcards; kuerzel optional)
#   postprocess_prices.csv         – Preisformeln pro Lieferant/Artikelmuster
#   postprocess_price_types.csv    – Preis-Typ-Konvertierung (net_list→nrp etc.)
#   postprocess_suffixes.csv       – AID-Suffix pro Lieferant
#   postprocess_categories.csv     – Kategoriemapping pro Artikel
#   postprocess_crosssell.csv      – Crossselling-Links
#   postprocess_media.csv          – Medien-Overrides pro Artikel (add/replace/remove)
#   postprocess_media_global.csv   – Globale MIME-Regeln per Pattern
#   postprocess_reference_types.csv– Referenztyp-Remapping
#   fusage_3_features.csv          – Feature-Namen mit FUSAGE=3 (alle anderen: 1)
#   supplier_priority.csv          – EAN-Konfliktauflösung (Zahl = Priorität)
#   postprocess_hook.py            – Optionaler Python-Hook

import ast
import csv
import fnmatch
import importlib.util
import logging
import os
import re
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)


# ── CSV-Hilfsfunktion ─────────────────────────────────────────────────────────

def _read_csv(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    rows = []
    try:
        with open(path, 'r', encoding='utf-8-sig') as f:
            sample = f.read(4096)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=',;')
            except csv.Error:
                dialect = csv.excel
            f.seek(0)
            reader = csv.DictReader(f, dialect=dialect)
            for row in reader:
                # k ist None, wenn eine Zeile mehr Felder hat als die Kopfzeile
                # (DictReader sammelt den Überschuss unter dem Schlüssel None) –
                # solche Overflow-Werte sind keine echten Spalten, ignorieren.
                rows.append({k.strip(): (v or '').strip()
                             for k, v in row.items() if k is not None})
    except Exception as e:
        log.warning(f"CSV-Lesefehler {os.path.basename(path)}: {e}")
    return rows


# ── Blacklist ─────────────────────────────────────────────────────────────────

def _load_pattern_list(path: str) -> list:
    """Gibt Liste von (is_pattern, value) zurück. Wildcards: *GRATIS*"""
    if not os.path.exists(path):
        return []
    entries = []
    with open(path, 'r', encoding='utf-8-sig') as f:
        for line in f:
            v = line.strip()
            if v and not v.startswith('#'):
                is_glob = '*' in v or '?' in v
                entries.append((is_glob, v))
    return entries


def _load_blacklist(base_dir: str) -> list:
    entries = _load_pattern_list(os.path.join(base_dir, 'postprocess_blacklist.csv'))
    if entries:
        log.info(f"Blacklist: {len(entries)} Einträge geladen")
    return entries


def _load_offline_list(base_dir: str) -> list:
    entries = _load_pattern_list(os.path.join(base_dir, 'postprocess_offline.csv'))
    if entries:
        log.info(f"Offline-Liste: {len(entries)} Einträge geladen")
    return entries


def _matches_pattern_list(entries: list, product_id: str, supplier_pid: str) -> bool:
    for is_glob, pattern in entries:
        for val in (product_id, supplier_pid):
            if is_glob:
                if fnmatch.fnmatch(val, pattern) or fnmatch.fnmatch(val.upper(), pattern.upper()):
                    return True
            else:
                if val == pattern:
                    return True
    return False


# ── FUSAGE-3-Liste ────────────────────────────────────────────────────────────

def _load_fusage3(base_dir: str) -> set:
    path = os.path.join(base_dir, 'fusage_3_features.csv')
    if not os.path.exists(path):
        return set()
    names = set()
    with open(path, 'r', encoding='utf-8-sig') as f:
        for line in f:
            v = line.strip()
            if v and not v.startswith('#') and v.lower() != 'fname':
                names.add(v)
    if names:
        log.info(f"FUSAGE-3-Liste: {len(names)} Features geladen")
    return names


def _apply_fusage(features: list, fusage3: set) -> list:
    if not fusage3:
        return features
    result = []
    for f in features:
        f2 = dict(f)
        f2['fusage'] = 3 if f.get('fname', '') in fusage3 else 1
        result.append(f2)
    return result


# ── FNAME-Blacklist ───────────────────────────────────────────────────────────

def _load_fname_blacklist(base_dir: str) -> list:
    """
    Gibt Liste von Regeln [{fname, is_glob, fvalue}] zurück.
    Spalten: fname (Pflicht, Wildcards *Marke* erlaubt), fvalue (optional).
    Ist fvalue gesetzt, wird das Feature nur bei diesem Wert gefiltert
    (z.B. 'Be Green' nur wenn FVALUE=CAA017). Leeres fvalue = immer filtern.
    """
    path = os.path.join(base_dir, 'postprocess_fname_blacklist.csv')
    if not os.path.exists(path):
        return []
    entries = []
    try:
        with open(path, 'r', encoding='utf-8-sig') as f:
            # Kommentarzeilen (können selbst Kommas enthalten) vor dem CSV-Parsing entfernen
            lines = [ln for ln in f if not ln.strip().startswith('#')]
        try:
            dialect = csv.Sniffer().sniff(''.join(lines[:20]), delimiters=',;')
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(lines, dialect=dialect)
        for row in reader:
            fname = (row.get('fname') or '').strip()
            if not fname:
                continue
            entries.append({
                'fname':   fname,
                'is_glob': '*' in fname or '?' in fname,
                'fvalue':  (row.get('fvalue') or '').strip(),
            })
    except Exception as e:
        log.warning(f"FNAME-Blacklist Lesefehler: {e}")
        return []
    if entries:
        log.info(f"FNAME-Blacklist: {len(entries)} Einträge geladen")
    return entries


# ECLASS-Booleschwerte können als Roh-Code (CAA017) oder bereits über
# fvalue_renames.csv konvertiert (Nein) in der DB stehen — beide Seiten
# der Regel akzeptieren beide Schreibweisen.
_ECLASS_BOOL_ALIASES = {'caa016': 'ja', 'caa017': 'nein'}


def _fvalue_matches(rule_value: str, actual_value: str) -> bool:
    rv = rule_value.strip().lower()
    av = (actual_value or '').strip().lower()
    if rv == av:
        return True
    return _ECLASS_BOOL_ALIASES.get(rv, rv) == _ECLASS_BOOL_ALIASES.get(av, av)


def _is_fname_blacklisted(entries: list, fname: str, fvalue: str) -> bool:
    for rule in entries:
        pattern = rule['fname']
        if rule['is_glob']:
            name_match = (fnmatch.fnmatch(fname, pattern)
                          or fnmatch.fnmatch(fname.upper(), pattern.upper()))
        else:
            name_match = fname.lower() == pattern.lower()
        if not name_match:
            continue
        if rule['fvalue'] and not _fvalue_matches(rule['fvalue'], fvalue):
            continue   # fvalue-Bedingung gesetzt, aber nicht erfüllt
        return True
    return False


def _apply_fname_blacklist(features: list, blacklist: list) -> list:
    if not blacklist:
        return features
    return [f for f in features
            if not _is_fname_blacklisted(blacklist, f.get('fname', ''), f.get('fvalue', ''))]


# ── Preisberechnung ───────────────────────────────────────────────────────────

# ── Zusätzliche Features (postprocess_features.csv) ──────────────────────────

# Bereinigung beim Einlesen (gilt für DB-Import, DB-Task, Merge und Export):
#   · Zahlen ohne überflüssige Nachkommastellen ("78.0" → "78", "0,360" → "0.36")
#   · Einheiten auf die Zieleinheit des Merkmals umrechnen (Shops/Brickfox
#     übernehmen nur den Zahlenwert): Maße → mm, Gewicht → kg
_FEATURE_TARGET_UNITS_DEFAULT = {
    "länge": "mm", "laenge": "mm", "breite": "mm", "höhe": "mm", "hoehe": "mm",
    "tiefe": "mm", "durchmesser": "mm", "gewicht": "kg",
}
# Umrechnung in Basiseinheiten (mm bzw. g), daraus beliebige Zieleinheit
_TO_BASE = {"mm": 1.0, "cm": 10.0, "dm": 100.0, "m": 1000.0,
            "mg": 0.001, "g": 1.0, "kg": 1000.0, "t": 1000000.0}
_LENGTH_UNITS = {"mm", "cm", "dm", "m"}
_WEIGHT_UNITS = {"mg", "g", "kg", "t"}


def _target_units() -> dict:
    """Zieleinheiten aus config.FEATURE_TARGET_UNITS (FNAME lower → Einheit), sonst Standard."""
    try:
        import config as _cfg
        cfg = getattr(_cfg, "FEATURE_TARGET_UNITS", None)
        if cfg:
            return {str(k).strip().lower(): str(v).strip().lower() for k, v in cfg.items()}
    except Exception:
        pass
    return dict(_FEATURE_TARGET_UNITS_DEFAULT)


def _fmt_number(val: float) -> str:
    return f"{val:.6f}".rstrip("0").rstrip(".") or "0"


def normalize_feature_value(fname: str, fvalue: str, funit: str) -> tuple:
    """
    ("Gewicht", "360", "g") → ("0.36", "kg"); ("Länge", "78.0", "mm") → ("78", "mm");
    ("Höhe", "6,5 cm", "") → ("65", "mm"). Nicht-numerische Werte bleiben unverändert.
    """
    raw = (fvalue or "").strip()
    unit = (funit or "").strip()
    m = re.match(r"^([-+]?\d+(?:[.,]\d+)?)\s*([A-Za-zµ]*)$", raw)
    if not m:
        return raw, unit
    num_s, unit_in_value = m.group(1), m.group(2)
    if unit_in_value and not unit:
        unit = unit_in_value
    try:
        val = float(num_s.replace(",", "."))
    except ValueError:
        return raw, unit
    target = _target_units().get((fname or "").strip().lower())
    if target and unit and unit.lower() != target:
        u, t = unit.lower(), target
        same_kind = ((u in _LENGTH_UNITS and t in _LENGTH_UNITS)
                     or (u in _WEIGHT_UNITS and t in _WEIGHT_UNITS))
        if same_kind:
            val = val * _TO_BASE[u] / _TO_BASE[t]
            unit = target
    elif target and not unit:
        unit = target
    return _fmt_number(val), unit


def _load_extra_features(base_dir: str) -> tuple[dict, dict]:
    """
    Liest postprocess_features.csv:
        product_id | supplier_pid ; fname ; fvalue ; funit (optional)
    Mindestens eine der Spalten product_id / supplier_pid muss gefüllt sein.
    Returns (by_product_id, by_supplier_pid): {KEY_UPPER: [feature_dict, ...]}
    """
    rows = _read_csv(os.path.join(base_dir, 'postprocess_features.csv'))
    by_pid: dict = {}
    by_spid: dict = {}
    n = 0
    for row in rows:
        fname = row.get('fname', '')
        if not fname or fname.startswith('#'):
            continue
        fvalue, funit = normalize_feature_value(fname, row.get('fvalue', ''), row.get('funit', ''))
        feat = {
            'fname':       fname,
            'fvalue':      fvalue,
            'funit':       funit,
            'fusage':      1,
            'forder':      0,
            'fsearchable': 1,
            'fselectable': 0,
            'value_index': 0,
        }
        pid  = row.get('product_id', '')
        spid = row.get('supplier_pid', '')
        if pid:
            by_pid.setdefault(pid.upper(), []).append(feat)
        elif spid:
            by_spid.setdefault(spid.upper(), []).append(feat)
        else:
            continue
        n += 1
    if n:
        log.info(f"postprocess_features.csv: {n} Zusatz-Features für "
                 f"{len(by_pid) + len(by_spid)} Artikel geladen")
    return by_pid, by_spid


# ── Globale Zusatz-Features (postprocess_features_global.csv) ────────────────
#
# Ein fehlendes Feature mit festem Wert an JEDEN Artikel (oder an alle eines Lieferanten / Musters) hängen,
# ohne Artikelnummern aufzulisten. Spalten:  scope ; fname ; fvalue ; funit (optional) ; mode (optional)
#   scope  alle (oder *)        = jeder Artikel
#          BRG                  = Artikel, deren product_id mit BRG beginnt (Lieferantenkürzel)
#          BRG1* / *GRATIS*     = Muster auf product_id oder supplier_pid (Wildcards * ?)
#   mode   ergänzen (Standard)  = nur wenn der Artikel das Feature nicht hat oder der Wert leer ist
#          ersetzen             = Wert immer überschreiben
# Gilt beim DB-Import (dauerhaft in der DB), im Task "Zusatz-Features & Marken in DB einspielen" (bestehende
# Artikel) und im Shop-Postprocessing (Kundenkataloge, Exporte). Artikelbezogene Zeilen aus
# postprocess_features.csv gehen vor und überschreiben diese Regeln.

def _read_semicolon_csv(path: str) -> list:
    """Semikolon-CSV mit Kommentarzeilen (#) ohne Trennzeichen-Raten (Kommas in Werten/Kommentaren sind erlaubt)."""
    if not os.path.exists(path):
        return []
    lines = None
    for enc in ('utf-8-sig', 'cp1252'):
        try:
            with open(path, 'r', encoding=enc, newline='') as f:
                lines = f.read().splitlines()
            break
        except UnicodeDecodeError:
            continue
    if not lines:
        return []
    lines = [l for l in lines if l.strip() and not l.lstrip().startswith('#')]
    if not lines:
        return []
    reader = csv.reader(lines, delimiter=';')
    header = [h.strip().lower() for h in next(reader)]
    return [{header[i]: (v or '').strip() for i, v in enumerate(row) if i < len(header)} for row in reader]


def _load_global_features(base_dir: str) -> list:
    """[(scope_upper, feature_dict, mode)] – Reihenfolge = Reihenfolge der Datei."""
    rows = _read_semicolon_csv(os.path.join(base_dir, 'postprocess_features_global.csv'))
    rules = []
    for row in rows:
        scope = (row.get('scope') or '').strip()
        fname = (row.get('fname') or '').strip()
        if not fname or fname.startswith('#') or scope.startswith('#'):
            continue
        if not scope or scope.lower() in ('alle', 'all', '*'):
            scope = '*'
        if fname.strip().lower() in _target_units():            # Maße/Gewicht: Einheit vereinheitlichen
            fvalue, funit = normalize_feature_value(fname, row.get('fvalue', ''), row.get('funit', ''))
        else:                                                    # übrige Features: Text unverändert ("24 Monate")
            fvalue, funit = (row.get('fvalue') or '').strip(), (row.get('funit') or '').strip()
        if not fvalue:
            continue
        mode = (row.get('mode') or '').strip().lower()
        mode = 'replace' if mode in ('ersetzen', 'replace', 'überschreiben', 'ueberschreiben') else 'add'
        feat = {'fname': fname, 'fvalue': fvalue, 'funit': funit, 'fusage': 1, 'forder': 0,
                'fsearchable': 1, 'fselectable': 0, 'value_index': 0}
        rules.append((scope.upper(), feat, mode))
    if rules:
        log.info(f"postprocess_features_global.csv: {len(rules)} globale Zusatz-Features geladen")
    return rules


def _global_scope_matches(scope: str, pid: str, spid: str) -> bool:
    if scope == '*':
        return True
    pid, spid = (pid or '').upper(), (spid or '').upper()
    if any(ch in scope for ch in '*?'):
        import fnmatch
        return fnmatch.fnmatchcase(pid, scope) or fnmatch.fnmatchcase(spid, scope)
    return pid.startswith(scope) or pid == scope or spid == scope


def apply_global_features(features: list, rules: list, pid: str, spid: str = "") -> list:
    """Wendet die globalen Regeln auf die Feature-Liste eines Artikels an (siehe Kopfkommentar)."""
    if not rules:
        return features
    out = [dict(f) for f in features]
    by_name = {(f.get('fname') or '').strip().lower(): f for f in out}
    max_order = max((int(f.get('forder') or 0) for f in out), default=0)
    for scope, feat, mode in rules:
        if not _global_scope_matches(scope, pid, spid):
            continue
        key = feat['fname'].strip().lower()
        cur = by_name.get(key)
        if cur is not None:
            if mode == 'replace' or not (cur.get('fvalue') or '').strip():
                cur['fvalue'] = feat['fvalue']
                if feat.get('funit'):
                    cur['funit'] = feat['funit']
            continue
        max_order += 1
        nf = dict(feat)
        nf['forder'] = max_order
        out.append(nf)
        by_name[key] = nf
    return out


def load_extra_features_by_spid(base_dir: str, prefix: str = "") -> dict:
    """
    postprocess_features.csv als {supplier_pid_lower: [(fname, fvalue, funit), ...]}
    – für Textstufen ohne DB (BMEcat-Merge), Schlüssel = native Artikelnummer.
    Fehlt supplier_pid, wird product_id ohne das übergebene Präfix verwendet.
    """
    rows = _read_csv(os.path.join(base_dir, 'postprocess_features.csv'))
    out: dict = {}
    pre = (prefix or "").lower()
    for row in rows:
        fname = row.get('fname', '')
        if not fname or fname.startswith('#'):
            continue
        spid = (row.get('supplier_pid') or '').strip().lower()
        pid = (row.get('product_id') or '').strip().lower()
        # Zeilen mit Kürzel eines anderen Lieferanten (z.B. SOC… beim BRG-Merge)
        # überspringen – gleiche native Nummern dürfen sich nicht vermischen.
        if pre and pid and not pid.startswith(pre):
            continue
        if not spid:
            if pre and pid.startswith(pre):
                pid = pid[len(pre):]
            spid = pid
        if not spid:
            continue
        fvalue, funit = normalize_feature_value(fname, row.get('fvalue', ''), row.get('funit', ''))
        out.setdefault(spid, []).append((fname, fvalue, funit))
    return out


# ── Marken umbenennen (postprocess_brands.csv) ───────────────────────────────
#
# Gilt für MANUFACTURER_NAME und die Feature-Werte Marke/Hersteller – an allen
# Stellen: DB-Import, Task "Zusatz-Features & Marken in DB einspielen",
# VENDOSYS-Export und Büroring-Merge (Brickfox-XML).
#   alt      Markenname wie geliefert (Groß-/Kleinschreibung egal, Wildcards: Soenn*)
#   neu      Zielname
#   kuerzel  optional: nur Artikel dieses Lieferanten (Präfix der product_id, z.B. BRG)

_BRAND_FNAMES = ("marke", "hersteller")


def _load_brand_rules(base_dir: str) -> list:
    """[(alt_lower, neu, kuerzel_upper), ...] – Reihenfolge = Priorität."""
    rows = _read_csv(os.path.join(base_dir, 'postprocess_brands.csv'))
    rules = []
    for row in rows:
        alt = (row.get('alt') or row.get('old') or '').strip()
        neu = (row.get('neu') or row.get('new') or '').strip()
        if not alt or alt.startswith('#') or not neu:
            continue
        pfx = (row.get('kuerzel') or row.get('prefix') or row.get('supplier') or '').strip().upper()
        rules.append((alt.lower(), neu, pfx))
    if rules:
        log.info(f"postprocess_brands.csv: {len(rules)} Marken-Regeln geladen")
    return rules


def rename_brand(name: str, product_id: str, rules: list) -> str | None:
    """Neuer Markenname laut Regeln oder None, wenn keine Regel passt / nichts ändert."""
    if not rules or not name:
        return None
    key = name.strip().lower()
    pid = (product_id or '').upper()
    for alt, neu, pfx in rules:
        if pfx and not pid.startswith(pfx):
            continue
        hit = fnmatch.fnmatchcase(key, alt) if any(c in alt for c in '*?[') else key == alt
        if hit:
            return neu if neu != name.strip() else None
    return None


def apply_brand_rules(article: dict, rules: list) -> bool:
    """MANUFACTURER_NAME und Features Marke/Hersteller im Artikel-Dict umbenennen."""
    if not rules:
        return False
    pid = article.get('product_id', '')
    changed = False
    new = rename_brand(article.get('manufacturer_name') or '', pid, rules)
    if new is not None:
        article['manufacturer_name'] = new
        changed = True
    for f in article.get('features') or []:
        if (f.get('fname') or '').strip().lower() in _BRAND_FNAMES:
            nv = rename_brand(f.get('fvalue') or '', pid, rules)
            if nv is not None:
                f['fvalue'] = nv
                changed = True
    return changed


_BRAND_FEAT_XML_PAT = re.compile(
    r'(?is)(<FNAME>\s*(?:Marke|Hersteller)\s*</FNAME>\s*<FVALUE>)(.*?)(</FVALUE>)')
_MANUF_XML_PAT = re.compile(r'(?is)(<MANUFACTURER_NAME>)(.*?)(</MANUFACTURER_NAME>)')


def rename_brands_xml(text: str, product_id: str, rules: list) -> tuple[str, int]:
    """
    MANUFACTURER_NAME und Marke/Hersteller-FVALUEs in einem XML-Textstück
    (Zeile oder Block) umbenennen; CDATA bleibt erhalten. Returns (text, anzahl).
    """
    if not rules:
        return text, 0
    n = 0

    def _sub(m):
        nonlocal n
        inner = m.group(2)
        cd = re.match(r'(?s)^\s*<!\[CDATA\[(.*)\]\]>\s*$', inner)
        raw = cd.group(1) if cd else inner
        new = rename_brand(_xml_unescape(raw), product_id, rules)
        if new is None:
            return m.group(0)
        n += 1
        body = f"<![CDATA[{new}]]>" if cd else _xml_escape_min(new)
        return m.group(1) + body + m.group(3)

    text = _MANUF_XML_PAT.sub(_sub, text)
    text = _BRAND_FEAT_XML_PAT.sub(_sub, text)
    return text, n


def _xml_unescape(s: str) -> str:
    import html
    return html.unescape(s).strip()


def _xml_escape_min(s: str) -> str:
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


# ── Abgeleitete Features (Ursprungsregion aus Ursprungsland) ─────────────────

_ORIGIN_FNAME = "ursprungsland"
_REGION_FNAME = "Ursprungsregion"


def _origin_region_defaults() -> dict:
    try:
        import config as _cfg
        d = getattr(_cfg, "ORIGIN_REGION_DEFAULTS", None)
        if d is not None:
            return {str(k).strip().lower(): str(v).strip() for k, v in d.items() if str(v).strip()}
    except Exception:
        pass
    return {"de": "05", "deutschland": "05"}


def derive_origin_region(features: list) -> str | None:
    """
    Liefert die zu ergänzende Ursprungsregion (z.B. "05") für eine Feature-Liste
    [{fname, fvalue, ...}] – oder None, wenn kein Ursprungsland mit Vorgabe
    vorhanden ist oder bereits eine Ursprungsregion existiert.
    """
    defaults = _origin_region_defaults()
    if not defaults:
        return None
    region = None
    for f in features:
        name = (f.get("fname") or "").strip().lower()
        if name == _REGION_FNAME.lower() and (f.get("fvalue") or "").strip():
            return None
        if name == _ORIGIN_FNAME and region is None:
            region = defaults.get((f.get("fvalue") or "").strip().lower())
    return region


def apply_derived_features(features: list) -> list:
    """Ergänzt abgeleitete Features (derzeit: Ursprungsregion). Liefert neue Liste."""
    region = derive_origin_region(features)
    if not region:
        return features
    result = [dict(f) for f in features]
    max_order = max((int(f.get("forder") or 0) for f in result), default=0)
    result.append({"fname": _REGION_FNAME, "fvalue": region, "funit": "", "fusage": 1,
                   "forder": max_order + 1, "fsearchable": 1, "fselectable": 0,
                   "value_index": 0})
    return result


def _apply_extra_features(features: list, extra: list) -> list:
    """
    Fügt Zusatz-Features an. Existiert bereits ein Feature mit gleichem FNAME
    (case-insensitiv), wird dessen Wert/Einheit durch den Zusatzwert ersetzt
    (Lieferantendatei gilt als aktueller); sonst wird es hinten angehängt.
    """
    if not extra:
        return features
    result = [dict(f) for f in features]
    by_name = {(f.get('fname') or '').strip().lower(): f for f in result}
    max_order = max((int(f.get('forder') or 0) for f in result), default=0)
    for e in extra:
        key = e['fname'].strip().lower()
        if key in by_name:
            by_name[key]['fvalue'] = e['fvalue']
            if e.get('funit'):
                by_name[key]['funit'] = e['funit']
        else:
            max_order += 1
            nf = dict(e)
            nf['forder'] = max_order
            result.append(nf)
            by_name[key] = nf
    return result


def _parse_price_formula(formula: str):
    formula = formula.strip()
    if formula.startswith('fixed:'):
        val = float(formula[6:])
        return lambda p: val
    if formula.startswith('*'):
        factor = float(formula[1:])
        return lambda p, f=factor: round(p * f, 2) if p is not None else p
    if formula.startswith('+'):
        delta = float(formula[1:])
        return lambda p, d=delta: round(p + d, 2) if p is not None else p
    if formula.startswith('-'):
        delta = float(formula[1:])
        return lambda p, d=delta: round(p - d, 2) if p is not None else p
    try:
        ast.parse(formula, mode='eval')
        return lambda p, f=formula: round(eval(f.replace('price', str(p))), 2) if p is not None else p
    except Exception:
        log.warning(f"Unbekannte Preisformel: {formula!r}")
        return lambda p: p


def _load_price_rules(base_dir: str) -> list:
    rows  = _read_csv(os.path.join(base_dir, 'postprocess_prices.csv'))
    rules = []
    for row in rows:
        formula = row.get('formula', '')
        if not formula or formula.startswith('#'):
            continue
        pattern = row.get('product_id_pattern', '*') or '*'
        regex   = re.compile('^' + re.escape(pattern).replace(r'\*', '.*') + '$', re.I)
        rules.append({
            'supplier':     row.get('supplier', ''),
            'pattern':      regex,
            'raw_pattern':  pattern,
            'fn':           _parse_price_formula(formula),
            'to_type':      row.get('to_type',   '').strip(),
            'date_from':    row.get('date_from',  '').strip(),
            'date_to':      row.get('date_to',    '').strip(),
        })
    if rules:
        log.info(f"Preisformeln: {len(rules)} geladen")
    return rules


def build_price_rule_index(rules: list) -> tuple[dict, list]:
    """
    Trennt Preisregeln in exakte product_id-Treffer (Dict, O(1)-Lookup) und
    echte Wildcard-Muster (kleine Liste, linear geprüft).

    Vermeidet den O(n×m)-Scan über alle Regeln pro Artikel – bei z.B. 73.000
    Softcarrier-Einzelregeln (eine pro Artikel, keine Wildcards) bedeutete das
    bislang bis zu 73.000 Regex-Vergleiche PRO ARTIKEL, insbesondere teuer für
    Artikel ohne passende Regel (Schleife muss komplett durchlaufen).

    Gibt (exact_index, wildcard_rules) zurück – exact_index ist
    {PRODUCT_ID (upper): [rule, ...]} in ursprünglicher Datei-Reihenfolge.
    """
    exact: dict = {}
    wildcard: list = []
    for order, rule in enumerate(rules):
        rule = {**rule, '_order': order}
        raw = rule.get('raw_pattern', '*')
        if '*' in raw or '?' in raw:
            wildcard.append(rule)
        else:
            exact.setdefault(raw.upper(), []).append(rule)
    return exact, wildcard


def match_price_rule(exact_index: dict, wildcard_rules: list, pid: str, supplier: str):
    """O(1)-im-Schnitt-Ersatz für die lineare Preisregel-Suche. Erhält die
    ursprüngliche Datei-Reihenfolge als Priorität (erste passende Regel gewinnt)."""
    candidates = exact_index.get(pid.upper(), []) + wildcard_rules
    if not candidates:
        return None
    for rule in sorted(candidates, key=lambda r: r['_order']):
        if rule['supplier'] and rule['supplier'].lower() != supplier.lower():
            continue
        if rule['pattern'].match(pid):
            return rule
    return None


# ── Preis-Typ-Konvertierung ───────────────────────────────────────────────────

def _load_price_type_rules(base_dir: str) -> list:
    """net_list → nrp etc., mit optionaler Datumssetzung"""
    rows  = _read_csv(os.path.join(base_dir, 'postprocess_price_types.csv'))
    rules = []
    for row in rows:
        from_t = row.get('from_type', '')
        to_t   = row.get('to_type', '')
        if not from_t or not to_t or from_t.startswith('#'):
            continue
        rules.append({
            'supplier':             row.get('supplier', ''),
            'from_type':            from_t,
            'to_type':              to_t,
            'date_from':            row.get('date_from', ''),
            'date_to_offset_days':  int(row.get('date_to_offset_days', 0) or 0),
        })
    if rules:
        log.info(f"Preis-Typ-Regeln: {len(rules)} geladen")
    return rules


def _apply_price_type(art: dict, rules: list) -> dict:
    sup = art.get('supplier_name', '')
    for rule in rules:
        if rule['supplier'] and rule['supplier'].lower() != sup.lower():
            continue
        if art.get('price_type', '') == rule['from_type']:
            art['price_type'] = rule['to_type']
            if rule['date_from']:
                art['valid_start_date'] = rule['date_from']
            if rule['date_to_offset_days']:
                dt = datetime.now(timezone.utc) + timedelta(days=rule['date_to_offset_days'])
                art['valid_end_date'] = dt.strftime('%Y-%m-%d')
            break
    return art


# ── AID-Suffixe ───────────────────────────────────────────────────────────────

def _load_suffix_rules(base_dir: str) -> dict:
    rows = _read_csv(os.path.join(base_dir, 'postprocess_suffixes.csv'))
    rules = {}
    for row in rows:
        sup = row.get('supplier', '')
        sfx = row.get('aid_suffix', '')
        if sup:
            rules[sup] = sfx
    if rules:
        log.info(f"AID-Suffixe: {len(rules)} Lieferanten konfiguriert")
    return rules


# ── Kategorie-Mapping ─────────────────────────────────────────────────────────

def _load_category_rules(base_dir: str) -> dict:
    rows  = _read_csv(os.path.join(base_dir, 'postprocess_categories.csv'))
    rules = {}
    for row in rows:
        pid = row.get('product_id', '')
        grp = row.get('catalog_group_id', '')
        sub = row.get('catalog_sub_group_id', '')
        if pid:
            rules[pid] = (grp, sub)
    if rules:
        log.info(f"Kategorie-Mapping: {len(rules)} Einträge geladen")
    return rules


# ── Crossselling ──────────────────────────────────────────────────────────────

def _load_crosssell_rules(base_dir: str) -> dict:
    rows  = _read_csv(os.path.join(base_dir, 'postprocess_crosssell.csv'))
    rules: dict[str, list] = {}
    for row in rows:
        pid       = row.get('product_id', '')
        art_id_to = row.get('art_id_to', '')
        ref_type  = row.get('ref_type', 'similar') or 'similar'
        if pid and art_id_to:
            rules.setdefault(pid, []).append({'ref_type': ref_type, 'art_id_to': art_id_to})
    if rules:
        log.info(f"Crossselling: {len(rules)} Artikel konfiguriert")
    return rules


# ── Referenztyp-Remapping ─────────────────────────────────────────────────────

def _load_reference_type_rules(base_dir: str) -> dict:
    rows  = _read_csv(os.path.join(base_dir, 'postprocess_reference_types.csv'))
    rules = {}
    for row in rows:
        ft = row.get('from_type', '')
        tt = row.get('to_type', '')
        if ft and tt and not ft.startswith('#'):
            rules[ft] = tt
    if rules:
        log.info(f"Referenztyp-Mapping: {len(rules)} Typen konfiguriert")
    return rules


# ── Mediendaten (Artikel-spezifisch) ─────────────────────────────────────────

def _load_media_rules(base_dir: str) -> dict:
    rows = _read_csv(os.path.join(base_dir, 'postprocess_media.csv'))
    rules: dict[str, list] = {}
    for row in rows:
        pid    = row.get('product_id', '')
        action = row.get('action', 'add').lower()
        if pid:
            rules.setdefault(pid, []).append({
                'action':       action,
                'mime_type':    row.get('mime_type', ''),
                'mime_source':  row.get('mime_source', ''),
                'mime_purpose': row.get('mime_purpose', ''),
                'mime_desc':    row.get('mime_desc', ''),
                'mime_alt':     row.get('mime_alt', ''),
                'mime_order':   int(row.get('mime_order', 0) or 0),
            })
    if rules:
        log.info(f"Medien-Overrides: {len(rules)} Artikel konfiguriert")
    return rules


# ── Globale MIME-Regeln ───────────────────────────────────────────────────────

def _load_global_media_rules(base_dir: str) -> list:
    """
    Globale Regeln anhand von Patterns (unabhängig von product_id).
    Spalten: supplier, description_pattern, source_pattern, mime_type_pattern, new_purpose
    """
    rows  = _read_csv(os.path.join(base_dir, 'postprocess_media_global.csv'))
    rules = []
    for row in rows:
        np = row.get('new_purpose', '').strip()
        if not np or np.startswith('#'):
            continue
        rules.append({
            'supplier':             row.get('supplier', '').strip(),
            'description_pattern':  row.get('description_pattern', '').strip(),
            'source_pattern':       row.get('source_pattern', '').strip(),
            'mime_type_pattern':    row.get('mime_type_pattern', '').strip(),
            'new_purpose':          np,
        })
    if rules:
        log.info(f"Globale Medienregeln: {len(rules)} geladen")
    return rules


def _match_pattern(value: str, pattern: str) -> bool:
    """Leer = passt immer. * = Wildcard."""
    if not pattern:
        return True
    return fnmatch.fnmatch(value, pattern) or fnmatch.fnmatch(value.lower(), pattern.lower())


def _apply_global_media(mimes: list, sup: str, global_rules: list) -> list:
    if not global_rules:
        return mimes
    result = []
    for m in mimes:
        m2 = dict(m)
        for rule in global_rules:
            if rule['supplier'] and not _match_pattern(sup, rule['supplier']):
                continue
            if not _match_pattern(m.get('mime_desc', ''), rule['description_pattern']):
                continue
            if not _match_pattern(m.get('mime_source', ''), rule['source_pattern']):
                continue
            if not _match_pattern(m.get('mime_type', ''), rule['mime_type_pattern']):
                continue
            m2['mime_purpose'] = rule['new_purpose']
            break  # erste passende Regel gewinnt
        result.append(m2)
    return result


# ── Lieferanten-Priorität (EAN-Dedup) ────────────────────────────────────────

def load_supplier_priority(base_dir: str) -> dict:
    """Gibt {supplier_name: priority_int} zurück. Niedrigere Zahl = höhere Priorität."""
    rows = _read_csv(os.path.join(base_dir, 'supplier_priority.csv'))
    result = {}
    for row in rows:
        sup = row.get('supplier_name', '')
        pri = row.get('priority', '')
        if sup and pri and not sup.startswith('#'):
            try:
                result[sup] = int(pri)
            except ValueError:
                pass
    return result


def ean_losers_in_db(con, priority: dict, online_override: dict = None) -> set:
    """
    IDs aller aktiven Artikel, deren EAN auch ein aktiver+online Artikel eines
    Lieferanten mit höherer Priorität (niedrigere Zahl) führt – DB-weit,
    unabhängig vom aktuellen Exportumfang. online_override: {id: 0|1} aus dem
    Status-Sync (Blacklist/Offline-Liste), überstimmt den DB-Wert.
    """
    if not priority or con is None:
        return set()
    # Gewinner müssen aktiv+online sein; Verlierer sind alle aktiven Artikel
    # (auch bereits offline gesetzte – sonst würden sie beim nächsten Sync
    # wieder online geschaltet).
    rows = con.execute("""
        SELECT a.id, a.ean, a.online, s.supplier_name
        FROM articles a JOIN suppliers s ON s.id = a.supplier_id
        WHERE a.active = 1 AND a.ean <> '' AND a.ean <> '0'
          AND a.ean IN (SELECT ean FROM articles WHERE active = 1
                        GROUP BY ean HAVING COUNT(DISTINCT supplier_id) > 1)
    """).fetchall()
    online_override = online_override or {}
    best: dict = {}
    for r in rows:
        # Online-Zustand nach Blacklist/Offline-Liste (Sync-Ergebnis) hat Vorrang
        # vor dem gespeicherten DB-Wert.
        if not online_override.get(r["id"], r["online"]):
            continue
        prio = priority.get(r["supplier_name"], 999)
        if r["ean"] not in best or prio < best[r["ean"]]:
            best[r["ean"]] = prio
    return {r["id"] for r in rows
            if r["ean"] in best and priority.get(r["supplier_name"], 999) > best[r["ean"]]}


def apply_ean_dedup(articles: list, priority: dict, con=None,
                    mark_offline: bool = True) -> list:
    """
    EAN-Crosslieferant-Deduplizierung.
    Bei mehreren Lieferanten mit derselben EAN gewinnt der mit niedrigster Priority
    (supplier_priority.csv). Artikel ohne EAN oder mit EAN='0' werden nicht berührt.

    con:          wenn gesetzt, zählen auch aktive+online Artikel in der DB mit,
                  die NICHT im aktuellen Exportumfang sind – sonst gewinnt z.B.
                  ein Softcarrier-Artikel, nur weil der Büroring-Artikel gerade
                  nicht mit exportiert wird.
    mark_offline: True = unterlegene Artikel bleiben im Export, aber mit
                  online=0 (damit der Shop sie abschaltet, falls sie früher
                  online waren); False = sie werden weggelassen.
    """
    if not priority:
        return articles

    # EAN → niedrigste Priority unter allen Artikeln mit dieser EAN ermitteln
    ean_min_prio: dict[str, int] = {}
    for art in articles:
        ean = (art.get('ean') or '').strip()
        if not ean or ean == '0':
            continue
        prio = priority.get(art.get('supplier_name', ''), 999)
        if ean not in ean_min_prio or prio < ean_min_prio[ean]:
            ean_min_prio[ean] = prio

    # DB-weit: aktive+online Artikel anderer Lieferanten mit diesen EANs
    if con is not None and ean_min_prio:
        eans = list(ean_min_prio)
        for i in range(0, len(eans), 500):
            chunk = eans[i:i + 500]
            ph = ','.join('?' * len(chunk))
            for r in con.execute(f"""
                SELECT a.ean, s.supplier_name
                FROM articles a JOIN suppliers s ON s.id = a.supplier_id
                WHERE a.active = 1 AND a.online = 1 AND a.ean IN ({ph})""", chunk):
                prio = priority.get(r["supplier_name"], 999)
                if prio < ean_min_prio.get(r["ean"], 999):
                    ean_min_prio[r["ean"]] = prio

    filtered = []
    losers = 0
    for art in articles:
        ean = (art.get('ean') or '').strip()
        if not ean or ean == '0':
            filtered.append(art)
            continue
        prio = priority.get(art.get('supplier_name', ''), 999)
        if prio <= ean_min_prio[ean]:
            filtered.append(art)
        else:
            losers += 1
            if mark_offline:
                art = dict(art)
                art['online'] = 0
                art['_ean_dedup'] = True
                filtered.append(art)

    if losers:
        log.info(f"EAN-Dedup: {losers} Artikel unterlegen (EAN-Konflikt, niedrigere Priorität)"
                 + (" – mit ONLINE=0 exportiert" if mark_offline else " – übersprungen"))
    return filtered


# ── Python-Hook ───────────────────────────────────────────────────────────────

def _load_hook(base_dir: str):
    hook_path = os.path.join(base_dir, 'postprocess_hook.py')
    if not os.path.exists(hook_path):
        return None
    try:
        spec   = importlib.util.spec_from_file_location('postprocess_hook', hook_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if hasattr(module, 'process'):
            log.info("postprocess_hook.py geladen")
            return module.process
    except Exception as e:
        log.warning(f"postprocess_hook.py Ladefehler: {e}")
    return None


# ── Haupt-PostProcessor ───────────────────────────────────────────────────────

def _check_price_expiry(rules: list, warn_days: int = 30) -> list[str]:
    """
    Prüft ob Preisregeln ablaufen oder bereits abgelaufen sind.
    Gibt Liste von Warnungstexten zurück.
    warn_days: Warnung wenn date_to weniger als N Tage entfernt.
    """
    from datetime import date, datetime
    today = date.today()
    warnings = []
    expired = []
    soon = []

    for r in rules:
        dt_str = r.get("date_to", "")
        if not dt_str:
            continue
        try:
            dt = datetime.strptime(dt_str[:10], "%Y-%m-%d").date()
            days_left = (dt - today).days
            pid = r.get("pattern").pattern.replace("^", "").replace(".*", "*").replace("$", "")
            supplier = r.get("supplier", "?")
            if days_left < 0:
                expired.append((pid, supplier, dt_str, abs(days_left)))
            elif days_left < warn_days:
                soon.append((pid, supplier, dt_str, days_left))
        except Exception:
            pass

    if expired:
        warnings.append(
            f"{len(expired)} Preisregel(n) bereits abgelaufen "
            f"(z.B. {expired[0][1]} {expired[0][0][:20]} "
            f"seit {expired[0][3]} Tagen).")
    if soon:
        warnings.append(
            f"{len(soon)} Preisregel(n) laufen in <{warn_days} Tagen ab "
            f"(z.B. {soon[0][1]} {soon[0][0][:20]} "
            f"läuft {soon[0][3]} Tage ab).")
    return warnings


class PostProcessor:

    def __init__(self, base_dir: str):
        self._base_dir     = base_dir
        self._blacklist    = _load_blacklist(base_dir)
        self._offline_list = _load_offline_list(base_dir)
        self._fname_blacklist = _load_fname_blacklist(base_dir)
        self._fusage3      = _load_fusage3(base_dir)
        self._extra_by_pid, self._extra_by_spid = _load_extra_features(base_dir)
        self._global_features = _load_global_features(base_dir)
        self._brand_rules  = _load_brand_rules(base_dir)
        self._price_rules  = _load_price_rules(base_dir)
        self._price_rule_exact, self._price_rule_wildcard = build_price_rule_index(self._price_rules)
        self._price_warnings: list[str] = _check_price_expiry(self._price_rules)
        self._price_types  = _load_price_type_rules(base_dir)
        self._suffixes     = _load_suffix_rules(base_dir)
        self._categories   = _load_category_rules(base_dir)
        self._crosssell    = _load_crosssell_rules(base_dir)
        self._ref_types    = _load_reference_type_rules(base_dir)
        self._media        = _load_media_rules(base_dir)
        self._global_media = _load_global_media_rules(base_dir)
        self._hook         = _load_hook(base_dir)
        self.no_price_rule_pids: list[str] = []

    def is_blacklisted(self, article: dict) -> bool:
        return _matches_pattern_list(
            self._blacklist,
            article.get('product_id', ''),
            article.get('supplier_pid', ''),
        )

    def is_forced_offline(self, article: dict) -> bool:
        return _matches_pattern_list(
            self._offline_list,
            article.get('product_id', ''),
            article.get('supplier_pid', ''),
        )

    def process(self, article: dict) -> dict | None:
        if self.is_blacklisted(article):
            return None

        art = dict(article)
        pid = art.get('product_id', '')
        sup = art.get('supplier_name', '')

        # ── Offline-Liste: Artikel bleibt im Export, aber ONLINE=0 ────────────
        if self.is_forced_offline(art):
            art['online'] = 0

        # ── Globale Zusatz-Features (postprocess_features_global.csv) ────────
        if self._global_features:
            art['features'] = apply_global_features(art.get('features', []), self._global_features,
                                                    pid, art.get('supplier_pid') or '')
        # ── Zusatz-Features (postprocess_features.csv) ───────────────────────
        extra = (self._extra_by_pid.get(pid.upper())
                 or self._extra_by_spid.get((art.get('supplier_pid') or '').upper()))
        if extra:
            art['features'] = _apply_extra_features(art.get('features', []), extra)
        # ── Maße/Gewicht vereinheitlichen (lib/dimension_normalize) ──────────
        from lib.dimension_normalize import normalize_dimension_features
        art['features'], _ = normalize_dimension_features(art.get('features', []))
        # ── Abgeleitete Features (Ursprungsregion aus Ursprungsland) ─────────
        art['features'] = apply_derived_features(art.get('features', []))
        # ── Marken umbenennen (postprocess_brands.csv) ───────────────────────
        if self._brand_rules:
            art['features'] = [dict(f) for f in art.get('features', [])]
            apply_brand_rules(art, self._brand_rules)

        # ── FNAME-Blacklist ──────────────────────────────────────────────────
        art['features'] = _apply_fname_blacklist(art.get('features', []), self._fname_blacklist)

        # ── FUSAGE ────────────────────────────────────────────────────────────
        art['features'] = _apply_fusage(art.get('features', []), self._fusage3)

        # ── Preisformel ───────────────────────────────────────────────────────
        rule = match_price_rule(self._price_rule_exact, self._price_rule_wildcard, pid, sup)
        if rule:
            art['price_amount'] = rule['fn'](art.get('price_amount'))
            if rule.get('to_type'):
                art['price_type'] = rule['to_type']
            if rule.get('date_from'):
                art['valid_start_date'] = rule['date_from']
            if rule.get('date_to'):
                from datetime import date, timedelta
                raw = rule['date_to']
                if raw.startswith('+'):
                    # Syntax: +365 → heute + 365 Tage (rollierend)
                    try:
                        art['valid_end_date'] = (
                            date.today() + timedelta(days=int(raw[1:]))
                        ).isoformat()
                    except ValueError:
                        art['valid_end_date'] = raw
                else:
                    # Festes Datum: 2027-12-31
                    art['valid_end_date'] = raw
            art['_price_rule_applied'] = True

        # ── SOC ohne Preisregel → nicht exportieren ──────────────────────────
        if not art.get('_price_rule_applied'):
            sup_norm = sup.lower().replace('ü', 'u').replace(' ', '')
            if 'softcarrier' in sup_norm or 'soc' in sup_norm:
                self.no_price_rule_pids.append(pid)
                return None

        # ── Preis-Typ-Konvertierung ───────────────────────────────────────────
        art = _apply_price_type(art, self._price_types)

        # ── Preisplausibilität ────────────────────────────────────────────────
        price = art.get('price_amount')
        if isinstance(price, (int, float)):
            if price <= 0:
                log.warning(f"Preiswarnung {pid}: Preis = {price} (≤ 0)")
                art['_price_zero'] = True
            elif price > 5000:
                log.debug(f"Hoher Preis {pid}: {price:.2f} EUR (> 5.000)")

        # ── AID-Suffix ────────────────────────────────────────────────────────
        suffix = self._suffixes.get(sup, '')
        if suffix:
            art['_aid_suffix'] = suffix

        # ── Kategorie ─────────────────────────────────────────────────────────
        if pid in self._categories:
            grp, sub = self._categories[pid]
            art['catalog_group_id']     = grp
            art['catalog_sub_group_id'] = sub

        # ── Crossselling ──────────────────────────────────────────────────────
        if pid in self._crosssell:
            existing = {r['art_id_to'] for r in art.get('references', [])}
            own_pid = art.get('supplier_pid', '')
            for ref in self._crosssell[pid]:
                if ref['art_id_to'] not in existing and ref['art_id_to'] != own_pid:
                    art.setdefault('references', []).append(ref)

        # ── Referenztypen remappen ────────────────────────────────────────────
        if self._ref_types:
            art['references'] = [
                {**r, 'ref_type': self._ref_types.get(r.get('ref_type', ''), r.get('ref_type', ''))}
                for r in art.get('references', [])
            ]

        # ── Medien (Artikel-spezifisch) ───────────────────────────────────────
        if pid in self._media:
            mimes = list(art.get('mimes', []))
            for rule in self._media[pid]:
                purpose = rule['mime_purpose']
                if rule['action'] == 'remove':
                    mimes = [m for m in mimes if m.get('mime_purpose') != purpose]
                elif rule['action'] == 'replace':
                    mimes = [m for m in mimes if m.get('mime_purpose') != purpose]
                    mimes.append({k: v for k, v in rule.items() if k != 'action'})
                elif rule['action'] == 'add':
                    mimes.append({k: v for k, v in rule.items() if k != 'action'})
            art['mimes'] = sorted(mimes, key=lambda m: m.get('mime_order', 0))

        # ── Globale MIME-Regeln ───────────────────────────────────────────────
        art['mimes'] = _apply_global_media(art.get('mimes', []), sup, self._global_media)

        # ── Python-Hook ───────────────────────────────────────────────────────
        if self._hook:
            try:
                art = self._hook(art)
                if art is None:
                    return None
            except Exception as e:
                log.warning(f"Hook-Fehler für {pid}: {e}")

        return art
