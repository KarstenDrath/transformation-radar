"""Measure the machine against the reader's decisions in a returned workbook.

The reader's column "Ihre Entscheidung" is the only human judgement this
project has at scale: every row of a report, decided by the people who will
make the call. This script turns one such workbook into a measurement:

1. It joins every decided row (Fund-Nr.) with the latest machine verdict in
   the database and with the size rule from ADR-0034.
2. It writes the two input files of `eval/run_eval.py` -- labels and
   predictions -- so precision, recall and the development/holdout split come
   from the existing, tested measurement code rather than from a second copy.
3. It prints where human and machine disagree, grouped by the reason the
   reader wrote into "Ihre Notiz".

No model call, no network, read-only on the database. The output goes to
`data/eval/` because it contains company names (CLAUDE.md, rule 7).

    uv run python scripts/mappe_als_messlatte.py berichte/Radar_2026-11-16.xlsx
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

PROJEKT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJEKT))

from scanner import groesse  # noqa: E402
from scanner.claude import lade_yaml  # noqa: E402
from scanner.report import PHASEN  # noqa: E402

DB = PROJEKT / "data" / "scanner.db"

# Reader's free-text reasons, mapped to a small set of patterns. The first
# matching keyword wins, so the more specific patterns come first.
GRUENDE: tuple[tuple[str, str], ...] = (
    ("zu klein", "zu klein"),
    ("insolvenz", "Insolvenz"),
    ("umfirmierung", "Umfirmierung"),
    ("asset deal", "Asset Deal"),
    ("finanzierungsrunde", "Finanzthema"),
    ("finanztransaktion", "Finanzthema"),
    ("finanzstruktur", "Finanzthema"),
    ("kapitalmass", "Finanzthema"),
    ("carve", "Carve-out"),
    ("kontinuit", "Kontinuität"),
    ("ruhe", "Kontinuität"),
    ("jobwechsel", "nur Personalwechsel"),
    ("tarif", "Tarifrunde"),
    ("bürgermeister", "öffentliche Hand"),
    ("branche", "Branche / Themenferne"),
    ("weit weg", "Branche / Themenferne"),
    ("transformation", "kein Transformationsbezug"),
    ("unbekannt", "Firma unbekannt"),
    ("s.o.", "Dublette"),
)


@dataclass(frozen=True)
class Fall:
    fund: int
    firma: str
    entscheidung: str
    notiz: str
    behalten: bool
    prioritaet: float | None
    rang: int
    ergebnis: str
    kategorie: str
    konfidenz: float | None
    anlassart: str
    zu_klein: str | None

    @property
    def maschine_lead(self) -> bool:
        """Would the machine list this row under ADR-0034, ignoring the reader?"""
        return self.kategorie in PHASEN and not self.zu_klein

    @property
    def grund(self) -> str:
        text = self.notiz.lower()
        for stichwort, muster in GRUENDE:
            if stichwort in text:
                return muster
        return "ohne Notiz" if not text.strip() else "sonstiges"


def _mappe_lesen(pfad: Path) -> list[dict[str, Any]]:
    """Rows of every work sheet. Since ADR-0039 a released case stands on "In
    Arbeit" or "Archiv" instead of carrying "Behalten = ja" on "Kandidaten";
    older workbooks have only the one sheet and the column."""
    mappe = load_workbook(pfad, read_only=True, data_only=True)
    ergebnis: list[dict[str, Any]] = []
    for name in ("Kandidaten", "In Arbeit", "Archiv"):
        if name not in mappe.sheetnames:
            continue
        zeilen = list(mappe[name].iter_rows(values_only=True))
        kopf_index = next(i for i, z in enumerate(zeilen[:6]) if z and z[0] == "Rang")
        kopf = [str(k or "") for k in zeilen[kopf_index]]
        for z in zeilen[kopf_index + 1 :]:
            if z and z[0] is not None and z[kopf.index("Fund-Nr.")] is not None:
                zeile = dict(zip(kopf, z, strict=False))
                if name != "Kandidaten":
                    zeile["Behalten"] = "ja"
                ergebnis.append(zeile)
    return ergebnis


def _faelle(conn: sqlite3.Connection, zeilen: list[dict[str, Any]]) -> list[Fall]:
    mindestgroesse = dict(
        (lade_yaml("lauf.yaml").get("bericht", {}) or {}).get("mindestgroesse") or {}
    )
    faelle: list[Fall] = []
    for z in zeilen:
        fund = int(str(z["Fund-Nr."]).split()[0])
        a = conn.execute(
            """SELECT ergebnis, kategorie, konfidenz, anlassart FROM assessments
               WHERE finding_id = ? AND stufe IN ('classify', 'escalate')
               ORDER BY id DESC LIMIT 1""",
            (fund,),
        ).fetchone()
        firma = conn.execute("SELECT company_id FROM findings WHERE id = ?", (fund,)).fetchone()
        company_id = firma["company_id"] if firma else None
        prioritaet = z.get("Priorität")
        faelle.append(
            Fall(
                fund=fund,
                firma=str(z.get("Unternehmen") or ""),
                entscheidung=str(z.get("Ihre Entscheidung") or "").strip(),
                notiz=str(z.get("Ihre Notiz") or "").strip(),
                behalten=str(z.get("Behalten") or "").strip() == "ja",
                prioritaet=float(prioritaet) if isinstance(prioritaet, int | float) else None,
                rang=int(z["Rang"]),
                ergebnis=str(a["ergebnis"]) if a else "",
                kategorie=str(a["kategorie"] or "") if a else "",
                konfidenz=float(a["konfidenz"]) if a and a["konfidenz"] is not None else None,
                anlassart=str(a["anlassart"] or "") if a else "",
                zu_klein=groesse.unter_mindestgroesse(conn, company_id, mindestgroesse),
            )
        )
    return faelle


def _quote(faelle: list[Fall]) -> str:
    frei = sum(1 for f in faelle if f.entscheidung == "freigegeben")
    return (
        f"{frei:>3} von {len(faelle):>3} freigegeben ({frei / len(faelle):.0%})" if faelle else "-"
    )


def _tabelle(titel: str, faelle: list[Fall], schluessel: Any) -> None:
    print(f"\n{titel}")
    gruppen: dict[str, list[Fall]] = defaultdict(list)
    for f in faelle:
        gruppen[str(schluessel(f))].append(f)
    for name, gruppe in sorted(gruppen.items(), key=lambda kv: -len(kv[1])):
        print(f"  {name:<34} {_quote(gruppe)}")


def _rangguete(faelle: list[Fall]) -> float | None:
    """Probability that a released row ranks above a rejected one (0.5 = chance)."""
    frei = [f.rang for f in faelle if f.entscheidung == "freigegeben"]
    ab = [f.rang for f in faelle if f.entscheidung == "abgelehnt"]
    if not frei or not ab:
        return None
    besser = sum((r_f < r_a) + 0.5 * (r_f == r_a) for r_f in frei for r_a in ab)
    return besser / (len(frei) * len(ab))


def _eval_dateien(faelle: list[Fall], ziel: Path) -> tuple[Path, Path]:
    ziel.mkdir(parents=True, exist_ok=True)
    labels = ziel / "faelle.csv"
    vorhersagen = ziel / "vorhersagen.jsonl"
    with labels.open("w", newline="", encoding="utf-8") as datei:
        schreiber = csv.writer(datei)
        schreiber.writerow(["case_id", "expected_label", "accepted"])
        for f in faelle:
            frei = f.entscheidung == "freigegeben"
            schreiber.writerow(
                [f"fund-{f.fund}", "LEAD" if frei else "KEIN_LEAD", "true" if frei else "false"]
            )
    with vorhersagen.open("w", encoding="utf-8") as datei:
        for f in faelle:
            datei.write(
                json.dumps(
                    {
                        "case_id": f"fund-{f.fund}",
                        "predicted_label": "LEAD" if f.maschine_lead else "KEIN_LEAD",
                        "score": f.prioritaet if f.prioritaet is not None else 0.0,
                    }
                )
                + "\n"
            )
    return labels, vorhersagen


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("mappe", type=Path, help="zurückgegebene Arbeitsmappe")
    parser.add_argument("--datenbank", type=Path, default=DB)
    args = parser.parse_args(argv)

    conn = sqlite3.connect(f"file:{args.datenbank}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    alle = _faelle(conn, _mappe_lesen(args.mappe))
    entschieden = [f for f in alle if f.entscheidung in ("freigegeben", "abgelehnt")]
    # Rows carried over because they were released before are not a fresh
    # judgement of this run's output; they would flatter every number.
    neu = [f for f in entschieden if not f.behalten]

    print(f"Mappe: {args.mappe.name}")
    print(
        f"Zeilen {len(alle)}, entschieden {len(entschieden)}, davon aus früheren Läufen "
        f"behalten {len(entschieden) - len(neu)}, offen {len(alle) - len(entschieden)}"
    )
    print(f"Gemessen wird an den {len(neu)} neu entschiedenen Zeilen: {_quote(neu)}")

    _tabelle("Nach Phase (Bewertung)", neu, lambda f: f.kategorie or "-")
    _tabelle("Nach Urteil der Bewertung", neu, lambda f: f.ergebnis or "-")
    _tabelle("Nach Anlassart", neu, lambda f: f.anlassart or "-")
    _tabelle(
        "Nach Zuversicht der Bewertung",
        neu,
        lambda f: "-" if f.konfidenz is None else f"{int(f.konfidenz * 10) / 10:.1f}",
    )
    _tabelle(
        "Nach Filter aus ADR-0034",
        neu,
        lambda f: (
            "bliebe in der Liste"
            if f.maschine_lead
            else ("zu klein" if f.zu_klein else "keine Phase")
        ),
    )

    print("\nAblehnungsgründe des Lesers, und ob die Maschine sie schon abfängt")
    zaehler: Counter[tuple[str, bool]] = Counter(
        (f.grund, not f.maschine_lead) for f in neu if f.entscheidung == "abgelehnt"
    )
    for grund in sorted(
        {g for g, _ in zaehler}, key=lambda g: -sum(n for (gg, _), n in zaehler.items() if gg == g)
    ):
        gefangen = zaehler[(grund, True)]
        offen = zaehler[(grund, False)]
        print(
            f"  {grund:<28} {gefangen + offen:>3}   schon gefiltert {gefangen:>3}   "
            f"noch in der Liste {offen:>3}"
        )

    print("\nFreigegeben, aber vom Filter aussortiert (verlorene Leads):")
    for f in neu:
        if f.entscheidung == "freigegeben" and not f.maschine_lead:
            print(f"  Fund {f.fund}: {f.firma} -- {f.zu_klein or 'keine Phase'}")

    guete = _rangguete(neu)
    print(
        f"\nRangfolge: Wahrscheinlichkeit, dass eine freigegebene Zeile vor einer "
        f"abgelehnten steht: {guete:.2f}"
        if guete is not None
        else "\nRangfolge: -"
    )
    nach_filter = [f for f in neu if f.maschine_lead]
    guete_f = _rangguete(nach_filter)
    if guete_f is not None:
        print(f"  dasselbe nur unter den Zeilen, die der Filter übrig lässt: {guete_f:.2f}")
    print("  (0,50 = Zufall, 1,00 = alle Freigaben stehen oben)")

    ziel = PROJEKT / "data" / "eval" / args.mappe.stem
    labels, vorhersagen = _eval_dateien(neu, ziel)
    ergebnis = ziel / "ergebnis.json"
    subprocess.run(
        [
            sys.executable,
            str(PROJEKT / "eval" / "run_eval.py"),
            "--cases",
            str(labels),
            "--predictions",
            str(vorhersagen),
            "--output",
            str(ergebnis),
            "--positive-label",
            "LEAD",
            "--k",
            "10",
        ],
        check=True,
    )
    print(f"\nKennzahlen nach eval/run_eval.py: {ergebnis.relative_to(PROJEKT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
