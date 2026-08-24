"""Compare the independent second reading against the production verdict.

Reads the JSONL written by ``scripts/gegenpruefung.py`` and answers the only
question that matters: where do two independent readings of the same article
disagree, and which one looks right?

Deliberately NOT a single accuracy number. With 35 cases and no human ground
truth, one percentage would be false precision -- and agreement between two
readings from the same model family is weak evidence anyway. The disagreements
are the output: each one is a case worth a human minute.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

PROJEKT = Path(__file__).resolve().parent.parent

# Production labels and reviewer labels use different vocabularies on purpose
# (the reviewer was never shown the production one). This maps both onto the
# single question "would a consultant call this company".
PRODUKTION_LOHNT = {"zielsignal"}
PRODUKTION_LOHNT_NICHT = {"kein_zielsignal", "ausgeschlossen"}
PRODUKTION_OFFEN = {"unsicher", "zurueckgestellt", "weiter"}


def _produktion_kurz(wert: str | None) -> str:
    if wert in PRODUKTION_LOHNT:
        return "lohnt"
    if wert in PRODUKTION_LOHNT_NICHT:
        return "lohnt_nicht"
    return "offen"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--roh", type=Path, default=PROJEKT / "berichte" / "gegenpruefung-roh.jsonl"
    )
    args = parser.parse_args()

    zeilen: list[dict[str, Any]] = []
    with args.roh.open(encoding="utf-8") as datei:
        for text in datei:
            if text.strip():
                zeilen.append(json.loads(text))

    einig_ja: list[dict[str, Any]] = []
    einig_nein: list[dict[str, Any]] = []
    uneinig: list[dict[str, Any]] = []
    sonstige: list[dict[str, Any]] = []

    for z in zeilen:
        prod = _produktion_kurz(z["produktionsurteil"])
        pruef = z["pruefer"]["urteil"]
        z["_prod_kurz"] = prod
        if prod == "lohnt" and pruef == "lohnt":
            einig_ja.append(z)
        elif prod == "lohnt_nicht" and pruef == "lohnt_nicht":
            einig_nein.append(z)
        elif prod in {"lohnt", "lohnt_nicht"} and pruef in {"lohnt", "lohnt_nicht"}:
            uneinig.append(z)
        else:
            sonstige.append(z)

    gesamt = len(zeilen)
    vergleichbar = len(einig_ja) + len(einig_nein) + len(uneinig)

    print("=" * 78)
    print("GEGENPRUEFUNG — zwei unabhaengige Leseweisen derselben Artikel")
    print("=" * 78)
    print(f"\nArtikel insgesamt: {gesamt}")
    print(f"Davon eindeutig vergleichbar: {vergleichbar}")
    print(f"  beide sagen LOHNT:        {len(einig_ja)}")
    print(f"  beide sagen LOHNT NICHT:  {len(einig_nein)}")
    print(f"  UNEINIG:                  {len(uneinig)}")
    print(f"  nicht vergleichbar:       {len(sonstige)} (unklar/zurueckgestellt/Fehler)")

    if vergleichbar:
        quote = (len(einig_ja) + len(einig_nein)) / vergleichbar * 100
        print(f"\nUebereinstimmung: {quote:.0f} % der vergleichbaren Faelle")
        print("ACHTUNG: Das ist KEIN Guetemass. Beide Leseweisen stammen aus derselben")
        print("Modellfamilie und koennen denselben blinden Fleck haben. Aussagekraeftig")
        print("sind die Abweichungen unten, nicht die Prozentzahl.")

    print("\n" + "=" * 78)
    print("DIE ABWEICHUNGEN — hier lohnt sich ein menschlicher Blick")
    print("=" * 78)
    if not uneinig:
        print("\nKeine. Beide Leseweisen kommen bei jedem vergleichbaren Fall zum selben")
        print("Schluss. Das ist ein Hinweis auf Konsistenz, kein Beweis fuer Richtigkeit.")
    for z in uneinig:
        p = z["pruefer"]
        print(f"\n--- Fund {z['finding_id']}: {z['titel'][:66]}")
        print(f"    Quelle:      {z['quelle_domain']}")
        print(
            f"    Programm:    {z['_prod_kurz']}  ({z['produktionsurteil']}, "
            f"Kategorie {z['produktion_kategorie']}, Sicherheit {z['produktion_konfidenz']})"
        )
        print(f"    Zweitleser:  {p['urteil']}  (Firma laut Zweitleser: {p['firma']})")
        print(f"    Begruendung Zweitleser: {p['begruendung'][:340]}")
        if p["staerkster_beleg"] and p["staerkster_beleg"] != "keine":
            print(f"    Belegstelle: {p['staerkster_beleg'][:240]}")

    print("\n" + "=" * 78)
    print("WAS DER ZWEITLESER ALS LOHNEND ANSAH")
    print("=" * 78)
    for z in einig_ja + [u for u in uneinig if u["pruefer"]["urteil"] == "lohnt"]:
        p = z["pruefer"]
        print(f"\n--- Fund {z['finding_id']}: {z['titel'][:66]}")
        print(f"    Firma:  {p['firma']}")
        print(f"    Warum:  {p['begruendung'][:300]}")

    print("\n" + "=" * 78)
    print("HAEUFIGSTE BEGRUENDUNG FUERS ABLEHNEN — woran es typischerweise scheitert")
    print("=" * 78)
    fehlt = Counter()
    for z in einig_nein:
        text = (z["pruefer"]["was_fehlt"] or "").strip()
        if text:
            fehlt[text[:150]] += 1
    for text, anzahl in fehlt.most_common(8):
        print(f"  {anzahl}x  {text}")

    print("\n" + "=" * 78)
    print("NICHT VERGLEICHBAR")
    print("=" * 78)
    for z in sonstige:
        print(
            f"  Fund {z['finding_id']:>3}: Programm={z['produktionsurteil']:<16} "
            f"Zweitleser={z['pruefer']['urteil']:<12} {z['titel'][:44]}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
