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

from scanner import excel, gruende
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
# In the "Aussortiert" sheet: "ja" brings a case back into the work list
# (ADR-0039).
SPALTE_ZURUECKHOLEN = "Zurückholen"
ZURUECKHOLEN_JA = frozenset({"ja", "x", "j", "yes"})

# Free-text working fields, by column header -> key in `report_eingaben`.
EINGABE_FELDER = {"Lead": "lead", "Nächster Schritt": "naechster_schritt"}

# What the report writes into the decision column when no decision exists. Read
# back it means "nothing said", not a decision of its own.
KEINE_ENTSCHEIDUNG = "offen"
# Both kinds of release put a case on "In Arbeit"; neither is written twice.
FREIGABEN = frozenset({"freigegeben", "ausnahme_freigegeben"})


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


def _kopfzeile_finden(ws: Any) -> int | None:
    """Row number of the header, located by its content rather than by position.

    The header sits in row 2 normally and in row 3 when the partial-result
    banner is present. Hard-coding either one means the command works until the
    first incomplete run and then silently reads the wrong row.

    A header is a row carrying the key column anywhere, or "Rang" in the first
    column -- the second so that a work sheet whose key column was deleted is
    still recognised and reported rather than skipped in silence. None means
    the sheet is not a list of cases (the overview, the legend).
    """
    for zeile in range(1, 6):
        werte = [str(zelle.value or "").strip() for zelle in ws[zeile]]
        if SPALTE_SCHLUESSEL in werte or (werte and werte[0] == "Rang"):
            return zeile
    return None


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
    eingaben: int = 0
    zurueckgeholt: int = 0
    hinweise: tuple[str, ...] = field(default_factory=tuple)

    def als_satz(self) -> str:
        """One line for the run output, in the operator's language."""
        if self.datei is None:
            return "Übernahme: kein früherer Bericht gefunden — nichts zu übernehmen."
        geaendert = (
            self.entscheidungen
            + self.gruende
            + self.vertriebsstaende
            + self.notizen
            + self.eingaben
            + self.zurueckgeholt
        )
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
        if self.eingaben:
            teile.append(f"{self.eingaben} Angabe(n) zu Lead und nächstem Schritt")
        if self.zurueckgeholt:
            teile.append(f"{self.zurueckgeholt} zurückgeholte(r) Fall/Fälle")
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


def aktuelle_eingabe(conn: sqlite3.Connection, finding_id: int, feld: str) -> str:
    zeile = conn.execute(
        """SELECT wert FROM report_eingaben WHERE finding_id = ? AND feld = ?
           ORDER BY id DESC LIMIT 1""",
        (finding_id, feld),
    ).fetchone()
    return str(zeile[0]) if zeile is not None else ""


def eingabe_speichern(
    conn: sqlite3.Connection,
    finding_id: int,
    feld: str,
    wert: str,
    erfasst_von: str,
    *,
    run_id: int | None = None,
) -> None:
    """Append one working-field value. An empty string means "cleared"."""
    conn.execute(
        """INSERT INTO report_eingaben (finding_id, feld, wert, erfasst_von, erfasst_am, run_id)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            finding_id,
            feld,
            wert,
            erfasst_von,
            datetime.now(UTC).isoformat(timespec="seconds"),
            run_id,
        ),
    )
    conn.commit()


def _hat_inhaltsbewertung(conn: sqlite3.Connection, finding_id: int) -> bool:
    zeile = conn.execute(
        """SELECT 1 FROM assessments
           WHERE finding_id = ? AND stufe IN ('classify', 'escalate') LIMIT 1""",
        (finding_id,),
    ).fetchone()
    return zeile is not None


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
        lauf_cfg = lade_yaml("lauf.yaml", config_dir)
        erfasst_von = str(lauf_cfg.get("entschieden_von", "excel"))
        grund_liste = gruende.lade_gruende(config_dir)
        zaehler = _Zaehler()

        # ADR-0039: a case stands on exactly one of several sheets --
        # "Kandidaten", "In Arbeit", "Archiv", "Aussortiert" -- and the reader
        # writes wherever it stands. Every sheet with a "Fund-Nr." column is
        # read; which one a row came from does not matter, because the key is
        # the finding, not the sheet.
        blaetter_mit_schluessel = 0
        for blatt in wb.sheetnames:
            ws = wb[blatt]
            kopfzeile = _kopfzeile_finden(ws)
            if kopfzeile is None:
                continue
            spalten = _spalten_nach_kopf(ws, kopfzeile)
            if SPALTE_SCHLUESSEL not in spalten:
                hinweise.append(
                    f"Das Blatt '{blatt}' in {ziel.name} stammt aus einer älteren Fassung und "
                    f"hat noch keine Spalte '{SPALTE_SCHLUESSEL}'. Eintragungen daraus lassen "
                    "sich keiner Zeile zuordnen und werden nicht übernommen. Ab diesem "
                    "Bericht funktioniert es."
                )
                continue
            blaetter_mit_schluessel += 1
            _blatt_uebernehmen(
                conn,
                ws,
                blatt=blatt,
                kopfzeile=kopfzeile,
                spalten=spalten,
                run_id=run_id,
                erfasst_von=erfasst_von,
                grund_liste=grund_liste,
                zaehler=zaehler,
                hinweise=hinweise,
            )
        if blaetter_mit_schluessel == 0 and not hinweise:
            hinweise.append(f"In {ziel.name} gibt es kein Blatt mit der Spalte 'Fund-Nr.'.")
    finally:
        wb.close()

    return Uebernahme(
        datei=ziel,
        zeilen=zaehler.zeilen,
        entscheidungen=zaehler.entscheidungen,
        vertriebsstaende=zaehler.vertriebsstaende,
        notizen=zaehler.notizen,
        gruende=zaehler.gruende,
        eingaben=zaehler.eingaben,
        zurueckgeholt=zaehler.zurueckgeholt,
        hinweise=tuple(hinweise),
    )


@dataclass
class _Zaehler:
    zeilen: int = 0
    entscheidungen: int = 0
    vertriebsstaende: int = 0
    notizen: int = 0
    gruende: int = 0
    eingaben: int = 0
    zurueckgeholt: int = 0
    gesehen: set[int] = field(default_factory=set)


def _blatt_uebernehmen(
    conn: sqlite3.Connection,
    ws: Any,
    *,
    blatt: str,
    kopfzeile: int,
    spalten: dict[str, int],
    run_id: int | None,
    erfasst_von: str,
    grund_liste: tuple[gruende.Grund, ...],
    zaehler: _Zaehler,
    hinweise: list[str],
) -> None:
    for zeile in range(kopfzeile + 1, ws.max_row + 1):
        finding_id = _fundnummer(ws.cell(zeile, spalten[SPALTE_SCHLUESSEL]))
        if finding_id is None:
            continue
        ort = f"{blatt}, Zeile {zeile}"
        # A row copied into a second sheet would be read twice, and the second
        # copy would silently overwrite the first. The first one wins, and the
        # copy is reported.
        if finding_id in zaehler.gesehen:
            hinweise.append(
                f"{ort}: Fund {finding_id} steht mehrfach in der Mappe. Übernommen wurde nur "
                "die erste Zeile."
            )
            continue
        zaehler.gesehen.add(finding_id)
        zaehler.zeilen += 1

        bewertung_id = _neueste_bewertung(conn, finding_id)
        if bewertung_id is None:
            hinweise.append(f"{ort}: Fund {finding_id} steht nicht in dieser Datenbank.")
            continue

        def zelle(kopf: str, _zeile: int = zeile) -> str | None:
            return _text(ws.cell(_zeile, spalten[kopf])) if kopf in spalten else None

        if (wert := zelle(SPALTE_ENTSCHEIDUNG)) is not None:
            zaehler.entscheidungen += _uebernimm_entscheidung(
                conn,
                finding_id=finding_id,
                bewertung_id=bewertung_id,
                wert=wert,
                ort=ort,
                erfasst_von=erfasst_von,
                hinweise=hinweise,
            )

        if (wert := zelle(SPALTE_ZURUECKHOLEN)) is not None:
            zaehler.zurueckgeholt += _uebernimm_zurueckholen(
                conn,
                finding_id=finding_id,
                bewertung_id=bewertung_id,
                wert=wert,
                ort=ort,
                erfasst_von=erfasst_von,
                hinweise=hinweise,
            )

        if (wert := zelle(SPALTE_GRUND)) is not None:
            zaehler.gruende += _uebernimm_grund(
                conn,
                finding_id=finding_id,
                wert=wert,
                ort=ort,
                erfasst_von=erfasst_von,
                run_id=run_id,
                grund_liste=grund_liste,
                hinweise=hinweise,
            )

        if (wert := zelle(SPALTE_VERTRIEB)) is not None:
            zaehler.vertriebsstaende += _uebernimm_vertrieb(
                conn,
                finding_id=finding_id,
                bewertung_id=bewertung_id,
                wert=wert,
                ort=ort,
                erfasst_von=erfasst_von,
                run_id=run_id,
                hinweise=hinweise,
            )

        if (notiz := zelle(SPALTE_NOTIZ)) is not None and notiz != _aktuelle_notiz(
            conn, finding_id
        ):
            notiz_speichern(conn, finding_id, notiz, erfasst_von, run_id=run_id)
            zaehler.notizen += 1

        for kopf, feld_name in EINGABE_FELDER.items():
            wert = zelle(kopf)
            if wert is not None and wert != aktuelle_eingabe(conn, finding_id, feld_name):
                eingabe_speichern(conn, finding_id, feld_name, wert, erfasst_von, run_id=run_id)
                zaehler.eingaben += 1


def _uebernimm_entscheidung(
    conn: sqlite3.Connection,
    *,
    finding_id: int,
    bewertung_id: int,
    wert: str,
    ort: str,
    erfasst_von: str,
    hinweise: list[str],
) -> int:
    """One decision cell. Returns 1 if it was written, 0 otherwise.

    The menu offers words, not stored keys (`excel.ENTSCHEIDUNGEN`). "in Arbeit"
    becomes the ordinary release when the content judgement reached the case,
    the exception release from ADR-0013 when a hard rule stopped it first --
    the same split as "Zurückholen". Older workbooks still carry the stored
    keys; those are read as they are.
    """
    vorher = _aktuelle_entscheidung(conn, finding_id)
    if wert.strip().lower() == "in arbeit":
        if vorher in FREIGABEN:
            return 0
        wert = "freigegeben" if _hat_inhaltsbewertung(conn, finding_id) else "ausnahme_freigegeben"
    elif wert.strip() == "zurückgestellt":
        wert = "zurueckgestellt"
    if not wert or wert == KEINE_ENTSCHEIDUNG:
        # "offen" against a decision already on record is somebody clearing it.
        # There is no value in ALLOWED_DECISIONS for that, and inventing one
        # would change what the review history means -- so it is reported
        # instead of being either performed or swallowed.
        if vorher:
            hinweise.append(
                f"{ort}: steht wieder auf '{KEINE_ENTSCHEIDUNG}', in der Datenbank "
                f"steht '{vorher}'. Eine Entscheidung lässt sich nicht zurücknehmen — "
                f"'{vorher}' bleibt bestehen."
            )
        return 0
    if wert not in ALLOWED_DECISIONS:
        hinweise.append(
            f"{ort}: '{wert}' ist keine gültige Entscheidung und wurde übergangen. "
            f"Erlaubt sind: {', '.join(excel.ENTSCHEIDUNGEN)}."
        )
        return 0
    if wert == vorher:
        return 0
    try:
        entscheiden(conn, bewertung_id, wert, "aus der Excel-Datei übernommen", erfasst_von)
    except KaufmannsFehler as fehler:
        hinweise.append(f"{ort}: {fehler}")
        return 0
    return 1


def _uebernimm_zurueckholen(
    conn: sqlite3.Connection,
    *,
    finding_id: int,
    bewertung_id: int,
    wert: str,
    ort: str,
    erfasst_von: str,
    hinweise: list[str],
) -> int:
    """One cell of "Zurückholen" in the "Aussortiert" sheet (ADR-0039).

    "ja" records a release. Which kind depends on why the case was out: a
    case the content judgement never reached -- a hard rule stopped it --
    needs the exception release from ADR-0013, anything else the ordinary
    one. Returns 1 if a decision was written.
    """
    if not wert:
        return 0
    if wert.lower() not in ZURUECKHOLEN_JA:
        hinweise.append(
            f"{ort}: '{wert}' in „{SPALTE_ZURUECKHOLEN}“ wurde übergangen. "
            "Zum Zurückholen „ja“ eintragen."
        )
        return 0
    if _aktuelle_entscheidung(conn, finding_id) in FREIGABEN:
        return 0
    entscheidung = (
        "freigegeben" if _hat_inhaltsbewertung(conn, finding_id) else "ausnahme_freigegeben"
    )
    try:
        entscheiden(conn, bewertung_id, entscheidung, "aus „Aussortiert“ zurückgeholt", erfasst_von)
    except KaufmannsFehler as fehler:
        hinweise.append(f"{ort}: {fehler}")
        return 0
    return 1


def _uebernimm_grund(
    conn: sqlite3.Connection,
    *,
    finding_id: int,
    wert: str,
    ort: str,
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
                f"{ort}: '{wert}' steht nicht in der Liste der Gründe und wurde "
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
    ort: str,
    erfasst_von: str,
    run_id: int | None,
    hinweise: list[str],
) -> int:
    """One sales-status cell. Returns 1 if it was written, 0 otherwise."""
    if not wert:
        return 0
    if wert not in ALLOWED_OUTCOMES:
        hinweise.append(
            f"{ort}: '{wert}' ist kein gültiger Vertriebsstand und wurde übergangen. "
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
        hinweise.append(f"{ort}: {fehler}")
        return 0
    return 1


__all__ = [
    "Uebernahme",
    "aktuelle_eingabe",
    "aus_vorherigem_bericht",
    "eingabe_speichern",
    "notiz_speichern",
]
