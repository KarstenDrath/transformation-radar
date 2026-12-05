#!/usr/bin/env python3
"""Export the whole database into one workbook, one sheet per table.

Purpose is showing, not processing: in a meeting it is far easier to scroll a
sheet than to explain a database. Full article texts are truncated -- a cell
holding 40,000 characters makes the sheet unusable and Excel refuses anything
past 32,767 anyway.

This is a viewing copy. The database stays the source of truth.
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

WURZEL = Path(__file__).resolve().parent.parent
DB = WURZEL / "data" / "scanner.db"
AUSGABE = WURZEL / "berichte"

BLAU_DUNKEL = "1B2C47"
ZEBRA = "F3F6FA"
SCHRIFT = "Geist"

# Excel's own hard cap is 32,767 characters per cell. Long before that a cell
# stops being readable, so the practical limit is much lower.
MAX_ZELLE = 900

# Rows per sheet. The article table alone would otherwise make the file slow to
# open on a laptop during a meeting -- the worst possible moment.
MAX_ZEILEN = 5000

# Tables that only record internal retry bookkeeping. They explain nothing to a
# reader and would triple the file size.
UEBERSPRINGEN = {"item_attempts", "schema_version"}

ERKLAERUNG = {
    "findings": "Jeder gefundene Artikel. Eine Zeile ist ein Artikel, so wie er abgerufen wurde.",
    "assessments": "Jedes Urteil über einen Artikel. Mehrere Zeilen je Artikel sind möglich — "
    "jede Stufe urteilt einmal, und bei geänderter Prompt-Fassung kommt eine "
    "neue Zeile dazu. Es gilt immer die jüngste.",
    "companies": "Die Firmenakte. Wächst über die Zeit, unabhängig vom einzelnen Artikel.",
    "company_facts": "Einzelne belegte Merkmale einer Firma — Branche, Größe, Eigentümer — "
    "je mit Quelle, Rang und Haltbarkeitsdatum.",
    "company_status": "Der Bearbeitungsstand einer Firma im Vertrieb.",
    "contacts": "Ansprechpartner. Bewusst leer: nicht gebaut in dieser Ausbaustufe.",
    "events": "Vorgänge. Mehrere Meldungen zur selben Firma und Anlassart innerhalb von "
    "21 Tagen sind ein Vorgang, nicht mehrere.",
    "event_findings": "Welcher Artikel zu welchem Vorgang gehört.",
    "finding_companies": "Welcher Artikel welche Firma erwähnt.",
    "generated_texts": "Die erzeugten Gesprächsaufhänger.",
    "runs": "Jeder Lauf mit Stufe, Status, Dauer und Kosten.",
    "source_attempts": "Jeder Abrufversuch je Quelle — auch die gescheiterten.",
    "stage_attempts": "Jeder Stufendurchlauf mit Ergebnis.",
    "evals": "Messungen gegen Handurteile. Noch leer.",
    "review_decisions": "Freigaben und Ablehnungen aus der Durchsicht.",
    "review_gruende": "Der Grund zu einer Entscheidung, als Schlüssel aus "
    "config/ablehnungsgruende.yaml (ADR-0036).",
    "sales_outcomes": "Rückmeldungen aus dem Vertrieb. Noch leer — hier entsteht später "
    "die Eichung der Rangfolge.",
}


def _kuerzen(wert: object) -> object:
    if isinstance(wert, str) and len(wert) > MAX_ZELLE:
        return wert[:MAX_ZELLE] + f" […] (gekürzt, im Original {len(wert):,} Zeichen)"
    if isinstance(wert, bytes):
        return f"({len(wert):,} Byte Binärdaten)"
    return wert


def main() -> int:
    if not DB.exists():
        print(f"Datenbank fehlt: {DB}", file=sys.stderr)
        return 1
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row

    tabellen = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        if r[0] not in UEBERSPRINGEN
    ]

    wb = Workbook()
    wb.remove(wb.active)

    # Front sheet first: without it the reader faces eighteen tab names and no
    # way in.
    ws = wb.create_sheet("Inhalt")
    ws.sheet_properties.tabColor = BLAU_DUNKEL
    ws.column_dimensions["A"].width = 3
    ws.column_dimensions["B"].width = 24
    ws.column_dimensions["C"].width = 13
    ws.column_dimensions["D"].width = 88
    ws["B2"] = "Die Datenbank als Arbeitsmappe"
    ws["B2"].font = Font(name=SCHRIFT, size=17, bold=True, color=BLAU_DUNKEL)
    ws["B3"] = (
        f"Ansichtskopie vom {date.today().strftime('%d.%m.%Y')}. Ein Blatt je Tabelle. "
        f"Lange Texte sind auf {MAX_ZELLE} Zeichen gekürzt, Blätter auf "
        f"{MAX_ZEILEN:,} Zeilen — die Datenbank selbst bleibt vollständig."
    )
    ws["B3"].font = Font(name=SCHRIFT, size=9.5, color="5a6580")
    ws.merge_cells("B3:D3")
    for spalte, kopf in enumerate(("Tabelle", "Zeilen", "Was darin steht"), start=2):
        c = ws.cell(5, spalte, kopf)
        c.font = Font(name=SCHRIFT, size=10, bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=BLAU_DUNKEL)

    zeile = 6
    for tabelle in tabellen:
        anzahl = conn.execute(f'SELECT COUNT(*) FROM "{tabelle}"').fetchone()[0]
        ws.cell(zeile, 2, tabelle).font = Font(name=SCHRIFT, size=10, bold=True)
        ws.cell(zeile, 3, anzahl).font = Font(name=SCHRIFT, size=10)
        t = ws.cell(zeile, 4, ERKLAERUNG.get(tabelle, ""))
        t.font = Font(name=SCHRIFT, size=9.5)
        t.alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[zeile].height = 26
        zeile += 1
    ws.freeze_panes = "B6"

    for tabelle in tabellen:
        blatt = wb.create_sheet(tabelle[:31])
        spalten = [r[1] for r in conn.execute(f'PRAGMA table_info("{tabelle}")')]
        for i, name in enumerate(spalten, start=1):
            c = blatt.cell(1, i, name)
            c.font = Font(name=SCHRIFT, size=9.5, bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor=BLAU_DUNKEL)
            c.alignment = Alignment(vertical="center")
        blatt.row_dimensions[1].height = 20

        n = 0
        for n, row in enumerate(  # noqa: B007
            conn.execute(f'SELECT * FROM "{tabelle}" LIMIT {MAX_ZEILEN}'), start=2
        ):
            for i, wert in enumerate(row, start=1):
                c = blatt.cell(n, i, _kuerzen(wert))
                c.font = Font(name=SCHRIFT, size=9)
                c.alignment = Alignment(vertical="top")
                if n % 2 == 0:
                    c.fill = PatternFill("solid", fgColor=ZEBRA)

        for i, name in enumerate(spalten, start=1):
            breite = (
                34
                if name in ("roh_text", "begruendung", "belegzitat", "text")
                else min(max(12, len(name) + 4), 30)
            )
            blatt.column_dimensions[get_column_letter(i)].width = breite
        if n >= 2:
            blatt.auto_filter.ref = f"A1:{get_column_letter(len(spalten))}{n}"
        blatt.freeze_panes = "A2"

    AUSGABE.mkdir(exist_ok=True)
    pfad = AUSGABE / f"{date.today().isoformat()}-Datenbank-Ansicht.xlsx"
    wb.save(pfad)
    print(f"Datenbank-Ansicht erstellt: {pfad}")
    print(f"  {len(tabellen)} Tabellen, {len(wb.sheetnames)} Blätter")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
