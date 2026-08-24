from __future__ import annotations

from pathlib import Path

from scanner import anhaeufung
from scanner.db import connect, init_schema


def test_direct_finding_with_explicit_trigger_creates_event(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    ursprungs_run_id = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe) VALUES ('2026-08-06', 'run')"
    ).lastrowid
    verarbeitungs_run_id = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe) VALUES ('2026-08-07', 'run')"
    ).lastrowid
    company_id = conn.execute(
        """INSERT INTO companies (name, name_normalisiert, erstmals_gesehen)
           VALUES ('Beispiel GmbH', 'beispiel', '2026-08-06')"""
    ).lastrowid
    finding_id = conn.execute(
        """INSERT INTO findings
           (company_id, titel, quelle_url, quelle_domain, roh_text, url_hash,
            inhalt_hash, gefunden_am, suchauftrag_id, anlassart, run_id)
           VALUES (?, 'Neuer Vorstand', 'https://example.com/a', 'example.com', 'Text',
                   'u', 'i', '2026-08-06', 'direkt:fuehrungswechsel',
                   'fuehrungswechsel', ?)""",
        (company_id, ursprungs_run_id),
    ).lastrowid
    conn.execute(
        """INSERT INTO assessments
           (finding_id, stufe, ergebnis, anlassart, bewertet_am, run_id)
           VALUES (?, 'classify', 'zielsignal', 'reorganisation', '2026-08-07', ?)""",
        (finding_id, verarbeitungs_run_id),
    )
    conn.commit()
    assert ursprungs_run_id is not None
    assert verarbeitungs_run_id is not None

    result = anhaeufung.run(conn, verarbeitungs_run_id)

    assert result["neue_ereignisse"] == 1
    event = conn.execute(
        """SELECT e.art FROM event_findings ef
           JOIN events e ON e.id = ef.event_id
           WHERE ef.finding_id = ?""",
        (finding_id,),
    ).fetchone()
    assert event["art"] == "reorganisation"
    assert (
        conn.execute("SELECT event_id FROM findings WHERE id = ?", (finding_id,)).fetchone()[0]
        is None
    )
    assert anhaeufung.run(conn, verarbeitungs_run_id)["neue_ereignisse"] == 0
