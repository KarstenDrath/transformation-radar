"""Export the working tables of scanner.db into one readable Excel workbook.

Why this exists
---------------
Built to look inside the database after a run, not just at the
report. There is no SQLite GUI installed on this machine (checked 2026-08-08:
no DB Browser, no TablePlus), and installing one needs his consent — so this
script turns the database into the one format he already opens every day.

This is a VIEWER, not part of the pipeline. It only reads. It writes a single
file under ``berichte/`` and never touches the database, so it is safe to run
at any time, including while something else is looking at the same file.

Two deliberate choices about readability:

1. **Long raw texts are truncated**, not exported whole. ``findings.roh_text``
   holds entire articles; a cell with 40.000 characters makes the sheet
   unusable and Excel silently refuses anything over 32.767 characters
   anyway. The full text stays in the database, which is where it belongs.
2. **Every sheet keeps its primary key** so a row can be traced back with
   ``sqlite3`` when a number looks wrong.

Usage:  uv run python scripts/db_einblick.py [--db PFAD] [--out PFAD]
"""

from __future__ import annotations

import argparse
import sqlite3
import subprocess
from datetime import date
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

PROJEKT = Path(__file__).resolve().parent.parent

# Excel's hard per-cell limit is 32.767 characters. Staying far below keeps
# the sheet scrollable -- the point here is orientation, not full text.
MAX_ZELLE = 300

# Which tables, in the order they tell the story: what was found, which
# company it belongs to, how it was judged, what the run itself did.
TABELLEN: list[tuple[str, str]] = [
    (
        "findings",
        """SELECT id, gefunden_am, titel, quelle_domain, anlassart, seite_alter,
                  company_id, run_id, substr(roh_text, 1, 300) AS roh_text_anfang,
                  length(roh_text) AS roh_text_zeichen, quelle_url
           FROM findings ORDER BY id""",
    ),
    (
        "companies",
        # `aktive_meldungen` is computed, not stored, and it answers the
        # question the raw table cannot: a company with 0 is one the pattern
        # matcher guessed and the model later overruled. Its row stays as the
        # record of that correction (ADR-0020) -- without this column it just
        # looks like a broken company name sitting in the data.
        """SELECT c.*,
                  (SELECT COUNT(*) FROM findings f WHERE f.company_id = c.id)
                      AS aktive_meldungen,
                  (SELECT COUNT(*) FROM finding_companies fc WHERE fc.company_id = c.id)
                      AS zuordnungen_historisch
           FROM companies c ORDER BY c.id""",
    ),
    ("company_facts", "SELECT * FROM company_facts ORDER BY company_id, merkmal, id"),
    ("finding_companies", "SELECT * FROM finding_companies ORDER BY finding_id"),
    (
        "assessments",
        """SELECT id, finding_id, stufe, ergebnis, kategorie, konfidenz, anlassart,
                  sensibel, modell, prompt_version, bewertet_am, run_id,
                  substr(begruendung, 1, 300) AS begruendung_anfang,
                  substr(belegzitat, 1, 300) AS belegzitat_anfang
           FROM assessments ORDER BY finding_id, id""",
    ),
    ("events", "SELECT * FROM events ORDER BY id"),
    ("event_findings", "SELECT * FROM event_findings ORDER BY event_id"),
    ("company_status", "SELECT * FROM company_status ORDER BY company_id"),
    ("runs", "SELECT * FROM runs ORDER BY id"),
    ("stage_attempts", "SELECT * FROM stage_attempts ORDER BY id"),
    ("source_attempts", "SELECT * FROM source_attempts ORDER BY id"),
    ("review_decisions", "SELECT * FROM review_decisions ORDER BY id"),
]

KOPF_FUELLUNG = PatternFill("solid", fgColor="1F3864")
KOPF_SCHRIFT = Font(color="FFFFFF", bold=True)


def _zelle(wert: Any) -> Any:
    """Make a value safe and readable for a spreadsheet cell.

    Control characters are stripped before anything else. Five feed titles in
    the 09.08.2026 measurement carried a literal BEL (0x07), and openpyxl
    raises IllegalCharacterError rather than writing one -- which killed this
    whole export at row 456 of 598. A viewer that dies on the data it exists to
    show is worse than no viewer.
    """
    if wert is None:
        return ""
    if isinstance(wert, bytes):
        return f"<{len(wert)} Bytes Binaerdaten>"
    if isinstance(wert, str):
        wert = ILLEGAL_CHARACTERS_RE.sub("", wert)
        if len(wert) > MAX_ZELLE:
            return f"{wert[:MAX_ZELLE]}… [{len(wert)} Zeichen, gekuerzt]"
    return wert


def _blatt_schreiben(wb: Workbook, name: str, zeilen: list[sqlite3.Row]) -> int:
    ws = wb.create_sheet(title=name[:31])
    if not zeilen:
        ws.append(["(diese Tabelle ist leer)"])
        return 0

    spalten = list(zeilen[0].keys())
    ws.append(spalten)
    for zelle in ws[1]:
        zelle.fill = KOPF_FUELLUNG
        zelle.font = KOPF_SCHRIFT
        zelle.alignment = Alignment(vertical="center")

    for zeile in zeilen:
        ws.append([_zelle(zeile[spalte]) for spalte in spalten])

    for index, spalte in enumerate(spalten, start=1):
        breite = max(len(str(spalte)), *(len(str(_zelle(z[spalte]))) for z in zeilen))
        ws.column_dimensions[get_column_letter(index)].width = min(max(breite + 2, 10), 60)

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    return len(zeilen)


def _uebersicht(wb: Workbook, db_pfad: Path, gezaehlt: dict[str, int]) -> None:
    """First sheet: what this file is, so it is readable without explanation."""
    ws = wb.create_sheet(title="Übersicht", index=0)
    ws.append(["Datenbank-Einblick — Transformation Signal Scanner"])
    ws["A1"].font = Font(size=14, bold=True)
    ws.append([])
    ws.append(["Quelle", str(db_pfad)])
    ws.append(["Erzeugt am", date.today().isoformat()])
    ws.append([])
    ws.append(["Hinweis", "Nur zum Ansehen. Änderungen hier wirken NICHT auf die Datenbank."])
    ws.append(
        ["Hinweis", f"Lange Texte sind auf {MAX_ZELLE} Zeichen gekürzt — Volltext nur in der DB."]
    )
    ws.append([])
    ws.append(["Tabelle", "Zeilen", "Was drinsteht"])
    for zelle in ws[9]:
        zelle.fill = KOPF_FUELLUNG
        zelle.font = KOPF_SCHRIFT

    erklaerung = {
        "findings": "Jede einzelne gefundene Meldung, roh. Wird nie geändert oder gelöscht.",
        "companies": "Die Firmenakten — je Unternehmen eine Zeile. Steht bei "
        "'aktive_meldungen' eine 0, hat der Muster-Erkenner den Namen geraten und die KI "
        "ihn später korrigiert; die Zeile bleibt als Beleg für diese Korrektur stehen.",
        "company_facts": "Was wir über eine Firma wissen, je Merkmal eine Zeile"
        " — auch die Passungswerte.",
        "finding_companies": "Welche Meldung zu welcher Firma gehört.",
        "assessments": "Jedes Urteil über eine Meldung: harte Regeln, Bewertung, Eskalation.",
        "events": "Zusammengefasste Ereignisse — mehrere Meldungen zum selben Vorgang.",
        "event_findings": "Welche Meldung zu welchem Ereignis gehört.",
        "company_status": "Zustand je Firma (neu, gemeldet, Kandidat).",
        "runs": "Jeder Programmlauf mit Kosten, Dauer und Status.",
        "stage_attempts": "Jede Stufe eines Laufs einzeln — hier steht, was schiefging.",
        "source_attempts": "Jeder Quellenabruf einzeln: erfolgreich, leer oder fehlgeschlagen.",
        "review_decisions": "Menschliche Freigaben und Ablehnungen.",
    }
    for name, anzahl in gezaehlt.items():
        ws.append([name, anzahl, erklaerung.get(name, "")])

    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 10
    ws.column_dimensions["C"].width = 75


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=PROJEKT / "data" / "scanner.db")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--open", action="store_true", help="Datei danach öffnen")
    args = parser.parse_args()

    if not args.db.exists():
        print(f"FEHLER: Datenbank nicht gefunden: {args.db}")
        return 1

    ziel = args.out or PROJEKT / "berichte" / f"{date.today().isoformat()}-datenbank-einblick.xlsx"
    ziel.parent.mkdir(parents=True, exist_ok=True)

    # Read-only URI: this script must never be the reason a number changes.
    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row

    wb = Workbook()
    wb.remove(wb.active)  # type: ignore[arg-type]

    gezaehlt: dict[str, int] = {}
    for name, sql in TABELLEN:
        try:
            zeilen = conn.execute(sql).fetchall()
        except sqlite3.Error as fehler:
            print(f"  Tabelle {name} uebersprungen: {fehler}")
            continue
        gezaehlt[name] = _blatt_schreiben(wb, name, zeilen)
        print(f"  {name}: {gezaehlt[name]} Zeilen")

    _uebersicht(wb, args.db, gezaehlt)
    conn.close()

    wb.save(ziel)
    print(f"\nGeschrieben: {ziel}")

    if args.open:
        subprocess.run(["open", str(ziel)], check=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
