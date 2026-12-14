# lib/connection_test.py – FTP/SFTP-Verbindungstest (kein Download)
#
# Prüft für jeden Eintrag in config.CONNECTIONS, ob eine Verbindung
# aufgebaut und angemeldet werden kann. Gibt je eine Status-Zeile zurück.

import logging
import socket
import ftplib
from dataclasses import dataclass
from typing import Callable, Optional

log = logging.getLogger(__name__)


@dataclass
class TestResult:
    name:    str
    ok:      bool
    message: str
    latency_ms: Optional[float] = None


def _test_ftp(name: str, cfg: dict) -> TestResult:
    import time
    host = cfg["host"]
    port = cfg.get("port", 21)
    t0   = time.monotonic()
    try:
        ftp = ftplib.FTP()
        ftp.connect(host, port, timeout=10)
        ftp.login(cfg["user"], cfg["password"])
        welcome = ftp.getwelcome()
        ftp.quit()
        ms = round((time.monotonic() - t0) * 1000)
        return TestResult(name, True, f"OK – {welcome[:60]}", ms)
    except ftplib.error_perm as e:
        return TestResult(name, False, f"Anmeldung fehlgeschlagen: {e}")
    except (socket.timeout, ConnectionRefusedError, OSError) as e:
        return TestResult(name, False, f"Verbindung fehlgeschlagen: {e}")
    except Exception as e:
        return TestResult(name, False, f"Fehler: {e}")


def _test_sftp(name: str, cfg: dict) -> TestResult:
    import time
    try:
        import paramiko
    except ImportError:
        return TestResult(name, False, "paramiko nicht installiert (pip install paramiko)")

    host = cfg["host"]
    port = cfg.get("port", 22)
    t0   = time.monotonic()
    try:
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        ssh.connect(host, port=port,
                    username=cfg["user"], password=cfg["password"],
                    timeout=10, look_for_keys=False, allow_agent=False)
        sftp = ssh.open_sftp()
        # Kleiner Smoke-Test: Wurzelverzeichnis auflisten
        sftp.listdir(".")
        sftp.close()
        ssh.close()
        ms = round((time.monotonic() - t0) * 1000)
        return TestResult(name, True, "OK – Anmeldung + SFTP-Handshake erfolgreich", ms)
    except paramiko.AuthenticationException as e:
        return TestResult(name, False, f"Authentifizierung fehlgeschlagen: {e}")
    except (socket.timeout, OSError) as e:
        return TestResult(name, False, f"Verbindung fehlgeschlagen: {e}")
    except Exception as e:
        return TestResult(name, False, f"Fehler: {e}")


def _test_mysql(name: str, cfg: dict) -> TestResult:
    import time
    try:
        import pymysql
    except ImportError:
        return TestResult(name, False, "PyMySQL nicht installiert (pip install PyMySQL)")

    host = cfg["host"]
    port = cfg.get("port", 3306)
    t0   = time.monotonic()
    try:
        con = pymysql.connect(
            host=host, port=port,
            user=cfg["user"], password=cfg["password"],
            database=cfg.get("database") or None,
            connect_timeout=10, charset="utf8mb4",
        )
        con.close()
        ms = round((time.monotonic() - t0) * 1000)
        return TestResult(name, True, "OK – Anmeldung erfolgreich", ms)
    except pymysql.err.OperationalError as e:
        return TestResult(name, False, f"Verbindung/Anmeldung fehlgeschlagen: {e}")
    except Exception as e:
        return TestResult(name, False, f"Fehler: {e}")


def _test_ebay(name: str, cfg: dict) -> TestResult:
    """eBay API: Refresh-Token → Zugriffstoken → GetUser."""
    import time
    from lib.ebay_api import get_user, EbayError
    c = dict(cfg)
    c["_environment"] = "sandbox" if name == "ebay_sandbox" else "production"
    if not (c.get("client_id") or "").strip():
        return TestResult(name, False, "nicht konfiguriert (client_id leer) – übersprungen")
    if not (c.get("refresh_token") or "").strip():
        return TestResult(name, False, "kein Refresh-Token – Konfiguration → Verbindungen → eBay-Anmeldung")
    t0 = time.monotonic()
    try:
        u = get_user(c)
        ms = round((time.monotonic() - t0) * 1000)
        return TestResult(name, True, f"angemeldet als {u.get('user_id', '?')} ({c['_environment']})", ms)
    except EbayError as e:
        return TestResult(name, False, str(e))
    except Exception as e:
        return TestResult(name, False, f"{type(e).__name__}: {e}")


def _test_mirakl(name: str, cfg: dict) -> TestResult:
    """Mirakl-Seller-API: Erreichbarkeit (/api/version) und API-Key (Kategorien-Abfrage)."""
    import time
    from lib.mirakl_api import MiraklClient, MiraklError
    if not (cfg.get("host") or "").strip() or not (cfg.get("api_key") or "").strip():
        return TestResult(name, False, "nicht konfiguriert (URL/API-Key leer) – übersprungen")
    t0 = time.monotonic()
    try:
        c = MiraklClient(cfg, timeout=30, retries=1)
        st, _h, _b = c.get_raw("/api/version")
        if st >= 400 and st not in (401, 403, 404):
            return TestResult(name, False, f"{c.base}: HTTP {st} bei /api/version")
        st2, _h2, body = c.get_raw("/api/hierarchies")
        ms = round((time.monotonic() - t0) * 1000)
        if st2 in (401, 403):
            return TestResult(name, False, f"{c.base} erreichbar, aber API-Key abgelehnt (HTTP {st2})")
        if st2 >= 400:
            return TestResult(name, False, f"{c.base}: HTTP {st2} bei /api/hierarchies")
        return TestResult(name, True, f"{c.base}: API-Key akzeptiert", ms)
    except MiraklError as e:
        return TestResult(name, False, str(e))
    except Exception as e:
        return TestResult(name, False, f"{type(e).__name__}: {e}")


def _test_kaufland(name: str, cfg: dict) -> TestResult:
    """Kaufland Seller API: Signatur/Key prüfen mit einer kleinen Kategorien-Abfrage (nur lesend)."""
    import time
    from lib.kaufland_api import KauflandClient, KauflandError
    if not (cfg.get("client_key") or "").strip() or not (cfg.get("secret_key") or "").strip():
        return TestResult(name, False, "nicht konfiguriert (Client-/Secret-Key leer) – übersprungen")
    t0 = time.monotonic()
    try:
        c = KauflandClient(cfg, timeout=30, retries=1)
        st, _h, body = c.get_raw("/categories", {"limit": 1})
        ms = round((time.monotonic() - t0) * 1000)
        if st in (401, 403):
            return TestResult(name, False, f"{c.base} erreichbar, aber Zugang abgelehnt (HTTP {st}) – Keys/Signatur prüfen")
        if st >= 400:
            return TestResult(name, False, f"{c.base}: HTTP {st} {body[:120]!r}")
        return TestResult(name, True, f"{c.base}: Zugang akzeptiert", ms)
    except KauflandError as e:
        return TestResult(name, False, str(e))
    except Exception as e:
        return TestResult(name, False, f"{type(e).__name__}: {e}")


def _test_otto(name: str, cfg: dict) -> TestResult:
    """OTTO Market API: Token holen (Client-Credentials) und eine kleine Marken-Abfrage (nur lesend)."""
    import time
    from lib.otto_api import OttoClient, OttoError
    if not (cfg.get("client_id") or "").strip() or not (cfg.get("client_secret") or "").strip():
        return TestResult(name, False, "nicht konfiguriert (Client-ID/-Secret leer) – übersprungen")
    t0 = time.monotonic()
    try:
        c = OttoClient(cfg, timeout=30, retries=1)
        st, _b = c._request("GET", "/v5/products/brands", {"limit": 1})
        ms = round((time.monotonic() - t0) * 1000)
        if st in (401, 403):
            return TestResult(name, False, f"{c.base}: Anmeldung ok, aber Zugriff abgelehnt (HTTP {st}) – Scope 'products' im App-Zugang?")
        if st >= 400:
            return TestResult(name, False, f"{c.base}: HTTP {st}")
        return TestResult(name, True, f"{c.base}: Zugang akzeptiert", ms)
    except OttoError as e:
        return TestResult(name, False, str(e))
    except Exception as e:
        return TestResult(name, False, f"{type(e).__name__}: {e}")


def _test_manomano(name: str, cfg: dict) -> TestResult:
    """ManoMano Partners API: GET /me (Schlüssel gültig? welche Verträge?) – nur lesend."""
    import time
    from lib.manomano_api import ManoClient, ManoError
    if not (cfg.get("api_key") or "").strip():
        return TestResult(name, False, "nicht konfiguriert (API-Schlüssel leer) – übersprungen")
    t0 = time.monotonic()
    try:
        c = ManoClient(cfg, timeout=30, retries=1)
        me = c.me()
        ms = round((time.monotonic() - t0) * 1000)
        cs = me.get("contracts") or []
        txt = ", ".join(f"{x.get('seller_contract_id')} ({x.get('platform')}/{x.get('market')}, {x.get('status')})" for x in cs[:6])
        return TestResult(name, True, f"{c.base}: Schlüssel akzeptiert – Verträge: {txt or 'keine'}", ms)
    except ManoError as e:
        return TestResult(name, False, str(e))
    except Exception as e:
        return TestResult(name, False, f"{type(e).__name__}: {e}")


def test_all(progress_cb: Optional[Callable] = None) -> list[TestResult]:
    """Testet alle Verbindungen aus config.CONNECTIONS sequenziell."""
    from config import CONNECTIONS
    p = progress_cb or (lambda m, **kw: None)
    results = []

    for name, cfg in CONNECTIONS.items():
        p(f"Teste {name} ({cfg['protocol'].upper()} {cfg['host']}) …")
        protocol = cfg.get("protocol", "ftp").lower()
        if protocol == "sftp":
            r = _test_sftp(name, cfg)
        elif protocol == "mysql":
            r = _test_mysql(name, cfg)
        elif protocol == "ebay-api":
            r = _test_ebay(name, cfg)
        elif protocol == "mirakl-api":
            r = _test_mirakl(name, cfg)
        elif protocol == "kaufland-api":
            r = _test_kaufland(name, cfg)
        elif protocol == "otto-api":
            r = _test_otto(name, cfg)
        elif protocol == "manomano-api":
            r = _test_manomano(name, cfg)
        else:
            r = _test_ftp(name, cfg)

        icon = "✅" if r.ok else "❌"
        lat  = f"  [{r.latency_ms} ms]" if r.latency_ms else ""
        p(f"{icon} {name}: {r.message}{lat}")
        log.info(f"Verbindungstest {name}: {'OK' if r.ok else 'FEHLER'} – {r.message}")
        results.append(r)

    ok_count  = sum(1 for r in results if r.ok)
    p(f"\n{'─'*40}")
    p(f"Ergebnis: {ok_count}/{len(results)} Verbindungen erfolgreich.")
    return results
