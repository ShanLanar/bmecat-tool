# lib/db_importer.py – BMEcat XML → Artikel-Datenbank
#
# Liest verarbeitete BMEcat-XMLs (nach Transform + Dedup) und importiert
# sie in die Artikel-Datenbank. Unterstützt Büroring, Nordwest, Softcarrier.
#
# Supplier-Konfiguration kommt aus supplier_config.yaml (db_supplier_name,
# db_supplier_alt_aid, prefix).

import csv
import logging
import os
import re
import xml.etree.ElementTree as ET
from typing import Callable

from lib.article_db import (get_or_create_supplier, open_db, transaction,
                             upsert_article, upsert_catalog_node,
                             assign_article_catalog, get_catalog_node, _now)

log = logging.getLogger(__name__)

_NS_RE           = re.compile(r'\{[^}]*\}')
_CAT_STRUCT_PAT  = re.compile(
    r'<CATALOG_STRUCTURE([^>]*)>(.*?)</CATALOG_STRUCTURE>', re.IGNORECASE | re.DOTALL)
_TYPE_ATTR_PAT   = re.compile(r"""type=["'](\w+)["']""", re.IGNORECASE)
_GROUP_ID_PAT    = re.compile(r'<GROUP_ID[^>]*>(.*?)</GROUP_ID>', re.IGNORECASE)
_GROUP_NAME_PAT  = re.compile(r'<GROUP_NAME[^>]*>(.*?)</GROUP_NAME>', re.IGNORECASE)
_PARENT_ID_PAT   = re.compile(r'<PARENT_ID[^>]*>(.*?)</PARENT_ID>', re.IGNORECASE)
_GROUP_DESC_PAT  = re.compile(r'<GROUP_DESCRIPTION[^>]*>(.*?)</GROUP_DESCRIPTION>', re.IGNORECASE | re.DOTALL)
_GROUP_ORD_PAT   = re.compile(r'<GROUP_ORDER[^>]*>(.*?)</GROUP_ORDER>', re.IGNORECASE)


def _tag(elem) -> str:
    return _NS_RE.sub('', elem.tag)


import posixpath as _posixpath
from urllib.parse import urlparse as _urlparse


def _clean_source(source: str) -> str:
    """Extrahiert reinen Dateinamen aus URL oder Pfad (wird beim Import bereinigt)."""
    if not source:
        return source
    if '://' in source:
        return _posixpath.basename(_urlparse(source).path)
    return _posixpath.basename(source.replace('\\', '/'))


def _ns(path: str) -> str:
    """Wandelt 'FOO/BAR' in '{*}FOO/{*}BAR' um für namespace-agnostische Suche."""
    return '/'.join(f'{{*}}{p.lstrip(".")}' if not p.startswith('{') else p
                    for p in path.replace('./', '').split('/'))


def _find(elem, path: str):
    """elem.find() namespace-agnostisch (unterstützt xmlns=... und kein Namespace)."""
    node = elem.find(path)
    if node is None:
        node = elem.find(_ns(path))
    return node


def _findall(elem, path: str):
    """elem.findall() namespace-agnostisch."""
    result = elem.findall(path)
    if not result:
        result = elem.findall(_ns(path))
    return result


def _txt(elem, path: str, default: str = '') -> str:
    node = _find(elem, path)
    if node is None:
        return default
    return (node.text or '').strip()


# ── Supplier-Konfiguration ────────────────────────────────────────────────────

def _load_supplier_map(base_dir: str) -> dict:
    """
    Gibt {xml_filename: {supplier_name, supplier_alt_aid, prefix, product_id_prefix}} zurück.
    Liest aus supplier_config.yaml.
    """
    try:
        import yaml
    except ImportError:
        # Bewusst kein stilles Weiterlaufen: ohne Mapping würde import_xml()
        # jede XML unter ihrem Dateinamen als eigenen Pseudo-Lieferanten
        # anlegen (passiert auf einem neuen Rechner ohne PyYAML).
        raise RuntimeError(
            "Python-Paket 'PyYAML' fehlt – supplier_config.yaml kann nicht "
            "gelesen werden. Bitte install.bat ausführen bzw. "
            "'python -m pip install pyyaml'.")
    cfg_path = os.path.join(base_dir, 'supplier_config.yaml')
    try:
        with open(cfg_path, encoding='utf-8') as f:
            cfg = yaml.safe_load(f) or {}
    except Exception as e:
        log.warning(f"supplier_config.yaml nicht lesbar: {e}")
        return {}

    result = {}
    for key, sup in cfg.get('suppliers', {}).items():
        prefix = sup.get('prefix', key.upper())
        # Nordwest: mehrere XMLs mit unterschiedlichen Supplier-Namen
        if 'db_supplier_names' in sup:
            for xml_file, sname in sup['db_supplier_names'].items():
                result[xml_file] = {
                    'supplier_name':    sname,
                    'supplier_alt_aid': sup.get('db_supplier_alt_aids', {}).get(xml_file, ''),
                    'prefix':           prefix,
                }
        else:
            for xml_file in sup.get('xml_files', []):
                result[xml_file] = {
                    'supplier_name':    sup.get('db_supplier_name', sup.get('label', key)),
                    'supplier_alt_aid': sup.get('db_supplier_alt_aid', ''),
                    'prefix':           prefix,
                }
    return result


# ── Beschreibungs-Regex (vor Import) ──────────────────────────────────────────

def _load_description_regex(base_dir: str) -> list:
    """
    description_regex.csv: Spalten field,pattern,replacement,flags
      field:  short | long | both
      flags:  optional, aktuell nur 'i' (case-insensitive) unterstützt
    Wird auf DESCRIPTION_SHORT/DESCRIPTION_LONG angewendet, bevor der
    Artikel in die DB geschrieben wird. Regeln werden in Dateireihenfolge
    nacheinander angewendet.
    """
    path = os.path.join(base_dir, 'description_regex.csv')
    if not os.path.exists(path):
        return []
    rules = []
    try:
        with open(path, 'r', encoding='utf-8-sig') as f:
            # Kommentarzeilen (beginnend mit #) vor dem CSV-Parsing entfernen
            lines = [ln for ln in f if not ln.lstrip().startswith('#')]
            for row in csv.DictReader(lines):
                field = (row.get('field') or '').strip().lower()
                pattern = row.get('pattern') or ''
                replacement = row.get('replacement') or ''
                if not field or not pattern:
                    continue
                flag_str = (row.get('flags') or '').strip().lower()
                re_flags = re.IGNORECASE if 'i' in flag_str else 0
                try:
                    compiled = re.compile(pattern, re_flags)
                except re.error as exc:
                    log.warning(f"description_regex.csv: ungültiges Pattern {pattern!r}: {exc}")
                    continue
                rules.append({'field': field, 'pattern': compiled, 'replacement': replacement})
    except Exception as e:
        log.warning(f"description_regex.csv Lesefehler: {e}")
        return []
    if rules:
        log.info(f"Beschreibungs-Regex: {len(rules)} Regeln geladen")
    return rules


def _apply_description_regex(art: dict, rules: list) -> None:
    """Wendet die Regex-Regeln in-place auf description_short/description_long an."""
    for rule in rules:
        for field in ('description_short', 'description_long'):
            if rule['field'] not in (field.replace('description_', ''), 'both'):
                continue
            val = art.get(field) or ''
            if val:
                try:
                    art[field] = rule['pattern'].sub(rule['replacement'], val)
                except re.error as exc:
                    log.warning(f"description_regex.csv: Ersetzung fehlgeschlagen ({exc})")


# ── UDX-Injektion (vor Import) ────────────────────────────────────────────────

def _load_udx_inject(base_dir: str) -> dict:
    """
    udx_inject.csv: Spalten supplier_pid,epag_id,selectionfeature
    Trägt UDX.SOE.EPAG_ID / UDX.SOE.SELECTIONFEATURE für den Artikel nach,
    aber NUR wenn die Quelle für diesen Artikel noch keine
    USER_DEFINED_EXTENSIONS mitliefert (siehe _apply_udx_inject).
    Gibt {supplier_pid: {'epag_id':.., 'selectionfeature':..}} zurück.
    """
    path = os.path.join(base_dir, 'udx_inject.csv')
    if not os.path.exists(path):
        return {}
    result = {}
    try:
        with open(path, 'r', encoding='utf-8-sig') as f:
            lines = [ln for ln in f if not ln.lstrip().startswith('#')]
            for row in csv.DictReader(lines):
                pid = (row.get('supplier_pid') or '').strip()
                if not pid:
                    continue
                epag_id = (row.get('epag_id') or '').strip()
                selfeat = (row.get('selectionfeature') or '').strip()
                if not epag_id and not selfeat:
                    continue
                result[pid] = {'epag_id': epag_id, 'selectionfeature': selfeat}
    except Exception as e:
        log.warning(f"udx_inject.csv Lesefehler: {e}")
        return {}
    if result:
        log.info(f"UDX-Injektion: {len(result)} Artikel konfiguriert")
    return result


def _apply_udx_inject(art: dict, inject_map: dict) -> None:
    """Trägt SOE.EPAG_ID/SOE.SELECTIONFEATURE nach, nur wenn art['udx'] leer ist
    (d.h. die Quelle selbst keine USER_DEFINED_EXTENSIONS für den Artikel hat)."""
    if art.get('udx'):
        return
    entry = inject_map.get(art.get('supplier_pid', ''))
    if not entry:
        return
    if entry.get('epag_id'):
        art['udx'].append({'key': 'SOE.EPAG_ID', 'value': entry['epag_id']})
    if entry.get('selectionfeature'):
        art['udx'].append({'key': 'SOE.SELECTIONFEATURE', 'value': entry['selectionfeature']})


# ── BMEcat-Parser ─────────────────────────────────────────────────────────────

def _import_catalog(con, xml_path: str, supplier_id: int, prefix: str,
                    progress_cb=None) -> int:
    """
    Importiert CATALOG_STRUCTURE-Einträge aus einer BMEcat-XML in catalog_nodes.
    Liest nur den Header-Bereich (vor dem ersten <ARTICLE>).
    Gibt Anzahl importierter Knoten zurück.
    """
    p = progress_cb or (lambda m, **kw: None)
    MAX_HEADER = 20 * 1024 * 1024

    header_parts = []
    header_size  = 0
    article_pat  = re.compile(r'<ARTICLE[\s>]', re.IGNORECASE)

    try:
        with open(xml_path, 'r', encoding='utf-8', errors='replace') as f:
            for line in f:
                if article_pat.search(line):
                    break
                header_parts.append(line)
                header_size += len(line)
                if header_size > MAX_HEADER:
                    break
    except Exception as e:
        p(f"Katalog-Import Lesefehler: {e}", tag='warn')
        return 0

    header = ''.join(header_parts)
    count  = 0

    for m in _CAT_STRUCT_PAT.finditer(header):
        attrs, block = m.group(1), m.group(2)

        gid_m = _GROUP_ID_PAT.search(block)
        if not gid_m:
            continue
        group_id = gid_m.group(1).strip()

        type_m   = _TYPE_ATTR_PAT.search(attrs)
        name_m   = _GROUP_NAME_PAT.search(block)
        par_m    = _PARENT_ID_PAT.search(block)
        desc_m   = _GROUP_DESC_PAT.search(block)
        ord_m    = _GROUP_ORD_PAT.search(block)

        node_type       = type_m.group(1).lower() if type_m else 'node'
        name            = name_m.group(1).strip() if name_m else group_id
        parent_group_id = par_m.group(1).strip()  if par_m  else ''
        if parent_group_id in ('0', ''):
            parent_group_id = ''
        description = desc_m.group(1).strip() if desc_m else ''
        # CDATA entfernen
        description = re.sub(r'<!\[CDATA\[(.*?)\]\]>', r'\1', description, flags=re.DOTALL)
        try:
            node_order = int(ord_m.group(1).strip()) if ord_m else 0
        except ValueError:
            node_order = 0

        upsert_catalog_node(con, supplier_id, group_id, parent_group_id,
                            name, description, node_order, node_type)
        count += 1

    if count:
        p(f"Katalog: {count} Knoten importiert ({os.path.basename(xml_path)})")
    return count


def _parse_one_price(price_elem, price_details) -> dict:
    """
    Parst ein einzelnes <ARTICLE_PRICE>-Element (eine Mengenstaffel).
    price_details: das umschließende ARTICLE_PRICE_DETAILS (für DATETIME-Fallback).
    """
    if price_elem is None:
        return {
            'price_type': 'net_customer', 'lower_bound': 1, 'price_amount': None,
            'price_currency': 'EUR', 'tax': 19,
            'valid_start_date': '', 'valid_end_date': '',
        }

    price_type     = price_elem.get('price_type', 'net_customer')
    price_amount   = _txt(price_elem, 'PRICE_AMOUNT')
    price_currency = _txt(price_elem, 'PRICE_CURRENCY') or 'EUR'
    tax_str        = _txt(price_elem, 'TAX')
    lower_bound    = _txt(price_elem, 'LOWER_BOUND') or '1'

    # VALID_START_DATE / VALID_END_DATE: können direkt als Tag oder als DATETIME[@type=...]
    # auf ARTICLE_PRICE_DETAILS-Ebene vorkommen (gilt dann für alle Preisstufen gemeinsam)
    valid_start = _txt(price_elem, 'VALID_START_DATE')
    valid_end   = _txt(price_elem, 'VALID_END_DATE')
    if not valid_start and price_details is not None:
        for dt in _findall(price_details, 'DATETIME'):
            if dt.get('type', '').lower() == 'valid_start_date':
                valid_start = _txt(dt, 'DATE') or (dt.text or '').strip()
                break
    if not valid_end and price_details is not None:
        for dt in _findall(price_details, 'DATETIME'):
            if dt.get('type', '').lower() == 'valid_end_date':
                valid_end = _txt(dt, 'DATE') or (dt.text or '').strip()
                break

    try:
        price_float = float(price_amount.replace(',', '.')) if price_amount else None
    except ValueError:
        price_float = None
    try:
        # TAX dezimal speichern (0.19 = 19%, 0.07 = 7%)
        tax_float = float(tax_str.replace(',', '.')) if tax_str else 0.19
        if tax_float >= 1:
            tax_float = tax_float / 100.0
        tax_int = int(round(tax_float * 100))  # Speichern als Integer (19 für 0.19)
    except ValueError:
        tax_int = 19
    try:
        lb_int = int(float(lower_bound)) if lower_bound else 1
    except ValueError:
        lb_int = 1

    return {
        'price_type':       price_type,
        'lower_bound':      lb_int,
        'price_amount':     price_float,
        'price_currency':   price_currency,
        'tax':              tax_int,
        'valid_start_date': valid_start,
        'valid_end_date':   valid_end,
    }


def _parse_article(art_elem, prefix: str, strip_mime_source_prefix: bool = False) -> dict:
    """Parst ein <ARTICLE>-Element in ein Artikel-Dict."""

    # Artikel-ID: BMEcat 1.2 = SUPPLIER_AID, BMEcat 2005 = SUPPLIER_PID
    supplier_pid = (
        _txt(art_elem, 'SUPPLIER_AID')
        or _txt(art_elem, 'ARTICLE_DETAILS/SUPPLIER_AID')
        or _txt(art_elem, 'SUPPLIER_PID')
        or _txt(art_elem, 'ARTICLE_DETAILS/SUPPLIER_PID')
        or ''
    )

    det = _find(art_elem, 'ARTICLE_DETAILS') or art_elem

    # Keywords (können mehrfach vorkommen oder als kommasep. Liste)
    keywords = []
    for kw_elem in _findall(art_elem, './ARTICLE_DETAILS/KEYWORD') + _findall(art_elem, './KEYWORD'):
        text = (kw_elem.text or '').strip()
        if text:
            for part in text.split(','):
                part = part.strip()
                if part:
                    keywords.append(part)
    # Deduplizieren, Reihenfolge erhalten
    seen = set()
    keywords = [k for k in keywords if not (k in seen or seen.add(k))]

    # Features
    features = []
    for feat_set in _findall(art_elem, './ARTICLE_FEATURES'):
        for feat in _findall(feat_set, 'FEATURE'):
            fname = _txt(feat, 'FNAME')
            if not fname:
                continue
            funit       = _txt(feat, 'FUNIT')
            fusage      = int(_txt(feat, 'FUSAGE') or 1)
            forder      = int(_txt(feat, 'FORDER') or 0) if _txt(feat, 'FORDER') else 0
            fsearchable = int(_txt(feat, 'FSEARCHABLE') or 1)
            fselectable = int(_txt(feat, 'FSELECTABLE') or 0)
            # Multi-Value: alle FVALUE-Kinder einzeln speichern (wie product_feature_value)
            fvalues = [(child.text or '').strip()
                       for child in feat if _tag(child) == 'FVALUE']
            if not fvalues:
                fvalues = ['']
            for idx, fval in enumerate(fvalues):
                features.append({
                    'fname':       fname,
                    'fvalue':      fval,
                    'funit':       funit,
                    'fusage':      fusage,
                    'forder':      forder,
                    'fsearchable': fsearchable,
                    'fselectable': fselectable,
                    'value_index': idx,
                })

    # ECLASS-Referenz
    ref_feat = _find(art_elem, './ARTICLE_FEATURES')
    ref_sys  = _txt(ref_feat, 'REFERENCE_FEATURE_SYSTEM_NAME') if ref_feat else ''
    ref_grp  = _txt(ref_feat, 'REFERENCE_FEATURE_GROUP_ID')   if ref_feat else ''

    # Preis: ARTICLE_PRICE_DETAILS > ARTICLE_PRICE (können mehrere Mengenstaffeln sein)
    price_details = _find(art_elem, './ARTICLE_PRICE_DETAILS')
    price_elems = _findall(price_details, 'ARTICLE_PRICE') if price_details is not None else []
    prices = [_parse_one_price(pe, price_details) for pe in price_elems]

    # Preisstufe für die Einzelpreis-Legacy-Felder (VENDOSYS-Export unverändert).
    # Bevorzugt einen direkt gelieferten 'nrp'-Preis (niedrigste Staffel), falls
    # vorhanden – sonst die erste Preisstufe in Dokumentreihenfolge (die
    # Preistyp-Konvertierung in postprocess_price_types.csv greift danach).
    nrp_prices = [p for p in prices if p['price_type'] == 'nrp']
    if nrp_prices:
        primary = min(nrp_prices, key=lambda p: p['lower_bound'])
    else:
        primary = prices[0] if prices else _parse_one_price(None, price_details)
    price_type     = primary['price_type']
    price_float    = primary['price_amount']
    price_currency = primary['price_currency']
    tax_int        = primary['tax']
    lb_int         = primary['lower_bound']
    valid_start    = primary['valid_start_date']
    valid_end      = primary['valid_end_date']

    # Bestelldetails
    od = _find(art_elem, './ARTICLE_ORDER_DETAILS') or ET.Element('x')

    # Verfügbarkeit
    av = _find(art_elem, './ARTICLE_AVAILABILITY_DETAILS') or ET.Element('x')

    # MIME_INFO
    mimes = []
    for mime in _findall(art_elem, './MIME_INFO/MIME'):
        mime_source = _clean_source(_txt(mime, 'MIME_SOURCE'))
        if (strip_mime_source_prefix and prefix
                and mime_source.upper().startswith(prefix.upper())):
            # Softcarrier: tasks/softcarrier_merge.py hängt beim Schreiben von
            # soft-carrier_merge.xml bereits das Lieferanten-Präfix an
            # MIME_SOURCE an (nötig für den direkten Brickfox-Upload dieser
            # Datei, ohne DB-Umweg). Der DB-Import liest dieselbe Datei –
            # ohne dieses Abstreifen würde der Export (lib/db_exporter.py:
            # _add_prefix(), das immer unbedingt präfixiert, wie bei allen
            # anderen Lieferanten) ein zweites Präfix aufsetzen
            # ("SOCSOC…jpg" statt "SOC…jpg").
            mime_source = mime_source[len(prefix):]
        mimes.append({
            'mime_type':    _txt(mime, 'MIME_TYPE'),
            'mime_source':  mime_source,
            'mime_purpose': _txt(mime, 'MIME_PURPOSE'),
            'mime_desc':    _txt(mime, 'MIME_DESC'),
            'mime_alt':     _txt(mime, 'MIME_ALT'),
            'mime_order':   int(_txt(mime, 'MIME_ORDER') or 0),
        })

    # ARTICLE_REFERENCE (Crossselling etc.)
    # art_id_to steht in der Quelle nativ (ohne Präfix, wie supplier_pid) –
    # Selbstreferenzen (Artikel verweist auf sich selbst) kommen in
    # Lieferanten-Feeds gelegentlich fehlerhaft vor und werden hier verworfen.
    references = []
    for ref in _findall(art_elem, './ARTICLE_REFERENCE'):
        art_id_to = _txt(ref, 'ART_ID_TO')
        if art_id_to and art_id_to != supplier_pid:
            references.append({
                'ref_type':  ref.get('type', 'similar'),
                'art_id_to': art_id_to,
            })

    # UDX (USER_DEFINED_EXTENSIONS)
    udx = []
    udx_elem = _find(art_elem, './USER_DEFINED_EXTENSIONS')
    if udx_elem is not None:
        for child in udx_elem:
            key = _tag(child).replace('UDX.', '')
            val = (child.text or '').strip()
            udx.append({'key': key, 'value': val})

    # Catalog-Mapping (in Büroring/Nordwest oft im ARTICLE_TO_CATALOGGROUP_MAP
    # auf Root-Ebene – wird hier per product_id verknüpft, falls im Parent gesetzt)
    ean = _txt(det, 'EAN')

    product_id = f"{prefix}{supplier_pid}" if prefix else supplier_pid

    return {
        'supplier_pid':                supplier_pid,
        'product_id':                  product_id,
        'ean':                         ean,
        'product_type':                _txt(det, 'PRODUCT_TYPE') or 'SINGLE',
        'category':                    _txt(det, 'CATEGORY'),
        'variation_group':             _txt(det, 'VARIATION_GROUP') or product_id,
        'description_short':           _txt(det, 'DESCRIPTION_SHORT'),
        'description_long':            _txt(det, 'DESCRIPTION_LONG'),
        'manufacturer_aid':            _txt(det, 'MANUFACTURER_AID'),
        'manufacturer_name':           _txt(det, 'MANUFACTURER_NAME'),
        'delivery_time':               _txt(det, 'DELIVERY_TIME'),
        'order_unit':                  _txt(od, 'ORDER_UNIT') or 'PCE',
        'content_unit':                _txt(od, 'CONTENT_UNIT') or 'PCE',
        'content_unit_amount':         _txt(od, 'CONTENT_UNIT_AMOUNT'),
        'no_cu_per_ou':                _txt(od, 'NO_CU_PER_OU') or '1',
        'price_quantity':              _txt(od, 'PRICE_QUANTITY') or '1',
        'quantity_min':                _txt(od, 'QUANTITY_MIN') or '1',
        'quantity_interval':           _txt(od, 'QUANTITY_INTERVAL') or '1',
        'deposit':                     _txt(od, 'DEPOSIT'),
        'price_type':                  price_type,
        'price_amount':                price_float,
        'price_currency':              price_currency,
        'tax':                         tax_int,
        'lower_bound':                 lb_int,
        'valid_start_date':            valid_start,
        'valid_end_date':              valid_end,
        'online':                      int(_txt(av, 'ONLINE') or 1),
        'searchable':                  int(_txt(av, 'SEARCHABLE') or 1),
        'reference_feature_system':    ref_sys,
        'reference_feature_group_id':  ref_grp,
        'catalog_group_id':            '',   # wird ggf. per ARTICLE_TO_CATALOGGROUP_MAP gesetzt
        'catalog_sub_group_id':        '',
        'features':                    features,
        'mimes':                       mimes,
        'keywords':                    keywords,
        'references':                  references,
        'udx':                         udx,
        'prices':                      prices,
    }


def extract_supplier_name(xml_path: str, max_bytes: int = 2 * 1024 * 1024) -> str:
    """
    Liest die ersten max_bytes der Datei und gibt den Inhalt des ersten
    <SUPPLIER_NAME>-Elements zurück (CDATA-Hülle entfernt). Für den
    Bestätigungsdialog beim manuellen BMEcat-Import – kein Vollparse,
    da die Datei mehrere hundert MB groß sein kann.
    """
    try:
        with open(xml_path, 'r', encoding='utf-8', errors='replace') as f:
            chunk = f.read(max_bytes)
    except OSError:
        return ''
    m = re.search(r'<SUPPLIER_NAME[^>]*>(.*?)</SUPPLIER_NAME>', chunk,
                  re.IGNORECASE | re.DOTALL)
    if not m:
        return ''
    name = m.group(1).strip()
    name = re.sub(r'<!\[CDATA\[(.*?)\]\]>', r'\1', name, flags=re.DOTALL).strip()
    return name


# ── Import-Einstiegspunkt ─────────────────────────────────────────────────────

def import_xml(db_path: str, xml_path: str, base_dir: str,
               progress_cb: Callable = None,
               supplier_name: str = None, prefix: str = None,
               strip_mime_source_prefix: bool = False) -> dict:
    """
    Importiert eine verarbeitete BMEcat-XML-Datei in die Datenbank.
    Gibt Import-Statistik zurück.

    supplier_name/prefix: wenn gesetzt, überschreiben sie den
    Konfig-Lookup über supplier_config.yaml (für manuelle Importe ohne
    Eintrag in der Config, z.B. Ad-hoc-BMEcat-1.2-Dateien).

    strip_mime_source_prefix: True, wenn die Quelldatei MIME_SOURCE bereits
    mit dem Lieferantenpräfix versehen hat (aktuell nur Softcarrier – siehe
    _parse_article()). Ohne dieses Abstreifen würde der spätere Export ein
    zweites Präfix aufsetzen.
    """
    p = progress_cb or (lambda m, **kw: None)
    xml_name = os.path.basename(xml_path)

    # Supplier-Konfiguration
    try:
        sup_map = _load_supplier_map(base_dir)
    except RuntimeError:
        # PyYAML fehlt: nur tödlich, wenn das Mapping gebraucht wird – ein
        # manueller Import mit explizitem Lieferantennamen darf weiterlaufen.
        if not supplier_name:
            raise
        sup_map = {}
    sup_cfg   = sup_map.get(xml_name, {})
    if not supplier_name and not sup_cfg:
        # Kein expliziter Name (manueller Import) und kein Eintrag in
        # supplier_config.yaml: abbrechen statt – wie früher – den Dateinamen
        # als Lieferantennamen zu nehmen. Das hat Pseudo-Lieferanten wie
        # "bueroring_merged" mit zehntausenden Dubletten in der DB erzeugt
        # (Aufräumen: tools/fix_pseudo_suppliers.py).
        raise RuntimeError(
            f"Kein Eintrag für '{xml_name}' in supplier_config.yaml "
            f"({base_dir}) – DB-Import abgebrochen.")
    sup_name  = supplier_name or sup_cfg['supplier_name']
    sup_altid = sup_cfg.get('supplier_alt_aid', '')
    prefix    = prefix if prefix is not None else sup_cfg.get('prefix', '')

    p(f"DB-Import [{sup_name}]: lese {xml_name} ...")

    desc_regex_rules = _load_description_regex(base_dir)
    udx_inject_map    = _load_udx_inject(base_dir)
    # Zusatz-Features (postprocess_features.csv, z.B. Büroring-Maße) schon
    # beim Import in die DB übernehmen – damit sie im Viewer/Excel/PIM-Export
    # sichtbar sind und der content_hash stabil bleibt.
    from lib.db_postprocess import (_load_extra_features, _apply_extra_features,
                                    apply_derived_features, _load_brand_rules,
                                    apply_brand_rules, _load_global_features, apply_global_features)
    extra_by_pid, extra_by_spid = _load_extra_features(base_dir)
    global_features = _load_global_features(base_dir)
    from lib.dimension_normalize import normalize_dimension_features
    brand_rules = _load_brand_rules(base_dir)
    dims_applied = 0
    extra_applied = 0
    derived_applied = 0
    brands_applied = 0

    con = open_db(db_path)
    import_start = _now()   # Zeitstempel für Stale-Cleanup
    supplier_id = get_or_create_supplier(con, sup_name,
                                         supplier_alt_aid=sup_altid)

    # Katalogbaum importieren
    with transaction(con):
        _import_catalog(con, xml_path, supplier_id, prefix, progress_cb=p)

    # ARTICLE_TO_CATALOGGROUP_MAP sammeln via iterparse (kein Full-Memory-Load).
    # Bricht ein einzelner Eintrag oder ein XML-Fehler weiter hinten in der
    # Datei die Schleife ab, gehen sonst ALLE danach folgenden Zuordnungen
    # lautlos verloren – deshalb hier laut warnen statt nur debug-loggen,
    # und pro Eintrag einzeln abfangen statt die ganze Schleife zu riskieren.
    catalog_map: dict[str, tuple[str, str]] = {}
    catalog_map_errors = 0
    # Elemente, deren Text der Parent (ARTICLE_TO_CATALOGGROUP_MAP) beim
    # eigenen 'end'-Event noch lesen muss – dürfen NICHT vorher geleert
    # werden. iterparse feuert 'end' von innen nach außen: ART_ID/
    # CATALOG_GROUP_ID/CATALOG_SUB_GROUP_ID sind beim eigenen 'end' schon
    # durch, bevor der umschließende Knoten drankommt. Ein pauschales
    # _el.clear() auf jedes Element (wie zuvor) leert diese Kind-Texte also,
    # bevor der Parent sie lesen kann – ART_ID kam dadurch immer leer zurück
    # und die komplette Katalog-Zuordnung lief ins Leere.
    _KEEP_UNCLEARED = {'ART_ID', 'CATALOG_GROUP_ID', 'CATALOG_SUB_GROUP_ID'}
    try:
        for _ev, _el in ET.iterparse(xml_path, events=('end',)):
            tag = _tag(_el)
            if tag == 'ARTICLE_TO_CATALOGGROUP_MAP':
                try:
                    raw_aid = (_txt(_el, 'ART_ID') or '').strip()
                    grp = _txt(_el, 'CATALOG_GROUP_ID')
                    sub = _txt(_el, 'CATALOG_SUB_GROUP_ID')
                    if raw_aid:
                        # ART_ID entspricht bei den meisten Lieferanten direkt der
                        # nativen SUPPLIER_AID (kein von uns hinzugefügtes Präfix) –
                        # z.B. Büroring-Eigenmarken heißen bereits "BRG103213", das
                        # "BRG" ist Teil der nativen ID, nicht unser prefix. Deshalb
                        # zuerst der Rohwert als Schlüssel (matcht supplier_pid direkt);
                        # die abgeschnittene Variante nur als Fallback für den Fall,
                        # dass ein Lieferant sein ART_ID tatsächlich zusätzlich
                        # mit unserem Präfix versieht.
                        catalog_map[raw_aid] = (grp, sub)
                        if prefix and raw_aid.startswith(prefix):
                            stripped = raw_aid[len(prefix):]
                            if stripped:
                                catalog_map.setdefault(stripped, (grp, sub))
                except Exception as exc:
                    catalog_map_errors += 1
                    log.warning(f"ARTICLE_TO_CATALOGGROUP_MAP Eintrag übersprungen: {exc}")
                _el.clear()
            elif tag not in _KEEP_UNCLEARED:
                _el.clear()
    except Exception as exc:
        p(f"⚠ Katalog-Zuordnung (ARTICLE_TO_CATALOGGROUP_MAP) abgebrochen bei "
          f"{len(catalog_map)} gesammelten Einträgen: {exc}", tag="warn")
        log.warning(f"catalog_map Sammlung abgebrochen: {exc}")
    if catalog_map_errors:
        p(f"⚠ {catalog_map_errors} ARTICLE_TO_CATALOGGROUP_MAP-Einträge übersprungen "
          f"(fehlerhaft)", tag="warn")

    stats = {'new': 0, 'updated': 0, 'unchanged': 0, 'errors': 0}
    batch_size = 500
    batch = []

    def _flush(batch):
        with transaction(con):
            for art in batch:
                try:
                    status, art_id = upsert_article(con, supplier_id, art)
                    stats[status] += 1
                    # Katalog-Knoten zuordnen (art_id direkt aus upsert, kein Extra-SELECT)
                    sub_gid = art.get('catalog_sub_group_id') or art.get('catalog_group_id', '')
                    if sub_gid and art_id:
                        node = get_catalog_node(con, supplier_id, sub_gid)
                        if node:
                            assign_article_catalog(con, art_id, node['id'])
                except Exception as exc:
                    log.warning(f"Upsert-Fehler {art.get('supplier_pid','?')}: {exc}")
                    stats['errors'] += 1

    # Streaming-Parse (iterparse für große Dateien)
    ctx = ET.iterparse(xml_path, events=('end',))
    skipped_no_aid = 0
    for event, elem in ctx:
        if _tag(elem) != 'ARTICLE':
            continue
        try:
            art = _parse_article(elem, prefix, strip_mime_source_prefix=strip_mime_source_prefix)
            pid = art['supplier_pid']
            if not pid:
                skipped_no_aid += 1
                continue  # Artikel ohne SUPPLIER_AID überspringen
            # Catalog-Mapping eintragen
            if pid in catalog_map:
                art['catalog_group_id'], art['catalog_sub_group_id'] = catalog_map[pid]
            if desc_regex_rules:
                _apply_description_regex(art, desc_regex_rules)
            if udx_inject_map:
                _apply_udx_inject(art, udx_inject_map)
            # Maße/Gewicht vereinheitlichen (Einheit aus Maßeinheit/Gewichtseinheit,
            # "140,000" → 140 mm, Nullwerte raus) – lib/dimension_normalize.py
            art['features'], _dst = normalize_dimension_features(art.get('features', []))
            if _dst and any(_dst.values()):
                dims_applied += 1
            if global_features:
                art['features'] = apply_global_features(art.get('features', []), global_features,
                                                        art.get('product_id') or '', pid)
            if extra_by_pid or extra_by_spid:
                extra = (extra_by_pid.get((art.get('product_id') or '').upper())
                         or extra_by_spid.get(pid.upper()))
                if extra:
                    art['features'] = _apply_extra_features(art.get('features', []), extra)
                    extra_applied += 1
            # Abgeleitete Features (z.B. Ursprungsregion 05 bei Ursprungsland DE)
            n_before = len(art.get('features', []))
            art['features'] = apply_derived_features(art.get('features', []))
            if len(art['features']) > n_before:
                derived_applied += 1
            # Marken umbenennen (postprocess_brands.csv)
            if brand_rules and apply_brand_rules(art, brand_rules):
                brands_applied += 1
            batch.append(art)
            if len(batch) >= batch_size:
                _flush(batch)
                batch.clear()
        except Exception as exc:
            log.warning(f"Parse-Fehler: {exc}")
            stats['errors'] += 1
        finally:
            elem.clear()

    if skipped_no_aid:
        p(f"DB-Import [{sup_name}]: {skipped_no_aid} Artikel ohne SUPPLIER_AID übersprungen",
          tag="warn")

    if batch:
        _flush(batch)

    if extra_applied:
        p(f"DB-Import [{sup_name}]: Zusatz-Features (postprocess_features.csv) "
          f"bei {extra_applied} Artikeln übernommen")
    if derived_applied:
        p(f"DB-Import [{sup_name}]: Ursprungsregion bei {derived_applied} Artikeln ergänzt "
          f"(aus Ursprungsland, config.ORIGIN_REGION_DEFAULTS)")
    if brands_applied:
        p(f"DB-Import [{sup_name}]: Marke (postprocess_brands.csv) bei {brands_applied} "
          f"Artikeln umbenannt")
    if dims_applied:
        p(f"DB-Import [{sup_name}]: Maße/Gewicht bei {dims_applied} Artikeln vereinheitlicht "
          f"(Einheit, Dezimalkomma, Nullwerte entfernt)")

    # Stale-Cleanup (Soft-Delete): Artikel dieses Lieferanten die in diesem Lauf
    # nicht angefasst wurden (last_seen < import_start) → im BMEcat nicht mehr
    # vorhanden → active=0. Bleiben in der DB (für PIM-Export "inaktiv"),
    # werden aber aus VENDOSYS-Export/Viewer ausgeblendet (query_changed filtert active=1).
    #
    # Sicherheits-Guard: wenn gar keine Artikel verarbeitet wurden (z.B. leere
    # oder fehlerhafte XML-Datei), NICHT deaktivieren — sonst verlieren wir alle
    # vorhandenen Artikel komplett aus dem aktiven Bestand.
    total_processed = stats['new'] + stats['updated'] + stats['unchanged']
    dropped_articles: list[dict] = []
    if total_processed == 0:
        p(f"DB-Import [{sup_name}]: Stale-Cleanup übersprungen "
          f"(0 Artikel verarbeitet — XML leer oder fehlerhaft?)", tag="warn")
    else:
        try:
            from lib.article_db import deactivate_stale
            with transaction(con):
                stale_rows = deactivate_stale(con, supplier_id, import_start)
            dropped_articles = [{"product_id": r["product_id"],
                                 "supplier_name": sup_name} for r in stale_rows]
            if dropped_articles:
                p(f"DB-Import [{sup_name}]: {len(dropped_articles)} Artikel nicht mehr im Katalog "
                  f"→ deaktiviert", tag="dim")
                for a in dropped_articles[:5]:
                    p(f"  deaktiviert: {a['product_id']}", tag="dim")
                    # Dropped-Event an Collector weiterleiten
                    try:
                        p("", tag="dim", _dropped=a)
                    except TypeError:
                        pass   # progress_cb unterstützt _dropped nicht → ok
                if len(dropped_articles) > 5:
                    p(f"  … und {len(dropped_articles)-5} weitere", tag="dim")
        except Exception as exc:
            log.warning(f"Stale-Cleanup Fehler: {exc}")
            dropped_articles = []

    total = stats['new'] + stats['updated'] + stats['unchanged']
    p(f"DB-Import [{sup_name}]: {total} Artikel "
      f"(+{stats['new']} neu, ~{stats['updated']} geändert, "
      f"={stats['unchanged']} unverändert, !{stats['errors']} Fehler)", tag='ok')
    # last_import_date für diesen Lieferanten/XML aktualisieren
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(suppliers)")]
        if 'last_import_date' not in cols:
            con.execute("ALTER TABLE suppliers ADD COLUMN last_import_date TEXT")
        if 'last_import_xml' not in cols:
            con.execute("ALTER TABLE suppliers ADD COLUMN last_import_xml TEXT")
        con.execute(
            "UPDATE suppliers SET last_import_date=?, last_import_xml=? WHERE id=?",
            (_now(), xml_name, supplier_id))
        con.commit()
    except Exception as exc:
        log.debug(f"last_import_date Fehler: {exc}")

    stats["dropped"] = dropped_articles
    return stats
