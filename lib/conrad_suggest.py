# lib/conrad_suggest.py – Kategorievorschlag für Conrad zu EINEM Artikel (Titel / EAN / eigene Kategorie)
#
# Quellen, stärkste zuerst:
#   1. Conrad-Katalog per EAN (Mirakl P31, nur lesend): bei Conrad schon geführte Artikel nennen ihre Gruppe selbst
#   2. Textvergleich (Titel, Marke, Schlagwörter, eigene Kategorie) gegen alle gültigen Conrad-Produktgruppen
# Ergebnis: bis zu 5 Vorschläge [{"group", "code", "score", "source", "note"}].

import os

_matcher_cache: dict = {}


def _matcher(spec_path: str):
    from lib import conrad_automap as am
    from lib import conrad_spec as cs
    mt = os.path.getmtime(spec_path)
    hit = _matcher_cache.get(spec_path)
    if hit and hit[0] == mt:
        return hit[1], hit[2]
    spec = cs.load_spec(spec_path)
    m = am.Matcher(spec)
    _matcher_cache[spec_path] = (mt, m, spec)
    return m, spec


def suggest(base_dir: str, conn_cfg: dict, title: str = "", brand: str = "", keywords: str = "", category_path: str = "",
            ean: str = "", top: int = 5) -> list:
    from lib import conrad_automap as am
    spec_path = os.path.join(base_dir, "channels", "conrad_spec.json")
    if not os.path.exists(spec_path):
        raise ValueError("channels/conrad_spec.json fehlt – zuerst im Reiter Portale → Conrad "
                         "'Spezifikation von Conrad laden' ausführen.")
    m, spec = _matcher(spec_path)
    codes = spec.get("category_codes") or {}
    out, seen = [], set()

    # 1. Conrad-Katalog per EAN
    ean = "".join(ch for ch in (ean or "") if ch.isdigit())
    if ean and (conn_cfg.get("host") and conn_cfg.get("api_key")):
        try:
            from lib import conrad_ean
            from lib.mirakl_api import MiraklClient
            found = conrad_ean.lookup(MiraklClient(conn_cfg, timeout=30, retries=1), [ean], base_dir, max_calls=1)
            f = found.get(ean) or {}
            inv = {str(c): g for g, c in codes.items()}
            if f.get("code") and inv.get(str(f["code"])):
                g = inv[str(f["code"])]
                out.append({"group": g, "code": str(f["code"]), "score": 1.0, "source": "Conrad-Katalog (EAN)",
                            "note": "Conrad führt diesen Artikel bereits in dieser Gruppe"})
                seen.add(g)
            elif f.get("code"):
                out.append({"group": f.get("label") or str(f["code"]), "code": str(f["code"]), "score": 1.0,
                            "source": "Conrad-Katalog (EAN)",
                            "note": "Gruppe nicht in der geladenen Spezifikation (evtl. veraltet oder gesperrt)"})
        except Exception as exc:
            out.append({"group": "", "code": "", "score": 0.0, "source": "Conrad-Katalog (EAN)",
                        "note": f"Abfrage nicht möglich: {exc}"})
            out = [o for o in out if o["group"] or o["note"]]

    # 2. Textvergleich
    names = [n.strip() for n in (category_path or "").replace(">", "/").split("/") if n.strip()]
    parts = [(n, 3.0 if i == len(names) - 1 else 1.0) for i, n in enumerate(names)]
    texts = [t for t in (title, brand) if t and t.strip()]
    kws = [(k.strip(), 1.0) for k in (keywords or "").replace(";", ",").split(",") if k.strip()]
    if not (parts or texts or kws):
        return out
    ev = " ".join([n for n, _w in parts] + texts + [k for k, _w in kws])
    res = m.query(parts or ([(title, 3.0)] if title else []), texts[:1] if parts else None, None, 10, kws or None, ev)
    best = res[0][1] if res else 0.0
    for g, sc in res:
        if g in seen or sc < max(0.2, best * 0.25):                 # sehr schwache Nachzügler weglassen
            continue
        seen.add(g)
        out.append({"group": g, "code": str(codes.get(g, "")), "score": round(sc, 3), "source": "Textvergleich",
                    "note": ""})
        if len([o for o in out if o["source"] == "Textvergleich"]) >= top:
            break
    return out[:top + 1]
