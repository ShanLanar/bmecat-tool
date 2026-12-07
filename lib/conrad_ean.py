# lib/conrad_ean.py – Conrad-Katalog per EAN abfragen: in welcher Gruppe liegt dieser Artikel bei Conrad?
#
# Mirakl P31 (GET /api/products?product_references=EAN|<ean>,…) liefert zu bekannten Produkten die Conrad-Kategorie.
# Das ist die stärkste Evidenz für die Gruppen-Zuordnung: gleicher Artikel (EAN), tatsächliche Conrad-Gruppe.
# Nur lesend. Treffer werden in channels/conrad_ean_cache.json zwischengespeichert (auch "unbekannt"),
# damit spätere Läufe nicht erneut fragen.

import json
import os
import time
from collections import Counter

from lib.mirakl_api import MiraklError, find_list

BATCH = 50
CACHE_DAYS = 30            # Treffer
CACHE_DAYS_UNKNOWN = 3     # "bei Conrad unbekannt" gilt nur kurz (Format-/Katalogänderungen, neue Händler-Angebote)
CACHE_VERSION = 2          # erhöhen, wenn sich die Art der Abfrage ändert: ältere Zwischenspeicher-Einträge werden ignoriert
LAST_ERROR: dict = {}             # Diagnose: zuletzt fehlgeschlagene Abfrage
LAST_RESPONSE: dict = {}          # Diagnose: Status/Schlüssel/Anzahl der zuletzt beantworteten Abfrage


def _cache_path(base_dir: str) -> str:
    return os.path.join(base_dir, "channels", "conrad_ean_cache.json")


def load_cache(base_dir: str) -> dict:
    try:
        with open(_cache_path(base_dir), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_cache(base_dir: str, cache: dict):
    p = _cache_path(base_dir)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False)
    os.replace(tmp, p)


def _scan_category(prod: dict) -> tuple:
    """Letzter Ausweg: irgendein Feld, dessen Name nach Kategorie/Hierarchie klingt."""
    for k, v in prod.items():
        if not any(w in k.lower() for w in ("categor", "hierarch")):
            continue
        if isinstance(v, str) and v.strip():
            return v.strip(), ""
        if isinstance(v, dict):
            code = v.get("code") or v.get("id") or v.get("category_code")
            if code:
                return str(code), str(v.get("label") or v.get("name") or "")
        if isinstance(v, list) and v:
            x = v[0]
            if isinstance(x, dict):
                code = x.get("code") or x.get("id")
                if code:
                    return str(code), str(x.get("label") or x.get("name") or "")
            elif isinstance(x, (str, int)):
                return str(x), ""
    return "", ""


def _category_of(prod: dict) -> tuple:
    """(code, label) – Feldnamen tolerant: category_code | category{code,label} | categories[0] | beliebiges Kategorie-Feld."""
    code, label = _category_of_known(prod)
    return (code, label) if code else _scan_category(prod)


def _category_of_known(prod: dict) -> tuple:
    cat = prod.get("category")
    if isinstance(cat, dict):
        return str(cat.get("code") or ""), str(cat.get("label") or "")
    code = prod.get("category_code") or prod.get("hierarchy_code") or ""
    label = prod.get("category_label") or ""
    if not code and isinstance(prod.get("categories"), list) and prod["categories"]:
        c0 = prod["categories"][0]
        if isinstance(c0, dict):
            code, label = c0.get("code") or "", c0.get("label") or ""
    return str(code or ""), str(label or "")


def _eans_of(prod: dict) -> list:
    out = []
    for r in prod.get("product_references") or prod.get("references") or []:
        if isinstance(r, dict) and str(r.get("reference_type") or r.get("type") or "").upper() in ("EAN", "GTIN"):
            out.append(str(r.get("reference") or r.get("value") or "").strip())
    return [x for x in out if x]


def lookup(client, eans: list, base_dir: str, max_calls: int = 300, progress_cb=None, use_cache: bool = True) -> dict:
    """{ean: {"code","label"} oder {} wenn bei Conrad unbekannt}. Fragt nur, was nicht im Cache steht
    (use_cache=False: immer frisch fragen und den Zwischenspeicher aktualisieren)."""
    p = progress_cb or (lambda m, **kw: None)
    cache = load_cache(base_dir)
    now = time.time()
    def _fresh(e):
        v = cache.get(e)
        if not v or v.get("v") != CACHE_VERSION:
            return False
        days = CACHE_DAYS if (v.get("code") or v.get("seen")) else CACHE_DAYS_UNKNOWN
        return now - v.get("t", 0) <= days * 86400
    todo = [e for e in dict.fromkeys(eans) if not use_cache or not _fresh(e)]
    calls = 0
    total_calls = min((len(todo) + BATCH - 1) // BATCH, max_calls)
    if total_calls:
        p(f"Conrad-Katalog: {len(todo)} EANs noch nicht im Zwischenspeicher – {total_calls} Abfragen …", tag="dim")
    for i in range(0, len(todo), BATCH):
        if calls >= max_calls:
            p(f"Conrad-Katalog: Abfragegrenze ({max_calls} Aufrufe) erreicht – Rest beim nächsten Lauf", tag="dim")
            break
        chunk = todo[i:i + BATCH]
        try:
            data = client.get_json("/api/products", {"product_references": ",".join(f"EAN|{e}" for e in chunk)})
        except MiraklError as exc:
            LAST_ERROR.update({"status": exc.status, "text": str(exc)[:300]})
            if exc.status in (401, 403, 404):
                raise MiraklError(f"Conrad-Katalogabfrage nicht möglich (HTTP {exc.status}): {exc}", exc.status)
            p(f"Conrad-Katalog: Abfrage fehlgeschlagen ({exc}) – übersprungen", tag="warn")
            continue
        calls += 1
        found = {}
        plist = find_list(data, "products")
        first = plist[0] if plist and isinstance(plist[0], dict) else {}
        LAST_RESPONSE.update({"keys": list(data)[:8] if isinstance(data, dict) else [], "n": len(plist),
                              "product_keys": sorted(first)[:40],
                              "sample": {k: v for k, v in first.items() if k in (
                                  "product_sku", "category", "category_code", "product_references", "product_title")}})
        for prod in plist:
            if not isinstance(prod, dict):
                continue
            code, label = _category_of(prod)
            for e in _eans_of(prod):
                found[e] = {"code": code, "label": label, "seen": True}
        for e in chunk:
            cache[e] = {**(found.get(e) or {}), "t": now, "v": CACHE_VERSION}
        if calls % 5 == 0 or calls == total_calls:
            p(f"Conrad-Katalog: Abfrage {calls} von {total_calls} – "
              f"{sum(1 for e in todo[:i + BATCH] if cache.get(e, {}).get('code'))} Treffer bisher", tag="dim")
        if calls % 10 == 0:
            save_cache(base_dir, cache)
    save_cache(base_dir, cache)
    return {e: ({"code": cache[e].get("code", ""), "label": cache[e].get("label", ""), "seen": bool(cache[e].get("seen"))}
                if (cache.get(e, {}).get("code") or cache.get(e, {}).get("seen")) else {})
            for e in dict.fromkeys(eans) if e in cache and cache[e].get("v") == CACHE_VERSION}


def vote(auto: dict, cats: dict, spec: dict, found: dict, min_hits: int = 2, min_share: float = 0.6) -> dict:
    """Ergebnis je Kategorie-Schlüssel: {"group","hits","of","share"} nur, wenn die Conrad-Gruppe eindeutig und
    in der Spezifikation bekannt ist."""
    inv = {}
    for g, code in (spec.get("category_codes") or {}).items():
        inv.setdefault(str(code), g)
    out = {}
    for k, c in cats.items():
        eans = c.get("eans") or []
        hits = [found[e]["code"] for e in eans if found.get(e, {}).get("code")]
        if not hits:
            continue
        cnt = Counter(hits)
        code, n = cnt.most_common(1)[0]
        grp = inv.get(code)
        if grp and n >= min_hits and n / len(hits) >= min_share:
            out[k] = {"group": grp, "hits": n, "of": len(eans), "share": round(n / len(hits), 2)}
        elif grp and len(hits) == 1 and n == 1:
            out[k] = {"group": grp, "hits": 1, "of": len(eans), "share": 1.0, "weak": True}
    return out


def cache_stats(base_dir: str) -> dict:
    """{'geprueft': n, 'bekannt': n} aus dem Zwischenspeicher – zeigt, ob der EAN-Abgleich schon gelaufen ist."""
    c = load_cache(base_dir)
    cur = {k: v for k, v in c.items() if v.get("v") == CACHE_VERSION}
    return {"geprueft": len(cur), "bekannt": sum(1 for v in cur.values() if v.get("code"))}


def refine(auto: dict, arts: list, spec: dict, base_dir: str, conn_cfg: dict, max_calls: int = 300,
           per_cat: int = 8, progress_cb=None) -> dict:
    """Ergänzt die Automatik-Ergebnisse um Treffer aus dem Conrad-Katalog (EAN). Verändert `auto` direkt.
    Reihenfolge: unsichere Kategorien zuerst (nach Artikelzahl), dann sichere (Gegenprobe)."""
    from lib import conrad_automap as am
    from lib.mirakl_api import MiraklClient
    p = progress_cb or (lambda m, **kw: None)
    cats = {k: c for k, c in am.collect_categories(arts).items() if k in auto}
    order = sorted(cats, key=lambda k: (auto[k]["status"] == "SICHER", -cats[k]["count"]))
    eans = []
    for k in order:
        eans.extend(cats[k]["eans"][:per_cat])
        if len(eans) >= max_calls * BATCH:
            break
    if not eans:
        p("Conrad-Katalog (EAN): keine Artikel mit gültiger EAN", tag="dim")
        return {"asked": 0}
    client = MiraklClient(conn_cfg, timeout=60, retries=1)
    p(f"Conrad-Katalog (EAN): {len(set(eans))} EANs aus {len(order)} Kategorien abfragen (nur lesend, Zwischenspeicher aktiv) …")
    for k in cats:
        cats[k]["eans"] = cats[k]["eans"][:per_cat]
    found = lookup(client, eans, base_dir, max_calls=max_calls, progress_cb=p)
    votes = vote(auto, cats, spec, found)
    new = over = weak = 0
    for k, a in auto.items():
        a.setdefault("text_group", a["group"])             # Ergebnis des Textvergleichs, vor der Katalog-Korrektur
        a.setdefault("text_status", a["status"])
    for k, v in votes.items():
        a = auto[k]
        a["catalog"] = v
        src = f"Conrad-Katalog (EAN {v['hits']}/{v['of']})"
        if v.get("weak"):
            if not a["group"]:
                a.update(group=v["group"], status="PRÜFEN", quelle=src + " – nur 1 Treffer", score=max(a["score"], 0.5))
                weak += 1
            continue
        if a["group"] and a["group"] != v["group"]:
            over += 1
        elif not a["group"] or a["status"] != "SICHER":
            new += 1
        a.update(group=v["group"], status="SICHER", quelle=src, score=max(a["score"], 1.0))
    for k, c in cats.items():
        eans_k = c["eans"]
        asked = [e for e in eans_k if e in found]
        if not eans_k:
            auto[k].setdefault("ean_info", "keine EAN")
        elif not asked:
            auto[k]["ean_info"] = "nicht abgefragt"
        else:
            known = sum(1 for e in asked if found[e].get("code"))
            seen = sum(1 for e in asked if found[e].get("seen") and not found[e].get("code"))
            if known:
                auto[k]["ean_info"] = f"{known}/{len(asked)} bei Conrad bekannt"
            elif seen:
                auto[k]["ean_info"] = f"{seen}/{len(asked)} bekannt, ohne Gruppe"
            else:
                auto[k]["ean_info"] = f"0/{len(asked)} unbekannt"
    hit_eans = sum(1 for e in found.values() if e.get("code"))
    seen_eans = sum(1 for e in found.values() if e.get("seen"))
    if seen_eans and not hit_eans:
        p(f"Conrad-Katalog (EAN): {seen_eans} Artikel bei Conrad bekannt, aber die Antwort enthält keine erkennbare Gruppe. "
          f"Felder eines Produkts: {LAST_RESPONSE.get('product_keys')}", tag="warn")
    if LAST_ERROR and not found:
        p(f"Conrad-Katalog (EAN): Abfragen fehlgeschlagen – {LAST_ERROR}", tag="warn")
    if not hit_eans and LAST_RESPONSE:
        p(f"Conrad-Katalog (EAN): keine Treffer. Letzte Antwort: Schlüssel {LAST_RESPONSE.get('keys')}, "
          f"{LAST_RESPONSE.get('n')} Produkte. Mit 'py tools\\conrad_api_probe.py <EAN>' lässt sich das Format prüfen.", tag="warn")
    p(f"Conrad-Katalog (EAN): {hit_eans} von {len(found)} EANs bei Conrad bekannt – {new} Kategorien neu/sicher, "
      f"{over} Textvergleich-Treffer korrigiert, {weak} schwache Hinweise", tag="ok")
    return {"asked": len(found), "known": hit_eans, "new": new, "overridden": over, "weak": weak}


def comparison(auto: dict) -> dict:
    """Gegenprobe: wie oft stimmt der Textvergleich mit Conrads Katalog überein? (nur Kategorien mit Katalog-Treffer)"""
    rows = [(k, a) for k, a in auto.items() if a.get("catalog") and not a["catalog"].get("weak")]
    agree = [a for _k, a in rows if a.get("text_group") == a["catalog"]["group"]]
    sure = [a for _k, a in rows if a.get("text_status") == "SICHER"]
    sure_ok = [a for a in sure if a.get("text_group") == a["catalog"]["group"]]
    arts = lambda xs: sum(a.get("count", 0) for a in xs)       # noqa: E731
    return {"categories": len(rows), "agree": len(agree), "sure": len(sure), "sure_agree": len(sure_ok),
            "articles": arts([a for _k, a in rows]), "articles_agree": arts(agree),
            "sure_articles": arts(sure), "sure_articles_agree": arts(sure_ok)}


def write_comparison(auto: dict, path: str) -> str:
    import csv
    from lib.portal_maps import open_report
    f, path = open_report(path)
    with f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["übereinstimmung", "artikel", "unsere_kategorie", "code", "textvergleich_status", "textvergleich_gruppe",
                    "conrad_katalog_gruppe", "katalog_treffer", "geprüfte_eans"])
        rows = [(k, a) for k, a in auto.items() if a.get("catalog")]
        rows.sort(key=lambda kv: (kv[1].get("text_group") == kv[1]["catalog"]["group"], -kv[1].get("count", 0)))
        for k, a in rows:
            c = a["catalog"]
            w.writerow(["JA" if a.get("text_group") == c["group"] else "NEIN", a.get("count", 0), a.get("names", ""), k,
                        a.get("text_status", ""), a.get("text_group", ""), c["group"], c["hits"], c["of"]])
    return path
