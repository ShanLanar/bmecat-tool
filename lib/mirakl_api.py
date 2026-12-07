# lib/mirakl_api.py – schlanker Client für die Mirakl-Seller-REST-API (nur urllib)
#
# Conrad betreibt seinen Marktplatz auf Mirakl. Zugang: Basis-URL der Mirakl-Instanz
# (z.B. https://<instanz>.mirakl.net) und der API-Key des Sellers (Mirakl-Backoffice →
# Profil → API-Schlüssel). Der Key wird als Header "Authorization: <key>" gesendet
# (Name/Präfix über CONNECTIONS["conrad_mirakl"]: auth_header / auth_prefix änderbar).
#
# Konfiguration: config.CONNECTIONS["conrad_mirakl"] = {host, api_key, shop_id, ...}

import json
import time
import urllib.error
import urllib.parse
import urllib.request


class MiraklError(Exception):
    def __init__(self, message: str, status: int = 0, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body


class MiraklClient:
    def __init__(self, cfg: dict, timeout: int = 60, retries: int = 3):
        host = (cfg.get("host") or cfg.get("base_url") or "").strip().rstrip("/")
        if not host:
            raise MiraklError("Mirakl-URL fehlt (Konfiguration → Verbindungen → CONRAD_MIRAKL).")
        if not host.lower().startswith(("http://", "https://")):
            host = "https://" + host
        for suf in ("/api", "/api/"):          # Basis-URL ohne /api (die Pfade enthalten es schon)
            if host.lower().endswith(suf.rstrip("/")):
                host = host[:-4]
        self.base = host.rstrip("/")
        self.key = (cfg.get("api_key") or "").strip()
        if not self.key:
            raise MiraklError("API-Key fehlt (Konfiguration → Verbindungen → CONRAD_MIRAKL).")
        self.header = (cfg.get("auth_header") or "Authorization").strip()
        self.prefix = (cfg.get("auth_prefix") or "").strip()
        self.shop_id = (str(cfg.get("shop_id") or "")).strip()
        self.allow_write = str(cfg.get("allow_write", "")).strip().lower() in ("1", "true", "ja", "yes")
        self.timeout = timeout
        self.retries = retries

    def _request(self, method: str, path: str, params: dict = None, data: bytes = None,
                 headers: dict = None) -> tuple:
        url = self.base + (path if path.startswith("/") else "/" + path)
        if params:
            q = {k: v for k, v in params.items() if v not in (None, "")}
            if q:
                # "|" und "," bleiben unkodiert: Mirakl schreibt product_references=EAN|123,EAN|456 – mit %7C/%2C liefern manche
                # Gateways HTTP 200 mit leerer Liste (Filter wird nicht erkannt)
                url += ("&" if "?" in url else "?") + urllib.parse.urlencode(q, safe="|,")
        hdrs = {self.header: (self.prefix + " " + self.key).strip(), "Accept": "application/json"}
        hdrs.update(headers or {})
        last = None
        for attempt in range(self.retries + 1):
            req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    body = r.read()
                    return r.status, dict(r.headers), body
            except urllib.error.HTTPError as e:
                body = e.read() or b""
                if e.code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    wait = e.headers.get("Retry-After")
                    time.sleep(min(float(wait), 30) if wait and wait.replace(".", "").isdigit() else 2 * (attempt + 1))
                    last = MiraklError(f"HTTP {e.code}", e.code, body.decode("utf-8", "replace")[:500])
                    continue
                return e.code, dict(e.headers), body
            except urllib.error.URLError as e:
                last = MiraklError(f"Verbindung zu {self.base} fehlgeschlagen: {e.reason}")
                if attempt < self.retries:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise last
        raise last or MiraklError("unbekannter Fehler")

    def get_raw(self, path: str, params: dict = None) -> tuple:
        """(status, headers, body_bytes) – ohne Fehlerauswertung (für den Sondierungslauf)."""
        return self._request("GET", path, params)

    def get_json(self, path: str, params: dict = None):
        status, _h, body = self._request("GET", path, params)
        text = body.decode("utf-8", "replace")
        if status in (401, 403):
            raise MiraklError(f"{path}: Zugriff verweigert (HTTP {status}) – API-Key oder Berechtigung prüfen.",
                              status, text[:500])
        if status >= 400:
            raise MiraklError(f"{path}: HTTP {status} {text[:300]}", status, text[:500])
        if not text.strip():
            return {}
        try:
            return json.loads(text)
        except ValueError:
            raise MiraklError(f"{path}: Antwort ist kein JSON ({text[:120]!r})", status, text[:500])

    def post_file(self, path: str, field: str, filename: str, content: bytes, params: dict = None,
                  extra_fields: dict = None) -> dict:
        """multipart/form-data Upload (Produkt-/Angebotsimport). Nur mit allow_write=true in der Verbindung."""
        if not self.allow_write:
            raise MiraklError("Schreibzugriff auf Conrad ist gesperrt (Verbindung conrad_mirakl: allow_write ist aus). "
                              "Es wurde nichts übertragen.")
        boundary = "----bmecat" + str(int(time.time() * 1000))
        parts = []
        for k, v in (extra_fields or {}).items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
                      f'Content-Type: application/octet-stream\r\n\r\n').encode() + content + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        status, _h, body = self._request("POST", path, params, b"".join(parts),
                                         {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        text = body.decode("utf-8", "replace")
        if status >= 400:
            raise MiraklError(f"{path}: HTTP {status} {text[:400]}", status, text[:800])
        try:
            return json.loads(text) if text.strip() else {}
        except ValueError:
            return {"raw": text}


def find_list(data, *keys) -> list:
    """Liste aus einer Antwort holen: dict mit einem der Schlüssel, sonst die erste Liste, sonst data selbst."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in keys:
            if isinstance(data.get(k), list):
                return data[k]
        for v in data.values():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                return v
    return []
