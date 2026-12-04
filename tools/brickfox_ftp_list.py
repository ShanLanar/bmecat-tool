#!/usr/bin/env python3
# tools/brickfox_ftp_list.py – zeigt, welche Ordner/Dateien auf dem Brickfox-FTP-Zugang liegen (nur lesend)
#
# Zweck: herausfinden, ob Brickfox irgendwo Exporte bereitlegt (Kategorie-/Attribut-Mappings, Kanal-Exporte,
# Rückmeldungen der Marktplätze). Es wird NICHTS hochgeladen, geändert oder gelöscht.
# Aufruf im Stammverzeichnis:   py tools\brickfox_ftp_list.py
# Ergebnis: Konsole + logs\brickfox_ftp_<Zeit>.txt

import ftplib
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

MAX_DEPTH = 4
MAX_PER_DIR = 60


def walk(ftp, path, depth, out):
    try:
        entries = list(ftp.mlsd(path, facts=["type", "size", "modify"]))
    except Exception:
        entries = []
        try:
            for n in ftp.nlst(path):
                entries.append((os.path.basename(n.rstrip("/")), {"type": "?"}))
        except Exception as exc:
            out.append("  " * depth + f"[{path}: nicht lesbar – {exc}]")
            return
    entries = [(n, f) for n, f in entries if n not in (".", "..")]
    entries.sort(key=lambda e: (e[1].get("type") != "dir", e[0].lower()))
    shown = 0
    for name, facts in entries:
        t = facts.get("type", "?")
        full = path.rstrip("/") + "/" + name
        if t == "dir":
            out.append("  " * depth + f"📁 {name}/")
            if depth < MAX_DEPTH:
                walk(ftp, full, depth + 1, out)
        else:
            shown += 1
            if shown <= MAX_PER_DIR:
                size = facts.get("size", "")
                mod = facts.get("modify", "")
                mod = f"{mod[:4]}-{mod[4:6]}-{mod[6:8]} {mod[8:10]}:{mod[10:12]}" if len(mod) >= 12 else ""
                out.append("  " * depth + f"   {name}   {size} B   {mod}")
    if shown > MAX_PER_DIR:
        out.append("  " * depth + f"   … und {shown - MAX_PER_DIR} weitere Dateien")


def main():
    import config as _cfg
    try:
        from lib.config_editor import apply_overrides
        apply_overrides()
    except Exception:
        pass
    from lib.ftp_client import make_client
    seen = set()
    out = []
    for name in ("brickfox_bmecat", "brickfox_csv_erp", "brickfox_csv_exchange"):
        cfg = _cfg.CONNECTIONS.get(name)
        if not cfg:
            continue
        key = (cfg["host"], cfg["user"])
        if key in seen:
            out.append(f"\n== {name}: gleicher Zugang wie oben ==")
            continue
        seen.add(key)
        out.append(f"\n== {name}  ({cfg['host']}, Benutzer {cfg['user']}) ==")
        cl = make_client(cfg)
        try:
            cl.connect(retries=1)
            ftp = getattr(cl, "_ftp", None)
            if ftp is None:
                out.append("(nur FTP wird unterstützt)")
                continue
            out.append(f"Startordner: {ftp.pwd()}")
            walk(ftp, "/", 0, out)
        except Exception as exc:
            out.append(f"FEHLER: {exc}")
        finally:
            try:
                cl.disconnect()
            except Exception:
                pass
    text = "\n".join(out)
    print(text)
    path = os.path.join(_cfg.DIRS.get("logs", ROOT), f"brickfox_ftp_{datetime.now():%Y%m%d_%H%M%S}.txt")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    print(f"\nGespeichert: {path}")


if __name__ == "__main__":
    main()
