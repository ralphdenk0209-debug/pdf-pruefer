# PDF-Prüfer

Kleines Windows-/Mac-Programm: liest die Tabelle einer PDF (z. B. Rohstoffabrechnung), prüft jede Zeile gegen einfache Regeln, markiert Auffälliges rot in einer Kopie der PDF und öffnet auf Knopfdruck einen E-Mail-Entwurf. Gesendet wird nichts.

## Am einfachsten: im Browser

**https://ralphdenk0209-debug.github.io/pdf-pruefer/** in Edge oder Chrome öffnen – nichts installieren.
Die PDF wird nur im Browser gelesen und nicht hochgeladen. Ohne Internet: [PDF-Pruefer.html](https://github.com/ralphdenk0209-debug/pdf-pruefer/releases/download/aktuell/PDF-Pruefer.html) speichern und doppelt anklicken.

## Herunterladen (Programm)

**Einfach (ohne Python):** [PDF-Pruefer-Windows.zip](https://github.com/ralphdenk0209-debug/pdf-pruefer/releases/download/aktuell/PDF-Pruefer-Windows.zip) laden → entpacken → `PDF-Pruefer.exe` doppelklicken.
Beim ersten Mal ggf. „Weitere Informationen“ → „Trotzdem ausführen“ klicken.

**Mit Python:** [PDF-Pruefer.zip](https://github.com/ralphdenk0209-debug/pdf-pruefer/raw/main/PDF-Pruefer.zip) laden → entpacken → `Start (Windows).bat` doppelklicken.
Beim ersten Start richtet es sich 1–2 Minuten ein (Internet nötig). Anleitung: `Anleitung für Sandra.txt`.

Beides wird bei jeder Änderung automatisch auf Windows getestet.

## Was geprüft wird

Steht in `einstellungen.ini` (mit dem Editor änderbar):

- QU-St. 2 oder 3 → gemeldet
- Rohstoff Preis 0,00 → gemeldet
- Gesamt-Auszahlung eines Lieferanten mehr als 3-mal so hoch wie bei den großen Lieferanten üblich → gemeldet

Im Ordner `Beispiel` liegt eine nachgebaute Abrechnung mit erfundenen Namen und 4 Auffälligkeiten zum Ausprobieren.
