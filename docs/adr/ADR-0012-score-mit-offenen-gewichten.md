# ADR-0012 — Score mit offengelegten Gewichten, gekennzeichnet als ungeeicht

- Status: Akzeptiert
- Datum: 2026-08-05
- **Geändert am 05.08.2026.** Die ursprüngliche Fassung verzichtete in v1
  ganz auf einen Score. Er wurde ausdrücklich verlangt. Die Begründung der alten Fassung bleibt gültig und
  steht unten — sie bestimmt jetzt, *wie* der Score gebaut wird, statt *ob*.
- Bezug: Kundendokument Agent-Farm, Abschnitte 3.1, 8.2, 8.3, 9.4, 13, 14; ADR-0013 liefert die
  Daten für die spätere Eichung

## Kontext

**Im Klartext: Jeder Kandidat bekommt eine Punktzahl, die zeigt, wie gut er passt. Damit niemand
diese Zahl für gemessen hält, obwohl sie gesetzt ist, stehen die Gewichte offen in einer
Textdatei, die Einzelwerte stehen neben dem Ergebnis, und im Bericht steht ausdrücklich, dass die
Gewichte noch nicht geeicht sind.**

Die Spezifikation verlangt eine Scoring-Engine (Abschnitt 3.1): *„Kombiniert Zielgruppen-Fit gemäß
den Qualifizierungskriterien mit Signalstärke und zeitlicher Dringlichkeit zu einem Gesamt-Score je
Agent-Typ."* Abschnitt 8.2 legt dafür **sechs** gewichtete Fit-Kriterien fest (am 06.08.2026 im
Originaldokument nachgezählt — eine frühere Fassung dieses ADR sprach von sieben):
Mitarbeiterzahl 100 bis 50.000 · Hauptsitz Deutschland, mit Zusatzgewicht bei internationaler
Aufstellung · Eigentümerstruktur (Mittelstand, Konzern, Familienunternehmen bevorzugt) ·
margenstarke Branche mit struktureller Komplexität · vorhandene HR-Funktion mit erkennbarem Mandat
für Führungs- und Organisationsentwicklung · erkennbare Offenheit für Organisations-Coaching.

**Das Bedenken, das bleibt:** Für eine gewichtete Summe braucht man Gewichte. Ohne
Vertriebs-Rückmeldungen sind sie geschätzt. Eine Punktzahl von 0,78 sieht aber genauso aus wie eine
gemessene 0,78 — sie erzeugt Vertrauen, das sie nicht verdient, und lässt sich später nicht mehr von
einer geeichten unterscheiden. Der Kunde sieht das selbst (Abschnitt 13): Schwellenwerte *„sollten
vor der Umsetzung mit dem Vertrieb kalibriert und regelmäßig überprüft werden"*, und sein Phasenplan
setzt die Eichung in Phase 2.

**Warum der Score trotzdem kommt:** Eine Rangfolge ist für den Vertrieb der natürliche Umgang mit
einer Liste, und der Kunde hat sie ausdrücklich verlangt. Das Bedenken richtet sich nicht gegen den
Score, sondern gegen einen Score, der so tut, als wäre er gemessen. Das lässt sich durch Bauart
lösen statt durch Verzicht.

## Entscheidung

1. **Der Score wird berechnet** aus drei Bestandteilen, wie in Abschnitt 3.1 gefordert:
   Zielgruppen-Passung (Fit-Kriterien aus 8.2), Signalstärke (Konfidenz der Bewertung), zeitliche
   Dringlichkeit (Kategorie und Alter der Meldung).

2. **Die Gewichte stehen offen in `config/scoring.yaml`**, nicht im Code. Mit Kopfzeile:
   `geeicht: false` und `stand: 2026-08-05`. Wer sie ändern will, ändert eine Zeile.

3. **Die drei Einzelwerte stehen im Bericht neben dem Gesamtwert**, in eigenen Spalten. Damit ist
   nachvollziehbar, woher die Zahl kommt — kein magischer Wert.

4. **Solange `geeicht: false` steht, weist der Bericht das aus:** ein Satz im Messungs-Blatt, dass
   die Gewichte gesetzt und nicht aus Rückmeldedaten abgeleitet sind. Diese Kennzeichnung
   verschwindet erst, wenn sie wirklich geeicht sind.

5. **Geeicht wird, sobald aus `review_decisions` (ADR-0013) dreißig bis fünfzig bewertete Fälle
   vorliegen.** Dann werden die Gewichte aus den Daten justiert und das Eval-Set prüft, ob die
   Punktzahl die Reihenfolge wirklich verbessert.

6. **Sortiert wird nach Score absteigend**, innerhalb gleicher Werte nach Kategorie (ANBAHNUNG
   zuerst, entsprechend Abschnitt 5.1).

## Konsequenzen

**Positiv:**

- Der Kunde bekommt die Rangfolge, die er verlangt hat, und der Vertrieb einen Einstieg in die Liste.
- Niemand kann die Zahl für eine Messung halten: Die Gewichte sind einsehbar, die Bestandteile
  sichtbar, der Status ausgewiesen.
- Die Eichung ist vorbereitet statt nachträglich zu erfinden — `review_decisions` sammelt ab dem
  ersten Lauf.
- Die Gewichte lassen sich im Kundengespräch gemeinsam durchgehen. Das ist ein guter
  Gesprächsgegenstand und beantwortet nebenbei Abschnitt 13.

**Negativ / Tradeoff:**

- Eine gesetzte Zahl bleibt eine gesetzte Zahl, auch mit Kennzeichnung. Wer die Fußnote überliest,
  hält sie für mehr, als sie ist. Die Kennzeichnung mildert das Risiko, sie beseitigt es nicht.
- Drei zusätzliche Spalten machen den Bericht breiter.
- Wenn die Eichung nie stattfindet, weil keine Rückmeldungen eingetragen werden, bleibt der Score
  dauerhaft ungeeicht. **Das ist nach vier Wochen zu prüfen** — bleibt `review_decisions` leer, ist
  das ein Befund über den Ablauf, kein Fehler im Code.

Folge-Aufgaben: `config/scoring.yaml` mit Gewichten, `geeicht: false` und Stand-Datum;
Berechnung in `scanner/report.py`; drei Einzelwert-Spalten und Hinweiszeile im Messungs-Blatt
(ADR-0014); nach vier Wochen prüfen, ob Rückmeldungen eingehen.

## Alternativen erwogen

- **Gar kein Score in v1** (ursprüngliche Fassung) — verworfen. Die Begründung war
  richtig, aber der Verzicht war die härtere Antwort als nötig. Offenlegung löst dasselbe Problem,
  ohne dem Kunden etwas wegzunehmen.
- **Score ohne Offenlegung der Gewichte** — verworfen. Das ist genau der Fall, vor dem die
  ursprüngliche Fassung gewarnt hat, und er widerspricht der Kundenforderung „keine
  Blackbox-Entscheidungen" aus Abschnitt 2.1.
- **Score aus dem Kernkriterium ableiten** — verworfen. Dann verschmelzen zwei getrennte Fragen
  (passt der Fall inhaltlich, passt das Unternehmen zur Zielgruppe) zu einer Zahl, und keine der
  beiden ist danach noch einzeln messbar.

## Bezug

- Verwandte ADRs: ADR-0010 (Fokus ANBAHNUNG), ADR-0013 (Rückmeldedaten für die Eichung),
  ADR-0014 (Ausgabeformat)
- Quelle: Kundendokument Agent-Farm, Abschnitte 2.1, 3.1, 8.2, 8.3, 9.4, 13, 14
- Code: `scanner/report.py`, `config/scoring.yaml`
