# lib/portale_tab.py – Reiter "Portale": Conrad, Kaufland, Netto (+ eBay alt)
#
# Je Portal drei pflegbare "alt → neu"-Listen (lib/portal_maps.py):
#   Kategorien   unsere Kategorie → Kategorie/Produktgruppe im Portal
#   Merkmale     unser Merkmal    → Merkmal im Portal
#   Merkmalwerte (Merkmal | *) ; alter Wert → neuer Wert
# Als Textliste im Format  alt;neu  (Semikolon, # = Kommentar). Gespeichert wird erst nach Prüfung.
# Conrad hat zusätzlich Aktionen: Verbindung testen, Spezifikation von Conrad laden, Automatik-Vorschläge.

import json
import os
import subprocess
import threading
import tkinter as tk
from tkinter import ttk, messagebox

from lib import portal_maps as pm

_FONT      = ("Segoe UI", 10)
_FONT_MONO = ("Consolas", 10)
_FONT_SM   = ("Segoe UI", 8)
_FONT_HEAD = ("Segoe UI Semibold", 10)


def _btn(parent, c, text, cmd, accent=False):
    return tk.Button(parent, text=text, command=cmd, font=_FONT_SM if not accent else _FONT,
                     bg=c["ACCENT"] if accent else c["BG3"], fg="#fff" if accent else c["FG"],
                     activebackground=c["BG"], activeforeground=c["FG"], relief="flat", bd=0,
                     cursor="hand2", padx=10 if accent else 8, pady=4 if accent else 3)


class MapEditor:
    """Text-Editor für eine alt;neu-Liste mit Prüfung beim Speichern."""

    def __init__(self, parent: tk.Frame, colors: dict, portal: str, kind: str, extra_buttons=None):
        self._c, self._portal, self._kind = colors, portal, kind
        self._dirty = False
        c = colors
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(2, weight=1)

        head = tk.Frame(parent, bg=c["BG2"], padx=10, pady=6)
        head.grid(row=0, column=0, columnspan=2, sticky="ew")
        cols = " ; ".join(pm.KINDS[kind][2])
        tk.Label(head, text=pm.KINDS[kind][3], bg=c["BG2"], fg=c["FG_DIM"], font=_FONT_SM, anchor="w",
                 justify="left", wraplength=900).pack(fill="x")
        tk.Label(head, text=f"Format je Zeile:  {cols}      (Trenner ;  –  Zeilen mit # sind Kommentare)",
                 bg=c["BG2"], fg=c["FG"], font=_FONT_SM, anchor="w").pack(fill="x", pady=(2, 0))

        bar = tk.Frame(parent, bg=c["BG"], padx=10, pady=4)
        bar.grid(row=1, column=0, columnspan=2, sticky="ew")
        self._save_btn = _btn(bar, c, "Speichern (Strg+S)", self.save, accent=True)
        self._save_btn.pack(side="left", padx=(0, 6))
        _btn(bar, c, "Neu laden", self.reload).pack(side="left", padx=(0, 6))
        for label, cmd in (extra_buttons or []):
            _btn(bar, c, label, lambda f=cmd: f(self)).pack(side="left", padx=(0, 6))
        self._status = tk.Label(bar, text="", bg=c["BG"], fg=c["FG_DIM"], font=_FONT_SM, anchor="w")
        self._status.pack(side="left", padx=10)

        self._text = tk.Text(parent, wrap="none", undo=True, font=_FONT_MONO, bg=c["BG3"],
                             fg=c.get("FG_INPUT", c["FG"]), insertbackground=c.get("FG_INPUT", c["FG"]),
                             relief="flat", bd=4)
        vsb = ttk.Scrollbar(parent, orient="vertical", command=self._text.yview)
        hsb = ttk.Scrollbar(parent, orient="horizontal", command=self._text.xview)
        self._text.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self._text.grid(row=2, column=0, sticky="nsew", padx=(8, 0), pady=(0, 0))
        vsb.grid(row=2, column=1, sticky="ns")
        hsb.grid(row=3, column=0, sticky="ew", padx=(8, 0))
        self._text.tag_configure("bad", background="#7a2d2d", foreground="#ffffff")
        self._text.tag_configure("comment", foreground=c["FG_DIM"])
        self._text.bind("<<Modified>>", self._on_modified)
        self._text.bind("<Control-s>", lambda e: (self.save(), "break")[1])
        self.reload()

    # ── Laden / Speichern ────────────────────────────────────────────────────
    def _base(self) -> str:
        import config as _cfg
        return _cfg.BASE_DIR

    def reload(self):
        if self._dirty and not messagebox.askyesno(
                "Ungespeicherte Änderungen", "Änderungen verwerfen und neu laden?"):
            return
        text = pm.load_text(self._base(), self._portal, self._kind)
        self._set_text(text)
        self._dirty = False
        rows, _p = pm.parse_text(text, pm.KINDS[self._kind][1])
        self._status.config(text=f"{len(rows)} Einträge  –  {os.path.basename(pm.file_for(self._base(), self._portal, self._kind))}",
                            fg=self._c["FG_DIM"])

    def _set_text(self, text: str):
        self._text.delete("1.0", "end")
        self._text.insert("1.0", text)
        self._text.edit_reset()
        self._text.edit_modified(False)
        self._mark_comments()

    def _mark_comments(self):
        self._text.tag_remove("comment", "1.0", "end")
        n = int(self._text.index("end-1c").split(".")[0])
        for i in range(1, n + 1):
            if self._text.get(f"{i}.0", f"{i}.1") == "#":
                self._text.tag_add("comment", f"{i}.0", f"{i}.end")

    def _on_modified(self, _e=None):
        if self._text.edit_modified():
            self._dirty = True
            self._status.config(text="ungespeichert …", fg=self._c.get("YELLOW", self._c["FG_DIM"]))
            self._text.edit_modified(False)
            self._mark_comments()

    def save(self):
        text = self._text.get("1.0", "end-1c")
        res = pm.save_text(self._base(), self._portal, self._kind, text)
        self._text.tag_remove("bad", "1.0", "end")
        if not res["ok"]:
            for no, _msg in res["problems"]:
                self._text.tag_add("bad", f"{no}.0", f"{no}.end")
            first = res["problems"][0][0]
            self._text.see(f"{first}.0")
            lines = "\n".join(f"  Zeile {no}: {msg}" for no, msg in res["problems"][:12])
            self._status.config(text=f"NICHT gespeichert: {len(res['problems'])} fehlerhafte Zeile(n)",
                                fg=self._c["RED"])
            messagebox.showerror("Liste nicht gespeichert", f"Bitte korrigieren (rot markiert):\n\n{lines}")
            return False
        self._dirty = False
        msg = f"gespeichert: {res['rows']} Einträge"
        if res.get("conflicts"):
            msg += f"  –  Achtung: {len(res['conflicts'])} Eintrag(e) mit widersprüchlichem Ziel (der letzte gilt)"
        self._status.config(text=msg, fg=self._c.get("YELLOW", self._c["FG_DIM"]) if res.get("conflicts")
                            else self._c["GREEN"])
        return True

    def append_lines(self, lines: list):
        import csv
        nkey = pm.KINDS[self._kind][1] - 1            # Schlüsselspalten: alle außer der letzten (Ziel)

        def key(line):
            cells = next(csv.reader([line], delimiter=";", quotechar='"'), [])
            return tuple(c.strip().lower() for c in cells[:nkey])
        have = {key(l) for l in self._text.get("1.0", "end-1c").splitlines() if l.strip() and not l.startswith("#")}
        add = []
        for l in lines:
            k = key(l)
            if k not in have:
                have.add(k)
                add.append(l)
        if add:
            self._text.insert("end", ("" if self._text.get("end-2c", "end-1c") == "\n" else "\n") + "\n".join(add) + "\n")
            self._text.see("end")
        return len(add)


class _PortalPage:
    def __init__(self, parent: tk.Frame, app, colors: dict, portal: str, intro: str, actions=None):
        c = colors
        self._app, self._c, self._portal = app, colors, portal
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(2, weight=1)
        box = tk.Frame(parent, bg=c["BG2"], padx=10, pady=8)
        box.grid(row=0, column=0, sticky="ew")
        tk.Label(box, text=intro, bg=c["BG2"], fg=c["FG_DIM"], font=_FONT_SM, anchor="w", justify="left",
                 wraplength=1000).pack(fill="x")
        self._status = tk.Label(box, text="", bg=c["BG2"], fg=c["FG_DIM"], font=_FONT_SM, anchor="w",
                                justify="left", wraplength=1000)
        if actions:
            row = tk.Frame(box, bg=c["BG2"])
            row.pack(fill="x", pady=(6, 0))
            for label, cmd in actions:
                _btn(row, c, label, cmd).pack(side="left", padx=(0, 6))
        self._status.pack(fill="x", pady=(4, 0))
        self._bar = ttk.Progressbar(box, mode="indeterminate", length=320)      # läuft nur während einer Aktion

        self.strip_frame = tk.Frame(parent, bg=c["BG"])
        self.strip_frame.grid(row=1, column=0, sticky="ew", padx=6)
        self.strip_frame.columnconfigure(0, weight=1)
        nb = ttk.Notebook(parent)
        nb.grid(row=2, column=0, sticky="nsew", padx=6, pady=(6, 0))
        self.editors = {}
        for kind in ("category", "feature", "value"):
            f = tk.Frame(nb, bg=c["BG"])
            nb.add(f, text=f"  {pm.KIND_LABELS[kind]}  ")
            extra = []
            if portal == "conrad" and kind == "category":
                extra = [("Automatik-Vorschläge einfügen", self._insert_auto)]
            elif portal == "conrad" and kind == "feature":
                extra = [("Voreinstellungen einfügen", self._insert_preset),
                         ("Automatik-Vorschläge einfügen", self._insert_auto)]
            elif portal == "conrad" and kind == "value":
                extra = [("Automatik-Vorschläge einfügen", self._insert_auto)]
            elif portal == "otto":
                extra = [("Automatik-Vorschläge einfügen", self._insert_auto)]
            self.editors[kind] = MapEditor(f, c, portal, kind, extra)
        self._nb = nb

    def set_status(self, text: str, color=None):
        self._status.config(text=text, fg=color or self._c["FG_DIM"])

    def run_bg(self, work, done=None):
        """work(log) im Thread; done(result, error) im GUI-Thread."""
        app_log = self._app._append_log
        self.set_status("Läuft …")
        try:
            self._bar.pack(anchor="w", pady=(3, 0))
            self._bar.start(18)
        except Exception:
            pass

        def log(msg, **kw):                       # Hauptlog + Fortschritt direkt im Reiter (letzte Meldung)
            app_log(msg, **kw)
            line = str(msg).strip().splitlines()[0][:160] if str(msg).strip() else ""
            if line and kw.get("tag") != "err":
                self._status.after(0, lambda l=line: self.set_status("Läuft …  " + l))

        def finish(res, err):
            try:
                self._bar.stop()
                self._bar.pack_forget()
            except Exception:
                pass
            if done:
                done(res, err)

        def _t():
            try:
                res, err = work(log), None
            except Exception as exc:
                res, err = None, str(exc)
            self._status.after(0, lambda: finish(res, err))
        threading.Thread(target=_t, daemon=True).start()

    def _insert_preset(self, editor):
        lines = pm.preset_lines(self._portal, editor._kind)
        n = editor.append_lines(lines)
        self.set_status(f"{n} voreingestellte Zuordnungen eingefügt ({len(lines) - n} standen schon in der Liste) – "
                        "anpassen und mit Strg+S speichern.", self._c["FG"])

    _AUTO_FILES = {"category": ("conrad_auto_mapping.csv", "Gruppen-Zuordnung"),
                   "feature": ("conrad_auto_merkmale.csv", "Merkmal-Zuordnung"),
                   "value": ("conrad_auto_werte.csv", "Wert-Zuordnung")}

    @staticmethod
    def _q(x: str) -> str:
        return f'"{x}"' if ";" in x else x

    def _insert_auto(self, editor):
        import csv
        import config as _cfg
        kind = editor._kind
        fname, title = self._AUTO_FILES[kind]
        if self._portal == "otto":
            fname = fname.replace("conrad_", "otto_")
        path = pm.latest_report(_cfg.BASE_DIR, fname)
        if not path:
            messagebox.showinfo("Automatik-Vorschläge",
                                "Noch kein Prüfbericht vorhanden. Erst die Automatik laufen lassen (Conrad: Probelauf, "
                                "OTTO: 'Alle PIM-Artikel automatisch zuordnen') – dann stehen die Vorschläge hier zur Verfügung.")
            return
        lines = []
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f, delimiter=";"):
                if r.get("status") not in ("SICHER", "PRÜFEN"):
                    continue
                if kind == "category" and r.get("conrad_gruppe") and r.get("code"):
                    lines.append(f'{r["code"]};{self._q(r["conrad_gruppe"])}')
                elif kind == "feature" and r.get("conrad_ziel") and r.get("merkmal"):
                    lines.append(f'{self._q(r["merkmal"])};{self._q(r["conrad_ziel"])}')
                elif kind == "value" and r.get("conrad_wert") and r.get("wert"):
                    lines.append(f'{self._q(r["merkmal"])};{self._q(r["wert"])};{self._q(r["conrad_wert"])}')
        if not lines:
            messagebox.showinfo("Automatik-Vorschläge", "Keine Treffer im Prüfbericht.")
            return
        if not messagebox.askyesno(
                "Automatik-Vorschläge einfügen",
                f"{len(lines)} Vorschläge ({title}) als feste Zuordnung einfügen?\n\nNach dem Speichern gelten sie als "
                "manuell und werden von der Automatik nicht mehr verändert – Sie können sie vorher korrigieren "
                "(Zeile löschen oder Ziel ändern)."):
            return
        if kind == "value":
            lines = [l for l in lines]                       # Schlüssel (Merkmal;alt) wird beim Anhängen auf Doppelte geprüft
        n = editor.append_lines(lines)
        self.set_status(f"{n} Vorschläge eingefügt – prüfen und mit Strg+S speichern.", self._c["FG"])


class MappingSuggestPage:
    """Erste Ebene der Kategorie-Zuordnung (Conrad): unsere Kategorien mit Vorschlag aus dem letzten Automatik-Lauf.
    Übernehmen schreibt in die Kategorien-Liste (Reiter 'Kategorien'), die Vorrang vor der Automatik hat."""
    STATES = ["Alle", "Offen (nicht übernommen)", "SICHER", "PRÜFEN", "KEIN TREFFER", "Übernommen"]

    def __init__(self, parent: tk.Frame, page, colors: dict, owner, portal: str = "conrad"):
        self._page, self._c, self._owner = page, colors, owner
        self._portal = portal
        self._pl = {"conrad": "Conrad", "otto": "OTTO"}.get(portal, portal.capitalize())
        self._rows, self._map = [], {}
        c = colors
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(2, weight=1)
        head = tk.Frame(parent, bg=c["BG2"], padx=10, pady=6)
        head.grid(row=0, column=0, columnspan=2, sticky="ew")
        tk.Label(head, text=f"Unsere Kategorien → {self._pl}-Kategorien (Vorschlag der Automatik; Übernehmen macht daraus eine feste "
                 "Zuordnung in der Liste 'Kategorien').", bg=c["BG2"], fg=c["FG_DIM"], font=_FONT_SM, anchor="w",
                 wraplength=1000, justify="left").pack(fill="x")
        flt = tk.Frame(parent, bg=c["BG"], padx=10, pady=4)
        flt.grid(row=1, column=0, columnspan=2, sticky="ew")
        tk.Label(flt, text="Anzeigen:", bg=c["BG"], fg=c["FG_DIM"], font=_FONT_SM).pack(side="left")
        self._state = tk.StringVar(value=self.STATES[1])
        cb = ttk.Combobox(flt, textvariable=self._state, values=self.STATES, width=24, state="readonly")
        cb.pack(side="left", padx=6)
        cb.bind("<<ComboboxSelected>>", lambda *_: self._fill())
        tk.Label(flt, text="Suche:", bg=c["BG"], fg=c["FG_DIM"], font=_FONT_SM).pack(side="left", padx=(10, 0))
        self._q = tk.StringVar()
        e = tk.Entry(flt, textvariable=self._q, width=24, bg=c["BG3"], fg=c.get("FG_INPUT", c["FG"]),
                     insertbackground=c.get("FG_INPUT", c["FG"]), relief="flat", bd=3, font=_FONT)
        e.pack(side="left", padx=6)
        e.bind("<KeyRelease>", lambda *_: self._fill())
        self._info = tk.Label(flt, text="", bg=c["BG"], fg=c["FG_DIM"], font=_FONT_SM)
        self._info.pack(side="right")

        cols = ("status", "count", "cat", "sug", "score", "src", "ean", "done")
        self._tree = ttk.Treeview(parent, columns=cols, show="headings", selectmode="extended")
        for k, h, w in (("status", "Status", 90), ("count", "Artikel", 60), ("cat", "Unsere Kategorie", 330),
                        ("sug", f"Vorschlag {self._pl}", 380), ("score", "Treffer", 55), ("src", "Quelle", 150),
                        ("ean", "EAN-Abgleich", 140), ("done", "Zuordnung", 180)):
            self._tree.heading(k, text=h)
            self._tree.column(k, width=w, anchor="w")
        sb = ttk.Scrollbar(parent, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=sb.set)
        self._tree.grid(row=2, column=0, sticky="nsew", padx=(8, 0))
        sb.grid(row=2, column=1, sticky="ns")
        self._tree.bind("<Double-1>", lambda e: self._take())

        bar = tk.Frame(parent, bg=c["BG"], padx=10, pady=6)
        bar.grid(row=3, column=0, columnspan=2, sticky="ew")
        _btn(bar, c, "Vorschlag übernehmen", self._take, accent=True).pack(side="left", padx=(0, 6))
        _btn(bar, c, "Alternative …", self._alt).pack(side="left", padx=(0, 6))
        _btn(bar, c, "Eigene Gruppe …", self._own).pack(side="left", padx=(0, 6))
        _btn(bar, c, f"Nicht bei {self._pl}", self._exclude).pack(side="left", padx=(0, 6))
        _btn(bar, c, "Alle sicheren übernehmen", self._take_sure).pack(side="left", padx=(0, 16))
        _btn(bar, c, "Neu berechnen", self._recompute).pack(side="right")
        if portal == "conrad":
            _btn(bar, c, "EAN prüfen …", self._ean_test).pack(side="right", padx=6)
        _btn(bar, c, "↻", self.load).pack(side="right", padx=6)
        self.load()

    # ── Daten ────────────────────────────────────────────────────────────────
    def _base(self) -> str:
        import config as _cfg
        return _cfg.BASE_DIR

    def load(self):
        import csv
        path = pm.latest_report(self._base(), f"{self._portal}_auto_mapping.csv")
        self._rows = []
        if path:
            with open(path, "r", encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f, delimiter=";"):
                    alts = [(r.get(f"alternative_{i}", ""), r.get(f"score_{i}", "")) for i in (1, 2, 3) if r.get(f"alternative_{i}")]
                    self._rows.append({"status": r.get("status", ""), "count": int(r.get("artikel") or 0), "name": r.get("kategorie", ""),
                                       "code": r.get("code", ""), "group": r.get("conrad_gruppe", ""), "score": r.get("score", ""),
                                       "alts": alts, "src": r.get("quelle") or "Textvergleich", "ex": r.get("beispielartikel", ""),
                                       "ean": r.get("ean_abgleich") or "nicht geprüft"})
        self._info.config(text=("" if path else "Noch kein Lauf – unten 'Neu berechnen'."))
        self._fill()

    def _manual(self) -> dict:
        return pm.category_map(self._base(), self._portal)

    def _fill(self):
        man = self._manual()
        sel = self._state.get()
        q = self._q.get().strip().lower()
        self._tree.delete(*self._tree.get_children())
        self._map = {}
        n_open = n_done = 0
        order = {"PRÜFEN": 0, "KEIN TREFFER": 1, "SICHER": 2}
        for r in sorted(self._rows, key=lambda r: (order.get(r["status"], 9), -r["count"])):
            done = man.get(r["code"].lower()) or man.get(r["name"].split(" / ")[-1].lower())
            n_done += bool(done)
            n_open += not done
            if sel == "Offen (nicht übernommen)" and done:
                continue
            if sel == "Übernommen" and not done:
                continue
            if sel in ("SICHER", "PRÜFEN", "KEIN TREFFER") and r["status"] != sel:
                continue
            if q and q not in r["name"].lower() and q not in r["group"].lower():
                continue
            iid = self._tree.insert("", "end", values=(r["status"], r["count"], r["name"], r["group"] or "–",
                                                       r["score"], r["src"], r["ean"], ("✓ " + done) if done else ""))
            self._map[iid] = r
            if len(self._map) >= 3000:
                break
        ean = ""
        if self._portal == "conrad":
            from lib import conrad_ean
            cs = conrad_ean.cache_stats(self._base())
            ean = (f" · EAN-Abgleich: {cs['bekannt']} von {cs['geprueft']} geprüften EANs bei Conrad bekannt"
                   if cs["geprueft"] else " · EAN-Abgleich: noch nicht gelaufen")
        self._info.config(text=f"{len(self._rows)} Kategorien · {n_done} übernommen · {n_open} offen · zeigt {len(self._map)}{ean}")

    # ── Aktionen ─────────────────────────────────────────────────────────────
    def _selected(self) -> list:
        return [self._map[i] for i in self._tree.selection() if i in self._map]

    def _write(self, pairs: list, label: str):
        """pairs = [(code, gruppe)] → Kategorien-Liste (ersetzt vorhandene Einträge derselben Kategorie)."""
        if not pairs:
            return
        lines = [f'{c};"{g}"' if ";" in g else f"{c};{g}" for c, g in pairs]
        res = pm.upsert_lines(self._base(), self._portal, "category", lines, f"Vorschlags-Ansicht ({label})")
        ed = self._page.editors["category"]
        ed._dirty = False
        ed.reload()
        if not res.get("ok"):
            messagebox.showerror("Zuordnung", "Nicht gespeichert: " + "; ".join(t for _n, t in res["problems"][:3]))
            return
        self._page.set_status(f"✓ {len(pairs)} Zuordnung(en) übernommen ({label}).", self._c["GREEN"])
        self._fill()

    def _take(self):
        rows = [r for r in self._selected() if r["group"]]
        if not rows:
            messagebox.showinfo("Übernehmen", "Bitte Zeilen mit Vorschlag markieren.")
            return
        self._write([(r["code"], r["group"]) for r in rows], "Vorschlag")

    def _take_sure(self):
        man = self._manual()
        rows = [r for r in self._rows if r["status"] == "SICHER" and r["group"]
                and not (man.get(r["code"].lower()) or man.get(r["name"].split(" / ")[-1].lower()))]
        if not rows:
            messagebox.showinfo("Übernehmen", "Keine offenen sicheren Vorschläge.")
            return
        if not messagebox.askyesno("Alle sicheren übernehmen",
                                   f"{len(rows)} sichere Vorschläge ({sum(r['count'] for r in rows)} Artikel) als feste "
                                   "Zuordnung übernehmen?\n\nSie bleiben in der Liste 'Kategorien' einzeln änderbar."):
            return
        self._write([(r["code"], r["group"]) for r in rows], "alle sicheren")

    def _alt(self):
        rows = self._selected()
        if len(rows) != 1 or not rows[0]["alts"]:
            messagebox.showinfo("Alternative", "Bitte genau eine Zeile mit Alternativen markieren.")
            return
        r = rows[0]
        menu = tk.Menu(self._tree, tearoff=0)
        for g, s in r["alts"]:
            menu.add_command(label=f"{g}   ({s})", command=lambda g=g: self._write([(r["code"], g)], "Alternative"))
        try:
            menu.tk_popup(self._tree.winfo_pointerx(), self._tree.winfo_pointery())
        finally:
            menu.grab_release()

    def _own(self):
        rows = self._selected()
        if len(rows) != 1:
            messagebox.showinfo("Eigene Gruppe", "Bitte genau eine Zeile markieren.")
            return
        r = rows[0]
        self._owner(prefill={"title": r["ex"].split(" | ")[0] if r["ex"] else "", "category": r["name"],
                             "code": r["code"]})

    def _exclude(self):
        rows = self._selected()
        if not rows:
            messagebox.showinfo(f"Nicht bei {self._pl}", "Bitte Zeilen markieren.")
            return
        if messagebox.askyesno(f"Nicht bei {self._pl}", f"{len(rows)} Kategorie(n) ({sum(r['count'] for r in rows)} Artikel) "
                               f"bewusst NICHT zu {self._pl} schicken?"):
            self._write([(r["code"], "-") for r in rows], f"nicht bei {self._pl}")

    def _ean_test(self):
        """Einzelne EANs direkt bei Conrad nachschlagen (zeigt, ob die Abfrage grundsätzlich funktioniert)."""
        from tkinter import simpledialog
        import config as _cfg
        from lib import conrad_ean
        from lib.mirakl_api import MiraklClient
        txt = simpledialog.askstring("EAN prüfen", "EANs eingeben (Komma oder Leerzeichen getrennt).\n"
                                     "Am besten Artikel nehmen, die Sie bei Conrad im Shop sicher finden:")
        eans = [e for e in (txt or "").replace(",", " ").split() if e.isdigit()]
        if not eans:
            return
        try:
            conrad_ean.LAST_RESPONSE.clear()
            found = conrad_ean.lookup(MiraklClient(_cfg.CONNECTIONS.get("conrad_mirakl", {}), timeout=30, retries=1),
                                      eans, self._base(), max_calls=2, use_cache=False)
        except Exception as exc:
            messagebox.showerror("EAN prüfen", f"Abfrage fehlgeschlagen:\n{exc}")
            return
        import json as _json
        spec_path = os.path.join(self._base(), "channels", "conrad_spec.json")
        inv = {}
        if os.path.exists(spec_path):
            inv = {str(c): g for g, c in (_json.load(open(spec_path, encoding="utf-8")).get("category_codes") or {}).items()}
        lines = []
        for e in eans:
            f = found.get(e) or {}
            if f.get("code"):
                state = f"bekannt – Gruppe {inv.get(str(f.get('code')), f.get('label') or f.get('code'))}"
            elif f.get("seen"):
                state = "bei Conrad bekannt, aber die Antwort enthält keine erkennbare Gruppe"
            else:
                state = "bei Conrad unbekannt"
            lines.append(f"{e}:  {state}")
        lr = conrad_ean.LAST_RESPONSE
        lines.append("")
        lines.append(f"Antwort von Conrad: Schlüssel {lr.get('keys')}, {lr.get('n')} Produkt(e) in der Antwort.")
        if lr.get("product_keys"):
            lines.append(f"Felder eines Produkts: {lr['product_keys']}")
        if lr.get("sample"):
            lines.append(f"Beispiel: {lr['sample']}")
        if conrad_ean.LAST_ERROR:
            lines.append(f"Letzter Fehler: {conrad_ean.LAST_ERROR}")
        lines.append("Kommt bei einer sicher vorhandenen EAN 'unbekannt', stimmt das Antwortformat nicht – dann bitte "
                     "py tools\\conrad_api_probe.py <EAN> ausführen und die Datei 00_zusammenfassung.txt schicken.")
        messagebox.showinfo("EAN prüfen", "\n".join(lines))
        self._fill()

    def _recompute(self):
        self._page.set_status("Berechnung läuft – siehe Hauptlog …")
        self._owner(recompute=True)


class OrderStrip:
    """Laufleiste: alle Conrad-Aufträge nach Status (nur lesend), mit aufklappbarer Liste."""
    REFRESH_MS = 5 * 60 * 1000

    def __init__(self, parent: tk.Frame, app, colors: dict, is_visible):
        self._p, self._app, self._c, self._visible = parent, app, colors, is_visible
        self._busy, self._open, self._orders = False, False, []
        c = colors
        bar = tk.Frame(parent, bg=c["BG2"], padx=8, pady=4)
        bar.grid(row=0, column=0, sticky="ew")
        bar.columnconfigure(1, weight=1)
        tk.Label(bar, text="Conrad-Aufträge (alle):", bg=c["BG2"], fg=c["FG_DIM"], font=_FONT_SM).grid(
            row=0, column=0, padx=(0, 8))
        self._strip = tk.Frame(bar, bg=c["BG2"])
        self._strip.grid(row=0, column=1, sticky="w")
        self._info = tk.Label(bar, text="", bg=c["BG2"], fg=c["FG_DIM"], font=_FONT_SM)
        self._info.grid(row=0, column=2, padx=8)
        _btn(bar, c, "Liste", self._toggle).grid(row=0, column=3, padx=(0, 4))
        _btn(bar, c, "↻", self.refresh).grid(row=0, column=4)
        self._tree_frame = tk.Frame(parent, bg=c["BG"])
        cols = ("created", "id", "state", "lines", "total")
        self._tree = ttk.Treeview(self._tree_frame, columns=cols, show="headings", height=8)
        for k, h, w in (("created", "Datum", 130), ("id", "Auftrag", 200), ("state", "Status", 170),
                        ("lines", "Positionen", 80), ("total", "Betrag", 110)):
            self._tree.heading(k, text=h)
            self._tree.column(k, width=w, anchor="w")
        sb = ttk.Scrollbar(self._tree_frame, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=sb.set)
        self._tree.grid(row=0, column=0, sticky="ew")
        sb.grid(row=0, column=1, sticky="ns")
        self._tree_frame.columnconfigure(0, weight=1)
        self._p.after(1500, self._auto)

    def _auto(self):
        try:
            if self._visible():
                self.refresh()
        finally:
            self._p.after(self.REFRESH_MS, self._auto)

    def _toggle(self):
        self._open = not self._open
        if self._open:
            self._tree_frame.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        else:
            self._tree_frame.grid_remove()

    def refresh(self):
        if self._busy:
            return
        import config as _cfg
        cfg = _cfg.CONNECTIONS.get("conrad_mirakl", {})
        if not (cfg.get("host") or "").strip() or not (cfg.get("api_key") or "").strip():
            self._render_error("kein Zugang eingetragen (Konfiguration → conrad_mirakl)")
            return
        self._busy = True
        self._info.config(text="lädt …")
        from lib import conrad_orders as co

        def _t():
            try:
                res, err = co.fetch_orders(cfg), None
            except Exception as exc:
                res, err = None, str(exc)
            self._p.after(0, lambda: self._done(res, err))
        threading.Thread(target=_t, daemon=True).start()

    def _clear(self):
        for w in self._strip.winfo_children():
            w.destroy()

    def _render_error(self, msg: str):
        self._clear()
        tk.Label(self._strip, text=msg, bg=self._c["BG2"], fg=self._c["RED"], font=_FONT_SM).pack(side="left")
        self._info.config(text="")

    def _done(self, res, err):
        from lib import conrad_orders as co
        self._busy = False
        if err:
            self._render_error(err[:160])
            return
        c = self._c
        colors = {"todo": c.get("YELLOW", "#e0b000"), "ok": c["GREEN"], "bad": c["RED"], "run": c["FG"]}
        self._clear()
        parts = co.summary_parts(res["by_state"])
        if not parts:
            tk.Label(self._strip, text="keine Aufträge", bg=c["BG2"], fg=c["FG_DIM"],
                     font=_FONT_SM).pack(side="left")
        for i, (text, grp) in enumerate(parts):
            if i:
                tk.Label(self._strip, text="·", bg=c["BG2"], fg=c["FG_DIM"], font=_FONT_SM).pack(side="left", padx=4)
            tk.Label(self._strip, text=text, bg=c["BG2"], fg=colors.get(grp, c["FG"]),
                     font=("Segoe UI Semibold", 9)).pack(side="left")
        from datetime import datetime
        self._info.config(text=f"{res['total']} gesamt · Stand {datetime.now():%H:%M}")
        self._tree.delete(*self._tree.get_children())
        for o in res["orders"][:300]:
            self._tree.insert("", "end", values=(co._local(o["created"]), o["id"], co.state_label(o["state"]),
                                                 o["lines"], o["total"]))


class OrdersPage:
    """Aufträge aller Portale (Conrad, Kaufland, eBay) – nur lesend, standardmäßig ALLE ohne Zeitfilter – mit
    openTRANS-1.2-Vorschau des markierten Auftrags."""
    REFRESH_MS = 10 * 60 * 1000

    def __init__(self, parent: tk.Frame, app, colors: dict, is_visible):
        self._p, self._app, self._c, self._visible = parent, app, colors, is_visible
        self._busy, self._orders = False, []
        c = colors
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(2, weight=1)
        parent.rowconfigure(3, weight=1)

        top = tk.Frame(parent, bg=c["BG2"], padx=10, pady=6)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(5, weight=1)
        tk.Label(top, text="Aufträge – nur lesend", bg=c["BG2"], fg=c["FG"], font=_FONT_HEAD).grid(row=0, column=0, padx=(0, 12))
        tk.Label(top, text="Zeitraum:", bg=c["BG2"], fg=c["FG_DIM"], font=_FONT_SM).grid(row=0, column=1)
        self._days = tk.StringVar(value="Alle")
        zc = ttk.Combobox(top, textvariable=self._days, values=["Alle", "7", "30", "90", "365"], width=5, state="readonly")
        zc.grid(row=0, column=2, padx=4)
        zc.bind("<<ComboboxSelected>>", lambda *_: self.refresh())
        tk.Label(top, text="Tage   Portal:", bg=c["BG2"], fg=c["FG_DIM"], font=_FONT_SM).grid(row=0, column=3)
        self._pf = tk.StringVar(value="Alle")
        cb = ttk.Combobox(top, textvariable=self._pf, values=["Alle", "Conrad", "Kaufland", "eBay", "OTTO", "Unite", "ManoMano"], width=9, state="readonly")
        cb.grid(row=0, column=4, padx=4)
        cb.bind("<<ComboboxSelected>>", lambda *_: self._fill())
        self._info = tk.Label(top, text="", bg=c["BG2"], fg=c["FG_DIM"], font=_FONT_SM, anchor="w")
        self._info.grid(row=0, column=5, padx=10, sticky="w")
        _btn(top, c, "↻ Aktualisieren", self.refresh, accent=True).grid(row=0, column=6)

        self._strips = tk.Frame(parent, bg=c["BG"], padx=10, pady=4)
        self._strips.grid(row=1, column=0, sticky="ew")

        tf = tk.Frame(parent, bg=c["BG"])
        tf.grid(row=2, column=0, sticky="nsew", padx=6)
        tf.columnconfigure(0, weight=1)
        tf.rowconfigure(0, weight=1)
        cols = ("portal", "created", "id", "state", "lines", "total")
        self._tree = ttk.Treeview(tf, columns=cols, show="headings", height=9)
        for k, h, w in (("portal", "Portal", 80), ("created", "Datum", 130), ("id", "Auftrag", 220),
                        ("state", "Status", 190), ("lines", "Pos.", 50), ("total", "Betrag", 110)):
            self._tree.heading(k, text=h)
            self._tree.column(k, width=w, anchor="w")
        sb = ttk.Scrollbar(tf, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=sb.set)
        self._tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self._tree.bind("<<TreeviewSelect>>", self._select)

        pv = tk.Frame(parent, bg=c["BG"])
        pv.grid(row=3, column=0, sticky="nsew", padx=6, pady=(4, 0))
        pv.columnconfigure(0, weight=1)
        pv.rowconfigure(1, weight=1)
        bar = tk.Frame(pv, bg=c["BG"])
        bar.grid(row=0, column=0, sticky="ew")
        tk.Label(bar, text="Vorschau openTRANS 1.2 (wird nirgendwohin gesendet)", bg=c["BG"], fg=c["FG"],
                 font=_FONT_HEAD).pack(side="left")
        _btn(bar, c, "XML speichern …", self._save_xml).pack(side="right", padx=(6, 0))
        _btn(bar, c, "Kopieren", self._copy_xml).pack(side="right")
        self._xml = tk.Text(pv, wrap="none", font=_FONT_MONO, bg=c["BG3"], fg=c.get("FG_INPUT", c["FG"]), relief="flat",
                            bd=4, height=12)
        xs = ttk.Scrollbar(pv, orient="vertical", command=self._xml.yview)
        self._xml.configure(yscrollcommand=xs.set)
        self._xml.grid(row=1, column=0, sticky="nsew")
        xs.grid(row=1, column=1, sticky="ns")
        self._p.after(2000, self._auto)

    # ── Laden ────────────────────────────────────────────────────────────────
    def _auto(self):
        try:
            if self._visible():
                self.refresh()
        finally:
            self._p.after(self.REFRESH_MS, self._auto)

    def refresh(self):
        if self._busy:
            return
        import config as _cfg
        from lib import orders as od
        self._busy = True
        self._info.config(text="lädt …", fg=self._c["FG_DIM"])
        d = (self._days.get() or "Alle").strip()
        days = int(d) if d.isdigit() else None                      # "Alle": ohne Zeitfilter

        def _t():
            try:
                res, err = od.fetch_all(_cfg.CONNECTIONS, days), None
            except Exception as exc:
                res, err = None, str(exc)
            self._p.after(0, lambda: self._done(res, err))
        threading.Thread(target=_t, daemon=True).start()

    def _done(self, res, err):
        from lib import orders as od
        self._busy = False
        c = self._c
        for w in self._strips.winfo_children():
            w.destroy()
        if err:
            self._info.config(text=f"Fehler: {err[:120]}", fg=c["RED"])
            return
        self._orders = res["orders"]
        colors = {"todo": c.get("YELLOW", "#e0b000"), "ok": c["GREEN"], "bad": c["RED"], "run": c["FG"]}
        summ = od.summarize(self._orders)
        for portal in ("conrad", "kaufland", "ebay", "otto", "unite", "manomano"):
            row = tk.Frame(self._strips, bg=c["BG"])
            row.pack(fill="x", anchor="w")
            tk.Label(row, text=f"{od.PORTAL_LABELS[portal]}:", width=10, anchor="w", bg=c["BG"], fg=c["FG_DIM"],
                     font=("Segoe UI Semibold", 9)).pack(side="left")
            if portal in res["errors"]:
                tk.Label(row, text=res["errors"][portal][:150], bg=c["BG"], fg=c["RED"], font=_FONT_SM).pack(side="left")
            elif portal in res["skipped"]:
                tk.Label(row, text=f"nicht angebunden – {res['skipped'][portal]}", bg=c["BG"], fg=c["FG_DIM"],
                         font=_FONT_SM).pack(side="left")
            elif not summ.get(portal):
                tk.Label(row, text="keine Aufträge im Zeitraum", bg=c["BG"], fg=c["FG_DIM"], font=_FONT_SM).pack(side="left")
            else:
                for i, ((label, grp), n) in enumerate(sorted(summ[portal].items(), key=lambda kv: kv[0][1])):
                    if i:
                        tk.Label(row, text="·", bg=c["BG"], fg=c["FG_DIM"], font=_FONT_SM).pack(side="left", padx=4)
                    tk.Label(row, text=f"{label} {n}", bg=c["BG"], fg=colors.get(grp, c["FG"]),
                             font=("Segoe UI Semibold", 9)).pack(side="left")
        tk.Label(self._strips, text="Otto und Netto: noch nicht angebunden (kein Zugang / keine API).", anchor="w", bg=c["BG"],
                 fg=c["FG_DIM"], font=_FONT_SM).pack(fill="x", anchor="w")
        from datetime import datetime
        per = {p: sum(1 for o in self._orders if o["portal"] == p) for p in ("conrad", "kaufland", "ebay", "otto", "unite", "manomano")}
        zr = "alle" if not (self._days.get() or "").isdigit() else f"letzte {self._days.get()} Tage"
        self._info.config(text=f"{len(self._orders)} Aufträge ({zr}; Conrad {per['conrad']}, Kaufland {per['kaufland']}, "
                               f"eBay {per['ebay']} – eBay liefert nur die letzten 90 Tage) · Stand {datetime.now():%H:%M}", fg=c["FG_DIM"])
        self._fill()

    def _shown(self) -> list:
        f = self._pf.get()
        return [o for o in self._orders if f == "Alle" or o["portal"] == f.lower()]

    def _fill(self):
        from lib import conrad_orders as co
        from lib import orders as od
        self._tree.delete(*self._tree.get_children())
        self._map = {}
        for o in self._shown():                                      # alle Aufträge, ohne Obergrenze
            iid = self._tree.insert("", "end", values=(od.PORTAL_LABELS.get(o["portal"], o["portal"]),
                                                       co._local(o["created"]), o["id"], o["state_label"], len(o["lines"]),
                                                       f"{o['total']:.2f} {o['currency']}"))
            self._map[iid] = o

    def _select(self, _e=None):
        sel = self._tree.selection()
        if not sel:
            return
        from lib import opentrans as ot
        import config as _cfg
        o = self._map.get(sel[0])
        if not o:
            return
        supplier = getattr(_cfg, "OPENTRANS_SUPPLIER", None) or {"name": "Eigener Betrieb"}
        self._xml.delete("1.0", "end")
        self._xml.insert("1.0", ot.order_to_opentrans(o, supplier))
        self._current = o

    def _copy_xml(self):
        try:
            self._p.clipboard_clear()
            self._p.clipboard_append(self._xml.get("1.0", "end-1c"))
        except Exception:
            pass

    def _save_xml(self):
        from tkinter import filedialog
        o = getattr(self, "_current", None)
        if not o:
            messagebox.showinfo("openTRANS", "Bitte zuerst einen Auftrag markieren.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".xml", initialfile=f"{o['portal']}_{o['id']}_opentrans.xml",
                                            filetypes=[("XML", "*.xml")])
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self._xml.get("1.0", "end-1c"))


class PortaleTab:
    def __init__(self, parent: tk.Frame, app, colors: dict):
        self._parent, self._app, self._C = parent, app, colors
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(0, weight=1)
        self._nb = ttk.Notebook(parent)
        self._nb.grid(row=0, column=0, sticky="nsew")
        c = colors

        # Aufträge (alle Portale, nur lesend, openTRANS-Vorschau)
        f = tk.Frame(self._nb, bg=c["BG"])
        self._nb.add(f, text="  Aufträge  ")
        self._orders_frame = f
        self._orders_page = OrdersPage(f, app, c, self._orders_visible)

        # Conrad
        f = tk.Frame(self._nb, bg=c["BG"])
        self._conrad_frame = f
        self._nb.add(f, text="  Conrad  ")
        self._conrad = _PortalPage(
            f, app, c, "conrad",
            "Conrad-Marktplatz (Mirakl). Die Listen gelten vor allen Automatiken (Gruppen-Automatik, eingebaute "
            "Merkmal-Zuordnung). Verbindung: Konfiguration → conrad_mirakl (URL + API-Key).",
            actions=[("Kategorievorschlag …", self._conrad_suggest),
                     ("Kandidatenliste für Vertrieb (Excel)", self._conrad_candidates),
                     ("Zuordnung berechnen (schnell)", lambda: self._conrad_autotest(True)),
                     ("Automatik testen (alle PIM-Artikel)", self._conrad_autotest),
                     ("Verbindung testen", self._conrad_test),
                     ("Spezifikation von Conrad laden", self._conrad_spec),
                     ("Prüfliste für Vertrieb (Excel)", self._conrad_review_export),
                     ("Prüfliste importieren …", self._conrad_review_import),
                     ("Voreinstellungen exportieren (CSV)", self._conrad_presets),
                     ("Prüfbericht Gruppen-Zuordnung öffnen", self._conrad_report)])

        self._orders = OrderStrip(self._conrad.strip_frame, app, c, self._conrad_visible)
        # Erste Ebene der Kategorie-Zuordnung: Vorschlags-Tabelle (vor den Listen)
        mf = tk.Frame(self._conrad._nb, bg=c["BG"])
        self._conrad._nb.insert(0, mf, text="  Vorschläge  ")
        self._mapping_page = MappingSuggestPage(mf, self._conrad, c, self._mapping_owner)
        self._conrad._nb.select(mf)

        # Kaufland
        f = tk.Frame(self._nb, bg=c["BG"])
        self._nb.add(f, text="  Kaufland  ")
        self._kaufland = _PortalPage(
            f, app, c, "kaufland",
            "Kaufland (Seller API). Verbindung: Konfiguration → kaufland_api (Client-Key + Secret-Key aus dem Seller-Portal, "
            "Shop-Einstellungen → API). Die Listen werden schon jetzt gepflegt; Konverter und Anbindung folgen.",
            actions=[("Prüfung alle PIM-Artikel (Guideline)", self._kaufland_check),
                     ("Verbindung testen", self._kaufland_test)])

        # OTTO
        f = tk.Frame(self._nb, bg=c["BG"])
        self._otto_frame = f
        self._nb.add(f, text="  OTTO  ")
        self._otto = _PortalPage(
            f, app, c, "otto",
            "OTTO Market (REST-API, nur lesend). Verbindung: Konfiguration → otto_api (Client-ID + Client-Secret aus OPC → "
            "API-Zugriff; Sandbox: Host sandbox.api.otto.market). Zuerst 'Spezifikation von OTTO laden', dann die Automatik. "
            "Die Listen gelten vor der Automatik.",
            actions=[("Kategorievorschlag …", self._otto_suggest),
                     ("Alle PIM-Artikel automatisch zuordnen", self._otto_autotest),
                     ("Vorschau OTTO-Produktdaten …", self._otto_preview),
                     ("Lückenbericht öffnen", lambda: self._open_file(os.path.join(__import__("config").BASE_DIR, "channels", "otto_luecken.csv"))),
                     ("Spezifikation von OTTO laden", self._otto_spec),
                     ("Verbindung testen", self._otto_test)])
        mf = tk.Frame(self._otto._nb, bg=c["BG"])
        self._otto._nb.insert(0, mf, text="  Vorschläge  ")
        self._otto_map = MappingSuggestPage(mf, self._otto, c, self._otto_owner, portal="otto")
        self._otto._nb.select(mf)

        # ManoMano
        f = tk.Frame(self._nb, bg=c["BG"])
        self._nb.add(f, text="  ManoMano  ")
        self._mano = _PortalPage(
            f, app, c, "manomano",
            "ManoMano (Partners API, nur lesend). Verbindung: Konfiguration → manomano_api (API-Schlüssel aus der Toolbox). "
            "'Spezifikation laden' holt Kategoriebaum und Produktfelder nach channels\\manomano_spec.json. "
            "Die Listen gelten schon jetzt; Konverter und Anbindung folgen.",
            actions=[("Spezifikation von ManoMano laden", self._mano_spec),
                     ("Verbindung testen", self._mano_test)])

        # Netto
        f = tk.Frame(self._nb, bg=c["BG"])
        self._nb.add(f, text="  Netto  ")
        self._netto = _PortalPage(
            f, app, c, "netto",
            "Netto. Die Listen werden schon jetzt gepflegt; Konverter und Anbindung folgen.")

        # eBay (alter Inhalt, unverändert)
        f = tk.Frame(self._nb, bg=c["BG"])
        self._nb.add(f, text="  eBay (alt)  ")
        self._ebay_frame = f
        from lib.ebay_tab import EbayTab
        self._ebay_tab = EbayTab(f, app, colors)
        self._nb.bind("<<NotebookTabChanged>>", self._on_sub_change)

    def _selected_is(self, frame) -> bool:
        try:
            return self._nb.select() == str(frame) and bool(self._parent.winfo_viewable())
        except Exception:
            return False

    def _conrad_visible(self) -> bool:
        return self._selected_is(self._conrad_frame)

    def _orders_visible(self) -> bool:
        return self._selected_is(self._orders_frame)

    def _on_sub_change(self, _e=None):
        if self._selected_is(self._ebay_frame):
            self._ebay_tab.on_tab_activated()

    def on_tab_activated(self):
        self._on_sub_change()

    # ── Conrad-Aktionen ──────────────────────────────────────────────────────
    def _conrad_test(self):
        import config as _cfg
        from lib.connection_test import _test_mirakl

        def work(log):
            return _test_mirakl("conrad_mirakl", _cfg.CONNECTIONS.get("conrad_mirakl", {}))

        def done(res, err):
            if err or not res:
                self._conrad.set_status(f"Fehler: {err}", self._C["RED"])
            else:
                self._conrad.set_status(("✓ " if res.ok else "✗ ") + res.message,
                                        self._C["GREEN"] if res.ok else self._C["RED"])
        self._conrad.run_bg(work, done)

    def _conrad_spec(self):
        if not messagebox.askyesno(
                "Spezifikation laden",
                "Pflichtfelder, erlaubte Werte und Produktgruppen direkt von Conrad laden?\n\n"
                "Das kann einige Minuten dauern. Die bisherige Spezifikation wird als .bak gesichert."):
            return
        import config as _cfg
        from lib.conrad_spec_api import refresh_spec

        def work(log):
            return refresh_spec(_cfg.BASE_DIR, _cfg.CONNECTIONS.get("conrad_mirakl", {}),
                                progress_cb=lambda m, **k: log(m, **k))

        def done(res, err):
            if err:
                self._conrad.set_status(f"Fehler: {err}", self._C["RED"])
                messagebox.showerror("Spezifikation", err)
                return
            msg = f"✓ {res['groups']} Produktgruppen, {res['attributes']} Attribute geladen"
            if res["new_groups"] or res["removed_groups"] or res["newly_required"]:
                msg += (f"  –  Änderungen: {res['new_groups']} neue, {res['removed_groups']} entfallene Gruppen, "
                        f"{res['newly_required']} neue Pflichtfelder")
            self._conrad.set_status(msg, self._C["GREEN"])
        self._conrad.run_bg(work, done)

    # ── ManoMano ─────────────────────────────────────────────────────────────
    def _mano_test(self):
        import config as _cfg
        from lib.connection_test import _test_manomano

        def work(log):
            return _test_manomano("manomano_api", _cfg.CONNECTIONS.get("manomano_api", {}))

        def done(res, err):
            if err or not res:
                self._mano.set_status(f"Fehler: {err}", self._C["RED"])
            else:
                self._mano.set_status(("✓ " if res.ok else "✗ ") + res.message, self._C["GREEN"] if res.ok else self._C["RED"])
        self._mano.run_bg(work, done)

    def _mano_spec(self):
        import config as _cfg
        from lib.manomano_spec import refresh_spec

        def work(log):
            return refresh_spec(_cfg.BASE_DIR, _cfg.CONNECTIONS.get("manomano_api", {}), progress_cb=lambda m, **k: log(m, **k))

        def done(res, err):
            if err:
                self._mano.set_status(f"Fehler: {err}", self._C["RED"])
                messagebox.showerror("ManoMano-Spezifikation", err)
                return
            self._mano.set_status(f"✓ {res['categories']} Kategorien, {res['attributes']} Produktfelder geladen.", self._C["GREEN"])
        self._mano.run_bg(work, done)

    # ── OTTO ─────────────────────────────────────────────────────────────────
    def _otto_test(self):
        import config as _cfg
        from lib.connection_test import _test_otto

        def work(log):
            return _test_otto("otto_api", _cfg.CONNECTIONS.get("otto_api", {}))

        def done(res, err):
            if err or not res:
                self._otto.set_status(f"Fehler: {err}", self._C["RED"])
            else:
                self._otto.set_status(("✓ " if res.ok else "✗ ") + res.message, self._C["GREEN"] if res.ok else self._C["RED"])
        self._otto.run_bg(work, done)

    def _otto_spec(self):
        import config as _cfg
        from lib.otto_spec import refresh_spec

        def work(log):
            return refresh_spec(_cfg.BASE_DIR, _cfg.CONNECTIONS.get("otto_api", {}), progress_cb=lambda m, **k: log(m, **k))

        def done(res, err):
            if err:
                self._otto.set_status(f"Fehler: {err}", self._C["RED"])
                messagebox.showerror("OTTO-Spezifikation", err)
                return
            self._otto.set_status(f"✓ {res['categories']} Kategorien in {res['groups']} Gruppen, {res['attributes']} Attribute, "
                                  f"{res['brands']} Marken geladen.", self._C["GREEN"])
        self._otto.run_bg(work, done)

    def _otto_autotest(self):
        """Probelauf über alle aktiven PIM-Artikel: ordnet unsere Kategorien OTTO-Kategorien zu (Bericht + Vorschläge-Tabelle)."""
        import config as _cfg
        from lib import kundenkatalog as kk
        name = "OTTO Automatik-Test"
        path = os.path.join(kk.profile_dir(_cfg.BASE_DIR), kk._safe_name(name) + ".json")
        prof = kk.load_profile(path) if os.path.exists(path) else json.loads(json.dumps(kk.DEFAULT_PROFILE))
        prof.update({"name": name, "catalog_id": prof.get("catalog_id") or "OTTO_TEST", "format": "otto",
                     "probelauf": True, "sources": "db"})
        if not messagebox.askyesno("OTTO-Zuordnung", "Alle aktiven Artikel der Artikel-DB prüfen und unsere Kategorien "
                                   "OTTO-Kategorien zuordnen (nichts wird übertragen)?\n\nFortschritt im Hauptlog."):
            return

        def work(log):
            return kk.generate(prof, progress_cb=log)

        def done(res, err):
            if err:
                self._otto.set_status(f"Fehler: {err}", self._C["RED"])
                messagebox.showerror("OTTO-Zuordnung", err)
                return
            self._otto_map.load()
            self._otto.set_status(f"✓ {res.get('articles', 0)} Artikel geprüft – Ergebnis im Reiter 'Vorschläge'.", self._C["GREEN"])
        self._otto.run_bg(work, done)

    def _otto_preview(self):
        """Fenster: so würden unsere Artikel als OTTO-Produktdaten (JSON) aussehen – aus dem letzten Lauf, nichts wird gesendet."""
        import config as _cfg
        path = os.path.join(_cfg.BASE_DIR, "channels", "otto_vorschau.json")
        if not os.path.exists(path):
            messagebox.showinfo("Vorschau", "Noch keine Vorschau. Erst 'Alle PIM-Artikel automatisch zuordnen' ausführen.")
            return
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        prods = data.get("produkte") or []
        c = self._C
        win = tk.Toplevel(self._parent)
        win.title("OTTO – Vorschau der Produktdaten (nichts wird gesendet)")
        win.configure(bg=c["BG"])
        win.geometry("1000x620")
        win.columnconfigure(1, weight=1)
        win.rowconfigure(1, weight=1)
        tk.Label(win, text=f"{data.get('uebertragbar', 0)} von {data.get('geprueft', 0)} Artikeln wären übertragbar – gezeigt: "
                 f"die ersten {len(prods)}. Fehlerhafte Artikel stehen im Lückenbericht.", bg=c["BG"], fg=c["FG_DIM"],
                 font=_FONT_SM, anchor="w").grid(row=0, column=0, columnspan=2, sticky="ew", padx=10, pady=6)
        lb = tk.Listbox(win, width=34, bg=c["BG3"], fg=c.get("FG_INPUT", c["FG"]), font=_FONT_SM, exportselection=False)
        lb.grid(row=1, column=0, sticky="ns", padx=(10, 4), pady=4)
        txt = tk.Text(win, bg=c["BG3"], fg=c.get("FG_INPUT", c["FG"]), font=("Consolas", 9), wrap="none")
        txt.grid(row=1, column=1, sticky="nsew", padx=(4, 10), pady=4)
        for pr in prods:
            lb.insert("end", f"{pr.get('sku', '')}  {pr.get('ean', '')}")

        def show(_e=None):
            sel = lb.curselection()
            if not sel:
                return
            txt.delete("1.0", "end")
            txt.insert("1.0", json.dumps(prods[sel[0]], ensure_ascii=False, indent=2))
        lb.bind("<<ListboxSelect>>", show)
        if prods:
            lb.selection_set(0)
            show()
        _btn(win, c, "Schließen", win.destroy).grid(row=2, column=1, sticky="e", padx=10, pady=6)

    def _otto_owner(self, prefill=None, recompute=False):
        if recompute:
            self._otto_autotest()
        else:
            self._otto_suggest(prefill)

    def _otto_suggest(self, prefill=None):
        """Fenster: zu einem Artikel die passende OTTO-Kategorie vorschlagen."""
        import config as _cfg
        from lib import otto_suggest as osg
        c = self._C
        win = tk.Toplevel(self._parent)
        win.title("OTTO – Kategorievorschlag")
        win.configure(bg=c["BG"])
        win.geometry("900x480")
        win.columnconfigure(1, weight=1)
        win.rowconfigure(5, weight=1)
        fields = {}
        for i, (key, label, hint) in enumerate((
                ("title", "Artikelbezeichnung", "z. B. Kugelschreiber blau 0,5 mm"),
                ("brand", "Marke (optional)", ""),
                ("keywords", "Schlagwörter (optional)", "Komma-getrennt"),
                ("category", "Eigene Kategorie (optional)", "z. B. Schreibgeräte / Kugelschreiber"))):
            tk.Label(win, text=label, bg=c["BG"], fg=c["FG"], font=_FONT_SM, anchor="w").grid(row=i, column=0, padx=10, pady=3, sticky="w")
            v = tk.StringVar()
            e = tk.Entry(win, textvariable=v, bg=c["BG3"], fg=c.get("FG_INPUT", c["FG"]),
                         insertbackground=c.get("FG_INPUT", c["FG"]), relief="flat", bd=3, font=_FONT)
            e.grid(row=i, column=1, padx=6, pady=3, sticky="ew")
            tk.Label(win, text=hint, bg=c["BG"], fg=c["FG_DIM"], font=_FONT_SM, anchor="w").grid(row=i, column=2, padx=6, sticky="w")
            fields[key] = v
            if prefill and prefill.get(key):
                v.set(prefill[key])
        status = tk.Label(win, text="", bg=c["BG"], fg=c["FG_DIM"], font=_FONT_SM, anchor="w")
        status.grid(row=4, column=0, columnspan=3, padx=10, sticky="ew")
        tree = ttk.Treeview(win, columns=("score", "gruppe", "code"), show="headings", height=8)
        for k, h, w in (("score", "Treffer", 60), ("gruppe", "OTTO-Gruppe / Kategorie", 560), ("code", "Kategorie (Upload)", 200)):
            tree.heading(k, text=h)
            tree.column(k, width=w, anchor="w")
        tree.grid(row=5, column=0, columnspan=3, sticky="nsew", padx=10, pady=6)
        results = {}

        def go(_e=None):
            tree.delete(*tree.get_children())
            results.clear()
            args = {k: v.get().strip() for k, v in fields.items()}
            if not any(args.values()):
                status.config(text="Bitte mindestens Bezeichnung oder Kategorie eingeben.", fg=c["RED"])
                return
            status.config(text="sucht …", fg=c["FG_DIM"])

            def work():
                try:
                    res, err = osg.suggest(_cfg.BASE_DIR, args["title"], args["brand"], args["keywords"], args["category"]), None
                except Exception as exc:
                    res, err = None, str(exc)
                win.after(0, lambda: show(res, err))
            threading.Thread(target=work, daemon=True).start()

        def show(res, err):
            if err:
                status.config(text=err, fg=c["RED"])
                return
            for r in res:
                iid = tree.insert("", "end", values=(f"{r['score']:.2f}", r["group"], r["code"]))
                results[iid] = r
            status.config(text=f"{len(res)} Vorschläge." if res else "Keine Vorschläge.", fg=c["FG_DIM"])

        def adopt():
            sel = tree.selection()
            r = results.get(sel[0]) if sel else None
            cat = fields["category"].get().strip()
            if not r:
                messagebox.showinfo("Übernehmen", "Bitte eine Zeile markieren.", parent=win)
                return
            if not cat:
                messagebox.showinfo("Übernehmen", "Zum Übernehmen bitte oben die eigene Kategorie eintragen.", parent=win)
                return
            key = (prefill or {}).get("code") or cat
            line = f'{key};"{r["group"]}"' if ";" in r["group"] else f"{key};{r['group']}"
            res = pm.upsert_lines(_cfg.BASE_DIR, "otto", "category", [line], "Kategorievorschlag")
            ed = self._otto.editors["category"]
            ed._dirty = False
            ed.reload()
            self._otto.set_status(("✓ in die Kategorien-Liste eingetragen: " if res.get("ok") else "NICHT gespeichert: ") + line,
                                  self._C["GREEN"] if res.get("ok") else self._C["RED"])
            self._otto_map.load()
            win.destroy()

        bar = tk.Frame(win, bg=c["BG"])
        bar.grid(row=6, column=0, columnspan=3, sticky="e", padx=10, pady=(0, 8))
        _btn(bar, c, "Vorschlag holen", go, accent=True).pack(side="left", padx=4)
        _btn(bar, c, "Als Zuordnung übernehmen", adopt).pack(side="left", padx=4)
        _btn(bar, c, "Schließen", win.destroy).pack(side="left", padx=4)
        win.bind("<Return>", go)

    def _kaufland_check(self):
        """Probelauf über alle aktiven PIM-Artikel: Verstöße gegen die Kaufland-Produktdaten-Guideline (ohne API, ohne Upload)."""
        import config as _cfg
        from lib import kundenkatalog as kk
        name = "Kaufland Prüfung"
        path = os.path.join(kk.profile_dir(_cfg.BASE_DIR), kk._safe_name(name) + ".json")
        prof = kk.load_profile(path) if os.path.exists(path) else json.loads(json.dumps(kk.DEFAULT_PROFILE))
        prof.update({"name": name, "catalog_id": prof.get("catalog_id") or "KAUFLAND_TEST", "format": "kaufland",
                     "probelauf": True, "sources": "db"})
        note = ("alle aktiven Artikel aller Lieferanten" if not (prof.get("suppliers") or "").strip()
                else f"Lieferanten: {prof['suppliers']}")
        if not messagebox.askyesno(
                "Kaufland-Prüfung",
                f"Prüfung über {note} aus der Artikel-DB gegen die Kaufland-Guideline (Titel, Beschreibung, Bilder, EAN, "
                "Hersteller, Keywords). Es wird nichts hochgeladen.\n\nNur bestimmte Lieferanten: im Reiter "
                "Kundenkataloge im Profil 'Kaufland Prüfung' das Feld 'Lieferanten' füllen.\n\nStarten?"):
            return
        from lib import kundenkatalog as _kk

        def work(log):
            return _kk.generate(prof, progress_cb=log)

        def done(res, err):
            if err:
                self._kaufland.set_status(f"Fehler: {err}", self._C["RED"])
                messagebox.showerror("Kaufland-Prüfung", err)
                return
            self._kaufland.set_status(
                f"✓ Prüfung fertig: {res.get('articles', 0)} Artikel, {res.get('mapped', 0)} ohne Fehler, "
                f"{res.get('excluded', 0)} mit Fehler. Bericht im Archiv des Profils 'Kaufland Prüfung' "
                "(Reiter Kundenkataloge → Archiv öffnen).", self._C["GREEN"])
        self._kaufland.run_bg(work, done)

    def _kaufland_test(self):
        import config as _cfg
        from lib.connection_test import _test_kaufland

        def work(log):
            return _test_kaufland("kaufland_api", _cfg.CONNECTIONS.get("kaufland_api", {}))

        def done(res, err):
            if err or not res:
                self._kaufland.set_status(f"Fehler: {err}", self._C["RED"])
            else:
                self._kaufland.set_status(("✓ " if res.ok else "✗ ") + res.message,
                                          self._C["GREEN"] if res.ok else self._C["RED"])
        self._kaufland.run_bg(work, done)

    def _refresh_mapping(self):
        mp = getattr(self, "_mapping_page", None)
        if mp is not None:
            mp.load()

    def _mapping_owner(self, prefill=None, recompute=False):
        if recompute:
            self._conrad_autotest(True)
        else:
            self._conrad_suggest(prefill)

    def _conrad_suggest(self, prefill=None):
        """Fenster: zu einem Artikel (Titel/EAN/eigene Kategorie) die passende Conrad-Produktgruppe vorschlagen."""
        import config as _cfg
        from lib import conrad_suggest as cs
        c = self._C
        win = tk.Toplevel(self._parent)
        win.title("Conrad – Kategorievorschlag")
        win.configure(bg=c["BG"])
        win.geometry("900x520")
        win.columnconfigure(1, weight=1)
        win.rowconfigure(6, weight=1)
        fields = {}
        for i, (key, label, hint) in enumerate((
                ("title", "Artikelbezeichnung", "z. B. Briefumschlag DIN lang 100 Stück haftklebend"),
                ("ean", "EAN (optional)", "fragt Conrads Katalog: in welcher Gruppe steht der Artikel dort schon?"),
                ("brand", "Marke (optional)", ""),
                ("keywords", "Schlagwörter (optional)", "Komma-getrennt, z. B. Briefumschlag, Kuvert"),
                ("category", "Eigene Kategorie (optional)", "z. B. Versandmittel / Briefumschläge"))):
            tk.Label(win, text=label, bg=c["BG"], fg=c["FG"], font=_FONT_SM, anchor="w").grid(row=i, column=0, padx=10, pady=3, sticky="w")
            v = tk.StringVar()
            e = tk.Entry(win, textvariable=v, bg=c["BG3"], fg=c.get("FG_INPUT", c["FG"]),
                         insertbackground=c.get("FG_INPUT", c["FG"]), relief="flat", bd=3, font=_FONT)
            e.grid(row=i, column=1, padx=6, pady=3, sticky="ew")
            tk.Label(win, text=hint, bg=c["BG"], fg=c["FG_DIM"], font=_FONT_SM, anchor="w").grid(row=i, column=2, padx=6, sticky="w")
            fields[key] = v
            if prefill and prefill.get(key):
                v.set(prefill[key])
        status = tk.Label(win, text="", bg=c["BG"], fg=c["FG_DIM"], font=_FONT_SM, anchor="w")
        status.grid(row=5, column=0, columnspan=3, padx=10, sticky="ew")
        tree = ttk.Treeview(win, columns=("quelle", "score", "gruppe", "code"), show="headings", height=8)
        for k, h, w in (("quelle", "Quelle", 170), ("score", "Treffer", 60), ("gruppe", "Conrad-Produktgruppe", 520), ("code", "Code", 90)):
            tree.heading(k, text=h)
            tree.column(k, width=w, anchor="w")
        tree.grid(row=6, column=0, columnspan=3, sticky="nsew", padx=10, pady=6)
        results = {}

        def go(_e=None):
            tree.delete(*tree.get_children())
            results.clear()
            args = {k: v.get().strip() for k, v in fields.items()}
            if not any(args.values()):
                status.config(text="Bitte mindestens Bezeichnung, EAN oder Kategorie eingeben.", fg=c["RED"])
                return
            status.config(text="sucht …", fg=c["FG_DIM"])

            def work():
                try:
                    res, err = cs.suggest(_cfg.BASE_DIR, _cfg.CONNECTIONS.get("conrad_mirakl", {}), args["title"],
                                          args["brand"], args["keywords"], args["category"], args["ean"]), None
                except Exception as exc:
                    res, err = None, str(exc)
                win.after(0, lambda: show(res, err))
            threading.Thread(target=work, daemon=True).start()

        def show(res, err):
            if err:
                status.config(text=err, fg=c["RED"])
                return
            for r in res:
                iid = tree.insert("", "end", values=(r["source"], f"{r['score']:.2f}" if r["score"] else "", r["group"] or r["note"], r["code"]))
                results[iid] = r
            status.config(text=f"{len(res)} Vorschläge – die Zeile mit 'Conrad-Katalog' ist am verlässlichsten."
                          if res else "Keine Vorschläge.", fg=c["FG_DIM"])

        def adopt():
            sel = tree.selection()
            r = results.get(sel[0]) if sel else None
            cat = fields["category"].get().strip()
            if not r or not r["group"]:
                messagebox.showinfo("Übernehmen", "Bitte eine Zeile mit Produktgruppe markieren.", parent=win)
                return
            if not cat:
                messagebox.showinfo("Übernehmen", "Zum Übernehmen bitte oben die eigene Kategorie eintragen "
                                    "(Name oder Code Ihrer Kategorie).", parent=win)
                return
            key = (prefill or {}).get("code") or cat                     # aus der Vorschlags-Tabelle: exakter Code
            line = f'{key};"{r["group"]}"' if ";" in r["group"] else f"{key};{r['group']}"
            res = pm.upsert_lines(_cfg.BASE_DIR, "conrad", "category", [line], "Kategorievorschlag")
            ed = self._conrad.editors["category"]
            ed._dirty = False
            ed.reload()
            self._conrad.set_status(("✓ in die Kategorien-Liste eingetragen: " if res.get("ok") else "NICHT gespeichert: ") + line,
                                    self._C["GREEN"] if res.get("ok") else self._C["RED"])
            self._refresh_mapping()
            win.destroy()

        bar = tk.Frame(win, bg=c["BG"])
        bar.grid(row=7, column=0, columnspan=3, sticky="e", padx=10, pady=(0, 8))
        _btn(bar, c, "Vorschlag holen", go, accent=True).pack(side="left", padx=4)
        _btn(bar, c, "Als Zuordnung übernehmen", adopt).pack(side="left", padx=4)
        _btn(bar, c, "Schließen", win.destroy).pack(side="left", padx=4)
        win.bind("<Return>", go)

    def _conrad_candidates(self):
        """Artikel, die Conrad per EAN schon kennt und die wir sofort exportieren könnten → Excel für den Vertrieb."""
        import glob
        import config as _cfg
        from lib import kundenkatalog as kk
        name = "Conrad Automatik-Test"
        path = os.path.join(kk.profile_dir(_cfg.BASE_DIR), kk._safe_name(name) + ".json")
        prof = kk.load_profile(path) if os.path.exists(path) else json.loads(json.dumps(kk.DEFAULT_PROFILE))
        prof.update({"name": name, "catalog_id": prof.get("catalog_id") or "CONRAD_TEST", "format": "conrad",
                     "probelauf": True, "sources": "db", "only_mapping": False, "candidates": True})
        if not messagebox.askyesno(
                "Kandidatenliste",
                "Alle aktiven PIM-Artikel mit EAN werden bei Conrad nachgeschlagen (nur lesen, je Lauf höchstens "
                "400 Abfragen à 50 EANs; Ergebnisse werden gemerkt, weitere Läufe holen den Rest).\n\n"
                "Danach entsteht eine Excel-Liste: Artikel, die Conrad schon führt und die wir ohne Lücken liefern "
                "könnten.\n\nStarten?"):
            return
        from lib import kundenkatalog as _kk

        def work(log):
            try:
                return _kk.generate(prof, progress_cb=log)
            finally:
                prof["candidates"] = False                        # Profil nicht dauerhaft im Kandidatenmodus lassen
                try:
                    _kk.save_profile(_cfg.BASE_DIR, prof)
                except Exception:
                    pass

        def done(res, err):
            if err:
                self._conrad.set_status(f"Fehler: {err}", self._C["RED"])
                messagebox.showerror("Kandidatenliste", err)
                return
            f = (res or {}).get("candidates_file") or ""
            self._conrad.set_status(f"✓ Kandidatenliste fertig: {os.path.basename(f)} – "
                                    f"{(res or {}).get('mapped', 0)} sofort exportierbar.", self._C["GREEN"])
            if f:
                self._open_file(f)
        self._conrad.run_bg(work, done)

    def _conrad_autotest(self, only_mapping=False):
        """Probelauf über ALLE aktiven PIM-Artikel (ohne Kundenliste/Preisliste): erzeugt die Automatik-Berichte."""
        import config as _cfg
        from lib import kundenkatalog as kk
        name = "Conrad Automatik-Test"
        path = os.path.join(kk.profile_dir(_cfg.BASE_DIR), kk._safe_name(name) + ".json")
        prof = kk.load_profile(path) if os.path.exists(path) else json.loads(json.dumps(kk.DEFAULT_PROFILE))
        prof.update({"name": name, "catalog_id": prof.get("catalog_id") or "CONRAD_TEST", "format": "conrad",
                     "probelauf": True, "sources": "db", "only_mapping": bool(only_mapping)})
        note = ("alle aktiven Artikel aller Lieferanten" if not (prof.get("suppliers") or "").strip()
                else f"Lieferanten: {prof['suppliers']}")
        if not messagebox.askyesno(
                "Automatik testen",
                f"Probelauf über {note} aus der Artikel-DB (Preis = Platzhalter, keine Importdatei).\n\n"
                "Das kann bei vielen Artikeln einige Minuten dauern. Fortschritt im Hauptlog.\n"
                "Nur bestimmte Lieferanten: im Reiter Kundenkataloge im Profil 'Conrad Automatik-Test' "
                "das Feld 'Lieferanten' füllen.\n\nStarten?"):
            return

        def work(log):
            return kk.generate(prof, progress_cb=log)

        def done(res, err):
            if err:
                self._conrad.set_status(f"Fehler: {err}", self._C["RED"])
                messagebox.showerror("Automatik-Test", err)
                return
            self._refresh_mapping()
            self._conrad.set_status(
                f"✓ Automatik-Test fertig: {res.get('articles', 0)} Artikel geprüft. Berichte in channels\\ "
                "(conrad_auto_mapping / _merkmale / _werte). Im Reiter Kategorien/Merkmale/Merkmalwerte "
                "'Neu laden' und 'Automatik-Vorschläge einfügen'.", self._C["GREEN"])
        self._conrad.run_bg(work, done)

    def _conrad_review_export(self):
        import config as _cfg
        from lib import portal_review as pr
        try:
            res = pr.export_review(_cfg.BASE_DIR)
        except Exception as exc:
            messagebox.showerror("Prüfliste", str(exc))
            return
        self._conrad.set_status(
            f"✓ Prüfliste erzeugt: {res['rows']} Kategorien ({res['articles']} Artikel, von {res['unsure_total']} "
            f"unsicheren) – {res['path']}", self._C["GREEN"])
        self._open_file(res["path"])

    def _conrad_review_import(self):
        from tkinter import filedialog
        import config as _cfg
        from lib import portal_review as pr
        path = filedialog.askopenfilename(title="Ausgefüllte Prüfliste wählen",
                                          filetypes=[("Excel", "*.xlsx"), ("Alle Dateien", "*.*")])
        if not path:
            return
        try:
            res = pr.import_review(_cfg.BASE_DIR, path)
        except Exception as exc:
            messagebox.showerror("Prüfliste", str(exc))
            return
        msg = (f"{len(res['lines'])} Entscheidungen gefunden:\n  {res['ok']} übernommen aus Auswahl, "
               f"{res['own']} eigene Gruppe, {res['excluded']} 'nicht bei Conrad', {res['skipped']} leer\n")
        if res["problems"]:
            msg += f"\n{len(res['problems'])} Zeilen mit Problem (werden NICHT übernommen):\n" + "\n".join(
                f"  Zeile {n}: {t}" for n, t in res["problems"][:10])
        if not res["lines"]:
            messagebox.showinfo("Prüfliste", msg + "\nNichts zu übernehmen.")
            return
        if not messagebox.askyesno("Prüfliste importieren", msg + "\n\nIn die Kategorien-Liste eintragen?"):
            return
        out = pr.apply_import(_cfg.BASE_DIR, res)
        ed = self._conrad.editors["category"]
        ed._dirty = False
        ed.reload()
        self._conrad.set_status(f"✓ {len(res['lines'])} Entscheidungen in die Kategorien-Liste übernommen "
                                f"({out.get('rows', '?')} Einträge gesamt).", self._C["GREEN"])

    def _conrad_presets(self):
        import config as _cfg
        try:
            path = pm.export_presets(_cfg.BASE_DIR, "conrad")
        except Exception as exc:
            messagebox.showerror("Voreinstellungen", str(exc))
            return
        self._conrad.set_status(f"✓ Voreinstellungen exportiert: {path}", self._C["GREEN"])
        self._open_file(path)

    def _open_file(self, path: str):
        try:
            os.startfile(path)                                  # Windows
        except AttributeError:
            subprocess.Popen(["xdg-open", path])

    def _conrad_report(self):
        import config as _cfg
        path = pm.latest_report(_cfg.BASE_DIR, "conrad_auto_mapping.csv")
        if not path:
            messagebox.showinfo("Prüfbericht", "Noch kein Prüfbericht – erst einen Probelauf mit einem "
                                "Conrad-Kundenkatalog starten.")
            return
        self._open_file(path)
