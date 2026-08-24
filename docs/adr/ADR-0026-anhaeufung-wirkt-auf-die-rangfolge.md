# ADR-0026 — Die gesammelte Firmengeschichte wirkt auf die Rangfolge

- Status: Akzeptiert
- Datum: 2026-08-11
- Bezug: `scanner/report.py` (`_signalhistorie`, `_anhaeufung`, `berechne_score`),
  `config/scoring.yaml` (Abschnitt `anhaeufung`). Ergänzt ADR-0012 und ADR-0025,
  macht den Entwurf aus (interne Recherche, nicht Teil dieser Ablage)
  in seinem Kern wirksam.

## Kontext

**Im Klartext: Die Maschine hat sich seit Anfang August für jede Firma gemerkt, was
über sie berichtet wurde — aber beim Sortieren der Kandidatenliste nie hineingeschaut.
Eine Firma, über die seit Monaten immer wieder etwas kommt, stand deshalb gleichauf mit
einer, über die einmal eine Meldung erschien.**

Die Ablage war vollständig da und funktionierte: `companies` als Firmenakte,
`company_facts` mit Merkmal, Quelle, Quellenrang und Feststellungsdatum,
`events` mit erstem und letztem Signaldatum, `findings.company_id` als Verbindung
zwischen Artikel und Firma, `company_status` für den Zustandsverlauf. Bei jedem Lauf
wuchsen diese Tabellen. Am 10.08.2026 standen dort 651 Firmen, 489 Merkmale und
540 Ereignisse.

Gelesen wurde davon genau ein Teil: `_fit_werte` holt sich die Merkmale für die
Zielgruppen-Passung. Die **Häufigkeit** und die **zeitliche Streuung** der Signale
las niemand zurück. Damit fehlte dem Score genau die Größe, die diese Maschine
gegenüber einer einfachen Nachrichtensuche überhaupt erst auszeichnet: Nicht ein
lautes Ereignis, sondern ein Unternehmen, das über Monate erkennbar in Bewegung ist.

Die Spezifikation beschreibt das in Abschnitt 10 als eigene Entität
(`Event`: „Aggregation mehrerer Signale zu einem fachlichen Ereignis") und in
Abschnitt 3.1 als Zweck des Signal Store: „damit Trends und Verläufe nachvollziehbar
bleiben". Nachvollziehbar waren sie — wirksam nicht.

## Entscheidung

1. **Neue Funktion `_signalhistorie`** liest je Firma die Zahl der Funde und die
   Spanne zwischen erstem und letztem Signal in Monaten. Gezählt werden **verschiedene
   Funde**, nicht Bewertungen: Ein nach einer Prompt-Änderung neu beurteilter Artikel
   darf die Geschichte nicht aufblähen, ohne dass ein einziger neuer Artikel existiert.

2. **Neue Funktion `_anhaeufung`** bildet daraus einen Faktor. Ein einzelnes Signal
   ergibt exakt 1.0 — im Normalfall ändert sich also nichts und niemand muss die
   Zahl verstehen, um den Bericht zu lesen.

3. **Der Faktor multipliziert den fertigen Score**, wie schon der Kernkriterium-Faktor
   aus ADR-0023. Begründung dieselbe: Als Summand könnte Anhäufung eine schwache
   inhaltliche Bewertung überstimmen, und dann wäre der Score eine Bekanntheitsmessung
   statt einer Bedarfsmessung. Als Multiplikator hebt er einen Kandidaten nur über
   seinesgleichen.

4. **Die Zeitspanne zählt eigenständig** (`bonus_je_monat_spanne`), und das ist der
   eigentliche Punkt: Fünf Artikel über dieselbe Ankündigung innerhalb einer Woche
   sind Presseecho. Fünf über vier Monate sind ein Vorgang. Ohne diese Trennung würde
   der Bonus Lautstärke belohnen statt Dauer.

5. **Harte Obergrenze 1.5**, und der Gesamt-Score bleibt bei 1.0 gedeckelt, damit die
   Spalte eine Quote bleibt und die Farbskala in der Arbeitsmappe ihre Bedeutung behält.

## Konsequenzen

**Was besser wird.** Ab etwa sechs Wochen Betrieb steigt eine Firma, die mehrfach
auftaucht, sichtbar in der Liste — genau das Verhalten, das der Auftraggeber mit „Signalverlauf"
meint. Der Bericht zeigt die Zahl der Signale je Kandidat mit an, sodass der Rang
nachvollziehbar bleibt und keine unerklärte Bevorzugung entsteht.

**Was jetzt noch nicht sichtbar ist, ehrlich benannt.** Am 11.08.2026 existieren zwei
Lauftage. Fast alle Firmen mit mehreren Funden haben diese Funde vom selben Tag und
bekommen deshalb nur den kleinen Anteil aus `bonus_je_signal`, nicht den Spannen-Anteil.
**Diese Entscheidung zeigt ihre Wirkung erst im Betrieb, nicht im nächsten Bericht.**
Wer nach einem Lauf nachsieht und nichts findet, hat keinen Fehler gefunden.

**Neues Risiko.** Eine viel beschriebene Firma sammelt Funde, ohne dass ihr Bedarf
steigt — ein Großkonzern erscheint häufiger in der Presse als ein Mittelständler
gleicher Lage. Die Obergrenze begrenzt den Schaden, hebt ihn aber nicht auf. Sobald
Vertriebs-Rückmeldungen vorliegen, gehört dieser Faktor zu den ersten, die gegen echte
Ergebnisse geprüft werden müssen.

**Alle Zahlen ungeeicht** (ADR-0012), gesetzt und nicht gemessen.

**Rücknahme.** `bonus_je_signal` und `bonus_je_monat_spanne` in `config/scoring.yaml`
auf 0.0 setzen — der Faktor ist dann konstant 1.0 und die Rangfolge verhält sich wie
vor dieser Entscheidung, ohne Codeänderung.
