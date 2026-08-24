from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from scanner.db import SCHEMA_VERSION, connect, init_schema


def test_fresh_schema_contains_learning_and_replay_fields(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)

    finding_columns = {row[1] for row in conn.execute("PRAGMA table_info(findings)")}
    assessment_columns = {row[1] for row in conn.execute("PRAGMA table_info(assessments)")}
    tables = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }

    assert "anlassart" in finding_columns
    assert {"anlassart", "firma_name", "firma_status"} <= assessment_columns
    assert "sales_outcomes" in tables
    assert "generated_texts" in tables
    assert {"event_findings", "stage_attempts", "source_attempts", "item_attempts"} <= tables
    assert "status" in {row[1] for row in conn.execute("PRAGMA table_info(runs)")}
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == SCHEMA_VERSION


def test_same_prompt_version_is_unique_but_rule_rows_remain_appendable(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    conn.execute("INSERT INTO runs (gestartet_am, stufe) VALUES ('2026-08-06', 'test')")
    conn.execute(
        """INSERT INTO findings
           (titel, quelle_url, quelle_domain, roh_text, url_hash, inhalt_hash, gefunden_am)
           VALUES
           ('Titel', 'https://example.com/a', 'example.com', 'Text', 'u1', 'i1', '2026-08-06')"""
    )
    values = (1, "classify", "zielsignal", "v1", "2026-08-06", 1)
    conn.execute(
        """INSERT INTO assessments
           (finding_id, stufe, ergebnis, prompt_version, bewertet_am, run_id)
           VALUES (?, ?, ?, ?, ?, ?)""",
        values,
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            """INSERT INTO assessments
               (finding_id, stufe, ergebnis, prompt_version, bewertet_am, run_id)
               VALUES (?, ?, ?, ?, ?, ?)""",
            values,
        )

    for _ in range(2):
        conn.execute(
            """INSERT INTO assessments
               (finding_id, stufe, ergebnis, prompt_version, bewertet_am, run_id)
               VALUES (1, 'rules', 'weiter', NULL, '2026-08-06', 1)"""
        )
    conn.commit()


def test_newer_database_is_rejected(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    conn.execute("UPDATE schema_version SET version = ?", (SCHEMA_VERSION + 1,))
    conn.commit()

    with pytest.raises(RuntimeError, match="neuer als der Code"):
        init_schema(conn)


@pytest.mark.parametrize("old_version", [1, 2, 3, 4])
def test_old_schema_is_migrated_additively(tmp_path: Path, old_version: int) -> None:
    conn = sqlite3.connect(tmp_path / f"v{old_version}.db")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE companies (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL,
            name_normalisiert TEXT NOT NULL UNIQUE, domain TEXT, erstmals_gesehen TEXT NOT NULL
        );
        CREATE TABLE runs (
            id INTEGER PRIMARY KEY, gestartet_am TEXT NOT NULL, beendet_am TEXT,
            stufe TEXT NOT NULL,
            gefunden INTEGER NOT NULL DEFAULT 0, klassifiziert INTEGER NOT NULL DEFAULT 0,
            durchgekommen INTEGER NOT NULL DEFAULT 0, suchen INTEGER NOT NULL DEFAULT 0,
            kosten_usd REAL NOT NULL DEFAULT 0.0, abbruchgrund TEXT
        );
        CREATE TABLE company_facts (
            id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL, merkmal TEXT NOT NULL,
            wert TEXT NOT NULL, quelle_url TEXT, quelle_typ TEXT NOT NULL,
            konfidenz REAL, festgestellt_am TEXT NOT NULL, run_id INTEGER
        );
        CREATE TABLE events (
            id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL, titel TEXT NOT NULL, art TEXT,
            erstes_signal_am TEXT NOT NULL, letztes_signal_am TEXT NOT NULL,
            erstellt_am TEXT NOT NULL
        );
        CREATE TABLE findings (
            id INTEGER PRIMARY KEY, company_id INTEGER, event_id INTEGER, titel TEXT NOT NULL,
            quelle_url TEXT NOT NULL, quelle_domain TEXT NOT NULL, roh_text TEXT NOT NULL,
            seite_alter TEXT, url_hash TEXT NOT NULL, inhalt_hash TEXT NOT NULL,
            gefunden_am TEXT NOT NULL, suchauftrag_id TEXT, run_id INTEGER
        );
        CREATE TABLE assessments (
            id INTEGER PRIMARY KEY, finding_id INTEGER NOT NULL, stufe TEXT NOT NULL,
            ergebnis TEXT NOT NULL, kategorie TEXT, konfidenz REAL, begruendung TEXT,
            belegzitat TEXT, belegzitat_geprueft INTEGER NOT NULL DEFAULT 0,
            sensibel INTEGER NOT NULL DEFAULT 0, modell TEXT, prompt_version TEXT,
            bewertet_am TEXT NOT NULL, run_id INTEGER
        );
        CREATE TABLE schema_version (version INTEGER NOT NULL);
        """
    )
    if old_version >= 2:
        conn.execute("ALTER TABLE company_facts ADD COLUMN quelle_rang INTEGER NOT NULL DEFAULT 4")
        conn.execute(
            "ALTER TABLE events ADD COLUMN zusammenfuehrung_offen INTEGER NOT NULL DEFAULT 0"
        )
    if old_version >= 3:
        conn.execute("ALTER TABLE findings ADD COLUMN anlassart TEXT")
        for name in ("anlassart", "firma_name", "firma_status"):
            conn.execute(f"ALTER TABLE assessments ADD COLUMN {name} TEXT")
    conn.execute("INSERT INTO schema_version VALUES (?)", (old_version,))
    conn.execute(
        """INSERT INTO findings
           (titel, quelle_url, quelle_domain, roh_text, url_hash, inhalt_hash, gefunden_am)
           VALUES ('Alt', 'https://example.com/alt', 'example.com', 'Text', 'alt-u', 'alt-i',
                   '2026-08-05')"""
    )
    if old_version >= 3:
        conn.execute(
            """INSERT INTO events
               (company_id, titel, art, erstes_signal_am, letztes_signal_am, erstellt_am)
               VALUES (1, 'Alt-Ereignis', 'reorganisation', '2026-08-05',
                       '2026-08-05', '2026-08-05')"""
        )
        conn.execute("UPDATE findings SET event_id = 1 WHERE id = 1")
    conn.commit()

    init_schema(conn)

    assert conn.execute("SELECT titel FROM findings WHERE id = 1").fetchone()[0] == "Alt"
    assert "anlassart" in {row[1] for row in conn.execute("PRAGMA table_info(findings)")}
    assert "firma_status" in {row[1] for row in conn.execute("PRAGMA table_info(assessments)")}
    assert "quelle_rang" in {row[1] for row in conn.execute("PRAGMA table_info(company_facts)")}
    assert conn.execute("SELECT COUNT(*) FROM event_findings").fetchone()[0] == (
        1 if old_version >= 3 else 0
    )
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == SCHEMA_VERSION


def test_v4_run_status_is_backfilled_without_losing_rows(tmp_path: Path) -> None:
    conn = sqlite3.connect(tmp_path / "v4-status.db")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE runs (
            id INTEGER PRIMARY KEY, gestartet_am TEXT NOT NULL, beendet_am TEXT,
            stufe TEXT NOT NULL,
            gefunden INTEGER NOT NULL DEFAULT 0, klassifiziert INTEGER NOT NULL DEFAULT 0,
            durchgekommen INTEGER NOT NULL DEFAULT 0, suchen INTEGER NOT NULL DEFAULT 0,
            kosten_usd REAL NOT NULL DEFAULT 0.0, abbruchgrund TEXT
        );
        CREATE TABLE schema_version (version INTEGER NOT NULL);
        INSERT INTO schema_version VALUES (4);
        INSERT INTO runs (id, gestartet_am, beendet_am, stufe, gefunden, abbruchgrund) VALUES
            (1, '2026-08-01', NULL,         'gesamt', 0, NULL),
            (2, '2026-08-01', '2026-08-01', 'gesamt', 0, NULL),
            (3, '2026-08-01', '2026-08-01', 'gesamt', 4, 'Quelle ausgefallen'),
            (4, '2026-08-01', '2026-08-01', 'gesamt', 0, 'Authentifizierung'),
            (5, '2026-08-01', '2026-08-01', 'gesamt', 0, '   ');
        """
    )
    before = [tuple(row) for row in conn.execute("SELECT * FROM runs ORDER BY id")]

    init_schema(conn)

    assert [row[0] for row in conn.execute("SELECT id FROM runs ORDER BY id")] == [1, 2, 3, 4, 5]
    assert dict(conn.execute("SELECT id, status FROM runs")) == {
        1: "running",
        2: "completed",
        3: "partial",
        4: "failed",
        5: "completed",
    }
    after_old_fields = [
        tuple(row)
        for row in conn.execute(
            """SELECT id, gestartet_am, beendet_am, stufe, gefunden, klassifiziert,
                      durchgekommen, suchen, kosten_usd, abbruchgrund
               FROM runs ORDER BY id"""
        )
    ]
    assert after_old_fields == before
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_attempt_ledgers_enforce_status_ranges_and_message_limit(tmp_path: Path) -> None:
    conn = connect(tmp_path / "ledger.db")
    init_schema(conn)
    conn.execute("INSERT INTO runs (id, gestartet_am, stufe) VALUES (1, '2026-08-06', 'gesamt')")

    conn.execute(
        """INSERT INTO stage_attempts
           (run_id, stufe, versuch, status, gestartet_am, items_in, items_out, fehlermeldung)
           VALUES (1, 'collect', 1, 'success', '2026-08-06', 3, 2, ?)""",
        ("x" * 500,),
    )
    conn.execute(
        """INSERT INTO source_attempts
           (run_id, source_id, connector, versuch, status, gestartet_am, http_status)
           VALUES (1, 'quelle-a', 'wordpress', 1, 'empty', '2026-08-06', 204)"""
    )
    conn.execute(
        """INSERT INTO item_attempts
           (run_id, stufe, object_type, object_id, versuch, status, gestartet_am)
           VALUES (1, 'classify', 'finding', 7, 1, 'retryable_error', '2026-08-06')"""
    )

    invalid_statements = (
        """INSERT INTO stage_attempts
           (run_id, stufe, versuch, status, gestartet_am)
           VALUES (1, 'collect', 2, 'invalid', '2026-08-06')""",
        """INSERT INTO source_attempts
           (run_id, source_id, connector, versuch, status, gestartet_am, http_status)
           VALUES (1, 'quelle-b', 'web', 1, 'success', '2026-08-06', 700)""",
        """INSERT INTO item_attempts
           (run_id, stufe, object_type, object_id, versuch, status, gestartet_am, fehlermeldung)
           VALUES (1, 'classify', 'finding', 8, 1, 'permanent_error', '2026-08-06', ?)""",
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(invalid_statements[0])
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(invalid_statements[1])
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(invalid_statements[2], ("x" * 501,))

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            """INSERT INTO item_attempts
               (run_id, stufe, object_type, object_id, versuch, status, gestartet_am)
               VALUES (999, 'classify', 'finding', 9, 1, 'success', '2026-08-06')"""
        )

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE runs SET status = 'unknown' WHERE id = 1")


def test_v5_schema_is_migrated_to_item_attempts_additively(tmp_path: Path) -> None:
    conn = sqlite3.connect(tmp_path / "v5.db")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(
        """
        CREATE TABLE runs (
            id INTEGER PRIMARY KEY, gestartet_am TEXT NOT NULL, beendet_am TEXT,
            stufe TEXT NOT NULL,
            gefunden INTEGER NOT NULL DEFAULT 0, klassifiziert INTEGER NOT NULL DEFAULT 0,
            durchgekommen INTEGER NOT NULL DEFAULT 0, suchen INTEGER NOT NULL DEFAULT 0,
            kosten_usd REAL NOT NULL DEFAULT 0.0, abbruchgrund TEXT,
            status TEXT NOT NULL DEFAULT 'running'
                CHECK(status IN ('running', 'completed', 'partial', 'failed'))
        );
        CREATE TABLE stage_attempts (
            id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs(id),
            stufe TEXT NOT NULL, versuch INTEGER NOT NULL, status TEXT NOT NULL,
            gestartet_am TEXT NOT NULL, beendet_am TEXT, items_in INTEGER NOT NULL DEFAULT 0,
            items_out INTEGER NOT NULL DEFAULT 0, fehlerklasse TEXT, fehlermeldung TEXT
        );
        CREATE TABLE source_attempts (
            id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs(id),
            source_id TEXT NOT NULL, task_id TEXT, connector TEXT NOT NULL,
            versuch INTEGER NOT NULL, status TEXT NOT NULL, gestartet_am TEXT NOT NULL,
            beendet_am TEXT, datensaetze INTEGER NOT NULL DEFAULT 0, http_status INTEGER,
            fehlerklasse TEXT, request_id TEXT, fehlermeldung TEXT
        );
        CREATE TABLE schema_version (version INTEGER NOT NULL);
        INSERT INTO schema_version VALUES (5);
        INSERT INTO runs (id, gestartet_am, stufe, status)
            VALUES (9, '2026-08-06', 'gesamt', 'running');
        INSERT INTO stage_attempts
            (id, run_id, stufe, versuch, status, gestartet_am, items_in, items_out)
            VALUES (8, 9, 'collect', 1, 'success', '2026-08-06', 3, 2);
        INSERT INTO source_attempts
            (id, run_id, source_id, connector, versuch, status, gestartet_am, datensaetze)
            VALUES (7, 9, 'quelle-a', 'wordpress', 1, 'success', '2026-08-06', 2);
        """
    )

    init_schema(conn)

    stage_row = conn.execute("SELECT status, items_out FROM stage_attempts WHERE id = 8").fetchone()
    source_row = conn.execute(
        "SELECT source_id, datensaetze FROM source_attempts WHERE id = 7"
    ).fetchone()
    assert tuple(stage_row) == ("success", 2)
    assert tuple(source_row) == ("quelle-a", 2)
    assert "item_attempts" in {
        row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    # Migrations run in sequence, so a v5 database arrives at the CURRENT
    # version, not at the version of the migration under test. Pinning the
    # literal 6 here made this assertion a tripwire for every future schema
    # change rather than a check of the v5 -> v6 step it is named after.
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == SCHEMA_VERSION
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_attempt_ledger_indexes_exist(tmp_path: Path) -> None:
    conn = connect(tmp_path / "indexes.db")
    init_schema(conn)
    indexes = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {
        "idx_stage_attempts_run_stufe",
        "idx_source_attempts_source_beendet",
        "idx_item_attempts_object",
    } <= indexes
