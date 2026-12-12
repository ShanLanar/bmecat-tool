# lib/kundenkatalog.py – Kundenkataloge (BMEcat 1.2) aus Preisliste + Artikel-DB
#
# Ein Kundenkatalog ist durch ein PROFIL beschrieben (kundenkataloge/<name>.json):
#   Kopfdaten (CATALOG_ID/-NAME/-VERSION, Lieferant = wir, Käufer), die
#   ERP-Preisliste(n) (PL-Nummer), aus der die Artikelmenge UND der Preis
#   kommen (price_type nrp), Lieferanten-Reihenfolge für die Stammdaten,
#   Baum-Einstellungen und Ausgabeformat.
#
# Erzeugung (generate):
#   1. Preisliste aus dem ERP (lib.unite_price_update.fetch_price_list):
#      {a_bestnr1: price, tax} → Artikelmenge des Katalogs.
#   2. Je Artikelnummer der Artikel aus der Artikel-DB (supplier_pid = a_bestnr1,
#      aktiv); bei mehreren Lieferanten entscheidet die Reihenfolge im Profil,
#      sonst supplier_priority.csv. Nicht gefundene Nummern → Report
#      (Kandidaten für die OBS-Quelle, Stufe 2).
#   3. Kategoriebaum: Zentralshop-Baum aus custom_categories.csv (Reiter
#      "Kategorien"). Die Lieferantenkategorie des Artikels wird über das
#      Ziel-Mapping (product_category_code) in den Zentralshop gehängt; ohne
#      Mapping wird der Lieferanten-Pfad unter die Zentralshop-Wurzel gehängt
#      (Bäume ohne gemeinsame Wurzel → Wurzel des Zentralshops).
#   4. BMEcat 1.2 nach DIRS["export_kundenkataloge"]/<profil>/<CATALOG_ID>_<ts>.xml;
#      jede Erzeugung bleibt als Archiv liegen; Vergleich zum Vorlauf im Log.
#
# Weitere Ausgabeformate (Ariba CIF, Conrad-Excel) sind als Renderer vorgesehen:
# render_* bekommt dieselbe Artikel-/Baumstruktur (siehe RENDERERS).

import csv
import glob
import json
import os
import re
from datetime import datetime
from typing import Callable

from lib.utils import xml_escape as _xml_escape_raw

# Zeichen, die in XML 1.0 nicht erlaubt sind (Steuerzeichen außer Tab/LF/CR):
# kommen aus DB-/OBS-Texten (RTF-Reste, Trennzeichen) und lassen den Import
# beim Kunden mit "kein XML-Dokument … referenced at line …" abbrechen.
_XML_INVALID = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def xml_escape(s) -> str:
    return _xml_escape_raw(_XML_INVALID.sub("", "" if s is None else str(s)))

PROFILE_DIRNAME = "kundenkataloge"
EXPORT_DIRNAME = "export_kundenkataloge"

DEFAULT_PROFILE = {
    "name":             "",            # Profilname = Dateiname
    "catalog_id":       "",
    "catalog_name":     "",
    "catalog_version":  "1.0",
    "language":         "deu",
    "currency":         "EUR",
    "mime_root":        "",
    "price_lists":      "",            # PL-Nummern, Komma-getrennt (niedrigster Preis gewinnt)
    "price_type":       "nrp",
    "price_mode":       "netto",       # netto | brutto (Preis in der XML)
    "suppliers":        "",            # Lieferanten-Reihenfolge (Namen, Komma); leer = supplier_priority.csv
    "sources":          "db,obs",      # Datenquellen in Reihenfolge: db (Artikel-DB), obs (ERP, nur was die DB nicht hat)
    "aid_mode":         "native",      # native (supplier_pid) | product_id (mit Präfix)
    "match_order":      "artnr,bestnr,ean",  # Abgleich Preisliste ↔ Artikel-DB: A_ARTNR, dann A_BESTNR1-5, dann EAN
    "root_code":        "1",           # Zentralshop-Wurzel in custom_categories.csv
    "group_system_id":  "ZENTRALSHOP",
    "group_system_name": "Zentralshop",
    "include_features": True,
    "include_mimes":    True,
    "include_keywords": True,
    "include_udx":      False,
    "format":           "bmecat12",     # bmecat12 | conrad
    "probelauf":        False,          # nur Format conrad: Auswertung ohne Preisliste und ohne Importdatei
    "conrad":           {},             # Conrad-Einstellungen (siehe lib/conrad_export.DEFAULTS), z.B. {"logistic_class": "Klein & Medium 2"}
    "postprocess":      True,          # normales Shop-Postprocessing (lib/db_postprocess) auf DB-Artikel
    "use_obs":          True,          # aus: Artikel ohne Treffer in der Artikel-DB werden verworfen (kein OBS-Rückgriff)
    "supplier": {"id_type": "iln", "id": "", "name": "", "name2": "", "contact": "",
                 "street": "", "zip": "", "city": "", "country": "DE", "phone": "",
                 "fax": "", "email": "", "url": ""},
    "buyer":    {"name": "", "name2": "", "contact": "", "street": "", "zip": "",
                 "city": "", "country": "DE"},
    "notes":            "",
    "last_run":         "",
    "last_file":        "",
}


# ── Profile ──────────────────────────────────────────────────────────────────

def profile_dir(base_dir: str) -> str:
    d = os.path.join(base_dir, PROFILE_DIRNAME)
    os.makedirs(d, exist_ok=True)
    return d


def _safe_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", (name or "").strip()) or "profil"


def list_profiles(base_dir: str) -> list:
    out = []
    for path in sorted(glob.glob(os.path.join(profile_dir(base_dir), "*.json"))):
        try:
            out.append(load_profile(path))
        except Exception:
            continue
    return out


def load_profile(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    prof = json.loads(json.dumps(DEFAULT_PROFILE))
    for k, v in data.items():
        if isinstance(v, dict) and isinstance(prof.get(k), dict):
            prof[k].update(v)
        else:
            prof[k] = v
    prof.setdefault("name", os.path.splitext(os.path.basename(path))[0])
    prof["_path"] = path
    return prof


def save_profile(base_dir: str, prof: dict) -> str:
    name = _safe_name(prof.get("name"))
    path = os.path.join(profile_dir(base_dir), f"{name}.json")
    data = {k: v for k, v in prof.items() if not k.startswith("_")}
    data["name"] = name
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    old = prof.get("_path")
    if old and os.path.abspath(old) != os.path.abspath(path) and os.path.exists(old):
        os.remove(old)
    prof["_path"] = path
    return path


def delete_profile(prof: dict):
    p = prof.get("_path")
    if p and os.path.exists(p):
        os.remove(p)


def export_dir(prof: dict) -> str:
    import config as _cfg
    base = _cfg.DIRS.get("export_kundenkataloge") or os.path.join(_cfg.BASE_DIR, EXPORT_DIRNAME)
    d = os.path.join(base, _safe_name(prof.get("name")))
    os.makedirs(d, exist_ok=True)
    return d


def archive_files(prof: dict) -> list:
    """[(pfad, mtime)] der bisher erzeugten Kataloge, neueste zuerst."""
    files = glob.glob(os.path.join(export_dir(prof), "*.*"))
    reports = ("_fehlend.csv", "_dubletten.csv", "_ohne_kategorie.csv", "_luecken.csv")
    files = [f for f in files if not f.endswith(".tmp") and not f.endswith(reports)]
    return sorted(((f, os.path.getmtime(f)) for f in files), key=lambda x: -x[1])


# ── Preisliste ───────────────────────────────────────────────────────────────

def _parse_lists(s: str) -> list:
    return [int(x) for x in re.split(r"[,\s;]+", str(s or "")) if x.strip().isdigit()]


def load_prices(prof: dict, p: Callable) -> dict:
    """{aid_lower: {"aid": original, "price": float, "tax": float}} aus dem ERP."""
    import config as _cfg
    nrs = _parse_lists(prof.get("price_lists"))
    if not nrs:
        raise ValueError("Keine Preislisten-Nummer im Profil.")
    cfg = _cfg.CONNECTIONS.get("erp_mysql", {})
    if not cfg.get("host") or not cfg.get("user") or not cfg.get("database"):
        raise ValueError("ERP-Zugang (CONNECTIONS['erp_mysql']) ist nicht konfiguriert.")
    from lib.kundenkatalog_obs import fetch_price_list_full
    raw = fetch_price_list_full(cfg, nrs, progress_cb=p)
    out = {}
    brutto = (prof.get("price_mode") or "netto").lower() == "brutto"
    for nr, d in raw.items():
        try:
            amount = float(d["price"])
            tax = float(d.get("tax") or 0)
        except (TypeError, ValueError):
            continue
        if amount <= 0:
            continue
        if brutto:
            amount = amount * (1 + tax)
        d = dict(d)
        d["price"], d["tax"] = round(amount, 2), tax
        d["aid"] = d.get("artnr") or (d.get("bestnr") or [""])[0] or nr
        out[nr] = d
    p(f"Preisliste {', '.join(map(str, nrs))}: {len(out)} Artikel mit Preis > 0")
    return out


def probe_prices(db_path: str, prof: dict, p: Callable) -> dict:
    """
    Probelauf ohne Preisliste: alle aktiven DB-Artikel der Profil-Lieferanten (Feld
    'Lieferanten', leer = alle) mit dem DB-Preis als Platzhalter. Nur für die Auswertung –
    der Probelauf schreibt keine Importdatei.
    """
    from lib.article_db import open_db
    only = {n.strip().lower() for n in (prof.get("suppliers") or "").split(",") if n.strip()}
    con = open_db(db_path)
    try:
        rows = con.execute("""
            SELECT a.product_id, a.supplier_pid, a.ean, a.price_amount, a.tax, s.supplier_name
            FROM articles a JOIN suppliers s ON s.id = a.supplier_id
            WHERE a.active = 1 AND a.supplier_pid <> ''""").fetchall()
    finally:
        con.close()
    out = {}
    for r in rows:
        if only and (r["supplier_name"] or "").lower() not in only:
            continue
        try:
            price = float(r["price_amount"] or 0)
        except (TypeError, ValueError):
            price = 0.0
        out[r["product_id"]] = {"nr": r["product_id"], "artnr": r["supplier_pid"], "bestnr": [], "ean": "",
                                "price": price if price > 0 else 0.01,
                                "tax": (float(r["tax"]) / 100.0) if r["tax"] not in (None, "") else 0.19,
                                "aid": r["supplier_pid"]}
    p(f"PROBELAUF: {len(out)} aktive Artikel"
      + (f" der Lieferanten {prof.get('suppliers')}" if only else " aller Lieferanten")
      + " aus der Artikel-DB (ohne Preisliste, Preis = Platzhalter)")
    return out


# ── Artikel aus der DB ───────────────────────────────────────────────────────

def _supplier_order(prof: dict, base_dir: str) -> dict:
    """{supplier_name_lower: rang} – kleiner = bevorzugt."""
    names = [s.strip() for s in (prof.get("suppliers") or "").split(",") if s.strip()]
    if names:
        return {n.lower(): i for i, n in enumerate(names)}
    from lib.db_postprocess import load_supplier_priority
    return {k.lower(): v for k, v in load_supplier_priority(base_dir).items()}


def resolve_articles(db_path: str, base_dir: str, prof: dict, prices: dict, p: Callable) -> tuple:
    """
    Ordnet jeder Preislisten-Artikelnummer einen DB-Artikel zu.
    Returns (articles [dict mit 'kk_price'], missing [aid]).
    """
    from lib.article_db import open_db, query_by_ids
    order = _supplier_order(prof, base_dir)
    only = {n.strip().lower() for n in (prof.get("suppliers") or "").split(",") if n.strip()}
    match_order = [m.strip().lower() for m in (prof.get("match_order") or "artnr,bestnr,ean").split(",") if m.strip()]
    con = open_db(db_path)
    try:
        rows = con.execute("""
            SELECT a.id, a.supplier_pid, a.product_id, a.ean, s.supplier_name
            FROM articles a JOIN suppliers s ON s.id = a.supplier_id
            WHERE a.active = 1 AND a.supplier_pid <> ''
        """).fetchall()
        by_pid: dict = {}
        by_ean: dict = {}
        for r in rows:
            sup = (r["supplier_name"] or "").lower()
            if only and sup not in only:
                continue
            cand = (order.get(sup, 999), r["id"], r["product_id"])
            by_pid.setdefault((r["supplier_pid"] or "").strip().lower(), []).append(cand)
            ean = (r["ean"] or "").strip().lstrip("0")
            if len(ean) >= 8:
                by_ean.setdefault(ean, []).append(cand)
        chosen, missing = [], []
        how = {"artnr": 0, "bestnr": 0, "ean": 0}
        for nr, pr in prices.items():
            # Alle Treffer über alle Abgleicharten sammeln; dann entscheidet der
            # Lieferantenvorrang (Profil-Reihenfolge bzw. supplier_priority.csv),
            # die Abgleichart ist nur Stichentscheid (match_order).
            found = []            # (lieferant_rang, abgleich_rang, article_id, product_id, via)
            for rank, m in enumerate(match_order):
                hits = []
                if m == "artnr" and pr.get("artnr"):
                    hits = by_pid.get(pr["artnr"].lower()) or []
                elif m == "bestnr":
                    for b in pr.get("bestnr") or []:
                        hits += by_pid.get(b.lower()) or []
                elif m == "ean" and pr.get("ean"):
                    hits = by_ean.get(pr["ean"].strip().lstrip("0")) or []
                for sup_rank, art_id, prod_id in hits:
                    found.append((sup_rank, rank, art_id, prod_id, m))
            if not found:
                missing.append(pr)
                continue
            found.sort()
            best = found[0]
            how[best[4]] += 1
            chosen.append((best[2], pr))
        # Mehrere Preislisten-Artikel auf demselben DB-Artikel (z.B. zwei ERP-
        # Artikel mit gleicher A_ARTNR): niedrigster Preis gewinnt
        by_id: dict = {}
        for art_id, pr in chosen:
            cur = by_id.get(art_id)
            if cur is None or pr["price"] < cur["price"]:
                by_id[art_id] = pr
        multi = len(chosen) - len(by_id)
        chosen = list(by_id.items())
        if multi:
            p(f"  {multi} Preislisten-Artikel treffen einen bereits zugeordneten DB-Artikel "
              f"(gleiche Nummer/EAN) – niedrigster Preis übernommen", tag="dim")
        p(f"Artikel-DB: {len(chosen)} von {len(prices)} Preislisten-Artikeln gefunden "
          f"(über A_ARTNR {how['artnr']}, Bestellnummer {how['bestnr']}, EAN {how['ean']}), "
          f"{len(missing)} nicht in der DB")
        arts = []
        ids = [c[0] for c in chosen]
        price_by_id = {c[0]: c[1] for c in chosen}
        for i in range(0, len(ids), 500):
            for art in query_by_ids(con, ids[i:i + 500]):
                art["kk_price"] = price_by_id[art["id"]]
                art["kk_nr"] = art["kk_price"]["nr"]
                arts.append(art)
            p(f"  … {min(i + 500, len(ids))}/{len(ids)} Artikel geladen", tag="dim")
        # Katalogpfad je Artikel (DB-Baum, Export-Codes mit Präfix)
        from lib.article_db import get_catalog_path
        from lib.db_exporter import _supplier_prefix, _add_prefix_if_missing
        path_cache = {}
        for art in arts:
            nid = art.get("_catalog_node_id")
            if not nid:
                art["kk_path"] = []
                continue
            if nid not in path_cache:
                pre = _supplier_prefix(art)
                nodes_ = get_catalog_path(con, nid)
                path_cache[nid] = ([(_add_prefix_if_missing(n["group_id"], pre), n["name"] or n["group_id"])
                                    for n in nodes_],
                                   bool(nodes_) and (nodes_[0].get("parent_group_id") or "") in ("", "0"))
            art["kk_path"], art["kk_path_has_root"] = path_cache[nid]
    finally:
        con.close()
    return arts, missing


# ── Kategoriebaum ────────────────────────────────────────────────────────────

class TreeBuilder:
    """
    Baut den Katalogbaum des Kundenkatalogs aus dem Zentralshop (custom_categories.csv)
    und hängt nicht gemappte Lieferanten-Pfade unter die Zentralshop-Wurzel.
    """

    def __init__(self, base_dir: str, root_code: str, p: Callable):
        from lib import category_tree as ct
        rows, _f, _e = ct.load_rows(base_dir)
        self.nodes, self.roots = ct.build_tree(rows)
        self.ct = ct
        self.root_code = (root_code or "1").strip()
        self.root = self.nodes.get(self.root_code.upper())
        if not self.root:
            p(f"Zentralshop-Wurzel '{self.root_code}' nicht in custom_categories.csv – "
              f"Baum wird nur aus den Lieferantenpfaden gebildet.", tag="warn")
        self.used: dict = {}        # code → (name, parent_code)
        self.stats = {"mapped": 0, "zentralshop": 0, "hung": 0, "db_path": 0, "none": 0}

    def _resolve_target(self, code: str) -> str:
        """Ziel-Kette (product_category_code) bis zum Ende verfolgen."""
        k, seen = code.upper(), set()
        while k in self.nodes and self.nodes[k].target and k not in seen:
            seen.add(k)
            t = self.nodes[k].target.upper()
            if t not in self.nodes or t == k:
                break
            k = t
        return k

    def _in_root(self, key: str) -> bool:
        r = self.ct.root_of(self.nodes, key)
        return bool(self.root and r is self.root)

    def _add_chain(self, key: str):
        """Knoten + alle Vorfahren (im custom-Baum) in used aufnehmen."""
        k, seen = key, set()
        while k in self.nodes and k not in seen:
            seen.add(k)
            n = self.nodes[k]
            pk = n.parent.upper()
            if self.root and n is self.root:
                self.used[n.code] = (n.name, "")
                return
            if not pk or pk not in self.nodes:
                # fremde Wurzel (BRG1, SOC1, NDW1 …): wird durch die Zentralwurzel
                # ersetzt – der Knoten selbst erscheint nicht im Katalog
                if self.root:
                    self.used[self.root.code] = (self.root.name, "")
                if n.code in self.used:
                    del self.used[n.code]
                return
            parent_node = self.nodes[pk]
            parent_is_foreign_root = (not parent_node.parent.upper()
                                      or parent_node.parent.upper() not in self.nodes) \
                and not (self.root and parent_node is self.root)
            self.used[n.code] = (n.name, self.root.code if (parent_is_foreign_root and self.root) else parent_node.code)
            k = pk

    def group_for(self, art: dict) -> str:
        """GROUP_ID für den Artikel bestimmen und Baum ergänzen."""
        path = art.get("kk_path") or []
        if not path:
            self.stats["none"] += 1
            return ""
        leaf_code = path[-1][0]
        key = leaf_code.upper()
        if key in self.nodes:
            target = self._resolve_target(key)
            if target != key:
                self.stats["mapped"] += 1
                self._add_chain(target)
                return self.nodes[target].code
            if self._in_root(key):
                self.stats["zentralshop"] += 1
            else:
                self.stats["hung"] += 1
            self._add_chain(key)
            return self.nodes[key].code
        # Nicht in custom_categories: DB-Pfad unter Zentralshop-Wurzel hängen
        self.stats["db_path"] += 1
        parent = self.root.code if self.root else ""
        if self.root:
            self.used[self.root.code] = (self.root.name, "")
        if len(path) > 1 and art.get("kk_path_has_root", True):
            path = path[1:]          # Lieferanten-Wurzel durch Zentralwurzel ersetzen
        for code, name in path:
            if code not in self.used:
                self.used[code] = (name, parent)
            parent = code
        return path[-1][0]

    def structure_xml(self, group_system_id: str, group_system_name: str) -> str:
        if not self.used:
            return ""
        children = {}
        for code, (_n, parent) in self.used.items():
            children.setdefault(parent, []).append(code)
        lines = ["    <CATALOG_GROUP_SYSTEM>",
                 f"      <GROUP_SYSTEM_ID>{xml_escape(group_system_id)}</GROUP_SYSTEM_ID>",
                 f"      <GROUP_SYSTEM_NAME>{xml_escape(group_system_name)}</GROUP_SYSTEM_NAME>"]
        order = []
        def _walk(code):
            order.append(code)
            for ch in sorted(children.get(code, []), key=lambda c: self.used[c][0].lower()):
                _walk(ch)
        for root in [c for c, (_n, par) in self.used.items() if not par]:
            _walk(root)
        for code in order:
            name, parent = self.used[code]
            typ = "root" if not parent else ("leaf" if not children.get(code) else "node")
            lines += [f'      <CATALOG_STRUCTURE type="{typ}">',
                      f"        <GROUP_ID>{xml_escape(code)}</GROUP_ID>",
                      f"        <GROUP_NAME>{xml_escape(name)}</GROUP_NAME>",
                      f"        <PARENT_ID>{xml_escape(parent) if parent else '0'}</PARENT_ID>",
                      "      </CATALOG_STRUCTURE>"]
        lines.append("    </CATALOG_GROUP_SYSTEM>")
        return "\n".join(lines) + "\n"


# ── BMEcat 1.2 ───────────────────────────────────────────────────────────────

def _el(tag: str, val, ind: int) -> str:
    if val is None or str(val) == "":
        return ""
    return f"{' ' * ind}<{tag}>{xml_escape(str(val))}</{tag}>\n"


def _address(kind: str, d: dict, ind: int) -> str:
    sp = " " * ind
    out = f'{sp}<ADDRESS type="{kind}">\n'
    for tag, key in (("NAME", "name"), ("NAME2", "name2"), ("CONTACT", "contact"), ("STREET", "street"),
                     ("ZIP", "zip"), ("CITY", "city"), ("STATE", "state"), ("COUNTRY", "country"),
                     ("PHONE", "phone"), ("FAX", "fax"), ("EMAIL", "email"), ("URL", "url")):
        out += _el(tag, d.get(key), ind + 2)
    return out + f"{sp}</ADDRESS>\n"


def header_xml(prof: dict, now: datetime) -> str:
    sup, buy = prof.get("supplier") or {}, prof.get("buyer") or {}
    out = ["<?xml version='1.0' encoding='UTF-8'?>",
           '<!DOCTYPE BMECAT SYSTEM "bmecat_new_catalog_1_2.dtd">',
           '<BMECAT version="1.2">', "  <HEADER>",
           "    <GENERATOR_INFO>BMEcat-Tool Kundenkatalog</GENERATOR_INFO>", "    <CATALOG>",
           _el("LANGUAGE", prof.get("language") or "deu", 6).rstrip("\n"),
           _el("CATALOG_ID", prof.get("catalog_id"), 6).rstrip("\n"),
           _el("CATALOG_VERSION", prof.get("catalog_version") or "1.0", 6).rstrip("\n"),
           _el("CATALOG_NAME", prof.get("catalog_name") or prof.get("name"), 6).rstrip("\n"),
           '      <DATETIME type="generation_date">',
           f"        <DATE>{now:%Y-%m-%d}</DATE>", f"        <TIME>{now:%H:%M:%S}</TIME>",
           "      </DATETIME>",
           _el("CURRENCY", prof.get("currency") or "EUR", 6).rstrip("\n")]
    if prof.get("mime_root"):
        out.append(_el("MIME_ROOT", prof["mime_root"], 6).rstrip("\n"))
    out = [l for l in out if l]
    out.append("    </CATALOG>")
    if buy.get("name"):
        out.append("    <BUYER>")
        out.append(_el("BUYER_NAME", buy.get("name"), 6).rstrip("\n"))
        out.append(_address("buyer", buy, 6).rstrip("\n"))
        out.append("    </BUYER>")
    out.append("    <SUPPLIER>")
    if sup.get("id"):
        out.append(f'      <SUPPLIER_ID type="{xml_escape(sup.get("id_type") or "iln")}">'
                   f'{xml_escape(sup["id"])}</SUPPLIER_ID>')
    out.append(_el("SUPPLIER_NAME", sup.get("name") or "", 6).rstrip("\n") or "      <SUPPLIER_NAME></SUPPLIER_NAME>")
    out.append(_address("supplier", sup, 6).rstrip("\n"))
    out.append("    </SUPPLIER>")
    out.append("  </HEADER>")
    out.append("  <T_NEW_CATALOG>")
    return "\n".join(out) + "\n"


def _aid(art: dict, prof: dict) -> str:
    return art.get("product_id", "") if prof.get("aid_mode") == "product_id" else (art.get("supplier_pid") or art.get("product_id", ""))


def article_xml(art: dict, prof: dict) -> str:
    aid = _aid(art, prof)
    pr = art["kk_price"]
    L = ["    <ARTICLE>", f"      <SUPPLIER_AID>{xml_escape(aid)}</SUPPLIER_AID>", "      <ARTICLE_DETAILS>"]
    L.append(_el("DESCRIPTION_SHORT", art.get("description_short"), 8).rstrip("\n"))
    L.append(_el("DESCRIPTION_LONG", art.get("description_long"), 8).rstrip("\n"))
    L.append(_el("EAN", art.get("ean"), 8).rstrip("\n"))
    L.append(_el("MANUFACTURER_AID", art.get("manufacturer_aid"), 8).rstrip("\n"))
    L.append(_el("MANUFACTURER_NAME", art.get("manufacturer_name"), 8).rstrip("\n"))
    L.append(_el("DELIVERY_TIME", art.get("delivery_time"), 8).rstrip("\n"))
    if prof.get("include_keywords", True):
        for kw in art.get("keywords") or []:
            L.append(_el("KEYWORD", kw, 8).rstrip("\n"))
    L.append("      </ARTICLE_DETAILS>")
    feats = art.get("features") or [] if prof.get("include_features", True) else []
    if feats:
        L.append("      <ARTICLE_FEATURES>")
        L.append(_el("REFERENCE_FEATURE_SYSTEM_NAME", art.get("reference_feature_system") or "udf_ABE-1.0", 8).rstrip("\n"))
        L.append(_el("REFERENCE_FEATURE_GROUP_ID", art.get("reference_feature_group_id"), 8).rstrip("\n"))
        for f in feats:
            if not (f.get("fname") or "").strip():
                continue
            L.append("        <FEATURE>")
            L.append(_el("FNAME", f.get("fname"), 10).rstrip("\n"))
            L.append(_el("FVALUE", f.get("fvalue") or "", 10).rstrip("\n") or "          <FVALUE></FVALUE>")
            L.append(_el("FUNIT", f.get("funit"), 10).rstrip("\n"))
            L.append("        </FEATURE>")
        L.append("      </ARTICLE_FEATURES>")
    L.append("      <ARTICLE_ORDER_DETAILS>")
    L.append(_el("ORDER_UNIT", art.get("order_unit") or "C62", 8).rstrip("\n"))
    L.append(_el("CONTENT_UNIT", art.get("content_unit") or "", 8).rstrip("\n"))
    L.append(_el("NO_CU_PER_OU", art.get("no_cu_per_ou") or "1", 8).rstrip("\n"))
    L.append(_el("PRICE_QUANTITY", art.get("price_quantity") or "1", 8).rstrip("\n"))
    L.append(_el("QUANTITY_MIN", art.get("quantity_min") or "1", 8).rstrip("\n"))
    L.append(_el("QUANTITY_INTERVAL", art.get("quantity_interval") or "1", 8).rstrip("\n"))
    L.append("      </ARTICLE_ORDER_DETAILS>")
    L.append("      <ARTICLE_PRICE_DETAILS>")
    L.append(f'        <ARTICLE_PRICE price_type="{xml_escape(prof.get("price_type") or "nrp")}">')
    L.append(f"          <PRICE_AMOUNT>{pr['price']:.2f}</PRICE_AMOUNT>")
    L.append(f"          <PRICE_CURRENCY>{xml_escape(prof.get('currency') or 'EUR')}</PRICE_CURRENCY>")
    L.append(f"          <TAX>{pr['tax']:.2f}</TAX>")
    L.append("          <LOWER_BOUND>1</LOWER_BOUND>")
    L.append("        </ARTICLE_PRICE>")
    L.append("      </ARTICLE_PRICE_DETAILS>")
    mimes = art.get("mimes") or [] if prof.get("include_mimes", True) else []
    if mimes:
        L.append("      <MIME_INFO>")
        for m in mimes:
            if not (m.get("mime_source") or "").strip():
                continue
            L.append("        <MIME>")
            L.append(_el("MIME_TYPE", m.get("mime_type"), 10).rstrip("\n"))
            L.append(_el("MIME_SOURCE", m.get("mime_source"), 10).rstrip("\n"))
            L.append(_el("MIME_DESCR", m.get("mime_desc"), 10).rstrip("\n"))
            L.append(_el("MIME_ALT", m.get("mime_alt"), 10).rstrip("\n"))
            L.append(_el("MIME_PURPOSE", m.get("mime_purpose"), 10).rstrip("\n"))
            L.append(_el("MIME_ORDER", m.get("mime_order"), 10).rstrip("\n"))
            L.append("        </MIME>")
        L.append("      </MIME_INFO>")
    if prof.get("include_udx") and art.get("udx"):
        L.append("      <USER_DEFINED_EXTENSIONS>")
        for u in art["udx"]:
            key = re.sub(r"[^A-Za-z0-9_.]", "_", u.get("key") or "")
            if key:
                L.append(f"        <UDX.{key}>{xml_escape(u.get('value') or '')}</UDX.{key}>")
        L.append("      </USER_DEFINED_EXTENSIONS>")
    L.append("    </ARTICLE>")
    return "\n".join(l for l in L if l) + "\n"


def render_bmecat12(prof: dict, arts: list, tree: TreeBuilder, out_path: str, p: Callable) -> dict:
    now = datetime.now()
    maps = []
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(header_xml(prof, now))
        # Baum zuerst bestimmen (Artikel-Zuordnung), dann schreiben
        for art in arts:
            art["kk_group"] = tree.group_for(art)
        f.write(tree.structure_xml(prof.get("group_system_id") or "ZENTRALSHOP",
                                   prof.get("group_system_name") or "Zentralshop"))
        for i, art in enumerate(arts, 1):
            f.write(article_xml(art, prof))
            if art.get("kk_group"):
                maps.append((_aid(art, prof), art["kk_group"]))
            if i % 2000 == 0:
                p(f"  … {i}/{len(arts)} Artikel geschrieben", tag="dim")
        for aid, grp in maps:
            f.write("    <ARTICLE_TO_CATALOGGROUP_MAP>\n"
                    f"      <ART_ID>{xml_escape(aid)}</ART_ID>\n"
                    f"      <CATALOG_GROUP_ID>{xml_escape(grp)}</CATALOG_GROUP_ID>\n"
                    "    </ARTICLE_TO_CATALOGGROUP_MAP>\n")
        f.write("  </T_NEW_CATALOG>\n</BMECAT>\n")
    os.replace(tmp, out_path)
    return {"articles": len(arts), "groups": len(tree.used), "mapped": len(maps), "tree": dict(tree.stats)}


def render_conrad(prof: dict, arts: list, tree, out_path: str, p: Callable) -> dict:
    """Conrad (Mirakl): Produkt + Angebot als CSV im Format der Vorlage, mit Lückenbericht."""
    import config as _cfg
    from collections import Counter
    from lib import conrad_spec as cs, conrad_export as ce, channel_mapping as cm
    spec_path = os.path.join(_cfg.BASE_DIR, "channels", "conrad_spec.json")
    if not os.path.exists(spec_path):
        raise ValueError("channels/conrad_spec.json fehlt – zuerst 'py tools\\conrad_spec.py --api' ausführen.")
    spec = cs.load_spec(spec_path)
    cfg = dict(prof.get("conrad") or {})
    from lib import portal_maps as pm
    cfg["feature_map"] = ce.load_feature_map(_cfg.BASE_DIR)
    cfg["value_map"] = pm.value_map(_cfg.BASE_DIR, "conrad")
    cat_map = pm.category_map(_cfg.BASE_DIR, "conrad")
    if prof.get("mime_root"):
        cfg.setdefault("image_base", prof["mime_root"])
    if prof.get("probelauf") and prof.get("candidates"):
        # Kandidatenliste für den Vertrieb: bei Conrad bekannte (EAN) und sofort exportierbare Artikel
        from lib import conrad_candidates as cc
        r = cc.run(arts, spec, cfg, _cfg.BASE_DIR, _cfg.CONNECTIONS.get("conrad_mirakl", {}), lambda a: _aid(a, prof),
                   max_calls=int(prof.get("candidates_calls") or 400), progress_cb=p)
        import csv as _csv
        with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
            w = _csv.writer(f, delimiter=";")
            w.writerow(["kennzahl", "wert"])
            for k in ("articles", "asked", "known", "exportable"):
                w.writerow([k, r[k]])
        p(f"  Excel: {r['path']}", tag="ok")
        return {"articles": r["articles"], "groups": 0, "mapped": r["exportable"], "tree": None, "excluded": r["articles"] - r["exportable"],
                "candidates_file": r["path"]}
    maps = cm.load_category_mappings(_cfg.BASE_DIR)
    emaps = cm.load_eclass_mappings(_cfg.BASE_DIR)
    if not maps and not emaps and (cfg.get("automap") or ce.DEFAULTS["automap"]).lower() == "off":
        p("Kein Kanal-Mapping (channels/channel_category_mapping.csv) gefunden – alle Artikel ohne Produktgruppe.",
          tag="warn")

    # Automatik: eigene Kategorien ohne manuelles Mapping per Textvergleich einer Conrad-Gruppe zuordnen
    mode = (cfg.get("automap") or ce.DEFAULTS["automap"]).lower()   # Standard: nur sichere Treffer
    auto: dict = {}
    if mode != "off":
        from lib import conrad_automap as am
        manual = {k: v.get("mirakl_conrad", "") for k, v in maps.items() if v.get("mirakl_conrad")}
        manual.update({k.upper(): v for k, v in cat_map.items()})
        manual.update({"ECLASS:" + k: v.get("mirakl_conrad", "") for k, v in emaps.items() if v.get("mirakl_conrad")})
        auto = am.automap(arts, spec, _cfg.BASE_DIR, manual, p)
        if str(cfg.get("ean_lookup", ce.DEFAULTS["ean_lookup"])).lower() in ("on", "ja", "true", "1"):
            try:
                from lib import conrad_ean
                conrad_ean.refine(auto, arts, spec, _cfg.BASE_DIR, _cfg.CONNECTIONS.get("conrad_mirakl", {}),
                                  max_calls=int(cfg.get("ean_max_calls") or ce.DEFAULTS["ean_max_calls"]), progress_cb=p)
                cmp_ = conrad_ean.comparison(auto)
                if cmp_["categories"]:
                    pct = lambda a, b: f"{a * 100 // b} %" if b else "–"       # noqa: E731
                    p(f"Gegenprobe mit Conrads Katalog: bei {cmp_['categories']} Kategorien ({cmp_['articles']} Artikel) "
                      f"stimmt der Textvergleich in {cmp_['agree']} Fällen überein ({pct(cmp_['agree'], cmp_['categories'])}, "
                      f"nach Artikeln {pct(cmp_['articles_agree'], cmp_['articles'])}); als 'sicher' eingestuft: "
                      f"{cmp_['sure_agree']} von {cmp_['sure']} richtig ({pct(cmp_['sure_agree'], cmp_['sure'])})", tag="ok")
                    cp = conrad_ean.write_comparison(auto, os.path.join(_cfg.BASE_DIR, "channels", "conrad_ean_abgleich.csv"))
                    p(f"  Einzelheiten: channels\\{os.path.basename(cp)}", tag="dim")
            except Exception as exc:
                p(f"Conrad-Katalog (EAN) übersprungen: {exc}", tag="warn")
        try:
            rp = am.write_report(auto, os.path.join(_cfg.BASE_DIR, "channels", "conrad_auto_mapping.csv"))
            p(f"  Prüfbericht Zuordnung: channels\\{os.path.basename(rp)}"
              + ("  (Standarddatei war gesperrt, z. B. in Excel geöffnet)" if not rp.endswith("conrad_auto_mapping.csv") else "")
              + " – Einträge im Reiter Portale überstimmen die Automatik", tag="dim")
        except OSError as exc:
            p(f"  Prüfbericht Zuordnung konnte nicht geschrieben werden: {exc}", tag="warn")
        ok_status = ("SICHER",) if mode == "sure" else ("SICHER", "PRÜFEN")
        full_auto = auto
        auto = {k.upper(): v["group"] for k, v in auto.items() if v["status"] in ok_status and v["group"]}
        if prof.get("probelauf") and prof.get("only_mapping"):
            # Schnelllauf: nur Gruppen-Zuordnung + EAN-Abgleich, ohne Merkmale/Konvertierung
            import csv as _csv
            cnt = Counter()
            for v in full_auto.values():
                cnt[(v["status"], v.get("quelle", "Textvergleich").split(" (")[0])] += v["count"]
            with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
                w = _csv.writer(f, delimiter=";")
                w.writerow(["status", "quelle", "artikel"])
                for (st, q), n in sorted(cnt.items()):
                    w.writerow([st, q, n])
            tot = sum(cnt.values())
            ok = sum(n for (st, _q), n in cnt.items() if st in ok_status)
            p(f"SCHNELLLAUF Zuordnung: {tot} Artikel, davon {ok} ({ok * 100 // tot if tot else 0} %) mit verwendbarer "
              f"Conrad-Gruppe – keine Konvertierung, keine Importdatei.", tag="ok")
            return {"articles": tot, "groups": len(full_auto), "mapped": ok, "tree": None, "excluded": tot - ok}

    def category_for(art: dict) -> str:
        path = art.get("kk_path") or []
        c = pm.category_lookup(cat_map, path)                           # Liste im Reiter Portale hat Vorrang
        if c:
            return c
        for code, _name in reversed(path):                              # Blatt zuerst, dann aufwärts
            c = cm.get_channel_category(maps, code, "mirakl_conrad")
            if c:
                return c
        grp = (art.get("reference_feature_group_id") or "").strip()
        if grp:
            c = cm.get_channel_category_by_eclass(emaps, grp, "mirakl_conrad")
            if c:
                return c
        if path and path[-1][0].upper() in auto:
            return auto[path[-1][0].upper()]
        if not path and grp and ("ECLASS:" + grp).upper() in auto:
            return auto[("ECLASS:" + grp).upper()]
        return ""

    if mode != "off":
        from lib import conrad_featuremap as fmz
        fres = fmz.automap(arts, spec, category_for, ce._FEATURE_LABEL,
                           {k.lower(): v for k, v in cfg["feature_map"].items()}, cfg["value_map"], p)
        try:
            rps = fmz.write_reports(fres, _cfg.BASE_DIR)
            p("  Prüfberichte: " + ", ".join("channels\\" + os.path.basename(x) for x in rps)
              + " – Einträge im Reiter Portale überstimmen die Automatik", tag="dim")
        except OSError as exc:
            p(f"  Prüfberichte Merkmale/Werte konnten nicht geschrieben werden: {exc}", tag="warn")
        fm, vm = fmz.usable(fres, "sure" if mode == "sure" else "on")
        cfg["feature_map"] = {**fm, **cfg["feature_map"]}
        cfg["value_map"] = {**vm, **cfg["value_map"]}

    res = ce.convert_all(arts, spec, cfg, category_for, lambda a: _aid(a, prof), p)
    if prof.get("probelauf"):
        # Probelauf: keine Importdatei, nur Auswertung (out_path = Zusammenfassung je Produktgruppe)
        rep_path = out_path[:-4] + "_luecken.csv"
        ce.write_report(res["report"], rep_path)
        sm = ce.write_probe_summary(res["outcomes"], out_path)
        pct = sm["ok"] * 100 // sm["total"] if sm["total"] else 0
        p(f"PROBELAUF Conrad: {sm['total']} Artikel geprüft, {sm['ok']} wären exportierbar ({pct} %), "
          f"{sm['total'] - sm['ok']} würden abgelehnt – keine Importdatei erzeugt.", tag="ok")
        for reason, n in sm["reasons"].most_common(10):
            p(f"    {n:>6}  {reason}", tag="warn")
        p(f"  Zusammenfassung je Produktgruppe: {os.path.basename(out_path)}, Einzelheiten: "
          f"{os.path.basename(rep_path)}", tag="dim")
        return {"articles": sm["total"], "groups": sm["groups"], "mapped": sm["ok"], "tree": None,
                "excluded": sm["total"] - sm["ok"]}
    ncols = ce.write_csv(res["rows"], spec, res["cfg"], out_path)
    rep_path = out_path[:-4] + "_luecken.csv"
    ce.write_report(res["report"], rep_path)
    p(f"Conrad: {len(res['rows'])} Artikel geschrieben ({ncols} Spalten), {res['n_err']} wegen Pflichtfeld-Lücken "
      f"nicht exportiert, {res['n_warn']} mit Warnungen → {os.path.basename(rep_path)}",
      tag="ok" if res["rows"] else "warn")
    reasons = Counter((r[3], r[5]) for r in res["report"] if r[2] == "FEHLER")
    for (code, reason), n in reasons.most_common(8):
        lbl = spec["attributes"].get(code, {}).get("label", code)
        p(f"    {n:>6}  {lbl}: {reason}", tag="warn")
    groups = {r.get("category") for r in res["rows"] if r.get("category")}
    return {"articles": len(res["rows"]), "groups": len(groups), "mapped": len(res["rows"]), "tree": None,
            "excluded": len(res["excluded"])}


def render_kaufland(prof: dict, arts: list, tree, out_path: str, p: Callable) -> dict:
    """Kaufland: Prüfung gegen die Produktdaten-Guideline (Probelauf, keine Importdatei). Schreibt Zusammenfassung + Lückenbericht."""
    import csv as _csv
    from lib import kaufland_rules as kr
    res = kr.run(arts, lambda a: _aid(a, prof), prof.get("mime_root") or "", p)
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = _csv.writer(f, delimiter=";")
        w.writerow(["stufe", "regel", "artikel", "anteil_prozent"])
        order = {"FEHLER": 0, "WARNUNG": 1, "INFO": 2}
        for (lvl, rule), n in sorted(res["per_rule"].items(), key=lambda kv: (order.get(kv[0][0], 9), -kv[1])):
            w.writerow([lvl, rule, n, round(n * 100 / max(res["total"], 1), 1)])
    rep_path = out_path[:-4] + "_luecken.csv"
    from lib.portal_maps import open_report
    f, rep_path = open_report(rep_path)
    with f:
        w = _csv.writer(f, delimiter=";")
        w.writerow(["artikel", "ean", "stufe", "regel", "detail"])
        w.writerows(res["rows"])
    for (lvl, rule), n in sorted(res["per_rule"].items(), key=lambda kv: -kv[1])[:10]:
        if lvl != "INFO":
            p(f"    {n:>6}  {lvl}: {rule}", tag="warn" if lvl == "FEHLER" else "dim")
    p(f"  Zusammenfassung: {os.path.basename(out_path)}, Einzelheiten: {os.path.basename(rep_path)}", tag="dim")
    return {"articles": res["total"], "groups": 0, "mapped": res["ok"], "tree": None, "excluded": res["err"]}


def render_otto(prof: dict, arts: list, tree, out_path: str, p: Callable) -> dict:
    """OTTO: Probelauf – ordnet die eigenen Kategorien per Textvergleich OTTO-Kategorien zu (Bericht channels/otto_auto_mapping.csv)."""
    import config as _cfg
    import csv as _csv
    from collections import Counter
    from lib import conrad_spec as cs, conrad_automap as am, portal_maps as pm
    spec_path = os.path.join(_cfg.BASE_DIR, "channels", "otto_spec.json")
    if not os.path.exists(spec_path):
        raise ValueError("channels/otto_spec.json fehlt – zuerst im Reiter Portale → OTTO 'Spezifikation von OTTO laden'.")
    spec = cs.load_spec(spec_path)
    manual = {k.upper(): v for k, v in pm.category_map(_cfg.BASE_DIR, "otto").items()}
    auto = am.automap(arts, spec, _cfg.BASE_DIR, manual, p)
    rp = am.write_report(auto, os.path.join(_cfg.BASE_DIR, "channels", "otto_auto_mapping.csv"))
    p(f"  Prüfbericht Zuordnung: channels\\{os.path.basename(rp)} – Einträge in der Liste 'Kategorien' überstimmen die Automatik", tag="dim")
    cnt = Counter()
    for v in auto.values():
        cnt[v["status"]] += v["count"]
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = _csv.writer(f, delimiter=";")
        w.writerow(["status", "artikel"])
        for st, n in sorted(cnt.items()):
            w.writerow([st, n])
    tot = sum(cnt.values())
    # Merkmale und Werte: unsere Merkmale gegen die OTTO-Attribute der jeweils zugeordneten Kategoriegruppe
    cat_map = pm.category_map(_cfg.BASE_DIR, "otto")
    sure = {k.upper(): v["group"] for k, v in auto.items() if v["status"] == "SICHER" and v["group"]}

    def category_for(art: dict) -> str:
        path = art.get("kk_path") or []
        c = pm.category_lookup(cat_map, path)                           # Liste im Reiter Portale hat Vorrang
        if c and c != "-":
            return c
        if path and path[-1][0].upper() in sure:
            return sure[path[-1][0].upper()]
        return ""

    try:
        from lib import conrad_featuremap as fmz
        fres = fmz.automap(arts, spec, category_for, {}, {k.lower(): v for k, v in pm.feature_map(_cfg.BASE_DIR, "otto").items()},
                           pm.value_map(_cfg.BASE_DIR, "otto"), p)
        rps = fmz.write_reports(fres, _cfg.BASE_DIR, "otto")
        p("  Prüfberichte: " + ", ".join("channels\\" + os.path.basename(x) for x in rps)
          + " – Einträge in den Listen überstimmen die Automatik", tag="dim")
        fm, vm = fmz.usable(fres, "sure")
    except Exception as exc:
        p(f"OTTO-Merkmale/Werte übersprungen: {exc}", tag="warn")
        fm, vm = {}, {}

    # Umsetzer: OTTO-Produktdaten als Vorschau (nichts wird gesendet)
    import json as _json
    from lib import otto_export as oe, conrad_export as ce
    ocfg = dict(prof.get("otto") or {})
    if prof.get("mime_root"):
        ocfg.setdefault("image_base", prof["mime_root"])
    conv = oe.convert_all(arts, spec, ocfg, category_for, lambda a: _aid(a, prof),
                          {**fm, **{k.lower(): v for k, v in pm.feature_map(_cfg.BASE_DIR, "otto").items()}},
                          {**vm, **pm.value_map(_cfg.BASE_DIR, "otto")}, p)
    prev = os.path.join(_cfg.BASE_DIR, "channels", "otto_vorschau.json")
    with open(prev, "w", encoding="utf-8") as f:
        _json.dump({"hinweis": "VORSCHAU – nichts wurde an OTTO gesendet", "uebertragbar": len(conv["products"]),
                    "geprueft": len(arts), "produkte": conv["products"][:300]}, f, ensure_ascii=False, indent=1)
    ce.write_report(conv["report"], out_path[:-4] + "_luecken.csv")
    try:
        ce.write_report(conv["report"], os.path.join(_cfg.BASE_DIR, "channels", "otto_luecken.csv"))
    except OSError as exc:                                              # z. B. in Excel geöffnet
        p(f"  channels\\otto_luecken.csv nicht schreibbar: {exc}", tag="warn")
    ce.write_probe_summary(conv["outcomes"], out_path)
    n_ok = sum(1 for o in conv["outcomes"] if o[2])
    p(f"OTTO-Umsetzer: {n_ok} von {len(arts)} Artikeln wären übertragbar ({n_ok * 100 // max(len(arts), 1)} %). "
      f"Vorschau: channels\\otto_vorschau.json (erste 300), Lücken: {os.path.basename(out_path[:-4])}_luecken.csv", tag="ok")
    p(f"OTTO-Zuordnung: {tot} Artikel, davon {cnt.get('SICHER', 0)} sicher, {cnt.get('PRÜFEN', 0)} zu prüfen, "
      f"{cnt.get('KEIN TREFFER', 0)} ohne Treffer", tag="ok")
    return {"articles": tot, "groups": len(auto), "mapped": cnt.get("SICHER", 0), "tree": None,
            "excluded": cnt.get("KEIN TREFFER", 0)}


RENDERERS = {
    "bmecat12": ("BMEcat 1.2 (XML)", ".xml", render_bmecat12),
    "conrad":   ("Conrad / Mirakl (CSV)", ".csv", render_conrad),
    "kaufland": ("Kaufland – Prüfung (CSV)", ".csv", render_kaufland),
    "otto":     ("OTTO – Zuordnung (CSV)", ".csv", render_otto),
}


# ── Archiv-Vergleich ─────────────────────────────────────────────────────────

_AID_RE = re.compile(r"<SUPPLIER_AID>(.*?)</SUPPLIER_AID>")
_PRICE_RE = re.compile(r"<PRICE_AMOUNT>(.*?)</PRICE_AMOUNT>")


def _snapshot(path: str) -> dict:
    """{aid: erster Preis} aus einer erzeugten BMEcat-Datei."""
    out = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            aid = None
            for line in f:
                m = _AID_RE.search(line)
                if m:
                    aid = m.group(1)
                    out.setdefault(aid, None)
                    continue
                m = _PRICE_RE.search(line)
                if m and aid and out.get(aid) is None:
                    out[aid] = m.group(1)
    except Exception:
        pass
    return out


def compare_with_previous(prof: dict, new_path: str) -> dict:
    files = [f for f, _ in archive_files(prof) if os.path.abspath(f) != os.path.abspath(new_path)
             and f.endswith(".xml")]
    if not files:
        return {}
    prev = files[0]
    a, b = _snapshot(prev), _snapshot(new_path)
    return {"previous": prev,
            "added": sorted(set(b) - set(a)), "removed": sorted(set(a) - set(b)),
            "price_changed": sorted(k for k in set(a) & set(b) if a[k] != b[k])}


# ── Hauptfunktion ────────────────────────────────────────────────────────────

def generate(prof: dict, progress_cb: Callable = None, file_progress_cb: Callable = None) -> dict:
    import config as _cfg
    p = progress_cb or (lambda m, **kw: None)
    fmt = prof.get("format") or "bmecat12"
    if fmt not in RENDERERS:
        raise ValueError(f"Unbekanntes Format '{fmt}' – verfügbar: {', '.join(RENDERERS)}")
    label, ext, renderer = RENDERERS[fmt]
    p(f"Kundenkatalog '{prof.get('name')}' ({label}) …")

    probe = bool(prof.get("probelauf")) and fmt in ("conrad", "kaufland", "otto")
    if probe:
        prices = probe_prices(_cfg.DB_PATH, prof, p)
    else:
        prices = load_prices(prof, p)
    sources = [s.strip().lower() for s in (prof.get("sources") or "db").split(",") if s.strip()]
    if probe:
        sources = ["db"]
    elif not prof.get("use_obs", True):
        sources = [s for s in sources if s != "obs"]
        p("OBS-Quelle aus: Preislisten-Artikel ohne Treffer in der Artikel-DB werden verworfen.", tag="dim")
    arts, missing = [], list(prices.values())
    if "db" in sources:
        arts, missing = resolve_articles(_cfg.DB_PATH, _cfg.BASE_DIR, prof, prices, p)
        for a in arts:
            a["kk_source"] = "db"
    obs_stats = {}
    if "obs" in sources and missing:
        p(f"OBS-Quelle: {len(missing)} Artikel aus dem ERP laden …")
        try:
            from lib.kundenkatalog_obs import fetch_obs_articles
            obs_arts, obs_stats = fetch_obs_articles(_cfg.CONNECTIONS.get("erp_mysql", {}), missing, progress_cb=p)
        except Exception as exc:
            p(f"OBS-Quelle fehlgeschlagen: {exc}", tag="warn")
            obs_arts = []
        found = {a["kk_nr"] for a in obs_arts}
        for a in obs_arts:
            a["kk_price"] = prices[a["kk_nr"]]
        arts.extend(obs_arts)
        missing = [m for m in missing if m["nr"] not in found]
        p(f"OBS-Quelle: {len(obs_arts)} Artikel übernommen, {len(missing)} bleiben ohne Daten")
    # Normales Shop-Postprocessing für DB-Artikel (Blacklist, Offline-Liste,
    # Zusatz-Features, Maße, Marken, FNAME-Blacklist, Medienregeln, Hook) –
    # Preis kommt aus der Preisliste, Preisregeln/SOC-Preispflicht greifen nicht.
    if prof.get("postprocess", True) and any(a.get("kk_source") == "db" for a in arts):
        from lib.db_postprocess import PostProcessor
        pp = PostProcessor(_cfg.BASE_DIR)
        kept, dropped_bl, dropped_off = [], 0, 0
        for a in arts:
            if a.get("kk_source") != "db":
                kept.append(a)
                continue
            a["_price_rule_applied"] = True
            a.setdefault("online", 1)
            res = pp.process(a)
            if res is None:
                dropped_bl += 1
                continue
            if not res.get("online", 1):
                dropped_off += 1
                continue
            for k in ("kk_price", "kk_path", "kk_path_has_root", "kk_source"):
                res[k] = a.get(k)
            if res.get("catalog_sub_group_id") and res.get("catalog_sub_group_id") != a.get("catalog_sub_group_id"):
                res["kk_path"] = [(res["catalog_sub_group_id"], res["catalog_sub_group_id"])]
                res["kk_path_has_root"] = False
            kept.append(res)
        p(f"Postprocessing: {len(kept)} Artikel, {dropped_bl} per Blacklist/Hook entfernt, "
          f"{dropped_off} per Offline-Liste entfernt")
        arts = kept
    # Dubletten: mehrere Preislisten-Artikel auf derselben SUPPLIER_AID (gleiche
    # A_ARTNR im ERP, oder Nummer + EAN treffen denselben DB-Artikel). BMEcat
    # erlaubt jede ID nur einmal → DB-Treffer vor OBS, dann niedrigster Preis.
    by_aid: dict = {}
    for a in arts:
        by_aid.setdefault(_aid(a, prof), []).append(a)
    dups = {k: v for k, v in by_aid.items() if len(v) > 1}
    if dups:
        keep = []
        for k, lst in by_aid.items():
            lst.sort(key=lambda a: (0 if a.get("kk_source") == "db" else 1, a["kk_price"]["price"]))
            keep.append(lst[0])
        arts = keep
        out_dir_d = export_dir(prof)
        dpath = os.path.join(out_dir_d, f"{_safe_name(prof.get('catalog_id') or prof.get('name'))}_"
                                        f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_dubletten.csv")
        with open(dpath, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["supplier_aid", "A_NR", "A_ARTNR", "preis", "quelle", "uebernommen"])
            for k, lst in dups.items():
                for i, a in enumerate(lst):
                    pr = a["kk_price"]
                    w.writerow([k, pr.get("nr", ""), pr.get("artnr", ""), pr["price"],
                                a.get("kk_source", ""), "ja" if i == 0 else "nein"])
        p(f"{sum(len(v) for v in dups.values())} Preislisten-Artikel auf {len(dups)} doppelten "
          f"Artikelnummern – je Nummer nur einer übernommen → {os.path.basename(dpath)}", tag="warn")
    arts.sort(key=lambda a: _aid(a, prof))
    tree = TreeBuilder(_cfg.BASE_DIR, prof.get("root_code"), p)

    # Artikel ohne Kategorie: Nachschlag im OBS (artikel.A_WGR/A_WGRU → user_catmapping,
    # p_arti → p_wgr → BMECATWGR/OBS-Warengruppe)
    no_path = [a for a in arts if not a.get("kk_path")]
    if no_path and "obs" in sources:
        try:
            from lib.kundenkatalog_obs import lookup_categories
            found_paths = lookup_categories(_cfg.CONNECTIONS.get("erp_mysql", {}),
                                            [a.get("kk_nr") for a in no_path],
                                            set(tree.nodes), progress_cb=p)
            n_ok = 0
            for a in no_path:
                pth = found_paths.get(a.get("kk_nr") or "")
                if pth:
                    a["kk_path"], a["kk_path_has_root"] = pth, False
                    n_ok += 1
            p(f"Kategorie-Nachschlag im OBS: {n_ok} von {len(no_path)} Artikeln zugeordnet")
        except Exception as exc:
            p(f"Kategorie-Nachschlag im OBS übersprungen: {exc}", tag="warn")

    out_dir = export_dir(prof)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    cid = _safe_name(prof.get("catalog_id") or prof.get("name"))
    out_path = os.path.join(out_dir, f"{cid}_{ts}{ext}")
    stats = renderer(prof, arts, tree, out_path, p)
    ts_ = tree.stats
    if stats.get("tree") is not None:
      p(f"Baum: {stats['groups']} Gruppen – {ts_['mapped']} Artikel per Mapping im Zentralshop, "
        f"{ts_['zentralshop']} direkt im Zentralshop, {ts_['hung']} über Lieferantenbaum unter der Wurzel, "
        f"{ts_['db_path']} aus DB-Pfad, {ts_['none']} ohne Kategorie", tag="dim")

    if missing:
        mpath = os.path.join(out_dir, f"{cid}_{ts}_fehlend.csv")
        with open(mpath, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["A_NR", "A_ARTNR", "A_BESTNR1", "A_EAN", "preis"])
            for m in missing:
                w.writerow([m["nr"], m.get("artnr", ""), (m.get("bestnr") or [""])[0], m.get("ean", ""), m["price"]])
        p(f"{len(missing)} Preislisten-Artikel nicht übernommen (nicht in der Artikel-DB"
          f"{' und nicht im OBS' if 'obs' in sources else ', OBS-Quelle aus'}) → {os.path.basename(mpath)}",
          tag="warn")

    no_cat = [a for a in arts if not a.get("kk_group")] if fmt == "bmecat12" else []
    if no_cat:
        npath = os.path.join(out_dir, f"{cid}_{ts}_ohne_kategorie.csv")
        with open(npath, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["supplier_aid", "quelle", "bezeichnung", "obs_wgr", "obs_wgru", "db_lieferant"])
            for a in no_cat:
                w.writerow([_aid(a, prof), a.get("kk_source", ""), a.get("description_short", ""),
                            a.get("obs_wgr", ""), a.get("obs_wgru", ""),
                            a.get("supplier_name", "") if a.get("kk_source") == "db" else ""])
        p(f"{len(no_cat)} Artikel ohne Kategorie → {os.path.basename(npath)} "
          f"(OBS: Warengruppe in user_catmapping ergänzen)", tag="warn")

    diff = compare_with_previous(prof, out_path)
    if diff:
        p(f"Vergleich mit {os.path.basename(diff['previous'])}: {len(diff['added'])} neu, "
          f"{len(diff['removed'])} entfallen, {len(diff['price_changed'])} Preisänderungen")
    size = os.path.getsize(out_path) / 1024 / 1024
    p(f"Kundenkatalog geschrieben: {out_path} ({stats['articles']} Artikel, {size:.1f} MB)", tag="ok")
    reports = sorted(f for f in os.listdir(out_dir) if f.startswith(f"{cid}_{ts}") and f.endswith(".csv")
                     and os.path.join(out_dir, f) != out_path)
    if reports:
        p(f"  Reports im Archivordner {out_dir}: {', '.join(reports)}", tag="dim")

    prof["last_run"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    prof["last_file"] = out_path
    try:
        save_profile(_cfg.BASE_DIR, prof)
    except Exception:
        pass
    stats["obs"] = sum(1 for a in arts if a.get("kk_source") == "obs")
    stats["obs_stats"] = obs_stats
    return {"file": out_path, "missing": len(missing), "diff": diff, **stats}
