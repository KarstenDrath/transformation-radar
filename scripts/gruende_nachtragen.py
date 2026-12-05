"""One-off: assign a reason (ADR-0036) to rejections that only carry a free-text note.

Before the "Grund" column existed, the reason for a rejection was written into
"Ihre Notiz". This script reads the current note of every rejected finding that
has no reason yet and maps it to a key from config/ablehnungsgruende.yaml.

The mapping is a fixed list of phrases taken from the notes as they stood on
05.12.2026. It is deliberately here and not in config: it records one
interpretation done once, not a setting the running system depends on. A note
that matches no phrase becomes "sonstiges" and is listed separately, so the
guess is visible rather than silent.

Without --schreiben the script only prints what it would do. With it, rows are
appended to `review_gruende` (never overwritten) with a recognisable
`erfasst_von`, so every reason assigned here can be told apart from one the
reader picked, and can be cleared again by a later entry in the workbook.

No model call, no network.

    uv run python scripts/gruende_nachtragen.py
    uv run python scripts/gruende_nachtragen.py --schreiben
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from collections import Counter
from pathlib import Path

PROJEKT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJEKT))

from scanner import gruende  # noqa: E402
from scanner.db import DB_PATH, connect, init_schema  # noqa: E402

ERFASST_VON = "nachgetragen aus Notiz (scripts/gruende_nachtragen.py)"

# First match wins, so the order matters where a note names two things:
# "Joint Venture US" is a finance event first and a foreign owner second.
REGELN: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("zu_klein", ("zu klein",)),
    ("formalie", ("umfirmierung", "registereintrag")),
    ("insolvenz", ("insolvenz", "nsolvenz")),
    (
        "personalwechsel",
        ("aufsichtsrat", "personeller wechsel", "abgang eines", "jobwechsel", "cfo wechsel"),
    ),
    ("vorbei", ("zu alt", "abgeschlossen", "vollzogen")),
    (
        "finanzvorgang",
        ("verkauf", "joint venture", "finanz", "kapitalma", "asset deal", "carve"),
    ),
    # A municipality is not a company (ADR-0035) and therefore outside the target group.
    ("zielgruppe", ("us gesteuert", "bank", "branche", "oberbürgermeister")),
    (
        "kein_anlass",
        (
            "kein konkreter anlass",
            "kein anlass",
            "kein bezug",
            "produk",
            "sammelmeldung",
            "lehrwerkstatt",
            "zusammenlegung",
            "kostenbedingt",
            # Added for the notes of 16.11.2026.
            "kein transformationsbezug",
            "transformation nicht erkennbar",
            "nicht nach transformation",
            "tarifrunde",
        ),
    ),
)
RUECKFALL = "sonstiges"

_OFFENE_ABLEHNUNGEN_SQL = """
SELECT f.id AS finding_id,
       (SELECT rn.notiz FROM report_notizen rn
        WHERE rn.finding_id = f.id ORDER BY rn.id DESC LIMIT 1) AS notiz,
       (SELECT rd.entscheidung FROM review_decisions rd
        JOIN assessments a ON a.id = rd.assessment_id
        WHERE a.finding_id = f.id
        ORDER BY rd.entschieden_am DESC, rd.id DESC LIMIT 1) AS entscheidung
FROM findings f
"""


def zuordnen(notiz: str) -> str | None:
    """Key for a note, or None if no phrase matches."""
    text = notiz.casefold()
    for schluessel, phrasen in REGELN:
        if any(p in text for p in phrasen):
            return schluessel
    return None


def offene_ablehnungen(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    """(finding_id, note) for rejections with a note and without a reason."""
    ergebnis = []
    for zeile in conn.execute(_OFFENE_ABLEHNUNGEN_SQL):
        notiz = str(zeile["notiz"] or "").strip()
        if zeile["entscheidung"] != "abgelehnt" or not notiz:
            continue
        if gruende.aktueller_grund(conn, int(zeile["finding_id"])):
            continue
        ergebnis.append((int(zeile["finding_id"]), notiz))
    return ergebnis


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--schreiben", action="store_true", help="Gründe wirklich eintragen.")
    parser.add_argument("--db", type=Path, default=DB_PATH, help="Pfad zur Datenbank.")
    args = parser.parse_args()

    conn = connect(args.db)
    init_schema(conn)
    liste = gruende.lade_gruende()
    for schluessel, _ in REGELN:
        if gruende.als_text(schluessel, liste) == schluessel:
            raise SystemExit(f"Schlüssel '{schluessel}' fehlt in {gruende.KONFIG_DATEI}.")

    faelle = offene_ablehnungen(conn)
    zaehler: Counter[str] = Counter()
    nicht_erkannt: list[tuple[int, str]] = []
    for finding_id, notiz in faelle:
        schluessel = zuordnen(notiz)
        if schluessel is None:
            nicht_erkannt.append((finding_id, notiz))
            schluessel = RUECKFALL
        zaehler[schluessel] += 1
        print(f"  Fund {finding_id:>6}  {gruende.als_text(schluessel, liste):<28} ← {notiz[:70]}")
        if args.schreiben:
            gruende.grund_speichern(conn, finding_id, schluessel, ERFASST_VON)

    print(f"\n{len(faelle)} Ablehnung(en) mit Notiz und ohne Grund.")
    for schluessel, anzahl in zaehler.most_common():
        print(f"  {anzahl:>3}  {gruende.als_text(schluessel, liste)}")
    if nicht_erkannt:
        print(f"\nNicht erkannt, als „{gruende.als_text(RUECKFALL, liste)}“ geführt:")
        for finding_id, notiz in nicht_erkannt:
            print(f"  Fund {finding_id}: {notiz}")
    print("\nEingetragen." if args.schreiben else "\nProbelauf — nichts geschrieben (--schreiben).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
