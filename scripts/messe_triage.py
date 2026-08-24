"""Measure the opened pre-selection before spending money on the real judgement.

Answers the one question that decides whether a full run costs 4 USD or 15:
how many of the articles the free feeds deliver does the triage let through?

Runs against a SEPARATE database file, never the production one, and uses the
real production code at both steps -- `collect.sammle_direktabruf` for the free
WordPress fetch and `triage.run` for the judgement. A re-implementation here
would measure the re-implementation, not the pipeline.

The web search is deliberately not touched: it is the expensive half of
collection (3.90 USD for one new finding in run 7) and has nothing to do with
the question being asked.

Two steps, so the free half can be checked before the paid half starts:

    uv run python scripts/messe_triage.py              # free: fetch and count
    uv run python scripts/messe_triage.py --triage     # ~0.30 USD: judge them

Usage of the result: docs/recherche/triage-messung-2026-08-09.md
"""

from __future__ import annotations

import argparse
import sqlite3
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from scanner import triage
from scanner.claude import lade_yaml
from scanner.collect import sammle_direktabruf
from scanner.db import connect, init_schema

PROJEKT = Path(__file__).resolve().parent.parent
MESS_DB = PROJEKT / "data" / "messung-triage.db"


def _neuen_lauf_anlegen(conn: sqlite3.Connection) -> int:
    cursor = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe) VALUES (?, ?)",
        (datetime.now(UTC).isoformat(timespec="seconds"), "messung"),
    )
    conn.commit()
    run_id = cursor.lastrowid
    assert run_id is not None
    return run_id


def _erfassen(conn: sqlite3.Connection) -> int:
    lauf_cfg = lade_yaml("lauf.yaml")
    domains_cfg = lade_yaml("domains.yaml")
    run_id = _neuen_lauf_anlegen(conn)
    ergebnis = sammle_direktabruf(conn, run_id, domains_cfg, int(lauf_cfg["max_alter_tage"]))
    print(f"\nDirektabruf abgeschlossen: {ergebnis.neue_funde} neue Funde gespeichert.")
    return run_id


def _bestand_zeigen(conn: sqlite3.Connection) -> None:
    gesamt = int(conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0])
    print("\n" + "=" * 74)
    print("BESTAND NACH ERFASSUNG")
    print("=" * 74)
    print(f"Funde gesamt: {gesamt}")
    print("\nWie die alte Stichwortliste entschieden haette:")
    for zeile in conn.execute(
        """SELECT COALESCE(anlassart, '(ohne Anlassart)') AS art, COUNT(*) AS n
           FROM findings GROUP BY art ORDER BY n DESC"""
    ):
        print(f"  {zeile['art']:<28} {zeile['n']:>4}")
    mit_anlass = int(
        conn.execute("SELECT COUNT(*) FROM findings WHERE anlassart IS NOT NULL").fetchone()[0]
    )
    print(
        f"\n  Die Stichwortliste haette {mit_anlass} von {gesamt} behalten "
        f"({mit_anlass / gesamt * 100:.1f} %), der Rest waere unsichtbar verloren gewesen."
        if gesamt
        else ""
    )


def _triage_auswerten(conn: sqlite3.Connection) -> None:
    print("\n" + "=" * 74)
    print("ERGEBNIS DER VORAUSWAHL")
    print("=" * 74)
    verteilung = Counter()
    for zeile in conn.execute(
        "SELECT ergebnis, COUNT(*) AS n FROM assessments WHERE stufe='triage' GROUP BY ergebnis"
    ):
        verteilung[str(zeile["ergebnis"])] = int(zeile["n"])
    gesamt = sum(verteilung.values())
    weiter = verteilung.get(triage.ERGEBNIS_WEITER, 0)
    print(f"Beurteilt:      {gesamt}")
    print(f"Durchgelassen:  {weiter}" + (f"  ({weiter / gesamt * 100:.1f} %)" if gesamt else ""))
    print(f"Als Rauschen:   {verteilung.get(triage.ERGEBNIS_RAUSCHEN, 0)}")

    kosten = conn.execute("SELECT SUM(kosten_usd) FROM runs").fetchone()[0]
    print(f"\nTatsaechliche Kosten dieser Messung: {float(kosten or 0):.4f} USD")

    deckel = int(lade_yaml("lauf.yaml").get("max_bewertungen_je_lauf", 0) or 0)
    preis = 0.04  # gemessen am echten Fund (0,0399 USD), siehe config/lauf.yaml
    zu_bewerten = min(weiter, deckel) if deckel else weiter
    print(
        f"Hochrechnung Kernbewertung: {zu_bewerten} x {preis:.2f} USD "
        f"= {zu_bewerten * preis:.2f} USD je Lauf"
    )
    if deckel and weiter > deckel:
        print(f"  (Deckel greift: {weiter - deckel} Funde warten auf den naechsten Lauf.)")

    print("\n--- 20 abgelehnte zum Nachlesen von Hand ---")
    print("Pflicht laut Plan: hoechstens 2 echte Faelle duerfen darunter sein.\n")
    for zeile in conn.execute(
        """SELECT f.titel, f.quelle_domain, a.begruendung
           FROM assessments a JOIN findings f ON f.id = a.finding_id
           WHERE a.stufe='triage' AND a.ergebnis=? ORDER BY RANDOM() LIMIT 20""",
        (triage.ERGEBNIS_RAUSCHEN,),
    ):
        print(f"  [{zeile['quelle_domain']}] {zeile['titel']}")
        print(f"      -> {zeile['begruendung']}\n")

    print("--- 10 durchgelassene zur Gegenprobe ---\n")
    for zeile in conn.execute(
        """SELECT f.titel, f.quelle_domain, a.anlassart
           FROM assessments a JOIN findings f ON f.id = a.finding_id
           WHERE a.stufe='triage' AND a.ergebnis=? ORDER BY RANDOM() LIMIT 10""",
        (triage.ERGEBNIS_WEITER,),
    ):
        print(f"  [{zeile['anlassart'] or '?'}] {zeile['titel']}  ({zeile['quelle_domain']})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--triage",
        action="store_true",
        help="Die Vorauswahl wirklich ausfuehren. KOSTET GELD (rund 0,30 USD).",
    )
    parser.add_argument(
        "--neu",
        action="store_true",
        help="Messdatenbank vorher loeschen und neu erfassen.",
    )
    args = parser.parse_args()

    if args.neu and MESS_DB.exists():
        MESS_DB.unlink()
        print(f"Messdatenbank geloescht: {MESS_DB}")

    frisch = not MESS_DB.exists()
    conn = connect(MESS_DB)
    init_schema(conn)

    if frisch:
        print(f"Messdatenbank: {MESS_DB}")
        print("Erfasse ueber den kostenlosen Direktabruf (keine Websuche)...\n")
        _erfassen(conn)
    else:
        print(f"Messdatenbank vorhanden: {MESS_DB} (mit --neu neu erfassen)")

    _bestand_zeigen(conn)

    if not args.triage:
        print(
            "\nVorauswahl NICHT ausgefuehrt. Mit --triage starten "
            "(kostet rund 0,30 USD und beantwortet, wie teuer ein voller Lauf wird)."
        )
        conn.close()
        return 0

    run_id = _neuen_lauf_anlegen(conn)
    print(f"\nStarte Vorauswahl auf der Messdatenbank (Lauf {run_id})...")
    zaehler = triage.run(conn, run_id)
    print(f"Vorauswahl abgeschlossen: {zaehler}")
    _triage_auswerten(conn)
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
