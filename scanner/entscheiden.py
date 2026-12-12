"""Record a human review decision for one assessment (ADR-0013).

This command is the only door into ``review_decisions``. It offers no update
path on purpose: a correction is a new row, never an edit, so the trail of
who decided what and when stays readable. That trail is also the very data
that later calibrates the score weights in ``config/scoring.yaml``
(ADR-0012) — a table with edited rows would make that calibration wrong.

Run as: ``uv run python -m scanner.entscheiden <nummer> <entscheidung>
[--grund "..."]``
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import UTC, datetime

from scanner.anhaeufung import firma_entschieden
from scanner.claude import lade_yaml
from scanner.db import connect

# Values fixed by ADR-0013. "ausnahme_freigegeben" is the ventil from
# section 8.1 of the customer spec: a candidate rejected by an exclusion
# rule that a human pulls back in anyway.
ALLOWED_DECISIONS = ("freigegeben", "abgelehnt", "zurueckgestellt", "ausnahme_freigegeben")
ALLOWED_OUTCOMES = (
    "kontaktiert",
    "gespraech",
    "opportunity",
    "gewonnen",
    "verloren",
    # Worked through without a win or a loss: no interest, no answer, not
    # pursued further. Moves the row to the "Archiv" sheet (ADR-0039).
    "abgeschlossen",
)


class KaufmannsFehler(RuntimeError):
    """A problem to show in plain German — never a stack trace.

    Named for the audience: this program is operated from a business role, not
    from a development one, so this is the exception type whose message is
    written to be printed as-is.
    """


def _pruefe_entscheidung(wert: str) -> str:
    """Validate the decision word, or raise with the allowed list spelled out."""
    if wert not in ALLOWED_DECISIONS:
        erlaubt = ", ".join(ALLOWED_DECISIONS)
        raise KaufmannsFehler(f"'{wert}' ist keine gueltige Entscheidung. Erlaubt sind: {erlaubt}.")
    return wert


def _firmenkontext(conn: sqlite3.Connection, nummer: int) -> tuple[str, int | None]:
    """Return the reviewable name and optional resolved company id."""
    zeile = conn.execute(
        """
        SELECT COALESCE(companies.name, assessments.firma_name, 'Unbekannt') AS name,
               findings.company_id
        FROM assessments
        JOIN findings ON findings.id = assessments.finding_id
        LEFT JOIN companies ON companies.id = findings.company_id
        WHERE assessments.id = ?
        """,
        (nummer,),
    ).fetchone()
    if zeile is None:
        raise KaufmannsFehler(
            f"Nummer {nummer} steht in keinem Bericht. Bitte die Nummer aus der "
            "'Nr.'-Spalte der Excel-Datei verwenden."
        )
    company_id = int(zeile["company_id"]) if zeile["company_id"] is not None else None
    return str(zeile["name"]), company_id


def entscheiden(
    conn: sqlite3.Connection,
    nummer: int,
    entscheidung: str,
    grund: str | None,
    entschieden_von: str,
) -> str:
    """Insert one review_decisions row. Returns the company name for the confirmation.

    Deliberately a plain INSERT with no prior SELECT-then-UPDATE branch: the
    append-only rule from ADR-0013 has no update path to accidentally take.
    """
    entscheidung = _pruefe_entscheidung(entscheidung)
    firmenname, company_id = _firmenkontext(conn, nummer)
    jetzt = datetime.now(UTC).isoformat(timespec="seconds")
    conn.execute(
        """
        INSERT INTO review_decisions
            (assessment_id, entscheidung, begruendung, entschieden_von, entschieden_am)
        VALUES (?, ?, ?, ?, ?)
        """,
        (nummer, entscheidung, grund, entschieden_von, jetzt),
    )
    if company_id is not None:
        firma_entschieden(conn, company_id, entscheidung, run_id=None)
    conn.commit()
    return firmenname


def vertriebsergebnis(
    conn: sqlite3.Connection,
    nummer: int,
    outcome: str,
    notiz: str | None,
    erfasst_von: str,
    *,
    run_id: int | None = None,
) -> str:
    """Append one observable sales outcome without changing prior history."""
    if outcome not in ALLOWED_OUTCOMES:
        erlaubt = ", ".join(ALLOWED_OUTCOMES)
        raise KaufmannsFehler(f"'{outcome}' ist kein Vertriebsstatus. Erlaubt sind: {erlaubt}.")
    firmenname, company_id = _firmenkontext(conn, nummer)
    conn.execute(
        """INSERT INTO sales_outcomes
               (assessment_id, company_id, outcome, notiz, erfasst_von, erfasst_am, run_id)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            nummer,
            company_id,
            outcome,
            notiz,
            erfasst_von,
            datetime.now(UTC).isoformat(timespec="seconds"),
            run_id,
        ),
    )
    conn.commit()
    return firmenname


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scanner.entscheiden",
        description="Haelt eine Review-Entscheidung zu einem Kandidaten fest (ADR-0013).",
    )
    parser.add_argument(
        "nummer", type=int, help="Die Nummer aus dem Bericht (Spalte 'Nr.', assessments.id)."
    )
    parser.add_argument(
        "entscheidung",
        help=f"Eine von: {', '.join(ALLOWED_DECISIONS)}.",
    )
    parser.add_argument(
        "--grund", default=None, help="Optionale Begruendung fuer die Entscheidung."
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    lauf = lade_yaml("lauf.yaml")
    entschieden_von = lauf["entschieden_von"]

    conn = connect()
    try:
        firmenname = entscheiden(conn, args.nummer, args.entscheidung, args.grund, entschieden_von)
    except KaufmannsFehler as fehler:
        print(f"Fehler: {fehler}", file=sys.stderr)
        return 1
    finally:
        conn.close()

    print(f"Entscheidung gespeichert: {firmenname} -> {args.entscheidung}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
