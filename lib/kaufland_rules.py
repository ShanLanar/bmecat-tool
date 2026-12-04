# lib/kaufland_rules.py – Kaufland-Produktdaten-Guideline als Prüfung (Probelauf, kein Upload, kein API-Zugriff nötig)
#
# Regeln stammen aus der Kaufland Produktdaten-Guideline und der Seller-API-Doku (Stand Dezember 2026):
#   Pflicht (alle Kategorien): ean, category, title, description, manufacturer, picture
#   Kategorie: Kaufland schlägt sie selbst vor (POST /categories/decide) – keine eigene Zuordnung nötig
#   Titel 50–80 Zeichen empfohlen (Attributtyp ShortText max. 512); keine Emojis/Sonderzeichen, keine Werbung,
#     nicht nur Großbuchstaben; Beschreibung 150–5.000 Zeichen empfohlen, kein JavaScript/Links/Preise/Garantie;
#   Bilder: ≥1 (Pflicht), empfohlen 5–10, ≥1.024 px, ≤10 MB, Format jpg/png/gif; Alt-Text seit Juni 2025 gesetzlich Pflicht
#   short_description: höchstens 10 Keywords, Komma-getrennt; EAN: ein Produkt = eine EAN, keine Mehrfach-EANs

import re
from collections import Counter

# Stufen: FEHLER = Kaufland lehnt ab/Pflicht fehlt, WARNUNG = Verstoß gegen Guideline (Sperrrisiko), INFO = Empfehlung
_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿⭐✅✓✔☑❗]")
_PROMO = re.compile(r"best\s*preis|bestseller|versandkostenfrei|gratis\s+versand|sale\b|sonderangebot|"
                    r"\bneu\s*!|!{2,}|\b\d+\s*%\s*(rabatt|günstiger|sparen)", re.I)
_LINKS = re.compile(r"https?://|www\.|<script|javascript:", re.I)
_PRICEWORDS = re.compile(r"(garantie|gewährleistung)\s*[:\d]|\b\d+[.,]?\d*\s*(€|eur)\b|rabatt|versandkosten", re.I)
_IMG_OK = (".jpg", ".jpeg", ".png", ".gif")


def valid_ean(e: str) -> bool:
    d = re.sub(r"\D", "", e or "")
    if len(d) not in (8, 12, 13, 14):
        return False
    digits = [int(c) for c in d]
    check = digits.pop()
    s = sum(x * (3 if i % 2 == 0 else 1) for i, x in enumerate(reversed(digits)))
    return (10 - s % 10) % 10 == check


def _plain(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def check_article(art: dict, ean_count: Counter, image_base: str = "") -> list:
    """[(stufe, regel, detail)] für einen Artikel."""
    out = []

    def add(level, rule, detail=""):
        out.append((level, rule, detail))

    ean = re.sub(r"\D", "", art.get("ean") or "")
    if not ean:
        add("FEHLER", "EAN fehlt", "Kaufland braucht eine EAN je Produkt")
    elif not valid_ean(ean):
        add("FEHLER", "EAN ungültig", f"{ean} (Prüfziffer/Länge falsch)")
    elif ean_count.get(ean, 0) > 1:
        add("FEHLER", "EAN mehrfach im Sortiment",
            f"{ean} bei {ean_count[ean]} Artikeln – dasselbe Produkt unter mehreren Artikeln gilt bei Kaufland als Spam")

    title = _plain(art.get("description_short") or "")
    if not title:
        add("FEHLER", "Titel fehlt")
    else:
        if len(title) > 512:
            add("FEHLER", "Titel zu lang", f"{len(title)} Zeichen (höchstens 512)")
        elif len(title) > 80:
            add("INFO", "Titel länger als empfohlen", f"{len(title)} Zeichen (empfohlen 50–80, längere werden gekürzt)")
        elif len(title) < 50:
            add("INFO", "Titel kürzer als empfohlen", f"{len(title)} Zeichen (empfohlen 50–80)")
        if _EMOJI.search(title):
            add("WARNUNG", "Titel enthält Symbole/Emojis")
        if _PROMO.search(title):
            add("WARNUNG", "Titel enthält Werbung", _PROMO.search(title).group(0))
        letters = [c for c in title if c.isalpha()]
        if len(letters) > 8 and sum(c.isupper() for c in letters) / len(letters) > 0.8:
            add("WARNUNG", "Titel nur in Großbuchstaben")

    desc = _plain(art.get("description_long") or "")
    if not desc:
        add("FEHLER", "Beschreibung fehlt")
    else:
        if len(desc) < 150:
            add("WARNUNG", "Beschreibung zu kurz", f"{len(desc)} Zeichen (empfohlen mindestens 150)")
        if len(desc) > 5000:
            add("WARNUNG", "Beschreibung zu lang", f"{len(desc)} Zeichen (empfohlen höchstens 5.000)")
        raw = art.get("description_long") or ""
        if _LINKS.search(raw):
            add("WARNUNG", "Beschreibung enthält Link/Script", _LINKS.search(raw).group(0))
        if _PRICEWORDS.search(desc):
            add("INFO", "Beschreibung nennt Preis/Garantie/Versand", _PRICEWORDS.search(desc).group(0))

    if not (art.get("manufacturer_name") or "").strip():
        add("FEHLER", "Hersteller fehlt")

    imgs = []
    for m in art.get("mimes") or []:
        src = (m.get("mime_source") or "").strip()
        if not src or (m.get("mime_purpose") or "normal") not in ("normal", "detail", ""):
            continue
        if (m.get("mime_type") or "").startswith("image/") or src.lower().endswith(_IMG_OK + (".webp", ".tif", ".tiff")):
            imgs.append(src)
    if not imgs:
        add("FEHLER", "Bild fehlt", "mindestens ein Produktbild nötig")
    else:
        if not any(i.lower().startswith("http") for i in imgs) and not image_base:
            add("FEHLER", "Bild ohne absolute URL", "Bild-Basis-URL im Profil (MIME_ROOT) setzen")
        bad = [i for i in imgs if not i.lower().split("?")[0].endswith(_IMG_OK)]
        if bad:
            add("WARNUNG", "Bildformat evtl. nicht unterstützt", f"{bad[0].rsplit('.', 1)[-1]} (API: jpg, png, gif)")
        if len(imgs) < 5:
            add("INFO", "Weniger als 5 Bilder", f"{len(imgs)} (empfohlen 5–10)")
    add("INFO", "Alt-Text zu Bildern fehlt", "seit Juni 2025 Pflicht – beim späteren Upload aus dem Titel ableitbar") if imgs else None

    kws = [k for k in (art.get("keywords") or []) if k and not re.fullmatch(r"[\d\s]+", str(k))]
    if len(kws) > 10:
        add("INFO", "Mehr als 10 Keywords", f"{len(kws)} (Kurzbeschreibung: höchstens 10 verwenden)")
    return [o for o in out if o]


def run(arts: list, aid_for, image_base: str = "", progress_cb=None) -> dict:
    p = progress_cb or (lambda m, **kw: None)
    ean_count = Counter(re.sub(r"\D", "", a.get("ean") or "") for a in arts if a.get("ean"))
    rows, per_rule = [], Counter()
    n_err = n_ok = 0
    for a in arts:
        res = check_article(a, ean_count, image_base)
        aid = aid_for(a)
        err = [r for r in res if r[0] == "FEHLER"]
        n_err += bool(err)
        n_ok += not err
        for lvl, rule, detail in res:
            per_rule[(lvl, rule)] += 1
            rows.append((aid, re.sub(r"\D", "", a.get("ean") or ""), lvl, rule, detail))
    p(f"Kaufland-Prüfung: {len(arts)} Artikel, {n_ok} ohne Fehler ({n_ok * 100 // max(len(arts), 1)} %), {n_err} mit mindestens einem Fehler")
    return {"rows": rows, "per_rule": per_rule, "ok": n_ok, "err": n_err, "total": len(arts)}
