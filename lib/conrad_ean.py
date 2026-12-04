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
CACHE_DAYS = 30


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


def _category_of(prod: dict) -> tuple:
    """(code, label) – Feldnamen tolerant: category_code | category{code,label} | categories[0]."""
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


def lookup(client, eans: list, base_dir: str, max_calls: int = 300, progress_cb=None) -> dict:
    """{ean: {"code","label"} oder {} wenn bei Conrad unbekannt}. Fragt nur, was nicht im Cache steht."""
    p = progress_cb or (lambda m, **kw: None)
    cache = load_cache(base_dir)
    now = time.time()
    todo = [e for e in dict.fromkeys(eans)
            if e not in cache or now - cache[e].get("t", 0) > CACHE_DAYS * 86400]
    calls = 0
    for i in range(0, len(todo), BATCH):
        if calls >= max_calls:
            p(f"Conrad-Katalog: Abfragegrenze ({max_calls} Aufrufe) erreicht – Rest beim nächsten Lauf", tag="dim")
            break
        chunk = todo[i:i + BATCH]
        try:
            data = client.get_json("/api/products", {"product_references": ",".join(f"EAN|{e}" for e in chunk)})
        except MiraklError as exc:
            if exc.status in (401, 403, 404):
                raise MiraklError(f"Conrad-Katalogabfrage nicht möglich (HTTP {exc.status}): {exc}", exc.status)
            p(f"Conrad-Katalog: Abfrage fehlgeschlagen ({exc}) – übersprungen", tag="warn")
            continue
        calls += 1
        found = {}
        for prod in find_list(data, "products"):
            if not isinstance(prod, dict):
                continue
            code, label = _category_of(prod)
            for e in _eans_of(prod):
                found[e] = {"code": code, "label": label}
        for e in chunk:
            cache[e] = {**(found.get(e) or {}), "t": now}
        if calls % 10 == 0:
            p(f"Conrad-Katalog: {calls} Abfragen, {sum(1 for e in todo[:i + BATCH] if cache.get(e, {}).get('code'))} Treffer …",
              tag="dim")
            save_cache(base_dir, cache)
    save_cache(base_dir, cache)
    return {e: ({"code": cache[e].get("code", ""), "label": cache[e].get("label", "")} if cache.get(e, {}).get("code") else {})
            for e in dict.fromkeys(eans) if e in cache}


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


def refine(auto: dict, arts: list, spec: dict, base_dir: str, conn_cfg: dict, max_calls: int = 300,
           per_cat: int = 12, progress_cb=None) -> dict:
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
    for k, v in votes.items():
        a = auto[k]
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
    hit_eans = sum(1 for e in found.values() if e)
    p(f"Conrad-Katalog (EAN): {hit_eans} von {len(found)} EANs bei Conrad bekannt – {new} Kategorien neu/sicher, "
      f"{over} Textvergleich-Treffer korrigiert, {weak} schwache Hinweise", tag="ok")
    return {"asked": len(found), "known": hit_eans, "new": new, "overridden": over, "weak": weak}
