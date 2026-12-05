"""Carry the reader's own entries from the previous workbook into the database.

The report is rebuilt from scratch on every run, so anything typed into the
columns that belong to the reader -- "Ihre Entscheidung", "Grund" (ADR-0036),
"Stand im Vertrieb", "Ihre Notiz" -- used to live in that one file and nowhere else. This
module reads the last workbook before the next one is written, so the entries
reappear in the new report against the same case (ADR-0028).

Three properties carry the design:

1. **Rows are matched on the finding, never on the assessment or the rank.**
   A finding is immutable (ADR-0003); an assessment is created anew whenever the
   prompt changes, and the rank changes every week. Either of those as the key
   would silently attach last week's note to a different company.
2. **Only changes are written.** `review_decisions` is append-only and is the
   data the score weights are meant to be calibrated against (ADR-0012). Writing
   an unchanged decision on every run would inflate that data twenty-fold and
   make the calibration wrong.
3. **Nothing here can stop a run.** A missing, damaged or older workbook
   produces a note in the run output and no exception (ADR-0018). The report of
   this week matters more than the entries of last week.

No model call, no network access, no cost.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from scanner import gruende
from scanner.claude import lade_yaml
from scanner.entscheiden import (
    ALLOWED_DECISIONS,
    ALLOWED_OUTCOMES,
    KaufmannsFehler,
    entscheiden,
    vertriebsergebnis,
)

# The column carrying the database key, and the three the reader owns.
SPALTE_SCHLUESSEL = "Fund-Nr."
SPALTE_ENTSCHEIDUNG = "Ihre Entscheidung"
SPALTE_GRUND = "Grund"
SPALTE_VERTRIEB = "Stand im Vertrieb"
SPALTE_NOTIZ = "Ihre Notiz"

# What the report writes into the decision column when no decision exists. Read
# back it means "nothing said", not a decision of its own.
KEINE_ENTSCHEIDUNG = "offen"


# Die Mappe lesen: Datei finden, Kopfzeile finden, Spalten nach Überschrift
# auflösen. Bis zum 13.09.2026 lagen diese vier Namen in `enrich`, weil die
# Namenssuche in dieselbe Datei zurückschrieb. Seit ADR-0030 tut sie das nicht
# mehr — die Mappe ist nur noch hier Eingabe, also gehören sie hierher.
class ExcelNichtLesbar(RuntimeError):
    """Raised when the workbook cannot be used as input — with a fixable reason."""


# The date a report carries in its name ("2026-12-05.xlsx",
# "2026-08-25-lauf-148.xlsx", or a renamed copy such as "Radar_2026-11-16.xlsx").
_DATUM_IM_NAMEN = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def _berichtsdatum(pfad: Path) -> date | None:
    treffer = _DATUM_IM_NAMEN.search(pfad.stem)
    if treffer is None:
        return None
    try:
        return date(int(treffer[1]), int(treffer[2]), int(treffer[3]))
    except ValueError:
        return None


def _juengster_bericht(berichte_dir: Path) -> Path:
    """The newest report in the folder, by the date in its file name.

    Not by modification time. In a shared folder anyone can open last month's
    report and type into it, which makes that file the most recently modified
    one; reading it would carry last month's state into this week's report.
    The modification time only breaks ties between reports of the same day.
    Files without a date in the name are not reports of this program and are
    ignored, so other workbooks may live in the same folder.
    """
    dateien = [
        (datum, p.stat().st_mtime, p)
        for p in berichte_dir.glob("*.xlsx")
        if not p.name.startswith("~$") and (datum := _berichtsdatum(p)) is not None
    ]
    if not dateien:
        raise ExcelNichtLesbar(
            f"In {berichte_dir} liegt kein Bericht dieses Programms. Zuerst einen Lauf ausführen."
        )
    return max(dateien)[2]


def _kopfzeile_finden(ws: Any) -> int:
    """Row number of the header, located by its content rather than by position.

    The header sits in row 2 normally and in row 3 when the partial-result
    banner is present. Hard-coding either one means the command works until the
    first incomplete run and then silently reads the wrong row.
    """
    for zeile in range(1, 6):
        if str(ws.cell(zeile, 1).value or "").strip() == "Rang":
            return zeile
    raise ExcelNichtLesbar(
        "Im Blatt 'Kandidaten' wurde keine Kopfzeile mit 'Rang' gefunden. "
        "Stammt die Datei aus diesem Programm?"
    )


def _spalten_nach_kopf(ws: Any, kopfzeile: int) -> dict[str, int]:
    """{header text: column number}. Never a fixed letter — columns move."""
    return {
        str(zelle.value).strip(): zelle.column for zelle in ws[kopfzeile] if zelle.value is not None
    }


@dataclass(frozen=True)
class Uebernahme:
    """What was carried over, in numbers a run summary can print."""

    datei: Path | None = None
    zeilen: int = 0
    entscheidungen: int = 0
    vertriebsstaende: int = 0
    notizen: int = 0
    gruende: int = 0
    hinweise: tuple[str, ...] = field(default_factory=tuple)

    def als_satz(self) -> str:
        """One line for the run output, in the operator's language."""
        if self.datei is None:
            return "Übernahme: kein früherer Bericht gefunden — nichts zu übernehmen."
        geaendert = self.entscheidungen + self.gruende + self.vertriebsstaende + self.notizen
        if geaendert == 0:
            # "Keine neuen Eintragungen" and "die Datei war nicht auswertbar" are
            # two different statements, and the second must not be printed as the
            # first -- the operator would read a silent failure as a quiet success.
            if self.hinweise:
                return f"Übernahme aus {self.datei.name}: nichts übernommen — siehe Hinweis."
            return f"Übernahme aus {self.datei.name}: keine neuen Eintragungen."
        teile = []
        if self.entscheidungen:
            teile.append(f"{self.entscheidungen} Entscheidung(en)")
        if self.gruende:
            teile.append(f"{self.gruende} Grund/Gründe")
        if self.vertriebsstaende:
            teile.append(f"{self.vertriebsstaende} Vertriebsstand/-stände")
        if self.notizen:
            teile.append(f"{self.notizen} Notiz(en)")
        return f"Übernahme aus {self.datei.name}: {', '.join(teile)} übernommen."


def _aktuelle_entscheidung(conn: sqlite3.Connection, finding_id: int) -> str:
    """The decision currently in force for a finding, resolved the way the report resolves it."""
    zeile = conn.execute(
        """
        SELECT rd.entscheidung FROM review_decisions rd
        JOIN assessments ra ON ra.id = rd.assessment_id
        WHERE ra.finding_id = ?
        ORDER BY rd.entschieden_am DESC, rd.id DESC LIMIT 1
        """,
        (finding_id,),
    ).fetchone()
    return str(zeile[0]) if zeile is not None else ""


def _aktueller_vertriebsstand(conn: sqlite3.Connection, finding_id: int) -> str:
    zeile = conn.execute(
        """
        SELECT so.outcome FROM sales_outcomes so
        JOIN assessments sa ON sa.id = so.assessment_id
        WHERE sa.finding_id = ?
        ORDER BY so.erfasst_am DESC, so.id DESC LIMIT 1
        """,
        (finding_id,),
    ).fetchone()
    return str(zeile[0]) if zeile is not None else ""


def _aktuelle_notiz(conn: sqlite3.Connection, finding_id: int) -> str:
    zeile = conn.execute(
        "SELECT notiz FROM report_notizen WHERE finding_id = ? ORDER BY id DESC LIMIT 1",
        (finding_id,),
    ).fetchone()
    return str(zeile[0]) if zeile is not None else ""


def _neueste_bewertung(conn: sqlite3.Connection, finding_id: int) -> int | None:
    """The assessment a new decision or outcome should hang on.

    The newest one, because that is the judgement the reader saw in the sheet
    they were writing in. The report resolves both tables per finding anyway, so
    an older assessment would carry the entry equally well -- but the newest
    keeps the row that records "what was on screen when this was decided"
    truthful.
    """
    zeile = conn.execute(
        "SELECT id FROM assessments WHERE finding_id = ? ORDER BY id DESC LIMIT 1",
        (finding_id,),
    ).fetchone()
    return int(zeile[0]) if zeile is not None else None


def notiz_speichern(
    conn: sqlite3.Connection,
    finding_id: int,
    notiz: str,
    erfasst_von: str,
    *,
    run_id: int | None = None,
) -> None:
    """Append one note. An empty string is a valid note: it means "cleared"."""
    conn.execute(
        """INSERT INTO report_notizen (finding_id, notiz, erfasst_von, erfasst_am, run_id)
           VALUES (?, ?, ?, ?, ?)""",
        (
            finding_id,
            notiz,
            erfasst_von,
            datetime.now(UTC).isoformat(timespec="seconds"),
            run_id,
        ),
    )
    conn.commit()


def _text(zelle: Any) -> str:
    return str(zelle.value or "").strip()


def _fundnummer(zelle: Any) -> int | None:
    """The key of this row, or None if the cell holds anything else.

    Excel hands back an int for a number and a str for a number somebody
    re-typed; both are accepted. Anything else means the column was overwritten,
    and guessing which case was meant would be worse than skipping the row.
    """
    wert = zelle.value
    if isinstance(wert, int):
        return wert
    if isinstance(wert, float) and wert.is_integer():
        return int(wert)
    text = str(wert or "").strip()
    if text.isdigit():
        return int(text)
    return None


def aus_vorherigem_bericht(
    conn: sqlite3.Connection,
    run_id: int | None = None,
    *,
    berichte_dir: Path | None = None,
    pfad: Path | None = None,
    config_dir: Path | None = None,
) -> Uebernahme:
    """Read the newest workbook and write back what the reader changed in it.

    Returns what happened instead of raising: the caller is a report run, and a
    problem with last week's file must not cost this week's report.
    """
    try:
        ziel = pfad or _juengster_bericht(berichte_dir or Path("berichte"))
    except ExcelNichtLesbar:
        return Uebernahme()
    if not ziel.exists():
        return Uebernahme()

    hinweise: list[str] = []

    # Excel keeps the file readable while it is open, but unsaved edits live in
    # memory only. Reading them is impossible; saying so is not.
    if ziel.with_name(f"~${ziel.name}").exists():
        hinweise.append(
            f"{ziel.name} ist gerade in Excel geöffnet. Noch nicht gespeicherte "
            "Eintragungen können nicht übernommen werden."
        )

    try:
        wb = load_workbook(ziel, data_only=True)
    except Exception as fehler:  # noqa: BLE001 - a damaged file must not stop the run
        return Uebernahme(
            datei=ziel,
            hinweise=(
                f"{ziel.name} konnte nicht gelesen werden ({type(fehler).__name__}). "
                "Der Bericht wird trotzdem erstellt, Eintragungen daraus fehlen.",
            ),
        )

    try:
        if "Kandidaten" not in wb.sheetnames:
            return Uebernahme(
                datei=ziel,
                hinweise=(f"In {ziel.name} gibt es kein Blatt 'Kandidaten'.",),
            )
        ws = wb["Kandidaten"]
        try:
            kopfzeile = _kopfzeile_finden(ws)
        except ExcelNichtLesbar as fehler:
            return Uebernahme(datei=ziel, hinweise=(str(fehler),))
        spalten = _spalten_nach_kopf(ws, kopfzeile)

        if SPALTE_SCHLUESSEL not in spalten:
            return Uebernahme(
                datei=ziel,
                hinweise=(
                    f"{ziel.name} stammt aus einer älteren Fassung und hat noch keine "
                    f"Spalte '{SPALTE_SCHLUESSEL}'. Eintragungen daraus lassen sich keiner "
                    "Zeile zuordnen und werden nicht übernommen. Ab diesem Bericht "
                    "funktioniert es.",
                ),
            )

        lauf_cfg = lade_yaml("lauf.yaml", config_dir)
        erfasst_von = str(lauf_cfg.get("entschieden_von", "excel"))
        grund_liste = gruende.lade_gruende(config_dir)

        gelesen = 0
        entscheidungen = 0
        grund_anzahl = 0
        vertriebsstaende = 0
        notizen = 0

        for zeile in range(kopfzeile + 1, ws.max_row + 1):
            finding_id = _fundnummer(ws.cell(zeile, spalten[SPALTE_SCHLUESSEL]))
            if finding_id is None:
                continue
            gelesen += 1

            bewertung_id = _neueste_bewertung(conn, finding_id)
            if bewertung_id is None:
                hinweise.append(
                    f"Zeile {zeile}: Fund {finding_id} steht nicht in dieser Datenbank."
                )
                continue

            if SPALTE_ENTSCHEIDUNG in spalten:
                entscheidungen += _uebernimm_entscheidung(
                    conn,
                    finding_id=finding_id,
                    bewertung_id=bewertung_id,
                    wert=_text(ws.cell(zeile, spalten[SPALTE_ENTSCHEIDUNG])),
                    zeile=zeile,
                    erfasst_von=erfasst_von,
                    hinweise=hinweise,
                )

            if SPALTE_GRUND in spalten:
                grund_anzahl += _uebernimm_grund(
                    conn,
                    finding_id=finding_id,
                    wert=_text(ws.cell(zeile, spalten[SPALTE_GRUND])),
                    zeile=zeile,
                    erfasst_von=erfasst_von,
                    run_id=run_id,
                    grund_liste=grund_liste,
                    hinweise=hinweise,
                )

            if SPALTE_VERTRIEB in spalten:
                vertriebsstaende += _uebernimm_vertrieb(
                    conn,
                    finding_id=finding_id,
                    bewertung_id=bewertung_id,
                    wert=_text(ws.cell(zeile, spalten[SPALTE_VERTRIEB])),
                    zeile=zeile,
                    erfasst_von=erfasst_von,
                    run_id=run_id,
                    hinweise=hinweise,
                )

            if SPALTE_NOTIZ in spalten:
                notiz = _text(ws.cell(zeile, spalten[SPALTE_NOTIZ]))
                if notiz != _aktuelle_notiz(conn, finding_id):
                    notiz_speichern(conn, finding_id, notiz, erfasst_von, run_id=run_id)
                    notizen += 1
    finally:
        wb.close()

    return Uebernahme(
        datei=ziel,
        zeilen=gelesen,
        entscheidungen=entscheidungen,
        vertriebsstaende=vertriebsstaende,
        notizen=notizen,
        gruende=grund_anzahl,
        hinweise=tuple(hinweise),
    )


def _uebernimm_entscheidung(
    conn: sqlite3.Connection,
    *,
    finding_id: int,
    bewertung_id: int,
    wert: str,
    zeile: int,
    erfasst_von: str,
    hinweise: list[str],
) -> int:
    """One decision cell. Returns 1 if it was written, 0 otherwise."""
    vorher = _aktuelle_entscheidung(conn, finding_id)
    if not wert or wert == KEINE_ENTSCHEIDUNG:
        # "offen" against a decision already on record is somebody clearing it.
        # There is no value in ALLOWED_DECISIONS for that, and inventing one
        # would change what the review history means -- so it is reported
        # instead of being either performed or swallowed.
        if vorher:
            hinweise.append(
                f"Zeile {zeile}: steht wieder auf '{KEINE_ENTSCHEIDUNG}', in der Datenbank "
                f"steht '{vorher}'. Eine Entscheidung lässt sich nicht zurücknehmen — "
                f"'{vorher}' bleibt bestehen."
            )
        return 0
    if wert not in ALLOWED_DECISIONS:
        hinweise.append(
            f"Zeile {zeile}: '{wert}' ist keine gültige Entscheidung und wurde übergangen. "
            f"Erlaubt sind: {', '.join(ALLOWED_DECISIONS)}."
        )
        return 0
    if wert == vorher:
        return 0
    try:
        entscheiden(conn, bewertung_id, wert, "aus der Excel-Datei übernommen", erfasst_von)
    except KaufmannsFehler as fehler:
        hinweise.append(f"Zeile {zeile}: {fehler}")
        return 0
    return 1


def _uebernimm_grund(
    conn: sqlite3.Connection,
    *,
    finding_id: int,
    wert: str,
    zeile: int,
    erfasst_von: str,
    run_id: int | None,
    grund_liste: tuple[gruende.Grund, ...],
    hinweise: list[str],
) -> int:
    """One reason cell. Returns 1 if it was written, 0 otherwise.

    An emptied cell is written as a cleared reason, like an emptied note: a
    reason picked by mistake has to be removable, and unlike a decision it
    feeds no calibration count that a retraction would falsify.
    """
    if wert:
        schluessel = gruende.als_schluessel(wert, grund_liste)
        if schluessel is None:
            hinweise.append(
                f"Zeile {zeile}: '{wert}' steht nicht in der Liste der Gründe und wurde "
                f"übergangen. Erlaubt sind: {', '.join(gruende.auswahl(grund_liste))}. "
                "Freie Worte gehören in „Ihre Notiz“."
            )
            return 0
    else:
        schluessel = ""
    if schluessel == gruende.aktueller_grund(conn, finding_id):
        return 0
    gruende.grund_speichern(conn, finding_id, schluessel, erfasst_von, run_id=run_id)
    return 1


def _uebernimm_vertrieb(
    conn: sqlite3.Connection,
    *,
    finding_id: int,
    bewertung_id: int,
    wert: str,
    zeile: int,
    erfasst_von: str,
    run_id: int | None,
    hinweise: list[str],
) -> int:
    """One sales-status cell. Returns 1 if it was written, 0 otherwise."""
    if not wert:
        return 0
    if wert not in ALLOWED_OUTCOMES:
        hinweise.append(
            f"Zeile {zeile}: '{wert}' ist kein gültiger Vertriebsstand und wurde übergangen. "
            f"Erlaubt sind: {', '.join(ALLOWED_OUTCOMES)}."
        )
        return 0
    if wert == _aktueller_vertriebsstand(conn, finding_id):
        return 0
    try:
        vertriebsergebnis(
            conn,
            bewertung_id,
            wert,
            "aus der Excel-Datei übernommen",
            erfasst_von,
            run_id=run_id,
        )
    except KaufmannsFehler as fehler:
        hinweise.append(f"Zeile {zeile}: {fehler}")
        return 0
    return 1


__all__ = ["Uebernahme", "aus_vorherigem_bericht", "notiz_speichern"]
