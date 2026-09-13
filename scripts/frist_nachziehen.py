"""Einmalig: die Löschdaten bereits gespeicherter Ansprechpartner auf die neue Frist heben.

Warum es dieses Skript gibt und warum es KEIN Teil des Laufs ist: Das Löschdatum
eines Namens wird beim Speichern als absolutes Datum in die Zeile geschrieben und
danach nie neu berechnet (`scanner/enrich.py`, `_schreibe_kontakt`). Das ist Absicht
-- sonst würde jede spätere Erhöhung der Frist rückwirkend die Aufbewahrung schon
gespeicherter Personendaten verlängern, ohne dass jemand darüber entscheidet.

Genau diese Entscheidung hat der Verantwortliche am 13.09.2026 getroffen: Frist von
30 auf 180 Tage, ausdrücklich auch für den vorhandenen Bestand (ADR-0030). Das
Skript führt sie einmal aus, zeigt vorher was es tut und verlangt eine Bestätigung.

Es verkürzt nie. Eine Zeile, deren Löschdatum bereits später liegt als die neue
Frist es ergäbe, bleibt unangetastet -- ein Skript, das eine Frist in beide
Richtungen verschiebt, wäre eine stille Löschung.

Aufruf:  uv run python scripts/frist_nachziehen.py [--wirklich]
Kostet nichts, kein Modellaufruf, kein Netzzugriff.
"""

from __future__ import annotations

import argparse
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from scanner.ausgabe import erzwinge_utf8_ausgabe
from scanner.db import connect
from scanner.loeschen import fristen


def neue_daten(conn: sqlite3.Connection, tage: int) -> list[tuple[int, str, str, str]]:
    """Alle Kontakte mit ihrem alten und dem neuen Löschdatum, nur wo es später wird."""
    zeilen = conn.execute(
        "SELECT id, name, ermittelt_am, loeschen_ab FROM contacts ORDER BY id"
    ).fetchall()
    ergebnis: list[tuple[int, str, str, str]] = []
    for zeile in zeilen:
        ermittelt = str(zeile["ermittelt_am"] or "")[:10]
        if not ermittelt:
            continue
        neu = (date.fromisoformat(ermittelt) + timedelta(days=tage)).isoformat()
        alt = str(zeile["loeschen_ab"] or "")
        if alt and alt >= neu:
            continue
        ergebnis.append((int(zeile["id"]), str(zeile["name"]), alt or "(keines)", neu))
    return ergebnis


def main() -> int:
    erzwinge_utf8_ausgabe()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="data/scanner.db", help="Pfad zur Datenbank")
    parser.add_argument(
        "--wirklich",
        action="store_true",
        help="Ohne diesen Schalter wird nur angezeigt, was sich ändern würde.",
    )
    args = parser.parse_args()

    tage = fristen()["ansprechpartner"]
    conn = connect(Path(args.db))
    aenderungen = neue_daten(conn, tage)

    if not aenderungen:
        print(f"[frist] Kein gespeicherter Name bekommt durch {tage} Tage ein späteres Datum.")
        return 0

    print(f"[frist] Neue Frist: {tage} Tage ab Ermittlung. Betroffen: {len(aenderungen)} Namen.")
    for _, name, alt, neu in aenderungen[:10]:
        print(f"  {name}: {alt} -> {neu}")
    if len(aenderungen) > 10:
        print(f"  … und {len(aenderungen) - 10} weitere.")

    if not args.wirklich:
        print(
            "\n[frist] Nichts geändert. Zum Ausführen denselben Befehl mit --wirklich "
            "aufrufen. Das verlängert die Aufbewahrung von Personendaten und ist eine "
            "Entscheidung des Verantwortlichen (ADR-0030)."
        )
        return 0

    conn.executemany(
        "UPDATE contacts SET loeschen_ab = ? WHERE id = ?",
        [(neu, kontakt_id) for kontakt_id, _, _, neu in aenderungen],
    )
    conn.commit()
    print(f"[frist] {len(aenderungen)} Löschdaten auf {tage} Tage ab Ermittlung gesetzt.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
