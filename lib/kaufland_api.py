# lib/kaufland_api.py – schlanker, signierter Client für die Kaufland Seller API (REST, nur urllib)
#
# Zugang: Kaufland-Seller-Portal → Shop-Einstellungen → API: Client-Key + Secret-Key.
# Anmeldung bei jeder Anfrage über Header (Signatur, kein Passwort im Klartext):
#   Shop-Client-Key   der Client-Key
#   Shop-Timestamp    Unix-Zeit in Sekunden
#   Shop-Signature    HMAC-SHA256 (Secret-Key) über  METHODE \n URI \n BODY \n ZEITSTEMPEL   (hex)
# Basis-URL: https://sellerapi.kaufland.com/v2   (aus Doku-Angaben Dritter; per Sondierungslauf prüfbar)
# Antworten: {"data": [...], "pagination": {...}}.  Nur lesend (allow_write muss ausdrücklich an sein).

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request


class KauflandError(Exception):
    def __init__(self, message: str, status: int = 0, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body


class KauflandClient:
    def __init__(self, cfg: dict, timeout: int = 60, retries: int = 2):
        base = (cfg.get("base_url") or "").strip().rstrip("/")
        if not base:
            host = (cfg.get("host") or "sellerapi.kaufland.com").strip().rstrip("/")
            base = host if host.lower().startswith("http") else "https://" + host
            if not base.rstrip("/").endswith("/v2"):
                base += "/v2"
        self.base = base
        self.client_key = (cfg.get("client_key") or "").strip()
        self.secret_key = (cfg.get("secret_key") or "").strip()
        if not self.client_key or not self.secret_key:
            raise KauflandError("Client-Key/Secret-Key fehlen (Konfiguration → Verbindungen → KAUFLAND_API).")
        self.storefront = (cfg.get("storefront") or "de").strip()
        self.allow_write = str(cfg.get("allow_write", "")).strip().lower() in ("1", "true", "ja", "yes")
        self.timeout, self.retries = timeout, retries

    def _sign(self, method: str, uri: str, body: str, ts: int) -> str:
        msg = "\n".join((method, uri, body, str(ts)))
        return hmac.new(self.secret_key.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).hexdigest()

    # Abfragen per POST, die nichts verändern (Kategorie-Vorschlag): ohne allow_write erlaubt
    READ_ONLY_POST = ("/categories/decide",)

    def _request(self, method: str, path: str, params: dict = None, body: str = ""):
        if method != "GET" and not self.allow_write and not (
                method == "POST" and path.rstrip("/") in self.READ_ONLY_POST):
            raise KauflandError("Schreibzugriff auf Kaufland ist gesperrt (allow_write aus). Es wurde nichts übertragen.")
        q = {k: v for k, v in (params or {}).items() if v not in (None, "")}
        q.setdefault("storefront", self.storefront)
        uri = self.base + (path if path.startswith("/") else "/" + path)
        uri += ("&" if "?" in uri else "?") + urllib.parse.urlencode(q, doseq=True)   # Listen → wiederholte Parameter (embedded=…&embedded=…)
        last = None
        for attempt in range(self.retries + 1):
            ts = int(time.time())
            hdrs = {"Shop-Client-Key": self.client_key, "Shop-Timestamp": str(ts),
                    "Shop-Signature": self._sign(method, uri, body, ts), "Accept": "application/json",
                    "User-Agent": "Inhouse_development"}      # laut Kaufland-Doku für eigene Anbindungen
            if body:
                hdrs["Content-Type"] = "application/json"
            req = urllib.request.Request(uri, data=body.encode("utf-8") if body else None, method=method, headers=hdrs)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return r.status, dict(r.headers), r.read()
            except urllib.error.HTTPError as e:
                data = e.read() or b""
                if e.code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    time.sleep(2 * (attempt + 1))
                    last = KauflandError(f"HTTP {e.code}", e.code, data.decode("utf-8", "replace")[:500])
                    continue
                return e.code, dict(e.headers), data
            except urllib.error.URLError as e:
                last = KauflandError(f"Verbindung zu {self.base} fehlgeschlagen: {e.reason}")
                if attempt < self.retries:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise last
        raise last or KauflandError("unbekannter Fehler")

    def get_raw(self, path: str, params: dict = None):
        return self._request("GET", path, params)

    def get_json(self, path: str, params: dict = None):
        status, _h, body = self._request("GET", path, params)
        text = body.decode("utf-8", "replace")
        if status in (401, 403):
            raise KauflandError(f"{path}: Zugriff verweigert (HTTP {status}) – Client-/Secret-Key oder Berechtigung prüfen.",
                                status, text[:500])
        if status >= 400:
            raise KauflandError(f"{path}: HTTP {status} {text[:300]}", status, text[:500])
        try:
            return json.loads(text) if text.strip() else {}
        except ValueError:
            raise KauflandError(f"{path}: Antwort ist kein JSON ({text[:120]!r})", status, text[:500])

    def decide_category(self, title: str, description: str = "", manufacturer: str = "", price_cents: int = 0) -> list:
        """Kaufland schlägt Kategorien vor (POST /categories/decide/, ändert nichts): [{id_category, name, …}] wahrscheinlichste zuerst."""
        item = {"title": title, "description": description or title}
        if manufacturer:
            item["manufacturer"] = manufacturer
        body = json.dumps({"item": item, "price": int(price_cents)}, ensure_ascii=False, separators=(",", ":"))
        status, _h, data = self._request("POST", "/categories/decide/", None, body)
        text = data.decode("utf-8", "replace")
        if status >= 400:
            raise KauflandError(f"/categories/decide: HTTP {status} {text[:200]}", status, text[:500])
        res = json.loads(text) if text.strip() else []
        return res.get("data", res) if isinstance(res, dict) else res

    def pages(self, path: str, params: dict = None, limit: int = 100, max_items: int = 100000):
        """Alle Einträge einer paginierten Liste ({"data": [...]}) per offset/limit."""
        out, offset = [], 0
        while len(out) < max_items:
            data = self.get_json(path, {**(params or {}), "limit": limit, "offset": offset})
            rows = data.get("data") if isinstance(data, dict) else data
            if not isinstance(rows, list) or not rows:
                break
            out.extend(rows)
            offset += limit
            total = (data.get("pagination") or {}).get("total") if isinstance(data, dict) else None
            if len(rows) < limit or (total is not None and offset >= total):
                break
        return out
