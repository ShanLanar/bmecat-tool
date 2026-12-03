# lib/conrad_automap.py – automatische Zuordnung eigener Kategorien → Conrad-Produktgruppen
#
# Idee: Jede eigene Kategorie (Blatt im Kundenkatalog-Baum, ersatzweise ECLASS-Gruppe) wird über
# Text mit den 4.603 Conrad-Produktgruppen verglichen:
#   Kategorie-Text:  Pfadnamen (Blatt stark gewichtet) + ECLASS-Klartext + Titel von Beispielartikeln
#   Gruppen-Text:    Pfad der Produktgruppe (Blattname stark, Obergruppen schwach)
# Verglichen wird per TF-IDF-Cosinus über ganze Wörter UND Zeichen-4-Gramme, damit Zusammensetzungen
# ("Briefumschläge" ↔ "Umschläge", "Kugelschreiberminen" ↔ "Kugelschreiber") greifen.
#
# Ergebnis je Kategorie: bester Treffer, Punktzahl, Abstand zum Zweitbesten, Alternativen und eine
# Einstufung  SICHER (wird automatisch genutzt) / PRÜFEN (wird genutzt, steht aber im Prüfbericht) /
# KEIN TREFFER (Artikel bleiben ohne Gruppe).
# Manuelle Einträge in channel_category_mapping.csv haben immer Vorrang und werden nie überschrieben.

import csv
import math
import os
import re
from collections import Counter, defaultdict

_STOP = {"und", "fur", "mit", "von", "der", "die", "das", "den", "dem", "ein", "eine", "im", "in", "zu", "zum",
         "zur", "aus", "auf", "an", "bei", "als", "oder", "sonstige", "sonstiges", "sonstig", "diverse",
         "div", "inkl", "ca", "stuck", "stk", "set", "st", "x", "cm", "mm", "m", "ml", "g", "kg", "l", "pcs"}


def _fold(s: str) -> str:
    s = (s or "").lower()
    for a, b in (("ä", "a"), ("ö", "o"), ("ü", "u"), ("ß", "ss"), ("é", "e"), ("è", "e")):
        s = s.replace(a, b)
    return s


def tokens(s: str) -> list:
    return [t for t in re.findall(r"[a-z]{3,}", _fold(s)) if t not in _STOP]


def _stem(t: str) -> str:
    """Grobe Endungsbereinigung (Mehrzahl): umschlage→umschlag, ordner→ordner."""
    for suf in ("en", "er", "e", "n", "s"):
        if len(t) > len(suf) + 3 and t.endswith(suf):
            return t[:-len(suf)]
    return t


def _grams(t: str) -> list:
    w = "#" + t + "#"
    return [w[i:i + 4] for i in range(len(w) - 3)]


def _vector(parts: list) -> Counter:
    """parts = [(text, gewicht)] → Merkmalsvektor (Wörter 'w:' und 4-Gramme 'g:')."""
    v: Counter = Counter()
    for text, weight in parts:
        for t in tokens(text):
            st = _stem(t)
            v["w:" + st] += weight
            for g in _grams(st):
                v["g:" + g] += weight * 0.35
    return v


class Matcher:
    def __init__(self, spec: dict):
        self.groups = list(spec.get("categories", {}))
        self.codes = spec.get("category_codes", {})
        docs = []
        for g in self.groups:
            base = re.sub(r"\s*\[[^\]]*\]$", "", g)
            labels = base.split("/")
            parts = [(lab, (3.0 if i == len(labels) - 1 else (1.0 if i else 0.4))) for i, lab in enumerate(labels)]
            docs.append(_vector(parts))
        n = len(docs)
        df: Counter = Counter()
        for d in docs:
            df.update(d.keys())
        self.idf = {k: math.log(1 + n / (1 + c)) for k, c in df.items()}
        self.docs = []
        self.index = defaultdict(list)
        for i, d in enumerate(docs):
            w = {k: v * self.idf[k] for k, v in d.items()}
            norm = math.sqrt(sum(x * x for x in w.values())) or 1.0
            w = {k: x / norm for k, x in w.items()}
            self.docs.append(w)
            for k in w:
                self.index[k].append(i)
        self.leaf_tokens = [set(_stem(t) for t in tokens(re.sub(r"\s*\[[^\]]*\]$", "", g).split("/")[-1]))
                            for g in self.groups]

    def query(self, parts: list, top: int = 5) -> list:
        """[(gruppe, score)] absteigend."""
        q = _vector(parts)
        w = {k: v * self.idf.get(k, 0.0) for k, v in q.items() if k in self.idf}
        norm = math.sqrt(sum(x * x for x in w.values())) or 1.0
        scores: dict = defaultdict(float)
        for k, x in w.items():
            for i in self.index[k]:
                scores[i] += (x / norm) * self.docs[i][k]
        qtok = {_stem(t) for text, wt in parts if wt >= 2 for t in tokens(text)}
        for i in list(scores):
            if qtok & self.leaf_tokens[i]:            # Blattname enthält ein Hauptwort der Kategorie
                scores[i] += 0.08
        best = sorted(scores.items(), key=lambda kv: -kv[1])[:top]
        return [(self.groups[i], round(s, 3)) for i, s in best]


def classify(res: list, sure: float = 0.45, margin: float = 0.06, minimum: float = 0.28) -> str:
    if not res or res[0][1] < minimum:
        return "KEIN TREFFER"
    second = res[1][1] if len(res) > 1 else 0.0
    if res[0][1] >= sure and res[0][1] - second >= margin:
        return "SICHER"
    return "PRÜFEN"


# ── Kategorien aus Artikeln sammeln ──────────────────────────────────────────

def collect_categories(arts: list, eclass_names: dict = None, max_titles: int = 40) -> dict:
    """
    {schlüssel: {"code", "names": [Pfadnamen], "titles": [...], "eclass": Counter, "count": n}}
    Schlüssel = Code des Blatts im Kundenkatalog-Pfad (kk_path), sonst 'ECLASS:<id>'.
    """
    cats: dict = {}
    for a in arts:
        path = a.get("kk_path") or []
        if path:
            code = path[-1][0]
            names = [n for _c, n in path]
        else:
            ec = (a.get("reference_feature_group_id") or "").strip()
            if not ec:
                continue
            code, names = "ECLASS:" + ec, []
        c = cats.setdefault(code, {"code": code, "names": names, "titles": [], "eclass": Counter(), "count": 0})
        c["count"] += 1
        ec = (a.get("reference_feature_group_id") or "").strip()
        if ec:
            c["eclass"][ec] += 1
        if len(c["titles"]) < max_titles:
            t = (a.get("description_short") or "").strip()
            if t:
                c["titles"].append(t)
    return cats


def suggest_for(matcher: Matcher, cat: dict, eclass_names: dict = None) -> list:
    parts = []
    names = cat["names"]
    for i, n in enumerate(names):
        parts.append((n, 3.0 if i == len(names) - 1 else 1.0))
    if eclass_names:
        for ec, _n in cat["eclass"].most_common(3):
            nm = eclass_names.get(ec.upper())
            if nm:
                parts.append((nm, 2.0))
    titles = cat["titles"]
    if titles:
        wt = 2.0 / math.sqrt(len(titles))
        parts.extend((t, wt) for t in titles)
    return matcher.query(parts) if parts else []


def load_eclass_names(base_dir: str, wanted: set) -> dict:
    """Klartextnamen aus eclass_catalog.csv (nur die benötigten IDs)."""
    path = os.path.join(base_dir, "eclass_catalog.csv")
    out: dict = {}
    if not wanted or not os.path.exists(path):
        return out
    want = {w.upper() for w in wanted}
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f, delimiter=";"):
            c = (row.get("code") or "").upper()
            if c in want and c not in out:
                out[c] = row.get("name_de") or ""
    return out


def automap(arts: list, spec: dict, base_dir: str, manual: dict, progress_cb=None) -> dict:
    """
    Liefert {schlüssel: {"group", "score", "status", "alternatives", "count", "names"}} für alle Kategorien
    ohne manuelle Zuordnung. manual = {schlüssel_upper: gruppe} (nicht-leere Einträge des Mappings).
    """
    p = progress_cb or (lambda m, **kw: None)
    cats = collect_categories(arts)
    todo = {k: c for k, c in cats.items() if not manual.get(k.upper())}
    ecl = load_eclass_names(base_dir, {e for c in todo.values() for e in c["eclass"]})
    matcher = Matcher(spec)
    out = {}
    for k, c in todo.items():
        res = suggest_for(matcher, c, ecl)
        st = classify(res)
        out[k] = {"group": res[0][0] if res and st != "KEIN TREFFER" else "", "score": res[0][1] if res else 0.0,
                  "status": st, "alternatives": res[1:4], "count": c["count"],
                  "names": " / ".join(c["names"]) or ("ECLASS " + ", ".join(e for e, _ in c["eclass"].most_common(2)))}
    p(f"Automatik: {len(cats)} Kategorien, {len(cats) - len(todo)} manuell zugeordnet, {len(todo)} automatisch "
      f"({sum(1 for v in out.values() if v['status'] == 'SICHER')} sicher, "
      f"{sum(1 for v in out.values() if v['status'] == 'PRÜFEN')} prüfen, "
      f"{sum(1 for v in out.values() if v['status'] == 'KEIN TREFFER')} ohne Treffer)")
    return out


def write_report(result: dict, path: str):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["status", "artikel", "kategorie", "code", "conrad_gruppe", "score",
                    "alternative_1", "score_1", "alternative_2", "score_2", "alternative_3", "score_3"])
        order = {"PRÜFEN": 0, "KEIN TREFFER": 1, "SICHER": 2}
        for k, v in sorted(result.items(), key=lambda kv: (order.get(kv[1]["status"], 9), -kv[1]["count"])):
            alt = list(v["alternatives"]) + [("", "")] * 3
            w.writerow([v["status"], v["count"], v["names"], k, v["group"], v["score"],
                        alt[0][0], alt[0][1], alt[1][0], alt[1][1], alt[2][0], alt[2][1]])
