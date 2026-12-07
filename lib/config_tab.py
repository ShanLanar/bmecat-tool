# lib/config_tab.py – Konfigurationseditor-Reiter
#
# Zeigt alle Konfigurations-CSVs und YAML-Dateien in einem Editor.
# Große Dateien (> MAX_BYTES) werden nur teilweise angezeigt, aber vollständig
# gespeichert (postprocess_prices.csv mit 73K Zeilen z. B. nicht manuell editieren).

import os
import tkinter as tk
from tkinter import ttk, messagebox

_FONT      = ("Segoe UI", 10)
_FONT_MONO = ("Consolas", 9)
_FONT_SM   = ("Segoe UI", 8)
_FONT_HEAD = ("Segoe UI Semibold", 10)

MAX_DISPLAY_BYTES = 64_000   # ab hier: Datei wird nur teilweise angezeigt


# ── Konfigurationsdateien mit Beschreibungen ─────────────────────────────────

CONFIG_FILES = [
    # (Dateiname, Kurztitel, Kategorie, Ausführliche Beschreibung)

    # ── Allgemein ───────────────────────────────────────────────────
    (
        """\
supplier_config.yaml""",
        """\
Lieferanten-Konfiguration""",
        """\
Allgemein""",
        """\
Zentrale Konfigurationsdatei für alle Lieferanten.

Für jeden Lieferanten (Büroring, Nordwest, Softcarrier …) sind hier
eingetragen:
  • FTP-/SFTP-Host, Port, Benutzer, Passwort
  • Pfade auf dem Server (Download-Verzeichnis)
  • Lokale Zielpfade
  • Präfix (BRG / NDW / SOC) – wird MIME-Source, ART_ID_TO und
    CATALOG_SUB_GROUP_ID vorangestellt
  • Upload-Ziele (Brickfox-API-URL, Credentials)
  • enabled: true/false – deaktiviert einen Lieferanten komplett

Format: YAML.  Nach Änderung muss das Tool neu gestartet werden.
"""
    ),
    (
        """\
description_regex.csv""",
        """\
Beschreibungs-Regex (vor Import)""",
        """\
Allgemein""",
        'Regex-Ersetzungen für DESCRIPTION_SHORT/DESCRIPTION_LONG – laufen beim\nDB-Import, BEVOR der Artikel in die Datenbank geschrieben wird.\n\nSpalten:\n  • field        short | long | both\n  • pattern      Python-Regex\n  • replacement  Ersetzungstext (Rückreferenzen \\1, \\2 ... erlaubt)\n  • flags        optional, aktuell nur "i" (case-insensitive)\n\nRegeln werden in Dateireihenfolge nacheinander angewendet (Regel 2 sieht\nschon das Ergebnis von Regel 1). Kommentarzeilen beginnen mit #.\n\nBeispiel: alle Vorkommen von "Büroring" aus der Kurzbeschreibung entfernen:\n  short,Büroring,,i\n'
    ),
    (
        """\
supplier_priority.csv""",
        """\
EAN-Dedup-Priorität""",
        """\
Allgemein""",
        """\
Bestimmt welcher Lieferant 'gewinnt' wenn mehrere Lieferanten
denselben Artikel (gleiche EAN) ausliefern.

Spalten:
  supplier   – Lieferant
  priority   – Numerisch, kleiner = höhere Priorität

Aktuell:
  BRG (Büroring)    → 1  (höchste Priorität)
  SOC (Softcarrier) → 2
  NDW (Nordwest)    → 3/4/5

Wenn zwei Lieferanten dieselbe EAN haben, wird der Artikel des Lieferanten
mit der kleineren Prioritätszahl exportiert, der andere wird unterdrückt.
"""
    ),

    # ── Bestand & Sichtbarkeit ──────────────────────────────────────
    (
        """\
postprocess_blacklist.csv""",
        """\
Artikel-Blacklist""",
        """\
Bestand & Sichtbarkeit""",
        """\
Liste von Artikeln, die beim Export IMMER übersprungen werden.

Einträge:
  • Einfache Artikel-ID (Supplier-AID, ohne Präfix): BMCLSK2025T1
  • Mit Präfix (product_id):                         BRGBMCLSK2025T1
  • Glob-Wildcards erlaubt:                          *GRATIS*

Kommentarzeilen beginnen mit #.
Beim Export werden übereinstimmende Artikel nicht in den VENDOSYS-XML
geschrieben.  Der gezählte Wert "N Blacklist" im Export-Log zeigt wie viele
Artikel übersprungen wurden.

Typische Einträge:
  • Artikel die dauerhaft nicht lieferbar sind
  • Werbeware / Gratisartikel
  • Saisonartikel die außer Saison nicht gelistet werden sollen
"""
    ),
    (
        """\
postprocess_offline.csv""",
        """\
Artikel offline setzen (bleiben im Export)""",
        """\
Bestand & Sichtbarkeit""",
        """\
Liste von Artikeln, die WEITER exportiert werden, aber mit ONLINE=0.

Unterschied zur Blacklist: die Blacklist lässt den Artikel komplett aus
dem Export weg. Diese Liste hier exportiert ihn ganz normal, setzt aber
<ONLINE>0</ONLINE> – der Artikel bleibt im Shop erhalten (URL, SEO,
Bestellhistorie, Bewertungen), wird aber als nicht verkäuflich markiert.

Einträge:
  • Einfache Artikel-ID (Supplier-AID, ohne Präfix): BMCLSK2025T1
  • Mit Präfix (product_id):                         BRGBMCLSK2025T1
  • Glob-Wildcards erlaubt:                          *GRATIS*

Kommentarzeilen beginnen mit #.
"""
    ),
    (
        """\
static_articles.csv""",
        """\
Fixe Bestände (Büroring)""",
        """\
Bestand & Sichtbarkeit""",
        """\
Trägt für einzelne Artikel einen fixen Bestand ein, unabhängig vom
tatsächlich gemeldeten Lieferbestand (br-bestand.csv von Büroring).

Spalten (ohne Kopfzeile, Semikolon-getrennt):
  SUPPLIER_AID   – native Artikel-ID OHNE Präfix (wie in br-bestand.csv)
  STOCK          – fixer Bestand, z. B. 2

Wird in erstelle_bestandsdaten() (lib/bestandsdaten.py) NACH dem
dynamischen Feed angewendet und gewinnt daher immer – auch wenn der
Artikel zusätzlich noch im echten Feed steht.

Suchreihenfolge beim Laden:
  1. BASE_DIR/static_articles.csv   (diese Datei hier – hat Vorrang)
  2. lib/static_articles.csv        (Standardlieferung, falls 1. fehlt)

Fließt sowohl in availability-data-catalog-32WQS.csv als auch (bei
Mindest-Abgleich) in 32WQS_conditionsfile.csv ein.
"""
    ),

    # ── Preise ──────────────────────────────────────────────────────
    (
        """\
postprocess_prices.csv""",
        """\
Preisformeln (SOC ~73 K Artikel)""",
        """\
Preise""",
        """\
Per-Artikel-Preisformeln.  Wird VOR dem Export auf den net_list-Preis
aus dem BMEcat angewendet.

Spalten:
  supplier          – Lieferant (z. B. Softcarrier); leer = alle
  product_id_pattern – product_id (mit Präfix, Glob erlaubt)
  formula           – Rechenformel:  *1.5  |  +2.00  |  fixed:9.99
  to_type           – Preistyp im Export-XML (z. B. nrp)
  date_from         – Gültig-ab-Datum
  date_to           – Gültig-bis-Datum

Softcarrier-Einträge (73 K Zeilen, generiert aus SQL-Skript):
  Faktor 1.08–1.70 je nach Artikel.  Nicht manuell bearbeiten –
  bei Preisänderungen das SQL-Skript neu einspielen.

Büroring-Preise laufen über postprocess_price_types.csv (globale Regel).

⚠  Diese Datei ist zu groß für die vollständige Anzeige im Editor.
   Die ersten 200 Zeilen werden angezeigt.
"""
    ),
    (
        """\
postprocess_price_types.csv""",
        """\
Preistyp-Konvertierung""",
        """\
Preise""",
        """\
Konvertiert Preistypen global pro Lieferant.

Spalten:
  supplier              – Lieferant (leer = alle)
  from_type             – Quelltyp (z. B. net_list)
  to_type               – Zieltyp  (z. B. nrp)
  date_from             – Gültig ab (ISO-Datum, leer = kein Eintrag)
  date_to_offset_days   – Gültig bis = heute + N Tage

Aktuell konfiguriert:
  Büroring:  net_list → nrp,  ab 2024-01-01,  +365 Tage ab heute

Der Export schreibt immer price_type="net_customer" im VENDOSYS-XML.
Diese Konvertierung setzt nur den internen DB-Typ für die Zwischenbuchführung.
"""
    ),

    # ── Katalog & Kategorien ────────────────────────────────────────
    (
        """\
softcarrier_it_groups.csv""",
        """\
Softcarrier IT-Kategorien (Artikelrechte)""",
        """\
Katalog & Kategorien""",
        """\
Liste von Softcarrier-Katalog-Gruppen-IDs (catalog_group_id), die dem
Katalog "IT" statt "Freizeit & Hobby" (FR) zugeordnet werden – für den
Artikelrechte-Export (Allago + OfficeXL).

Spalte: group_id

Ein Softcarrier-Artikel landet im IT-Export, wenn seine catalog_group_id
in dieser Liste steht – sonst im FR-Export (Freizeit & Hobby).

Übernommen 1:1 aus der alten SQL-Query. Neue Softcarrier-Kategorien, die
hier nicht eingetragen sind, landen automatisch in FR – bewusst so
akzeptiert (gleiche Systematik wie bei fehlenden Preisformeln).
"""
    ),
    (
        "custom_categories.csv",
        "Kategorien (Shop-Export)",
        "Katalog & Kategorien",
        """\
Kategorien-Export des Shops: Zentralshop-Baum und alle Lieferantenbäume
(BRG…, SOC…, NDW…) in einer Datei. Grundlage für den Reiter „Kategorien“
(Baumansicht, Artikelzahlen, Ziel-Mapping), den Kategorie-Check beim
Katalogimport und die Spalten „Alt. Kategorie“ im Viewer-Excel.

Spalten (Semikolon):
  category_code          Code; bei Lieferanten Präfix + GROUP_ID (BRG65019)
  original_name/parent   wie vom Lieferanten geliefert
  name/parent            aktueller Stand im Shop (umbenannt / umgehängt)
  online                 1/0
  product_category_code  ZIEL: Artikel dieser Kategorie werden im Shop in
                         dieser Kategorie gezeigt (Lieferant → Zentralshop)
  ranking, original_online  werden unverändert durchgereicht

Im Reiter „Kategorien“ lässt sich das Ziel ändern; „Speichern“ schreibt
die Datei zurück (Backup in logs/). Danach wie gewohnt in den Shop laden.
"""
    ),
    (
        """\
postprocess_categories.csv""",
        """\
Katalog-Zuordnung (Override)""",
        """\
Katalog & Kategorien""",
        """\
Weist einzelnen Artikeln manuell eine andere Kataloggruppe zu.

Spalten:
  product_id          – product_id (mit Präfix)
  catalog_group_id    – Neue Root-Katalog-ID
  catalog_sub_group_id – Neue Sub-Katalog-ID

Wird verwendet wenn ein Lieferant einen Artikel in der falschen
Kategorie ausliefert und eine manuelle Korrektur nötig ist.
Die hier eingetragene Kategorie überschreibt die aus dem BMEcat.
"""
    ),
    (
        """\
postprocess_catalog_remap.csv""",
        """\
Katalog-Neuordnung (Export)""",
        """\
Katalog & Kategorien""",
        """\
Benennt Katalog-IDs beim Export um (ohne die DB zu ändern).

Spalten:
  supplier      – Lieferant (leer = alle)
  old_group_id  – Bisherige group_id
  new_group_id  – Neue group_id im Export-XML

Wird angewendet NACH dem Katalogbaum-Lookup, kurz vor dem XML-Schreiben.
Nützlich wenn VENDOSYS/Brickfox andere Kategorie-IDs erwartet als
im BMEcat geliefert werden, ohne die importierten Daten zu verändern.
"""
    ),
    (
        "channels/channel_category_mapping.csv",
        "Marktplatz-Kategorie-Mapping",
        "Katalog & Kategorien",
        """\
Bildet interne Lieferanten-Kategoriecodes (catalog_group_id /
catalog_sub_group_id) auf die Kategoriesysteme der Zielmarktplätze ab:
eBay, Kaufland, Conrad (Mirakl), ManoMano (Mirakl), Unite/Mercateo.

Spalten:
  supplier_category_code  – Lieferanten-Kategoriecode (z.B. 104139)
  supplier_category_name  – Klartext (informativ)
  ebay_category_id        – eBay Leaf-Kategorie-ID
  kaufland_category_id    – Kaufland-Kategorie-ID
  mirakl_conrad_category  – Conrad-Kategoriecode (Mirakl)
  mirakl_mano_category    – ManoMano-Kategoriecode (Mirakl)
  unite_category          – Unite/Mercateo-Kategorie

Wird gepflegt über den Task "Kanal-Kategorie-Mapping" (neue Codes
werden automatisch als Leerzeile ergänzt, Lücken werden gemeldet) und
über "eBay – Kategorie-Mapping aus Altdatei lernen" (befüllt nur leere
ebay_category_id-Zellen, überschreibt nie vorhandene Werte).
"""
    ),
    (
        "channels/eclass_channel_mapping.csv",
        "eClass → Marktplatz-Kategorie-Mapping",
        "Katalog & Kategorien",
        """\
Alternative zu channel_category_mapping.csv: bildet eClass-Endknoten
(statt Lieferanten-Kategoriecodes) auf Marktplatz-Kategorien ab – eine
eClass-ID gilt dann lieferantenübergreifend für alle Artikel mit dieser
Klassifikation. Deutlich weniger Pflegeaufwand, setzt aber eine
abgeschlossene "ECLASS-Analyse" voraus.

Spalten:
  eclass_id, eclass_version, eclass_name, example_article,
  article_count, ebay_category_id, kaufland_category_id,
  mirakl_conrad_category, mirakl_mano_category, unite_category

Wird über den Task "ECLASS → Kanal-Mapping" gepflegt.
"""
    ),

    # ── Features (FNAME/FVALUE) ─────────────────────────────────────
    (
        """\
udx_inject.csv""",
        """\
UDX-Injektion (vor Import)""",
        """\
Features (FNAME/FVALUE)""",
        """\
Trägt UDX.SOE.EPAG_ID / UDX.SOE.SELECTIONFEATURE für einzelne Artikel
nach, falls der Lieferant sie nicht selbst mitliefert. Läuft beim
DB-Import, VOR dem Schreiben in die Datenbank.

Wichtig: wird NUR eingetragen, wenn der Artikel in der Quelle noch
KEINE USER_DEFINED_EXTENSIONS hat – existieren dort schon welche, bleibt
die Quelle unangetastet (kein Überschreiben).

Spalten:
  • supplier_pid       native Artikel-ID ohne Präfix, z.B. BRG103213
  • epag_id            optional
  • selectionfeature   optional (mind. eine der beiden Spalten angeben)

Kommentarzeilen beginnen mit #.
"""
    ),
    (
        """\
postprocess_features.csv""",
        """\
Zusatz-Features (Maße, Gewicht, ...)""",
        """\
Features (FNAME/FVALUE)""",
        """\
Zusätzliche ARTICLE_FEATURES pro Artikel, die beim VENDOSYS-Export
ergänzt werden – z. B. Länge/Breite/Höhe/Gewicht aus einer Lieferanten-
Datei. Existiert im Artikel bereits ein Feature mit gleichem FNAME, wird
dessen Wert/Einheit ersetzt; sonst wird das Feature hinten angehängt
(FUSAGE 1, FSEARCHABLE 1).

Spalten (Semikolon, UTF-8):
  product_id    – Artikel-ID mit Präfix, z. B. BRGAIR2899555003
  supplier_pid  – alternativ: native ID ohne Präfix (wenn product_id leer)
  fname         – Feature-Name, z. B. Länge
  fvalue        – Wert, z. B. 165 (Dezimalpunkt)
  funit         – Einheit, z. B. mm / kg (optional)

Büroring-Maßdatei (artnr;laenge;breite;hoehe;gewicht) umwandeln:
  python tools/brg_masse_to_features.py "BRG-Artikelmaße.csv"
Die Zeilen werden in diese Datei gemischt; andere Einträge bleiben.
"""
    ),
    (
        """\
postprocess_features_global.csv""",
        """\
Globale Zusatz-Features (an alle Artikel)""",
        """\
Features (FNAME/FVALUE)""",
        """\
Hängt ein fehlendes Feature mit festem Wert an JEDEN Artikel – oder an alle
eines Lieferanten bzw. Musters –, ohne Artikelnummern aufzulisten.

Spalten (Semikolon, UTF-8):
  scope   – alle  |  Lieferantenkürzel (z. B. BRG = product_id beginnt
            mit BRG)  |  Muster mit * oder ? (auf product_id/supplier_pid,
            z. B. SOC* oder *GRATIS*)
  fname   – Feature-Name, z. B. Garantie
  fvalue  – Wert, z. B. 24 Monate
  funit   – Einheit (optional; Maße/Gewicht werden auf mm/kg vereinheitlicht)
  mode    – ergänzen (Standard: nur wenn das Feature fehlt oder leer ist)
            oder ersetzen (Wert immer überschreiben)

Beispiele:
  alle;Ursprungsland;DE;;ergänzen
  BRG;Garantie;24 Monate;;ergänzen
  SOC*;CE-Konformität;Ja;;ersetzen

Wirkt dauerhaft beim DB-Import und für bereits vorhandene Artikel über den
Task "Zusatz-Features & Marken in DB einspielen"; außerdem im Shop-
Postprocessing (Kundenkataloge, Exporte). Zeilen in postprocess_features.csv
(pro Artikel) gehen vor. Kommentarzeilen beginnen mit #.
"""
    ),
    (
        """\
postprocess_brands.csv""",
        """\
Marken umbenennen""",
        """\
Features (FNAME/FVALUE)""",
        """\
Benennt Marken um – MANUFACTURER_NAME und die Feature-Werte „Marke“ /
„Hersteller“. Greift überall: DB-Import, Task „Zusatz-Features & Marken in
DB einspielen“ (vorhandene Artikel), VENDOSYS-Export und Büroring-Merge
(bueroring_merged.xml für Brickfox).

Spalten (Semikolon, UTF-8):
  alt       – Markenname wie geliefert (Groß-/Kleinschreibung egal,
              Wildcards erlaubt: Soenn*)
  neu       – Zielname
  kuerzel   – optional: nur Artikel dieses Lieferanten (BRG, SOC, SOG …);
              leer = alle Lieferanten

Beispiel:
  alt;neu;kuerzel
  Soennecken;SOENNECKEN;
  W. Söhngen GmbH;Söhngen;SOG
  Pelikan*;Pelikan;BRG

Die erste passende Zeile gewinnt. Kommentarzeilen beginnen mit #.
"""
    ),
    (
        """\
postprocess_fname_blacklist.csv""",
        """\
FNAME-Blacklist (Feature-Filter)""",
        """\
Features (FNAME/FVALUE)""",
        """\
Liste von FNAMEs (Feature-Namen), die beim Export IMMER oder bedingt
aus den Artikeln entfernt werden – z. B. interne/redaktionelle Felder,
die nicht im Shop angezeigt werden sollen.

Spalten:
  fname   – Feature-Name (Wildcards * und ? erlaubt, z. B. *intern*)
  fvalue  – optional. Leer = Feature immer entfernen.
            Gesetzt = nur entfernen wenn FVALUE genau diesem Wert
            entspricht (z. B. "Be Green" nur wenn Wert = CAA017/Nein).

ECLASS-Booleschwerte (CAA016/CAA017) werden sowohl als Rohcode als
auch als bereits übersetzter Text (Ja/Nein) erkannt.

Kommentarzeilen beginnen mit #.
Gross-/Kleinschreibung wird bei fname und fvalue ignoriert.
"""
    ),
    (
        """\
fusage_3_features.csv""",
        """\
FUSAGE=3 Feature-Liste""",
        """\
Features (FNAME/FVALUE)""",
        """\
Liste von Feature-Namen (FNAME) die beim Export FUSAGE=3 bekommen.

FUSAGE-Bedeutung im VENDOSYS-Schema:
  1 = normales Merkmal (wird angezeigt, nicht variantenrelevant)
  3 = variantenrelevant  (Auswahl-Dropdown im Shop, z. B. Farbe, Größe)

Alle anderen Features, die NICHT in dieser Liste stehen, bekommen FUSAGE=1.

~150 Feature-Namen sind eingetragen (Farbe, Strichstärke, Grammatur etc.).
Format: Ein Feature-Name pro Zeile, Kommentarzeilen mit #.
"""
    ),
    (
        """\
udx_fields.csv""",
        """\
UDX → Feature-Mapping (Nordwest)""",
        """\
Features (FNAME/FVALUE)""",
        """\
Steuert welche UDX-Felder aus Nordwest-Artikeln als reguläre
ARTICLE_FEATURES im Export erscheinen und welche als
USER_DEFINED_EXTENSIONS bleiben.

Spalten:
  fname       – Feature-Name (FNAME) wie er in der DB steht
  udx_key     – UDX-Schlüssel für den Export (z. B. LIEFNR)

Nordwest liefert viele proprietäre UDX-Felder (UDX.LIEFNR,
UDX.BEZUGSQUELLE etc.).  Diese Datei ist der Schlüssel der festlegt
welche davon im VENDOSYS-Export als <UDX.SCHLUESSEL> erscheinen.
"""
    ),
    (
        """\
fname_renames.csv""",
        """\
FNAME-Umbenennung""",
        """\
Features (FNAME/FVALUE)""",
        """\
Benennt Feature-Namen (FNAME) beim Import um – BEVOR sie in die DB
geschrieben werden.

Spalten:
  old_fname   – Originalname aus dem BMEcat
  new_fname   – Neuer Name in der DB / im Export

Normalisiert inkonsistente Lieferantennamen
(z. B. 'Strichstaerke' → 'Strichstärke').
Änderungen hier erfordern einen Neu-Import damit die DB aktualisiert wird.
"""
    ),
    (
        """\
fvalue_renames.csv""",
        """\
FVALUE-Umbenennung""",
        """\
Features (FNAME/FVALUE)""",
        """\
Benennt Feature-Werte (FVALUE) beim Import um.

Spalten:
  fname       – Feature-Name (nur für diesen FNAME anwenden)
  old_fvalue  – Originalwert aus dem BMEcat
  new_fvalue  – Neuer Wert in der DB / im Export

Beispiele:
  Farbe, 'blau (hell)' → 'hellblau'
  Ja/Nein-Normalisierung: 'ja' → 'Ja', '1' → 'Ja'

Änderungen erfordern Neu-Import.
"""
    ),
    (
        "ebay_feature_map.csv",
        "eBay Item-Specifics-Mapping",
        "Features (FNAME/FVALUE)",
        """\
Mappt FNAME (Feature-Name in der DB) auf eBay-Item-Specific-Spalten
(„C:Spaltenname“) beim eBay-File-Exchange-Export.

Spalten:
  fname        – Feature-Name wie er in der DB steht
  ebay_column  – Ziel-Spaltenname OHNE „C:“-Präfix, z. B. Farbe

Nur für AUSNAHMEN nötig: stimmt FNAME bereits exakt mit dem
eBay-Spaltennamen überein (z. B. FNAME "Farbe" → Spalte "C:Farbe"),
wird automatisch 1:1 gematcht, ganz ohne Eintrag hier.

C:Marke, C:Herstellernummer und C:EAN werden IMMER direkt aus den
Artikel-Feldern (manufacturer_name/manufacturer_aid/ean) befüllt,
unabhängig von dieser Datei.

Kommentarzeilen beginnen mit #.
"""
    ),

    # ── MIME & Referenzen ───────────────────────────────────────────
    (
        """\
postprocess_media_global.csv""",
        """\
MIME-Regeln global""",
        """\
MIME & Referenzen""",
        """\
Ändert den MIME-Zweck (purpose) von Dateien anhand von Mustern –
gilt für alle Artikel.

Spalten:
  supplier        – Lieferant (leer = alle)
  source_pattern  – Glob auf mime_source (z. B. T_*.pdf)
  old_purpose     – Nur umbenennen wenn purpose diesem Wert entspricht
                    (leer = immer)
  new_purpose     – Neuer Zweck-Wert

Aktuelle Regeln:
  Handsatzseite (NDW)    → others
  T_*.pdf     (NDW)      → override_generated_product_datasheet
  Produktdatenblatt*.pdf (BRG) → override_generated_product_datasheet

Diese Datei wird für wiederkehrende strukturelle Korrekturen genutzt,
die der Lieferant falsch oder inkonsistent ausliefert.
"""
    ),
    (
        """\
postprocess_media.csv""",
        """\
MIME-Overrides per Artikel""",
        """\
MIME & Referenzen""",
        """\
Manuelle MIME-Korrekturen für einzelne Artikel.

Spalten:
  product_id      – product_id (mit Präfix)
  mime_source     – Dateiname des Bildes/Dokuments
  new_purpose     – Neuer Zweck-Wert

Wird nach den globalen Regeln (postprocess_media_global.csv) angewendet
und überschreibt deren Ergebnis für den jeweiligen Artikel.

Wird nur selten benötigt – für seltene Einzelfälle wo ein Lieferant
einen falschen MIME-Zweck für einen bestimmten Artikel ausliefert.
"""
    ),
    (
        """\
postprocess_reference_types.csv""",
        """\
Referenztyp-Umbenennung""",
        """\
MIME & Referenzen""",
        """\
Benennt ARTICLE_REFERENCE-Typen um.

Spalten:
  from_type   – Quell-Typ (z. B. consists_of)
  to_type     – Ziel-Typ  (z. B. others)

Aktuell konfiguriert:
  consists_of  → others
  accessories  → others
  followup     → others

Hintergrund: Brickfox/VENDOSYS erkennt nur bestimmte Referenztypen.
Nicht unterstützte Typen werden zu 'others' umgeschrieben damit sie
im System nicht verworfen werden.
"""
    ),
    (
        """\
postprocess_crosssell.csv""",
        """\
Crosssell-Verbindungen""",
        """\
MIME & Referenzen""",
        """\
Fügt Crosssell-Referenzen zwischen Artikeln ein (oder ergänzt fehlende).

Spalten:
  from_product_id  – Quell-Artikel (product_id mit Präfix)
  to_product_id    – Ziel-Artikel  (product_id mit Präfix)
  ref_type         – Referenztyp   (z. B. similar, accessories)

Bisher leer – wird bei Bedarf befüllt wenn manuell Crosssell-Links
gepflegt werden sollen die nicht im BMEcat enthalten sind.
"""
    ),

    # ── Sonstiges ───────────────────────────────────────────────────
    (
        """\
postprocess_suffixes.csv""",
        """\
AID-Suffix""",
        """\
Sonstiges""",
        """\
Hängt einen Suffix an die SUPPLIER_AID im Export an.

Spalten:
  supplier  – Lieferant
  suffix    – Anzuhängender String

Aktuell leer.  Wird benötigt wenn ein Lieferant dieselbe
supplier_pid für verschiedene Varianten verwendet und ein
Suffix zur Unterscheidung nötig ist.
"""
    ),
]


# ── Config-Tab ────────────────────────────────────────────────────────────────

class ConfigTab:
    def __init__(self, parent: tk.Frame, app, colors: dict):
        self._parent  = parent
        self._app     = app
        self._C       = colors
        self._current = None   # aktuell geladene Datei (voller Pfad)
        self._dirty   = False
        self._full_content: str | None = None  # Original wenn Datei abgeschnitten

        parent.columnconfigure(0, weight=0)
        parent.columnconfigure(1, weight=1)
        parent.rowconfigure(0, weight=1)

        self._build_file_list(parent)
        self._build_editor(parent)

    # ── Dateiliste ────────────────────────────────────────────────────────────

    def _build_file_list(self, parent):
        c   = self._C
        frm = tk.Frame(parent, bg=c["BG2"], width=260)
        frm.grid(row=0, column=0, sticky="nsew")
        frm.grid_propagate(False)
        frm.rowconfigure(1, weight=1)
        frm.columnconfigure(0, weight=1)

        tk.Label(frm, text="Konfigurationsdateien", bg=c["BG2"],
                 fg=c["FG"], font=_FONT_HEAD,
                 pady=8).grid(row=0, column=0, sticky="ew")

        lb_frame = tk.Frame(frm, bg=c["BG2"])
        lb_frame.grid(row=1, column=0, sticky="nsew")
        lb_frame.rowconfigure(0, weight=1)
        lb_frame.columnconfigure(0, weight=1)

        self._listbox = tk.Listbox(
            lb_frame, bg=c["BG3"],
            fg=c.get("FG_INPUT", c["FG"]),
            selectbackground=c["ACCENT"],
            selectforeground="#ffffff",
            activestyle="none",
            font=_FONT_SM, bd=0, relief="flat",
            highlightthickness=0)
        vsb = ttk.Scrollbar(lb_frame, orient="vertical",
                            command=self._listbox.yview)
        self._listbox.configure(yscrollcommand=vsb.set)
        self._listbox.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")

        # _row_map: Listbox-Zeilenindex -> CONFIG_FILES-Eintrag, "pipeline" oder
        # None (Kategorie-Header, nicht selektierbar) – nach Kategorie gruppiert
        # statt einer langen unsortierten Liste, damit man Dateien wiederfindet.
        self._row_map = ["pipeline"]
        self._listbox.insert("end", "  ▶  Pipeline-Übersicht")

        last_category = None
        for fname, title, category, desc in CONFIG_FILES:
            if category != last_category:
                self._row_map.append(None)
                self._listbox.insert("end", f"── {category} ──")
                self._listbox.itemconfig("end", fg=c["FG_DIM"],
                                         selectbackground=c["BG2"],
                                         selectforeground=c["FG_DIM"])
                last_category = category
            self._row_map.append((fname, title, category, desc))
            self._listbox.insert("end", f"    {title}")

        self._listbox.bind("<<ListboxSelect>>", self._on_select)

    # ── Editor ────────────────────────────────────────────────────────────────

    def _build_editor(self, parent):
        c   = self._C
        frm = tk.Frame(parent, bg=c["BG"])
        frm.grid(row=0, column=1, sticky="nsew")
        frm.rowconfigure(2, weight=1)
        frm.columnconfigure(0, weight=1)

        # Titelzeile
        self._title_lbl = tk.Label(
            frm, text="← Datei auswählen", bg=c["BG2"],
            fg=c["FG"], font=_FONT_HEAD, anchor="w",
            padx=10, pady=6)
        self._title_lbl.grid(row=0, column=0, columnspan=2, sticky="ew")

        # Beschreibungs-Box
        self._desc_txt = tk.Text(
            frm, height=6, bg=c["BG2"],
            fg=c.get("FG_INPUT", c["FG"]),
            font=_FONT_SM, wrap="word", relief="flat",
            bd=6, state="disabled",
            insertbackground=c.get("FG_INPUT", c["FG"]))
        self._desc_txt.grid(row=1, column=0, columnspan=2, sticky="ew",
                            padx=2, pady=(0, 2))

        # Text-Editor
        edit_frm = tk.Frame(frm, bg=c["BG"])
        edit_frm.grid(row=2, column=0, columnspan=2, sticky="nsew",
                      padx=2, pady=2)
        edit_frm.rowconfigure(0, weight=1)
        edit_frm.columnconfigure(0, weight=1)

        self._editor = tk.Text(
            edit_frm, bg=c["BG3"],
            fg=c.get("FG_INPUT", c["FG"]),
            insertbackground=c.get("FG_INPUT", c["FG"]),
            font=_FONT_MONO, wrap="none", relief="flat",
            bd=6, undo=True)
        vsb = ttk.Scrollbar(edit_frm, orient="vertical",
                            command=self._editor.yview)
        hsb = ttk.Scrollbar(edit_frm, orient="horizontal",
                            command=self._editor.xview)
        self._editor.configure(yscrollcommand=vsb.set,
                               xscrollcommand=hsb.set)
        self._editor.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        self._editor.bind("<<Modified>>", self._on_edit)

        # Buttons
        btn_frm = tk.Frame(frm, bg=c["BG2"], pady=6)
        btn_frm.grid(row=3, column=0, columnspan=2, sticky="ew")

        def btn(parent, text, cmd, color=None):
            b = tk.Button(
                parent, text=text, command=cmd,
                font=_FONT_SM,
                bg=color or c["BG3"], fg=c["FG"],
                activebackground=c["BG"],
                activeforeground=c["FG"],
                relief="flat", bd=0, cursor="hand2",
                padx=10, pady=4)
            b.pack(side="left", padx=4)
            return b

        btn(btn_frm, "Neu laden",  self._reload_file)
        self._save_btn = btn(btn_frm, "Speichern", self._save_file,
                             color=c["GREEN"])
        self._save_btn.config(fg="#fff")
        btn(btn_frm, "🔐 Passwort verschlüsseln", self._encrypt_password)

        self._status_lbl = tk.Label(btn_frm, text="", bg=c["BG2"],
                                    fg=c["FG_DIM"], font=_FONT_SM)
        self._status_lbl.pack(side="right", padx=10)

        self._warn_lbl = tk.Label(frm, text="", bg=c["YELLOW"],
                                  fg="#222", font=_FONT_SM, pady=3)
        # wird erst eingeblendet wenn nötig

    # ── Datei auswählen ───────────────────────────────────────────────────────

    def _on_select(self, _event=None):
        sel = self._listbox.curselection()
        if not sel:
            return
        idx   = sel[0]
        entry = self._row_map[idx]
        if entry is None:
            # Kategorie-Header ist nicht selektierbar – Auswahl verwerfen
            self._listbox.selection_clear(0, "end")
            return
        if entry == "pipeline":
            self._show_pipeline()
            return
        self._hide_pipeline()
        fname, title, category, desc = entry

        if self._dirty:
            if not messagebox.askyesno(
                    "Ungespeicherte Änderungen",
                    "Änderungen verwerfen und andere Datei öffnen?",
                    parent=self._parent):
                return

        try:
            import config as _cfg
            path = os.path.join(_cfg.BASE_DIR, fname)
        except Exception:
            path = os.path.join('.', fname)

        self._current = path
        self._full_content = None
        self._title_lbl.config(text=f"  {fname}")

        # Beschreibung
        self._desc_txt.config(state="normal")
        self._desc_txt.delete("1.0", "end")
        self._desc_txt.insert("end", desc.strip())
        self._desc_txt.config(state="disabled")

        self._load_file(path)

    def open_file_in_editor(self, fname: str):
        """Öffnet eine Konfigurationsdatei aus dem Pipeline-Explorer im Editor."""
        for i, entry in enumerate(self._row_map):
            if entry not in (None, "pipeline") and entry[0] == fname:
                self._listbox.selection_clear(0, "end")
                self._listbox.selection_set(i)
                self._listbox.see(i)
                self._on_select()
                return

    def _show_pipeline(self):
        c = self._C
        if self._dirty:
            from tkinter import messagebox
            if not messagebox.askyesno("Änderungen verwerfen?",
                    "Ungespeicherte Änderungen verwerfen?",
                    parent=self._parent):
                return
        self._current = None
        self._dirty   = False
        self._title_lbl.config(text="  ▶  Pipeline-Übersicht")
        self._desc_txt.config(state="normal")
        self._desc_txt.delete("1.0", "end")
        self._desc_txt.insert("end",
            "Klick auf eine Pipeline-Stufe zeigt was dort passiert und "
            "welche Konfigurations-Datei sie steuert.\n"
            "Klick auf einen Dateinamen öffnet ihn direkt im Editor.")
        self._desc_txt.config(state="disabled")
        self._editor.config(state="normal")
        self._editor.delete("1.0", "end")
        self._editor.config(state="disabled")
        self._warn_lbl.grid_forget()
        self._status_lbl.config(text="")
        # Pipeline-Widget über Editor legen
        if hasattr(self, "_pw") and self._pw and self._pw.winfo_exists():
            self._pw.lift()
            self._pw.place(relx=0, rely=0, relwidth=1, relheight=1)
            return
        from lib.pipeline_view import PipelineView
        self._pw = PipelineView(self._editor.master, colors=c,
                                open_file_cb=self.open_file_in_editor)
        self._pw.place(relx=0, rely=0, relwidth=1, relheight=1)

    def _hide_pipeline(self):
        if hasattr(self, "_pw") and self._pw and self._pw.winfo_exists():
            self._pw.place_forget()

    def _load_file(self, path: str):
        c = self._C
        self._warn_lbl.grid_forget()
        self._editor.config(state="normal")
        self._editor.delete("1.0", "end")
        self._full_content = None

        if not os.path.exists(path):
            tpl = os.path.join(os.path.dirname(path), "templates", os.path.basename(path))
            if os.path.exists(tpl):                       # Vorlage anzeigen: gleich bearbeitbar, erst "Speichern" legt die Datei an
                try:
                    self._editor.insert("end", open(tpl, encoding="utf-8-sig", errors="replace").read())
                except Exception:
                    pass
                self._editor.edit_modified(False)
                self._dirty = False
                self._status_lbl.config(text="Vorlage – noch nicht gespeichert (Speichern legt die Datei an)")
                return
            self._editor.insert("end",
                f"# Datei existiert noch nicht: {os.path.basename(path)}\n"
                f"# Einfach Inhalt eingeben und 'Speichern' klicken.\n")
            self._editor.edit_modified(False)
            self._dirty = False
            self._status_lbl.config(text="Neue Datei")
            return

        size = os.path.getsize(path)
        try:
            raw = open(path, encoding='utf-8', errors='replace').read()
        except Exception as e:
            self._editor.insert("end", f"# Fehler beim Lesen: {e}")
            self._editor.edit_modified(False)
            self._dirty = False
            return

        if size > MAX_DISPLAY_BYTES:
            # Nur ersten Teil anzeigen
            self._full_content = raw
            lines = raw.splitlines()
            preview = '\n'.join(lines[:200])
            self._editor.insert("end", preview)
            self._warn_lbl.config(
                text=f"⚠  Datei zu groß ({size//1024} KB, {len(lines):,} Zeilen)"
                     f" – nur erste 200 Zeilen sichtbar."
                     f"  Änderungen hier betreffen nur diese Zeilen."
                    .replace(',', '.'))
            self._warn_lbl.grid(row=4, column=0, columnspan=2, sticky="ew")
            self._editor.config(state="disabled")
            self._status_lbl.config(
                text=f"{size//1024} KB  |  nur lesen")
        else:
            self._editor.insert("end", raw)
            self._status_lbl.config(
                text=f"{size//1024 or '<1'} KB  |  {raw.count(chr(10))+1} Zeilen")

        self._editor.edit_modified(False)
        self._dirty = False

    def _on_edit(self, _event=None):
        if self._editor.edit_modified():
            self._dirty = True
            self._status_lbl.config(text="● Ungespeichert")

    def _reload_file(self):
        if self._current:
            if self._dirty:
                if not messagebox.askyesno(
                        "Neu laden",
                        "Änderungen verwerfen und Datei neu laden?",
                        parent=self._parent):
                    return
            self._load_file(self._current)

    def _encrypt_password(self):
        """Hilfsfunktion: Klartext-Passwort verschlüsseln und in Zwischenablage legen."""
        import tkinter.simpledialog as sd
        pw = sd.askstring("Passwort verschlüsseln",
                          "Klartext-Passwort eingeben:\n(wird als 'enc:...' in die Zwischenablage kopiert)",
                          show="*", parent=self._parent)
        if not pw:
            return
        try:
            from lib.credentials import encrypt
            enc = encrypt(pw)
            self._parent.clipboard_clear()
            self._parent.clipboard_append(enc)
            from tkinter import messagebox
            messagebox.showinfo(
                "Verschlüsselt",
                f"Verschlüsselter Wert in Zwischenablage:\n\n{enc}\n\n"
                "In supplier_config.yaml oder config.py als password-Wert eintragen.",
                parent=self._parent)
        except Exception as e:
            from tkinter import messagebox
            messagebox.showerror("Fehler", str(e), parent=self._parent)

    def _save_file(self):
        if not self._current:
            return
        if self._full_content is not None:
            messagebox.showinfo(
                "Datei zu groß",
                "Diese Datei ist zu groß für den Editor.\n"
                "Bitte direkt im Datei-Explorer bearbeiten:\n\n"
                f"{self._current}",
                parent=self._parent)
            return
        try:
            os.makedirs(os.path.dirname(self._current) or '.', exist_ok=True)
            content = self._editor.get("1.0", "end-1c")
            with open(self._current, 'w', encoding='utf-8') as f:
                f.write(content)
            self._editor.edit_modified(False)
            self._dirty = False
            size = os.path.getsize(self._current)
            self._status_lbl.config(
                text=f"Gespeichert  ✓  {size//1024 or '<1'} KB",
                fg=self._C["GREEN"])
            self._parent.after(3000, lambda: self._status_lbl.config(
                text=f"{size//1024 or '<1'} KB",
                fg=self._C["FG_DIM"]))
        except Exception as e:
            messagebox.showerror("Speicherfehler", str(e), parent=self._parent)
