"""Prueft am echten System, ob der Zwischenspeicher fuer den Auftragstext greift.

Warum es dieses Skript gibt: Ob Anthropic den Auftragstext tatsaechlich
zwischenspeichert, steht in der Antwort — nicht im Code. Die Anfrage kann
formal richtig gebaut sein und trotzdem nichts cachen (zu kurzer Prompt,
abweichende Bytes, abgelaufener Eintrag). Nur zwei echte Aufrufe zeigen es.

Kosten: rund 0,10 USD. Laufzeit: etwa 20 Sekunden.

    uv run python scripts/caching_pruefen.py

Der zweite Aufruf muss `cache_read_input_tokens` > 0 melden. Steht dort 0,
greift der Zwischenspeicher nicht und die erwartete Ersparnis tritt nicht ein.
"""

from __future__ import annotations

import sys

from scanner.classify import ROLLE, _finding_prompt, ausgabeschema, lade_prompt
from scanner.claude import ClaudeAdapter
from scanner.db import connect


def _werte(antwort: object) -> tuple[int, int, int]:
    """(frisch bezahlt, in den Speicher geschrieben, aus dem Speicher gelesen)."""
    usage = getattr(antwort, "usage", None)
    if usage is None:
        return (0, 0, 0)
    return (
        int(getattr(usage, "input_tokens", 0) or 0),
        int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
        int(getattr(usage, "cache_read_input_tokens", 0) or 0),
    )


def main() -> int:
    conn = connect()
    system_prompt, prompt_version = lade_prompt()
    schema = ausgabeschema()

    fund = conn.execute(
        """SELECT f.id AS finding_id, f.company_id, f.titel, f.quelle_url, f.quelle_domain,
                  f.roh_text, f.seite_alter, f.gefunden_am, f.anlassart
           FROM findings f
           WHERE f.roh_text IS NOT NULL AND LENGTH(f.roh_text) BETWEEN 800 AND 4000
           ORDER BY f.id LIMIT 1"""
    ).fetchone()
    if fund is None:
        print("Kein geeigneter Fund in der Datenbank.", file=sys.stderr)
        return 1

    run_id = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe) VALUES (datetime('now'), 'cache-pruefung')"
    ).lastrowid
    conn.commit()
    adapter = ClaudeAdapter(conn, int(run_id), None)

    print(f"Auftragstext: {len(system_prompt):,} Zeichen (~{len(system_prompt) // 4:,} Token)")
    print(f"Fassung:      {prompt_version}\n")

    for nummer in (1, 2):
        antwort = adapter.call(ROLLE, _finding_prompt(fund), system=system_prompt, schema=schema)
        frisch, geschrieben, gelesen = _werte(antwort)
        print(f"Aufruf {nummer}:")
        print(f"  frisch bezahlte Token      : {frisch:>7,}")
        print(f"  in den Speicher geschrieben: {geschrieben:>7,}")
        print(f"  aus dem Speicher gelesen   : {gelesen:>7,}")
        if nummer == 1:
            print("  (erwartet: geschrieben > 0 — der Eintrag entsteht hier)\n")
        else:
            print()
            if gelesen > 0:
                gespart = gelesen * 0.9 * 3.0 / 1_000_000
                print(f"  ERGEBNIS: Der Zwischenspeicher greift. {gelesen:,} Token gelesen")
                print(f"            statt voll bezahlt — rund {gespart:.4f} USD je Aufruf gespart.")
                print(f"            Auf 388 Aufrufe hochgerechnet: {gespart * 388:.2f} USD.")
            else:
                print("  ERGEBNIS: KEIN Zwischenspeicher. Moegliche Ursachen:")
                print("            Auftragstext unter dem Mindestmass des Modells,")
                print("            oder die Anfrage weicht zwischen den Aufrufen ab.")

    kosten = conn.execute("SELECT kosten_usd FROM runs WHERE id = ?", (run_id,)).fetchone()[0]
    conn.execute(
        "UPDATE runs SET beendet_am = datetime('now'), status='completed' WHERE id = ?",
        (run_id,),
    )
    conn.commit()
    print(f"\nKosten dieser Pruefung: {kosten:.4f} USD")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
