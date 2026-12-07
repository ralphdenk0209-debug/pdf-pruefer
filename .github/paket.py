"""Packt den Ordner mit PDF-Pruefer.exe in ein ZIP (Umlaute in Dateinamen bleiben erhalten)."""
import os
import sys
import zipfile

quelle, ziel = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(ziel, "w", zipfile.ZIP_DEFLATED) as z:
    for wurzel, _ordner, dateien in os.walk(quelle):
        for d in dateien:
            voll = os.path.join(wurzel, d)
            z.write(voll, os.path.relpath(voll, quelle))
print("ZIP:", ziel, len(zipfile.ZipFile(ziel).namelist()), "Dateien")
