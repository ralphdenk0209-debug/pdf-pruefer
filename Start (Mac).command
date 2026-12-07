#!/bin/bash
# PDF-Prüfer starten. Beim ersten Mal wird alles Nötige eingerichtet.
cd "$(dirname "$0")"
UMG="$HOME/Library/Application Support/PDF-Pruefer/venv"
if [ ! -f "$UMG/fertig.txt" ]; then
  echo "Erster Start: Das Programm wird eingerichtet. Bitte 1-2 Minuten warten ..."
  PY=""
  for k in /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
    [ -x "$k" ] && "$k" -c "import tkinter" 2>/dev/null && PY="$k" && break
  done
  if [ -z "$PY" ]; then
    echo "Python fehlt. Bitte von https://www.python.org/downloads/ installieren und neu starten."
    open "https://www.python.org/downloads/"; read -p "Taste drücken ..."; exit 1
  fi
  "$PY" -m venv "$UMG" && "$UMG/bin/python" -m pip install --disable-pip-version-check -q -r requirements.txt \
    && echo ok > "$UMG/fertig.txt" || { echo "Einrichtung fehlgeschlagen. Internet da? Nochmal starten."; rm -rf "$UMG"; read -p "Taste drücken ..."; exit 1; }
fi
"$UMG/bin/python" pdf_pruefer.py &
disown
