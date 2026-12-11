# lib/otto_spec.py – OTTO-Spezifikation (Kategorien, Attribute, erlaubte Werte, Marken) aus der OTTO Market API
#
#   GET /v5/products/categories   Kategoriegruppen: categories[], attributes[{name, relevance, allowedValues,
#                                 recommendedValues, type, unit, multiValue, …}], variationThemes[]
#   GET /v5/products/brands       Marken {id, name, usable}
#
# Ergebnis im selben Format wie lib/conrad_spec_api.build_spec (damit Textabgleich/Automatik wiederverwendbar sind):
#   {"attributes": {name: {...}}, "categories": {"Gruppe / Kategorie": {"required","recommended","optional"}},
#    "lists": {attribut: [werte]}, "category_codes": {"Gruppe / Kategorie": "<Kategoriename für den Upload>"},
#    "brands": [{id, name}]}
# Die Attribute gelten je Kategoriegruppe (nicht je Kategorie). Nur lesend.

import os
import shutil

_LEVEL_WORDS = {"REQUIRED": "required", "MANDATORY": "required", "RECOMMENDED": "recommended"}


def _s(v) -> str:
    return "" if v is None else str(v).strip()


def build_spec(category_groups: list, brands: list = None) -> dict:
    attrs, cats, lists, codes = {}, {}, {}, {}
    for g in category_groups or []:
        gname = _s(g.get("categoryGroup")) or "ohne Gruppe"
        lvl = {"required": [], "recommended": [], "optional": []}
        for a in g.get("attributes") or []:
            name = _s(a.get("name"))
            if not name:
                continue
            level = _LEVEL_WORDS.get(_s(a.get("relevance")).upper(), "optional")
            lvl[level].append(name)
            allowed = [_s(x) for x in (a.get("allowedValues") or a.get("recommendedValues") or []) if _s(x)]
            if allowed:                                   # Vereinigung über alle Gruppen, Reihenfolge der Doku bleibt
                have = lists.setdefault(name, [])
                seen = set(have)
                have.extend(x for x in allowed if x not in seen and not seen.add(x))
            attrs.setdefault(name, {"code": name, "label": name, "description": _s(a.get("description")),
                                    "example": ", ".join(_s(x) for x in (a.get("exampleValues") or [])[:3]),
                                    "type": _s(a.get("type")), "unit": _s(a.get("unit")),
                                    "multi": bool(a.get("multiValue")), "group": _s(a.get("attributeGroup"))})
        for c in g.get("categories") or []:
            c = _s(c)
            if not c:
                continue
            key = f"{gname} / {c}"
            cats[key] = {k: list(v) for k, v in lvl.items()}
            codes[key] = c
    return {"attributes": attrs, "categories": cats, "lists": lists, "category_codes": codes,
            "brands": [{"id": _s(b.get("id")), "name": _s(b.get("name"))} for b in (brands or [])
                       if isinstance(b, dict) and b.get("usable", True) is not False]}


def refresh_spec(base_dir: str, cfg: dict, progress_cb=None) -> dict:
    """Spezifikation von OTTO holen und nach channels/otto_spec.json schreiben (Vorversion → .bak)."""
    from lib import conrad_spec as cs
    from lib.otto_api import OttoClient
    p = progress_cb or (lambda m, **kw: None)
    client = OttoClient(cfg, timeout=300)
    p(f"OTTO: Kategorien und Attribute werden von {client.base} geladen …")
    groups = client.category_groups()
    p(f"OTTO: {len(groups)} Kategoriegruppen – Marken werden geladen …")
    brands = client.brands()
    spec = build_spec(groups, brands)
    path = os.path.join(base_dir, "channels", "otto_spec.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        shutil.copy2(path, path + ".bak")
    cs.save_spec(spec, path)
    p("OTTO: Spezifikation gespeichert – channels\\otto_spec.json")
    return {"groups": len(groups), "categories": len(spec["categories"]), "attributes": len(spec["attributes"]),
            "brands": len(spec["brands"]), "path": path}
