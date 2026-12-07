@echo off
rem PDF-Pruefer starten. Beim ersten Mal wird alles Noetige eingerichtet.
cd /d "%~dp0"
set "UMG=%LOCALAPPDATA%\PDF-Pruefer\venv"
if exist "%UMG%\fertig.txt" goto starten

echo Erster Start: Das Programm wird eingerichtet. Bitte 1-2 Minuten warten ...
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (python --version >nul 2>nul && set "PY=python")
if not defined PY goto keinpython
%PY% -m venv "%UMG%"
if errorlevel 1 goto fehler
"%UMG%\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto fehler
echo ok> "%UMG%\fertig.txt"

:starten
start "" "%UMG%\Scripts\pythonw.exe" "%~dp0pdf_pruefer.py"
exit /b 0

:keinpython
echo.
echo Python ist auf diesem PC noch nicht installiert.
echo 1) Die Seite python.org/downloads oeffnet sich gleich. Python herunterladen.
echo 2) Beim Installieren unten den Haken "Add python.exe to PATH" setzen.
echo 3) Danach diese Datei noch einmal doppelt anklicken.
start "" https://www.python.org/downloads/
pause
exit /b 1

:fehler
echo.
echo Die Einrichtung hat nicht geklappt. Ist der PC mit dem Internet verbunden?
echo Bitte diese Datei einfach noch einmal starten.
rmdir /s /q "%UMG%" >nul 2>nul
pause
exit /b 1
