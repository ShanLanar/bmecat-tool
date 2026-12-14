# lib/orders.py – Aufträge aller Portale lesen (nur lesend) und in ein gemeinsames Modell bringen
#
# Quellen:  Conrad (Mirakl OR11 GET /api/orders), Kaufland (GET /order-units), eBay (Trading GetOrders).
#           Otto und Netto: noch keine Anbindung (kein Zugang bzw. keine API).
# Gemeinsames Modell je Auftrag:
#   portal, id, state (Roh-Status), state_label, group (todo|run|ok|bad), created (ISO), currency,
#   total, shipping, buyer / ship_to / bill_to {name, company, street, zip, city, country, email, phone},
#   lines [{sku, ean, title, qty, unit, vat}]  (unit = Einzelpreis wie vom Portal geliefert), note
# Es wird nichts angenommen, versendet oder geändert.

import os
from collections import Counter
from datetime import datetime, timedelta, timezone

PORTAL_LABELS = {"conrad": "Conrad", "kaufland": "Kaufland", "ebay": "eBay", "otto": "OTTO", "unite": "Unite", "manomano": "ManoMano"}


def _f(v, default=0.0) -> float:
    try:
        return float(str(v).replace(",", ".")) if v not in (None, "") else default
    except ValueError:
        return default


def _s(v) -> str:
    return "" if v is None else str(v).strip()


def _addr(a: dict) -> dict:
    a = a or {}
    first = _s(a.get("first_name") or a.get("firstname"))
    last = _s(a.get("last_name") or a.get("lastname"))
    street = " ".join(x for x in (_s(a.get("street") or a.get("street_1")), _s(a.get("house_number"))) if x)
    if _s(a.get("street_2")):
        street += ", " + _s(a.get("street_2"))
    return {"name": " ".join(x for x in (first, last) if x), "company": _s(a.get("company_name") or a.get("company")),
            "street": street, "zip": _s(a.get("postcode") or a.get("zip_code") or a.get("zip")),
            "city": _s(a.get("city")), "country": _s(a.get("country_iso_code") or a.get("country")),
            "email": _s(a.get("email")), "phone": _s(a.get("phone") or a.get("phone_secondary"))}


# ── Conrad ───────────────────────────────────────────────────────────────────
_CONRAD_STATES = {
    "STAGING": ("In Vorbereitung", "run"), "WAITING_ACCEPTANCE": ("Wartet auf Annahme", "todo"),
    "WAITING_DEBIT": ("Wartet auf Zahlung", "run"), "WAITING_DEBIT_PAYMENT": ("Zahlung läuft", "run"),
    "SHIPPING": ("Versandbereit", "todo"), "SHIPPED": ("Versendet", "run"), "TO_COLLECT": ("Abholbereit", "run"),
    "RECEIVED": ("Erhalten", "ok"), "CLOSED": ("Abgeschlossen", "ok"), "REFUSED": ("Abgelehnt", "bad"),
    "CANCELED": ("Storniert", "bad"), "CANCELLED": ("Storniert", "bad"), "INCIDENT_OPEN": ("Reklamation offen", "bad"),
}


def parse_conrad(o: dict) -> dict:
    st = _s(o.get("order_state")).upper()
    label, grp = _CONRAD_STATES.get(st, (st or "?", "run"))
    cust = o.get("customer") or {}
    bill, ship = _addr(cust.get("billing_address")), _addr(cust.get("shipping_address"))
    for a in (bill, ship):
        if not a["name"]:
            a["name"] = " ".join(x for x in (_s(cust.get("firstname")), _s(cust.get("lastname"))) if x)
    buyer = dict(bill)
    buyer["email"] = buyer["email"] or _s(o.get("customer_notification_email") or cust.get("email"))
    lines = []
    for ln in o.get("order_lines") or []:
        tax = (ln.get("taxes") or [{}])[0] if isinstance(ln.get("taxes"), list) and ln.get("taxes") else {}
        lines.append({"sku": _s(ln.get("offer_sku") or ln.get("product_sku")), "ean": "",
                      "title": _s(ln.get("product_title")), "qty": int(_f(ln.get("quantity"), 1)),
                      "unit": _f(ln.get("price_unit") if ln.get("price_unit") is not None else ln.get("price")),
                      "vat": _f(tax.get("rate")) if tax else None})
    return {"portal": "conrad", "id": _s(o.get("order_id") or o.get("commercial_id")), "state": st, "state_label": label,
            "group": grp, "created": _s(o.get("created_date")), "currency": _s(o.get("currency_iso_code") or o.get("currency")) or "EUR",
            "total": _f(o.get("total_price")), "shipping": _f(o.get("shipping_price")), "buyer": buyer,
            "ship_to": ship if ship["street"] or ship["city"] else buyer, "bill_to": bill, "lines": lines,
            "note": ""}


def fetch_conrad(cfg: dict, days=None, max_orders: int = 100000) -> list:
    """days=None: alle Aufträge ohne Zeitfilter (seitenweise)."""
    from lib.mirakl_api import MiraklClient, MiraklError, find_list
    c = MiraklClient(cfg, timeout=60, retries=1)
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ") if days else None
    out, offset = [], 0
    while len(out) < max_orders:
        try:
            data = c.get_json("/api/orders", {"start_date": since, "max": 100, "offset": offset})
        except MiraklError as e:
            if e.status in (401, 403):
                raise MiraklError("Conrad verweigert den Zugriff auf Aufträge (der API-Key hat kein Leserecht).", e.status)
            raise
        got = find_list(data, "orders")
        out.extend(parse_conrad(o) for o in got if isinstance(o, dict))
        offset += 100
        total = data.get("total_count") if isinstance(data, dict) else None
        if not got or len(got) < 100 or (total is not None and offset >= total):
            break
    return out


# ── Kaufland ─────────────────────────────────────────────────────────────────
_KAUFLAND_STATES = [("open", "Neu (15-Min-Frist)", "run"), ("need_to_be_sent", "Versandbereit", "todo"),
                    ("sent", "Versendet", "run"), ("received", "Zugestellt", "ok"), ("returned", "Retoure", "bad"),
                    ("cancelled", "Storniert", "bad")]


def parse_kaufland(order_id: str, units: list) -> dict:
    """Einheiten (Order Units) eines Kaufland-Auftrags → ein Auftrag. Preise in Cent."""
    sts = [_s(u.get("status")).lower() for u in units]
    state, label, grp = sts[0] if sts else "", sts[0] if sts else "?", "run"
    for code, lab, g in _KAUFLAND_STATES:                       # frühester offener Status bestimmt den Auftrag
        if code in sts:
            state, label, grp = code, lab, g
            break
    u0 = units[0] if units else {}
    ship, bill = _addr(u0.get("shipping_address")), _addr(u0.get("billing_address"))
    buyer = dict(bill)
    buyer["email"] = _s((u0.get("buyer") or {}).get("email"))
    lines, total, shipping = [], 0.0, 0.0
    for u in units:
        prod = u.get("product") or {}
        eans = prod.get("eans") or {}
        ean = _s(next(iter(eans.values()), "")) if isinstance(eans, dict) else _s(eans[0] if eans else "")
        net = _f(u.get("revenue_net")) / 100.0 if u.get("revenue_net") is not None else None
        price = _f(u.get("price")) / 100.0
        total += price
        shipping += _f(u.get("shipping_rate")) / 100.0
        lines.append({"sku": _s(u.get("id_offer")), "ean": ean, "title": _s(prod.get("title")), "qty": 1,
                      "unit": net if net is not None else price, "vat": _f(u.get("vat")) if u.get("vat") is not None else None,
                      "gross": price})
    return {"portal": "kaufland", "id": order_id, "state": state, "state_label": label, "group": grp,
            "created": _s(u0.get("ts_created_iso")), "currency": "EUR", "total": total + shipping, "shipping": shipping,
            "buyer": buyer, "ship_to": ship if (ship["street"] or ship["city"]) else buyer, "bill_to": bill,
            "lines": lines, "note": _s(u0.get("note"))}


def fetch_kaufland(cfg: dict, days=None, max_units: int = 200000) -> list:
    """days=None: alle Auftragspositionen aller Status ohne Zeitfilter."""
    from lib.kaufland_api import KauflandClient, KauflandError
    c = KauflandClient(cfg, timeout=60, retries=1)
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ") if days else None
    by_order: dict = {}
    n = 0
    for code, _l, _g in _KAUFLAND_STATES:
        try:
            rows = c.pages("/order-units", {"status": code, "ts_created_from_iso": since} if since else {"status": code},
                           limit=100, max_items=max_units)
        except KauflandError as e:
            if e.status in (401, 403):
                detail = (e.body or "").replace("\n", " ")[:160]
                raise KauflandError(f"Kaufland: /order-units HTTP {e.status} – {detail or 'ohne Text'}. "
                                    "Prüfen: 'Verbindung testen' im Reiter Kaufland (Keys/Signatur) und die Rechte des "
                                    "API-Zugangs für Bestellungen.", e.status)
            if e.status == 400:                                     # Datumsfilter nicht akzeptiert → ohne
                rows = c.pages("/order-units", {"status": code}, limit=100, max_items=max_units)
            else:
                raise
        for u in rows:
            if isinstance(u, dict):
                by_order.setdefault(_s(u.get("id_order")), []).append(u)
                n += 1
    return [parse_kaufland(oid, us) for oid, us in by_order.items()]


# ── eBay ─────────────────────────────────────────────────────────────────────

def parse_ebay(el, ns: str) -> dict:
    """<Order> aus Trading GetOrders → Auftrag."""
    def t(node, path, default=""):
        cur = node
        for part in path.split("/"):
            cur = cur.find(f"{{{ns}}}{part}") if cur is not None else None
        return (cur.text or "").strip() if cur is not None and cur.text else default

    status = t(el, "OrderStatus")
    paid, shipped = t(el, "PaidTime"), t(el, "ShippedTime")
    if status == "Cancelled":
        label, grp = "Storniert", "bad"
    elif shipped:
        label, grp = "Versendet", "ok"
    elif paid:
        label, grp = "Bezahlt – zu versenden", "todo"
    elif status in ("Active", "InProcess"):
        label, grp = "Zahlung offen", "run"
    else:
        label, grp = status or "?", "run"
    sa = el.find(f"{{{ns}}}ShippingAddress")
    ship = {"name": t(sa, "Name"), "company": "", "street": ", ".join(x for x in (t(sa, "Street1"), t(sa, "Street2")) if x),
            "zip": t(sa, "PostalCode"), "city": t(sa, "CityName"), "country": t(sa, "Country"),
            "email": "", "phone": t(sa, "Phone")} if sa is not None else _addr({})
    lines, email = [], ""
    for tr in el.findall(f"{{{ns}}}TransactionArray/{{{ns}}}Transaction"):
        email = email or t(tr, "Buyer/Email")
        price = tr.find(f"{{{ns}}}TransactionPrice")
        vat = t(tr, "Taxes/TaxDetails/TaxPercent")
        lines.append({"sku": t(tr, "Item/SKU") or t(tr, "Item/ItemID"), "ean": "", "title": t(tr, "Item/Title"),
                      "qty": int(_f(t(tr, "QuantityPurchased"), 1)), "unit": _f(price.text if price is not None else 0),
                      "vat": _f(vat) if vat else None})
    cur_el = el.find(f"{{{ns}}}Total")
    buyer = dict(ship)
    buyer["email"] = email
    return {"portal": "ebay", "id": t(el, "OrderID"), "state": status, "state_label": label, "group": grp,
            "created": t(el, "CreatedTime"), "currency": (cur_el.get("currencyID") if cur_el is not None else "") or "EUR",
            "total": _f(cur_el.text if cur_el is not None else 0), "shipping": _f(t(el, "ShippingServiceSelected/ShippingServiceCost")),
            "buyer": buyer, "ship_to": ship, "bill_to": buyer, "lines": lines, "note": t(el, "BuyerCheckoutMessage")}


def fetch_ebay(connections: dict, days=None, max_years: int = 2) -> list:
    # eBay Trading API (GetOrders): nur die letzten 90 Tage abrufbar → hier hart auf 89 Tage begrenzt.
    """eBay liefert je Abfrage höchstens 90 Tage – längere Zeiträume (days=None: alles, bis max_years zurück) werden in
    90-Tage-Fenstern abgeholt; Doppelte (nach OrderID) fallen weg."""
    from lib import ebay_api as eb
    _env, cfg = eb.resolve_config(connections)
    now = datetime.now(timezone.utc)
    span = min(int(days), 89) if days else 89
    seen, out = set(), []
    end = now
    remaining = span
    while remaining > 0:
        win = min(remaining, 90)
        start = end - timedelta(days=win)
        frm, to = start.strftime("%Y-%m-%dT%H:%M:%S.000Z"), end.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        page, pages = 1, 1
        while page <= pages:
            body = (f"<CreateTimeFrom>{frm}</CreateTimeFrom><CreateTimeTo>{to}</CreateTimeTo><OrderRole>Seller</OrderRole>"
                    f"<OrderStatus>All</OrderStatus><DetailLevel>ReturnAll</DetailLevel>"
                    f"<Pagination><EntriesPerPage>100</EntriesPerPage><PageNumber>{page}</PageNumber></Pagination>")
            root = eb.trading_call(cfg, "GetOrders", body)
            pr = root.find(f"{{{eb._NS}}}PaginationResult")
            if pr is not None:
                pages = int(eb._t(pr, "TotalNumberOfPages", "1") or 1)
            for el in root.findall(f"{{{eb._NS}}}OrderArray/{{{eb._NS}}}Order"):
                o = parse_ebay(el, eb._NS)
                if o["id"] and o["id"] not in seen:
                    seen.add(o["id"])
                    out.append(o)
            page += 1
        end = start
        remaining -= win
    return out


# ── OTTO ─────────────────────────────────────────────────────────────────────

_OTTO_STATES = [("ANNOUNCED", "Angekündigt", "run"), ("PROCESSABLE", "Zu versenden", "todo"), ("SENT", "Versendet", "ok"),
                ("RETURNED", "Retourniert", "bad"), ("CANCELLED_BY_PARTNER", "Storniert (Partner)", "bad"),
                ("CANCELLED_BY_MARKETPLACE", "Storniert (OTTO)", "bad")]


def _otto_addr(a) -> dict:
    a = a if isinstance(a, dict) else {}
    street = " ".join(x for x in (_s(a.get("street")), _s(a.get("houseNumber"))) if x)
    return {"name": " ".join(x for x in (_s(a.get("firstName")), _s(a.get("lastName"))) if x), "company": _s(a.get("addition")),
            "street": street, "zip": _s(a.get("zipCode") or a.get("postalCode")), "city": _s(a.get("city")), "country": _s(a.get("countryCode")),
            "email": _s(a.get("email")), "phone": _s(a.get("phoneNumber"))}


def _otto_money(m) -> float:
    return _f(m.get("amount")) if isinstance(m, dict) else _f(m)


def parse_otto(o: dict) -> dict:
    """Auftrag aus GET /v4/orders (Felder nach der OpenAPI-Spezifikation orders-v4; noch nicht an echten Daten geprüft)."""
    items = [i for i in (o.get("positionItems") or []) if isinstance(i, dict)]
    sts = [_s(i.get("fulfillmentStatus")) for i in items]
    state, label, grp = (sts[0] if sts else ""), (sts[0] if sts else "?"), "run"
    for code, lab, g in _OTTO_STATES:                                   # frühester offener Status bestimmt den Auftrag
        if code in sts:
            state, label, grp = code, lab, g
            break
    ship, bill = _otto_addr(o.get("deliveryAddress")), _otto_addr(o.get("invoiceAddress"))
    buyer = dict(bill if (bill["street"] or bill["city"]) else ship)
    buyer["email"] = buyer["email"] or _s(o.get("customerEmail"))
    lines, total, cur = [], 0.0, "EUR"
    for i in items:
        prod = i.get("product") or {}
        price = i.get("itemValueReducedGrossPrice") or i.get("itemValueGrossPrice") or {}
        gross = _otto_money(price)
        cur = _s(price.get("currency")) or cur if isinstance(price, dict) else cur
        total += gross
        vr = prod.get("vatRate")
        lines.append({"sku": _s(prod.get("sku")), "ean": _s(prod.get("ean")), "title": _s(prod.get("productTitle")), "qty": 1,
                      "unit": gross, "vat": _f(vr) if vr not in (None, "") else None, "gross": gross})
    fees = sum(_otto_money(x.get("deliveryFeeAmount") or x.get("amount") or x) for x in (o.get("initialDeliveryFees") or [])
               if isinstance(x, dict))
    return {"portal": "otto", "id": _s(o.get("orderNumber") or o.get("salesOrderId")), "state": state, "state_label": label,
            "group": grp, "created": _s(o.get("orderDate") or (o.get("orderLifecycleInformation") or {}).get("lifecycleChangeDate")), "currency": cur,
            "total": total + fees, "shipping": fees, "buyer": buyer, "ship_to": ship if (ship["street"] or ship["city"]) else buyer,
            "bill_to": bill, "lines": lines, "note": ""}


def fetch_otto(cfg: dict, days=None, max_orders: int = 200000) -> list:
    """days=None: alle Aufträge aller Status (je Status abgefragt, Doppelte nach salesOrderId entfernt). Nur lesend."""
    from lib.otto_api import OttoClient, OttoError
    c = OttoClient(cfg, timeout=60, retries=1)
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ") if days else None
    seen, out = set(), []
    for code, _l, _g in _OTTO_STATES:
        p = {"fulfillmentStatus": code, "limit": 128}
        if since:
            p["fromDate"] = since
        try:
            rows = c.pages("/v4/orders", p, max_items=max_orders)
        except OttoError as e:
            if e.status == 400 and "limit" in p:                    # Seitengröße nicht akzeptiert → ohne
                p.pop("limit")
                rows = c.pages("/v4/orders", p, max_items=max_orders)
            else:
                raise
        for r in rows:
            sid = _s(r.get("salesOrderId") or r.get("orderNumber"))
            if sid and sid not in seen:
                seen.add(sid)
                out.append(parse_otto(r))
    return out


# ── ManoMano ─────────────────────────────────────────────────────────────────

_MANO_STATES = {"PENDING": ("Wartet auf Annahme", "todo"), "WAITING_PAYMENT": ("Zahlung offen", "run"),
                "ACCEPTED": ("Angenommen – zu versenden", "todo"), "SHIPPED": ("Versendet", "ok"),
                "DELIVERED": ("Zugestellt", "ok"), "REFUSED": ("Abgelehnt", "bad"), "REFUNDED": ("Erstattet", "bad"),
                "CANCELLED": ("Storniert", "bad"), "CANCELED": ("Storniert", "bad")}


def _mano_money(m) -> float:
    return _f(m.get("amount")) if isinstance(m, dict) else _f(m)


def _mano_addr(a, cust=None) -> dict:
    a = a if isinstance(a, dict) else {}
    street = ", ".join(x for x in (_s(a.get("address_line1")), _s(a.get("address_line2")), _s(a.get("address_line3"))) if x)
    return {"name": " ".join(x for x in (_s(a.get("firstname")), _s(a.get("lastname"))) if x), "company": _s(a.get("company")),
            "street": street, "zip": _s(a.get("zipcode")), "city": _s(a.get("city")),
            "country": _s(a.get("country_iso") or a.get("country")), "email": _s(a.get("email")), "phone": _s(a.get("phone"))}


def parse_manomano(o: dict) -> dict:
    """Auftrag aus GET /orders/v1/orders (Felder nach der Postman-Doku manomano.dev)."""
    st = _s(o.get("status")).upper()
    label, grp = _MANO_STATES.get(st, (st.capitalize() or "?", "run"))
    adr = o.get("addresses") or {}
    ship, bill = _mano_addr(adr.get("shipping")), _mano_addr(adr.get("billing"))
    buyer = dict(bill if (bill["street"] or bill["city"]) else ship)
    buyer["email"] = buyer["email"] or ship["email"]
    lines, cur = [], "EUR"
    for pr in o.get("products") or []:
        if not isinstance(pr, dict):
            continue
        price = pr.get("product_price") or pr.get("price") or {}
        cur = _s(price.get("currency")) or cur if isinstance(price, dict) else cur
        net = pr.get("product_price_excluding_vat") or pr.get("price_excluding_vat")
        gross = _mano_money(price)
        vr = pr.get("vat_rate")
        lines.append({"sku": _s(pr.get("seller_sku")), "ean": "", "title": _s(pr.get("product_title") or pr.get("title")),
                      "qty": int(_f(pr.get("quantity"), 1)) or 1, "unit": _mano_money(net) if net else gross,
                      "vat": _f(vr) if vr not in (None, "") else None, "gross": gross})
    tp = o.get("total_price") or {}
    return {"portal": "manomano", "id": _s(o.get("order_reference")), "state": st, "state_label": label, "group": grp,
            "created": _s(o.get("created_at")), "currency": (_s(tp.get("currency")) if isinstance(tp, dict) else "") or cur,
            "total": _mano_money(tp), "shipping": _mano_money(o.get("shipping_price")),
            "buyer": buyer, "ship_to": ship, "bill_to": bill, "lines": lines, "note": ""}


def fetch_manomano(cfg: dict, days=None, max_orders: int = 200000) -> list:
    """days=None: alle Aufträge. Ohne eingetragene Vertrags-ID: alle aktiven Verträge des Schlüssels. Nur lesend."""
    from lib.manomano_api import ManoClient
    c = ManoClient(cfg, timeout=60, retries=1)
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ") if days else None
    out, seen = [], set()
    for cid in c.contract_ids():
        p = {"seller_contract_id": cid}
        if since:
            p["created_at_start"] = since
        for r in c.pages("/orders/v1/orders", p, max_items=max_orders):
            ref = _s(r.get("order_reference"))
            if ref and (cid, ref) not in seen:
                seen.add((cid, ref))
                out.append(parse_manomano(r))
    return out


# ── Zusammenfassung ──────────────────────────────────────────────────────────

def fetch_all(connections: dict, days=None, portals=("conrad", "kaufland", "ebay", "otto", "unite", "manomano")) -> dict:
    """{orders: [...neueste zuerst], errors: {portal: text}, skipped: {portal: grund}}.  days=None: alle Aufträge, ohne Zeitfilter."""
    orders, errors, skipped = [], {}, {}
    for p in portals:
        try:
            if p == "conrad":
                cfg = connections.get("conrad_mirakl", {})
                if not (cfg.get("host") and cfg.get("api_key")):
                    skipped[p] = "kein Zugang eingetragen"
                    continue
                orders += fetch_conrad(cfg, days)
            elif p == "kaufland":
                cfg = connections.get("kaufland_api", {})
                if not (cfg.get("client_key") and cfg.get("secret_key")):
                    skipped[p] = "keine Keys eingetragen"
                    continue
                orders += fetch_kaufland(cfg, days)
            elif p == "unite":
                import config as _c
                from lib import opentrans_in
                folder = getattr(_c, "UNITE_ORDERS_DIR", "") or os.path.join(_c.BASE_DIR, "orders_unite")
                if not os.path.isdir(folder):
                    skipped[p] = f"Ordner {folder} fehlt – Unite-Bestell-Mails (.eml) oder XML dort ablegen"
                    continue
                got, probs = opentrans_in.read_folder(folder)
                if days:
                    lim = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
                    got = [o for o in got if (o["created"] or "9")[:10] >= lim]
                orders += got
                if probs:
                    errors[p] = "; ".join(probs)[:300]
            elif p == "manomano":
                cfg = connections.get("manomano_api", {})
                if not cfg.get("api_key"):
                    skipped[p] = "kein API-Schlüssel eingetragen"
                    continue
                orders += fetch_manomano(cfg, days)
            elif p == "otto":
                cfg = connections.get("otto_api", {})
                if not (cfg.get("client_id") and cfg.get("client_secret")):
                    skipped[p] = "keine Zugangsdaten eingetragen"
                    continue
                orders += fetch_otto(cfg, days)
            elif p == "ebay":
                from lib import ebay_api as eb
                _env, cfg = eb.resolve_config(connections)
                if not (cfg.get("refresh_token") or "").strip():
                    skipped[p] = "nicht angemeldet (Konfiguration → eBay-Anmeldung)"
                    continue
                orders += fetch_ebay(connections, days)
        except Exception as exc:
            errors[p] = str(exc)[:300]
    orders.sort(key=lambda o: o["created"], reverse=True)
    return {"orders": orders, "errors": errors, "skipped": skipped}


def summarize(orders: list) -> dict:
    """{portal: {(label, group): n}}"""
    out: dict = {}
    for o in orders:
        out.setdefault(o["portal"], Counter())[(o["state_label"], o["group"])] += 1
    return out
