# lib/conrad_candidates.py – Kandidatenliste "Artikel, die Conrad bereits führt und die wir sofort liefern könnten"
#
# Für den Vertrieb: Belege statt Bitten. Aus allen PIM-Artikeln werden die gefunden, die
#   1. im Conrad-Katalog per EAN bekannt sind (nachweislich Nachfrage; Conrad nennt die Gruppe selbst),
#   2. sich mit unseren Daten ohne Pflichtlücken nach Conrad exportieren ließen (Marke in Conrads Liste,
#      Pflichtattribute der Gruppe, Einheiten, Steuer …; Preis ist hier nur Platzhalter).
# Ergebnis: Excel mit Kandidaten, Zusammenfassung nach Marke und Gruppe. Nur lesend gegenüber Conrad.

import os
import re
from collections import Counter
from datetime import datetime


def run(arts: list, spec: dict, cfg: dict, base_dir: str, conn_cfg: dict, aid_for, max_calls: int = 400,
        progress_cb=None, max_rows: int = 50000) -> dict:
    from lib import conrad_ean, conrad_export as ce, conrad_featuremap as fmz
    from lib.mirakl_api import MiraklClient
    p = progress_cb or (lambda m, **kw: None)
    inv = {}
    for g, code in (spec.get("category_codes") or {}).items():
        inv.setdefault(str(code), g)
    eans = []
    for a in arts:
        e = re.sub(r"\D", "", a.get("ean") or "")
        if len(e) in (8, 12, 13, 14):
            a["_ean"] = e
            eans.append(e)
    p(f"Kandidatenliste: {len(arts)} Artikel, {len(set(eans))} mit gültiger EAN – Abfrage bei Conrad (nur lesend, "
      f"Zwischenspeicher aktiv, höchstens {max_calls} Abfragen je Lauf) …")
    client = MiraklClient(conn_cfg, timeout=60, retries=1)
    found = conrad_ean.lookup(client, eans, base_dir, max_calls=max_calls, progress_cb=p)
    asked = sum(1 for e in set(eans) if e in found)
    known = []
    for a in arts:
        f = found.get(a.get("_ean") or "")
        if f and f.get("code"):
            g = inv.get(str(f["code"]))
            if g:
                a["_cg"] = g
                known.append(a)
    p(f"Kandidatenliste: {asked} EANs bisher abgefragt, {len(known)} Artikel bei Conrad bekannt (Gruppe in der Spezifikation)",
      tag="ok")

    cat_for = lambda a: a.get("_cg", "")                        # noqa: E731
    cfg = dict(cfg)
    manual_f = {k.lower(): v for k, v in (cfg.get("feature_map") or {}).items()}
    fres = fmz.automap(known, spec, cat_for, ce._FEATURE_LABEL, manual_f, cfg.get("value_map") or {}, p)
    fm, vm = fmz.usable(fres, "sure")
    cfg["feature_map"] = {**fm, **(cfg.get("feature_map") or {})}
    cfg["value_map"] = {**vm, **(cfg.get("value_map") or {})}
    conv = ce.Converter(spec, cfg, cat_for)
    rows, ok_n = [], 0
    for a in known:
        aid = aid_for(a)
        _row, gaps, group = conv.convert(a, aid)
        errs = [g for g in gaps if g[0] == "FEHLER"]
        why = "; ".join(f"{spec['attributes'].get(g[1], {}).get('label', g[1])}: {g[2]}" for g in errs[:3])
        if len(errs) > 3:
            why += f" (+{len(errs) - 3} weitere)"
        ok = not errs
        ok_n += ok
        rows.append({"ok": ok, "ean": a["_ean"], "aid": aid, "title": (a.get("description_short") or "")[:150],
                     "brand": (a.get("manufacturer_name") or "").strip(), "group": group or a["_cg"], "why": why})
    rows.sort(key=lambda r: (not r["ok"], r["brand"].lower(), r["group"]))
    path = _write(rows[:max_rows], base_dir, asked, len(arts), len(set(eans)))
    p(f"Kandidatenliste: {ok_n} von {len(known)} bei Conrad bekannten Artikeln wären sofort exportierbar → "
      f"{os.path.basename(path)}", tag="ok")
    return {"path": path, "asked": asked, "known": len(known), "exportable": ok_n, "articles": len(arts)}


def _write(rows: list, base_dir: str, asked: int, total_arts: int, total_eans: int) -> str:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Kandidaten"
    ws.append(["Sofort exportierbar", "EAN", "Artikelnummer", "Bezeichnung", "Marke", "Conrad-Gruppe (laut Conrad-Katalog)",
               "Was noch fehlt"])
    for r in rows:
        ws.append(["JA" if r["ok"] else "nein", r["ean"], r["aid"], r["title"], r["brand"], r["group"], r["why"]])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="2F3B52")
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for col, w in zip("ABCDEFG", (14, 16, 20, 60, 22, 60, 70)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:G{max(ws.max_row, 2)}"
    green = PatternFill("solid", fgColor="E2F0D9")
    for row in ws.iter_rows(min_row=2):
        if row[0].value == "JA":
            row[0].fill = green

    ok_rows = [r for r in rows if r["ok"]]
    s = wb.create_sheet("Zusammenfassung")
    s.append(["Kandidatenliste Conrad", datetime.now().strftime("%d.%m.%Y %H:%M")])
    s.append([])
    s.append(["Artikel im PIM", total_arts])
    s.append(["davon mit gültiger EAN", total_eans])
    s.append(["bei Conrad schon abgefragt (Zwischenspeicher)", asked])
    s.append(["davon bei Conrad bekannt", len(rows)])
    s.append(["davon sofort exportierbar", len(ok_rows)])
    s.append([])
    s.append(["Hinweis: Die Abfrage läuft schrittweise (je Lauf begrenzt). Bei weiteren Läufen wächst die Liste."])
    s.append([])
    s.append(["Marken (sofort exportierbar)", "Artikel"])
    for b, n in Counter(r["brand"] or "(ohne Marke)" for r in ok_rows).most_common(40):
        s.append([b, n])
    s.append([])
    s.append(["Conrad-Gruppen (sofort exportierbar)", "Artikel"])
    for g, n in Counter(r["group"] for r in ok_rows).most_common(40):
        s.append([g, n])
    s.append([])
    s.append(["Häufigste Gründe, warum bekannte Artikel noch nicht gehen", "Artikel"])
    why = Counter()
    for r in rows:
        if not r["ok"]:
            for part in r["why"].split("; "):
                if part:
                    why[re.sub(r"\s*\(\+\d+ weitere\)$", "", part)] += 1
    for w, n in why.most_common(25):
        s.append([w, n])
    s.column_dimensions["A"].width = 90
    s["A1"].font = Font(bold=True, size=13)
    path = os.path.join(base_dir, "channels", f"conrad_kandidaten_{datetime.now():%Y%m%d_%H%M}.xlsx")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        wb.save(path)
    except PermissionError:
        path = path.replace(".xlsx", f"_{datetime.now():%S}.xlsx")
        wb.save(path)
    return path
