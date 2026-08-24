"""Messe die drei Stellen, die kein Test abdeckt -- auf dem echten System.

Die 147 Tests decken sie nicht ab: `_speichere_atomar` hat keinen Test,
`pruefe_quellenrecht.py` hat keinen, und `api_schluessel` wird in jedem Test
durch einen Platzhalter ersetzt. Ein gruener Testlauf sagt ueber diese drei
Stellen deshalb nichts. Diese Sonde beobachtet sie direkt.

Sie behauptet nichts und repariert nichts -- sie berichtet, was passiert.
"""

from __future__ import annotations

import locale
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scanner.ausgabe import erzwinge_utf8_ausgabe  # noqa: E402

# Auch dieses Werkzeug schreibt deutsche Prosa. Ohne die Umstellung waere sein
# eigenes Protokoll auf Windows unlesbar -- und der Befund damit unbrauchbar.
erzwinge_utf8_ausgabe()

befunde: list[str] = []


def melde(nummer: str, frage: str, ergebnis: str) -> None:
    print(f"\n[{nummer}] {frage}\n     -> {ergebnis}")
    befunde.append(f"{nummer}: {ergebnis}")


print(f"System: {sys.platform} · Python {sys.version.split()[0]}")
print(f"Standard-Zeichensatz beim Dateischreiben: {locale.getpreferredencoding(False)}")

# ---------------------------------------------------------------- 1. Zeichensatz
# pruefe_quellenrecht.py:691 und messe_quellenausbeute.py:206 schreiben mit
# write_text() ohne encoding-Angabe. Rechtstexte tragen typografische
# Anfuehrungszeichen; die kennt die westeuropaeische Codepage nicht.
probe = Path(tempfile.gettempdir()) / "sonde-zeichensatz.json"
text = '{"zitat": "„Die Betreiberin behaelt sich vor“ — § 44b UrhG"}'
try:
    probe.write_text(text)  # bewusst ohne encoding -- wie im echten Code
    zurueck = probe.read_text(encoding="utf-8")
    melde(
        "1",
        "write_text ohne encoding mit typografischen Zeichen",
        "geschrieben und wieder lesbar"
        if zurueck == text
        else "geschrieben, aber VERAENDERT gelesen",
    )
except UnicodeEncodeError as fehler:
    melde(
        "1",
        "write_text ohne encoding mit typografischen Zeichen",
        f"FEHLER -- {fehler.__class__.__name__}: {fehler}",
    )
except UnicodeDecodeError:
    melde(
        "1",
        "write_text ohne encoding mit typografischen Zeichen",
        "geschrieben, aber nicht als UTF-8 lesbar -- Datei ist beschaedigt",
    )
finally:
    probe.unlink(missing_ok=True)

# ------------------------------------------------------- 2. Datei-Sperre / Excel
# enrich.py:579 benennt eine Zieldatei um, die der Anwender in Excel offen
# haben kann. POSIX erlaubt das, Windows sperrt.
ordner = Path(tempfile.mkdtemp())
ziel, neu = ordner / "bericht.xlsx", ordner / "neu.tmp"
ziel.write_bytes(b"alt")
neu.write_bytes(b"neu")
offen = open(ziel, "rb")  # steht fuer die vom Anwender geoeffnete Arbeitsmappe
try:
    os.replace(neu, ziel)
    melde(
        "2",
        "os.replace auf eine geoeffnete Datei",
        "geht durch -- der Anwender kann die Datei offen lassen",
    )
except PermissionError as fehler:
    melde(
        "2",
        "os.replace auf eine geoeffnete Datei",
        f"BLOCKIERT -- {fehler.__class__.__name__}: {fehler}",
    )
finally:
    offen.close()

# ------------------------------------------------------------- 3. Schluesselweg
os.environ.pop("ANTHROPIC_API_KEY", None)
from scanner.claude import SchluesselFehlt, api_schluessel  # noqa: E402

try:
    api_schluessel({"account": "sonde", "service": "sonde"})
    melde("3", "Schluesselsuche ohne Umgebungsvariable", "liefert einen Wert -- unerwartet")
except SchluesselFehlt as fehler:
    melde(
        "3",
        "Schluesselsuche ohne Umgebungsvariable",
        f"verstaendliche Meldung: {str(fehler).splitlines()[0]}",
    )
except Exception as fehler:
    melde(
        "3",
        "Schluesselsuche ohne Umgebungsvariable",
        f"UNERWARTETER Fehlertyp {fehler.__class__.__name__}: {fehler}",
    )

os.environ["ANTHROPIC_API_KEY"] = "sk-ant-nur-eine-probe"
gefunden = api_schluessel({"account": "sonde", "service": "sonde"})
melde(
    "4",
    "Schluesselsuche MIT Umgebungsvariable",
    "Variable wird genommen" if gefunden == "sk-ant-nur-eine-probe" else "Variable wird ignoriert",
)

print("\n" + "=" * 62)
for zeile in befunde:
    print(zeile)
