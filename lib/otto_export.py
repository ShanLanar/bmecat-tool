# lib/otto_export.py – Umsetzer: unsere Artikel → OTTO-Produktdaten (POST /v5/products, JSON) – nur Vorschau, es wird nichts gesendet
#
# Aufbau nach products-v5 (OpenAPI): je Variante { sku, productReference, ean, mpn,
#   productDescription{category, brandId, description, bulletPoints, attributes[{name, values[], additional}]},
#   pricing{standardPrice{amount,currency}, vat FULL|REDUCED}, mediaAssets[{type:IMAGE, location}],
#   compliance{productSafety{addresses[{name,address,regionCode,email,roles[MANUFACTURER]}]}} }.
# Pflicht je Artikel: EAN, SKU, Kategorie (aus der Spezifikation), Marke (OTTO-Marken-ID), Preis, ≥1 Bild.
# Lücken: (stufe, code, grund, wert) wie beim Conrad-Umsetzer; FEHLER = Artikel wäre nicht übertragbar.

import re

from lib.conrad_automap import _fold
from lib.conrad_export import _norm, _num, _fmt, _plain

DEFAULTS = {"currency": "EUR", "max_images": 10, "description_max": 2000, "image_base": "", "unknown_brand": "error"}
_VAT = {19: "FULL", 7: "REDUCED"}


class OttoConverter:
    def __init__(self, spec: dict, cfg: dict, category_for, feature_label: dict = None, value_map: dict = None):
        self.spec = spec
        self.cfg = {**DEFAULTS, **(cfg or {})}
        self.category_for = category_for
        self.feature_label = {k.lower(): v for k, v in (feature_label or {}).items()}
        self.value_map = value_map or {}
        self.attrs = spec.get("attributes", {})
        self.cats = spec.get("categories", {})
        self.codes = spec.get("category_codes", {})
        self.cat_low = {k.lower(): k for k in self.cats}
        self.label_code = {}
        for code, a in self.attrs.items():
            self.label_code.setdefault(_norm(a.get("label", code)), code)
        self.brands = {}
        for b in spec.get("brands", []):
            self.brands.setdefault(_fold(b.get("name", "")), b)
        self.lists_low = {c: {v.lower(): v for v in vals} for c, vals in (spec.get("lists") or {}).items()}

    def convert(self, art: dict, aid: str) -> tuple:
        """(produkt-dict, lücken, gruppe)"""
        gaps: list = []

        def gap(level, code, reason, value=""):
            gaps.append((level, code, reason, value))

        cfg = self.cfg
        raw = (self.category_for(art) or "").strip()
        group = raw if raw in self.cats else self.cat_low.get(raw.lower(), "")
        if raw == "-":
            gap("FEHLER", "category", "Kategorie ist bewusst nicht für OTTO vorgesehen (Zuordnung '-')", "-")
        elif not group:
            gap("FEHLER", "category", "keine gültige OTTO-Kategorie" + (f" ('{raw}' nicht in Spezifikation)" if raw else " (nicht gemappt)"), raw)
        lvl = self.cats.get(group, {})
        applicable = set(lvl.get("required", [])) | set(lvl.get("recommended", [])) | set(lvl.get("optional", []))

        ean = re.sub(r"\D", "", art.get("ean") or "")
        if not ean:
            gap("FEHLER", "ean", "EAN fehlt (OTTO verlangt eine EAN je Variante)", "")
        elif len(ean) not in (8, 12, 13, 14):
            gap("FEHLER", "ean", f"EAN hat {len(ean)} Stellen", ean)
        mpn = (art.get("manufacturer_aid") or art.get("supplier_pid") or "").strip()[:50]

        # Marke → OTTO-Marken-ID
        brand_raw = (art.get("manufacturer_name") or "").strip()
        brand = self.brands.get(_fold(brand_raw)) if brand_raw else None
        if not brand:
            gap("FEHLER", "brandId", "Marke nicht in der OTTO-Markenliste" if brand_raw else "Marke fehlt", brand_raw)
        title = re.sub(r"\s+", " ", _plain(art.get("description_short") or ""))
        if not title:
            gap("WARNUNG", "title", "Kurzbezeichnung fehlt (OTTO baut den Titel aus Marke/Attributen)", "")

        # Beschreibung
        desc = _plain(art.get("description_long") or "") or title
        if len(desc) > cfg["description_max"]:
            cut = desc[:cfg["description_max"]].rsplit(" ", 1)[0]
            gap("WARNUNG", "description", f"Beschreibung von {len(desc)} auf {len(cut)} Zeichen gekürzt", "")
            desc = cut
        if not desc:
            gap("WARNUNG", "description", "keine Beschreibung", "")

        # Preis
        pr = art.get("kk_price") or {}
        try:
            price = float(pr.get("price"))
        except (TypeError, ValueError):
            price = 0.0
        if price <= 0:
            gap("FEHLER", "pricing", "Preis fehlt", "")
        try:
            t = float(pr.get("tax") or 0)
            rate = int(round(t * 100)) if t < 1 else int(t)
        except (TypeError, ValueError):
            rate = -1
        vat = _VAT.get(rate)
        if not vat:
            gap("FEHLER", "vat", f"Steuersatz {rate} % hat bei OTTO keine Entsprechung (nur 19 % FULL / 7 % REDUCED)", str(rate))

        # Bilder
        base = (cfg["image_base"] or art.get("kk_mime_root") or "").rstrip("/")
        urls = []
        for m in art.get("mimes") or []:
            src = (m.get("mime_source") or "").strip()
            if not src or not ((m.get("mime_type") or "").startswith("image/") or src.lower().endswith((".jpg", ".jpeg", ".png", ".gif", ".webp"))):
                continue
            if (m.get("mime_purpose") or "normal") not in ("normal", "detail", ""):
                continue
            urls.append(src if src.lower().startswith("http") else (f"{base}/{src}" if base else ""))
        urls = [u for u in urls if u][:cfg["max_images"]]
        if not urls:
            gap("FEHLER", "mediaAssets", "kein Bild mit absoluter URL (Bild-Basis-URL im Profil?)", "")

        # Merkmale → OTTO-Attribute der Kategoriegruppe
        attributes, used = [], set()
        feats = {}
        for f in art.get("features") or []:
            name = (f.get("fname") or "").strip()
            val = "" if f.get("fvalue") is None else str(f.get("fvalue")).strip()
            feats[name.lower()] = (val, (f.get("funit") or "").strip())
            if not name or not val or name.lower().startswith(("gpsr", "eclass", "etim")):
                continue
            if self.value_map:
                from lib.portal_maps import map_value
                val = map_value(self.value_map, name, val)
            label = self.feature_label.get(name.lower(), name)
            code = label if label in self.attrs else self.label_code.get(_norm(label))
            if not code or code in used or (applicable and code not in applicable):
                continue
            a = self.attrs[code]
            lst = self.lists_low.get(code)
            if lst:
                v = lst.get(val.lower())
                if v is None:
                    gap("INFO", code, "Wert nicht in der OTTO-Werteliste", val)
                    continue
                val = v
            elif a.get("unit"):
                n = _num(val)
                if n is None:
                    gap("INFO", code, f"Zahl mit Einheit {a['unit']} erwartet", val)
                    continue
                val = _fmt(n)
            used.add(code)
            attributes.append({"name": code, "values": [val], "additional": False})
        for req in lvl.get("required", []):
            if req not in used:
                gap("FEHLER", req, "Pflichtattribut der OTTO-Kategorie fehlt", "")
        for rec in lvl.get("recommended", []):
            if rec not in used:
                gap("INFO", rec, "empfohlenes Attribut fehlt", "")

        # Produktsicherheit (GPSR)
        compliance = {}
        gname = feats.get("gpsr hersteller name", ("", ""))[0]
        if gname:
            street = feats.get("gpsr hersteller straße", ("", ""))[0]
            zip_, city = feats.get("gpsr hersteller plz", ("", ""))[0], feats.get("gpsr hersteller ort", ("", ""))[0]
            country = feats.get("gpsr hersteller land", ("", ""))[0]
            iso = country.upper() if len(country) == 2 else {"DEUTSCHLAND": "DE", "ÖSTERREICH": "AT", "SCHWEIZ": "CH", "CHINA": "CN",
                                                              "NIEDERLANDE": "NL", "POLEN": "PL", "ITALIEN": "IT", "FRANKREICH": "FR"}.get(country.upper(), "")
            addr = {"name": gname[:100], "address": f"{street}, {zip_} {city}, {country}".strip(" ,")[:200],
                    "roles": ["MANUFACTURER"]}
            if iso:
                addr["regionCode"] = iso
            mail = feats.get("gpsr hersteller e-mail", ("", ""))[0]
            if mail:
                addr["email"] = mail[:100]
            compliance = {"productSafety": {"addresses": [addr]}}
        else:
            gap("WARNUNG", "compliance", "kein GPSR-Verantwortlicher (Merkmal 'GPSR Hersteller Name') – Produktsicherheitsangaben leer", "")

        prod = {"sku": aid, "productReference": aid[:50], "ean": ean, "mpn": mpn,
                "productDescription": {"category": self.codes.get(group, ""), "brandId": (brand or {}).get("id", ""),
                                       "description": desc, "bulletPoints": [], "attributes": attributes},
                "pricing": {"standardPrice": {"amount": round(price, 2), "currency": cfg["currency"]}, "vat": vat or ""},
                "mediaAssets": [{"type": "IMAGE", "location": u} for u in urls],
                "compliance": compliance}
        if not mpn:
            prod.pop("mpn")
        return prod, gaps, group


def convert_all(arts: list, spec: dict, cfg: dict, category_for, aid_for, feature_label=None, value_map=None, progress_cb=None) -> dict:
    conv = OttoConverter(spec, cfg, category_for, feature_label, value_map)
    products, report, outcomes = [], [], []
    for art in arts:
        aid = aid_for(art)
        prod, gaps, group = conv.convert(art, aid)
        err = [g for g in gaps if g[0] == "FEHLER"]
        first = f"{err[0][1]}: {err[0][2]}" if err else ""
        outcomes.append((aid, group, not err, first))
        report.extend((aid, group, lvl, code, "", reason, val) for lvl, code, reason, val in gaps)
        if not err:
            products.append(prod)
    return {"products": products, "report": report, "outcomes": outcomes}
