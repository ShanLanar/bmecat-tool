# lib/manomano_spec.py – ManoMano-Spezifikation (Kategoriebaum + Produktfelder) aus der Partners API
#
#   GET /api/v1/products/categories           Kategoriebaum (id, name, names{de_DE,…}, level, finalNode, children[])
#   GET /api/v2/feeds/fields?type=product     Produktfelder (id, name, datatype, mandatory, variant, accepted_values, …)
# Seit 20.07.2026 liefert die API laut Doku für type=product eine feste Liste von ~35 Stammattributen, unabhängig von der Kategorie.
# Ergebnis im Format von lib/conrad_spec_api.build_spec: {"attributes", "categories", "lists", "category_codes"}; Kategorie = Pfad
# der Namen ("Eisenwaren / Befestigung / Schrauben"), nur Endknoten. Nur lesend.

import os
import shutil


def _s(v) -> str:
    return "" if v is None else str(v).strip()


def _name(n: dict, lang: str = "de_DE") -> str:
    names = n.get("names") or {}
    return _s(names.get(lang) or n.get("name") or names.get("en_GB") or n.get("id"))


def _leaves(nodes: list, path: tuple = ()):
    for n in nodes or []:
        if not isinstance(n, dict):
            continue
        here = path + (_name(n),)
        kids = n.get("children") or []
        if kids and not n.get("finalNode"):
            yield from _leaves(kids, here)
        else:
            yield here, n


def build_spec(tree: list, fields: list, lang: str = "de_DE") -> dict:
    attrs, lists, req, rec = {}, {}, [], []
    for f in fields or []:
        fid = _s(f.get("id"))
        if not fid:
            continue
        label = _s((f.get("names") or {}).get(lang) or f.get("name") or fid)
        attrs[fid] = {"code": fid, "label": label, "description": _s((f.get("descriptions") or {}).get("en_GB") or
                      next(iter((f.get("descriptions") or {}).values()), "")), "type": _s(f.get("datatype")),
                      "variant": bool(f.get("variant")), "contract": _s(f.get("contract_type"))}
        vals = (f.get("localized_accepted_values") or {}).get(lang) or f.get("accepted_values") or []
        if vals:
            lists[fid] = [_s(v) for v in vals if _s(v)]
        (req if f.get("mandatory") else rec).append(fid)
    cats, codes = {}, {}
    for path, n in _leaves(tree):
        key = " / ".join(path)
        if key in cats:
            key += f" [{n.get('id')}]"
        cats[key] = {"required": list(req), "recommended": [], "optional": list(rec)}
        codes[key] = _s(n.get("id"))
    return {"attributes": attrs, "categories": cats, "lists": lists, "category_codes": codes}


def refresh_spec(base_dir: str, cfg: dict, progress_cb=None) -> dict:
    """Spezifikation von ManoMano holen und nach channels/manomano_spec.json schreiben (Vorversion → .bak)."""
    from lib import conrad_spec as cs
    from lib.manomano_api import ManoClient
    p = progress_cb or (lambda m, **kw: None)
    c = ManoClient(cfg, timeout=300)
    p(f"ManoMano: Kategoriebaum wird von {c.base} geladen …")
    d = c.get_json("/api/v1/products/categories")
    tree = d.get("content") if isinstance(d, dict) else d
    p("ManoMano: Produktfelder werden geladen …")
    fields = c.pages("/api/v2/feeds/fields", {"type": "product"}, limit=50)
    spec = build_spec(tree or [], fields)
    path = os.path.join(base_dir, "channels", "manomano_spec.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        shutil.copy2(path, path + ".bak")
    cs.save_spec(spec, path)
    p("ManoMano: Spezifikation gespeichert – channels\\manomano_spec.json")
    return {"categories": len(spec["categories"]), "attributes": len(spec["attributes"]), "path": path}
