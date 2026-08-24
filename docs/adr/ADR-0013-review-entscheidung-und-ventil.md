# ADR-0013 — Review-Entscheidung mitschreiben, ausgeschlossene Kandidaten sichtbar lassen

- Status: Akzeptiert
- Datum: 2026-08-05
- Nachtrag 2026-08-06: Review und tatsächlicher Vertriebsausgang bleiben getrennte, anhängende
  Ereignisse. `review_decisions` bewertet die Güte des Kandidaten; `sales_outcomes` erfasst
  `kontaktiert`, `gespraech`, `opportunity`, `gewonnen` oder `verloren`. Damit wird eine fachlich
  richtige Klassifikation nicht allein wegen eines später verlorenen Verkaufs als falsch gelabelt.
- Bezug: Kundendokument Agent-Farm, Abschnitte 3.1, 8.1, 9.5, 10 (Entität `ReviewDecision`), 11.3;
  Voraussetzung für ADR-0012 (Scoring später)

## Kontext

**Im Klartext: Wenn der Auftraggeber einen Vorschlag freigibt, ablehnt oder zurückstellt, wird diese
Entscheidung gespeichert. Das kostet eine halbe Stunde Bauzeit und ist gleichzeitig die Datenquelle,
aus der später alles Weitere kalibriert wird. Und: Ausgeschlossene Kandidaten verschwinden nicht
still, sondern stehen mit Grund im Bericht.**

Zwei Anforderungen aus der Spezifikation sind bisher nicht abgedeckt.

**Erstens die Review-Warteschlange.** Der Kunde führt sie als eigene Komponente (Abschnitt 3.1) und
als eigene Datenentität (Abschnitt 10): *„ReviewDecision: Freigabe-, Ablehnungs- oder
Rückstellungsentscheidung inklusive verantwortlicher Person und Zeitstempel."* Abschnitt 9.5:
*„Freigabe, Ablehnung oder Rückstellung wird dokumentiert."* Unser bisheriger Ablauf legt eine Datei
ab, die ein Mensch prüft (ADR-0008, ADR-0014) — aber das Ergebnis dieser Prüfung wird nirgends
festgehalten.

**Zweitens das Ventil bei Ausschlüssen.** Abschnitt 8.1: Kandidaten werden ausgeschlossen, *„sofern
sie nicht ausdrücklich über die Review-Warteschlange freigegeben werden"*. Ein Ausschluss ist also
nie endgültig. Unsere Verarbeitung wirft ausgeschlossene Kandidaten dagegen still weg.

Das zweite ist auch die praktische Auflösung eines Widerspruchs in der Spezifikation: Abschnitt 5.2
nennt den *„Einstieg eines Finanzinvestors (Private Equity)"* als Zielsignal, Abschnitt 8.1
*„Private-Equity-Eigentümerschaft"* als Ausschlussgrund. Beides zusammen macht das Signal wertlos —
es sei denn, der Ausschluss ist sichtbar und ein Mensch kann ihn aufheben. Genau das leistet das
Ventil. (Der Widerspruch selbst geht als Frage an den Kunden.)

Der dritte Grund ist der wichtigste und steht in keiner Anforderung: **Ohne gespeicherte Rückmeldung
bleibt das System auf der Qualität von Tag eins stehen.** ADR-0006 sieht dafür die Nummer im Bericht
vor. Eine Tabelle macht daraus einen Datensatz statt einer Notiz im Postfach — und ADR-0012 verschiebt
das Scoring ausdrücklich auf den Zeitpunkt, an dem dreißig bis fünfzig solcher Rückmeldungen vorliegen.

## Entscheidung

1. **Neue Tabelle `review_decisions`:**

```
review_decisions   id · assessment_id · entscheidung · begruendung ·
                   entschieden_von · entschieden_am
                   -- entscheidung: freigegeben | abgelehnt | zurueckgestellt |
                   --               ausnahme_freigegeben
```

   `ausnahme_freigegeben` ist der Fall aus Abschnitt 8.1: ein per Ausschlusskriterium verworfener
   Kandidat, den ein Mensch dennoch hereinholt.

2. **Erfassung ohne Oberfläche.** Ein Befehl `uv run scanner entscheiden <nummer> <entscheidung>
   [--grund "..."]` reicht für v1 vollkommen. Eine Weboberfläche steht nicht im Auftrag und wäre bei
   fünf Kandidaten die Woche unverhältnismäßig.

3. **Der Bericht bekommt einen vierten Abschnitt: „Ausgeschlossen".** Kurz gehalten — Firmenname,
   Ausschlussgrund, Nummer. Damit ist das Ventil bedienbar: Wer einen Ausschluss für falsch hält,
   nennt die Nummer.

4. **Ausschlüsse löschen nichts.** Sie werden als `assessments`-Zeile mit Grund gespeichert, wie
   jede andere Bewertung auch (ADR-0011).

5. **Die Berichtsreihenfolge** ist: Neu · Bereits bekannt · Ausgeschlossen · Zurückgestellt. Die
   ersten beiden sind das Ergebnis, die letzten beiden die Selbstkontrolle des Systems.

6. **Vertriebsausgänge sind eine eigene Historie.** Der vorhandene CLI-Befehl
   `scanner vertrieb <nummer> <status>` hängt einen beobachteten Ausgang an. Er sendet nichts und
   schreibt kein CRM; die jeweils jüngste Rückmeldung wird im Bericht angezeigt.

## Konsequenzen

**Positiv:**

- Eine ausdrückliche Kundenanforderung (`ReviewDecision`) ist erfüllt, zu sehr geringen Kosten.
- Der Ausschluss-Abschnitt macht sichtbar, ob der Vorfilter zu scharf steht. Ohne ihn wäre ein zu
  strenger Filter unsichtbar — er erzeugt keine Fehlermeldung, nur weniger Ergebnisse.
- Die Rückmeldedaten entstehen ab dem ersten Lauf, nicht erst wenn jemand sie vermisst. Damit ist die
  Voraussetzung für ADR-0012 (Scoring später) von Anfang an erfüllt statt nachträglich zu schaffen.
- Der PE-Widerspruch ist praktisch entschärft, ohne dass wir eine inhaltliche Entscheidung
  vorwegnehmen, die dem Kunden gehört.

**Negativ / Tradeoff:**

- Der Bericht wird länger. Bei zu vielen Ausschlüssen erschlägt der Abschnitt den Rest — deshalb nur
  Name, Grund und Nummer, und bei mehr als zehn Ausschlüssen nur noch die Anzahl je Grund plus die
  fünf jüngsten.
- Die Entscheidung wird nur festgehalten, wenn sie jemand eintippt. Ein Befehl ist niedrigschwelliger
  als eine Oberfläche, aber nicht schwellenlos. Wenn nach vier Wochen keine Einträge vorliegen, ist
  das ein Befund über den Ablauf, kein Fehler im Code — und es gehört dann ins Kundengespräch.
- `entschieden_von` ist in v1 immer dieselbe Person. Das Feld bleibt trotzdem, weil es beim Übergang
  an das Kundenteam sonst nachträglich eingebaut werden müsste.

Folge-Aufgaben: Tabelle in `scanner/db.py` (ergänzt ADR-0003); Befehl `entscheiden`; vierter
Berichtsabschnitt; Kürzungsregel ab zehn Ausschlüssen; nach vier Wochen prüfen, ob Entscheidungen
tatsächlich erfasst werden.

## Alternativen erwogen

- **Rückmeldung nur per Mail-Antwort, wie in ADR-0006** — verworfen als alleiniger Weg. Es bleibt als
  bequemer Eingang bestehen, aber ohne Tabelle liegt die Information im Postfach statt in den Daten
  und ist für eine spätere Kalibrierung wertlos.
- **Weboberfläche für die Review-Warteschlange** — verworfen. Steht nicht im Auftrag, wäre bei fünf
  Kandidaten die Woche unverhältnismäßig, und die Entscheidung ließe sich später ohne Umbau
  nachrüsten, weil die Tabelle bereits existiert.
- **Ausgeschlossene gar nicht anzeigen** — verworfen. Widerspricht Abschnitt 8.1, verdeckt einen zu
  scharfen Vorfilter und lässt den PE-Widerspruch unauflösbar.

## Bezug

- Verwandte ADRs: ADR-0003 (Schema), ADR-0006 (Rückmeldeschleife), ADR-0008 (Bericht),
  ADR-0011 (Ausschlusskriterien), ADR-0012 (Scoring braucht diese Daten)
- Quelle: Kundendokument Agent-Farm, Abschnitte 3.1, 8.1, 9.5, 10, 11.3
- Code: `scanner/db.py`, `scanner/report.py`, `scanner/entscheiden.py`
