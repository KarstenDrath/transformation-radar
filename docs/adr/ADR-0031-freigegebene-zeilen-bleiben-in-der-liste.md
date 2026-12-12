# ADR-0031 — Eine freigegebene Zeile bleibt in der Liste

- Status: Abgelöst durch ADR-0039 (12.12.2026). Die Wirkung bleibt, freigegebene Zeilen stehen
  jetzt im Blatt „In Arbeit“; die Spalte „Behalten“ entfällt.
- Datum: 2026-09-13
- Bezug: `scanner/report.py`, `scanner/excel.py`, `scanner/uebernahme.py`; baut auf ADR-0028
  und ADR-0013 auf

## Kontext

**Im Klartext: Wer in der Mappe „freigegeben" einträgt, findet diese Zeile nächste Woche
wieder — auch dann, wenn zur selben Firma inzwischen eine neuere Meldung eingetroffen ist.**

Die Mappe wird bei jedem Lauf neu erzeugt. Seit ADR-0028 wandern die Eintragungen des Lesers
vorher in die Datenbank und stehen danach wieder an ihrem Fall. Drei Regeln konnten die Zeile
trotzdem aus der neuen Liste entfernen, und alle drei sind für sich sinnvoll:

1. Pro Vorgang beziehungsweise Firma erscheint nur der stärkste Fund — sonst steht dieselbe
   Sache dreimal im Blatt.
2. Meldungen ohne Anlass und ohne Kulturbeleg werden nicht aufgeführt (ADR-0023, ergänzt am
   12.08.2026, als 2.292 leere Zeilen vier echte Fälle zugedeckt haben).
3. Eine Obergrenze `bericht.max_kandidaten` kürzt die Liste.

Für eine Zeile, die der Leser ausdrücklich freigegeben hat, ist jede dieser drei Regeln
falsch: Sie entfernt einen Fall, für den bereits entschieden wurde, samt Aufhänger, Notiz und
Vertriebsstand. Der Leser sieht nicht, dass es die Zeile je gab.

## Entscheidung

1. **„Freigegeben" und „Ausnahme freigegeben" halten eine Zeile in der Liste.** Sie ist von
   der Entdopplung, vom Anlass-Filter und von der Obergrenze ausgenommen.
2. **Die dritte Spalte des Kandidatenblatts heisst „Behalten"** und zeigt „ja" für genau
   diese Zeilen. Sie ist eine Anzeige, kein Eingabefeld: Gesteuert wird über „Ihre
   Entscheidung". Zwei Spalten für denselben Sachverhalt würden auseinanderlaufen, und
   „Ihre Entscheidung" ist zugleich die Eichgrundlage aus ADR-0012 — ein zweites Merkmal
   daneben hätte sie verwässert.
3. **Kommt zur selben Firma eine neue Meldung, stehen beide Zeilen im Blatt.** Die behaltene
   mit ihrer Notiz, die neue mit ihrem eigenen Aufhänger. Ersetzen hätte genau das zerstört,
   was der Leser festhalten wollte.
4. **Die Spalte an dritter Stelle bleibt an dritter Stelle.** `freeze_panes` steht auf D; die
   ersten drei Spalten bleiben beim Blättern nach rechts stehen. Rang, Firma und der Grund,
   warum die Zeile da ist, gehören zusammen.

Der Ansprechpartner wird für eine Firma auch dann nur einmal ermittelt, wenn sie mit zwei
Zeilen im Blatt steht (ADR-0030).

## Konsequenzen

**Positiv:**

- Eine getroffene Entscheidung überlebt den nächsten Lauf sichtbar, nicht nur in der
  Datenbank.
- Der Leser erkennt am Blatt, warum eine Zeile noch da ist.
- Keine neue Spalte, kein neues Merkmal, keine zweite Wahrheit: Die Anzeige ist abgeleitet.

**Negativ / Tradeoff:**

- Eine Firma kann mehrfach in der Liste stehen. Das ist gewollt, macht die Liste aber länger
  und beim Überfliegen weniger eindeutig.
- Freigegebene Zeilen sammeln sich an. Wer aufräumen will, setzt „Ihre Entscheidung" zurück
  auf „offen" oder auf „abgelehnt" — eine eigene Handlung, die es vorher nicht brauchte.
- Die Obergrenze `max_kandidaten` ist keine harte Grenze mehr. Sie steht im Betrieb auf 0
  (keine Begrenzung), der Fall ist also heute ohne Wirkung.

## Alternativen erwogen

- **Eigene Ankreuz-Spalte „Relevant & Behalten".** Verworfen nach Rückfrage beim
  Verantwortlichen: Sie hätte dasselbe bedeutet wie „freigegeben" und wäre die zweite Spalte
  für eine Aussage gewesen. Zwei Spalten, die dasselbe meinen, laufen auseinander.
- **Die behaltene Zeile durch die neue ersetzen und die Notiz mitnehmen.** Verworfen: Der
  Aufhänger und das Belegzitat gehören zur alten Meldung. Eine Notiz unter einen anderen
  Anlass zu schieben, ändert ihre Aussage.

## Bezug

- Verwandte ADRs: ADR-0012, ADR-0013, ADR-0023, ADR-0028, ADR-0030
- Code: `scanner/report.py` (`behalten`, Entdopplung, Filter), `scanner/excel.py` (Spalte
  „Behalten")
