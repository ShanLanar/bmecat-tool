# config.py – Zentrale Konfiguration für BMEcat Download-Tool
# Alle Pfade und Zugangsdaten hier anpassen.

import os
import sys

# ── Basispfad ──────────────────────────────────────────────────────────────────
# Automatisch: Verzeichnis der Exe (kompiliert) oder von config.py (Skript-Modus).
# Alle Arbeitsverzeichnisse (in_BME/, logs/, etc.) werden darin angelegt.
# Kein manuelles Anpassen nötig — Tool einfach irgendwo entpacken und starten.
if getattr(sys, "frozen", False):
    # PyInstaller-Exe: __file__ zeigt ins Temp-Verzeichnis (_MEI...), nicht zur Exe.
    # sys.executable ist der tatsaechliche Pfad der .exe.
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ── Datenbank & Export ────────────────────────────────────────────────────────
DB_PATH    = os.path.join(BASE_DIR, "article_db.sqlite")
EXPORT_DIR = os.path.join(BASE_DIR, "export_vendosys")

DIRS = {
    "in":         os.path.join(BASE_DIR, "in"),
    "in2":        os.path.join(BASE_DIR, "in2"),
    "in_bme":     os.path.join(BASE_DIR, "in_BME"),
    "vertrieb":   os.path.join(BASE_DIR, "in_vertrieb"),
    "logs":       os.path.join(BASE_DIR, "logs"),
    "sql":        os.path.join(BASE_DIR, "sql"),
    "unzip":      os.path.join(BASE_DIR, "unzip"),
    "pim_export": os.path.join(BASE_DIR, "pim_export"),
    "export_kundenkataloge": os.path.join(BASE_DIR, "export_kundenkataloge"),  # Reiter "Kundenkataloge" (Archiv je Profil)
    "article_rights": os.path.join(BASE_DIR, "export_artikelrechte"),
    "brickfox":   os.path.join(BASE_DIR, "brickfox"),
    "ndw_share":  r"\\obs.abe-brands.de\OBS\data\DOWNLOADS\780104811",
    "pim_export_mgmt_share": r"\\mgmt.abe-brands.de\daten\06_Alle\Austausch\S.Berlin",
    "pim_export_obs_share":  r"\\obs.abe-brands.de\obs\data\DOWNLOADS\780102150",
    "sc_bilder_zips": "",   # Ordner mit GRAPHIK1.ZIP...GRAPHIK9.ZIP (Softcarrier Bild-Patch)
    "sc_bilder_dir":  "",   # alternativ: bereits entpackter Bilder-Ordner
    # Büroring-Bestand aus dem EDI-Netzlaufwerk (Dateipfad). Wird vom Task
    # "eBay – Bestand aus BestandBueroring.csv" nach in_BME kopiert und hat
    # dort Vorrang vor der per FTP geladenen Datei. Leer = nur FTP-Datei.
    "brg_bestand_edi": r"\\obs\OBS\DATA\EDI\Büroring\BestandBueroring.csv",
}

TOOLS = {
    "7zip":   r"C:\Program Files\7-Zip\7z.exe",
    "winscp": r"C:\Program Files (x86)\WinSCP\WinSCP.com",
}

# ── FTP / SFTP Zugangsdaten ────────────────────────────────────────────────────
# Passwörter hier LEER lassen — sie werden über den Konfigurations-Editor
# in config_user.json gespeichert (gitignored).
# Beim ersten Start: Konfiguration → Verbindungen → Passwörter eintragen.

CONNECTIONS = {
    "bueroring": {
        "host":     "sftp.bueroring.de",
        "user":     "400446-w",
        "password": "",
        "protocol": "sftp",
        "port":     22,
    },
    "nordwest": {
        "host":     "filehub.configo.de",
        "user":     "abe_admin",
        "password": "",
        "protocol": "sftp",
        "port":     22,
    },
    "softcarrier": {
        "host":     "ftp.softcarrier.com",
        "user":     "ABE-GmbH",
        "password": "",
        "protocol": "ftp",
        "port":     21,
    },
    "systeam": {
        "host":     "ftp.systeam.de",
        "user":     "137942",
        "password": "",
        "protocol": "ftp",
        "port":     21,
    },
    "soennecken": {
        "host":     "ftpshop.soennecken.de",
        "user":     "3637700",
        "password": "",
        "protocol": "sftp",
        "port":     22,
    },
    "allago_images": {
        "host":     "217.71.221.27",
        "user":     "wwwadmin",
        "password": "",
        "protocol": "ftp",
        "port":     21,
        "remote_path_thumbs":    "/sites/images/allago/thumbnails/generate/",
        "remote_path_category":  "/sites/images/allago/category/",
        "remote_path_products":  "/sites/products/catalog_products/",
        "remote_path_documents": "/sites/product_files/",
    },
    "officexl_images": {
        "host":     "217.71.221.26",
        "user":     "wwwadmin",
        "password": "",
        "protocol": "ftp",
        "port":     21,
        "remote_path_thumbs":    "/sites/images/officexl/thumbnails/generate/",
        "remote_path_category":  "/sites/images/officexl/category/",
        "remote_path_products":  "/sites/products/catalog_products/",
        "remote_path_documents": "/sites/product_files/",
    },
    "mercateo": {
        "host":     "sftp.unite.services",
        "user":     "KaenguruhDE",
        "password": "",
        "protocol": "sftp",
        "port":     22,
        "remote_path": "/catalog/32WQS/",
    },
    "backup": {
        "host":     "",
        "user":     "",
        "password": "",
        "protocol": "sftp",
        "port":     22,
        "remote_path": "/",
        "_comment": "Ziel für Backup/Restore (config_user.json, .fernet.key, "
                    "article_db.sqlite, live editierte Config-CSVs – alles was "
                    "nicht in Git liegt). Für Server-Umzug per FTP.",
    },
    # ── eBay API (Developer-Programm) ────────────────────────────────────────
    # Keys aus developer.ebay.com → Application Keys. client_secret und
    # refresh_token über den Konfigurations-Editor eintragen bzw. per
    # "eBay-Anmeldung" erzeugen. "environment" in "ebay" entscheidet, welches
    # Keyset die eBay-API-Tasks verwenden: sandbox (Test) oder production (Live).
    "ebay": {
        "host":          "api.ebay.com",
        "protocol":      "ebay-api",
        "environment":   "sandbox",
        "client_id":     "",
        "client_secret": "",
        "dev_id":        "",
        "ru_name":       "",
        "refresh_token": "",
        "site_id":       "77",
    },
    # Conrad-Marktplatz (Mirakl): Spezifikation, später Produkt-/Angebotsupload.
    # host = Mirakl-URL (https://<instanz>.mirakl.net), api_key aus Mirakl-Backoffice → Profil.
    "conrad_mirakl": {
        "host":        "https://conradb2b-prod.mirakl.net",   # laut Conrad-Seller-Doku (Abschnitt API)
        "protocol":    "mirakl-api",
        "api_key":     "",
        "shop_id":     "",
        "auth_header": "Authorization",
        "auth_prefix": "",
        "allow_write": "false",       # true erst, wenn Uploads zu Conrad freigegeben sind (sonst nur lesen)
    },
    # Kaufland-Marktplatz (Seller API): Spezifikation, Aufträge, spätere Anbindung. Zugang im Seller-Portal:
    # Shop-Einstellungen → API (Client-Key + Secret-Key).
    "kaufland_api": {
        "host":        "sellerapi.kaufland.com",
        "protocol":    "kaufland-api",
        "client_key":  "",
        "secret_key":  "",
        "storefront":  "de",
        "allow_write": "false",       # true erst, wenn Uploads zu Kaufland freigegeben sind (sonst nur lesen)
    },
    # OTTO Market (REST): Aufträge, Kategorien/Marken. Zugang: OTTO Partner Connect (OPC) → API-Zugriff → Neue App
    # (Client-ID + Client-Secret). host: api.otto.market (live) oder sandbox.api.otto.market (Test).
    "otto_api": {
        "host":          "api.otto.market",
        "protocol":      "otto-api",
        "client_id":     "",
        "client_secret": "",
        "scope":         "orders products",
        "allow_write":   "false",     # true erst, wenn Uploads zu OTTO freigegeben sind (sonst nur lesen)
    },
    # ManoMano (Partners API, REST): Aufträge, später Angebote/Kategorien. Zugang: ManoMano-Toolbox → Einstellungen →
    # API-Schlüssel (nur bei der Erstellung sichtbar). seller_contract_id leer = alle aktiven Verträge des Schlüssels.
    "manomano_api": {
        "host":               "partnersapi.manomano.com",     # Test: partnersapi.sandbox.manomano.com
        "protocol":           "manomano-api",
        "api_key":            "",
        "seller_contract_id": "",
        "allow_write":        "false",
    },
    "ebay_sandbox": {
        "host":          "api.sandbox.ebay.com",
        "protocol":      "ebay-api",
        "client_id":     "",
        "client_secret": "",
        "dev_id":        "",
        "ru_name":       "",
        "refresh_token": "",
        "site_id":       "77",
    },
    "erp_mysql": {
        "host":     "",
        "user":     "",
        "password": "",
        "database": "",
        "protocol": "mysql",
        "port":     3306,
        "_comment": "ERP-DB für Preisabgleich Mercateo-Unite (Preislisten MERCATEO_PRICE_LIST_NRS)",
    },
    "brickfox_bmecat": {
        "host":     "abe.brickfox.net",
        "user":     "c_abe_ftp_2",
        "password": "",
        "protocol": "ftp",
        "port":     21,
        "remote_path": "/incoming",
        "_comment": "BMEcat-XMLs → Brickfox /incoming",
    },
    "brickfox_csv_erp": {
        "host":     "abe.brickfox.net",
        "user":     "c_abe_ftp_3",
        "password": "",
        "protocol": "ftp",
        "port":     21,
        "remote_path": "/incoming",
        "_comment": "Nur v_stock, v_price – schneller ERP-Import",
    },
    "brickfox_csv_exchange": {
        "host":     "abe.brickfox.net",
        "user":     "c_abe_ftp_5",
        "password": "",
        "protocol": "ftp",
        "port":     21,
        "remote_path": "/incoming",
        "_comment": "Stammdaten, Attribute, Kanalzuweisung – langsamer",
    },
}

# ── Statische Artikel für Bestandsdaten (aus PS1 portiert) ────────────────────
# Vollständige Liste in lib/bestandsdaten.py
AVAILABILITY_FILE   = "availability-data-catalog-32WQS.csv"

# ── Mercateo-Unite: Preislisten im ERP für Preis-Update im BME-1.2-Katalog ────
# Pflegbar über Konfiguration → Verbindungen → "Unite-Preisliste(n)" (config_user.json)
MERCATEO_PRICE_LIST_NRS = [601307]
# ── Brickfox-Marktplatzpreise aus dem ERP (Task "Büroring – Bestand+Preis") ──
# Je Preisspalte der Bestand_und_Preise.xlsx: Preislistennummer(n) im ERP
# (mehrere mit Komma, niedrigster Preis gewinnt) und Modus:
#   netto  = pl_vk1 unverändert
#   brutto = pl_vk1 × (1 + MwSt-Satz des Artikels)
# Leere Preisliste = Spalte kommt weiterhin aus dem Excel-Reiter (VLOOKUP).
# Artikel ohne ERP-Preis erhalten 0 → zugehörige Marktplatz-Flags = 0.
# ERP nicht erreichbar → Excel-Wert bleibt (Warnung im Log).
# Pflege über Konfiguration → Pfade & Tools → "Brickfox-Preise aus ERP".
BRICKFOX_ERP_PRICES = {
    "cr_de_preisliste": "602285",   # Conrad (+ Portal 19)
    "cr_de_modus":      "brutto",   # laut Vertrieb brutto
    "kl_de_preisliste": "",         # Kaufland DE
    "kl_de_modus":      "netto",
    "kl_at_preisliste": "",         # Kaufland AT
    "kl_at_modus":      "netto",
    "kl_fr_preisliste": "",         # Kaufland FR
    "kl_fr_modus":      "netto",
    "ne_de_preisliste": "",         # Netto DE (+ Marktkauf 16)
    "ne_de_modus":      "netto",
}
# Dateiname des BME-1.2-Katalogs in in_BME (Datum wechselt) – Suchmuster für Task
MERCATEO_CATALOG_XML_PATTERN = "kaenguruh und bunte ware *.xml"

# ── Zusatz-Features (postprocess_features.csv): Zieleinheiten ─────────────────
# Beim Einlesen werden Maße/Gewichte auf diese Einheiten umgerechnet, weil
# Brickfox/Marktplätze nur den Zahlenwert übernehmen. Schlüssel = FNAME
# (Groß-/Kleinschreibung egal). Erlaubt: mm, cm, m (Maße) und g, kg (Gewicht).
# Gewicht-Einheit bei Conrad/Brickfox bitte prüfen (kg oder g) und hier setzen.
FEATURE_TARGET_UNITS = {
    "Länge":       "mm",
    "Breite":      "mm",
    "Höhe":        "mm",
    "Tiefe":       "mm",
    "Durchmesser": "mm",
    "Gewicht":     "kg",
}

# ── Brickfox-Textregeln (nur Brickfox-Kopie der Merge-XML) ────────────────────
# Marktplatz-Anforderungen (Netto): werden bei jedem Merge-Lauf auf eine Kopie
# bueroring_merged_brickfox.xml angewendet, die als bueroring.xml nach Brickfox
# geht. DB/Viewer/VENDOSYS-Export bleiben unverändert. Details: lib/brickfox_textfix.py
BRICKFOX_TEXT_RULES = {
    "beschreibung_absaetze":   True,   # Absätze aus "Langbeschreibung (Online)" (Leerzeilen)
    "satzzeichen_leerzeichen": True,   # "Vögel.Der" → "Vögel. Der"
    "titel_menge":             True,   # Feature "Inhalt" (≠ 1) an den Titel anhängen
}

# ── Abgeleitete Features ──────────────────────────────────────────────────────
# Ursprungsregion ergänzen, wenn das Feature "Ursprungsland" einen dieser Werte
# hat und noch keine "Ursprungsregion" vorhanden ist (Groß-/Kleinschreibung
# egal). Gilt für DB-Import, Export, Merge (Brickfox-XML) und den Task
# "Zusatz-Features in DB einspielen". Leer = keine Ableitung.
ORIGIN_REGION_DEFAULTS = {
    "DE":          "05",
    "Deutschland": "05",
}

# ── Maße/Gewicht vereinheitlichen (lib/dimension_normalize.py) ────────────────
# Maß-Features (FEATURE_TARGET_UNITS) ohne FUNIT bekommen die Einheit aus einem
# Träger-Feature des Artikels (Nordwest: "Maßeinheit" = MM/CM/M für Längen,
# "Gewichtseinheit" = G/KG für Gewicht); die Träger werden danach entfernt.
DIMENSION_UNIT_CARRIERS = {
    "Maßeinheit":      ["Länge", "Breite", "Höhe", "Tiefe", "Durchmesser"],
    "Gewichtseinheit": ["Gewicht"],
}
# Ohne FUNIT und ohne Träger: angenommene Einheit (Gewicht absichtlich nicht –
# g oder kg ist ohne Angabe nicht zu raten, der Wert bleibt dann ohne Einheit).
DIMENSION_DEFAULT_UNITS = {
    "Länge": "mm", "Breite": "mm", "Höhe": "mm", "Tiefe": "mm", "Durchmesser": "mm",
}

# ── Datenlücken je Marke (Task "Datenlücken je Marke auswerten") ──────────────
# Feature-Namen (FNAME, wie in der DB), deren Fehlen je Artikel gezählt wird.
# Bild und Langbeschreibung werden immer zusätzlich geprüft.
GAP_CHECK_FEATURES = ["Länge", "Breite", "Höhe", "Gewicht", "Ursprungsland"]

# ── Manueller Import ("BMEcat laden"): Lieferantenkürzel (Präfix) ─────────────
# Beim manuellen Import eines freien Katalogs wird das Kürzel vor die
# Artikelnummer gesetzt (product_id = Kürzel + SUPPLIER_AID). Export, Bildnamen
# und Katalog-IDs leiten das Präfix daraus ab – genau wie bei BRG/SOC/NDW.
# Schlüssel = SUPPLIER_NAME aus der Datei (Groß-/Kleinschreibung egal).
# Im Dialog wird das Kürzel vorgeschlagen und kann geändert werden; die
# Auswahl wird in config_user.json (manual_import_prefixes) gemerkt.
MANUAL_IMPORT_PREFIXES = {
    "W.Söhngen GmbH": "SOG",
}

# ── BMEcat-Merge ──────────────────────────────────────────────────────────────
MERGE = {
    "udx_src":   r"bueroring.xml",           # ABE-Datei (UDX + ECLASS-Features)
    "basis_src": r"bueroring_basis.xml",     # Hauptkatalog
    "out_file":  r"bueroring_merged.xml",    # Ausgabe
    "keywords":  r"keywords_exploded.csv",   # Keywords-Tabelle (relativ zu BASE_DIR)
}

# ── ATP-Bestandsdaten (OBS-Archiv) ────────────────────────────────────────────
# Netzwerkpfad zum Archivverzeichnis mit 102_atp*.zip-Dateien
ATP_ARCHIVE_DIR = r"\\obs.abe-brands.de\OBS\data\VERFUG\Archiv"

# ── KI-Anreicherung (optional) ────────────────────────────────────────────────
AI_ENRICHMENT = {
    "enabled":        False,    # Gesamt-Schalter
    "model":          "claude-haiku-4-5-20251001",
    "max_articles":   200,      # max. Artikel pro Lauf (Kostenkontrolle)
    "min_desc_len":   20,       # Kurzbeschreibungen kürzer → Kandidat
    "tasks": {
        "improve_desc_short": True,
        "improve_desc_long":  True,
        "normalize_mfr":      True,
        "suggest_keywords":   True,
    }
}

# ── BFSG-Barrierefreiheit (optional) ─────────────────────────────────────────
# Einzelne Schritte per True/False steuerbar
BFSG = {
    "enabled":          False,  # Gesamt-Schalter — auf True setzen zum Aktivieren
    "alt_text":         True,   # MIME_ALT aus DESCRIPTION_SHORT befüllen
    "clean_desc_short": True,   # AID-Suffix wie "(CASFX87DEX)" aus Titeln entfernen
    "remove_html":      True,   # &lt;br&gt; und HTML-Tags aus DESCRIPTION_LONG
    "foreign_keywords": False,  # Fremdsprachige Keywords entfernen (langdetect nötig)
}
# Auf enabled=True setzen und SMTP-Daten eintragen um nach jedem Lauf
# eine Zusammenfassung per Mail zu erhalten (Standard: nur bei Fehlern).
NOTIFICATION = {
    "enabled":    False,
    "smtp_host":  "smtp.example.com",
    "smtp_port":  587,
    "smtp_user":  "",
    "smtp_pass":  "",
    "smtp_tls":   True,
    "from":       "bmecat-tool@abe-brands.de",
    "to":         ["admin@abe-brands.de"],
    "on_success": False,          # True = auch bei fehlerfreiem Lauf senden
}

# ── Artikel-Schwellwerte für XML-Validierung ──────────────────────────────────
# Warnung wenn die Artikelanzahl in einer Datei unter diesen Wert fällt.
ARTICLE_THRESHOLDS = {
    "bueroring_merged.xml":    20000,
    "soft-carrier_merge.xml":  60000,
    "arbeitsschutz.xml":        5000,
    "werkstatt.xml":           10000,
    "werkzeugtechnik.xml":     40000,
}


# ── Eigene Absenderdaten für die openTRANS-Vorschau der Aufträge (Reiter Portale → Aufträge) ──────────────────
# Erscheinen als Lieferant (supplier) in der Bestell-Vorschau. Nur Anzeige, es wird nichts gesendet.
# Unite/Mercateo: Bestellungen kommen als openTRANS per E-Mail. Mails (.eml) oder die XML-Dateien hier ablegen;
# leer = Ordner "orders_unite" im Tool-Verzeichnis. Nur lesend.
UNITE_ORDERS_DIR = ""

OPENTRANS_SUPPLIER = {"id": "", "name": "", "street": "", "zip": "", "city": "", "country": "DE"}
