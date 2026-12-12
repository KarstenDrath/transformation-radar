"""Command-line entry point for the complete scanner pipeline.

The stage modules remain callable Python functions. This file owns only the
operator-facing orchestration: one database connection, one run row and one
shared run id for every stage of ``scanner run``.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scanner import (
    anhaeufung,
    classify,
    collect,
    enrich,
    entscheiden,
    identify,
    loeschen,
    report,
    rules,
    sicherung,
    triage,
)
from scanner.ausgabe import erzwinge_utf8_ausgabe, protokoll_mitschreiben
from scanner.claude import (
    BudgetUeberschritten,
    ClaudeAufrufFehler,
    KonfigurationsFehler,
    SchluesselFehlt,
    ServerToolFortsetzungUeberschritten,
    lade_yaml,
)
from scanner.db import DB_PATH, connect, init_schema

# The pipeline order, and the one place it is written down (ADR-0020).
#
# Two things changed against the original collect -> rules -> classify order,
# and both are the customer's Muss-Anforderung 9-1, "Zusammenführung aller
# Signale auf eine Unternehmens-ID, gefolgt von der Anwendung der
# Ausschlusskriterien":
#
#   * `identify` runs first, so every exclusion rule judges the company the
#     article is actually about instead of the first name with a legal-form
#     suffix (the finding-28 defect).
#   * `anhaeufung` moves ahead of `rules`, so findings are consolidated onto a
#     company BEFORE that company is judged, not after.
#
# `anhaeufung` additionally runs a second pass after `classify`. It is pure
# SQL, costs nothing, and picks up findings whose Anlassart only the model
# could determine -- without it those wait a whole week for the next run.
STUFEN_REIHENFOLGE = (
    "collect",
    "triage",
    "identify",
    "anhaeufung",
    "rules",
    "classify",
    "report",
)


def _jetzt_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _neuen_lauf_anlegen(conn: sqlite3.Connection, stufe: str) -> int:
    cursor = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe) VALUES (?, ?)",
        (_jetzt_iso(), stufe),
    )
    conn.commit()
    run_id = cursor.lastrowid
    assert run_id is not None, "SQLite guarantees lastrowid after INSERT"
    return run_id


def _lauf_beenden(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    gefunden: int | None = None,
    klassifiziert: int | None = None,
    durchgekommen: int | None = None,
    abbruchgrund: str | None = None,
    status: str | None = None,
) -> None:
    updates = ["beendet_am = ?"]
    values: list[Any] = [_jetzt_iso()]
    for name, value in (
        ("gefunden", gefunden),
        ("klassifiziert", klassifiziert),
        ("durchgekommen", durchgekommen),
        ("abbruchgrund", abbruchgrund),
        ("status", status),
    ):
        if value is not None:
            updates.append(f"{name} = ?")
            values.append(value)
    values.append(run_id)
    conn.execute(f"UPDATE runs SET {', '.join(updates)} WHERE id = ?", values)
    conn.commit()


def _kurzmeldung(text: str) -> str:
    """Persist only a short operational message, never a prompt or provider body."""
    return " ".join(text.split())[:500]


def _naechster_stufenversuch(conn: sqlite3.Connection, run_id: int, stufe: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(versuch), 0) + 1 FROM stage_attempts WHERE run_id = ? AND stufe = ?",
        (run_id, stufe),
    ).fetchone()
    return int(row[0])


def _stufe_starten(conn: sqlite3.Connection, run_id: int, stufe: str) -> int:
    cursor = conn.execute(
        """INSERT INTO stage_attempts
               (run_id, stufe, versuch, status, gestartet_am)
           VALUES (?, ?, ?, 'running', ?)""",
        (run_id, stufe, _naechster_stufenversuch(conn, run_id, stufe), _jetzt_iso()),
    )
    conn.commit()
    attempt_id = cursor.lastrowid
    assert attempt_id is not None
    return int(attempt_id)


def _stufe_beenden(
    conn: sqlite3.Connection,
    attempt_id: int,
    *,
    status: str,
    items_out: int = 0,
    fehlerklasse: str | None = None,
    fehlermeldung: str | None = None,
) -> None:
    conn.execute(
        """UPDATE stage_attempts
           SET status = ?, beendet_am = ?, items_out = ?,
               fehlerklasse = ?, fehlermeldung = ?
           WHERE id = ?""",
        (
            status,
            _jetzt_iso(),
            max(0, int(items_out)),
            fehlerklasse,
            _kurzmeldung(fehlermeldung) if fehlermeldung else None,
            attempt_id,
        ),
    )
    conn.commit()


def _stufe_erfolgreich(conn: sqlite3.Connection, run_id: int, stufe: str) -> bool:
    row = conn.execute(
        """SELECT status FROM stage_attempts
           WHERE run_id = ? AND stufe = ? ORDER BY id DESC LIMIT 1""",
        (run_id, stufe),
    ).fetchone()
    return row is not None and row[0] == "success"


def _letzten_stufenfehler_nachtragen(
    conn: sqlite3.Connection, run_id: int, stufe: str, grund: str
) -> None:
    row = conn.execute(
        "SELECT id FROM stage_attempts WHERE run_id = ? AND stufe = ? ORDER BY id DESC LIMIT 1",
        (run_id, stufe),
    ).fetchone()
    if row is None:
        return
    ist_budget = "kosten" in grund.casefold() or "budget" in grund.casefold()
    _stufe_beenden(
        conn,
        int(row[0]),
        status="retryable_error" if ist_budget else "permanent_error",
        fehlerklasse="budget" if ist_budget else "stage_abort",
        fehlermeldung=grund,
    )


def _sicherung_anlegen(conn: sqlite3.Connection, run_id: int) -> None:
    """Back up after the run; a failed backup is reported, never fatal.

    The workbook is already written and the run already paid for. Failing the
    run over the copy would hide a good result behind an error; staying silent
    would let a broken backup go unnoticed for weeks. So it is printed loudly.
    """
    try:
        ergebnis = sicherung.sichern(conn, run_id)
    except Exception as fehler:  # noqa: BLE001 - any failure here must not cost the run
        print(
            f"[scanner] ACHTUNG: Sicherung fehlgeschlagen ({type(fehler).__name__}: {fehler}). "
            "Der Bericht ist davon nicht betroffen."
        )
        return
    if ergebnis is None:
        print("[scanner] Keine Sicherung: sicherung_ordner in config/lauf.yaml ist leer.")
        return
    print(
        f"[scanner] Sicherung: {len(ergebnis.dateien)} Datei(en) nach {ergebnis.ordner}, "
        f"{len(ergebnis.entfernt)} ältere entfernt."
    )


def _bericht_finalisieren(conn: sqlite3.Connection, run_id: int, pfad: Path) -> None:
    """Keep final Excel refresh inside the retryable report checkpoint."""
    try:
        report.aktualisiere_betriebsstatus(pfad, conn, run_id)
    except Exception:
        _letzten_stufenfehler_nachtragen(
            conn,
            run_id,
            "report",
            "Berichtsfinalisierung nach atomarer Ausgabe fehlgeschlagen.",
        )
        raise


def _ergebnis_anzahl(ergebnis: Any) -> int:
    if isinstance(ergebnis, int):
        return max(0, ergebnis)
    if isinstance(ergebnis, dict):
        return sum(max(0, int(wert)) for wert in ergebnis.values() if isinstance(wert, int))
    if isinstance(ergebnis, Path):
        return 1
    return 0


def _lokaler_stufenfehler(
    conn: sqlite3.Connection, run_id: int, stufe: str
) -> tuple[str, str] | None:
    """Return a stage error when its newest child-unit attempts are incomplete."""
    if stufe == "collect":
        sql = """SELECT status FROM source_attempts a
                 WHERE run_id = ? AND id IN (
                     SELECT MAX(id) FROM source_attempts WHERE run_id = ?
                     GROUP BY source_id, COALESCE(task_id, ''), connector
                 ) AND status IN ('retryable_error','permanent_error','quarantined')"""
        fehlerklasse = "source_units_incomplete"
    elif stufe in {"triage", "identify", "classify", "report"}:
        erlaubte = {
            "triage": ("triage",),
            "identify": ("identify",),
            "classify": ("classify", "escalate"),
            "report": ("report",),
        }[stufe]
        platzhalter = ",".join("?" for _ in erlaubte)
        sql = f"""SELECT status FROM item_attempts a
                  WHERE run_id = ? AND stufe IN ({platzhalter}) AND id IN (
                      SELECT MAX(id) FROM item_attempts WHERE run_id = ?
                      AND stufe IN ({platzhalter}) GROUP BY stufe, object_type, object_id
                  ) AND status IN ('retryable_error','permanent_error','quarantined')"""
        parameter = (run_id, *erlaubte, run_id, *erlaubte)
        rows = conn.execute(sql, parameter).fetchall()
        if not rows:
            return None
        statuses = {str(row[0]) for row in rows}
        status = (
            "retryable_error"
            if statuses & {"retryable_error", "quarantined"}
            else "permanent_error"
        )
        return status, "item_units_incomplete"
    else:
        return None

    rows = conn.execute(sql, (run_id, run_id)).fetchall()
    if not rows:
        return None
    statuses = {str(row[0]) for row in rows}
    status = (
        "retryable_error" if statuses & {"retryable_error", "quarantined"} else "permanent_error"
    )
    return status, fehlerklasse


def _laufzaehler(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    gefunden_fallback: int = 0,
    klassifiziert_fallback: int = 0,
    durchgekommen_fallback: int = 0,
) -> tuple[int, int, int]:
    """Derive resume-safe counters from persisted rows instead of one invocation."""
    lauf = conn.execute(
        "SELECT gefunden, klassifiziert, durchgekommen FROM runs WHERE id = ?", (run_id,)
    ).fetchone()
    bisher = tuple(int(wert or 0) for wert in lauf) if lauf is not None else (0, 0, 0)
    gefunden_persistiert = int(
        conn.execute("SELECT COUNT(*) FROM findings WHERE run_id = ?", (run_id,)).fetchone()[0]
    )
    klassifiziert_persistiert = int(
        conn.execute(
            """SELECT COUNT(DISTINCT finding_id) FROM assessments
               WHERE run_id = ? AND stufe IN ('classify', 'escalate')""",
            (run_id,),
        ).fetchone()[0]
    )
    durchgekommen_persistiert = int(
        conn.execute(
            """SELECT COUNT(*) FROM assessments a
               WHERE run_id = ? AND stufe IN ('classify', 'escalate')
                 AND ergebnis = 'zielsignal'
                 AND id = (SELECT MAX(neu.id) FROM assessments neu
                           WHERE neu.run_id = a.run_id AND neu.finding_id = a.finding_id
                             AND neu.stufe IN ('classify', 'escalate'))""",
            (run_id,),
        ).fetchone()[0]
    )
    if klassifiziert_persistiert:
        klassifiziert = klassifiziert_persistiert
        durchgekommen = durchgekommen_persistiert
    else:
        klassifiziert = max(bisher[1], klassifiziert_fallback)
        durchgekommen = max(bisher[2], durchgekommen_fallback)
    return (
        max(gefunden_persistiert, bisher[0], gefunden_fallback),
        klassifiziert,
        durchgekommen,
    )


def _stufe_ausfuehren(
    conn: sqlite3.Connection,
    run_id: int,
    stufe: str,
    funktion: Any,
    *,
    force: bool = False,
    blockierend: bool = True,
) -> Any:
    """Run one stage. `blockierend=False` lets the run continue past a failure.

    Added 16.08.2026 after a single defect in the rules stage killed four
    consecutive runs. The failures were recorded correctly in `stage_attempts`
    the whole time -- what was missing is that everything after them fell away
    too, including the report. Run 100 collected 20 items, died in `rules`, and
    produced no workbook at all, although the existing stock had been
    reportable for days.

    Which stage may fail without stopping the run is decided per stage at the
    call site, not here, and it is a judgement about consequences rather than
    about severity. The industry guidance is the same shape: define a failure
    path with fallback for mission-critical steps, and an "upon completion"
    path for the rest so the workflow is not blocked (Azure Data Factory,
    "Pipeline failure and error message"; Databricks, "Data Pipeline Best
    Practices"). It only works because every stage here is repeatable without
    paying twice -- that property already existed and is what makes continuing
    safe rather than reckless.

    Two stages stay blocking, and both for a concrete reason rather than
    caution: `rules` is the exclusion filter, so continuing without it means
    the expensive judgement pays for companies the hard rules had already
    thrown out; `report` is the result, so continuing past it leaves the run
    with nothing to show.

    A non-blocking failure is not swallowed: it stays in `stage_attempts`, and
    `_hat_teilfehler` turns the run into `partial`, which puts the red
    TEILERGEBNIS banner on the sheet. The reader sees that something broke.
    """
    if not force and _stufe_erfolgreich(conn, run_id, stufe):
        print(f"[scanner] Lauf {run_id}: {stufe} bereits erfolgreich -- wird übersprungen.")
        return None
    attempt_id = _stufe_starten(conn, run_id, stufe)
    try:
        ergebnis = funktion()
    except Exception as fehler:
        retryable = bool(getattr(fehler, "retryable", False))
        _stufe_beenden(
            conn,
            attempt_id,
            status="retryable_error" if retryable else "permanent_error",
            fehlerklasse=fehler.__class__.__name__,
            fehlermeldung=f"{fehler.__class__.__name__}: Stufe fehlgeschlagen",
        )
        if blockierend:
            raise
        print(
            f"[scanner] Stufe '{stufe}' fehlgeschlagen ({fehler.__class__.__name__}). "
            "Der Lauf geht weiter; der Fehler steht in stage_attempts und das Ergebnis "
            "wird als Teilergebnis gekennzeichnet.",
            file=sys.stderr,
        )
        return None
    lokaler_fehler = _lokaler_stufenfehler(conn, run_id, stufe)
    if lokaler_fehler is None:
        _stufe_beenden(conn, attempt_id, status="success", items_out=_ergebnis_anzahl(ergebnis))
    else:
        status, fehlerklasse = lokaler_fehler
        _stufe_beenden(
            conn,
            attempt_id,
            status=status,
            items_out=_ergebnis_anzahl(ergebnis),
            fehlerklasse=fehlerklasse,
            fehlermeldung="Mindestens eine Einzeleinheit ist offen.",
        )
    return ergebnis


def _hat_teilfehler(conn: sqlite3.Connection, run_id: int) -> bool:
    """Only the newest attempt per unit counts; a successful resume heals it."""
    abfragen = (
        """SELECT 1 FROM stage_attempts a
           WHERE a.run_id = ? AND a.id IN (
               SELECT MAX(id) FROM stage_attempts WHERE run_id = ? GROUP BY stufe
           ) AND a.status IN ('retryable_error','permanent_error','quarantined') LIMIT 1""",
        """SELECT 1 FROM source_attempts a
           WHERE a.run_id = ? AND a.id IN (
               SELECT MAX(id) FROM source_attempts WHERE run_id = ?
               GROUP BY source_id, COALESCE(task_id, ''), connector
           ) AND a.status IN ('retryable_error','permanent_error','quarantined') LIMIT 1""",
        """SELECT 1 FROM item_attempts a
           WHERE a.run_id = ? AND a.id IN (
               SELECT MAX(id) FROM item_attempts WHERE run_id = ?
               GROUP BY stufe, object_type, object_id
           ) AND a.status IN ('retryable_error','permanent_error','quarantined') LIMIT 1""",
    )
    return any(conn.execute(sql, (run_id, run_id)).fetchone() is not None for sql in abfragen)


def _abbruchgrund(conn: sqlite3.Connection, run_id: int) -> str | None:
    row = conn.execute("SELECT abbruchgrund FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        return f"Lauf {run_id} fehlt nach seiner Anlage in der Datenbank."
    return str(row[0]) if row[0] else None


def _hat_bewertung_oder_bericht(conn: sqlite3.Connection, run_id: int) -> bool:
    """ADR-0018: 'partial' promises something worth resuming or showing.

    A run that aborted before the first assessment and never produced a
    report has nothing to resume — calling that 'partial' hides a real
    failure behind a status that reads as "mostly worked".
    """
    hat_bewertung = (
        conn.execute("SELECT 1 FROM assessments WHERE run_id = ? LIMIT 1", (run_id,)).fetchone()
        is not None
    )
    return hat_bewertung or _stufe_erfolgreich(conn, run_id, "report")


def _ansprechpartner_sammeln(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    """`--top N`: walk the N highest-ranked callable candidates in one go.

    One run row for the whole batch, so the cost of the exercise is visible as a
    single figure rather than scattered across N runs. A single company that
    fails does not stop the rest — its error is reported and the walk continues.
    """
    anzahl = args.top
    if anzahl == -1:
        # `--top` ohne Zahl: die Voreinstellung aus config/lauf.yaml. Dort steht
        # auch die Begründung, warum die Zahl klein bleiben muss.
        anzahl = int((lade_yaml("lauf.yaml").get("enrich") or {}).get("automatisch_top", 0))
        if anzahl <= 0:
            print(
                "[scanner] enrich.automatisch_top steht in config/lauf.yaml auf 0 — "
                "es werden keine Ansprechpartner auf Vorrat geholt. Einzeln abrufen mit "
                'uv run scanner ansprechpartner "<Firma>".'
            )
            return 0

    kandidaten = enrich.anrufbare_kandidaten(conn, anzahl)
    if not kandidaten:
        print(
            "[scanner] Keine anrufbaren Kandidaten gefunden. Erwartet werden Fälle mit "
            "Phase (Anbahnung oder Krise) und einem echten Anlass — die entstehen erst "
            "nach einem Bewertungslauf."
        )
        return 0

    if args.dry_run:
        print(f"[scanner] Trockenlauf: {len(kandidaten)} Firmen würden abgefragt:")
        for zeile in kandidaten:
            print(f"  {zeile['firma']}")
        return 0

    run_id = _neuen_lauf_anlegen(conn, "enrich")
    mit_namen = 0
    ohne_namen: list[str] = []
    gefunden_gesamt = 0

    print(f"[scanner] Ansprechpartner für die obersten {len(kandidaten)} Kandidaten:\n")
    for zeile in kandidaten:
        firma = str(zeile["firma"])
        try:
            ergebnis = enrich.run(conn, run_id, firma)
        except enrich.KeineFirmeGefunden as fehler:
            print(f"  {firma[:44]:46s} übersprungen: {fehler}")
            continue
        except ClaudeAufrufFehler as fehler:
            # Billing and auth failures end the batch; a single bad item does not.
            if fehler.fehlerklasse in {"auth_fatal", "billing_fatal", "request_permanent"}:
                print(f"\n[scanner] Abbruch: {fehler}", file=sys.stderr)
                _lauf_beenden(conn, run_id, status="partial", abbruchgrund=str(fehler))
                return 1
            print(f"  {firma[:44]:46s} Fehler: {fehler.fehlerklasse}")
            continue

        if ergebnis.get("uebersprungen"):
            _lauf_beenden(conn, run_id, status="completed")
            return 0
        personen = ergebnis.get("personen", [])
        if personen:
            mit_namen += 1
            gefunden_gesamt += len(personen)
            for person in personen:
                print(f"  {firma[:44]:46s} {person['name'][:26]:28s} {person['funktion'][:40]}")
        else:
            ohne_namen.append(firma)
            print(f"  {firma[:44]:46s} kein Name im Artikeltext")

    kosten = conn.execute("SELECT kosten_usd FROM runs WHERE id = ?", (run_id,)).fetchone()[0]
    _lauf_beenden(conn, run_id, status="completed")
    print()
    print(f"  Firmen mit Ansprechpartner : {mit_namen} von {len(kandidaten)}")
    print(f"  Namen insgesamt            : {gefunden_gesamt}")
    print(f"  Kosten                     : {float(kosten):.4f} USD")
    print()
    print(
        f"  Gespeichert bis {enrich.aufbewahrung_tage()} Tage ab heute, "
        "danach automatisch gelöscht."
    )
    print("  Beim Anruf ist nach Art. 14 DSGVO über Herkunft, Zweck und Widerspruchsrecht")
    print("  zu informieren — der Wortlaut steht im Blatt 'Legende' der Excel.")
    return 0


def _kontakt_befehl(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    """The three on-demand contact commands (ADR-0007 addendum).

    Kept out of the stage machinery on purpose: these never open a run of their
    own accord as part of `scanner run`, and they are the only place in this
    program where personal data is created, deleted, or blocked.
    """
    if args.befehl == "kontakte-loeschen":
        firma = enrich.firma_finden(conn, args.firma)
        anzahl = enrich.kontakte_loeschen(conn, int(firma["id"]))
        print(f"[scanner] {anzahl} Ansprechpartner zu '{firma['name']}' gelöscht.")
        return 0

    if args.befehl == "kontakt-sperren":
        firma = enrich.firma_finden(conn, args.firma)
        enrich.sperre_setzen(conn, int(firma["id"]), args.name, args.grund)
        print(
            f"[scanner] Widerspruch festgehalten: '{args.name}' wird zu '{firma['name']}' "
            "nicht mehr ermittelt. Bereits gespeicherte Einträge wurden gelöscht."
        )
        return 0

    if args.top is not None:
        return _ansprechpartner_sammeln(conn, args)

    if not args.firma:
        print(
            "Fehler: Bitte einen Firmennamen angeben — oder --top N für die obersten "
            "Kandidaten der Rangfolge.",
            file=sys.stderr,
        )
        return 1

    run_id = _neuen_lauf_anlegen(conn, "enrich")
    ergebnis = enrich.run(conn, run_id, args.firma, trockenlauf=args.dry_run)
    if ergebnis.get("uebersprungen"):
        _lauf_beenden(conn, run_id, status="completed")
        return 0
    if args.dry_run:
        _lauf_beenden(conn, run_id, status="completed")
        return 0

    personen = ergebnis.get("personen", [])
    if not personen:
        print(
            f"[scanner] Kein Ansprechpartner zu '{ergebnis.get('firma', args.firma)}' im "
            "vorliegenden Artikeltext gefunden. Es wird ausschließlich der Artikel ausgewertet — "
            "kein Impressum, keine Netzwerke, keine Suche im Netz."
        )
    else:
        print(f"[scanner] Ansprechpartner zu '{ergebnis['firma']}':")
        for person in personen:
            print(f"  {person['name']} — {person['funktion']}")
            print(f"    Quelle: {person['quelle_url']}")
        print(
            f"\n  Gespeichert bis {enrich.aufbewahrung_tage()} Tage ab heute, danach automatisch "
            "gelöscht.\n"
            "  Beim Anruf ist nach Art. 14 DSGVO über Herkunft, Zweck und Widerspruchsrecht zu "
            "informieren —\n"
            "  der Wortlaut steht im Blatt 'Legende' der Excel.\n"
            "  Widerspruch festhalten: uv run scanner kontakt-sperren "
            f'"{ergebnis["firma"]}" "<Name>"'
        )
    _lauf_beenden(conn, run_id, status="completed")
    return 0


def _dry_run(stufe: str, run_id: int) -> None:
    # Validate the files the selected stage will need without touching a
    # source, the key, a model or the report output directory.
    lade_yaml("lauf.yaml")
    lade_yaml("modelle.yaml")
    stufen = {stufe} if stufe != "run" else set(STUFEN_REIHENFOLGE)
    if "collect" in stufen:
        for name in ("domains.yaml", "suchauftraege.yaml", "kandidatenfilter.yaml"):
            lade_yaml(name)
    if "triage" in stufen:
        triage.lade_prompt()
    if "identify" in stufen:
        identify.lade_prompt()
    if "rules" in stufen:
        for name in ("boersennotiert.yaml", "branchen_ausschluss.yaml", "pe_gesellschaften.yaml"):
            lade_yaml(name)
    if "classify" in stufen:
        classify.lade_prompt()
    if "anhaeufung" in stufen:
        lade_yaml("anhaeufung.yaml")
        lade_yaml("suchauftraege.yaml")
    if "report" in stufen:
        lade_yaml("scoring.yaml")
        report.AUFHAENGER_PROMPT_PATH.read_text(encoding="utf-8")
    print(f"[scanner] Trockenlauf {run_id}: Stufe '{stufe}' ist ausführbar geplant.")
    if stufe == "run":
        print(f"[scanner] Reihenfolge: {' -> '.join(STUFEN_REIHENFOLGE)}")
    print("[scanner] Keine Quelle, kein Claude-Aufruf und kein Bericht wurden ausgeführt.")


def _einzelstufe(
    conn: sqlite3.Connection, run_id: int, stufe: str, funde: list[int] | None = None
) -> int:
    if stufe == "collect":
        gefunden = _stufe_ausfuehren(
            conn, run_id, "collect", lambda: collect.run(conn, run_id, lauf_abschliessen=False)
        )
        assert isinstance(gefunden, int)
        grund = _abbruchgrund(conn, run_id)
        if grund:
            _letzten_stufenfehler_nachtragen(conn, run_id, "collect", grund)
            _lauf_beenden(conn, run_id, gefunden=gefunden, status="partial")
            print(f"[scanner] Abbruch: {grund}", file=sys.stderr)
            return 2
        status = "partial" if _hat_teilfehler(conn, run_id) else "completed"
        _lauf_beenden(conn, run_id, gefunden=gefunden, status=status)
        print(f"[scanner] {gefunden} neue Funde gespeichert.")
        return 2 if status == "partial" else 0

    if stufe == "triage":
        ergebnis = _stufe_ausfuehren(conn, run_id, "triage", lambda: triage.run(conn, run_id))
        assert isinstance(ergebnis, dict)
        status = "partial" if _hat_teilfehler(conn, run_id) else "completed"
        _lauf_beenden(conn, run_id, status=status)
        print(f"[scanner] Vorauswahl abgeschlossen: {ergebnis}")
        return 2 if status == "partial" else 0

    if stufe == "identify":
        ergebnis = _stufe_ausfuehren(conn, run_id, "identify", lambda: identify.run(conn, run_id))
        assert isinstance(ergebnis, dict)
        status = "partial" if _hat_teilfehler(conn, run_id) else "completed"
        _lauf_beenden(conn, run_id, status=status)
        print(f"[scanner] Firmenerkennung abgeschlossen: {ergebnis}")
        return 2 if status == "partial" else 0

    if stufe == "rules":
        ergebnis = _stufe_ausfuehren(conn, run_id, "rules", lambda: rules.run(conn, run_id))
        assert isinstance(ergebnis, dict)
        status = "partial" if _hat_teilfehler(conn, run_id) else "completed"
        _lauf_beenden(conn, run_id, status=status)
        print(f"[scanner] Regelprüfung abgeschlossen: {ergebnis}")
        return 2 if status == "partial" else 0

    if stufe == "classify":
        ergebnis = _stufe_ausfuehren(
            conn, run_id, "classify", lambda: classify.run(conn, run_id, nur_funde=funde)
        )
        assert isinstance(ergebnis, dict)
        _gefunden, klassifiziert, durchgekommen = _laufzaehler(
            conn,
            run_id,
            klassifiziert_fallback=sum(ergebnis.values()),
            durchgekommen_fallback=ergebnis.get("zielsignal", 0),
        )
        status = "partial" if _hat_teilfehler(conn, run_id) else "completed"
        _lauf_beenden(
            conn,
            run_id,
            klassifiziert=klassifiziert,
            durchgekommen=durchgekommen,
            status=status,
        )
        print(f"[scanner] Klassifikation abgeschlossen: {ergebnis}")
        return 2 if status == "partial" else 0

    if stufe == "anhaeufung":
        ergebnis = _stufe_ausfuehren(
            conn, run_id, "anhaeufung", lambda: anhaeufung.run(conn, run_id)
        )
        assert isinstance(ergebnis, dict)
        status = "partial" if _hat_teilfehler(conn, run_id) else "completed"
        _lauf_beenden(conn, run_id, status=status)
        print(f"[scanner] Signal-Anhäufung abgeschlossen: {ergebnis}")
        return 2 if status == "partial" else 0

    if stufe == "report":
        status_vorher = "partial" if _hat_teilfehler(conn, run_id) else "completed"
        conn.execute("UPDATE runs SET status = ? WHERE id = ?", (status_vorher, run_id))
        conn.commit()
        pfad = _stufe_ausfuehren(conn, run_id, "report", lambda: report.run(conn, run_id))
        assert isinstance(pfad, Path)
        status = "partial" if _hat_teilfehler(conn, run_id) else "completed"
        _lauf_beenden(conn, run_id, status=status)
        _bericht_finalisieren(conn, run_id, pfad)
        print(f"[scanner] Bericht erstellt: {pfad}")
        return 2 if status == "partial" else 0

    raise AssertionError(f"Unhandled stage: {stufe}")


def _gesamt_lauf(conn: sqlite3.Connection, run_id: int) -> int:
    # Before anything that costs money: a run whose workbook has nowhere to go
    # would pay for the assessment and then fail at the very last step.
    try:
        ordner = report.berichte_ordner()
    except report.BerichtsordnerFehlt as fehler:
        print(f"[scanner] Abbruch: {fehler}", file=sys.stderr)
        _lauf_beenden(conn, run_id, status="failed", abbruchgrund=str(fehler))
        return 1
    print(f"[scanner] Berichtsordner: {ordner}")

    # Zuerst löschen, dann sammeln. Die Reihenfolge ist der Punkt: Eine
    # Aufbewahrungsfrist, die nur greift wenn der Lauf durchläuft, ist keine.
    # Bricht er in der Bewertung ab, sind die abgelaufenen Daten trotzdem weg.
    # Kostet nichts -- reine Datenbankarbeit, kein Modellaufruf.
    print(f"[scanner] Lauf {run_id}: loeschen (Aufbewahrungsfristen)")
    _stufe_ausfuehren(
        conn,
        run_id,
        "loeschen",
        lambda: loeschen.run(conn, run_id),
        force=True,
        # Nicht blockierend: Eine gescheiterte Löschung ist ein Mangel, aber sie
        # ist kein Grund, dem Leser den Bericht vorzuenthalten. Sie steht in
        # stage_attempts und macht den Lauf zum Teilergebnis, wird also sichtbar.
        blockierend=False,
    )

    print(f"[scanner] Lauf {run_id}: collect")
    collect_neu = not _stufe_erfolgreich(conn, run_id, "collect")
    collect_ergebnis = _stufe_ausfuehren(
        conn,
        run_id,
        "collect",
        lambda: collect.run(conn, run_id, lauf_abschliessen=False),
        force=collect_neu,
        # Ohne neue Meldungen bleibt der vorhandene Bestand berichtsfähig.
        blockierend=False,
    )
    if collect_ergebnis is None:
        gefunden = int(
            conn.execute("SELECT gefunden FROM runs WHERE id = ?", (run_id,)).fetchone()[0]
        )
    else:
        gefunden = int(collect_ergebnis)
    grund = _abbruchgrund(conn, run_id)
    if grund:
        _letzten_stufenfehler_nachtragen(conn, run_id, "collect", grund)
        status = "partial" if _hat_bewertung_oder_bericht(conn, run_id) else "failed"
        _lauf_beenden(conn, run_id, gefunden=gefunden, abbruchgrund=grund, status=status)
        print(f"[scanner] Abbruch: {grund}", file=sys.stderr)
        return 2 if status == "partial" else 1

    # Triage before identify (ADR-0022): what the cheap stage rejects never
    # reaches company recognition, the hard rules or the expensive judgement,
    # which is where the entire cost saving of this ordering sits.
    print(f"[scanner] Lauf {run_id}: triage (Vorauswahl)")
    triage_schon_erfolgreich = _stufe_erfolgreich(conn, run_id, "triage")
    triage_neu = collect_neu or not triage_schon_erfolgreich
    vorauswahl = _stufe_ausfuehren(
        conn,
        run_id,
        "triage",
        lambda: triage.run(conn, run_id),
        force=triage_neu,
        # Ein einzelner Fehler INNERHALB der Vorauswahl darf den Lauf nicht
        # anhalten: Der betroffene Fund geht ungeprüft weiter, das ist teurer,
        # aber nicht falsch. Der Ausfall der GANZEN Stufe ist etwas anderes und
        # wird unten gesondert behandelt.
        blockierend=False,
    )
    # ACHTUNG, diese Unterscheidung hat schon zweimal zu Fehlern geführt:
    # `_stufe_ausfuehren` liefert `None` in ZWEI verschiedenen Fällen -- die
    # Stufe ist gescheitert, ODER sie wurde übersprungen, weil sie in diesem
    # Lauf bereits erfolgreich war (`--resume`). Nur das Erste ist ein Ausfall.
    #
    # Maßgeblich ist, ob die Stufe in DIESEM Aufruf lief, nicht ob sie
    # irgendwann in diesem Lauf einmal erfolgreich war. Der Unterschied ist
    # nicht theoretisch: Scheitert `collect` im ersten Versuch, läuft die dann
    # leere Triage erfolgreich durch; beim Fortsetzen liefert `collect` neue
    # Funde, die Triage wird erneut ausgeführt und fällt aus -- der alte Erfolg
    # stünde noch in der Datenbank und würde den Ausfall verdecken. Genau
    # dieser Ablauf wurde am 16.08.2026 nachgestellt.
    #
    # Ein Einzelfehler innerhalb einer sonst durchgelaufenen Triage bleibt
    # folgenlos: Er liefert ein Ergebnis, nur eben mit Fehlern, also nicht None.
    triage_uebersprungen = not triage_neu and triage_schon_erfolgreich
    triage_ausgefallen = vorauswahl is None and not triage_uebersprungen
    if vorauswahl is None:
        vorauswahl = {}

    # Fällt die Vorauswahl vollständig aus, werden die beiden bezahlten Stufen
    # danach übersprungen. Beide Warteschlangen lassen einen Fund ohne
    # Triage-Urteil ausdrücklich zu (identify.py, classify.py) -- richtig
    # gedacht für den Einzelfehler, verkehrt herum beim Totalausfall: Dann
    # bezahlt der Lauf genau das Rauschen, das die Vorauswahl aussortieren
    # sollte, bis die Kostenbremse greift. Die Bremse begrenzt den Schaden,
    # sie macht die Arbeit nicht brauchbar.
    #
    # Übersprungen, nicht abgebrochen: Was bereits bewertet ist, bleibt es, der
    # Bericht entsteht, der Lauf endet auf `partial`, und der nächste Lauf holt
    # die Vorauswahl ohne Doppelzahlung nach.
    if triage_ausgefallen:
        print(
            "[scanner] Vorauswahl ausgefallen — identify und classify werden in diesem "
            "Lauf übersprungen, damit nicht für ungefiltertes Rauschen bezahlt wird. "
            "Der Bericht entsteht aus dem vorhandenen Bestand.",
            file=sys.stderr,
        )

    erkennung: dict[str, Any] = {}
    if triage_ausgefallen:
        identify_neu = False
    else:
        print(f"[scanner] Lauf {run_id}: identify")
        identify_neu = triage_neu or not _stufe_erfolgreich(conn, run_id, "identify")
        erkennung = (
            _stufe_ausfuehren(
                conn,
                run_id,
                "identify",
                lambda: identify.run(conn, run_id),
                force=identify_neu,
                # Ohne erkannte Firma greift die vorhandene Regel `ohne_firma` — der
                # Fund fällt sichtbar heraus statt den Lauf mitzunehmen.
                blockierend=False,
            )
            or {}
        )

    # Consolidation before exclusion — Muss-Anforderung 9-1. The stage ledger
    # is the proof: `SELECT stufe, gestartet_am FROM stage_attempts WHERE
    # run_id = ? ORDER BY id` shows anhäufung ahead of rules for every run.
    print(f"[scanner] Lauf {run_id}: anhaeufung (Zusammenführung vor Ausschluss)")
    anhaeufung_neu = identify_neu or not _stufe_erfolgreich(conn, run_id, "anhaeufung")
    gruppierung = _stufe_ausfuehren(
        conn,
        run_id,
        "anhaeufung",
        lambda: anhaeufung.run(conn, run_id),
        force=anhaeufung_neu,
        # Reine Gruppierung ohne Modellaufruf. Fällt sie aus, steht jeder Fund
        # einzeln im Bericht statt zusammengefasst — unschön, nicht falsch.
        blockierend=False,
    )
    if gruppierung is None:
        gruppierung = {}

    print(f"[scanner] Lauf {run_id}: rules")
    rules_neu = anhaeufung_neu or not _stufe_erfolgreich(conn, run_id, "rules")
    regel_ergebnis = _stufe_ausfuehren(
        conn, run_id, "rules", lambda: rules.run(conn, run_id), force=rules_neu
    )
    if regel_ergebnis is None:
        regel_ergebnis = {}

    klassifikation: dict[str, Any] = {}
    # Wird die Bewertung übersprungen, erbt der Bericht die Neuigkeit der
    # Regelstufe: Auch ohne neue Bewertung hat sich der Bestand durch Löschung
    # und Zusammenführung verändert, und der Lauf soll eine Excel hinterlassen.
    classify_neu = rules_neu
    if triage_ausgefallen:
        print(
            "[scanner] classify übersprungen — ohne Vorauswahl wäre jeder ungeprüfte "
            "Fund einzeln zu bezahlen.",
            file=sys.stderr,
        )
    else:
        print(f"[scanner] Lauf {run_id}: classify")
        classify_neu = rules_neu or not _stufe_erfolgreich(conn, run_id, "classify")
        klassifikation = (
            _stufe_ausfuehren(
                conn,
                run_id,
                "classify",
                lambda: classify.run(conn, run_id),
                force=classify_neu,
                # Was bewertet ist, bleibt bewertet und ist bezahlt. Der Rest kommt beim
                # nächsten Lauf dran, ohne dass etwas doppelt bezahlt wird. Ein Bericht
                # über den bisherigen Stand ist mehr wert als gar keiner.
                blockierend=False,
            )
            or {}
        )

    # Second consolidation pass: findings whose Anlassart only the model could
    # determine were counted as `ohne_anlassart` in the first pass and left
    # unassigned. Always forced — the first pass already marked the stage
    # successful, so without force this would be skipped as "already done".
    print(f"[scanner] Lauf {run_id}: anhaeufung (Nachlese nach der Bewertung)")
    nachlese = _stufe_ausfuehren(
        conn,
        run_id,
        "anhaeufung",
        lambda: anhaeufung.run(conn, run_id),
        force=True,
        # Wie der erste Durchgang: Gruppierung ohne Modellaufruf. Und weil sie
        # unmittelbar vor dem Bericht liegt, wäre ein Abbruch hier besonders
        # ärgerlich — die teure Bewertung ist dann bereits bezahlt.
        blockierend=False,
    )
    if isinstance(nachlese, dict):
        for schluessel, wert in nachlese.items():
            gruppierung[schluessel] = gruppierung.get(schluessel, 0) + wert

    print(f"[scanner] Lauf {run_id}: report")
    report_neu = classify_neu or not _stufe_erfolgreich(conn, run_id, "report")
    status_vor_bericht = "partial" if _hat_teilfehler(conn, run_id) else "completed"
    conn.execute("UPDATE runs SET status = ? WHERE id = ?", (status_vor_bericht, run_id))
    conn.commit()
    bericht = _stufe_ausfuehren(
        conn,
        run_id,
        "report",
        lambda: report.run(conn, run_id),
        force=report_neu,
    )
    if bericht is None:
        bericht = Path("bereits erzeugt")

    status = "partial" if _hat_teilfehler(conn, run_id) else "completed"
    # `wartend_wegen_deckel` counts findings that were deliberately NOT judged
    # this run (ADR-0022). Summing it into `klassifiziert` would report work
    # that never happened, and the report's own numbers would contradict the
    # assessments table.
    gefunden, klassifiziert, durchgekommen = _laufzaehler(
        conn,
        run_id,
        gefunden_fallback=gefunden,
        klassifiziert_fallback=sum(
            wert
            for schluessel, wert in klassifikation.items()
            if schluessel != "wartend_wegen_deckel"
        ),
        durchgekommen_fallback=klassifikation.get("zielsignal", 0),
    )
    _lauf_beenden(
        conn,
        run_id,
        gefunden=gefunden,
        klassifiziert=klassifiziert,
        durchgekommen=durchgekommen,
        status=status,
    )
    if isinstance(bericht, Path) and bericht.exists():
        _bericht_finalisieren(conn, run_id, bericht)
    _sicherung_anlegen(conn, run_id)
    print(
        f"[scanner] Lauf {run_id} abgeschlossen: {gefunden} neue Funde, "
        f"Vorauswahl {vorauswahl}, Firmenerkennung {erkennung}, "
        f"Anhäufung {gruppierung}, Regeln {regel_ergebnis}, "
        f"Klassifikation {klassifikation}, Bericht {bericht}."
    )
    return 2 if status == "partial" else 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scanner",
        description="Transformation-Signale erfassen, prüfen und als Excel-Bericht ausgeben.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help=f"Alternative SQLite-Datei (Standard: {DB_PATH}).",
    )
    subparsers = parser.add_subparsers(dest="befehl", required=True)

    for name, hilfe in (
        ("collect", "Öffentliche Quellen erfassen."),
        ("triage", "Vorauswahl: Organisations-Meldung oder Rauschen (billiges Modell)."),
        ("identify", "Bestimmen, über welche Firma ein Fund handelt (vor den Regeln)."),
        ("anhaeufung", "Funde zu Firmenereignissen gruppieren und Status pflegen."),
        ("rules", "Harte Zielgruppenregeln anwenden."),
        ("classify", "Das inhaltliche Kernkriterium bewerten."),
        ("report", "Den Excel-Bericht erzeugen."),
        ("run", "Alle vorhandenen Stufen gemeinsam ausführen."),
    ):
        stage_parser = subparsers.add_parser(name, help=hilfe)
        stage_parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Nur Konfiguration und Ablauf prüfen; keine Quellen oder API aufrufen.",
        )
        if name == "classify":
            stage_parser.add_argument(
                "--funde",
                type=int,
                nargs="+",
                metavar="FUND_NR",
                help=(
                    "Nur diese Funde (Spalte 'Fund-Nr.') neu bewerten, auch wenn sie schon "
                    "bewertet sind. Kostet je Fund einen Modellaufruf."
                ),
            )
        if name == "run":
            stage_parser.add_argument(
                "--resume",
                type=int,
                metavar="RUN_ID",
                help=(
                    "Einen unvollständigen Gesamtlauf mit derselben ID und Kostenbremse fortsetzen."
                ),
            )

    review_parser = subparsers.add_parser(
        "entscheiden", help="Eine menschliche Review-Entscheidung festhalten."
    )
    review_parser.add_argument("nummer", type=int, help="Nummer aus der Berichtsspalte 'Nr.'.")
    review_parser.add_argument("entscheidung", choices=entscheiden.ALLOWED_DECISIONS)
    review_parser.add_argument("--grund", default=None, help="Optionale Begründung.")
    review_parser.add_argument(
        "--dry-run", action="store_true", help="Entscheidung prüfen, aber nicht speichern."
    )

    outcome_parser = subparsers.add_parser(
        "vertrieb", help="Ein beobachtetes Vertriebsergebnis festhalten."
    )
    outcome_parser.add_argument("nummer", type=int, help="Nummer aus der Berichtsspalte 'Nr.'.")
    outcome_parser.add_argument("outcome", choices=entscheiden.ALLOWED_OUTCOMES)
    outcome_parser.add_argument("--notiz", default=None, help="Optionale sachliche Notiz.")
    outcome_parser.add_argument(
        "--dry-run", action="store_true", help="Ergebnis prüfen, aber nicht speichern."
    )

    # Deliberately NOT in the stage list above: this is the one command that
    # creates personal data, and it must never be reachable by a scheduled run
    # (ADR-0007 addendum, PRIVACY.md). It exists only as an explicit request.
    kontakt_parser = subparsers.add_parser(
        "ansprechpartner",
        help="Ansprechpartner einer Firma auf Abruf ermitteln (verarbeitet Personendaten).",
    )
    kontakt_parser.add_argument(
        "firma",
        nargs="?",
        help="Firmenname wie in der Excel-Spalte 'Unternehmen'. Entfällt bei --top.",
    )
    kontakt_parser.add_argument(
        "--top",
        type=int,
        nargs="?",
        const=-1,  # -1 = "nimm die Zahl aus config/lauf.yaml"
        default=None,
        metavar="N",
        help=(
            "Statt einer Firma die obersten N Kandidaten der Rangfolge durchgehen. "
            "Ohne Zahl gilt enrich.automatisch_top aus config/lauf.yaml. "
            f"Höchstens {enrich.MAX_SAMMELABRUF} je Aufruf, damit ein Vertipper nicht "
            "genau die Vorratssammlung wäre, die ADR-0007 ausschliesst."
        ),
    )
    kontakt_parser.add_argument(
        "--dry-run", action="store_true", help="Nur zeigen, was gefragt würde."
    )

    loeschen_parser = subparsers.add_parser(
        "kontakte-loeschen", help="Alle gespeicherten Ansprechpartner einer Firma löschen."
    )
    loeschen_parser.add_argument("firma", help="Firmenname.")

    sperren_parser = subparsers.add_parser(
        "kontakt-sperren",
        help="Widerspruch nach Art. 21 DSGVO festhalten — Person wird nie wieder ermittelt.",
    )
    sperren_parser.add_argument("firma", help="Firmenname.")
    sperren_parser.add_argument("name", help="Name der Person, die widersprochen hat.")
    sperren_parser.add_argument("--grund", default=None, help="Optionale sachliche Notiz.")
    return parser


def main(argv: list[str] | None = None) -> int:
    # Before argparse: `--help` prints umlauts too, and on Windows a piped
    # stream would otherwise use the ANSI code page. See scanner/ausgabe.py.
    erzwinge_utf8_ausgabe()
    protokoll_mitschreiben(os.environ.get("SCANNER_PROTOKOLL"))
    args = _parser().parse_args(argv)
    conn = connect(args.db)
    init_schema(conn)

    if args.befehl == "entscheiden":
        try:
            entscheiden._pruefe_entscheidung(args.entscheidung)  # noqa: SLF001
            if args.dry_run:
                print("[scanner] Trockenlauf: Entscheidung ist syntaktisch gültig.")
                return 0
            lauf = lade_yaml("lauf.yaml")
            firma = entscheiden.entscheiden(
                conn,
                args.nummer,
                args.entscheidung,
                args.grund,
                str(lauf["entschieden_von"]),
            )
            print(f"[scanner] Entscheidung gespeichert: {firma} -> {args.entscheidung}.")
            return 0
        except entscheiden.KaufmannsFehler as fehler:
            print(f"Fehler: {fehler}", file=sys.stderr)
            return 1
        finally:
            conn.close()

    if args.befehl == "vertrieb":
        try:
            if args.dry_run:
                print("[scanner] Trockenlauf: Vertriebsstatus ist syntaktisch gültig.")
                return 0
            lauf = lade_yaml("lauf.yaml")
            firma = entscheiden.vertriebsergebnis(
                conn,
                args.nummer,
                args.outcome,
                args.notiz,
                str(lauf["entschieden_von"]),
            )
            print(f"[scanner] Vertriebsstatus gespeichert: {firma} -> {args.outcome}.")
            return 0
        except entscheiden.KaufmannsFehler as fehler:
            print(f"Fehler: {fehler}", file=sys.stderr)
            return 1
        finally:
            conn.close()

    if args.befehl in {"ansprechpartner", "kontakte-loeschen", "kontakt-sperren"}:
        try:
            return _kontakt_befehl(conn, args)
        except enrich.KeineFirmeGefunden as fehler:
            # Vom Bediener behebbar — meist eine andere Schreibweise des
            # Firmennamens. Das verdient einen Satz, der sagt was zu tun ist,
            # keinen Programmabsturz mit Stapelspur.
            print(f"Fehler: {fehler}", file=sys.stderr)
            return 1
        finally:
            conn.close()

    resume_id = getattr(args, "resume", None)
    if args.dry_run:
        if resume_id is not None:
            print("Fehler: --resume und --dry-run sind nicht gemeinsam erlaubt.", file=sys.stderr)
            conn.close()
            return 1
        try:
            _dry_run(args.befehl, 0)
            return 0
        finally:
            conn.close()
    if resume_id is not None:
        vorhanden = conn.execute(
            "SELECT stufe, status FROM runs WHERE id = ?", (resume_id,)
        ).fetchone()
        if vorhanden is None or vorhanden["stufe"] != "run":
            print(f"Fehler: Gesamtlauf {resume_id} existiert nicht.", file=sys.stderr)
            conn.close()
            return 1
        if vorhanden["status"] == "completed":
            print(
                f"Fehler: Lauf {resume_id} ist bereits vollständig abgeschlossen.",
                file=sys.stderr,
            )
            conn.close()
            return 1
        run_id = int(resume_id)
        conn.execute(
            """UPDATE runs
               SET status = 'running', beendet_am = NULL, abbruchgrund = NULL
               WHERE id = ?""",
            (run_id,),
        )
        # An attempt still marked running belongs to the process that died or
        # hung; nothing will ever finish it. Close it, so the record shows an
        # interruption instead of work that seems to be in progress.
        jetzt = datetime.now(UTC).isoformat(timespec="seconds")
        for tabelle in ("stage_attempts", "item_attempts"):
            conn.execute(
                f"""UPDATE {tabelle}
                    SET status = 'retryable_error', fehlerklasse = 'unterbrochen',
                        fehlermeldung = 'Prozess vor Abschluss beendet; Lauf fortgesetzt.',
                        beendet_am = ?
                    WHERE run_id = ? AND status = 'running'""",
                (jetzt, run_id),
            )
        conn.commit()
    else:
        run_id = _neuen_lauf_anlegen(conn, args.befehl)
    print(f"[scanner] Lauf {run_id} gestartet (Datenbank: {args.db or DB_PATH}).")
    try:
        if args.befehl == "run":
            return _gesamt_lauf(conn, run_id)
        return _einzelstufe(conn, run_id, args.befehl, getattr(args, "funde", None))
    except (
        BudgetUeberschritten,
        ServerToolFortsetzungUeberschritten,
    ) as fehler:
        grund = _abbruchgrund(conn, run_id) or str(fehler)
        status = "partial" if _hat_bewertung_oder_bericht(conn, run_id) else "failed"
        _lauf_beenden(conn, run_id, abbruchgrund=grund, status=status)
        print(f"[scanner] Abbruch: {fehler}", file=sys.stderr)
        return 2 if status == "partial" else 1
    except (KonfigurationsFehler, SchluesselFehlt) as fehler:
        grund = _abbruchgrund(conn, run_id) or str(fehler)
        _lauf_beenden(conn, run_id, abbruchgrund=grund, status="failed")
        print(f"[scanner] Abbruch: {fehler}", file=sys.stderr)
        return 1
    except Exception as fehler:
        retryable = bool(getattr(fehler, "retryable", False))
        _lauf_beenden(
            conn,
            run_id,
            abbruchgrund=f"{fehler.__class__.__name__}: Lauf fehlgeschlagen",
            status="partial" if retryable else "failed",
        )
        print(
            f"[scanner] Fehler: {fehler.__class__.__name__}: Lauf fehlgeschlagen",
            file=sys.stderr,
        )
        return 2 if retryable else 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
