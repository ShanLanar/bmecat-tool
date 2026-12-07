# lib/conrad_export.py – Artikel aus der PIM-DB + Preisliste → Conrad (Mirakl) konvertieren
#
# Eingabe: Artikel im Format von lib/kundenkatalog (query_by_ids + kk_price aus der
# ERP-Preisliste + kk_path aus dem Katalogbaum). Ausgabe: Zeilen im Format der
# Conrad-Vorlage "products-and-offers" (Produkt + Angebot in einer Zeile), geprüft
# gegen die Spezifikation (lib/conrad_spec, channels/conrad_spec.json):
#
#   Produktgruppe   channels/channel_category_mapping.csv (Spalte mirakl_conrad_category),
#                   sonst ECLASS-Mapping; der Wert muss eine Produktgruppe der Spezifikation sein
#   Pflichtfelder   je Produktgruppe aus der Spezifikation; fehlt eines → Artikel wird nicht
#                   exportiert und steht im Lückenbericht (… _luecken.csv)
#   Listenwerte     Marke, Einheiten, Steuerklasse usw. werden auf die erlaubte Schreibweise
#                   gebracht; Werte außerhalb der Liste sind Lücken
#   Merkmale        DB-Features werden anhand des Etiketts (z.B. "Farbe", "Material") auf
#                   zulässige Attribute der Produktgruppe abgebildet; Maße/Gewicht mit Einheit
#   Angebot         Preis aus der Preisliste, Bestand aus der DB, Status/Lager/Logistikklasse
#                   aus den Profil-Einstellungen
#
# Einstellungen im Kundenkatalog-Profil unter "conrad" (alle optional, siehe DEFAULTS).

import csv
import os
import re

DEFAULTS = {
    "state":          "Neu",
    "warehouse":      "1",
    "logistic_class": "Klein & Medium 2",
    "leadtime":       "",            # Lieferfrist in Tagen; leer = Spalte nicht befüllen
    "reverse_charge": "false",
    "unknown_brand":  "gap",         # gap | noname ("No Name" statt Lücke)
    "title_min":      20,
    "title_max":      120,
    "max_images":     5,
    "block_on_gaps":  True,          # Artikel mit Pflichtfeld-Lücke nicht exportieren
    "all_columns":    False,         # False: nur benötigte/gefüllte Spalten, True: alle Spalten der Vorlage
    "image_base":     "",            # Basis-URL für Bilddateinamen (sonst Profil-mime_root)
    "automap":        "sure",        # Kategorie → Conrad-Gruppe automatisch: sure = nur sichere (Standard) | on = auch "prüfen" | off
    "ean_lookup":     "off",         # Kategorien per EAN im Conrad-Katalog nachschlagen (nur lesend). AUS: Conrads Produktabfrage
                                     # (Mirakl P31) kennt Conrad-Eigenware nicht – Test 4006381105316: 0 Produkte
    "ean_max_calls":  300,           # Abfragen je Lauf (je 50 EANs); Ergebnisse werden zwischengespeichert
    "unknown_group":  "standard",    # Produktgruppe nicht in der Spezifikation: standard = die 15 gemeinsamen
                                     # Pflichtfelder prüfen (nicht verifiziert) | gap = Artikel nicht exportieren
    # Felder, die laut Vorlage nur "empfohlen" sind, die Conrad aber faktisch verlangt (Ablehnungen im
    # Conrad-Fehlerreport: Ursprungsland, Verkaufsverpackung Maße/Gewicht). Fehlt eines → Lücke (FEHLER).
    "require_extra":  ["Product.Customs.CountryOfOrigin", "Product.Packing.Presentation.Depth",
                       "Product.Packing.Presentation.Width", "Product.Packing.Presentation.Height",
                       "Product.Packing.Weight"],
    "ce_default":     "",            # CE-konform für alle Artikel setzen: Ja | Nein | nicht relevant (leer = nicht befüllen)
}

# ISO-Code/Kürzel → Ländername in Conrads Liste "Ursprungsland" (deutsche Namen, teils abgekürzt)
_COUNTRY = {"DE": "Deutschland", "D": "Deutschland", "AT": "Österreich", "CH": "Schweiz", "CN": "China",
            "FR": "Frankreich", "IT": "Italien", "ES": "Spanien", "NL": "Niederlande", "BE": "Belgien",
            "PL": "Polen", "CZ": "Tschechien", "HU": "Ungarn", "TR": "Türkei", "US": "USA", "JP": "Japan",
            "KR": "Südkorea", "TW": "Taiwan", "VN": "Vietnam", "IN": "Indien", "ID": "Indonesien",
            "TH": "Thailand", "MY": "Malaysia", "PT": "Portugal", "SE": "Schweden", "DK": "Dänemark",
            "FI": "Finnland", "NO": "Norwegen", "SK": "Slowakei", "SI": "Slowenien", "RO": "Rumänien",
            "BG": "Bulgarien", "GR": "Griechenland", "IE": "Irland", "LT": "Litauen", "LV": "Lettland",
            "EE": "Estland", "HR": "Kroatien", "LU": "Luxemburg", "MX": "Mexiko", "BR": "Brasilien",
            "CA": "Kanada", "PH": "Philippinen", "PK": "Pakistan", "BD": "Bangladesh", "LK": "Sri Lanka",
            "HK": "Hongkong", "IL": "Israel", "RU": "Russische Foed.", "UA": "Ukraine", "RS": "Serbien",
            "MA": "Marokko", "TN": "Tunesien", "EG": "Ägypten", "ZA": "Südafrika", "AU": "Australien",
            "NZ": "Neuseeland", "SG": "Singapur", "AE": "Ver.Arab.Emir.", "KH": "Kambodscha"}
# Ursprungsregion (Zoll-Schlüssel 01-16) → Bundesland in Conrads Liste
_REGION = {"01": "Schleswig-Holstein", "02": "Hamburg", "03": "Niedersachsen", "04": "Bremen",
           "05": "Nordrhein-Westfalen", "06": "Hessen", "07": "Rheinland-Pfalz", "08": "Baden-Württemberg",
           "09": "Bayern", "10": "Saarland", "11": "Berlin", "12": "Brandenburg", "13": "Mecklenburg-Vorpommern",
           "14": "Sachsen", "15": "Sachsen-Anhalt", "16": "Thüringen"}
# Länder der Liste "Produktsicherheit – Land" (ISO) – Zuordnung aus Kürzel/Name
_SAFETY_ISO = {"D": "DE", "DEUTSCHLAND": "DE", "GERMANY": "DE", "ÖSTERREICH": "AT", "SCHWEIZ": "CH",
               "FRANKREICH": "FR", "ITALIEN": "IT", "NIEDERLANDE": "NL", "BELGIEN": "BE", "POLEN": "PL"}

# DB-/BMEcat-Einheiten (UN/ECE) → Conrad "Verkaufsmengeneinheit"
_BASEUNIT = {"C62": "Stück", "PCE": "Stück", "H87": "Stück", "NMB": "Stück", "PK": "Pack", "PA": "Pack",
             "RO": "Rolle", "RL": "Rolle", "PR": "Paar", "MTR": "m", "CT": "Karton", "BX": "Karton",
             "PF": "Palette", "PX": "Palette", "SET": "Pack"}
# Einheit des Inhalts (Freitext aus Features) → Liste "Einheit der Inhaltsmenge"
_CONTENT_UNIT = {"stück": "St.", "stk": "St.", "stk.": "St.", "st.": "St.", "st": "St.", "blatt": "Blatt",
                 "bogen": "Bogen", "bögen": "Bogen", "set": "Set", "sets": "Set", "paar": "Paar", "rolle": "Rollen",
                 "rollen": "Rollen", "m": "m", "meter": "m", "kg": "kg", "g": "g", "l": "l", "liter": "l",
                 "ml": "ml", "teile": "Teile", "pack": "Teile", "packung": "Teile", "cm": "cm"}
_TAX = {19: "volle Steuer (Standard Umsatzsteuer)", 7: "reduzierte Steuer (z.B. für Lebensmittel, Bücher)",
        0: "keine Steuer"}

# DB-Merkmalsname → Etikett des Conrad-Attributs (sonst: Name = Etikett)
_FEATURE_LABEL = {"farbe": "Herstellerfarbe", "länge": "Produktabmessung, Länge", "breite": "Produktabmessung, Breite",
                  "höhe": "Produktabmessung, Höhe", "tiefe": "Produktabmessung, Tiefe",
                  "durchmesser": "Produktabmessung, Ø", "gewicht": "Gewicht"}
_UNIT_PREF = {"mm": ("mm", "cm", "m"), "kg": ("kg", "g"), "g": ("g", "kg")}
_TO_BASE = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "g": 1.0, "kg": 1000.0}

# Spalten, die der Konverter selbst befüllt (nicht aus Merkmalen)
_CORE = {"category", "Product.SellerProductID", "SHOP.PRODUCT.TITLE", "Product.EAN.Main_MP",
         "ATT.GLOBAL.Brandname", "ATT.GLOBAL.ManufacturerAID", "Product.BaseUnit", "ATT.GLOBAL.NoCUperOU",
         "ATT.GLOBAL.NoCUperOU__UNIT", "Product.TaxIndicator", "sku", "product-id", "product-id-type",
         "price", "state", "reversecharge", "warehouse", "quantity", "logistic-class", "leadtime-to-ship",
         "ATT.Text.ProductHeadline", "ATT.Text.ProductTextLong", "Product.PrimaryImageURL_MP"}
_CORE |= {"Product.Customs.CountryOfOrigin", "Product.Customs.RegionOfOrigin", "Product.Customs.Taric",
          "Product.Packing.Presentation.Depth", "Product.Packing.Presentation.Width",
          "Product.Packing.Presentation.Height", "Product.Packing.Weight", "Product.CE.Compliant",
          "product-safety-name", "product-safety-electronic-address", "product-safety-street",
          "product-safety-house-no", "product-safety-zip", "product-safety-city", "product-safety-country"}
_IMG_CODES = ["Product.PrimaryImageURL_MP", "Product.Image02URL_MP", "Product.Image03URL_MP",
              "Product.Image04URL_MP", "Product.Image05URL_MP"]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _plain(text: str) -> str:
    t = re.sub(r"(?i)<\s*br\s*/?>", "\n", text or "")
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"[ \t]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n", t).strip()


def _num(s):
    m = re.match(r"^\s*([-+]?\d+(?:[.,]\d+)?)", str(s or ""))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", "."))
    except ValueError:
        return None


def _fmt(v: float) -> str:
    return f"{v:.6f}".rstrip("0").rstrip(".") or "0"


class Converter:
    def __init__(self, spec: dict, cfg: dict, category_for):
        self.spec = spec
        self.cfg = {**DEFAULTS, **(cfg or {})}
        self.category_for = category_for      # callable(art) -> Produktgruppe (Text) oder ""
        self.attrs = spec["attributes"]
        self.lists = spec["lists"]
        self.cats = spec["categories"]
        self.label_code = {}
        for code, a in self.attrs.items():
            self.label_code.setdefault(_norm(a["label"]), code)
        self._low = {code: {v.lower(): v for v in vals} for code, vals in self.lists.items() if len(vals) < 50000}
        # pflegbare Zuordnung DB-Merkmal → Conrad-Etikett (channels/conrad_feature_map.csv: feature;label)
        self.feature_label = {**_FEATURE_LABEL, **{k.lower(): v for k, v in (self.cfg.get("feature_map") or {}).items()}}
        self.value_map = self.cfg.get("value_map") or {}      # {(merkmal|*, alter wert): neuer wert} (Reiter Portale)
        self._cat_low = {c.lower(): c for c in self.cats}
        # gemeinsame Pflichtfelder aller bekannten Produktgruppen = Standard für unbekannte Gruppen
        reqs = [set(d["required"]) for d in self.cats.values()]
        common = set.intersection(*reqs) if reqs else set()
        self.default_required = [c for c in self.attrs if c in common]
        extra = self.cfg.get("require_extra") or []
        self.require_extra = [x.strip() for x in (extra.split(",") if isinstance(extra, str) else extra) if x.strip()]

    # ── Hilfen ──────────────────────────────────────────────────────────────
    def _applicable(self, cat: str) -> set:
        d = self.cats.get(cat, {})
        if "optional" not in d:
            return set(self.attrs)               # ältere Spezifikation ohne Optional-Liste
        return set(d["required"]) | set(d["recommended"]) | set(d["optional"])

    def list_value(self, code: str, value):
        """(wert, hinweis): auf erlaubte Schreibweise bringen; wert=None wenn nicht erlaubt."""
        v = "" if value is None else str(value).strip()
        lst = self.lists.get(code)
        if not lst or not v:
            return v, ""
        if v in lst:
            return v, ""
        fix = self._low.get(code, {}).get(v.lower())
        if fix:
            return fix, "Schreibweise"
        return None, f"'{v}' nicht in Werteliste ({len(lst)} Werte)"

    def _unit_from_list(self, unit_code: str, unit: str, value: float):
        """Wert in eine erlaubte Einheit umrechnen → (wert, einheit) oder None."""
        lst = self.lists.get(unit_code)
        u = (unit or "").strip()
        if not lst:
            return value, u
        if u in lst:
            return value, u
        base = _TO_BASE.get(u.lower())
        if base is None:
            return None
        for cand in _UNIT_PREF.get(u.lower(), ()):
            if cand in lst and cand in _TO_BASE:
                return value * base / _TO_BASE[cand], cand
        return None

    # ── Zoll-, Verpackungs-, CE- und Produktsicherheitsfelder ───────────────
    def _special(self, art: dict, feats: dict, row: dict, gap, applicable: set):
        def fv(*names):
            for n in names:
                f = feats.get(n.lower())
                if f and str(f.get("fvalue") or "").strip():
                    return str(f["fvalue"]).strip(), (f.get("funit") or "").strip()
            return "", ""

        def put(code, value):
            if code not in applicable or value in (None, ""):
                return False
            v, note = self.list_value(code, value)
            if v is None:
                gap("INFO", code, note, str(value))
                return False
            row[code] = v
            return True

        # Ursprungsland → deutscher Ländername aus Conrads Liste
        raw, _u = fv("Ursprungsland", "Herkunftsland")
        country = ""
        if raw:
            if put("Product.Customs.CountryOfOrigin", _COUNTRY.get(raw.strip().upper(), raw.strip())):
                country = row["Product.Customs.CountryOfOrigin"]
            elif "Product.Customs.CountryOfOrigin" in applicable:
                gap("WARNUNG", "Product.Customs.CountryOfOrigin", f"Ursprungsland '{raw}' nicht zuordenbar", raw)
        # Ursprungsregion: Pflicht bei Deutschland (Zoll-Schlüssel 01–16 oder Klartext)
        if country == "Deutschland":
            reg, _u = fv("Ursprungsregion")
            reg = _REGION.get(reg.strip().zfill(2), reg.strip()) if reg else ""
            if reg:
                put("Product.Customs.RegionOfOrigin", reg)
            if row.get("Product.Customs.RegionOfOrigin") in (None, ""):
                gap("FEHLER", "Product.Customs.RegionOfOrigin", "Ursprungsland Deutschland: Ursprungsregion fehlt", reg)
        # Zolltarifnummer (8 Stellen, nur Ziffern)
        taric, _u = fv("Zolltarifnummer", "Zolltarif", "Statistische Warennummer")
        digits = re.sub(r"\D", "", taric)
        if digits and "Product.Customs.Taric" in applicable:
            if len(digits) < 8:
                gap("WARNUNG", "Product.Customs.Taric", f"Zolltarifnummer hat nur {len(digits)} Stellen", taric)
            else:
                row["Product.Customs.Taric"] = digits[:8]
        # Verkaufsverpackung: Länge→Tiefe, Breite, Höhe (mm); Gewicht inkl. Verpackung in g
        for code, name in (("Product.Packing.Presentation.Depth", "Länge"), ("Product.Packing.Presentation.Width", "Breite"),
                           ("Product.Packing.Presentation.Height", "Höhe")):
            val, unit = fv(name)
            n = _num(val)
            if n and n > 0 and code in applicable:
                row[code] = str(int(round(n * _TO_BASE.get(unit.lower(), 1.0))))
        val, unit = fv("Gewicht")
        n = _num(val)
        if n and n > 0 and "Product.Packing.Weight" in applicable:
            row["Product.Packing.Weight"] = str(int(round(n * _TO_BASE.get(unit.lower() or "kg", 1.0))))
        # CE: nur wenn im Profil festgelegt
        if self.cfg.get("ce_default"):
            put("Product.CE.Compliant", self.cfg["ce_default"])
        elif "Product.CE.Compliant" in applicable:
            gap("INFO", "Product.CE.Compliant", "CE-Konformität nicht befüllt (Profil 'ce_default' setzen)", "")
        # Produktsicherheit (GPSR): Verantwortlicher aus den GPSR-Merkmalen
        name, _u = fv("GPSR Hersteller Name")
        if name:
            put("product-safety-name", name)
            put("product-safety-electronic-address", fv("GPSR Hersteller E-Mail")[0])
            street = fv("GPSR Hersteller Straße")[0]
            m = re.match(r"^(.*?)[\s,]+(\d+\s*[A-Za-z]?(?:\s*[-/]\s*\d+\s*[A-Za-z]?)?)$", street)
            put("product-safety-street", m.group(1).strip() if m else street)
            if m:
                put("product-safety-house-no", m.group(2).strip())
            put("product-safety-zip", fv("GPSR Hersteller PLZ")[0])
            put("product-safety-city", fv("GPSR Hersteller Ort")[0])
            c = fv("GPSR Hersteller Land")[0]
            put("product-safety-country", _SAFETY_ISO.get(c.upper(), c.upper() if len(c) == 2 else c))
        elif "product-safety-name" in applicable:
            gap("WARNUNG", "product-safety-name", "kein GPSR-Verantwortlicher (Merkmal 'GPSR Hersteller Name') – "
                "Produktsicherheitsangaben leer", "")

    # ── Ein Artikel ─────────────────────────────────────────────────────────
    def convert(self, art: dict, aid: str) -> tuple:
        """Returns (row {code: wert}, gaps [(stufe, code, grund, wert)], gruppe)."""
        row: dict = {}
        gaps: list = []
        cfg = self.cfg

        def gap(level, code, reason, value=""):
            gaps.append((level, code, reason, value))

        group_raw = (self.category_for(art) or "").strip()
        group = group_raw if group_raw in self.cats else self._cat_low.get(group_raw.lower(), "")
        unverified = False
        if group_raw == "-":
            gap("FEHLER", "category", "Kategorie ist bewusst nicht für Conrad vorgesehen (Zuordnung '-')", "-")
        elif not group and group_raw and cfg["unknown_group"] == "standard":
            group, unverified = group_raw, True
            gap("WARNUNG", "category", "Produktgruppe nicht in den geladenen Vorlagen – Standard-Pflichtfelder, "
                "nicht verifiziert", group_raw)
        elif not group:
            gap("FEHLER", "category", "keine gültige Conrad-Produktgruppe" +
                (f" ('{group_raw}' nicht in Spezifikation)" if group_raw else " (nicht gemappt)"), group_raw)
        row["category"] = group
        applicable = (set(self.attrs) if unverified else self._applicable(group)) if group else set()

        row["Product.SellerProductID"] = aid
        row["sku"] = aid
        row["product-id"] = aid
        row["product-id-type"] = "SHOP_SKU"

        # Titel
        brand_raw = (art.get("manufacturer_name") or "").strip()
        mpn = (art.get("manufacturer_aid") or art.get("supplier_pid") or "").strip()
        title = re.sub(r"\s+", " ", _plain(art.get("description_short") or ""))
        if title and len(title) < cfg["title_min"]:
            title = re.sub(r"\s+", " ", f"{brand_raw} {title} {mpn}".strip())
        if len(title) > cfg["title_max"]:
            cut = title[:cfg["title_max"]].rsplit(" ", 1)[0]
            gap("WARNUNG", "SHOP.PRODUCT.TITLE", f"Titel von {len(title)} auf {len(cut)} Zeichen gekürzt", title)
            title = cut
        if len(title) < cfg["title_min"]:
            gap("FEHLER", "SHOP.PRODUCT.TITLE", f"Titel kürzer als {cfg['title_min']} Zeichen", title)
        row["SHOP.PRODUCT.TITLE"] = title
        row["ATT.Text.ProductHeadline"] = title

        ean = re.sub(r"\D", "", art.get("ean") or "")
        if ean:
            row["Product.EAN.Main_MP"] = ean

        # Marke
        brand, note = self.list_value("ATT.GLOBAL.Brandname", brand_raw)
        if brand is None or not brand:
            if cfg["unknown_brand"] == "noname" and "No Name" in self.lists.get("ATT.GLOBAL.Brandname", []):
                brand = "No Name"
                gap("WARNUNG", "ATT.GLOBAL.Brandname", "Marke nicht in Liste → 'No Name'", brand_raw)
            else:
                gap("FEHLER", "ATT.GLOBAL.Brandname", note or "Marke fehlt", brand_raw)
                brand = ""
        elif note:
            gap("INFO", "ATT.GLOBAL.Brandname", f"Schreibweise angepasst: {brand_raw} → {brand}", brand_raw)
        row["ATT.GLOBAL.Brandname"] = brand
        row["ATT.GLOBAL.ManufacturerAID"] = mpn

        # Einheiten
        ou = (art.get("order_unit") or "").strip().upper()
        bu = _BASEUNIT.get(ou, "")
        if not bu:
            gap("WARNUNG", "Product.BaseUnit", f"Bestelleinheit '{ou}' unbekannt → Stück", ou)
            bu = "Stück"
        row["Product.BaseUnit"] = self.list_value("Product.BaseUnit", bu)[0] or ""
        feats = {(f.get("fname") or "").strip().lower(): f for f in (art.get("features") or [])}
        inh = feats.get("inhalt")
        nocu, cu = 1.0, "St."
        if inh and _num(inh.get("fvalue")) not in (None, 0):
            nocu = _num(inh["fvalue"])
            unit_txt = (inh.get("funit") or re.sub(r"^[\d.,\s]+", "", str(inh.get("fvalue") or ""))).strip().lower()
            cu = _CONTENT_UNIT.get(unit_txt, "Teile")
        row["ATT.GLOBAL.NoCUperOU"] = _fmt(nocu)
        row["ATT.GLOBAL.NoCUperOU__UNIT"] = self.list_value("ATT.GLOBAL.NoCUperOU__UNIT", cu)[0] or ""

        # Steuer
        pr = art["kk_price"]
        rate = int(round(float(pr.get("tax") or 0) * 100)) if float(pr.get("tax") or 0) < 1 else int(pr.get("tax"))
        tax = _TAX.get(rate)
        if not tax:
            gap("FEHLER", "Product.TaxIndicator", f"Steuersatz {rate} % ohne Zuordnung", str(rate))
        row["Product.TaxIndicator"] = tax or ""

        # Angebot
        row["price"] = f"{float(pr['price']):.2f}"
        row["state"] = cfg["state"]
        row["reversecharge"] = cfg["reverse_charge"]
        row["warehouse"] = str(cfg["warehouse"])
        if cfg["logistic_class"]:
            row["logistic-class"] = cfg["logistic_class"]
        if str(cfg["leadtime"]).strip():
            row["leadtime-to-ship"] = str(cfg["leadtime"])
        q = _num(art.get("stock_qty"))
        row["quantity"] = str(int(q)) if q and q > 0 else "0"

        # Text
        long_ = _plain(art.get("description_long") or "")
        if long_ and "ATT.Text.ProductTextLong" in (applicable or {"ATT.Text.ProductTextLong"}):
            row["ATT.Text.ProductTextLong"] = long_

        # Bilder
        base = (cfg["image_base"] or art.get("kk_mime_root") or "").rstrip("/")
        urls = []
        for m in art.get("mimes") or []:
            src = (m.get("mime_source") or "").strip()
            if not src or not ((m.get("mime_type") or "").startswith("image/") or
                               src.lower().endswith((".jpg", ".jpeg", ".png", ".gif", ".webp"))):
                continue
            if (m.get("mime_purpose") or "normal") not in ("normal", "detail", ""):
                continue
            urls.append(src if src.lower().startswith("http") else (f"{base}/{src}" if base else ""))
        urls = [u for u in urls if u][:cfg["max_images"]]
        if not urls:
            gap("WARNUNG", "Product.PrimaryImageURL_MP", "kein Bild mit absoluter URL (Bild-Basis-URL im Profil?)")
        for code, url in zip(_IMG_CODES, urls):
            row[code] = url

        # Merkmale → zulässige Attribute der Produktgruppe
        used = set(_CORE)
        for f in art.get("features") or []:
            name = (f.get("fname") or "").strip()
            val = "" if f.get("fvalue") is None else str(f.get("fvalue")).strip()
            if not name or not val:
                continue
            if self.value_map:
                from lib.portal_maps import map_value
                val = map_value(self.value_map, name, val)
            label = self.feature_label.get(name.lower(), name)
            code = label if label in self.attrs else self.label_code.get(_norm(label))   # Ziel darf auch ein Attribut-Code sein
            if not code or code in used or (applicable and code not in applicable):
                continue
            unit_code = code + "__UNIT"
            if unit_code in self.attrs:
                n = _num(val)
                if n is None:
                    continue
                unit = (f.get("funit") or re.sub(r"^[-+\d.,\s]+", "", val)).strip()
                conv = self._unit_from_list(unit_code, unit, n)
                if not conv:
                    gap("INFO", code, f"Einheit '{unit}' nicht in Liste", val)
                    continue
                row[code], row[unit_code] = _fmt(round(conv[0], 4)), conv[1]
            else:
                v, note = self.list_value(code, val)
                if v is None:
                    gap("INFO", code, note, val)
                    continue
                row[code] = v
            used.add(code)

        self._special(art, feats, row, gap, applicable)

        # Pflichtfelder der Produktgruppe (unbekannte Gruppe: die gemeinsamen Standard-Pflichtfelder)
        if group:
            already = {g[1] for g in gaps if g[0] == "FEHLER"}
            required = self.default_required if unverified else self.cats[group]["required"]
            for code in required:
                if row.get(code) in (None, "") and code not in already:
                    gap("FEHLER", code, "Pflichtfeld leer", "")
            for code in self.require_extra:
                if code in applicable and row.get(code) in (None, "") and code not in already:
                    gap("FEHLER", code, "von Conrad faktisch verlangt (Vorlage: empfohlen), leer", "")
            if not unverified:
                for code in self.cats[group]["recommended"]:
                    if row.get(code) in (None, "") and code not in _CORE and code not in self.require_extra:
                        gap("INFO", code, "empfohlen, leer", "")
        # Werte aller Listen-Felder gegen die Liste prüfen (Sicherheitsnetz)
        for code, v in list(row.items()):
            if code in self.lists and v not in (None, "") and code != "category" and v not in self.lists[code]:
                if len(self.lists[code]) < 50000 and code != "ATT.GLOBAL.Brandname":
                    gap("FEHLER", code, "Wert nicht in Werteliste", str(v))
        return row, gaps, group


def preset_rows() -> list:
    """Alle eingebauten Umsetzungen des Conrad-Konverters: [(bereich, alt, neu)] – zum Einsehen/Exportieren."""
    rows = [("Merkmal → Conrad-Etikett", k, v) for k, v in _FEATURE_LABEL.items()]
    rows += [("Verkaufsmengeneinheit (UN/CEFACT-Code → Conrad)", k, v) for k, v in _BASEUNIT.items()]
    rows += [("Einheit der Inhaltsmenge (Freitext → Conrad)", k, v) for k, v in _CONTENT_UNIT.items()]
    rows += [("Steuersatz % → Umsatzsteuerklasse", str(k), v) for k, v in _TAX.items()]
    rows += [("Herkunftsland (ISO/Text → Conrad)", k, v) for k, v in _COUNTRY.items()]
    rows += [("Herkunftsregion (Bundesland-Nr. → Conrad)", k, v) for k, v in _REGION.items()]
    rows += [("Produktsicherheit Land (Text → ISO)", k, v) for k, v in _SAFETY_ISO.items()]
    return rows


def load_feature_map(base_dir: str) -> dict:
    """channels/conrad_feature_map.csv (feature;label) → {merkmal: conrad-etikett}."""
    path = os.path.join(base_dir, "channels", "conrad_feature_map.csv")
    out: dict = {}
    if not os.path.exists(path):
        return out
    for enc in ("utf-8-sig", "cp1252"):
        try:
            with open(path, "r", encoding=enc, newline="") as f:
                lines = [l for l in f if l.strip() and not l.lstrip().startswith("#")]
            for row in csv.reader(lines, delimiter=";"):
                if len(row) >= 2 and row[0].strip().lower() not in ("feature", "merkmal") and row[1].strip():
                    out[row[0].strip()] = row[1].strip()
            return out
        except UnicodeDecodeError:
            continue
    return out


def convert_all(arts: list, spec: dict, cfg: dict, category_for, aid_for, progress_cb=None) -> dict:
    p = progress_cb or (lambda m, **kw: None)
    conv = Converter(spec, cfg, category_for)
    rows, report = [], []
    n_err = n_warn = 0
    excluded = []
    outcomes = []                      # (aid, gruppe, ok?, erster Fehlergrund)
    for art in arts:
        aid = aid_for(art)
        row, gaps, group = conv.convert(art, aid)
        err = [g for g in gaps if g[0] == "FEHLER"]
        first = ""
        if err:
            lbl = spec["attributes"].get(err[0][1], {}).get("label", err[0][1])
            first = f"{lbl}: {err[0][2]}"
        outcomes.append((aid, group, not (err and conv.cfg["block_on_gaps"]), first))
        for lvl, code, reason, val in gaps:
            if lvl != "INFO" or True:
                report.append((aid, group, lvl, code, spec["attributes"].get(code, {}).get("label", ""), reason, val))
        if err and conv.cfg["block_on_gaps"]:
            excluded.append(aid)
            n_err += 1
            continue
        if any(g[0] == "WARNUNG" for g in gaps):
            n_warn += 1
        rows.append(row)
    return {"rows": rows, "report": report, "excluded": excluded, "n_err": n_err, "n_warn": n_warn,
            "cfg": conv.cfg, "outcomes": outcomes}


def write_probe_summary(outcomes: list, path: str) -> dict:
    """Probelauf: je Produktgruppe Artikelzahl, exportierbar, ausgeschlossen, häufigste Gründe."""
    from collections import Counter, defaultdict
    by = defaultdict(lambda: {"n": 0, "ok": 0, "reasons": Counter()})
    for aid, group, ok, reason in outcomes:
        d = by[group or "(ohne Produktgruppe)"]
        d["n"] += 1
        if ok:
            d["ok"] += 1
        elif reason:
            d["reasons"][reason] += 1
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["produktgruppe", "artikel", "exportierbar", "ausgeschlossen", "haeufigste_gruende"])
        for g, d in sorted(by.items(), key=lambda kv: -kv[1]["n"]):
            w.writerow([g, d["n"], d["ok"], d["n"] - d["ok"],
                        " | ".join(f"{n}× {r}" for r, n in d["reasons"].most_common(3))])
    total = sum(d["n"] for d in by.values())
    ok = sum(d["ok"] for d in by.values())
    reasons = Counter()
    for d in by.values():
        reasons.update(d["reasons"])
    return {"total": total, "ok": ok, "reasons": reasons, "groups": len(by)}


def write_csv(rows: list, spec: dict, cfg: dict, path: str) -> int:
    """Conrad-Importdatei: Zeile 1 Etiketten, Zeile 2 Codes (wie die Vorlage), dann die Daten."""
    cfg = {**DEFAULTS, **(cfg or {})}
    attrs = list(spec["attributes"])
    if cfg["all_columns"]:
        cols = attrs
    else:
        filled = {c for r in rows for c, v in r.items() if v not in (None, "")}
        reqs = [set(d["required"]) for d in spec["categories"].values()]
        default = set.intersection(*reqs) if reqs else set()
        req = {c for r in rows for c in spec["categories"].get(r.get("category"), {"required": default})["required"]}
        cols = [c for c in attrs if c in filled or c in req]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow([spec["attributes"][c]["label"] for c in cols])
        w.writerow(cols)
        for r in rows:
            w.writerow([r.get(c, "") for c in cols])
    os.replace(tmp, path)
    return len(cols)


def write_report(report: list, path: str):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["supplier_aid", "produktgruppe", "stufe", "code", "etikett", "grund", "wert"])
        order = {"FEHLER": 0, "WARNUNG": 1, "INFO": 2}
        w.writerows(sorted(report, key=lambda r: (order.get(r[2], 3), r[0])))
