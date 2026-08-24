from __future__ import annotations

import sqlite3
from pathlib import Path

from scanner import entscheiden
from scanner.anhaeufung import STATUS_ENTSCHIEDEN, STATUS_RUHEND, aktueller_status
from scanner.db import connect, init_schema


def _seed(tmp_path: Path, *, resolved: bool = True) -> tuple[sqlite3.Connection, int, int | None]:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe) VALUES ('2026-08-06', 'test')"
    ).lastrowid
    company_id = None
    if resolved:
        company_id = conn.execute(
            """INSERT INTO companies (name, name_normalisiert, erstmals_gesehen)
               VALUES ('Beispiel Werke GmbH', 'beispiel werke', '2026-08-06')"""
        ).lastrowid
    finding_id = conn.execute(
        """INSERT INTO findings
           (company_id, titel, quelle_url, quelle_domain, roh_text, url_hash,
            inhalt_hash, gefunden_am, run_id)
           VALUES (?, 'Umbau', 'https://example.com/a', 'example.com', 'Text',
                   'u', 'i', '2026-08-06', ?)""",
        (company_id, run_id),
    ).lastrowid
    assessment_id = conn.execute(
        """INSERT INTO assessments
           (finding_id, stufe, ergebnis, firma_name, bewertet_am, run_id)
           VALUES (?, 'classify', 'zielsignal', 'Modellname AG', '2026-08-06', ?)""",
        (finding_id, run_id),
    ).lastrowid
    conn.commit()
    assert assessment_id is not None
    return conn, int(assessment_id), int(company_id) if company_id is not None else None


def test_review_schreibt_historie_und_firmenzustand(tmp_path: Path) -> None:
    conn, assessment_id, company_id = _seed(tmp_path)
    assert company_id is not None

    name = entscheiden.entscheiden(conn, assessment_id, "abgelehnt", "kein Bedarf", "Test")

    assert name == "Beispiel Werke GmbH"
    entscheidung = conn.execute("SELECT entscheidung, begruendung FROM review_decisions").fetchone()
    assert tuple(entscheidung) == ("abgelehnt", "kein Bedarf")
    status = aktueller_status(conn, company_id)
    assert status is not None
    assert status["zustand"] == STATUS_RUHEND
    historie = conn.execute(
        "SELECT zustand FROM company_status WHERE company_id = ? ORDER BY id", (company_id,)
    ).fetchall()
    assert [row[0] for row in historie] == [STATUS_ENTSCHIEDEN, STATUS_RUHEND]


def test_unknown_company_remains_reviewable_and_sales_outcome_is_append_only(
    tmp_path: Path,
) -> None:
    conn, assessment_id, company_id = _seed(tmp_path, resolved=False)
    assert company_id is None

    assert (
        entscheiden.entscheiden(conn, assessment_id, "freigegeben", None, "Test") == "Modellname AG"
    )
    assert (
        entscheiden.vertriebsergebnis(conn, assessment_id, "gespraech", "Termin vereinbart", "Test")
        == "Modellname AG"
    )
    assert entscheiden.vertriebsergebnis(conn, assessment_id, "opportunity", None, "Test") == (
        "Modellname AG"
    )
    rows = conn.execute(
        "SELECT outcome, notiz, company_id FROM sales_outcomes ORDER BY id"
    ).fetchall()
    assert [tuple(row) for row in rows] == [
        ("gespraech", "Termin vereinbart", None),
        ("opportunity", None, None),
    ]
