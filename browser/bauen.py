"""Baut PDF-Prüfer.html: setzt Bibliotheken und Standard-Einstellungen in quelle.html ein.
Aufruf: python3 bauen.py <node_modules-Ordner> <einstellungen.ini> <Ziel.html>"""
import sys
from pathlib import Path

nm, ini, ziel = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
hier = Path(__file__).resolve().parent
html = (hier / "quelle.html").read_text(encoding="utf-8")

def sicher(js):  # ein "</script" im Code würde den Block vorzeitig beenden
    return js.replace("</script", "<\\/script")

teile = {
    "/*PDFWORKER*/": sicher((nm / "pdfjs-dist/build/pdf.worker.min.js").read_text(encoding="utf-8")),
    "/*PDFJS*/": sicher((nm / "pdfjs-dist/build/pdf.min.js").read_text(encoding="utf-8")),
    "/*PDFLIB*/": sicher((nm / "pdf-lib/dist/pdf-lib.min.js").read_text(encoding="utf-8")),
    "/*EINSTELLUNGEN*/": sicher(ini.read_text(encoding="utf-8-sig")),
}
for platz, inhalt in teile.items():
    assert html.count(platz) == 1, platz
    html = html.replace(platz, inhalt)
ziel.write_text(html, encoding="utf-8")
print(ziel, round(len(html) / 1e6, 2), "MB")
