@echo off
setlocal EnableExtensions
rem PDF-Pruefer starten. Beim ersten Mal wird alles Noetige eingerichtet,
rem und zwar im Unterordner "umgebung" neben dieser Datei (kein Nutzerpfad).
cd /d "%~dp0"
set "UMG=%~dp0umgebung"
set "LOG=%~dp0einrichtung.log"

if exist "%UMG%\fertig.txt" (
  "%UMG%\Scripts\python.exe" -c "import pymupdf, tkinter" >nul 2>&1 && goto starten
  echo Die alte Einrichtung passt nicht mehr und wird erneuert ...
  rmdir /s /q "%UMG%" >nul 2>&1
)

echo Erster Start: Das Programm wird eingerichtet. Bitte 1-2 Minuten warten ...
echo Einrichtung %date% %time% > "%LOG%"
echo Ordner: %~dp0 >> "%LOG%"

rem Python suchen: jeden Kandidaten wirklich starten, kaputte Verweise ueberspringen
set "PY="
call :probe py -3
if not defined PY call :probe python
if not defined PY call :probe python3
if not defined PY for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if not defined PY call :probe "%%~fD\python.exe"
if not defined PY for /d %%D in ("%ProgramFiles%\Python3*") do if not defined PY call :probe "%%~fD\python.exe"
if not defined PY for /d %%D in ("%SystemDrive%\Python3*") do if not defined PY call :probe "%%~fD\python.exe"
if not defined PY goto keinpython
echo Verwende: %PY% >> "%LOG%"

call %PY% -m venv "%UMG%" >> "%LOG%" 2>&1
if errorlevel 1 goto fehler
"%UMG%\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt >> "%LOG%" 2>&1
if errorlevel 1 goto fehler
"%UMG%\Scripts\python.exe" -c "import pymupdf, tkinter" >> "%LOG%" 2>&1
if errorlevel 1 goto fehler
echo ok> "%UMG%\fertig.txt"
echo Einrichtung fertig. >> "%LOG%"
if defined NUR_EINRICHTEN exit /b 0

:starten
start "" "%UMG%\Scripts\pythonw.exe" "%~dp0pdf_pruefer.py"
exit /b 0

:probe
rem "call", damit auch Python-Startdateien (.bat/.cmd) zurueckkehren
call %* -c "import sys, tkinter; print(sys.executable)" >> "%LOG%" 2>&1
if not errorlevel 1 set "PY=%*"
exit /b 0

:keinpython
echo.
echo Auf diesem PC wurde kein funktionierendes Python gefunden.
echo 1) Die Seite python.org/downloads oeffnet sich gleich. Python herunterladen.
echo 2) Beim Installieren unten den Haken "Add python.exe to PATH" setzen.
echo 3) Danach diese Datei noch einmal doppelt anklicken.
echo Einfacher geht es mit PDF-Pruefer.exe (ohne Python), siehe Anleitung.
echo Details stehen in: %LOG%
if not defined NUR_EINRICHTEN start "" https://www.python.org/downloads/
if not defined NUR_EINRICHTEN pause
exit /b 1

:fehler
echo.
echo Die Einrichtung hat nicht geklappt. Ist der PC mit dem Internet verbunden?
echo Details stehen in: %LOG%
echo Bitte ein Foto davon an Ralph schicken oder PDF-Pruefer.exe nehmen.
rmdir /s /q "%UMG%" >nul 2>&1
if not defined NUR_EINRICHTEN pause
exit /b 1
