#!/usr/bin/env python3
# tools/conrad_suggest.py – Conrad-Kategorievorschlag zu einem Artikel (Kommandozeile)
#   py tools\conrad_suggest.py "Briefumschlag DIN lang 100 Stück" --ean 4014995847072 --kategorie "Versandmittel / Briefumschläge"
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("titel", nargs="?", default="")
    ap.add_argument("--ean", default="")
    ap.add_argument("--marke", default="")
    ap.add_argument("--keywords", default="", help="Komma-getrennt")
    ap.add_argument("--kategorie", default="", help="eigene Kategorie, z. B. 'Büro / Versandmittel / Briefumschläge'")
    a = ap.parse_args()
    import config as _cfg
    try:
        from lib.config_editor import apply_overrides
        apply_overrides()
    except Exception:
        pass
    from lib.conrad_suggest import suggest
    for i, r in enumerate(suggest(_cfg.BASE_DIR, _cfg.CONNECTIONS.get("conrad_mirakl", {}), a.titel, a.marke, a.keywords,
                                  a.kategorie, a.ean), 1):
        print(f"{i}. [{r['source']}] {r['score']:.2f}  {r['group']}  {('(' + r['code'] + ')') if r['code'] else ''}"
              f"{'  – ' + r['note'] if r['note'] else ''}")


if __name__ == "__main__":
    main()
