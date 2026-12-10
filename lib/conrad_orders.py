# lib/conrad_orders.py – Conrad-Aufträge lesen (nur lesend, Mirakl OR11 GET /api/orders)
#
# Liefert die letzten Aufträge mit Status und eine Zusammenfassung je Status für die Laufleiste im Reiter
# Portale → Conrad. Es wird nichts angenommen, versendet oder geändert – nur gelesen.

from collections import Counter
from datetime import datetime, timedelta, timezone

from lib.mirakl_api import MiraklClient, MiraklError, find_list

# Mirakl-Auftragsstatus → (Beschriftung, Gruppe)  Gruppe: todo = braucht Aktion, run = läuft, ok = erledigt, bad = Problem
STATES = {
    "STAGING":                 ("In Vorbereitung", "run"),
    "WAITING_ACCEPTANCE":      ("Wartet auf Annahme", "todo"),
    "WAITING_DEBIT":           ("Wartet auf Zahlung", "run"),
    "WAITING_DEBIT_PAYMENT":   ("Zahlung läuft", "run"),
    "SHIPPING":                ("Versandbereit", "todo"),
    "SHIPPED":                 ("Versendet", "run"),
    "TO_COLLECT":              ("Abholbereit", "run"),
    "RECEIVED":                ("Erhalten", "ok"),
    "CLOSED":                  ("Abgeschlossen", "ok"),
    "REFUSED":                 ("Abgelehnt", "bad"),
    "CANCELED":                ("Storniert", "bad"),
    "CANCELLED":               ("Storniert", "bad"),
    "INCIDENT_OPEN":           ("Reklamation offen", "bad"),
}
_ORDER = list(STATES)


def state_label(code: str) -> str:
    return STATES.get((code or "").upper(), (code or "?", "run"))[0]


def state_group(code: str) -> str:
    return STATES.get((code or "").upper(), ("", "run"))[1]


def _local(iso: str) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone().strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return iso[:16].replace("T", " ")


def parse_order(o: dict) -> dict:
    lines = o.get("order_lines") or []
    qty = 0
    for ln in lines:
        try:
            qty += int(ln.get("quantity") or 0)
        except (TypeError, ValueError):
            pass
    price = o.get("total_price")
    try:
        price = f"{float(price):.2f} {o.get('currency_iso_code') or o.get('currency') or ''}".strip()
    except (TypeError, ValueError):
        price = str(price or "")
    return {"id": str(o.get("order_id") or o.get("commercial_id") or ""),
            "state": (o.get("order_state") or "").upper(),
            "created": o.get("created_date") or "", "updated": o.get("last_updated_date") or "",
            "lines": len(lines), "qty": qty, "total": price,
            "deadline": o.get("shipping_deadline") or ""}


def fetch_orders(cfg: dict, days=None, page: int = 100, max_orders: int = 20000) -> dict:
    """{orders: [...neueste zuerst], total, by_state: Counter, days}. Wirft MiraklError mit verständlicher Meldung."""
    c = MiraklClient(cfg, timeout=60, retries=1)
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ") if days else None
    orders, offset, total = [], 0, None
    while len(orders) < max_orders:
        try:
            q = {"max": page, "offset": offset}
            if since:
                q["start_date"] = since
            data = c.get_json("/api/orders", q)
        except MiraklError as e:
            if e.status in (401, 403):
                raise MiraklError("Conrad verweigert den Zugriff auf Aufträge (HTTP %s) – "
                                  "der API-Key hat dafür kein Leserecht." % e.status, e.status, e.body)
            raise
        got = find_list(data, "orders")
        total = data.get("total_count", total) if isinstance(data, dict) else total
        orders.extend(parse_order(o) for o in got if isinstance(o, dict))
        offset += page
        if not got or len(got) < page or (total is not None and offset >= total):
            break
    orders.sort(key=lambda o: o["created"], reverse=True)
    return {"orders": orders, "total": total if total is not None else len(orders),
            "by_state": Counter(o["state"] for o in orders), "days": days}


def summary_parts(by_state: Counter) -> list:
    """[(Text, Gruppe)] in Arbeitsreihenfolge, z. B. [('Wartet auf Annahme 2', 'todo'), …]"""
    known = [s for s in _ORDER if by_state.get(s)]
    other = [s for s in by_state if s not in STATES and by_state[s]]
    return [(f"{state_label(s)} {by_state[s]}", state_group(s)) for s in known + other]
