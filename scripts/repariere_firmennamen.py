"""One-off repair: recompute every finding's company with the fixed extractor.

Why this exists
---------------
The first live run (2026-08-08) stored company identities as sentence
fragments — "Schweizer Bergsportmarke Mammut. Die Mammut Sports Group AG".
``erkenne_firmenname`` was repaired in commit daebc5f, but a repair to the
extractor does not retroactively fix rows already written: ``findings`` is
append-only, so re-running ``collect`` would just hit the URL-hash duplicate
guard and change nothing.

``companies`` is an identity table, not an audit trail — correcting it is
legitimate, unlike editing ``findings``. Every company-level hard rule
(``rules.py`` compares names exactly against its lists) stays blind until
this has run.

Safe to run repeatedly: it derives everything from ``findings``, which is
never modified here.

Usage:  uv run python scripts/repariere_firmennamen.py [--apply]
Without --apply it only reports what it would change.
"""

from __future__ import annotations

import sys

from scanner.collect import firma_id
from scanner.db import connect


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    anwenden = "--apply" in args

    conn = connect()

    # Refuse to run once downstream tables depend on the old identities:
    # remapping company_id underneath existing events would silently corrupt
    # them. They are empty today; this guard protects future re-runs.
    for tabelle in ("company_facts", "events", "company_status"):
        anzahl = conn.execute(f"SELECT count(*) FROM {tabelle}").fetchone()[0]
        if anzahl:
            print(
                f"Abbruch: {tabelle} enthaelt {anzahl} Zeilen, die auf die alten "
                "Firmen-IDs verweisen. Diese Reparatur ist nur auf einem Bestand "
                "ohne abgeleitete Daten sicher.",
                file=sys.stderr,
            )
            return 1

    funde = conn.execute(
        "SELECT id, titel, roh_text, gefunden_am, company_id FROM findings ORDER BY id"
    ).fetchall()

    alt_namen = {int(r["id"]): r["name"] for r in conn.execute("SELECT id, name FROM companies")}

    if anwenden:
        conn.execute("UPDATE findings SET company_id = NULL")
        conn.execute("DELETE FROM companies")
        conn.commit()

    aenderungen: list[tuple[int, str | None, str | None]] = []
    for fund in funde:
        alt = alt_namen.get(fund["company_id"]) if fund["company_id"] else None
        if anwenden:
            neue_id = firma_id(conn, fund["titel"], fund["roh_text"], fund["gefunden_am"])
            if neue_id is not None:
                conn.execute(
                    "UPDATE findings SET company_id = ? WHERE id = ?", (neue_id, fund["id"])
                )
            neu = (
                conn.execute("SELECT name FROM companies WHERE id = ?", (neue_id,)).fetchone()[0]
                if neue_id
                else None
            )
        else:
            from scanner.collect import erkenne_firmenname

            neu = erkenne_firmenname(fund["titel"]) or erkenne_firmenname(fund["roh_text"][:2000])
        if alt != neu:
            aenderungen.append((int(fund["id"]), alt, neu))

    if anwenden:
        conn.commit()

    for fund_id, alt, neu in aenderungen:
        print(f"Fund {fund_id:3}: {alt!r}\n         -> {neu!r}")

    firmen = conn.execute("SELECT count(*) FROM companies").fetchone()[0]
    modus = "geaendert" if anwenden else "wuerden sich aendern"
    print(f"\n{len(aenderungen)} Zuordnungen {modus}; {firmen} Firmen in der Tabelle.")
    if not anwenden:
        print("Trockenlauf. Mit --apply ausfuehren, um zu schreiben.")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
