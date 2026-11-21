"""Judge the reader-decided findings again with a draft of the classify prompt.

Rule 5 of the project: no prompt change without a measurement on real
findings. This is that measurement. It takes the rows the reader decided in a
returned workbook (see scripts/mappe_als_messlatte.py), judges them once more
with the prompt in `--prompts-dir`, and compares old and new against the
reader's decision:

- every released row must keep a phase (no lead lost), and
- as many rejected rows as possible should lose it (fewer false alarms).

The calls go through the one door in scanner/claude.py, with its cost cap,
against a COPY of the database: the production file is opened read-only and
never written. Nothing here changes what a run does.

    uv run python scripts/bewertung_nachmessen.py berichte/Radar_2026-11-16.xlsx \
        --prompts-dir <ordner mit classify_v1.md> --ausgabe <ordner> --trocken
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROJEKT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJEKT))
sys.path.insert(0, str(PROJEKT / "scripts"))

from mappe_als_messlatte import Fall, _faelle, _mappe_lesen  # noqa: E402

from scanner import classify  # noqa: E402
from scanner.claude import ClaudeAdapter, lade_yaml  # noqa: E402
from scanner.report import PHASEN  # noqa: E402

DB = PROJEKT / "data" / "scanner.db"
# Measured cost of one classify call (UEBERGABE.md section 2, rechecked
# against run 156 on 21.11.2026). Only used for the dry-run estimate.
KOSTEN_JE_BEWERTUNG_USD = 0.07

_FUND_SQL = """SELECT id AS finding_id, company_id, titel, quelle_url, quelle_domain,
                      roh_text, seite_alter, gefunden_am, anlassart
               FROM findings WHERE id = ?"""


def _messfaelle(faelle: list[Fall]) -> list[Fall]:
    """Released rows from earlier runs plus the new rows the filters keep."""
    return [
        f
        for f in faelle
        if f.entscheidung in ("freigegeben", "abgelehnt") and (f.behalten or f.maschine_lead)
    ]


def _lead(kategorie: str, fall: Fall) -> bool:
    return kategorie in PHASEN and not fall.zu_klein


def _auswerten(ergebnisse: list[dict[str, Any]], kosten: float | None) -> None:
    """Compare old and new phase per case.

    Only the prompt's effect is counted: a row "drops" when it had a phase
    before and has none now. The size rule is identical in both versions and
    therefore left out -- otherwise a released row that is too small would
    show up as a lead the new prompt lost.
    """

    def hat_phase(wert: object) -> bool:
        return str(wert or "") in PHASEN

    frei = [e for e in ergebnisse if e["entscheidung"] == "freigegeben"]
    ab = [e for e in ergebnisse if e["entscheidung"] == "abgelehnt"]
    fehler = [e for e in ergebnisse if "fehler" in e]
    verloren = [
        e for e in frei if hat_phase(e["kategorie_alt"]) and not hat_phase(e.get("kategorie_neu"))
    ]
    gefangen = [
        e
        for e in ab
        if hat_phase(e["kategorie_alt"])
        and not hat_phase(e.get("kategorie_neu"))
        and "fehler" not in e
    ]
    zurueck = [
        e
        for e in ergebnisse
        if not hat_phase(e["kategorie_alt"]) and hat_phase(e.get("kategorie_neu"))
    ]

    if kosten is not None:
        print()
        print(f"Kosten der Messung: {kosten:.2f} USD")
    print(
        f"Freigegebene, die durch den neuen Text ihre Phase verlieren: "
        f"{len(verloren)} von {len(frei)}"
    )
    for e in verloren:
        print(f"  {e['firma']}: {str(e.get('begruendung_neu', ''))[:160]}")
    print(f"Abgelehnte, die durch den neuen Text herausfallen: {len(gefangen)} von {len(ab)}")
    for e in gefangen:
        print(f"  {e['firma']} (Notiz: {e['notiz'][:40]})")
    if zurueck:
        print(f"Zeilen, die neu eine Phase bekommen: {len(zurueck)}")
        for e in zurueck:
            print(f"  {e['firma']} ({e['entscheidung']})")
    if fehler:
        print(f"Ohne Ergebnis: {len(fehler)}")
        for e in fehler:
            print(f"  {e['firma']}: {e['fehler']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("mappe", type=Path)
    parser.add_argument("--prompts-dir", type=Path, required=True)
    parser.add_argument("--ausgabe", type=Path, required=True)
    parser.add_argument("--trocken", action="store_true", help="nur zählen, nichts aufrufen")
    parser.add_argument(
        "--nur-auswerten", action="store_true", help="gespeicherte Ergebnisse auswerten, kostenlos"
    )
    args = parser.parse_args(argv)
    if args.nur_auswerten:
        zeilen = (args.ausgabe / "ergebnisse.jsonl").read_text(encoding="utf-8").splitlines()
        _auswerten([json.loads(z) for z in zeilen if z.strip()], None)
        return 0

    quelle = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    quelle.row_factory = sqlite3.Row
    faelle = _messfaelle(_faelle(quelle, _mappe_lesen(args.mappe)))
    frei = sum(1 for f in faelle if f.entscheidung == "freigegeben")
    system_prompt, version = classify.lade_prompt(args.prompts_dir)
    print(f"Messfälle: {len(faelle)} ({frei} freigegeben, {len(faelle) - frei} abgelehnt)")
    print(f"Anweisungstext: {version}")
    print(f"Geschätzte Kosten: rund {len(faelle) * KOSTEN_JE_BEWERTUNG_USD:.2f} USD")
    if args.trocken:
        return 0

    args.ausgabe.mkdir(parents=True, exist_ok=True)
    kopie = args.ausgabe / "messung.db"
    quelle.close()
    shutil.copyfile(DB, kopie)
    conn = sqlite3.connect(kopie)
    conn.row_factory = sqlite3.Row
    run_id = int(
        conn.execute(
            "INSERT INTO runs (gestartet_am, stufe) VALUES (?, 'messung-bewertung')",
            (datetime.now(UTC).isoformat(timespec="seconds"),),
        ).lastrowid
        or 0
    )
    conn.commit()
    adapter = ClaudeAdapter(conn, run_id)
    schema = classify.ausgabeschema()
    wiederholung = lade_yaml("modelle.yaml")["rollen"][classify.ROLLE].get(
        "max_tokens_wiederholung"
    )

    ergebnisse: list[dict[str, Any]] = []
    for nummer, fall in enumerate(faelle, start=1):
        fund = conn.execute(_FUND_SQL, (fall.fund,)).fetchone()
        eintrag: dict[str, Any] = {
            "fund": fall.fund,
            "firma": fall.firma,
            "entscheidung": fall.entscheidung,
            "notiz": fall.notiz,
            "kategorie_alt": fall.kategorie,
        }
        try:
            daten = classify._bewertung_abrufen(  # pyright: ignore[reportPrivateUsage]
                adapter,
                classify.ROLLE,
                classify._finding_prompt(fund),  # pyright: ignore[reportPrivateUsage]
                system=system_prompt,
                schema=schema,
                max_tokens_wiederholung=wiederholung,
            )
            eintrag |= {
                "kategorie_neu": daten["kategorie"],
                "ergebnis_neu": daten["ergebnis"],
                "anlassart_neu": daten["anlassart"],
                "begruendung_neu": daten["begruendung"],
            }
        except Exception as fehler:  # noqa: BLE001 -- one bad case must not end the measurement
            eintrag["fehler"] = f"{type(fehler).__name__}: {fehler}"[:300]
        ergebnisse.append(eintrag)
        print(
            f"[{nummer:>2}/{len(faelle)}] {fall.firma[:32]:<32} {fall.entscheidung:<11} "
            f"alt {fall.kategorie or '-':<9} neu {eintrag.get('kategorie_neu', 'FEHLER')}"
        )

    (args.ausgabe / "ergebnisse.jsonl").write_text(
        "\n".join(json.dumps(e, ensure_ascii=False) for e in ergebnisse) + "\n",
        encoding="utf-8",
    )
    kosten = conn.execute("SELECT kosten_usd FROM runs WHERE id = ?", (run_id,)).fetchone()[0]

    _auswerten(ergebnisse, kosten)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
