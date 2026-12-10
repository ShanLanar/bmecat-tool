# lib/otto_api.py – schlanker Client für die OTTO Market API (REST, nur urllib)
#
# Zugang: OTTO Partner Connect (OPC) → API-Zugriff → "Neue App erstellen" → Client-ID + Client-Secret.
# Anmeldung: OAuth2 Client-Credentials  POST https://api.otto.market/v1/token  (Token ~30 min, kein Refresh-Token)
# Scopes: orders, products (u. a.).  Sandbox: sandbox.api.otto.market (eigene Zugangsdaten).
# Nur lesend: alles außer dem Token-Abruf ist ohne allow_write gesperrt.  Aufbau nach der veröffentlichten Doku
# (Orders v4, Products v5) – noch nicht gegen einen echten Zugang geprüft ("Verbindung testen" / Sondierung).

import json
import time
import urllib.error
import urllib.parse
import urllib.request


class OttoError(Exception):
    def __init__(self, message: str, status: int = 0, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body


class OttoClient:
    def __init__(self, cfg: dict, timeout: int = 60, retries: int = 2):
        host = (cfg.get("host") or "api.otto.market").strip().rstrip("/")
        self.base = host if host.lower().startswith("http") else "https://" + host
        self.client_id = (cfg.get("client_id") or "").strip()
        self.client_secret = (cfg.get("client_secret") or "").strip()
        if not self.client_id or not self.client_secret:
            raise OttoError("Client-ID/Client-Secret fehlen (Konfiguration → Verbindungen → OTTO_API).")
        self.scope = (cfg.get("scope") or "orders products").strip()
        self.allow_write = str(cfg.get("allow_write", "")).strip().lower() in ("1", "true", "ja", "yes")
        self.timeout, self.retries = timeout, retries
        self._token, self._exp = "", 0.0

    def _fetch_token(self):
        data = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": self.client_id,
                                       "client_secret": self.client_secret, "scope": self.scope}).encode()
        req = urllib.request.Request(self.base + "/v1/token", data=data, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                j = json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            txt = (e.read() or b"").decode("utf-8", "replace")[:300]
            raise OttoError(f"OTTO-Anmeldung abgelehnt (HTTP {e.code}) – Client-ID/-Secret und Scopes prüfen. {txt}", e.code, txt)
        except urllib.error.URLError as e:
            raise OttoError(f"Verbindung zu {self.base} fehlgeschlagen: {e.reason}")
        self._token = j.get("access_token") or ""
        if not self._token:
            raise OttoError("OTTO-Anmeldung: Antwort ohne access_token.")
        self._exp = time.time() + max(60, int(j.get("expires_in") or 1800) - 120)

    def _request(self, method: str, path: str, params: dict = None, body: str = ""):
        if method != "GET" and not self.allow_write:
            raise OttoError("Schreibzugriff auf OTTO ist gesperrt (allow_write aus). Es wurde nichts übertragen.")
        if not self._token or time.time() >= self._exp:
            self._fetch_token()
        url = self.base + (path if path.startswith("/") else "/" + path)
        q = {k: v for k, v in (params or {}).items() if v not in (None, "")}
        if q:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(q, doseq=True)
        last = None
        for attempt in range(self.retries + 1):
            hdrs = {"Authorization": "Bearer " + self._token, "Accept": "application/json"}
            if body:
                hdrs["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=body.encode() if body else None, method=method, headers=hdrs)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                data = e.read() or b""
                if e.code == 401 and attempt < self.retries:
                    self._fetch_token()
                    continue
                if e.code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    time.sleep(2 * (attempt + 1))
                    continue
                return e.code, data
            except urllib.error.URLError as e:
                last = OttoError(f"Verbindung zu {self.base} fehlgeschlagen: {e.reason}")
                if attempt < self.retries:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise last
        raise last or OttoError("unbekannter Fehler")

    def get_json(self, path: str, params: dict = None):
        status, body = self._request("GET", path, params)
        text = body.decode("utf-8", "replace")
        if status in (401, 403):
            raise OttoError(f"{path}: Zugriff verweigert (HTTP {status}) – fehlt dem App-Zugang der Scope dafür?", status, text[:500])
        if status >= 400:
            raise OttoError(f"{path}: HTTP {status} {text[:300]}", status, text[:500])
        try:
            return json.loads(text) if text.strip() else {}
        except ValueError:
            raise OttoError(f"{path}: Antwort ist kein JSON ({text[:120]!r})", status, text[:500])

    def pages(self, path: str, params: dict = None, key: str = "resources", max_items: int = 200000) -> list:
        """Folgt dem 'next'-Link der Antwort; liefert alle Einträge aus <key>."""
        out, nxt = [], None
        while len(out) < max_items:
            data = self.get_json(nxt, None) if nxt else self.get_json(path, params)
            if isinstance(data, list):
                out.extend(data)
                break
            out.extend(x for x in (data.get(key) or []) if isinstance(x, dict))
            nxt = next((l.get("href") for l in (data.get("links") or [])
                        if isinstance(l, dict) and l.get("rel") == "next" and l.get("href")), None)
            if not nxt:
                break
        return out

    # ── Stammdaten (nur lesend) ──────────────────────────────────────────────
    def brands(self, max_items: int = 100000) -> list:
        """GET /v5/products/brands → [{id, name, usable, …}]  (seitenweise)."""
        return self._paged_page("/v5/products/brands", "brands", max_items)

    def category_groups(self, max_items: int = 100000) -> list:
        """GET /v5/products/categories → Kategoriegruppen [{categoryGroup, categories[], attributes[], variationThemes[], title}]."""
        return self._paged_page("/v5/products/categories", "categoryGroups", max_items)

    def _paged_page(self, path: str, key: str, max_items: int, limit: int = 100) -> list:
        """Seitenweise (page ab 0). Bei 502/503/504 (Antwort zu groß/zu langsam) wird die Seitengröße halbiert."""
        out, page = [], 0
        while len(out) < max_items:
            try:
                data = self.get_json(path, {"page": page, "limit": limit})
            except OttoError as e:
                if e.status in (500, 502, 503, 504) and limit > 5:
                    limit = max(5, limit // 2)
                    page = len(out) // limit if out and len(out) % limit == 0 else (0 if not out else page)
                    if out and len(out) % limit:
                        raise OttoError(f"{path}: Server meldet {e.status} mitten im Abruf – bitte erneut versuchen.", e.status)
                    continue
                raise
            got = [x for x in (data.get(key) or []) if isinstance(x, dict)] if isinstance(data, dict) else []
            out.extend(got)
            has_next = isinstance(data, dict) and any(isinstance(l, dict) and l.get("rel") == "next" for l in (data.get("links") or []))
            if not got or not has_next:
                break
            page += 1
        return out
