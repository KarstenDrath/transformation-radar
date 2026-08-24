"""Measure what the keyword filter throws away — and what judging it all would cost.

Answers three questions with numbers instead of opinion:

1. How many articles do the free feeds actually deliver per run?
2. How many does the keyword pre-filter (config/kandidatenfilter.yaml) discard?
3. What would it cost to skip that filter and let the model judge everything?

Costs nothing to run: it fetches the same WordPress endpoints `collect` uses
and calls no model at all. Writes nothing to the database.

Usage:  uv run python scripts/messe_quellenausbeute.py [--tage N]
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from scanner.ausgabe import erzwinge_utf8_ausgabe
from scanner.claude import lade_yaml
from scanner.collect import _html_bereinigen, entscheide_kandidat

PROJEKT = Path(__file__).resolve().parent.parent

# Rough but honest: roughly four characters per token for German prose. Used
# only to size an order of magnitude, never quoted as an exact figure.
ZEICHEN_JE_TOKEN = 4


def main() -> int:
    erzwinge_utf8_ausgabe()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tage", type=int, default=None, help="Zeitfenster (Standard: aus lauf.yaml)"
    )
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument(
        "--dump-verworfen",
        type=Path,
        default=None,
        help="Alle verworfenen Artikel als JSONL schreiben, zum Nachlesen von Hand.",
    )
    args = parser.parse_args()

    lauf_cfg = lade_yaml("lauf.yaml")
    domains_cfg = lade_yaml("domains.yaml")
    filter_cfg = lade_yaml("kandidatenfilter.yaml")
    modelle_cfg = lade_yaml("modelle.yaml")
    tage = args.tage or int(lauf_cfg["max_alter_tage"])

    preis_ein = float(modelle_cfg["rollen"]["classify"]["preis_eingabe"])
    preis_aus = float(modelle_cfg["rollen"]["classify"]["preis_ausgabe"])
    max_aus = int(modelle_cfg["rollen"]["classify"]["max_tokens"])

    jetzt = datetime.now(UTC)
    seit = (jetzt - timedelta(days=tage)).replace(tzinfo=None)
    bis = jetzt.replace(tzinfo=None)

    # The registry keys the access mode as `modus`, matching
    # scanner/collect.py::_quellen_eintraege. Getting this wrong would report
    # zero sources while looking like a valid measurement.
    quellen = [
        eintrag
        for eintrag in domains_cfg.get("domains", [])
        if eintrag.get("aktiv", False) and eintrag.get("modus") == "wordpress"
    ]
    if not quellen:
        raise SystemExit(
            "Keine aktive Quelle mit modus: wordpress in config/domains.yaml gefunden."
        )

    print(f"Zeitfenster: letzte {tage} Tage ({seit.date()} bis {bis.date()})")
    print(f"Quellen mit Direktabruf: {len(quellen)}\n")

    gesamt = Counter()
    je_quelle: list[dict[str, Any]] = []
    behalten_zeichen: list[int] = []
    verworfen_zeichen: list[int] = []
    verworfen_beispiele: list[tuple[str, str, int]] = []

    dump = args.dump_verworfen.open("w", encoding="utf-8") if args.dump_verworfen else None
    with httpx.Client(headers={"User-Agent": "transformation-scanner/0.1 (+HDS)"}) as client:
        for eintrag in quellen:
            domain = eintrag.get("domain") or eintrag.get("id") or ""
            if not domain:
                continue
            url = f"https://www.{domain}/wp-json/wp/v2/posts"
            parameter = {
                "after": seit.strftime("%Y-%m-%dT%H:%M:%S"),
                "before": bis.strftime("%Y-%m-%dT%H:%M:%S"),
                "per_page": 100,
                "page": 1,
            }
            try:
                antwort = client.get(url, params=parameter, timeout=30.0)
            except httpx.HTTPError:
                print(f"  {domain:<32} nicht erreichbar")
                gesamt["quelle_fehler"] += 1
                continue
            if antwort.status_code != 200:
                print(f"  {domain:<32} HTTP {antwort.status_code}")
                gesamt["quelle_fehler"] += 1
                continue
            try:
                beitraege = antwort.json()
            except json.JSONDecodeError:
                print(f"  {domain:<32} keine gueltige Antwort")
                gesamt["quelle_fehler"] += 1
                continue
            if not isinstance(beitraege, list):
                print(f"  {domain:<32} unerwartetes Antwortschema")
                gesamt["quelle_fehler"] += 1
                continue

            behalten = verworfen = 0
            for beitrag in beitraege:
                titel = _html_bereinigen(beitrag.get("title", {}).get("rendered", ""))
                text = _html_bereinigen(beitrag.get("content", {}).get("rendered", ""))
                kurz = (
                    _html_bereinigen(beitrag.get("excerpt", {}).get("rendered", "")) or text[:1000]
                )
                if not text:
                    continue
                gesamt["artikel"] += 1
                if entscheide_kandidat(titel, kurz, filter_cfg).angenommen:
                    behalten += 1
                    gesamt["behalten"] += 1
                    behalten_zeichen.append(len(text))
                else:
                    verworfen += 1
                    gesamt["verworfen"] += 1
                    verworfen_zeichen.append(len(text))
                    if len(verworfen_beispiele) < 25:
                        verworfen_beispiele.append((domain, titel, len(text)))
                    if dump is not None:
                        dump.write(
                            json.dumps(
                                {
                                    "domain": domain,
                                    "titel": titel,
                                    "zeichen": len(text),
                                    "link": beitrag.get("link", ""),
                                    "datum": beitrag.get("date", ""),
                                    "anfang": text[:700],
                                },
                                ensure_ascii=False,
                            )
                            + "\n"
                        )

            je_quelle.append(
                {"domain": domain, "artikel": behalten + verworfen, "behalten": behalten}
            )
            print(f"  {domain:<32} {behalten + verworfen:>4} Artikel, {behalten:>3} behalten")

    if dump is not None:
        dump.close()
        print(f"\nVerworfene Artikel geschrieben: {args.dump_verworfen}")

    artikel = gesamt["artikel"]
    behalten = gesamt["behalten"]
    verworfen = gesamt["verworfen"]

    print("\n" + "=" * 74)
    print("ERGEBNIS")
    print("=" * 74)
    print(f"Artikel in den Feeds:            {artikel}")
    print(
        f"Davon behaelt die Stichwortliste:{behalten:>5}  ({behalten / artikel * 100:.1f} %)"
        if artikel
        else ""
    )
    print(
        f"Davon wirft sie weg:             {verworfen:>5}  ({verworfen / artikel * 100:.1f} %)"
        if artikel
        else ""
    )
    print(f"Quellen nicht erreichbar:        {gesamt['quelle_fehler']}")

    if verworfen_zeichen:
        alle = behalten_zeichen + verworfen_zeichen
        token_alle = sum(alle) / ZEICHEN_JE_TOKEN
        token_behalten = sum(behalten_zeichen) / ZEICHEN_JE_TOKEN
        kosten_alle = token_alle / 1e6 * preis_ein + artikel * max_aus / 1e6 * preis_aus
        kosten_behalten = token_behalten / 1e6 * preis_ein + behalten * max_aus / 1e6 * preis_aus
        print("\n--- Was wuerde es kosten, die Stichwortliste wegzulassen? ---")
        print("(Obergrenze: rechnet mit dem vollen Ausgabe-Limit je Artikel.")
        print(" Der echte Verbrauch liegt deutlich darunter.)")
        print(
            f"  heute, nur die behaltenen {behalten:>4} Artikel: bis zu {kosten_behalten:>6.2f} USD"
        )
        print(f"  alle                      {artikel:>4} Artikel: bis zu {kosten_alle:>6.2f} USD")
        aufpreis = kosten_alle - kosten_behalten
        print(f"  Aufpreis je Lauf:                          {aufpreis:>6.2f} USD")

    print("\n--- Stichprobe: was die Stichwortliste wegwirft ---")
    for domain, titel, zeichen in verworfen_beispiele:
        print(f"  [{domain[:22]:<22}] {titel[:64]}  ({zeichen} Z.)")

    if args.out:
        args.out.write_text(
            json.dumps(
                {
                    "tage": tage,
                    "artikel": artikel,
                    "behalten": behalten,
                    "verworfen": verworfen,
                    "je_quelle": je_quelle,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"\nGeschrieben: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
