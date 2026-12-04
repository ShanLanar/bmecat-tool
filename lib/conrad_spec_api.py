# lib/conrad_spec_api.py – Conrad-Spezifikation direkt aus der Mirakl-API bauen
#
# Ersetzt das Einlesen von Vorlagen (max. ~100 Produktgruppen je Download) durch die
# vollständige Abfrage:
#   H11   GET /api/hierarchies          Kategoriebaum (code, label, parent_code, level)
#   PM11  GET /api/products/attributes  Attribute mit Anforderungsstufe je Hierarchie
#                                       (requirement_level: REQUIRED/RECOMMENDED/OPTIONAL/DISABLED)
#   VL11  GET /api/values_lists         Wertelisten (code, label, values[code,label])
#
# Ergebnis hat dasselbe Format wie lib/conrad_spec.read_template():
#   {"attributes": {code: {...}}, "categories": {produktgruppe: {"required","recommended","optional"}},
#    "lists": {attributcode: [werte]}, + "category_codes": {produktgruppe: hierarchie-code}}
# Produktgruppe = Etiketten des Pfads, mit "/" verbunden (wie in der Conrad-Vorlage).
#
# Die Feldnamen der Antworten sind tolerant ausgewertet (alternative Namen); weicht ein
# Feld ab, zeigt der Sondierungslauf (tools/conrad_api_probe.py) die Rohantworten.

import re
from datetime import datetime

from lib.mirakl_api import find_list

_LEVELS = {"REQUIRED": "required", "RECOMMENDED": "recommended", "OPTIONAL": "optional"}


def _s(v) -> str:
    return "" if v is None else str(v).strip()


def parse_hierarchies(data) -> list:
    """[{code, label, parent, level}] aus einer H11-Antwort."""
    out = []
    for h in find_list(data, "hierarchies", "categories", "data"):
        if not isinstance(h, dict):
            continue
        code = _s(h.get("code") or h.get("id"))
        if not code:
            continue
        out.append({"code": code, "label": _s(h.get("label") or h.get("name") or code),
                    "parent": _s(h.get("parent_code") or h.get("parent") or h.get("parent_id")),
                    "level": h.get("level")})
    return out


def _list_code(attr: dict) -> str:
    for key in ("values_list", "type_parameter", "type_parameters"):
        v = attr.get(key)
        if isinstance(v, dict):
            v = v.get("code") or v.get("values_list") or v.get("list") or v.get("value")
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def parse_attributes(data) -> list:
    """[{code, label, description, example, level, hierarchy, list_code, type}] aus einer PM11-Antwort."""
    out = []
    for a in find_list(data, "attributes", "data"):
        if not isinstance(a, dict):
            continue
        code = _s(a.get("code"))
        if not code:
            continue
        lvl = _s(a.get("requirement_level")).upper()
        if not lvl:
            lvl = "REQUIRED" if a.get("required") in (True, "true", "True", 1) else "OPTIONAL"
        out.append({"code": code, "label": _s(a.get("label") or code), "description": _s(a.get("description")),
                    "example": _s(a.get("example")), "level": lvl, "hierarchy": _s(a.get("hierarchy_code")),
                    "list_code": _list_code(a), "type": _s(a.get("type")).upper()})
    return out


def parse_value_lists(data) -> dict:
    """{liste_code: [werte-labels]} aus einer VL11-Antwort."""
    out = {}
    for lst in find_list(data, "values_lists", "data"):
        if not isinstance(lst, dict):
            continue
        code = _s(lst.get("code"))
        vals = []
        for v in lst.get("values") or []:
            if isinstance(v, dict):
                lab = _s(v.get("label") or v.get("code"))
            else:
                lab = _s(v)
            if lab:
                vals.append(lab)
        if code:
            out[code] = vals
    return out


def build_spec(client, progress_cb=None, per_hierarchy: bool = False, limit: int = 0) -> dict:
    p = progress_cb or (lambda m, **kw: None)

    # ── H11: Kategoriebaum ───────────────────────────────────────────────────
    hier = parse_hierarchies(client.get_json("/api/hierarchies"))
    if not hier:
        raise ValueError("Conrad lieferte keinen Kategoriebaum – Sondierungslauf starten: py tools\\conrad_api_probe.py")
    by_code = {h["code"]: h for h in hier}
    children = {}
    for h in hier:
        children.setdefault(h["parent"], []).append(h["code"])
    leaves = [h for h in hier if not children.get(h["code"])]
    p(f"Conrad: Kategoriebaum geladen – {len(hier)} Kategorien, davon {len(leaves)} Produktgruppen")

    def path_of(code: str) -> list:
        out, seen = [], set()
        while code and code in by_code and code not in seen:
            seen.add(code)
            out.append(by_code[code])
            code = by_code[code]["parent"]
        return list(reversed(out))

    # ── PM11: Attribute ──────────────────────────────────────────────────────
    attrs_all = parse_attributes(client.get_json("/api/products/attributes"))
    p(f"Conrad: Attribut-Definitionen geladen – {len(attrs_all)} Einträge")
    by_hier: dict = {}
    for a in attrs_all:
        by_hier.setdefault(a["hierarchy"], []).append(a)
    need_per_leaf = per_hierarchy or not attrs_all or (len(by_hier) == 1 and "" in by_hier and len(leaves) > 1
                                                       and not any(a["hierarchy"] for a in attrs_all))
    leaf_attrs: dict = {}
    if need_per_leaf:
        todo = leaves[:limit] if limit else leaves
        p(f"Conrad: Attribute je Produktgruppe laden – {len(todo)} Abfragen …")
        for i, h in enumerate(todo, 1):
            got = None
            for param in ("hierarchy", "hierarchy_code"):
                try:
                    got = parse_attributes(client.get_json("/api/products/attributes", {param: h["code"]}))
                    break
                except Exception:
                    continue
            leaf_attrs[h["code"]] = got or []
            if i % 25 == 0:
                p(f"  … {i}/{len(todo)}", tag="dim")
        leaves = todo
        sigs = {tuple(sorted((x["code"], x["level"]) for x in v)) for v in leaf_attrs.values()}
        if len(todo) > 3 and len(sigs) == 1:
            raise ValueError("PM11 liefert für alle Kategorien dasselbe – der Kategoriefilter wirkt nicht. "
                             "Bitte py tools\\conrad_api_probe.py laufen lassen und 00_zusammenfassung.txt schicken.")

    attributes: dict = {}
    categories: dict = {}
    codes: dict = {}
    # Aussortierte Sammelkategorien ("Do Not Use…") weglassen; gleiche Pfade mehrfach → Code anhängen
    leaves = [h for h in leaves if not path_of(h["code"])[0]["label"].startswith("Do Not Use")]
    for h in leaves:
        pth = path_of(h["code"])
        group = "/".join(x["label"] for x in pth)
        if group in codes:
            group = f"{group} [{h['code']}]"
        codes[group] = h["code"]
        eff: dict = {}                     # attribut-code → (tiefe, stufe) – tiefere Definition gewinnt
        if need_per_leaf:
            src = [(len(pth), a) for a in leaf_attrs.get(h["code"], [])]
        else:
            src = [(0, a) for a in by_hier.get("", [])]
            for depth, node in enumerate(pth, 1):
                src += [(depth, a) for a in by_hier.get(node["code"], [])]
        for depth, a in src:
            attributes.setdefault(a["code"], {"label": a["label"], "description": a["description"],
                                              "example": a["example"], "list": a["list_code"]})
            cur = eff.get(a["code"])
            if cur is None or depth >= cur[0]:
                eff[a["code"]] = (depth, a["level"])
        cat = {"required": [], "recommended": [], "optional": []}
        for code, (_d, lvl) in eff.items():
            key = _LEVELS.get(lvl)
            if key:                          # DISABLED → nicht zulässig
                cat[key].append(code)
        categories[group] = cat
    p(f"Conrad: Spezifikation aufgebaut – {len(categories)} gültige Produktgruppen, {len(attributes)} Attribute")

    # ── VL11: Wertelisten ────────────────────────────────────────────────────
    vl = parse_value_lists(client.get_json("/api/values_lists"))
    lists = {}
    used = {c for d in categories.values() for k in ("required", "recommended") for c in d[k]}
    for code, a in attributes.items():
        lc = a.pop("list", "")
        if lc and lc in vl and code in used:     # Listen nur für Pflicht-/empfohlene Attribute (Größe)
            lists[code] = vl[lc]
        a["n_values"] = len(lists.get(code, []))
    p(f"Conrad: Wertelisten geladen – {len(vl)} Listen, {len(lists)} davon für Pflicht-/empfohlene Attribute übernommen")
    return {"template": "Mirakl-API", "source": "api", "created": datetime.now().isoformat(timespec="seconds"),
            "attributes": attributes, "categories": categories, "lists": lists, "category_codes": codes}


def refresh_spec(base_dir: str, cfg: dict, progress_cb=None) -> dict:
    """Spezifikation von Conrad holen und nach channels/conrad_spec.json schreiben (Vorversion → .bak)."""
    import os
    import shutil
    from lib import conrad_spec as cs
    from lib.mirakl_api import MiraklClient
    path = os.path.join(base_dir, "channels", "conrad_spec.json")
    old = cs.load_spec(path) if os.path.exists(path) else None
    p = progress_cb or (lambda m, **kw: None)
    client = MiraklClient(cfg, timeout=600)
    p(f"Conrad: Spezifikation wird von {client.base} geladen (Produktgruppen, Pflichtfelder, erlaubte Werte) …")
    spec = build_spec(client, progress_cb=progress_cb)
    if os.path.exists(path):
        shutil.copy2(path, path + ".bak")
    cs.save_spec(spec, path)
    p("Conrad: Spezifikation gespeichert – channels\\conrad_spec.json")
    diff = cs.diff_specs(old, spec) if old else {}
    return {"groups": len(spec["categories"]), "attributes": len(spec["attributes"]), "path": path,
            "new_groups": len(diff.get("new_categories", [])), "removed_groups": len(diff.get("removed_categories", [])),
            "newly_required": len(diff.get("newly_required", {}))}
