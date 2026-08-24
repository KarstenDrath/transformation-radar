# ADR-0006 — Eval-Set aus eigenen Rohdaten als Abnahmekriterium

- Status: Akzeptiert
- Nachtrag 2026-08-05: Den Messumfang engt ADR-0010 ein — v1 misst ausschließlich die Kategorie
  ANBAHNUNG. Alles andere in diesem ADR gilt unverändert.
- Datum: 2026-08-05
- Bezug: setzt ADR-0001 voraus; entscheidet ADR-0005 (Modellwahl); Grundlage der Kundendemonstration

## Kontext

**Im Klartext: Bevor der Klassifikations-Prompt geschrieben wird, werden 30 echte Fälle von Hand
einsortiert. Danach ist messbar, ob eine Prompt-Änderung wirklich besser war. Ohne diese 30 Fälle
baün wir im Blindflug und können dem Kunden am Ende nur sagen "fühlt sich gut an".**

Der Kunde versucht es sonst selbst mit Claude. Das ist der eigentliche Wettbewerb — und er ist
aufschlussreich: Eine Pipeline, die wöchentlich Mails verschickt, bekommt heute jeder allein hin.
Was niemand nebenbei hinbekommt, ist der Satz "bei 30 geprüften Fällen liegt die Einordnung in X von
30 richtig, und hier sind die Ablehnungen mit Begründung". **Die gemessene Trefferquote ist die
Wertschöpfung, nicht die Pipeline.** Die Pipeline ist Infrastruktur.

Der Stand der Technik für Klassifikations-Prüfung ist eindeutig: 30 bis 50 von Hand eingeordnete
Fälle, gemessen mit Treffergenauigkeit (Precision) und Vollständigkeit (Recall) **je Kategorie**.
Ausdrücklich nicht die Gesamt-Trefferquote — die führt bei ungleich verteilten Daten in die Irre.
Wenn 90 von 100 Rohfunden kein Zielsignal sind, erreicht ein System, das immer "nein" sagt, 90 Prozent
Trefferquote und ist trotzdem wertlos. Quellen: Adaline, Galtea (beide 2026).

## Entscheidung

1. **Das Eval-Set entsteht aus eigenen Rohfunden, nicht aus der Erinnerung.** Reihenfolge: erst
   `collect` baün und einmal laufen lassen, dann aus dem gesammelten Rohmaterial 30 Fälle labeln.
   `evals.finding_id` verweist auf eine echte Zeile in `findings`.

   Das ist die wichtigste Festlegung dieses ADR und die unscheinbarste. Von Hand zusammengesuchte
   Beispielfälle bilden eine Verteilung ab, die im Betrieb nie auftritt — dort kommt an, was der
   Scanner selbst findet, nicht das, woran man sich erinnert. Eine Messung auf der falschen
   Verteilung sieht aus wie eine Messung und ist keine.

2. **Zusammensetzung: 30 Fälle, davon bewusst die Hälfte Grenzfälle.** Der lehrreiche Gegensatz
   ist Restrukturierung ohne Kulturbezug gegen Restrukturierung mit Führungsprogramm. Klare Fälle
   trennen alle Modelle richtig; sie messen nichts.

3. **Vorfilter-Ablehnungen gehören dazu.** Mindestens fünf der 30 Fälle sind Rohfunde, die
   `screen` verworfen hat. Sonst bleibt der gefährlichste Fehler der ganzen Kette unsichtbar: Was
   die Vorstufe fälschlich wegwirft, kann die Hauptstufe nicht mehr retten (siehe ADR-0005).

4. **Gemessen wird je Kategorie**, nicht insgesamt: Treffergenauigkeit und Vollständigkeit für
   ERFOLG, ANBAHNUNG, KRISE und "kein Zielsignal", plus eine Kreuztabelle, die zeigt, welche Kategorie
   mit welcher verwechselt wird. `eval/run_eval.py` gibt das aus.

5. **Ein Prompt-Wechsel ohne Eval-Lauf ist nicht zulässig.** Die Messung ist billig (Sekunden, wenige
   Cent, siehe ADR-0001), also gibt es keinen Grund, sie zu überspringen. Ergebnis kommt in
   (interne Recherche, nicht Teil dieser Ablage) mit Prompt-Prüfsumme und Datum.

6. **Rückmeldeschleife über die Nummer im Bericht.** Jeder Kandidat trägt seine
   `assessments.id`. Der Kunde antwortet auf die Mail mit "Nummer 47 war falsch", der Fall wird von
   Hand ins Eval-Set übernommen. Kein Entwicklungsaufwand — nur eine Nummer im Bericht — und
   langfristig der wichtigste Baustein überhaupt: **ohne diesen Rückfluss bleibt das System auf der
   Qualität von Tag eins stehen.**

## Konsequenzen

**Positiv:**

- Die Demonstration beim Kunden ruht auf einer Zahl, nicht auf einem Gefühl. Das ist genau der
  Unterschied zu dem, was er selbst baün würde.
- Prompt-Arbeit wird gerichtet statt tastend. Jede Änderung hat ein Vorher und ein Nachher.
- Die Modellfrage aus ADR-0005 wird entscheidbar.
- Das Set wächst mit jeder Kunden-Rückmeldung und wird mit der Zeit wertvoller als der Code.

**Negativ / Tradeoff:**

- Vier der 20 Stunden gehen ins Labeln. Das ist der größte Einzelposten und er erzeugt keine
  sichtbare Funktion. Er ist trotzdem der Posten mit dem höchsten Ertrag.
- 30 Fälle sind wenig. Eine Trefferquote von 27/30 hat einen breiten Unsicherheitsbereich — das
  gehört bei der Präsentation dazugesagt, sonst ist die Zahl eine Übertreibung.
- Die Einordnung stammt in v1 von HDS, nicht vom Kunden. Damit misst das Set unser Verständnis des
  Kriteriums, nicht seines. **Deshalb müssen der Auftraggeber Draths Beispielfirmen und Grenzfälle
  (Kundenfrage 1) vor dem Labeln vorliegen.** Das ist die Terminschranke für die Kundenfragen.

Folge-Aufgaben: `eval/faelle.jsonl` und `eval/run_eval.py`; Kundenfragen vor Schritt 3 des Plans
verschicken; (interne Recherche, nicht Teil dieser Ablage) bei jedem Prompt-Wechsel fortschreiben;
`assessments.id` im Berichtsformat sichtbar machen.

## Alternativen erwogen

- **Erst den Prompt baün, dann prüfen** — verworfen. Ein Prompt, der ohne Messung entsteht, wird auf
  die Fälle hin optimiert, die einem gerade einfallen. Die Reihenfolge ist der halbe Nutzen.
- **Von Hand zusammengesuchte Beispiele statt eigener Rohfunde** — verworfen, siehe Punkt 1. Wäre
  schneller und hätte gemessen, was nie vorkommt.
- **Gesamt-Trefferquote als Kennzahl** — verworfen. Bei dieser Verteilung belohnt sie ein System, das
  fast alles ablehnt.
- **Deckungsgrad-Ziel ("mindestens 90 Prozent")** — verworfen. Sobald eine Zahl zum Ziel wird, wird
  die Zahl optimiert und nicht die Sache. Die Kennzahl beschreibt den Stand, sie ist keine Vorgabe.

## Bezug

- Verwandte ADRs: ADR-0001 (Wiederholbarkeit), ADR-0004 (Prompt-Prüfsumme), ADR-0005 (Modellwahl)
- Quellen: https://www.adaline.ai/blog/complete-guide-llm-ai-agent-evaluation-2026 ·
  https://galtea.ai/blog/llm-evaluation-complete-guide
- Code: `eval/faelle.jsonl`, `eval/run_eval.py`
