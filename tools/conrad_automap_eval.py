#!/usr/bin/env python3
# tools/conrad_automap_eval.py – Genauigkeit der Conrad-Gruppen-Automatik an einem BMEcat-Katalog messen
#
# Ankerkategorien = eigene Blatt-Kategorien, deren Name GENAU dem Blattnamen einer Conrad-Gruppe entspricht (eindeutig).
# Test 1 "Name verborgen": die Automatik sieht nur Oberkategorien, Artikeltitel, Schlagwörter und ECLASS – wie gut
#         findet sie die Gruppe allein aus den Artikeln?   Test 2 "Name sichtbar": wie im echten Lauf.
# Zum Nachjustieren der Gewichte (lib/conrad_automap.py, Klasse Matcher: W_TITLE, W_KW, …) nach neuen Lieferanten.
#   py tools\conrad_automap_eval.py "C:\...\bueroring_merged.xml"
import collections
import html
import os
import re
import sys
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def parse(path):
    ns = "{http://www.bmecat.org/bmecat/1.2/bmecat_new_catalog}"
    nodes, arts, amap = {}, {}, {}
    for _ev, el in ET.iterparse(path, events=("end",)):
        t = el.tag.replace(ns, "")
        if t == "CATALOG_STRUCTURE":
            nodes[el.findtext(ns + "GROUP_ID")] = {"name": el.findtext(ns + "GROUP_NAME") or "", "parent": el.findtext(ns + "PARENT_ID")}
            el.clear()
        elif t == "ARTICLE":
            d = el.find(ns + "ARTICLE_DETAILS")
            ec = ""
            for fg in el.iter(ns + "REFERENCE_FEATURE_GROUP_ID"):
                ec = fg.text or ec
            arts[el.findtext(ns + "SUPPLIER_AID")] = {"title": (d.findtext(ns + "DESCRIPTION_SHORT") or "") if d is not None else "",
                                                       "kw": [k.text for k in d.findall(ns + "KEYWORD") if k.text] if d is not None else [],
                                                       "eclass": ec}
            el.clear()
        elif t == "ARTICLE_TO_CATALOGGROUP_MAP":
            amap.setdefault(el.findtext(ns + "ART_ID"), []).append(el.findtext(ns + "CATALOG_GROUP_ID"))
            el.clear()
    return nodes, arts, amap


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    import config as _cfg
    from lib import conrad_automap as am, conrad_spec as cs
    spec = cs.load_spec(os.path.join(_cfg.BASE_DIR, "channels", "conrad_spec.json"))
    M = am.Matcher(spec)
    leaf = collections.defaultdict(list)
    for g in spec["categories"]:
        leaf[am._fold(re.sub(r"\s*\[[^\]]*\]$", "", g).split("/")[-1]).strip()].append(g)
    print("lese Katalog …")
    nodes, arts, amap = parse(sys.argv[1])

    def npath(g):
        o = []
        while g in nodes:
            o.append(html.unescape(nodes[g]["name"]))
            g = nodes[g]["parent"]
        return list(reversed(o))
    bycat = collections.defaultdict(list)
    for aid, a in arts.items():
        for g in amap.get(aid, [])[:1]:
            bycat[g].append(a)
    anchors = []
    for g, al in bycat.items():
        names = npath(g)
        cand = leaf.get(am._fold(names[-1]).strip()) if names else None
        if len(al) >= 3 and cand and len(cand) == 1:
            anchors.append((names, al, cand[0]))
    print(f"{len(anchors)} Ankerkategorien (Name = Conrad-Blattname, ≥3 Artikel)")
    todo = {g: {"names": npath(g), "titles": [a["title"] for a in al[:40]],
                "kw": collections.Counter(k for a in al for k in a["kw"] if len(k) >= 4)} for g, al in bycat.items()}
    qidf = am._query_idf(todo)
    ecl = am.load_eclass_names(_cfg.BASE_DIR, {a["eclass"] for _n, al, _g in anchors for a in al if a["eclass"]})
    for hidden in (True, False):
        ok1 = ok3 = 0
        for names, al, gold in anchors:
            use = names[:-1] if hidden else names
            parts = [(x, 3.0 if (not hidden and i == len(names) - 1) else 1.0) for i, x in enumerate(use)]
            for e, _ in collections.Counter(a["eclass"] for a in al if a["eclass"]).most_common(3):
                if ecl.get(e.upper()):
                    parts.append((ecl[e.upper()], 2.0))
            titles = [a["title"] for a in al[:40]]
            kwc = collections.Counter(k for a in al for k in a["kw"] if len(k) >= 4 and sum(c.isalpha() for c in k) >= 0.6 * len(k))
            top = kwc.most_common(30)
            mx = top[0][1] if top else 1
            kws = [(k, c / mx) for k, c in top]
            res = M.query(parts, titles, qidf, 10, kws, evidence=" ".join([p for p, _ in parts] + titles + [k for k, _ in kws]))
            gs = [r[0] for r in res]
            ok1 += gs[:1] == [gold]
            ok3 += gold in gs[:3]
        n = len(anchors)
        print(f"Name {'verborgen' if hidden else 'sichtbar '}: Treffer Platz 1: {ok1 * 100 / n:5.1f} %   unter den ersten 3: {ok3 * 100 / n:5.1f} %")


if __name__ == "__main__":
    main()
