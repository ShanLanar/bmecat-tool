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
import html
import math
import os
import re
from collections import Counter, defaultdict

_STOP = {"und", "fur", "mit", "von", "der", "die", "das", "den", "dem", "ein", "eine", "im", "in", "zu", "zum",
         "zur", "aus", "auf", "an", "bei", "als", "oder", "sonstige", "sonstiges", "sonstig", "diverse", "din", "iso",
         "div", "inkl", "ca", "stuck", "stk", "set", "st", "x", "cm", "mm", "m", "ml", "g", "kg", "l", "pcs"}


def _clean(s: str) -> str:
    """HTML-Entities (&amp; …) auflösen, Whitespace glätten."""
    return re.sub(r"\s+", " ", html.unescape(s or "")).strip()


def _fold(s: str) -> str:
    s = (s or "").lower().replace("ø", " durchmesser ").replace("⌀", " durchmesser ")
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


# Nebenartikel-Wörter im Conrad-Blattnamen: "Serviettenhalter" ist nicht "Servietten". Kommt das Wort in unseren
# Kategorie-/Titel-/Schlagwort-Texten nicht vor, wird der Treffer abgewertet.
_ACC = ("zubehor", "ersatzteil", "halter", "adapter", "spender", "hulle", "stander", "gehause", "reiniger", "aufsatz")


class Matcher:
    # Gewichte der Evidenzquellen (an 51 Ankerkategorien des Büroring-Katalogs geeicht: tools/conrad_automap_eval.py)
    W_TITLE = 0.7        # Artikeltitel
    W_KW = 0.8           # Lieferanten-Schlagwörter
    LEAF_BONUS = 0.08    # Blattname des Conrad-Treffers enthält ein Hauptwort unserer Kategorie
    ACC_PENALTY = 0.6    # Nebenartikel-Wort (Halter, Zubehör …) im Blattnamen, bei uns nicht belegt
    W_KWEXACT = 0.6      # Schlagwort (häufig) = Blattname der Conrad-Gruppe (Wortstämme gleich)
    W_NAMEEXACT = 0.6    # unser Blattname = Blattname der Conrad-Gruppe (gleiche Wortstämme)
    W_TCOV = 0.3         # Anteil unserer Artikeltitel, die den Blattnamen der Conrad-Gruppe enthalten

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
        self.leaf_acc = [{a for a in _ACC if a in _fold(re.sub(r"\s*\[[^\]]*\]$", "", g).split("/")[-1])}
                         for g in self.groups]
        self.leaf_sets = [frozenset(_stem(t) for t in tokens(re.sub(r"\s*\[[^\]]*\]$", "", g).split("/")[-1]))
                          for g in self.groups]
        self.by_leaf = defaultdict(list)
        for i, ls in enumerate(self.leaf_sets):
            if ls:
                self.by_leaf[ls].append(i)
        self.leaf_tokens = [set(_stem(t) for t in tokens(re.sub(r"\s*\[[^\]]*\]$", "", g).split("/")[-1]))
                            for g in self.groups]

    def _cos(self, parts: list, qidf: dict) -> dict:
        q = _vector(parts)
        w = {k: v * self.idf.get(k, 0.0) * qidf.get(k, 1.0) for k, v in q.items() if k in self.idf}
        w = {k: x for k, x in w.items() if x > 0.02}
        norm = math.sqrt(sum(x * x for x in w.values())) or 1.0
        scores: dict = defaultdict(float)
        for k, x in w.items():
            for i in self.index[k]:
                scores[i] += (x / norm) * self.docs[i][k]
        return scores

    def query(self, parts: list, titles: list = None, qidf: dict = None, top: int = 10, keywords: list = None,
              evidence: str = "") -> list:
        """parts = Pfadnamen [(text, gewicht)], titles = Artikeltitel [text]; qidf = Gewicht je Merkmal (generische Wörter klein).
        Ergebnis [(gruppe, score)] absteigend."""
        qidf = qidf or {}
        sp = self._cos(parts, qidf) if parts else {}
        st = self._cos([(t, 1.0) for t in (titles or [])], qidf) if titles else {}
        sk = self._cos(keywords, qidf) if keywords else {}
        scores = defaultdict(float)
        for i, v in sp.items():
            scores[i] += v
        for i, v in st.items():
            scores[i] += self.W_TITLE * v if parts else v
        for i, v in sk.items():                        # Schlagwörter des Lieferanten: kuratierte Suchbegriffe, verlässlich
            scores[i] += self.W_KW * v
        qtok = {_stem(t) for text, wt in parts if wt >= 2 for t in tokens(text)}
        for i in list(scores):
            if qtok & self.leaf_tokens[i]:            # Blattname enthält ein Hauptwort der Kategorie
                scores[i] += self.LEAF_BONUS
        if evidence:
            ev = _fold(evidence)
            for i in list(scores):
                if self.leaf_acc[i] and not any(a in ev for a in self.leaf_acc[i]):
                    scores[i] *= self.ACC_PENALTY
        if self.W_NAMEEXACT:
            for text, wt in parts:
                if wt >= 3.0:
                    for i in self.by_leaf.get(frozenset(_stem(t) for t in tokens(text)), ()):
                        scores[i] += self.W_NAMEEXACT
        if (self.W_KWEXACT or self.W_TCOV) and scores:
            cand = sorted(scores, key=lambda i: -scores[i])[:25]
            kwsets = [(frozenset(_stem(t) for t in tokens(k)), w) for k, w in (keywords or []) if w >= 0.4]
            ttoks = [[_stem(t) for t in tokens(x)] for x in (titles or [])[:40]]
            for i in cand:
                leaf = self.leaf_sets[i]
                if not leaf:
                    continue
                if self.W_KWEXACT:
                    ex = max((w for ks, w in kwsets if ks == leaf), default=0.0)
                    scores[i] += self.W_KWEXACT * ex
                if self.W_TCOV and ttoks:
                    hit = sum(1 for tt in ttoks if all(any(_same_word(a, b) for b in tt) for a in leaf))
                    scores[i] += self.W_TCOV * hit / len(ttoks)
        best = sorted(scores.items(), key=lambda kv: -kv[1])[:top]
        return [(self.groups[i], round(s, 3)) for i, s in best]


def classify(res: list, sure: float = 0.7, margin: float = 0.25, minimum: float = 0.3) -> str:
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
            names = [_clean(n) for _c, n in path]
        else:
            ec = (a.get("reference_feature_group_id") or "").strip()
            if not ec:
                continue
            code, names = "ECLASS:" + ec, []
        c = cats.setdefault(code, {"code": code, "names": names, "titles": [], "eclass": Counter(), "count": 0,
                                   "kw": Counter(), "eans": []})
        c["count"] += 1
        ean = re.sub(r"\D", "", a.get("ean") or "")
        if len(ean) in (8, 12, 13, 14) and len(c["eans"]) < 40 and ean not in c["eans"]:
            c["eans"].append(ean)
        for kw in a.get("keywords") or []:
            kw = _clean(kw)
            if len(kw) >= 4 and sum(ch.isalpha() for ch in kw) >= 0.6 * len(kw):     # keine EAN/Codes
                c["kw"][kw] += 1
        ec = (a.get("reference_feature_group_id") or "").strip()
        if ec:
            c["eclass"][ec] += 1
        if len(c["titles"]) < max_titles:
            t = _clean(a.get("description_short") or "")
            if t:
                c["titles"].append(t)
    return cats


def _same_word(a: str, b: str) -> bool:
    """Gleiches Wort oder Wortanfang/-ende einer Zusammensetzung ('karte' ~ 'grußkarte'), nicht irgendein Teilstück."""
    if a == b:
        return True
    return len(a) >= 5 and len(b) >= 5 and (b.startswith(a) or b.endswith(a) or a.startswith(b) or a.endswith(b))


def _anchored(cat: dict, group: str) -> bool:
    """Gibt es ein echtes Wort aus unseren Kategorienamen/Hauptschlagwörtern im Pfad der Conrad-Gruppe (Blatt + 2 Obere)?"""
    q = {_stem(t) for n in cat["names"] for t in tokens(n)}
    for k, _n in (cat.get("kw") or Counter()).most_common(8):
        q |= {_stem(t) for t in tokens(k)}
    labels = re.sub(r"\s*\[[^\]]*\]$", "", group).split("/")[-3:]
    g = {_stem(t) for lab in labels for t in tokens(lab)}
    return any(_same_word(a, b) for a in q for b in g)


_JUNK = re.compile(r"ohne zuordnung|nicht zugeordnet|restposten|sonderposten|auslauf|^sonstige", re.I)


def suggest_for(matcher: Matcher, cat: dict, eclass_names: dict = None, qidf: dict = None) -> list:
    parts = []
    names = cat["names"]
    for i, n in enumerate(names):
        parts.append((n, 3.0 if i == len(names) - 1 else 1.0))
    if eclass_names:
        for ec, _n in cat["eclass"].most_common(3):
            nm = eclass_names.get(ec.upper())
            if nm:
                parts.append((nm, 2.0))
    kws = []
    if cat.get("kw"):
        top = cat["kw"].most_common(30)
        mx = top[0][1]
        kws = [(k, n / mx) for k, n in top]
    ev = " ".join([x for x, _w in parts] + cat["titles"] + [k for k, _n in kws])
    return matcher.query(parts, cat["titles"], qidf, keywords=kws, evidence=ev) if (parts or cat["titles"] or kws) else []


def _query_idf(todo: dict) -> dict:
    """Gewicht je Merkmal: kommt es in vielen eigenen Kategorien vor (z. B. 'din', 'stahl', 'mm'), zählt es wenig."""
    n = max(len(todo), 2)
    df: Counter = Counter()
    for c in todo.values():
        feats = set(_vector([(x, 1.0) for x in c["names"]] + [(t, 1.0) for t in c["titles"]]
                            + [(k, 1.0) for k in c.get("kw", {})]))
        df.update(feats)
    top = math.log(n + 1)
    return {k: max(0.05, math.log((n + 1) / (v + 1)) / top) for k, v in df.items()}


def _prefix(group: str, depth: int) -> str:
    return "/".join(re.sub(r"\s*\[[^\]]*\]$", "", group).split("/")[:depth])


def _segment_pass(out: dict, todo: dict, margin: float, extra_sure: dict = None) -> int:
    """Geschwister-Abstimmung: Kategorien unter demselben Elternknoten landen meist im selben Conrad-Bereich.
    Bonus für Kandidaten im Bereich, in dem die sicheren Geschwister gelandet sind."""
    changed = 0
    sure = {k: v for k, v in out.items() if v["status"] == "SICHER"}
    sure.update(extra_sure or {})                 # von Ihnen übernommene Zuordnungen zählen als sichere Geschwister
    for k, v in out.items():
        names = todo[k]["names"]
        if len(names) < 2 or not v["cands"]:
            continue
        bonus = defaultdict(float)
        for depth in range(len(names) - 1, 0, -1):               # nächster Elternknoten zuerst
            pre = names[:depth]
            sib = [x for kk, x in sure.items() if kk != k and todo[kk]["names"][:depth] == pre]
            if len(sib) < 3:
                continue
            l2, l1 = Counter(_prefix(x["group"], 2) for x in sib), Counter(_prefix(x["group"], 1) for x in sib)
            for g, _s in v["cands"]:
                bonus[g] = max(bonus[g], 0.12 * l2[_prefix(g, 2)] / len(sib) + 0.06 * l1[_prefix(g, 1)] / len(sib))
            break
        if not bonus:
            continue
        re_ = sorted(((s + bonus[g], g) for g, s in v["cands"]), reverse=True)
        res = [(g, round(s, 3)) for s, g in re_]
        st = classify(res, margin=margin)
        if res[0][0] != v["group"] or st != v["status"]:
            changed += 1
        v.update(group=res[0][0] if st != "KEIN TREFFER" else "", score=res[0][1], status=st,
                 alternatives=res[0:3] if st == "KEIN TREFFER" else res[1:4], cands=res)
    return changed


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
    qidf = _query_idf(todo)
    out = {}
    p(f"Automatik: {len(todo)} Kategorien werden mit den Conrad-Gruppen verglichen …", tag="dim")
    for n_done, (k, c) in enumerate(todo.items(), 1):
        if n_done % 1000 == 0:
            p(f"Automatik: {n_done} von {len(todo)} Kategorien verglichen", tag="dim")
        label = " / ".join(c["names"])
        if _JUNK.search(c["names"][-1] if c["names"] else "") or "ohne zuordnung" in label.lower():
            res, st = [], "KEIN TREFFER"
        else:
            res = suggest_for(matcher, c, ecl, qidf)
            st = classify(res)
            if st == "SICHER" and not _anchored(c, res[0][0]):
                st = "PRÜFEN"                          # kein gemeinsames echtes Wort → nie automatisch sicher
        out[k] = {"group": res[0][0] if res and st != "KEIN TREFFER" else "", "score": res[0][1] if res else 0.0,
                  "status": st, "alternatives": res[0:3] if st == "KEIN TREFFER" else res[1:4], "count": c["count"],
                  "cands": res, "examples": c["titles"][:3],
                  "names": label or ("ECLASS " + ", ".join(e for e, _ in c["eclass"].most_common(2)))}
    done = {k: {"group": manual[k.upper()], "status": "SICHER"} for k in cats if manual.get(k.upper())}
    ch = _segment_pass(out, cats, 0.25, done)
    p(f"Automatik: {len(cats)} Kategorien, {len(cats) - len(todo)} manuell zugeordnet, {len(todo)} automatisch "
      f"({sum(1 for v in out.values() if v['status'] == 'SICHER')} sicher, "
      f"{sum(1 for v in out.values() if v['status'] == 'PRÜFEN')} prüfen, "
      f"{sum(1 for v in out.values() if v['status'] == 'KEIN TREFFER')} ohne Treffer; "
      f"{ch} per Geschwister-Abgleich korrigiert)")
    return out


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


def write_report(result: dict, path: str):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    from lib.portal_maps import open_report
    f, path = open_report(path)
    with f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["status", "artikel", "kategorie", "code", "conrad_gruppe", "score",
                    "alternative_1", "score_1", "alternative_2", "score_2", "alternative_3", "score_3", "beispielartikel", "quelle", "ean_abgleich"])
        order = {"PRÜFEN": 0, "KEIN TREFFER": 1, "SICHER": 2}
        for k, v in sorted(result.items(), key=lambda kv: (order.get(kv[1]["status"], 9), -kv[1]["count"])):
            alt = list(v["alternatives"]) + [("", "")] * 3
            w.writerow([v["status"], v["count"], v["names"], k, v["group"], v["score"],
                        alt[0][0], alt[0][1], alt[1][0], alt[1][1], alt[2][0], alt[2][1],
                        " | ".join(v.get("examples") or []), v.get("quelle", "Textvergleich"),
                        v.get("ean_info", "nicht geprüft")])
    return path
