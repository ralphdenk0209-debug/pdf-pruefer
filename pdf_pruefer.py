# -*- coding: utf-8 -*-
"""
PDF-Prüfer
==========
Liest die Tabelle(n) einer PDF-Datei, prüft jede Zeile gegen die Regeln aus
"einstellungen.ini", markiert unplausible Werte rot in einer Kopie der PDF und
öffnet einen E-Mail-Entwurf mit den Abweichungen. Gesendet wird nichts:
das macht der Mensch selbst.

Start mit Fenster:   python pdf_pruefer.py
Ohne Fenster (Test): python pdf_pruefer.py --datei "X.pdf" --ohne-fenster [--kein-entwurf]
Spalten anzeigen:    python pdf_pruefer.py --datei "X.pdf" --spalten
"""
import ast
import configparser
import datetime as dt
import json
import operator
import os
import re
import subprocess
import sys
import tempfile
import traceback
import urllib.parse
from email.message import EmailMessage
from pathlib import Path

try:
    import pymupdf  # PyMuPDF
except ImportError:  # ältere Versionen
    import fitz as pymupdf

# Als .exe (PyInstaller) liegt alles neben der .exe, sonst neben dieser Datei
HIER = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
EINSTELLUNGEN = HIER / "einstellungen.ini"
MERKER = Path.home() / ".pdf_pruefer_zuletzt.json"
LOG = Path.home() / "pdf_pruefer_fehler.log"
ERGEBNIS_ORDNER = "geprüft"
ENDUNG_GEPRUEFT = " – geprüft"


# --------------------------------------------------------------------------
# Einstellungen
# --------------------------------------------------------------------------
class Einstellungen:
    def __init__(self, pfad=EINSTELLUNGEN):
        cp = configparser.ConfigParser(interpolation=None, delimiters=("=",),
                                       comment_prefixes=("#", ";"), inline_comment_prefixes=None)
        cp.optionxform = str  # Groß/Klein behalten
        try:
            inhalt = Path(pfad).read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:  # mit dem Windows-Editor als ANSI gespeichert
            inhalt = Path(pfad).read_text(encoding="cp1252")
        except FileNotFoundError:
            inhalt = ""
        cp.read_string(inhalt)
        a = cp["Allgemein"] if cp.has_section("Allgemein") else {}
        e = cp["E-Mail"] if cp.has_section("E-Mail") else {}
        self.ordner = (a.get("ordner", "") or "").strip()
        self.toleranz = zahl(a.get("toleranz", "0,01")) or 0.0
        self.sofort_pruefen = ja(a.get("sofort_neueste_pruefen", "nein"))
        self.empfaenger = (e.get("empfaenger", "") or "").strip()
        self.kopie = (e.get("kopie", "") or "").strip()
        self.betreff = e.get("betreff", "Prüfung {datei}: {anzahl} Auffälligkeiten")
        self.anrede = e.get("anrede", "Hallo,")
        self.einleitung = e.get("einleitung", "bei der Prüfung der Datei „{datei}“ sind mir folgende Werte aufgefallen:")
        self.schluss = e.get("schluss", "Bitte prüfen und korrigieren.\\n\\nViele Grüße\\nSandra")
        self.programm = (e.get("programm", "automatisch") or "automatisch").strip().lower()
        self.automatisch = ja(e.get("entwurf_automatisch", "ja"))
        self.anhang = ja(e.get("markierte_pdf_anhaengen", "ja"))
        l = cp["Lieferant"] if cp.has_section("Lieferant") else {}
        self.ausz_spalte = (l.get("auszahlung_spalte", "Auszahlung") or "").strip()
        g = (l.get("auszahlung_grenze", "") or "").strip()
        self.ausz_grenze = zahl(g) if g else None
        f = (l.get("unplausibel_ab_faktor", "3") or "").strip()
        self.ausz_faktor = zahl(f) if f else None
        self.stoppwort = (l.get("tabelle_endet_bei", "Durchschnittswerte") or "").strip()
        self.ausschliessen = [x.strip() for x in re.split(r"[;,]", l.get("ausschliessen", "") or "") if x.strip()]
        self.regeln = []
        self.regel_fehler = []
        if cp.has_section("Regeln"):
            for name, text in cp["Regeln"].items():
                try:
                    self.regeln.append(Regel(name.strip(), text.strip()))
                except Exception as ex:  # Regel kaputt geschrieben
                    self.regel_fehler.append(f"Regel „{name.strip()}“ ist nicht lesbar: {ex}")


def ja(s):
    return str(s).strip().lower() in ("ja", "j", "yes", "true", "1", "an")


def text(s):
    """Platzhalter \\n in Einstellungen zu echten Zeilenumbrüchen."""
    return (s or "").replace("\\n", "\n")


# --------------------------------------------------------------------------
# Zahlen
# --------------------------------------------------------------------------
def zahl(s):
    """'1.234,56 €' -> 1234.56 ; '120,00-' -> -120.0 ; '(5,00)' -> -5.0 ; leer -> None"""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    t = str(s).strip().replace(" ", " ").replace("−", "-")
    t = re.sub(r"(EUR|€|%|\s)", "", t, flags=re.I)
    if not t or t in ("-", "–", "—", "--"):
        return None
    neg = False
    if t.startswith("(") and t.endswith(")"):
        neg, t = True, t[1:-1]
    if t.endswith("-"):
        neg, t = True, t[:-1]
    if t.startswith("-"):
        neg, t = not neg, t[1:]
    t = t.lstrip("+")
    if "," in t and "." in t:
        if t.rfind(",") > t.rfind("."):
            t = t.replace(".", "").replace(",", ".")   # 1.234,56
        else:
            t = t.replace(",", "")                     # 1,234.56
    elif "," in t:
        t = t.replace(",", ".")                        # 12,50
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", t):
        t = t.replace(".", "")                         # 1.234 (Tausender)
    if not re.fullmatch(r"\d+(\.\d+)?|\.\d+", t):
        return None
    w = float(t)
    return -w if neg else w


def fmt(x):
    if x is None:
        return "–"
    s = f"{x:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


# --------------------------------------------------------------------------
# Regeln:  Name = [Spalte] = [Spalte A] + [Spalte B]
# --------------------------------------------------------------------------
_RECHNEN = {ast.Add: operator.add, ast.Sub: operator.sub,
            ast.Mult: operator.mul, ast.Div: operator.truediv}
_VERGL = {ast.Eq: "=", ast.NotEq: "≠", ast.Lt: "<", ast.LtE: "≤", ast.Gt: ">", ast.GtE: "≥"}
_FUNK = {"abs": abs, "round": round, "runden": round, "min": min, "max": max}


class Regel:
    def __init__(self, name, roh):
        self.name, self.roh = name, roh
        self.spalten = []  # Spaltennamen wie in der Regel geschrieben

        def ersetze(m):
            sp = m.group(1).strip()
            if norm(sp) not in [norm(x) for x in self.spalten]:
                self.spalten.append(sp)
            return f"v{[norm(x) for x in self.spalten].index(norm(sp))}"

        ausdruck = re.sub(r"\[([^\]]+)\]", ersetze, roh)
        ausdruck = (ausdruck.replace("≤", "<=").replace("≥", ">=").replace("≠", "!=")
                    .replace("<>", "!=").replace("×", "*").replace(":", "/"))
        ausdruck = re.sub(r"(\d),(\d)", r"\1.\2", ausdruck)           # 0,19 -> 0.19
        ausdruck = re.sub(r"(?<![<>=!])=(?!=)", "==", ausdruck)       # = -> ==
        baum = ast.parse(ausdruck, mode="eval").body
        if not (isinstance(baum, ast.Compare) and len(baum.ops) == 1 and type(baum.ops[0]) in _VERGL):
            raise ValueError("eine Regel braucht genau einen Vergleich (=, <, >, <=, >=, <>)")
        self._pruefe_baum(baum)
        if not self.spalten:
            raise ValueError("keine Spalte in [eckigen Klammern] angegeben")
        self.baum = baum
        self.links_text = self._lesbar(baum.left)
        self.rechts_text = self._lesbar(baum.comparators[0])
        self.zeichen = _VERGL[type(baum.ops[0])]

    def _pruefe_baum(self, k):
        erlaubt = (ast.Compare, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Call,
                   ast.Load, ast.USub, ast.UAdd, *(_RECHNEN.keys()), *(_VERGL.keys()))
        for n in ast.walk(k):
            if not isinstance(n, erlaubt):
                raise ValueError(f"nicht erlaubt: {type(n).__name__}")
            if isinstance(n, ast.Name) and not (re.fullmatch(r"v\d+", n.id) or n.id in _FUNK):
                raise ValueError(f"unbekannt: {n.id} (Spalten bitte in [eckige Klammern])")
            if isinstance(n, ast.Call) and not (isinstance(n.func, ast.Name) and n.func.id in _FUNK):
                raise ValueError("nur abs, runden, min, max erlaubt")

    def _lesbar(self, k):
        t = ast.unparse(k)
        t = re.sub(r"\bv(\d+)\b", lambda m: self.spalten[int(m.group(1))], t).replace("round", "runden")
        return re.sub(r"\b(\d+)\.(\d+)\b", r"\1,\2", t)

    def _wert(self, k, v):
        if isinstance(k, ast.Constant):
            return float(k.value)
        if isinstance(k, ast.Name):
            return v[int(k.id[1:])]
        if isinstance(k, ast.UnaryOp):
            w = self._wert(k.operand, v)
            return -w if isinstance(k.op, ast.USub) else w
        if isinstance(k, ast.BinOp):
            return _RECHNEN[type(k.op)](self._wert(k.left, v), self._wert(k.right, v))
        if isinstance(k, ast.Call):
            args = [self._wert(a, v) for a in k.args]
            f = _FUNK[k.func.id]
            if f is round and len(args) == 2:
                return round(args[0], int(args[1]))
            return f(*args)
        raise ValueError("unbekannter Ausdruck")

    def pruefe(self, werte, tol):
        """werte: Liste float in Reihenfolge self.spalten. Gibt (ok, links, rechts) zurück."""
        l = self._wert(self.baum.left, werte)
        r = self._wert(self.baum.comparators[0], werte)
        op = type(self.baum.ops[0])
        ok = {ast.Eq: abs(l - r) <= tol + 1e-9, ast.NotEq: abs(l - r) > tol,
              ast.Lt: l < r, ast.LtE: l <= r + tol, ast.Gt: l > r, ast.GtE: l >= r - tol}[op]
        return ok, l, r


# --------------------------------------------------------------------------
# PDF lesen
# --------------------------------------------------------------------------
def schluessel(s):
    """Spaltenname zum Vergleichen: nur Buchstaben/Ziffern, klein ('QU-St.' -> 'qust')."""
    return re.sub(r"[^0-9a-zäöüß]", "", str(s or "").lower())


def spalte_finden(kopf, name):
    """Index der Spalte: erst genau, dann 'Kopf beginnt mit Name' (z. B. Rohstoff Preis €/100kg)."""
    k = [schluessel(x) for x in kopf]
    n = schluessel(name)
    if n in k:
        return k.index(n)
    treffer = [i for i, x in enumerate(k) if n and x.startswith(n)]
    return treffer[0] if len(treffer) == 1 else None


def _generisch(namen):
    """Kopfzeile von PyMuPDF erfunden (Col1 …) oder nur Zahlen -> Fortsetzung einer Tabelle."""
    return all(re.fullmatch(r"col\d+", norm(n)) or zahl(n) is not None or not norm(n) for n in namen)


def _textzeilen(seite):
    zeilen, hoch = [], []
    for b in seite.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            t = "".join(s["text"] for s in l["spans"]).strip()
            if not t:
                continue
            if abs(l["dir"][0]) < 0.5:
                hoch.append({"text": t, "r": pymupdf.Rect(l["bbox"]), "auf": l["dir"][1] < 0,
                             "h": max((s["size"] for s in l["spans"]), default=6)})
            else:
                zeilen.append({"text": t, "r": pymupdf.Rect(l["bbox"]), "quer": False})
    # hochkant: Stücke genau übereinander (z. B. einzeln gesetzte Buchstaben) zu Zeilen verbinden
    gruppen = []
    for t in sorted(hoch, key=lambda t: t["r"].x0 + t["r"].x1):
        cx, br = (t["r"].x0 + t["r"].x1) / 2, t["r"].width or t["h"]
        g = next((g for g in gruppen if abs(g["cx"] - cx) < 0.3 * br
                  and t["r"].y0 - g["r"].y1 < 0.6 * t["h"] and g["r"].y0 - t["r"].y1 < 0.6 * t["h"]), None)
        if g:
            g["teile"].append(t); g["r"] |= t["r"]
        else:
            gruppen.append({"cx": cx, "r": pymupdf.Rect(t["r"]), "teile": [t]})
    for g in gruppen:
        tl = sorted(g["teile"], key=lambda t: -t["r"].y1 if t["auf"] else t["r"].y0)
        text = ""
        for k, t in enumerate(tl):
            if k:
                gap = (tl[k - 1]["r"].y0 - t["r"].y1) if t["auf"] else (t["r"].y0 - tl[k - 1]["r"].y1)
                text += " " if gap > 0.15 * t["h"] else ""
            text += t["text"]
        zeilen.append({"text": re.sub(r"\s+", " ", text).strip(), "r": g["r"], "quer": True})
    return zeilen


def _seite_nach_position(seite, einst):
    """Für Tabellen ohne Gitterlinien mit hochkant gedruckten Spaltenköpfen
    (z. B. Rohstoffabrechnung). Spalten werden über die Lage der Köpfe erkannt."""
    zeilen = _textzeilen(seite)
    hoch = [z for z in zeilen if z["quer"]]
    if len(hoch) < 3:
        return None
    oben, unten = min(z["r"].y0 for z in hoch), max(z["r"].y1 for z in hoch)

    # Ende der Tabelle: erste Zeile mit dem Stoppwort (z. B. „Durchschnittswerte“)
    ende = seite.rect.y1
    if einst.stoppwort:
        st = [z["r"].y0 for z in zeilen if not z["quer"] and z["r"].y0 > unten
              and schluessel(einst.stoppwort) in schluessel(z["text"])]
        if st:
            ende = min(st)

    # Wörter unter den Köpfen nach Höhe zu Zeilen bündeln
    woerter = [w for w in seite.get_text("words") if w[1] >= unten - 1 and w[3] <= ende + 1]
    woerter = [w for w in woerter if (w[3] - w[1]) <= (w[2] - w[0]) * 3 or len(w[4]) <= 2]
    woerter.sort(key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    reihen = []
    for w in woerter:
        ym, h = (w[1] + w[3]) / 2, w[3] - w[1]
        if reihen and abs(ym - reihen[-1]["ym"]) < h * 0.5:
            reihen[-1]["w"].append(w)
        else:
            reihen.append({"ym": ym, "w": [w]})

    # nur Zeilen, die links mit einer Nummer (E-Nr.) beginnen, sind Lieferungen
    reihen = [r for r in reihen if re.match(r"\d{4,}$", min(r["w"], key=lambda w: w[0])[4])]
    gruppen = _wertgruppen(reihen)

    def gruppe_bei(x):
        return next((k for k, g in enumerate(gruppen) if g["x0"] - 1 <= x <= g["x1"] + 1), -1)

    # Spaltenköpfe hochkant: zwei Zeilen gehören nur dann zu einem Kopf (z. B. „E-Nr./ Ihre Nr.“),
    # wenn sie dicht nebeneinander stehen UND darunter dieselbe Werte-Spalte steht.
    spalten = []
    for z in sorted(hoch, key=lambda z: z["r"].x0 + z["r"].x1):
        cx, br = (z["r"].x0 + z["r"].x1) / 2, z["r"].width
        g = gruppe_bei(cx)
        s = spalten[-1] if spalten else None
        if s and s["hoch"] and abs(cx - s["letzt"]) < 1.4 * br and g >= 0 and g == s["g"]:
            s["text"] += " " + z["text"]; s["r"] |= z["r"]; s["letzt"] = cx
        else:
            spalten.append({"text": z["text"], "r": pymupdf.Rect(z["r"]), "hoch": True, "g": g, "letzt": cx})
    # Oberkante des Kopfbereichs: lange waagrechte Linie über den Köpfen (sonst etwas Abstand)
    linien = [it[1].y for d in seite.get_drawings() for it in d["items"]
              if it[0] == "l" and abs(it[1].y - it[2].y) < 0.5 and abs(it[2].x - it[1].x) > seite.rect.width * 0.4]
    linien += [d["rect"].y0 for d in seite.get_drawings()
               if d["rect"].height < 2.5 and d["rect"].width > seite.rect.width * 0.4]
    ueber = [y for y in linien if oben - 90 < y <= oben + 1]
    kopf_oben = max(ueber) if ueber else oben - 30
    waag = [z for z in zeilen if not z["quer"] and z["r"].y0 >= kopf_oben - 1 and z["r"].y1 <= unten + 1]
    for z in sorted(waag, key=lambda z: z["r"].y0):
        cx = (z["r"].x0 + z["r"].x1) / 2
        s = next((s for s in spalten if not s["hoch"] and s["r"].x0 - 2 <= cx <= s["r"].x1 + 2), None)
        if s:
            s["text"] += " " + z["text"]; s["r"] |= z["r"]
        else:
            spalten.append({"text": z["text"], "r": pymupdf.Rect(z["r"]), "hoch": False})
    for s in spalten:
        s["cx"] = (s["r"].x0 + s["r"].x1) / 2
    spalten.sort(key=lambda s: s["cx"])
    kopf = [s["text"] for s in spalten]
    spalte_von = _datenspalten(gruppen, spalten)
    daten = []
    for r in reihen:
        zellen, boxen = [""] * len(kopf), [None] * len(kopf)
        for w in sorted(r["w"], key=lambda w: w[0]):
            i = spalte_von(w)
            zellen[i] = (zellen[i] + " " + w[4]).strip()
            boxen[i] = pymupdf.Rect(w[:4]) if boxen[i] is None else boxen[i] | pymupdf.Rect(w[:4])
        daten.append({"nr": len(daten) + 1, "zellen": zellen, "boxen": [tuple(b) if b else None for b in boxen]})

    # Lieferant: Zeilen über der Tabelle, die mit einer Nummer beginnen
    kopfzeilen = sorted([z for z in zeilen if not z["quer"] and z["r"].y1 < oben
                         and re.match(r"\d{5,}\s+\S", z["text"])], key=lambda z: z["r"].y0)
    lieferant = re.sub(r"\s{2,}", "  ", kopfzeilen[0]["text"]) if kopfzeilen else ""
    produkt = kopfzeilen[1]["text"] if len(kopfzeilen) > 1 else ""

    # Gedruckte Gesamt-Auszahlung: Zahl direkt unter dem zweiten „Auszahlung“ (unter der Tabelle)
    gesamt = None
    if einst.ausz_spalte:
        for lab in [z for z in zeilen if not z["quer"] and z["r"].y0 >= ende - 2
                    and schluessel(z["text"]) == schluessel(einst.ausz_spalte)]:
            kand = [z for z in zeilen if not z["quer"] and zahl(z["text"]) is not None
                    and lab["r"].y1 - 2 <= z["r"].y0 <= lab["r"].y1 + 30
                    and z["r"].x1 > lab["r"].x0 - 25 and z["r"].x0 < lab["r"].x1 + 25]
            if kand:
                # nächste Zeile unter dem Wort, darin der Wert, der am genauesten darunter steht
                y = min(z["r"].y0 for z in kand)
                lx = (lab["r"].x0 + lab["r"].x1) / 2
                b = min((z for z in kand if z["r"].y0 <= y + 2), key=lambda z: abs((z["r"].x0 + z["r"].x1) / 2 - lx))
                gesamt = {"wert": zahl(b["text"]), "box": tuple(b["r"])}
                break
    return {"seite": seite.number + 1, "kopf": kopf, "zeilen": daten,
            "lieferant": lieferant, "produkt": produkt, "gesamt": gesamt,
            "kopfzeilen": [z["text"] for z in zeilen if not z["quer"] and z["r"].y1 < oben]}


EINHEIT = re.compile(r"^(€|%|EUR)$", re.I)


def _wertgruppen(reihen):
    """Werte, die über alle Zeilen untereinander stehen (sich waagrecht überlappen), bilden eine Datenspalte."""
    ws = sorted((w for r in reihen for w in r["w"] if not EINHEIT.match(w[4])), key=lambda w: w[0])
    gruppen = []
    for w in ws:
        if gruppen and w[0] <= gruppen[-1]["x1"] - 0.3:
            gruppen[-1]["x1"] = max(gruppen[-1]["x1"], w[2])
        else:
            gruppen.append({"x0": w[0], "x1": w[2]})
    return gruppen


def _datenspalten(gruppen, spalten):
    """Ordnet jede Datenspalte einem Kopf zu: Reihenfolge bleibt, Kopf und Werte sollen sich
    waagrecht überdecken. Kein pauschaler Versatz, damit nichts um ganze Spalten springt."""
    n, m = len(gruppen), len(spalten)
    mg = [(g["x0"] + g["x1"]) / 2 for g in gruppen]
    zuordnung = None
    if n and m:
        # Stehen die Werte alle etwas versetzt zu den Köpfen (z. B. rechtsbündig), diesen Versatz
        # schätzen: Median der Abstände zum nächsten Kopf, höchstens eine halbe Spaltenbreite.
        def med(a):
            a = sorted(a)
            return a[len(a) // 2] if a else 0.0
        ab = [x - min((s["cx"] for s in spalten), key=lambda c: abs(c - x)) for x in mg]
        teil = med([spalten[j + 1]["cx"] - spalten[j]["cx"] for j in range(m - 1)
                    if spalten[j + 1]["cx"] - spalten[j]["cx"] > 0.5])
        vs = max(-0.45 * teil, min(0.45 * teil, med(ab)))

        def c(i, j):
            r, g = spalten[j]["r"], gruppen[i]
            return max(0.0, r.x0 - (g["x1"] - vs), (g["x0"] - vs) - r.x1) + 0.05 * abs(mg[i] - vs - spalten[j]["cx"])
        TEILEN = 4.0  # Strafe, wenn sich zwei Datenspalten einen Kopf teilen müssen
        D = [[c(0, j) for j in range(m)]]
        V = [[-1] * m]
        for i in range(1, n):
            d, v = [0.0] * m, [-1] * m
            best, bj = float("inf"), -1
            for j in range(m):
                w, wj = best, bj
                if D[i - 1][j] + TEILEN < w:
                    w, wj = D[i - 1][j] + TEILEN, j
                d[j], v[j] = w + c(i, j), wj
                if D[i - 1][j] < best:
                    best, bj = D[i - 1][j], j
            D.append(d); V.append(v)
        zuordnung = [0] * n
        j = min(range(m), key=lambda k: D[n - 1][k])
        for i in range(n - 1, -1, -1):
            zuordnung[i] = j; j = V[i][j]

    def spalte_von(w):
        wx = (w[0] + w[2]) / 2
        if zuordnung is None:
            return min(range(m), key=lambda k: abs(spalten[k]["cx"] - wx))
        if EINHEIT.match(w[4]):  # „€“ gehört zur Spalte links davon
            links = [k for k, g in enumerate(gruppen) if g["x1"] <= w[0] + 0.5]
            k = links[-1] if links else 0
        else:
            k = next((k for k, g in enumerate(gruppen) if g["x0"] - 0.5 <= wx <= g["x1"] + 0.5),
                     min(range(n), key=lambda k: abs(mg[k] - wx)))
        return zuordnung[k]
    return spalte_von


def _seite_mit_gitter(seite, letzter_kopf):
    """Normale Tabellen mit Linien (PyMuPDF find_tables)."""
    ergebnis = []
    try:
        gefunden = seite.find_tables()
    except Exception:
        return ergebnis, letzter_kopf
    for tab in gefunden.tables:
        daten = tab.extract()
        boxen = [r.cells for r in tab.rows]
        namen = [n or "" for n in tab.header.names]
        erste_daten = 0 if tab.header.external else 1
        if _generisch(namen) and letzter_kopf and len(letzter_kopf) == len(namen):
            kopf, erste_daten = letzter_kopf, 0      # Fortsetzung von voriger Seite
        else:
            kopf = namen
        letzter_kopf = kopf
        zeilen = []
        for i in range(erste_daten, len(daten)):
            zellen = [(z or "").strip() for z in daten[i]]
            if not any(zellen) or [norm(z) for z in zellen] == [norm(k) for k in kopf]:
                continue
            zeilen.append({"nr": len(zeilen) + 1, "zellen": zellen,
                           "boxen": boxen[i] if i < len(boxen) else [None] * len(zellen)})
        ergebnis.append({"seite": seite.number + 1, "kopf": kopf, "zeilen": zeilen,
                         "lieferant": "", "produkt": "", "gesamt": None})
    return ergebnis, letzter_kopf


def tabellen_lesen(doc, einst):
    tabellen, letzter_kopf = [], None
    for seite in doc:
        t = _seite_nach_position(seite, einst)
        if t and t["zeilen"]:
            tabellen.append(t)
        else:
            neu, letzter_kopf = _seite_mit_gitter(seite, letzter_kopf)
            tabellen += neu
    return tabellen


def bezeichnung(kopf, zellen):
    """Name der Zeile: erste Zelle (z. B. E-Nr.), dazu der Tag, falls es die Spalte gibt."""
    name = re.sub(r"\s+", " ", zellen[0] if zellen else "")[:40]
    if not name or zahl(name) is not None and not re.fullmatch(r"\d{4,}", name):
        for z in zellen:
            if z and zahl(z) is None:
                name = re.sub(r"\s+", " ", z)[:40]
                break
    t = spalte_finden(kopf, "Tag")
    if t is not None and t < len(zellen) and zellen[t]:
        name += f", Tag {zellen[t]}"
    return name


# --------------------------------------------------------------------------
# Prüfen
# --------------------------------------------------------------------------
def pruefen(pdf_pfad, einst):
    pdf_pfad = Path(pdf_pfad)
    doc = pymupdf.open(pdf_pfad)
    tabellen = tabellen_lesen(doc, einst)
    # Ausgeschlossene Lieferanten herausnehmen (Folgeseiten ohne Kopf gehören zum Lieferanten davor)
    def passt(text):
        return any(re.match(re.escape(a) + r"(\s|$)", text.strip()) if a.isdigit()
                   else schluessel(a) in schluessel(text) for a in einst.ausschliessen)
    ausgelassen, raus, bleiben = {}, False, []
    for t in tabellen:
        if t.get("lieferant"):
            raus = any(passt(k) for k in t.get("kopfzeilen", []))
        if raus:
            n = re.sub(r"\s+", " ", re.sub(r"^Seite \d+ – ", "", gruppe(t)))
            ausgelassen[n] = ausgelassen.get(n, 0) + 1
        else:
            bleiben.append(t)
    tabellen = bleiben
    abweichungen, hinweise = [], list(einst.regel_fehler)
    if not tabellen:
        hinweise.append("In der PDF wurde keine Tabelle erkannt. (Ist es ein Scan? Dann geht es nur mit Texterkennung.)")
    if not einst.regeln and einst.ausz_grenze is None and not einst.ausz_faktor:
        hinweise.append("In einstellungen.ini stehen noch keine Regeln (Abschnitt [Regeln]).")

    def melde(tab, ort, name, regel, t, stellen, art="fehler"):
        abweichungen.append({"seite": tab["seite"], "ort": ort, "name": name, "regel": regel, "text": t,
                             "stellen": stellen, "gruppe": gruppe(tab), "art": art})

    benutzt = {r.name: 0 for r in einst.regeln}
    for tab in tabellen:
        for regel in einst.regeln:
            idx = [spalte_finden(tab["kopf"], s) for s in regel.spalten]
            if None in idx:
                continue  # Tabelle hat diese Spalten nicht
            for z in tab["zeilen"]:
                roh = [z["zellen"][i] if i < len(z["zellen"]) else "" for i in idx]
                werte = [zahl(x) for x in roh]
                stellen = [z["boxen"][i] if i < len(z["boxen"]) else None for i in idx]
                ort = f"Seite {tab['seite']}, Zeile {z['nr']}"
                name = bezeichnung(tab["kopf"], z["zellen"])
                kaputt = [(regel.spalten[k], roh[k]) for k, w in enumerate(werte) if w is None and leer(roh[k]) is False]
                if kaputt:
                    for sp, r in kaputt:
                        melde(tab, ort, name, regel.name, f"{sp} ist keine lesbare Zahl: „{r}“", stellen)
                    continue
                if any(w is None for w in werte):
                    continue  # leere Zelle -> nicht prüfbar
                benutzt[regel.name] += 1
                try:
                    ok, l, r = regel.pruefe(werte, einst.toleranz)
                except ZeroDivisionError:
                    ok, l, r = False, None, None
                if ok:
                    continue
                if l is None:
                    t = "Teilung durch 0"
                elif regel.zeichen == "=":
                    t = (f"{regel.links_text} steht mit {fmt(l)} drin, {regel.rechts_text} ergibt aber {fmt(r)} "
                         f"(Differenz {fmt(l - r)})")
                elif len(regel.spalten) == 1:
                    t = f"{regel.spalten[0]} = {roh[0]}"
                else:
                    rechts = regel.rechts_text if zahl(regel.rechts_text) is not None else f"{regel.rechts_text} ({fmt(r)})"
                    t = f"{regel.links_text} ist {fmt(l)}, sollte aber {regel.zeichen} {rechts} sein"
                melde(tab, ort, name, regel.name, t, stellen)

    # Auszahlung je Lieferant (Seiten mit gleichem Lieferanten hintereinander zählen zusammen)
    if einst.ausz_spalte and (einst.ausz_grenze is not None or einst.ausz_faktor):
        bloecke = []
        for tab in tabellen:
            if bloecke and tab["lieferant"] and bloecke[-1][0]["lieferant"] == tab["lieferant"] \
                    and bloecke[-1][0]["produkt"] == tab["produkt"] and bloecke[-1][-1]["gesamt"] is None:
                bloecke[-1].append(tab)
            else:
                bloecke.append([tab])
        summen = []  # (Summe, Markierung, letzte Seite des Lieferanten)
        for b in bloecke:
            gedruckt = next((t["gesamt"] for t in reversed(b) if t["gesamt"]), None)
            if gedruckt:
                summen.append((gedruckt["wert"], gedruckt["box"], next(t for t in reversed(b) if t["gesamt"])))
            else:
                i = spalte_finden(b[0]["kopf"], einst.ausz_spalte)
                if i is not None:
                    summen.append((sum(zahl(z["zellen"][i]) or 0 for t in b for z in t["zeilen"]
                                       if i < len(z["zellen"])), None, b[-1]))
        # Vergleich in der Datei (Ralph, 07.12.2026): liegen die großen Lieferanten bei etwa
        # 100.000 €, sind 500.000 oder 1.000.000 € unplausibel. Maßstab = Mittelwert (Median)
        # der 10 höchsten Auszahlungen; Ausreißer zählen dabei kaum.
        massstab = None
        if einst.ausz_faktor and len(summen) >= 3:
            top = sorted((x[0] for x in summen), reverse=True)[:10]
            mitte = len(top) // 2
            massstab = top[mitte] if len(top) % 2 else (top[mitte - 1] + top[mitte]) / 2
        for summe, box, letzte in summen:
            if massstab and massstab > 0 and summe > einst.ausz_faktor * massstab:
                melde(letzte, f"Seite {letzte['seite']}", "Gesamt", "Auszahlung unplausibel hoch",
                      f"Auszahlung gesamt {fmt(summe)} € ist rund {round(summe / massstab)}-mal so hoch "
                      f"wie bei den großen Lieferanten üblich (ca. {fmt(massstab)} €)", [box])
            elif einst.ausz_grenze is not None and summe > einst.ausz_grenze:
                melde(letzte, f"Seite {letzte['seite']}", "Gesamt", "Auszahlung hoch",
                      f"Auszahlung gesamt {fmt(summe)} € (über {fmt(einst.ausz_grenze)} €)", [box], art="ansehen")

    for name, n in benutzt.items():
        if n == 0 and tabellen:
            r = next(x for x in einst.regeln if x.name == name)
            hinweise.append(f"Regel „{name}“ wurde nie angewendet. Gesucht: "
                            + ", ".join(f"[{s}]" for s in r.spalten)
                            + ". Stimmen die Spaltennamen genau?")
    spalten = []
    for t in tabellen:
        s = " | ".join("[" + re.sub(r"\s+", " ", k) + "]" for k in t["kopf"])
        if s not in [x.split(": ", 1)[1] for x in spalten]:
            spalten.append(f"Seite {t['seite']}: {s}")
    abweichungen.sort(key=lambda a: (a["seite"], a["name"] == "Gesamt", [int(x) for x in re.findall(r"\d+", a["ort"])]))
    lieferanten = len({gruppe(t) for t in tabellen})
    return {"datei": pdf_pfad, "doc": doc, "abweichungen": abweichungen, "hinweise": hinweise,
            "spalten": spalten, "zeilen": sum(len(t["zeilen"]) for t in tabellen),
            "seiten": len(doc), "lieferanten": lieferanten,
            "ausgelassen": [f"{n} ({k} {'Seite' if k == 1 else 'Seiten'})" for n, k in ausgelassen.items()]}


def leer(s):
    """True für leere Zellen und Striche ('-'), die in Abrechnungen 'kein Wert' bedeuten."""
    return not str(s or "").strip() or str(s).strip() in ("-", "–", "—", "--")


def gruppe(tab):
    if tab.get("lieferant"):
        g = tab["lieferant"]
        if tab.get("produkt"):
            g += " (" + re.sub(r"^\d+\s+", "", tab["produkt"]) + ")"
        return f"Seite {tab['seite']} – {g}"
    return f"Seite {tab['seite']}"


def markieren(erg):
    """Speichert eine Kopie mit roten Markierungen in <Ordner>/geprüft/. Original bleibt unberührt."""
    doc, quelle = erg["doc"], erg["datei"]
    ziel_ordner = quelle.parent / ERGEBNIS_ORDNER
    ziel_ordner.mkdir(exist_ok=True)
    ziel = ziel_ordner / f"{quelle.stem}{ENDUNG_GEPRUEFT}.pdf"
    for a in erg["abweichungen"]:
        seite = doc[a["seite"] - 1]
        for box in a["stellen"]:
            if not box:
                continue
            r = pymupdf.Rect(box) + (-1.5, -1, 1.5, 1)
            ansehen = a.get("art") == "ansehen"
            h = seite.add_highlight_annot(r)
            h.set_colors(stroke=(1, 0.82, 0.45) if ansehen else (1, 0.6, 0.6))
            h.set_info(title="PDF-Prüfer", content=f"{a['regel']}: {a['text']}")
            h.update()
            k = seite.add_rect_annot(r)
            k.set_colors(stroke=(0.9, 0.5, 0) if ansehen else (0.85, 0, 0))
            k.set_border(width=1.2)
            k.set_info(title="PDF-Prüfer", content=f"{a['regel']}: {a['text']}")
            k.update()
    doc.save(ziel, garbage=3, deflate=True)
    return ziel


# --------------------------------------------------------------------------
# E-Mail-Entwurf
# --------------------------------------------------------------------------
def mail_text(erg, einst):
    datei = erg["datei"].name
    n = len(erg["abweichungen"])
    betreff = einst.betreff.format(datei=datei, anzahl=n, datum=dt.date.today().strftime("%d.%m.%Y"))
    zeilen = [text(einst.anrede), "", text(einst.einleitung).format(datei=datei, anzahl=n)]
    zeilen += abschnitte(erg["abweichungen"])
    zeilen += ["", text(einst.schluss)]
    return betreff, "\n".join(zeilen)


def entwurf_oeffnen(erg, einst, anhang=None):
    """Öffnet einen E-Mail-Entwurf. Gibt einen kurzen Satz zurück, was passiert ist."""
    betreff, inhalt = mail_text(erg, einst)
    anhang = anhang if (anhang and einst.anhang) else None
    weg = einst.programm
    if weg == "automatisch":
        weg = "outlook" if sys.platform.startswith("win") else ("apple-mail" if sys.platform == "darwin" else "mailto")
    try:
        if weg == "outlook":
            return _outlook(betreff, inhalt, einst, anhang)
        if weg == "apple-mail":
            return _apple_mail(betreff, inhalt, einst, anhang)
        if weg == "eml":
            return _eml(betreff, inhalt, einst, anhang, erg)
    except Exception as ex:
        log(f"Entwurf über {weg} ging nicht: {ex}")
        if einst.programm != "automatisch":
            raise
    return _mailto(betreff, inhalt, einst)


def _outlook(betreff, inhalt, einst, anhang):
    import win32com.client  # pywin32
    ol = win32com.client.Dispatch("Outlook.Application")
    m = ol.CreateItem(0)
    m.To, m.CC, m.Subject, m.Body = einst.empfaenger, einst.kopie, betreff, inhalt
    if anhang:
        m.Attachments.Add(str(anhang))
    m.Save()      # liegt jetzt in „Entwürfe“
    m.Display()   # und ist offen
    return "Der Entwurf ist in Outlook offen und unter „Entwürfe“ gespeichert."


def _apple_mail(betreff, inhalt, einst, anhang):
    q = lambda s: (s or "").replace("\\", "\\\\").replace('"', '\\"')
    teile = [f'set m to make new outgoing message with properties {{subject:"{q(betreff)}", content:"{q(inhalt)}", visible:true}}']
    teile.append("tell m")
    for adr in filter(None, re.split(r"[;,]\s*", einst.empfaenger)):
        teile.append(f'make new to recipient at end of to recipients with properties {{address:"{q(adr)}"}}')
    for adr in filter(None, re.split(r"[;,]\s*", einst.kopie)):
        teile.append(f'make new cc recipient at end of cc recipients with properties {{address:"{q(adr)}"}}')
    if anhang:
        teile.append(f'make new attachment with properties {{file name:(POSIX file "{q(str(anhang))}")}} at after the last paragraph')
    teile += ["save", "end tell", "activate"]
    skript = 'tell application "Mail"\n' + "\n".join(teile) + "\nend tell"
    subprocess.run(["osascript", "-e", skript], check=True, capture_output=True)
    return "Der Entwurf ist in Apple Mail offen."


def _eml(betreff, inhalt, einst, anhang, erg):
    msg = EmailMessage()
    msg["To"], msg["Subject"], msg["X-Unsent"] = einst.empfaenger, betreff, "1"
    if einst.kopie:
        msg["Cc"] = einst.kopie
    msg.set_content(inhalt)
    if anhang:
        msg.add_attachment(Path(anhang).read_bytes(), maintype="application", subtype="pdf",
                           filename=Path(anhang).name)
    ziel = erg["datei"].parent / ERGEBNIS_ORDNER / f"{erg['datei'].stem} – E-Mail-Entwurf.eml"
    ziel.write_bytes(bytes(msg))
    oeffnen(ziel)
    return f"Der Entwurf wurde als Datei gespeichert und geöffnet: {ziel.name}"


def _mailto(betreff, inhalt, einst):
    in_ablage = zwischenablage(inhalt)
    kurz = inhalt if len(inhalt) < 1500 else inhalt[:1400] + "\n…\n(vollständiger Text ist in der Zwischenablage: Strg+V)"
    url = "mailto:" + urllib.parse.quote(einst.empfaenger) + "?" + urllib.parse.urlencode(
        {k: v for k, v in (("cc", einst.kopie), ("subject", betreff), ("body", kurz)) if v},
        quote_via=urllib.parse.quote)
    oeffnen(url)
    s = "Der Entwurf wurde im Standard-E-Mail-Programm geöffnet."
    if in_ablage:
        s += " Der ganze Text liegt zusätzlich in der Zwischenablage."
    return s + " Die markierte PDF bitte von Hand anhängen."


def zwischenablage(t):
    try:
        import tkinter as tk
        r = tk.Tk(); r.withdraw(); r.clipboard_clear(); r.clipboard_append(t); r.update(); r.destroy()
        return True
    except Exception:
        return False


def oeffnen(pfad):
    p = str(pfad)
    if sys.platform.startswith("win"):
        os.startfile(p)
    elif sys.platform == "darwin":
        subprocess.run(["open", p])
    else:
        subprocess.run(["xdg-open", p])


# --------------------------------------------------------------------------
# Dateien finden
# --------------------------------------------------------------------------
def neueste_pdf(ordner):
    if not ordner or not Path(ordner).is_dir():
        return None
    pdfs = [p for p in Path(ordner).iterdir()
            if p.is_file() and p.suffix.lower() == ".pdf" and not p.stem.endswith(ENDUNG_GEPRUEFT)]
    return max(pdfs, key=lambda p: p.stat().st_mtime) if pdfs else None


def merker_lesen():
    try:
        return json.loads(MERKER.read_text(encoding="utf-8"))
    except Exception:
        return {}


def merker_schreiben(**k):
    d = merker_lesen(); d.update(k)
    try:
        MERKER.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def log(t):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}  {t}\n")
    except Exception:
        pass


def abschnitte(abweichungen):
    """Erst die Fehler, dann was nur zum Ansehen ist (z. B. hohe Auszahlung)."""
    fehler = [a for a in abweichungen if a.get("art") != "ansehen"]
    ansehen = [a for a in abweichungen if a.get("art") == "ansehen"]
    z = []
    if fehler:
        z += ["", f"Auffällig ({len(fehler)}):"] + liste(fehler)
    if ansehen:
        z += ["", f"Zum Ansehen, kein Fehler ({len(ansehen)}):"] + liste(ansehen)
    return z


def liste(abweichungen):
    """Auffälligkeiten nach Seite/Lieferant gruppiert."""
    z, akt = [], None
    for a in abweichungen:
        if a["gruppe"] != akt:
            akt = a["gruppe"]
            z += ["", akt + ":"]
        if a["name"] == "Gesamt":
            z.append(f"  • {a['text']}")
        else:
            z.append(f"  • {a['name']}: {a['regel']} – {a['text']}")
    return z


def bericht(erg):
    z = [f"Datei: {erg['datei'].name}",
         f"Geprüft: {erg['seiten']} Seiten, {erg['lieferanten']} Abrechnungen, {erg['zeilen']} Tabellenzeilen"]
    if erg.get("ausgelassen"):
        z.append("Ausgelassen (Einstellung „ausschliessen“): " + ", ".join(erg["ausgelassen"]))
    z.append("")
    if not any(a.get("art") != "ansehen" for a in erg["abweichungen"]):
        z.append("Keine Fehler gefunden.")
    z += abschnitte(erg["abweichungen"])
    if erg["hinweise"]:
        z += ["", "Technische Hinweise:"] + [f"  • {h}" for h in erg["hinweise"]]
    z += ["", "Erkannte Spalten:"] + [f"  {s}" for s in erg["spalten"]]
    return "\n".join(z)


# --------------------------------------------------------------------------
# Fenster
# --------------------------------------------------------------------------
def fenster():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from tkinter.scrolledtext import ScrolledText

    einst = Einstellungen()
    zustand = {"ordner": merker_lesen().get("ordner") or einst.ordner, "erg": None, "markiert": None}

    root = tk.Tk()
    root.title("PDF-Prüfer")
    root.geometry("860x600")
    root.minsize(640, 420)
    pad = {"padx": 10, "pady": 4}

    f1 = ttk.Frame(root); f1.pack(fill="x", **pad)
    ttk.Label(f1, text="Ordner mit den PDF-Dateien:").pack(side="left")
    ordner_lbl = ttk.Label(f1, text="", foreground="#1a4d8f"); ordner_lbl.pack(side="left", padx=6)
    ttk.Button(f1, text="Ordner wählen …", command=lambda: ordner_waehlen()).pack(side="right")

    f2 = ttk.Frame(root); f2.pack(fill="x", **pad)
    neu_lbl = ttk.Label(f2, text=""); neu_lbl.pack(side="left")

    f3 = ttk.Frame(root); f3.pack(fill="x", **pad)
    b_neu = ttk.Button(f3, text="▶  Neueste Datei prüfen", command=lambda: los(neueste_pdf(zustand["ordner"])))
    b_neu.pack(side="left")
    ttk.Button(f3, text="Andere Datei wählen …", command=lambda: datei_waehlen()).pack(side="left", padx=8)

    ausgabe = ScrolledText(root, wrap="word", font=("Segoe UI", 10) if sys.platform.startswith("win") else None)
    ausgabe.pack(fill="both", expand=True, **pad)

    f4 = ttk.Frame(root); f4.pack(fill="x", padx=10, pady=(4, 10))
    b_mail = ttk.Button(f4, text="E-Mail-Entwurf öffnen", state="disabled", command=lambda: mail())
    b_mail.pack(side="left")
    b_pdf = ttk.Button(f4, text="Markierte PDF öffnen", state="disabled",
                       command=lambda: oeffnen(zustand["markiert"]))
    b_pdf.pack(side="left", padx=8)
    ttk.Button(f4, text="Schließen", command=root.destroy).pack(side="right")

    def zeige(t):
        ausgabe.configure(state="normal"); ausgabe.delete("1.0", "end"); ausgabe.insert("1.0", t)
        ausgabe.configure(state="disabled")

    def auffrischen():
        o = zustand["ordner"]
        ordner_lbl.configure(text=o or "(noch keiner gewählt)")
        p = neueste_pdf(o)
        if p:
            zeit = dt.datetime.fromtimestamp(p.stat().st_mtime).strftime("%d.%m.%Y %H:%M")
            neu_lbl.configure(text=f"Neueste Datei: {p.name}   (geändert {zeit})")
            b_neu.configure(state="normal")
        else:
            neu_lbl.configure(text="Keine PDF-Datei im Ordner gefunden.")
            b_neu.configure(state="disabled")

    def ordner_waehlen():
        o = filedialog.askdirectory(title="Ordner mit den PDF-Dateien wählen",
                                    initialdir=zustand["ordner"] or str(Path.home()))
        if o:
            zustand["ordner"] = o
            merker_schreiben(ordner=o)
            auffrischen()

    def datei_waehlen():
        p = filedialog.askopenfilename(title="PDF-Datei wählen", filetypes=[("PDF-Dateien", "*.pdf")],
                                       initialdir=zustand["ordner"] or str(Path.home()))
        if p:
            los(Path(p))

    def los(pfad):
        if not pfad:
            return
        zeige(f"Prüfe {pfad.name} …"); root.update_idletasks()
        try:
            e = Einstellungen()  # neu lesen, falls Regeln geändert wurden
            erg = pruefen(pfad, e)
            zustand["erg"], zustand["einst"] = erg, e
            zustand["markiert"] = markieren(erg) if erg["abweichungen"] else None
            t = bericht(erg)
            if zustand["markiert"]:
                t += f"\n\nMarkierte Kopie: {zustand['markiert']}"
            zeige(t)
            b_pdf.configure(state="normal" if zustand["markiert"] else "disabled")
            b_mail.configure(state="normal" if erg["abweichungen"] else "disabled")
            if erg["abweichungen"] and e.automatisch:
                mail()
        except Exception as ex:
            log(traceback.format_exc())
            zeige(f"Fehler beim Prüfen von {pfad.name}:\n{ex}\n\nDetails stehen in {LOG}")

    def mail():
        try:
            s = entwurf_oeffnen(zustand["erg"], zustand["einst"], zustand["markiert"])
            ausgabe.configure(state="normal"); ausgabe.insert("end", f"\n\n✉  {s}"); ausgabe.configure(state="disabled")
        except Exception as ex:
            log(traceback.format_exc())
            messagebox.showerror("PDF-Prüfer", f"E-Mail-Entwurf ging nicht:\n{ex}")

    auffrischen()
    if einst.regel_fehler:
        zeige("Achtung, Fehler in einstellungen.ini:\n" + "\n".join(einst.regel_fehler))
    else:
        zeige("Ordner wählen (einmalig), dann „Neueste Datei prüfen“ klicken.\n"
              "Oder mit „Andere Datei wählen …“ eine bestimmte PDF prüfen.")
    if einst.sofort_pruefen and neueste_pdf(zustand["ordner"]):
        root.after(300, lambda: los(neueste_pdf(zustand["ordner"])))
    root.mainloop()


def main():
    a = sys.argv[1:]
    if "--ausgabe" in a:  # Ergebnis in eine Datei schreiben (für Tests der .exe)
        sys.stdout = open(a[a.index("--ausgabe") + 1], "w", encoding="utf-8")
    elif sys.stdout is None:  # .exe ohne Konsole
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    else:
        try:
            sys.stdout.reconfigure(errors="replace")
        except Exception:
            pass
    if "--datei" in a or "--ordner" in a:
        einst = Einstellungen()
        if "--datei" in a:
            pfad = Path(a[a.index("--datei") + 1])
        else:
            pfad = neueste_pdf(a[a.index("--ordner") + 1])
        if "--spalten" in a:
            for t in tabellen_lesen(pymupdf.open(pfad), einst):
                print(f"Seite {t['seite']}: {t['lieferant']} | {t['kopf']}  ({len(t['zeilen'])} Zeilen, gesamt {t['gesamt']})")
            return
        erg = pruefen(pfad, einst)
        if erg["abweichungen"]:
            ziel = markieren(erg)
            print(bericht(erg) + f"\n\nMarkierte Kopie: {ziel}")
            if "--kein-entwurf" not in a:
                print(entwurf_oeffnen(erg, einst, ziel))
            else:
                print("\n--- E-Mail ---\n" + "\n".join(mail_text(erg, einst)))
        else:
            print(bericht(erg))
        return
    fenster()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log(traceback.format_exc())
        raise
