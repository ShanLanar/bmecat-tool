# lib/opentrans.py – Vorschau: Auftrag (aus Conrad/Kaufland/eBay) als openTRANS-1.2-Bestellung (ORDER)
#
# NUR VORSCHAU: Der XML-Text wird angezeigt bzw. gespeichert, aber nirgendwohin gesendet.
# Aufbau nach openTRANS (Namensraum http://www.opentrans.org/XMLSchema/1.0, Produktdaten im BMEcat-Namensraum
# "bmecat:"). Der Aufbau ist aus der Spezifikation nachgebildet und NICHT gegen das XSD Ihres ERP geprüft –
# bitte mit einer Musterbestellung des ERP vergleichen; Abweichungen (Pflichtfelder, Rollen, Codelisten)
# lassen sich zentral in diesem Modul anpassen.
#
# Zuordnung:  Lieferant = wir (Konfiguration "supplier"), Käufer = Kunde des Portals,
#             Rechnungs-/Lieferadresse als ORDER_PARTY mit Rollen invoice / delivery.

from datetime import datetime
from xml.sax.saxutils import escape

NS = "http://www.opentrans.org/XMLSchema/1.0"
BMECAT = "http://www.bmecat.org/bmecat/2005"
_COUNTRY = {"DEUTSCHLAND": "DE", "GERMANY": "DE", "ÖSTERREICH": "AT", "AUSTRIA": "AT", "SCHWEIZ": "CH"}


def _e(v) -> str:
    return escape(str(v if v is not None else ""))


def _num(x, nd=2) -> str:
    try:
        return f"{float(x):.{nd}f}"
    except (TypeError, ValueError):
        return f"{0:.{nd}f}"


def _date(iso: str) -> str:
    s = (iso or "").strip().replace(" ", "T")
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).strftime("%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return s[:19] if s else datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _country(c: str) -> str:
    c = (c or "").strip()
    return _COUNTRY.get(c.upper(), c.upper()[:2] if len(c) >= 2 else "DE")


def _party(role: str, party_id: str, a: dict, ind: str) -> str:
    L = [f"{ind}<ORDER_PARTY>", f'{ind}  <bmecat:PARTY_ID type="supplier_specific">{_e(party_id)}</bmecat:PARTY_ID>',
         f"{ind}  <PARTY_ROLE>{role}</PARTY_ROLE>", f"{ind}  <ADDRESS>"]
    name = a.get("company") or a.get("name") or ""
    L.append(f"{ind}    <bmecat:NAME>{_e(name)}</bmecat:NAME>")
    if a.get("company") and a.get("name"):
        L.append(f"{ind}    <bmecat:NAME2>{_e(a['name'])}</bmecat:NAME2>")
    if a.get("name"):
        L.append(f"{ind}    <bmecat:CONTACT_DETAILS><bmecat:CONTACT_NAME>{_e(a['name'])}</bmecat:CONTACT_NAME></bmecat:CONTACT_DETAILS>")
    L += [f"{ind}    <bmecat:STREET>{_e(a.get('street'))}</bmecat:STREET>", f"{ind}    <bmecat:ZIP>{_e(a.get('zip'))}</bmecat:ZIP>",
          f"{ind}    <bmecat:CITY>{_e(a.get('city'))}</bmecat:CITY>",
          f"{ind}    <bmecat:COUNTRY_CODED>{_e(_country(a.get('country')))}</bmecat:COUNTRY_CODED>"]
    if a.get("phone"):
        L.append(f'{ind}    <bmecat:PHONE type="other">{_e(a["phone"])}</bmecat:PHONE>')
    if a.get("email"):
        L.append(f"{ind}    <bmecat:EMAIL>{_e(a['email'])}</bmecat:EMAIL>")
    L += [f"{ind}  </ADDRESS>", f"{ind}</ORDER_PARTY>"]
    return "\n".join(L)


def order_to_opentrans(o: dict, supplier: dict = None) -> str:
    """Auftrag (lib.orders-Modell) → openTRANS-1.2-ORDER (Text)."""
    supplier = supplier or {"name": "Eigener Betrieb"}
    oid = f"{o['portal'].upper()}-{o['id']}"
    cur = o.get("currency") or "EUR"
    buyer_id = (o["buyer"].get("email") or o["buyer"].get("name") or "Kunde").strip()
    L = ['<?xml version="1.0" encoding="UTF-8"?>',
         f'<ORDER version="1.2" type="standard" xmlns="{NS}" xmlns:bmecat="{BMECAT}">',
         "  <ORDER_HEADER>",
         "    <CONTROL_INFO>",
         f"      <GENERATOR_INFO>BMEcat-Tool Vorschau (Quelle: {_e(o['portal'])}, Status: {_e(o.get('state_label'))})</GENERATOR_INFO>",
         f"      <GENERATION_DATE>{datetime.now():%Y-%m-%dT%H:%M:%S}</GENERATION_DATE>",
         "    </CONTROL_INFO>",
         "    <ORDER_INFO>",
         f"      <ORDER_ID>{_e(oid)}</ORDER_ID>",
         f"      <ORDER_DATE>{_e(_date(o.get('created')))}</ORDER_DATE>",
         "      <ORDER_PARTIES>",
         f'        <bmecat:BUYER_ID type="supplier_specific">{_e(buyer_id)}</bmecat:BUYER_ID>',
         _party("buyer", buyer_id, o["buyer"], "        "),
         _party("supplier", supplier.get("id") or supplier.get("name", ""), {"name": supplier.get("name", ""),
                "street": supplier.get("street", ""), "zip": supplier.get("zip", ""), "city": supplier.get("city", ""),
                "country": supplier.get("country", "DE")}, "        "),
         _party("invoice", buyer_id, o.get("bill_to") or o["buyer"], "        "),
         _party("delivery", buyer_id, o.get("ship_to") or o["buyer"], "        "),
         "      </ORDER_PARTIES>",
         f"      <bmecat:CURRENCY>{_e(cur)}</bmecat:CURRENCY>",
         f"      <CUSTOMER_ORDER_REFERENCE><ORDER_ID>{_e(o['id'])}</ORDER_ID></CUSTOMER_ORDER_REFERENCE>"]
    if o.get("note"):
        L.append(f"      <REMARKS type=\"delivery\">{_e(o['note'])}</REMARKS>")
    L += ["    </ORDER_INFO>", "  </ORDER_HEADER>", "  <ORDER_ITEM_LIST>"]
    total_net = 0.0
    for i, ln in enumerate(o.get("lines") or [], 1):
        qty = max(int(ln.get("qty") or 1), 1)
        unit = float(ln.get("unit") or 0)
        line_amount = unit * qty
        total_net += line_amount
        L += ["    <ORDER_ITEM>", f"      <LINE_ITEM_ID>{i}</LINE_ITEM_ID>", "      <PRODUCT_ID>",
              f"        <bmecat:SUPPLIER_PID>{_e(ln.get('sku'))}</bmecat:SUPPLIER_PID>"]
        if ln.get("ean"):
            L.append(f'        <bmecat:INTERNATIONAL_PID type="ean">{_e(ln["ean"])}</bmecat:INTERNATIONAL_PID>')
        L += [f"        <bmecat:DESCRIPTION_SHORT>{_e(ln.get('title'))}</bmecat:DESCRIPTION_SHORT>", "      </PRODUCT_ID>",
              f"      <QUANTITY>{qty}</QUANTITY>", "      <bmecat:ORDER_UNIT>C62</bmecat:ORDER_UNIT>",
              "      <PRODUCT_PRICE_FIX>", f"        <bmecat:PRICE_AMOUNT>{_num(unit)}</bmecat:PRICE_AMOUNT>"]
        if ln.get("vat") is not None:
            rate = float(ln["vat"])
            L += ["        <TAX_DETAILS_FIX>", "          <bmecat:TAX_TYPE>vat</bmecat:TAX_TYPE>",
                  f"          <TAX>{_num(rate / 100.0 if rate > 1 else rate, 4)}</TAX>", "        </TAX_DETAILS_FIX>"]
        L += ["      </PRODUCT_PRICE_FIX>", f"      <PRICE_LINE_AMOUNT>{_num(line_amount)}</PRICE_LINE_AMOUNT>", "    </ORDER_ITEM>"]
    L += ["  </ORDER_ITEM_LIST>", "  <ORDER_SUMMARY>", f"    <TOTAL_ITEM_NUM>{len(o.get('lines') or [])}</TOTAL_ITEM_NUM>",
          f"    <TOTAL_AMOUNT>{_num(o.get('total') or total_net)}</TOTAL_AMOUNT>", "  </ORDER_SUMMARY>", "</ORDER>", ""]
    return "\n".join(L)
