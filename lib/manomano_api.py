# lib/manomano_api.py – schlanker Client für die ManoMano Partners API (REST, nur urllib)
#
# Zugang: ManoMano-Toolbox → Einstellungen → API-Schlüssel (nur bei der Erstellung sichtbar). Anmeldung je Anfrage über
# den Header  x-api-key  (+ x-thirdparty-name). Produktion: https://partnersapi.manomano.com
# Sandbox: https://partnersapi.sandbox.manomano.com.  Je Vertrag gibt es eine seller_contract_id (GET /me listet sie).
# Quelle: offizielle Postman-Doku manomano.dev. Nur lesend: alles außer GET ist ohne allow_write gesperrt.

import json
import time
import urllib.error
import urllib.parse
import urllib.request

THIRDPARTY = "BMEcatTool_1.0"


class ManoError(Exception):
    def __init__(self, message: str, status: int = 0, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body


class ManoClient:
    def __init__(self, cfg: dict, timeout: int = 60, retries: int = 2):
        host = (cfg.get("host") or "partnersapi.manomano.com").strip().rstrip("/")
        self.base = host if host.lower().startswith("http") else "https://" + host
        self.api_key = (cfg.get("api_key") or "").strip()
        if not self.api_key:
            raise ManoError("API-Schlüssel fehlt (Konfiguration → Verbindungen → MANOMANO_API).")
        self.contract = str(cfg.get("seller_contract_id") or "").strip()
        self.allow_write = str(cfg.get("allow_write", "")).strip().lower() in ("1", "true", "ja", "yes")
        self.timeout, self.retries = timeout, retries

    def _request(self, method: str, path: str, params: dict = None, body: str = ""):
        if method != "GET" and not self.allow_write:
            raise ManoError("Schreibzugriff auf ManoMano ist gesperrt (allow_write aus). Es wurde nichts übertragen.")
        url = self.base + (path if path.startswith("/") else "/" + path)
        q = {k: v for k, v in (params or {}).items() if v not in (None, "")}
        if q:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(q, doseq=True)
        last = None
        for attempt in range(self.retries + 1):
            hdrs = {"x-api-key": self.api_key, "x-thirdparty-name": THIRDPARTY, "Accept": "application/json"}
            if body:
                hdrs["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=body.encode() if body else None, method=method, headers=hdrs)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                data = e.read() or b""
                if e.code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    time.sleep(2 * (attempt + 1))
                    continue
                return e.code, data
            except urllib.error.URLError as e:
                last = ManoError(f"Verbindung zu {self.base} fehlgeschlagen: {e.reason}")
                if attempt < self.retries:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise last
        raise last or ManoError("unbekannter Fehler")

    def get_json(self, path: str, params: dict = None):
        status, body = self._request("GET", path, params)
        text = body.decode("utf-8", "replace")
        if status in (401, 403):
            raise ManoError(f"{path}: Zugriff verweigert (HTTP {status}) – API-Schlüssel oder Vertrag prüfen.", status, text[:500])
        if status >= 400:
            raise ManoError(f"{path}: HTTP {status} {text[:300]}", status, text[:500])
        try:
            return json.loads(text) if text.strip() else {}
        except ValueError:
            raise ManoError(f"{path}: Antwort ist kein JSON ({text[:120]!r})", status, text[:500])

    def me(self) -> dict:
        """GET /me → {seller_account_id, api_key_email, contracts[{seller_contract_id, platform, market, status, is_mmf}]}"""
        d = self.get_json("/me")
        return d.get("content", d) if isinstance(d, dict) else {}

    def contract_ids(self, only_active: bool = True) -> list:
        """Eingetragener Vertrag, sonst alle (aktiven) Verträge des Schlüssels."""
        if self.contract:
            return [c.strip() for c in self.contract.replace(";", ",").split(",") if c.strip()]
        cs = self.me().get("contracts") or []
        return [str(c["seller_contract_id"]) for c in cs
                if c.get("seller_contract_id") and (not only_active or str(c.get("status", "")).lower() == "active")]

    def pages(self, path: str, params: dict = None, limit: int = 100, max_items: int = 200000) -> list:
        """Seitenweise (page ab 1) – Antwort {content: [...], pagination: {pages}}."""
        out, page = [], 1
        while len(out) < max_items:
            p = dict(params or {})
            p.update({"page": page, "limit": limit})
            try:
                d = self.get_json(path, p)
            except ManoError as e:
                if e.status == 400 and limit > 30:                       # Seitengröße zu groß → 30
                    limit = 30
                    continue
                raise
            rows = d.get("content") if isinstance(d, dict) else d
            rows = [x for x in (rows or []) if isinstance(x, dict)]
            out.extend(rows)
            pg = (d.get("pagination") or {}) if isinstance(d, dict) else {}
            if not rows or page >= int(pg.get("pages") or 0) and len(rows) < limit:
                break
            if int(pg.get("pages") or 0) and page >= int(pg["pages"]):
                break
            page += 1
        return out
