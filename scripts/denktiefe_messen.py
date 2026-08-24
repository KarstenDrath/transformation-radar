"""Misst, ob die Bewertung mit geringerer Denk-Tiefe dieselben Urteile faellt.

Warum das die wichtigste Messung des Projekts ist: Rund drei Viertel der Kosten
eines Laufs entstehen durch das Nachdenken des Modells, weil Denk-Token wie
Ausgabe abgerechnet werden — bei Sonnet 15 statt 3 USD je Million. Die Stufe
laeuft auf `effort: high`. Ob `medium` dieselbe Qualitaet liefert, ist eine
Frage, die man messen und nicht schaetzen kann (ADR-0005 haelt genau das fest).

Verglichen wird an Funden, die BEREITS bewertet sind: Fuer jeden wird dieselbe
Frage noch einmal mit geringerer Denk-Tiefe gestellt und beide Urteile werden
nebeneinander gestellt. Weichen sie nicht ab, ist die hoehere Tiefe an dieser
Stelle bezahlte Gruendlichkeit ohne Wirkung.

    uv run python scripts/denktiefe_messen.py [anzahl]

Kosten: rund 0,10 USD je Fund, voreingestellt acht Funde. Schreibt NICHTS in
die Datenbank ausser der Kostenbuchung — die gespeicherten Urteile bleiben
unangetastet.
"""

from __future__ import annotations

import sys
from typing import Any

from scanner.classify import (
    ROLLE,
    _finding_prompt,
    _zielgruppen_ausschluss,
    ausgabeschema,
    belegzitat_im_text,
    lade_prompt,
)
from scanner.claude import ClaudeAdapter, json_aus_antwort, lade_yaml
from scanner.db import connect

# Ueber die Kommandozeile setzbar: `high` misst gegen sich selbst und zeigt
# damit die blosse Streuung des Modells — ohne diese Kontrollzahl ist nicht zu
# unterscheiden, ob eine Abweichung an der Denk-Tiefe liegt oder daran, dass
# dieselbe Frage zweimal gestellt nie exakt dieselbe Antwort gibt.
VERGLEICHSTIEFE = sys.argv[2] if len(sys.argv) > 2 else "medium"


def main() -> int:
    anzahl = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    conn = connect()
    system_prompt, prompt_version = lade_prompt()
    schema = ausgabeschema()
    modelle = lade_yaml("modelle.yaml")
    ausschluss_branchen = frozenset(
        str(b).strip().lower()
        for b in (lade_yaml("branchen_ausschluss.yaml").get("ausschluss_branchen") or [])
    )
    aktuelle_tiefe = str(modelle["rollen"][ROLLE].get("effort", "(nicht gesetzt)"))

    # Eine Mischung: Fälle mit Phase, ohne Phase und mit Zielsignal. Nur eine
    # Sorte zu prüfen würde genau die Fälle übersehen, in denen die geringere
    # Tiefe daneben liegt.
    funde = conn.execute(
        """SELECT f.id AS finding_id, f.company_id, f.titel, f.quelle_url, f.quelle_domain,
                  f.roh_text, f.seite_alter, f.gefunden_am, f.anlassart,
                  a.ergebnis AS alt_ergebnis, a.kategorie AS alt_kategorie
           FROM assessments a
           JOIN findings f ON f.id = a.finding_id
           WHERE a.stufe = 'classify' AND a.prompt_version = ?
             AND f.roh_text IS NOT NULL AND LENGTH(f.roh_text) BETWEEN 600 AND 8000
             AND a.id = (SELECT MAX(n.id) FROM assessments n
                         WHERE n.finding_id = a.finding_id AND n.stufe = 'classify')
           GROUP BY a.kategorie, a.ergebnis
           ORDER BY RANDOM()
           LIMIT ?""",
        (prompt_version, anzahl),
    ).fetchall()
    if not funde:
        print("Keine bewerteten Funde zum Vergleichen gefunden.", file=sys.stderr)
        return 1

    run_id = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe) VALUES (datetime('now'), 'denktiefe')"
    ).lastrowid
    conn.commit()
    adapter = ClaudeAdapter(conn, int(run_id), None)

    print(f"Vergleich: '{aktuelle_tiefe}' (gespeichert) gegen '{VERGLEICHSTIEFE}' (neu gefragt)")
    print(f"Fassung des Auftrags: {prompt_version}\n")

    gleich = 0
    abweichend: list[tuple[str, str, str]] = []

    for fund in funde:
        try:
            antwort = adapter.call(
                ROLLE,
                _finding_prompt(fund),
                system=system_prompt,
                schema=schema,
                effort=VERGLEICHSTIEFE,
            )
            neu: dict[str, Any] = json_aus_antwort(antwort)
        except Exception as fehler:  # noqa: BLE001 - Messung, kein Produktionspfad
            print(f"  Fund {fund['finding_id']}: Fehler {type(fehler).__name__}: {fehler}")
            continue

        # Das gespeicherte Urteil ist das ENDergebnis nach zwei Nachbearbeitungen
        # im Programm: die harten K.O.-Kriterien machen daraus "ausgeschlossen",
        # ein im Text nicht auffindbares Belegzitat macht "zurückgestellt".
        # Beides muss auch auf die neue Antwort angewendet werden, sonst
        # vergleicht man Endergebnis gegen Rohantwort und zählt Unterschiede,
        # die es gar nicht gibt. Genau dieser Fehler ist der Messung am
        # 14.08. schon einmal unterlaufen.
        grund, _ = _zielgruppen_ausschluss(neu, ausschluss_branchen)
        if grund:
            neu_e = "ausgeschlossen"
        elif not belegzitat_im_text(str(neu.get("belegzitat") or ""), str(fund["roh_text"] or "")):
            neu_e = "zurueckgestellt"
        else:
            neu_e = str(neu.get("ergebnis"))

        alt_e = str(fund["alt_ergebnis"])
        alt_k = str(fund["alt_kategorie"] or "keine")
        neu_k = str(neu.get("kategorie") or "keine")
        passt = alt_e == neu_e and alt_k == neu_k
        gleich += 1 if passt else 0
        if not passt:
            abweichend.append((str(fund["titel"])[:44], f"{alt_e}/{alt_k}", f"{neu_e}/{neu_k}"))
        zeichen = "gleich " if passt else "ANDERS "
        print(f"  {zeichen} {str(fund['titel'])[:46]:48s} {alt_e}/{alt_k} -> {neu_e}/{neu_k}")

    kosten = conn.execute("SELECT kosten_usd FROM runs WHERE id = ?", (run_id,)).fetchone()[0]
    conn.execute(
        "UPDATE runs SET beendet_am = datetime('now'), status='completed' WHERE id = ?",
        (run_id,),
    )
    conn.commit()

    geprueft = gleich + len(abweichend)
    print(f"\n{'=' * 70}")
    if geprueft:
        print(f"  Gleiches Urteil bei {gleich} von {geprueft} Funden ({gleich / geprueft:.0%})")
    if abweichend:
        print("\n  Abweichungen — hier lohnt der genaue Blick:")
        for titel, alt, neu_wert in abweichend:
            print(f"    {titel:46s} {alt} -> {neu_wert}")
    print(f"\n  Kosten dieser Messung: {kosten:.4f} USD")
    print()
    if geprueft and gleich == geprueft:
        print("  EMPFEHLUNG: Kein Unterschied messbar. 'medium' in config/modelle.yaml")
        print("              unter rollen.classify.effort spart rund die Haelfte.")
    elif geprueft and gleich / geprueft >= 0.8:
        print("  EMPFEHLUNG: Ueberwiegend gleich. Die Abweichungen oben ansehen und")
        print("              entscheiden, ob sie fuer den Vertrieb einen Unterschied machen.")
    else:
        print("  EMPFEHLUNG: Zu viele Abweichungen. Bei 'high' bleiben.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
