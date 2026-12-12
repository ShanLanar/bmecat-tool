# lib/opentrans_in.py – openTRANS-ORDER (z. B. Unite/Mercateo, per E-Mail) lesen → gemeinsames Auftragsmodell (lib/orders.py)
#
# Quellen: .xml-Dateien oder ganze E-Mails (.eml, XML als Anhang) in einem Ordner (Standard: <BASE_DIR>/orders_unite).
# Nur lesend. Namensräume und openTRANS-Version (1.0 / 1.2 / 2.1) werden toleriert: ausgewertet wird nach lokalen Tag-Namen.
# Ohne echte Beispieldatei von Unite ist das ein Entwurf nach dem Standard – Abweichungen zeigt "Prüfen" im Aufträge-Reiter.

import email
import os
import re
import xml.etree.ElementTree as ET
from email import policy


def _ln(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _kids(el, name):
    return [c for c in el if _ln(c.tag) == name]


def _find(el, *path):
    """Erstes Element entlang des Pfads (lokale Namen), sonst None."""
    cur = [el]
    for name in path:
        nxt = []
        for c in cur:
            nxt += _kids(c, name)
        cur = nxt
        if not cur:
            return None
    return cur[0]


def _txt(el, *path, default="") -> str:
    n = _find(el, *path) if el is not None else None
    return (n.text or "").strip() if n is not None and n.text else default


def _num(v, default=0.0) -> float:
    try:
        return float(str(v).replace(",", ".")) if v not in (None, "") else default
    except ValueError:
        return default


def _iter(el, name):
    return [c for c in el.iter() if _ln(c.tag) == name]


def _party(p) -> dict:
    a = _find(p, "ADDRESS") if p is not None else None
    if a is None:
        a = p
    if a is None:
        return {"name": "", "company": "", "street": "", "zip": "", "city": "", "country": "", "email": "", "phone": ""}
    names = [_txt(a, "NAME"), _txt(a, "NAME2"), _txt(a, "NAME3")]
    contact = " ".join(x for x in (_txt(a, "CONTACT_DETAILS", "TITLE"), _txt(a, "CONTACT_DETAILS", "FIRST_NAME"),
                                   _txt(a, "CONTACT_DETAILS", "CONTACT_NAME")) if x)
    country = _txt(a, "COUNTRY_CODED") or _txt(a, "COUNTRY")
    phone = ""
    for ph in _kids(a, "PHONE"):
        phone = (ph.text or "").strip() or phone
    return {"name": contact or (names[0] if names else ""), "company": " ".join(x for x in names[:1] + names[1:] if x) if contact else " ".join(names[1:]).strip(),
            "street": ", ".join(x for x in (_txt(a, "STREET"), _txt(a, "BOXNO")) if x), "zip": _txt(a, "ZIP") or _txt(a, "ZIPBOX"),
            "city": _txt(a, "CITY"), "country": country, "email": _txt(a, "EMAIL"), "phone": phone}


def parse_order(xml_bytes: bytes, source: str = "") -> dict:
    """Ein openTRANS-ORDER → Auftrag im Modell von lib/orders.py (portal 'unite'). Wirft ValueError, wenn es kein ORDER ist."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as e:
        raise ValueError(f"kein gültiges XML: {e}")
    if _ln(root.tag).upper() != "ORDER":
        raise ValueError(f"Wurzelelement '{_ln(root.tag)}' ist kein ORDER")
    info = _find(root, "ORDER_HEADER", "ORDER_INFO")
    if info is None:
        raise ValueError("ORDER_HEADER/ORDER_INFO fehlt")
    parties = {}
    for p in _iter(info, "ORDER_PARTY") + _iter(info, "PARTY"):
        roles = [(r.text or "").strip().lower() for r in _iter(p, "PARTY_ROLE")]
        for role in roles or [""]:
            parties.setdefault(role, p)
    buyer_p = parties.get("buyer") or parties.get("")
    ship = _party(parties.get("delivery") or buyer_p)
    bill = _party(parties.get("invoice") or buyer_p)
    buyer = _party(buyer_p)
    if not buyer["email"]:
        buyer["email"] = ship["email"] or bill["email"]
    lines = []
    for it in _iter(root, "ORDER_ITEM"):
        pid = _find(it, "PRODUCT_ID")
        price = _find(it, "PRODUCT_PRICE_FIX") or _find(it, "ARTICLE_PRICE")
        qty = _num(_txt(it, "QUANTITY"), 1.0)
        tax = _txt(price, "TAX_DETAILS_FIX", "TAX") or _txt(price, "TAX_DETAILS", "TAX") if price is not None else ""
        t = _num(tax, -1.0)
        ean = ""
        for ip in _iter(pid, "INTERNATIONAL_PID") if pid is not None else []:
            ean = ean or (ip.text or "").strip()
        lines.append({"sku": _txt(pid, "SUPPLIER_PID") if pid is not None else "", "ean": ean,
                      "title": _txt(pid, "DESCRIPTION_SHORT") if pid is not None else "",
                      "qty": int(qty) if qty == int(qty) else qty, "unit": _num(_txt(price, "PRICE_AMOUNT")) if price is not None else 0.0,
                      "vat": (t * 100 if 0 <= t <= 1 else t) if t >= 0 else None,
                      "buyer_pid": _txt(pid, "BUYER_PID") if pid is not None else "", "unit_code": _txt(it, "ORDER_UNIT")})
    total = _num(_txt(root, "ORDER_SUMMARY", "TOTAL_AMOUNT"), sum(l["unit"] * l["qty"] for l in lines))
    remarks = " | ".join((r.text or "").strip() for r in _iter(info, "REMARK") + _iter(info, "REMARKS") if (r.text or "").strip())
    created = _txt(info, "ORDER_DATE")
    return {"portal": "unite", "id": _txt(info, "ORDER_ID"), "state": "received", "state_label": "Eingegangen", "group": "todo",
            "created": created, "currency": _txt(info, "CURRENCY") or "EUR", "total": total, "shipping": 0.0,
            "buyer": buyer, "ship_to": ship, "bill_to": bill, "lines": lines, "note": remarks, "source": source}


def _xml_parts(path: str):
    """[(name, bytes)] – die XML-Teile einer Datei (.xml selbst, .eml: Anhänge und XML im Text)."""
    low = path.lower()
    if low.endswith(".xml"):
        with open(path, "rb") as f:
            return [(os.path.basename(path), f.read())]
    if low.endswith(".eml"):
        with open(path, "rb") as f:
            msg = email.message_from_binary_file(f, policy=policy.default)
        out = []
        for part in msg.walk():
            name = part.get_filename() or ""
            ctype = part.get_content_type()
            if name.lower().endswith(".xml") or ctype in ("application/xml", "text/xml"):
                data = part.get_payload(decode=True)
                if data:
                    out.append((name or os.path.basename(path), data))
            elif ctype == "text/plain" and not name:
                body = part.get_content()
                m = re.search(r"<\?xml.*?</ORDER>|<ORDER[\s>].*?</ORDER>", body, re.S)
                if m:
                    out.append((os.path.basename(path), m.group(0).encode("utf-8")))
        return out
    return []


def read_folder(folder: str) -> tuple:
    """(aufträge, probleme) aus allen .xml/.eml im Ordner (ohne Unterordner), neueste zuerst; doppelte Bestellnummern fallen weg."""
    orders, problems, seen = [], [], set()
    if not os.path.isdir(folder):
        return [], [f"Ordner fehlt: {folder}"]
    for fn in sorted(os.listdir(folder)):
        path = os.path.join(folder, fn)
        if not os.path.isfile(path) or not fn.lower().endswith((".xml", ".eml")):
            continue
        try:
            parts = _xml_parts(path)
        except Exception as e:
            problems.append(f"{fn}: {e}")
            continue
        if not parts:
            problems.append(f"{fn}: kein XML gefunden")
        for name, data in parts:
            try:
                o = parse_order(data, fn if name == fn else f"{fn} ({name})")
            except ValueError as e:
                problems.append(f"{fn}: {e}")
                continue
            if o["id"] and o["id"] in seen:
                continue
            seen.add(o["id"])
            orders.append(o)
    orders.sort(key=lambda o: o["created"], reverse=True)
    return orders, problems
