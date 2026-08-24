"""Fahre den Ablauf ab, den der Betreiber am ersten Tag wirklich macht.

Die 148 Tests ersetzen jeden Modellaufruf und jede Datei durch einen
Platzhalter. Sie beweisen deshalb NICHT, dass das fertige Programm startet,
eine Arbeitsmappe auf die Platte schreibt und sie wieder lesen kann. Genau das
prueft diese Rauchprobe -- auf dem echten System, ohne Schluessel und ohne
einen einzigen bezahlten Aufruf.

Sie ist absichtlich stumpf: Jeder Schritt endet in einer Zusicherung, die bei
Abweichung sofort mit Grund abbricht. Ein "gruen", das nichts geprueft hat, ist
schlimmer als ein rotes Ergebnis.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

WURZEL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WURZEL))

from scanner.ausgabe import erzwinge_utf8_ausgabe  # noqa: E402

# Auch dieses Werkzeug schreibt deutsche Prosa. Ohne die Umstellung waere
# sein eigenes Protokoll auf Windows unlesbar -- und der Befund unbrauchbar.
erzwinge_utf8_ausgabe()
IST_WINDOWS = sys.platform == "win32"
schritte: list[str] = []


def _weigere_dich_bei_echten_daten() -> None:
    """Brich ab, wenn hier ein Betrieb laeuft statt einer frischen Kopie.

    Die Probe schreibt eine Datenbank und einen Bericht und ersetzt in Schritt 5
    eine Arbeitsmappe. In einem Wegwerf-Klon ist das folgenlos, in einem
    laufenden Betrieb waere es ein Eingriff in Kunden- und Personendaten.
    Deshalb entscheidet nicht die Absicht des Aufrufenden, sondern der Zustand
    des Verzeichnisses.
    """
    db = WURZEL / "data" / "scanner.db"
    berichte = (
        [p for p in (WURZEL / "berichte").glob("*.xlsx")] if (WURZEL / "berichte").exists() else []
    )
    if db.exists() or berichte:
        raise SystemExit(
            "ABBRUCH: Hier liegen bereits Daten "
            f"({'Datenbank' if db.exists() else ''}"
            f"{' und ' if db.exists() and berichte else ''}"
            f"{f'{len(berichte)} Bericht(e)' if berichte else ''}).\n"
            "Die Rauchprobe gehoert in eine frische Kopie, nicht in einen laufenden Betrieb.\n"
            "  git clone <repo> /tmp/rauchprobe && cd /tmp/rauchprobe\n"
            "  uv run python .github/rauchprobe.py"
        )


def bestanden(was: str) -> None:
    print(f"  OK   {was}")
    schritte.append(was)


def scanner(*argumente: str) -> tuple[int, str, str]:
    """Rufe die Befehlszeile auf und lies die Ausgabe als Bytes ein.

    Bewusst NICHT `text=True, encoding="utf-8"`: Das wuerde bei einer Ausgabe
    im falschen Zeichensatz eine Ausnahme in einem Hintergrundfaden werfen, und
    die Probe stuerbe an dem Fehler, den sie finden soll. Genau das ist am
    23.08.2026 passiert. Hier wird stattdessen selbst dekodiert -- damit ist
    der Zeichensatz eine Beobachtung statt eines Absturzes.
    """
    umgebung = dict(os.environ)
    umgebung.pop("ANTHROPIC_API_KEY", None)
    roh = subprocess.run(
        ["uv", "run", "--quiet", "scanner", *argumente],
        cwd=WURZEL,
        capture_output=True,
        env=umgebung,
    )
    ausgaben: list[str] = []
    for strom, name in ((roh.stdout, "stdout"), (roh.stderr, "stderr")):
        try:
            ausgaben.append(strom.decode("utf-8"))
        except UnicodeDecodeError as fehler:
            raise AssertionError(
                f"Die Ausgabe von `scanner {' '.join(argumente)}` auf {name} ist kein UTF-8: "
                f"{fehler}. Ein umgeleitetes Protokoll waere damit unlesbar. "
                "Siehe scanner/ausgabe.py."
            ) from fehler
    return roh.returncode, ausgaben[0], ausgaben[1]


print(f"Rauchprobe auf {sys.platform}\n")
_weigere_dich_bei_echten_daten()

# ------------------------- 1. Startet es, und ist seine Ausgabe wieder lesbar
code, hilfe, fehlertext = scanner("--help")
assert code == 0, f"scanner --help scheiterte:\n{fehlertext}"
for befehl in ("collect", "classify", "report", "ansprechpartner", "kontakt-sperren"):
    assert befehl in hilfe, f"Befehl '{befehl}' fehlt in der Hilfe"
# Die Hilfe trägt Umlaute ("Öffentliche Quellen erfassen"). Kommen sie hier
# unversehrt an, überlebt auch ein umgeleitetes Protokoll.
assert "Öffentliche" in hilfe, "Umlaute in der Hilfe sind beschaedigt"
bestanden("Die Befehlszeile startet, kennt alle Stufen, Ausgabe ist UTF-8")

# ------------------------------------------------- 2. Erzeugt es eine Datei
code, ausgabe, fehlertext = scanner("report")
assert code == 0, f"scanner report scheiterte:\n{ausgabe}\n{fehlertext}"
berichte = sorted((WURZEL / "berichte").glob("*.xlsx"))
assert berichte, "Kein Bericht entstanden"
bericht = berichte[-1]
assert bericht.stat().st_size > 10_000, f"Bericht ist nur {bericht.stat().st_size} Bytes gross"
bestanden(f"Ein Bericht entsteht ({bericht.name}, {bericht.stat().st_size // 1024} KB)")

# ------------------------------------------- 3. Lässt sie sich wieder öffnen
from openpyxl import load_workbook  # noqa: E402

from scanner.report import BLATTNAMEN  # noqa: E402

mappe = load_workbook(bericht)
fehlend = [b for b in BLATTNAMEN if b not in mappe.sheetnames]
assert not fehlend, f"Blaetter fehlen: {fehlend}"
# Umlaute müssen die Runde über die Platte überstehen -- auf Windows ist der
# Standardzeichensatz cp1252, nicht UTF-8.
alle_texte = " ".join(
    str(zelle.value)
    for blatt in mappe.worksheets
    for zeile in blatt.iter_rows()
    for zelle in zeile
    if isinstance(zelle.value, str)
)
assert any(z in alle_texte for z in "äöüßÄÖÜ"), (
    "Keine Umlaute im Bericht -- Zeichensatz verdaechtig"
)
mappe.close()
bestanden(f"Der Bericht ist wieder lesbar, {len(BLATTNAMEN)} Blaetter, Umlaute unversehrt")

# --------------------------- 4. Lässt sich die Konfiguration überhaupt lesen
# `--dry-run` prüft Konfiguration und Ablauf, ohne eine Quelle oder das Modell
# aufzurufen -- also ohne einen Cent. Der Wert liegt in den Dateien selbst:
# domains.yaml, scoring.yaml und lauf.yaml sind voller Umlaute, und auf Windows
# ist der Standardzeichensatz cp1252. Würde eine davon ohne ausdrückliche
# UTF-8-Angabe gelesen, braeche genau hier die Konfiguration.
#
# Der Schlüsselweg wird nicht hier geprüft, sondern in plattform_sonde.py: Er
# lässt sich dort ohne bezahlten Aufruf beobachten, während jeder echte Befehl
# Geld kostet.
code, ausgabe, fehlertext = scanner("collect", "--dry-run")
ausgabe = ausgabe + fehlertext
assert code == 0, f"Trockenlauf scheiterte:\n{ausgabe}"
assert "Traceback" not in ausgabe, f"Absturz statt Meldung:\n{ausgabe}"
bestanden("Die Konfiguration mit allen Umlauten wird gelesen (Trockenlauf, kostenlos)")

# --------------------------- 5. Die Reparatur, am echten System statt gestellt
from scanner.enrich import ExcelNichtLesbar, _speichere_atomar  # noqa: E402

mappe = load_workbook(bericht)
offen = open(bericht, "rb")  # steht für die in Excel geöffnete Arbeitsmappe
try:
    _speichere_atomar(mappe, bericht)
    if IST_WINDOWS:
        raise AssertionError("Windows liess das Ersetzen zu -- die Annahme stimmt nicht mehr")
    bestanden("POSIX ersetzt eine geoeffnete Datei -- wie erwartet kein Fehler")
except ExcelNichtLesbar as fehler:
    meldung = str(fehler)
    assert "geöffnet" in meldung and "schließen" in meldung, f"Meldung unbrauchbar: {meldung}"
    assert "WinError" not in meldung, f"Roher Systemtext durchgereicht: {meldung}"
    bestanden(f"Gesperrte Datei ergibt einen Satz statt eines Systemfehlers: „{meldung[:60]}...")
except PermissionError as fehler:
    raise AssertionError(
        f"Der rohe Systemfehler kommt noch durch -- die Reparatur greift nicht: {fehler}"
    ) from fehler
finally:
    offen.close()

print(f"\n{'=' * 62}\nRauchprobe bestanden: {len(schritte)} Schritte auf {sys.platform}")
