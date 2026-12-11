# lib/conrad_featuremap.py – automatische Zuordnung eigener Merkmale und Merkmalwerte → Conrad
#
# Merkmale:   jedes eigene Merkmal (FNAME) wird per Textvergleich mit den Attribut-Etiketten der Conrad-
#             Spezifikation verglichen. Zusätzlich zählt, ob das Attribut in den Produktgruppen der Artikel
#             mit diesem Merkmal überhaupt zulässig ist (Abdeckung) – so gewinnt "Herstellerfarbe" nicht
#             in einer Gruppe, die es gar nicht kennt.
# Werte:      für Merkmale, deren Conrad-Attribut eine Werteliste hat, wird jeder vorkommende Wert der
#             passenden Schreibweise der Liste zugeordnet (Rot ↔ rot, "Edelstahl" ↔ "Edelstahl rostfrei" …).
#
# Einstufung wie bei den Kategorien: SICHER / PRÜFEN / KEIN TREFFER. Manuelle Einträge in den Listen
# (Reiter Portale) und die eingebauten Zuordnungen haben immer Vorrang.

import csv
import difflib
import math
import os
import re
from collections import Counter, defaultdict

from lib.conrad_automap import _fold, _stem, _vector, tokens

_SKIP_PREFIX = ("gpsr", "eclass", "etim")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


class AttrMatcher:
    def __init__(self, spec: dict):
        self.attrs = spec["attributes"]
        self.codes = [c for c in self.attrs if not c.endswith("__UNIT")]
        docs = [_vector([(self.attrs[c].get("label", ""), 3.0)]) for c in self.codes]
        n = len(docs)
        df: Counter = Counter()
        for d in docs:
            df.update(d.keys())
        self.idf = {k: math.log(1 + n / (1 + v)) for k, v in df.items()}
        self.docs, self.index = [], defaultdict(list)
        for i, d in enumerate(docs):
            w = {k: v * self.idf[k] for k, v in d.items()}
            nm = math.sqrt(sum(x * x for x in w.values())) or 1.0
            w = {k: x / nm for k, x in w.items()}
            self.docs.append(w)
            for k in w:
                self.index[k].append(i)

    def query(self, name: str, top: int = 8) -> list:
        q = _vector([(name, 3.0)])
        w = {k: v * self.idf.get(k, 0.0) for k, v in q.items() if k in self.idf}
        nm = math.sqrt(sum(x * x for x in w.values())) or 1.0
        sc: dict = defaultdict(float)
        for k, x in w.items():
            for i in self.index[k]:
                sc[i] += (x / nm) * self.docs[i][k]
        best = sorted(sc.items(), key=lambda kv: -kv[1])[:top]
        return [(self.codes[i], round(s, 3)) for i, s in best]


def _applicable(spec: dict, group: str) -> set:
    d = spec["categories"].get(group, {})
    return set(d.get("required", [])) | set(d.get("recommended", [])) | set(d.get("optional", []))


def _tok(s: str) -> list:
    return [_stem(t) for t in tokens(s)]


def _same(a: str, b: str) -> bool:
    return a == b or (len(a) >= 5 and len(b) >= 5 and (a in b or b in a))


def overlap(ours: str, label: str) -> tuple:
    """(c, r): c = Anteil unserer Wörter, die im Conrad-Etikett vorkommen; r = Anteil der Etikett-Wörter, die wir abdecken."""
    q, l = _tok(ours), _tok(re.sub(r"\([^)]*\)", " ", label))      # Klammerzusätze "(metrisch)", "(FR)" zählen nicht
    if not q or not l:
        return 0.0, 0.0
    c = sum(1 for t in q if any(_same(t, x) for x in l)) / len(q)
    r = sum(1 for x in l if any(_same(t, x) for t in q)) / len(l)
    return c, r


_COUNTRY_ATTR = re.compile(r"\((?:nur\s+)?(?:fr|de|at|ch|it|nl|es|pl|cz|uk)\)", re.I)


def classify_feature(score: float, coverage: float, c: float = 1.0, r: float = 1.0, label: str = "") -> str:
    if score < 0.4 or coverage < 0.3 or c < 0.5 or r < 0.34:
        return "KEIN TREFFER"
    if c == 1.0 and r >= 0.67 and score >= 0.6 and coverage >= 0.8 and not _COUNTRY_ATTR.search(label):
        return "SICHER"                          # Länderspezifische Attribute "(FR)", "(nur DE)" nie automatisch sicher
    return "PRÜFEN"


def classify_value(score: float) -> str:
    return "SICHER" if score >= 0.9 else ("PRÜFEN" if score >= 0.85 else "KEIN TREFFER")


# ── Merkmale ─────────────────────────────────────────────────────────────────

def collect(arts: list, category_for) -> dict:
    """{fname_klein: {"name", "count", "groups": Counter, "values": Counter}}"""
    st: dict = {}
    for a in arts:
        grp = None
        for f in a.get("features") or []:
            name = (f.get("fname") or "").strip()
            val = "" if f.get("fvalue") is None else str(f.get("fvalue")).strip()
            if not name or not val or name.lower().startswith(_SKIP_PREFIX):
                continue
            s = st.setdefault(name.lower(), {"name": name, "count": 0, "groups": Counter(), "values": Counter()})
            s["count"] += 1
            if grp is None:
                grp = (category_for(a) or "").strip()
            if grp:
                s["groups"][grp] += 1
            s["values"][val] += 1
    return st


def _core() -> set:
    from lib import conrad_export as ce
    return ce._CORE


def map_features(spec: dict, stats: dict, builtin: dict, manual: dict, matcher: AttrMatcher) -> dict:
    """{fname_klein: {"name","count","status","attr","label","score","coverage","alternatives","example"}}"""
    label_code = {}
    for code, a in spec["attributes"].items():
        label_code.setdefault(_norm(a.get("label", "")), code)
    label_n = Counter(_norm(a.get("label", "")) for a in spec["attributes"].values())
    app_cache: dict = {}
    out = {}
    for key, s in stats.items():
        row = {"name": s["name"], "count": s["count"], "example": next(iter(s["values"]), ""), "alternatives": []}
        if key in manual or key in builtin:
            row.update(status="VORGABE", attr="", label=manual.get(key) or builtin.get(key), score=1.0, coverage=1.0)
            out[key] = row
            continue
        tot = sum(s["groups"].values())

        def coverage(code):
            if not tot:
                return 1.0
            ok = 0
            for g, n in s["groups"].items():
                if g not in app_cache:
                    app_cache[g] = _applicable(spec, g)
                ok += n if code in app_cache[g] else 0
            return ok / tot
        direct = label_code.get(_norm(s["name"]))
        if direct and coverage(direct) >= 0.3:                       # gleicher Name wie ein Conrad-Etikett
            row.update(status="GLEICH", attr=direct, label=spec["attributes"][direct]["label"], score=1.0,
                       coverage=round(coverage(direct), 2))
            out[key] = row
            continue
        cands = []
        for code, sc in matcher.query(s["name"]):
            cov = coverage(code)
            c, r = overlap(s["name"], spec["attributes"][code].get("label", ""))
            cands.append((sc * (0.35 + 0.65 * cov) * (0.4 + 0.6 * c) * (0.6 + 0.4 * r), code, sc, cov, c, r))
        cands.sort(reverse=True)
        if not cands:
            row.update(status="KEIN TREFFER", attr="", label="", score=0.0, coverage=0.0)
        else:
            _w, code, sc, cov, c, r = cands[0]
            lab = spec["attributes"][code]["label"]
            target = lab if label_n[_norm(lab)] == 1 else code        # Etikett mehrdeutig → exakter Code
            st = classify_feature(sc, cov, c, r, lab)
            if st != "KEIN TREFFER" and code in _core():
                st = "KERN"                                           # füllt der Konverter selbst (Marke, EAN, Inhalt …)
            row.update(status=st, attr=code, label=target, score=sc, coverage=round(cov, 2),
                       alternatives=[(x[1], spec["attributes"][x[1]]["label"], round(x[0], 3)) for x in cands[1:4]])
        out[key] = row
    return out


# ── Werte ────────────────────────────────────────────────────────────────────

_SUFFIX = {"farben", "farbe", "farbig", "kappe", "schaft"}


def _nums(s: str) -> tuple:
    s = re.sub(r"\d+\s*%", " ", s)                         # '100 %' ist keine Typzahl
    return tuple(sorted(re.findall(r"\d+(?:[.,]\d+)?", s)))


class ListMatcher:
    def __init__(self, values: list):
        self.values = values
        self.fold = [_fold(v).strip() for v in values]
        self.exact = {f: v for f, v in zip(self.fold, values)}
        self.squash = {re.sub(r"[\s\-_]", "", f): v for f, v in zip(self.fold, values)}
        self.grams = defaultdict(list)
        for i, f in enumerate(self.fold):
            for g in {f[j:j + 3] for j in range(max(1, len(f) - 2))}:
                self.grams[g].append(i)

    def best(self, value: str) -> tuple:
        f = _fold(value).strip()
        if f in self.exact:
            return self.exact[f], 1.0
        if re.sub(r"[\s\-_]", "", f) in self.squash:               # "dunkel blau" = "Dunkelblau"
            return self.squash[re.sub(r"[\s\-_]", "", f)], 1.0
        if re.search(r"[/,;+&]|\bund\b|\boder\b", f):          # Mehrfachwerte nicht raten
            return "", 0.0
        pre = [v for v, lf in zip(self.values, self.fold)
               if len(lf) >= 4 and f.startswith(lf) and (not f[len(lf)].isalpha() or f[len(lf):] in _SUFFIX)]
        if len(pre) == 1:                                        # "silberfarben" → "Silber", "Edelstahl (1.4408)" → "Edelstahl"
            return pre[0], 0.9
        ft = set(re.findall(r"[a-z0-9]+", f))
        sup = [v for v, lf in zip(self.values, self.fold)
               if ft and ft < set(re.findall(r"[a-z0-9]+", lf)) and len(set(re.findall(r"[a-z0-9]+", lf)) - ft) <= 1]
        if len(sup) == 1:                                        # "A4 quer" → "DIN A4 quer", "EN 20345" → "EN ISO 20345"
            return sup[0], 0.88
        nums = _nums(f)
        hits: Counter = Counter()
        for g in {f[j:j + 3] for j in range(max(1, len(f) - 2))}:
            for i in self.grams.get(g, ()):
                hits[i] += 1
        best, bs = "", 0.0
        for i, _n in hits.most_common(25):
            if _nums(self.fold[i]) != nums:                      # andere Zahlen (DIN 374 ≠ EN 374 … 90x140 ≠ 90x60) → kein Treffer
                continue
            s = difflib.SequenceMatcher(None, f, self.fold[i]).ratio()
            if s > bs:
                best, bs = self.values[i], s
        if bs < 0.85:                                            # unscharfe Treffer erst ab 0.85 und nie als sicher
            return "", round(bs, 3)
        return best, min(bs, 0.89)


def map_values(spec: dict, stats: dict, features: dict, manual_values: dict, max_list: int = 3000,
               max_values: int = 1500) -> list:
    """[{"feature","value","count","target","score","status"}] nur für Werte, die nicht schon passen."""
    out = []
    cache: dict = {}
    for key, f in features.items():
        code = f.get("attr")
        if not code and f.get("label"):                              # Vorgabe: Etikett/Code → Attribut
            lab = f["label"]
            code = lab if lab in spec["attributes"] else next(
                (c for c, a in spec["attributes"].items() if _norm(a.get("label", "")) == _norm(lab)), "")
        lst = spec["lists"].get(code or "")
        if not lst or len(lst) > max_list or (code + "__UNIT") in spec["attributes"] or code.endswith("Brandname"):
            continue
        if code not in cache:
            cache[code] = ListMatcher(lst)
        lm = cache[code]
        exact_low = {v.lower() for v in lst}
        for val, n in stats[key]["values"].most_common(max_values):
            if val.lower() in exact_low or (key, val.lower()) in manual_values or ("*", val.lower()) in manual_values:
                continue
            target, sc = lm.best(val)
            out.append({"feature": stats[key]["name"], "value": val, "count": n, "target": target if sc >= 0.85 else "",
                        "score": sc, "status": classify_value(sc)})
    return out


# ── Hauptfunktion + Berichte ─────────────────────────────────────────────────

def automap(arts: list, spec: dict, category_for, builtin: dict, manual_features: dict, manual_values: dict,
            progress_cb=None) -> dict:
    p = progress_cb or (lambda m, **kw: None)
    stats = collect(arts, category_for)
    feats = map_features(spec, stats, builtin, manual_features, AttrMatcher(spec))
    vals = map_values(spec, stats, feats, manual_values)
    cnt = Counter(v["status"] for v in feats.values())
    p(f"Automatik Merkmale: {len(feats)} verschiedene Merkmale – {cnt['GLEICH']} gleicher Name, "
      f"{cnt['KERN']} vom Konverter selbst befüllt, "
      f"{cnt['VORGABE']} voreingestellt/manuell, {cnt['SICHER']} sicher, {cnt['PRÜFEN']} prüfen, "
      f"{cnt['KEIN TREFFER']} ohne Treffer")
    cv = Counter(v["status"] for v in vals)
    p(f"Automatik Werte: {len(vals)} abweichende Werte – {cv['SICHER']} sicher, {cv['PRÜFEN']} prüfen, "
      f"{cv['KEIN TREFFER']} ohne Treffer")
    return {"features": feats, "values": vals}


def write_reports(res: dict, base_dir: str, prefix: str = "conrad"):
    d = os.path.join(base_dir, "channels")
    os.makedirs(d, exist_ok=True)
    order = {"PRÜFEN": 0, "KEIN TREFFER": 1, "SICHER": 2, "KERN": 3, "GLEICH": 4, "VORGABE": 5}
    from lib.portal_maps import open_report
    paths = []
    f, pth = open_report(os.path.join(d, f"{prefix}_auto_merkmale.csv"))
    paths.append(pth)
    with f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["status", "vorkommen", "merkmal", "conrad_ziel", "conrad_code", "score", "abdeckung",
                    "beispielwert", "alternative_1", "alternative_2", "alternative_3"])
        for v in sorted(res["features"].values(), key=lambda x: (order.get(x["status"], 9), -x["count"])):
            alt = [f"{c} ({lab}) {s}" for c, lab, s in v["alternatives"]] + ["", "", ""]
            w.writerow([v["status"], v["count"], v["name"], v["label"], v.get("attr", ""), round(v["score"], 3),
                        v["coverage"], v["example"], alt[0], alt[1], alt[2]])
    f, pth = open_report(os.path.join(d, f"{prefix}_auto_werte.csv"))
    paths.append(pth)
    with f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["status", "vorkommen", "merkmal", "wert", "conrad_wert", "score"])
        for v in sorted(res["values"], key=lambda x: (order.get(x["status"], 9), -x["count"])):
            w.writerow([v["status"], v["count"], v["feature"], v["value"], v["target"], v["score"]])
    return paths


def usable(res: dict, mode: str) -> tuple:
    """(feature_map {fname_klein: ziel}, value_map {(merkmal_klein, wert_klein): neu}) nach Modus on/sure."""
    ok = ("SICHER",) if mode == "sure" else ("SICHER", "PRÜFEN")
    fm = {k: v["label"] for k, v in res["features"].items() if v["status"] in ok and v["label"]}
    vm = {(v["feature"].lower(), v["value"].lower()): v["target"] for v in res["values"]
          if v["status"] in ok and v["target"]}
    return fm, vm
