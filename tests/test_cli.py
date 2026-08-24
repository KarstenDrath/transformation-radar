from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from scanner import __main__ as cli


def test_help_ist_erreichbar(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["--help"])

    assert exc_info.value.code == 0
    assert "Transformation-Signale" in capsys.readouterr().out


def test_run_dry_run_erzeugt_keinen_falschen_vollstaendigen_lauf(tmp_path: Path) -> None:
    db_path = tmp_path / "scanner.db"

    assert cli.main(["--db", str(db_path), "run", "--dry-run"]) == 0

    conn = sqlite3.connect(db_path)
    rows = conn.execute("SELECT stufe, beendet_am, kosten_usd FROM runs").fetchall()
    conn.close()
    assert rows == []


def test_run_reicht_eine_run_id_an_alle_stufen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "scanner.db"
    gesehen: list[tuple[str, int]] = []

    def collect_run(
        conn: sqlite3.Connection, run_id: int, *, lauf_abschliessen: bool = True
    ) -> int:
        gesehen.append(("collect", run_id))
        assert lauf_abschliessen is False
        return 3

    def rules_run(conn: sqlite3.Connection, run_id: int) -> dict[str, int]:
        gesehen.append(("rules", run_id))
        return {"weiter": 2, "ausgeschlossen": 1}

    def classify_run(conn: sqlite3.Connection, run_id: int) -> dict[str, int]:
        gesehen.append(("classify", run_id))
        return {"zielsignal": 1, "kein_zielsignal": 1}

    def report_run(conn: sqlite3.Connection, run_id: int) -> Path:
        gesehen.append(("report", run_id))
        return tmp_path / "bericht.xlsx"

    def anhaeufung_run(conn: sqlite3.Connection, run_id: int) -> dict[str, int]:
        gesehen.append(("anhaeufung", run_id))
        return {"neue_ereignisse": 1}

    def identify_run(conn: sqlite3.Connection, run_id: int) -> dict[str, int]:
        gesehen.append(("identify", run_id))
        return {"ki_zugeordnet": 2}

    monkeypatch.setattr(cli.collect, "run", collect_run)
    monkeypatch.setattr(cli.identify, "run", identify_run)
    monkeypatch.setattr(cli.rules, "run", rules_run)
    monkeypatch.setattr(cli.classify, "run", classify_run)
    monkeypatch.setattr(cli.anhaeufung, "run", anhaeufung_run)
    monkeypatch.setattr(cli.report, "run", report_run)

    assert cli.main(["--db", str(db_path), "run"]) == 0

    # ADR-0020: identify first, then consolidation, THEN the exclusion rules
    # (Muss-Anforderung 9-1). anhäufung appears twice -- the second pass picks
    # up findings whose Anlassart only the classifier could determine.
    assert [name for name, _ in gesehen] == [
        "collect",
        "identify",
        "anhaeufung",
        "rules",
        "classify",
        "anhaeufung",
        "report",
    ]
    assert len({run_id for _, run_id in gesehen}) == 1
    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "SELECT stufe, gefunden, klassifiziert, durchgekommen, beendet_am FROM runs"
    ).fetchall()
    conn.close()
    assert len(rows) == 1
    assert rows[0][:4] == ("run", 3, 2, 1)
    assert rows[0][4] is not None


def test_run_marks_budget_abort_without_any_assessment_as_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run that produced nothing is 'failed', not 'partial'.

    This test asserted the opposite until 2026-08-08 and thereby locked in the
    defect it should have caught: the first live run aborted in ``collect``
    with zero assessments and no report, yet reported 'partial' — the status
    ADR-0018 reserves for "verwertbare Verarbeitung/Excel vorhanden". In weekly
    operation a run that yielded nothing was indistinguishable from one with
    nine candidates.
    """
    db_path = tmp_path / "scanner.db"

    def collect_run(
        conn: sqlite3.Connection, run_id: int, *, lauf_abschliessen: bool = True
    ) -> int:
        assert lauf_abschliessen is False
        conn.execute("UPDATE runs SET abbruchgrund = 'Budget reicht nicht' WHERE id = ?", (run_id,))
        conn.commit()
        return 2

    monkeypatch.setattr(cli.collect, "run", collect_run)

    assert cli.main(["--db", str(db_path), "run"]) == 1
    conn = sqlite3.connect(db_path)
    row = conn.execute("SELECT gefunden, beendet_am, abbruchgrund, status FROM runs").fetchone()
    conn.close()
    assert row is not None
    assert row[0] == 2
    assert row[1] is not None
    assert row[2] == "Budget reicht nicht"
    assert row[3] == "failed"


def test_run_marks_budget_abort_with_existing_assessment_as_partial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The counter-case: work already done stays resumable and stays 'partial'.

    Without this test the rule above could be satisfied by always returning
    'failed', which would be just as wrong in the other direction.
    """
    db_path = tmp_path / "scanner.db"

    def collect_run(
        conn: sqlite3.Connection, run_id: int, *, lauf_abschliessen: bool = True
    ) -> int:
        assert lauf_abschliessen is False
        conn.execute(
            "INSERT INTO findings (run_id, quelle_url, url_hash, inhalt_hash, titel, "
            "roh_text, quelle_domain, gefunden_am) VALUES (?, 'https://example.de/a', "
            "'h1', 'h2', 'Titel', 'Text', 'example.de', '2026-08-08T00:00:00+00:00')",
            (run_id,),
        )
        finding_id = conn.execute("SELECT id FROM findings WHERE run_id = ?", (run_id,)).fetchone()[
            0
        ]
        conn.execute(
            "INSERT INTO assessments (run_id, finding_id, stufe, ergebnis, "
            "belegzitat_geprueft, sensibel, bewertet_am) VALUES (?, ?, 'classify', "
            "'ANBAHNUNG', 1, 0, '2026-08-08T00:00:00+00:00')",
            (run_id, finding_id),
        )
        conn.execute("UPDATE runs SET abbruchgrund = 'Budget reicht nicht' WHERE id = ?", (run_id,))
        conn.commit()
        return 2

    monkeypatch.setattr(cli.collect, "run", collect_run)

    assert cli.main(["--db", str(db_path), "run"]) == 2
    conn = sqlite3.connect(db_path)
    row = conn.execute("SELECT status FROM runs").fetchone()
    conn.close()
    assert row is not None
    assert row[0] == "partial"


def test_quellenfehler_markiert_teilergebnis_aber_restliche_stufen_laufen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "scanner.db"
    gesehen: list[str] = []

    def collect_run(
        conn: sqlite3.Connection, run_id: int, *, lauf_abschliessen: bool = True
    ) -> int:
        assert lauf_abschliessen is False
        gesehen.append("collect")
        conn.execute(
            """INSERT INTO source_attempts
               (run_id, source_id, task_id, connector, versuch, status,
                gestartet_am, beendet_am, fehlerklasse, fehlermeldung)
               VALUES (?, 'kaputt.test', 'auftrag', 'web_search', 1, 'permanent_error',
                       '2026-08-06', '2026-08-06', 'source_contract', 'nicht erreichbar')""",
            (run_id,),
        )
        conn.commit()
        return 3

    monkeypatch.setattr(cli.collect, "run", collect_run)
    monkeypatch.setattr(
        cli.identify,
        "run",
        lambda conn, run_id: gesehen.append("identify") or {"ki_zugeordnet": 3},
    )
    monkeypatch.setattr(
        cli.rules,
        "run",
        lambda conn, run_id: gesehen.append("rules") or {"weiter": 3},
    )
    monkeypatch.setattr(
        cli.classify,
        "run",
        lambda conn, run_id: gesehen.append("classify") or {"zielsignal": 1},
    )
    monkeypatch.setattr(
        cli.anhaeufung,
        "run",
        lambda conn, run_id: gesehen.append("anhaeufung") or {"neue_ereignisse": 1},
    )
    monkeypatch.setattr(
        cli.report,
        "run",
        lambda conn, run_id: gesehen.append("report") or tmp_path / "bericht.xlsx",
    )

    assert cli.main(["--db", str(db_path), "run"]) == 2
    assert gesehen == [
        "collect",
        "identify",
        "anhaeufung",
        "rules",
        "classify",
        "anhaeufung",
        "report",
    ]
    conn = sqlite3.connect(db_path)
    row = conn.execute("SELECT status, gefunden FROM runs").fetchone()
    conn.close()
    assert row == ("partial", 3)


def test_resume_verwendet_dieselbe_run_id_und_ueberspringt_erfolgreiche_stufen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Resume reuses the run and repeats only what failed.

    REWRITTEN 16.08.2026. Until then this test asserted that a failing
    `classify` ended the run with exit code 1 and no report. That was the
    behaviour, and it was the wrong one: a single defect in one stage threw
    away everything the run had already paid for, including the workbook. Four
    consecutive runs died that way on 16.08.2026 -- run 100 collected 20 items,
    died in `rules`, and produced no file at all.

    `classify` is now non-blocking (see `_stufe_ausfuehren`), so the run
    continues, writes its report over the existing stock, and ends as `partial`
    with exit code 2. What the test guards is unchanged and is the part that
    matters: the resume reuses the SAME run id, repeats only the failed stage,
    and both attempts stay visible in `stage_attempts`.
    """
    db_path = tmp_path / "scanner.db"
    gesehen: list[str] = []

    monkeypatch.setattr(
        cli.collect,
        "run",
        lambda conn, run_id, *, lauf_abschliessen=True: gesehen.append("collect") or 2,
    )
    monkeypatch.setattr(
        cli.triage,
        "run",
        lambda conn, run_id: gesehen.append("triage") or {"weiter": 2, "rauschen": 0},
    )
    monkeypatch.setattr(
        cli.identify,
        "run",
        lambda conn, run_id: gesehen.append("identify") or {"ki_zugeordnet": 2},
    )
    monkeypatch.setattr(
        cli.anhaeufung,
        "run",
        lambda conn, run_id: gesehen.append("anhaeufung") or {"neue_ereignisse": 1},
    )
    monkeypatch.setattr(
        cli.rules,
        "run",
        lambda conn, run_id: gesehen.append("rules") or {"weiter": 2},
    )

    def classify_fehler(conn: sqlite3.Connection, run_id: int) -> dict[str, int]:
        gesehen.append("classify-fehler")
        conn.execute(
            """UPDATE runs SET gefunden = 2, klassifiziert = 3, durchgekommen = 2
               WHERE id = ?""",
            (run_id,),
        )
        conn.commit()
        raise RuntimeError("simulierter Einzelfehler")

    monkeypatch.setattr(cli.classify, "run", classify_fehler)
    monkeypatch.setattr(
        cli.report,
        "run",
        lambda conn, run_id: gesehen.append("report") or tmp_path / "bericht.xlsx",
    )
    # 2, nicht 1: Die Bewertung ist ausgefallen, aber der Lauf hat ein
    # vorzeigbares Teilergebnis geschrieben. Genau dafür gibt es den Code 2.
    assert cli.main(["--db", str(db_path), "run"]) == 2

    conn = sqlite3.connect(db_path)
    run_id = int(conn.execute("SELECT id FROM runs").fetchone()[0])
    # Der Bericht ist trotz gescheiterter Bewertung entstanden — das ist der
    # ganze Zweck der Änderung vom 16.08.2026.
    assert ("report", "success") in conn.execute(
        "SELECT stufe, status FROM stage_attempts"
    ).fetchall()
    conn.close()
    monkeypatch.setattr(
        cli.classify,
        "run",
        lambda conn, run_id: gesehen.append("classify-erfolg") or {"zielsignal": 1},
    )
    monkeypatch.setattr(
        cli.anhaeufung,
        "run",
        lambda conn, run_id: gesehen.append("anhaeufung") or {"neue_ereignisse": 1},
    )

    assert cli.main(["--db", str(db_path), "run", "--resume", str(run_id)]) == 0
    # Der erste Lauf endet nicht mehr bei der Bewertung: Nachlese und Bericht
    # laufen weiter. Der Resume wiederholt genau die gescheiterte Stufe und was
    # von ihr abhängt — collect, triage, identify und rules bleiben unberuehrt.
    assert gesehen == [
        "collect",
        "triage",
        "identify",
        "anhaeufung",
        "rules",
        "classify-fehler",
        "anhaeufung",
        "report",
        "classify-erfolg",
        "anhaeufung",
        "report",
    ]
    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "SELECT id, status, gefunden, klassifiziert, durchgekommen FROM runs"
    ).fetchall()
    stages = conn.execute("SELECT stufe, status FROM stage_attempts ORDER BY id").fetchall()
    conn.close()
    assert rows == [(run_id, "completed", 2, 3, 2)]
    assert stages == [
        # Zuerst die Aufbewahrungsfristen, und zwar in BEIDEN Durchläufen. Das
        # ist der Punkt der Reihenfolge: Eine Löschregel, die nur greift wenn
        # der Lauf durchkommt, ist keine.
        ("loeschen", "success"),
        ("collect", "success"),
        ("triage", "success"),
        ("identify", "success"),
        ("anhaeufung", "success"),
        ("rules", "success"),
        # Der gescheiterte Versuch bleibt stehen. Er verschwindet nicht, weil
        # der Resume gelungen ist — sonst wäre im Nachhinein nicht mehr zu
        # sehen, dass überhaupt etwas schiefging.
        ("classify", "permanent_error"),
        ("anhaeufung", "success"),
        ("report", "success"),
        ("loeschen", "success"),
        ("classify", "success"),
        ("anhaeufung", "success"),
        ("report", "success"),
    ]


def test_resume_wiederholt_offene_item_einheit_und_alle_folgestufen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "scanner.db"
    gesehen: list[str] = []

    monkeypatch.setattr(
        cli.collect,
        "run",
        lambda conn, run_id, *, lauf_abschliessen=True: gesehen.append("collect") or 0,
    )
    monkeypatch.setattr(
        cli.identify,
        "run",
        lambda conn, run_id: gesehen.append("identify") or {"ki_zugeordnet": 1},
    )
    monkeypatch.setattr(
        cli.rules,
        "run",
        lambda conn, run_id: gesehen.append("rules") or {"weiter": 1},
    )
    classify_calls = 0

    def classify_run(conn: sqlite3.Connection, run_id: int) -> dict[str, int]:
        nonlocal classify_calls
        classify_calls += 1
        gesehen.append(f"classify-{classify_calls}")
        conn.execute(
            """INSERT INTO item_attempts
               (run_id, stufe, object_type, object_id, versuch, status,
                fehlerklasse, gestartet_am, beendet_am)
               VALUES (?, 'classify', 'finding', 99, ?, ?, ?, '2026-08-06', '2026-08-06')""",
            (
                run_id,
                classify_calls,
                "retryable_error" if classify_calls == 1 else "success",
                "provider_transient_exhausted" if classify_calls == 1 else None,
            ),
        )
        conn.commit()
        return {"zielsignal": 1} if classify_calls == 2 else {}

    monkeypatch.setattr(cli.classify, "run", classify_run)
    monkeypatch.setattr(
        cli.anhaeufung,
        "run",
        lambda conn, run_id: gesehen.append("anhaeufung") or {},
    )
    monkeypatch.setattr(
        cli.report,
        "run",
        lambda conn, run_id: gesehen.append("report") or tmp_path / "bericht.xlsx",
    )

    assert cli.main(["--db", str(db_path), "run"]) == 2
    conn = sqlite3.connect(db_path)
    run_id = int(conn.execute("SELECT id FROM runs").fetchone()[0])
    conn.close()

    assert cli.main(["--db", str(db_path), "run", "--resume", str(run_id)]) == 0
    assert gesehen == [
        "collect",
        "identify",
        "anhaeufung",
        "rules",
        "classify-1",
        "anhaeufung",
        "report",
        "classify-2",
        "anhaeufung",
        "report",
    ]


def test_unerwarteter_fehler_gibt_keinen_rohtext_aus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "scanner.db"
    geheim = "sk-ant-und-unvertraulicher-providertext"
    monkeypatch.setattr(
        cli.collect,
        "run",
        lambda conn, run_id, *, lauf_abschliessen=True: 0,
    )

    def fehlerhafte_regeln(conn: sqlite3.Connection, run_id: int) -> dict[str, int]:
        del conn, run_id
        raise RuntimeError(geheim)

    monkeypatch.setattr(cli.rules, "run", fehlerhafte_regeln)

    assert cli.main(["--db", str(db_path), "run"]) == 1
    ausgabe = capsys.readouterr()
    assert geheim not in ausgabe.out
    assert geheim not in ausgabe.err
    assert "RuntimeError: Lauf fehlgeschlagen" in ausgabe.err


def test_laufzaehler_verwendet_juengste_eskalation_statt_historischem_maximum(
    tmp_path: Path,
) -> None:
    conn = cli.connect(tmp_path / "scanner.db")
    cli.init_schema(conn)
    run_id = conn.execute(
        """INSERT INTO runs
           (gestartet_am, stufe, durchgekommen) VALUES ('2026-08-06', 'run', 1)"""
    ).lastrowid
    finding_id = conn.execute(
        """INSERT INTO findings
           (titel, quelle_url, quelle_domain, roh_text, url_hash, inhalt_hash,
            gefunden_am, run_id)
           VALUES ('Fund', 'https://example.com/fund', 'example.com', 'Text',
                   'url-counter', 'content-counter', '2026-08-06', ?)""",
        (run_id,),
    ).lastrowid
    conn.execute(
        """INSERT INTO assessments
           (finding_id, stufe, ergebnis, bewertet_am, run_id)
           VALUES (?, 'classify', 'zielsignal', '2026-08-06T10:00:00', ?)""",
        (finding_id, run_id),
    )
    conn.execute(
        """INSERT INTO assessments
           (finding_id, stufe, ergebnis, bewertet_am, run_id)
           VALUES (?, 'escalate', 'kein_zielsignal', '2026-08-06T10:01:00', ?)""",
        (finding_id, run_id),
    )
    conn.commit()

    assert run_id is not None
    assert cli._laufzaehler(conn, int(run_id)) == (1, 1, 0)


def test_fehlgeschlagene_excel_finalisierung_bleibt_per_resume_wiederholbar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "scanner.db"
    report_calls = 0
    final_calls = 0
    monkeypatch.setattr(
        cli.collect,
        "run",
        lambda conn, run_id, *, lauf_abschliessen=True: 0,
    )
    monkeypatch.setattr(cli.rules, "run", lambda conn, run_id: {})
    monkeypatch.setattr(cli.classify, "run", lambda conn, run_id: {})
    monkeypatch.setattr(cli.anhaeufung, "run", lambda conn, run_id: {})

    def report_run(conn: sqlite3.Connection, run_id: int) -> Path:
        nonlocal report_calls
        del conn, run_id
        report_calls += 1
        path = tmp_path / f"bericht-{report_calls}.xlsx"
        path.write_bytes(b"test")
        return path

    def finalisieren(path: Path, conn: sqlite3.Connection, run_id: int) -> None:
        nonlocal final_calls
        del path, conn, run_id
        final_calls += 1
        if final_calls == 1:
            raise OSError("simulierter Finalisierungsfehler")

    monkeypatch.setattr(cli.report, "run", report_run)
    monkeypatch.setattr(cli.report, "aktualisiere_betriebsstatus", finalisieren)

    assert cli.main(["--db", str(db_path), "run"]) == 1
    conn = sqlite3.connect(db_path)
    run_id = int(conn.execute("SELECT id FROM runs").fetchone()[0])
    first_stage = conn.execute(
        "SELECT status FROM stage_attempts WHERE stufe = 'report' ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    conn.close()
    assert first_stage == "permanent_error"

    assert cli.main(["--db", str(db_path), "run", "--resume", str(run_id)]) == 0
    assert report_calls == 2
    assert final_calls == 2


def test_ein_totalausfall_der_vorauswahl_ueberspringt_die_bezahlten_stufen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ohne Vorauswahl darf nicht für ungefiltertes Rauschen bezahlt werden.

    Beide Warteschlangen danach lassen einen Fund ohne Triage-Urteil
    ausdrücklich zu — richtig gedacht für den Einzelfehler, verkehrt herum beim
    Ausfall der ganzen Stufe: Dann bezahlt der Lauf genau das Rauschen, das die
    Vorauswahl aussortieren sollte. Die Kostenbremse begrenzt den Schaden, sie
    macht die Arbeit nicht brauchbar.

    Der Bericht muss trotzdem entstehen, sonst hätte der Lauf kein Ergebnis.
    """
    db_path = tmp_path / "scanner.db"
    gesehen: list[str] = []

    def triage_run(conn: sqlite3.Connection, run_id: int) -> dict[str, int]:
        gesehen.append("triage")
        raise RuntimeError("Vorauswahl komplett ausgefallen")

    monkeypatch.setattr(
        cli.collect,
        "run",
        lambda conn, run_id, *, lauf_abschliessen=True: gesehen.append("collect") or 5,
    )
    monkeypatch.setattr(cli.triage, "run", triage_run)
    monkeypatch.setattr(cli.identify, "run", lambda conn, run_id: gesehen.append("identify") or {})
    monkeypatch.setattr(
        cli.rules, "run", lambda conn, run_id: gesehen.append("rules") or {"weiter": 5}
    )
    monkeypatch.setattr(cli.classify, "run", lambda conn, run_id: gesehen.append("classify") or {})
    monkeypatch.setattr(
        cli.anhaeufung, "run", lambda conn, run_id: gesehen.append("anhaeufung") or {}
    )
    monkeypatch.setattr(
        cli.report,
        "run",
        lambda conn, run_id: gesehen.append("report") or tmp_path / "bericht.xlsx",
    )

    assert cli.main(["--db", str(db_path), "run"]) == 2

    # Die beiden bezahlten Stufen laufen nicht, die kostenlosen schon.
    assert "identify" not in gesehen
    assert "classify" not in gesehen
    assert "rules" in gesehen
    assert "report" in gesehen

    conn = sqlite3.connect(db_path)
    status = conn.execute("SELECT status FROM runs").fetchone()[0]
    fehler = conn.execute(
        "SELECT stufe, status FROM stage_attempts WHERE status LIKE '%error%'"
    ).fetchall()
    conn.close()
    assert status == "partial"
    assert ("triage", "permanent_error") in fehler


def test_ein_alter_triage_erfolg_verdeckt_keinen_neuen_ausfall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Der Schutz muss den AKTUELLEN Versuch bewerten, nicht die Vorgeschichte.

    Gefunden am 16.08.2026 in der Gegenprüfung: Scheitert `collect` im ersten
    Versuch, läuft die dann leere Vorauswahl erfolgreich durch. Beim Fortsetzen
    liefert `collect` neue Funde, die Vorauswahl wird erneut ausgeführt und
    fällt aus — der alte Erfolg stand aber noch in der Datenbank und verdeckte
    den Ausfall. Genau die bezahlten Stufen liefen dann für ungefilterte Funde.
    """
    db_path = tmp_path / "scanner.db"
    gesehen: list[str] = []
    collect_versuche = {"n": 0}

    def collect_run(
        conn: sqlite3.Connection, run_id: int, *, lauf_abschliessen: bool = True
    ) -> int:
        collect_versuche["n"] += 1
        gesehen.append(f"collect-{collect_versuche['n']}")
        if collect_versuche["n"] == 1:
            raise RuntimeError("Quelle nicht erreichbar")
        return 5

    def triage_run(conn: sqlite3.Connection, run_id: int) -> dict[str, int]:
        gesehen.append("triage")
        # Erster Lauf: nichts da, läuft leer durch. Zweiter Lauf: fällt aus.
        if collect_versuche["n"] >= 2:
            raise RuntimeError("Vorauswahl komplett ausgefallen")
        return {}

    monkeypatch.setattr(cli.collect, "run", collect_run)
    monkeypatch.setattr(cli.triage, "run", triage_run)
    monkeypatch.setattr(cli.identify, "run", lambda conn, run_id: gesehen.append("identify") or {})
    monkeypatch.setattr(
        cli.rules, "run", lambda conn, run_id: gesehen.append("rules") or {"weiter": 5}
    )
    monkeypatch.setattr(cli.classify, "run", lambda conn, run_id: gesehen.append("classify") or {})
    monkeypatch.setattr(
        cli.anhaeufung, "run", lambda conn, run_id: gesehen.append("anhaeufung") or {}
    )
    monkeypatch.setattr(
        cli.report,
        "run",
        lambda conn, run_id: gesehen.append("report") or tmp_path / "bericht.xlsx",
    )

    cli.main(["--db", str(db_path), "run"])
    conn = sqlite3.connect(db_path)
    run_id = conn.execute("SELECT MAX(id) FROM runs").fetchone()[0]
    conn.close()
    gesehen.clear()

    cli.main(["--db", str(db_path), "run", "--resume", str(run_id)])

    assert "collect-2" in gesehen
    assert "triage" in gesehen
    # Der alte Erfolg darf den neuen Ausfall nicht verdecken.
    assert "identify" not in gesehen
    assert "classify" not in gesehen
