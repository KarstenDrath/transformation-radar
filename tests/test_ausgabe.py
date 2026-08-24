"""Tests für die Zeichensatz-Umstellung der eigenen Ausgabe.

Warum das eine eigene Datei wert ist: Jede Statusmeldung dieses Programms ist
deutsche Prosa mit Umlauten. Auf Windows ist der Standardzeichensatz cp1252,
und Python weicht davon nur ab, solange direkt in ein Konsolenfenster
geschrieben wird. Sobald die Ausgabe umgeleitet wird — genau das tut die
Windows-Aufgabenplanung für ihre Protokolldatei — greift die Codepage wieder.

Gemessen am 23.08.2026 auf windows-latest: `scanner --help` war über eine
Weiterleitung nicht als UTF-8 lesbar, `UnicodeDecodeError` bei Byte 0xfc.
Das ist das „ü".
"""

from __future__ import annotations

import io
import subprocess
import sys
from pathlib import Path

from scanner.ausgabe import erzwinge_utf8_ausgabe

WURZEL = Path(__file__).resolve().parent.parent


def test_umgeleitete_ausgabe_ist_utf8_lesbar(tmp_path: Path) -> None:
    """Der Fall aus dem Betrieb: Ausgabe in eine Datei, danach wieder einlesen.

    Der Unterprozess ist hier kein Umweg, sondern der Kern: In demselben Prozess
    hat pytest die Ströme längst ersetzt, und die Umstellung liefe ins Leere.
    Was zählt, ist das Verhalten des fertigen Befehls.
    """
    protokoll = tmp_path / "lauf.log"
    with protokoll.open("wb") as ziel:
        ergebnis = subprocess.run(
            [sys.executable, "-m", "scanner", "--help"],
            cwd=WURZEL,
            stdout=ziel,
            stderr=subprocess.DEVNULL,
        )
    assert ergebnis.returncode == 0

    # Die Probe: als UTF-8 lesbar, mit den Umlauten, die drinstehen müssen.
    text = protokoll.read_text(encoding="utf-8")
    assert "Öffentliche Quellen erfassen" in text
    assert "prüfen" in text


def test_umstellung_vertraegt_einen_strom_ohne_reconfigure() -> None:
    """Ein Strom ohne `reconfigure` wird übergangen, nicht ersetzt.

    Unter der Ausgabe-Aufzeichnung von pytest, in einer Notebook-Umgebung oder
    hinter einem Aufrufskript ist `sys.stdout` kein echter Textstrom. Ein
    Austausch würde dort die Aufzeichnung des Aufrufers zerstören, ohne dass
    irgendetwas gewonnen wäre.
    """
    echt_out, echt_err = sys.stdout, sys.stderr
    sys.stdout = io.StringIO()  # StringIO kennt kein reconfigure
    sys.stderr = io.StringIO()
    try:
        erzwinge_utf8_ausgabe()  # darf nicht werfen
        sys.stdout.write("ä")  # und muss danach noch benutzbar sein
        assert sys.stdout.getvalue() == "ä"
    finally:
        sys.stdout, sys.stderr = echt_out, echt_err
