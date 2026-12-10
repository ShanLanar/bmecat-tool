# lib/otto_suggest.py – Kategorievorschlag für OTTO zu EINEM Artikel (Titel / Marke / Schlagwörter / eigene Kategorie)
# Textvergleich gegen alle OTTO-Kategorien aus channels/otto_spec.json (Spezifikation von OTTO laden).
# Otto hat (laut Doku) keine Abfrage "in welcher Kategorie steht diese EAN" – daher nur Textvergleich.
# Ergebnis: bis zu 5 Vorschläge [{"group", "code", "score", "source", "note"}]; group = "Gruppe / Kategorie",
# code = Kategoriename, wie er beim Produkt-Upload (category) stehen muss.

import os

_cache: dict = {}


def _matcher(spec_path: str):
    from lib import conrad_automap as am
    from lib import conrad_spec as cs
    mt = os.path.getmtime(spec_path)
    hit = _cache.get(spec_path)
    if hit and hit[0] == mt:
        return hit[1], hit[2]
    spec = cs.load_spec(spec_path)
    m = am.Matcher(spec)
    _cache[spec_path] = (mt, m, spec)
    return m, spec


def suggest(base_dir: str, title: str = "", brand: str = "", keywords: str = "", category_path: str = "", top: int = 5) -> list:
    spec_path = os.path.join(base_dir, "channels", "otto_spec.json")
    if not os.path.exists(spec_path):
        raise ValueError("channels/otto_spec.json fehlt – zuerst im Reiter Portale → OTTO "
                         "'Spezifikation von OTTO laden' ausführen.")
    m, spec = _matcher(spec_path)
    codes = spec.get("category_codes") or {}
    names = [n.strip() for n in (category_path or "").replace(">", "/").split("/") if n.strip()]
    parts = [(n, 3.0 if i == len(names) - 1 else 1.0) for i, n in enumerate(names)]
    texts = [t for t in (title, brand) if t and t.strip()]
    kws = [(k.strip(), 1.0) for k in (keywords or "").replace(";", ",").split(",") if k.strip()]
    if not (parts or texts or kws):
        return []
    ev = " ".join([n for n, _w in parts] + texts + [k for k, _w in kws])
    res = m.query(parts or ([(title, 3.0)] if title else []), texts[:1] if parts else None, None, 10, kws or None, ev)
    best = res[0][1] if res else 0.0
    out = []
    for g, sc in res:
        if sc < max(0.2, best * 0.25):
            continue
        out.append({"group": g, "code": str(codes.get(g, "")), "score": round(sc, 3), "source": "Textvergleich", "note": ""})
        if len(out) >= top:
            break
    return out
