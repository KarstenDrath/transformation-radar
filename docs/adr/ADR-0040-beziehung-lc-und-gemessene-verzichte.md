# ADR-0040 — Spalte „Beziehung LC“; drei Vorschläge nach Messung nicht gebaut

- Status: Akzeptiert
- Datum: 2026-12-12
- Bezug: ändert ADR-0037 (Ablehnung „bereits Kunde“ gilt nicht mehr für die Firma); ergänzt
  ADR-0034 (Mindestgröße) und ADR-0024 (Branchen); Code `scanner/beziehungen.py`,
  `scanner/report.py`, `scanner/excel.py`; Konfiguration `config/beziehungen.yaml` (von Git
  ignoriert), `config/beziehungen.example.yaml`, `config/ablehnungsgruende.yaml`

## Kontext

**Im Klartext: Aus dem Feedback vom 08.12.2026 und dem Termin vom 11.12.2026 standen vier
Vorschläge zur Trefferqualität im Raum. Gemessen an den bisherigen Entscheidungen trägt nur einer.**

Gemessen am 12.12.2026 an 156 Funden mit einer Entscheidung (15 freigegeben, 141 abgelehnt),
jeweils mit der letzten Entscheidung und dem letzten Grund, nur lesend:

1. **Bestehende Beziehungen.** Im Termin wurden fünf Firmen mit bestehender Beziehung genannt und zwei,
   mit denen LC im Gespräch ist. Die Namen stehen nur in der lokalen Liste (siehe unten).
   Sechs dieser sieben Firmen haben Meldungen in der Datenbank. Der Ablehnungsgrund „bereits
   Kunde“ hätte nach ADR-0037 jede weitere Meldung dieser Firmen aussortiert; verwendet wurde er
   nie.
2. **Unbekannte Größe nach „Unklar“.** 112 der 156 Fälle haben keine belegte Größe. Darunter sind
   5 der 15 Freigaben (PFERD Tools, Böllhoff, Rewe To Go, Luther und eine weitere).
3. **Führungswechsel nur für CEO, Vorsitz und Personalvorstand.** Unter den 7 freigegebenen
   Führungswechseln betreffen 3 einen CFO oder COO (PFERD Tools, Hengst Filtration, Aldi Nord),
   einer eine Bereichsleitung (Luther). Abgelehnt wurden 26 Wechsel an der Spitze.
4. **Negativliste für Branchen und Blatt „Nach Branche“.** 42 der 156 Fälle haben eine
   Branchenangabe, als Freitext („Filtrationsspezialisten“, „Discounter“). Keine Branche kommt
   mehr als dreimal vor. Abgelehnt wurde wegen Größe (44), fehlendem Anlass (34) und Formalie
   (21), nicht wegen Branche.

## Entscheidung

1. **Neue Spalte „Beziehung LC“** direkt hinter „Unternehmen“ in allen drei Arbeitsblättern. Sie
   zeigt den Text aus `config/beziehungen.yaml`, etwa „bestehende Beziehung“ oder „im Gespräch“.
   Abgeglichen wird über den Firmennamen ohne Rechtsform und Füllwörter, genau oder über die
   führenden Wörter: „Nordwerk“ trifft „Nordwerk-Gruppe“, nicht „Nord Bank“. An der
   Rangfolge und an den Filtern ändert die Spalte nichts. Ein Gewicht dafür wäre ungemessen.
2. **Die Liste liegt in einer Datei, die Git ignoriert.** Eine Kundenliste ist Kundendatum und
   gehört nach Projektregel 7 nicht ins Repository. Im Repository liegt nur die Vorlage
   `beziehungen.example.yaml`. Fehlt die Datei, bleibt die Spalte leer. Die erste Fassung
   enthält die sieben Firmen aus dem Termin und ist ausdrücklich unvollständig.
3. **Der Grund „bereits Kunde“ gilt nur noch für die einzelne Meldung**, nicht mehr für die Firma.
   Eine bestehende Beziehung ist ein Anlass zum Anruf, kein Grund, die nächste Meldung zu
   verstecken.
4. **Nicht gebaut:** unbekannte Größe nach „Unklar“ (Punkt 2 oben, ein Drittel der Leads ginge
   aus der Liste), Führungswechsel nur an der Spitze (Punkt 3, mehr als die Hälfte der
   freigegebenen Wechsel ginge verloren), Branchen-Negativliste und Blatt „Nach Branche“
   (Punkt 4, keine Datengrundlage).

## Konsequenzen

**Positiv:**

- Fälle bei Firmen mit Beziehung sind sofort erkennbar und lassen sich filtern.
- Kein Lead geht durch eine Regel verloren, die an den eigenen Entscheidungen scheitert.

**Negativ / Tradeoff:**

- Die Liste wird von Hand gepflegt. Eine Anbindung an ein CRM ist in v1 ausdrücklich nicht
  vorgesehen.
- Die Fälle, die das Feedback mit Punkt 2 treffen wollte (etwa Stadtparfümerie Pieper), bleiben
  in der Liste, solange ihre Größe unbekannt ist. Der wirksamere Hebel ist eine bessere
  Trefferquote bei den Kennzahlen. Nachgemessen am 12.12.2026: Von den 115 Firmen, für die
  Website und Wikidata abgefragt wurden, haben 66 (57 %) eine belegte Größe. Bei den übrigen 49
  fehlt meist der geprüfte Wikidata-Eintrag (29), oder die Website nennt keine Zahl (16) oder hat
  keine Seite mit Kennzahlen (15). Die niedrigere Quote unter den entschiedenen Fällen (43 von
  144) liegt daran, dass 74 davon entschieden wurden, bevor es die Abfrage gab.
- Ohne Branchenangabe in fester Form sind Branchenkampagnen aus dem Radar heraus nicht möglich.
  Voraussetzung wäre eine Zuordnung zu einer festen Branchenliste, etwa den 19 Werten aus
  ADR-0024.

## Nachtrag 12.12.2026: Liste aus HubSpot

Die lokale Liste wurde einmalig aus HubSpot ergänzt: alle Firmen im Lebenszyklus „Customer“
(59) und „Opportunity“ (67), bereinigt um Einträge ohne Firma und Dubletten, zusammen mit den
sieben Firmen aus dem Termin 109 Einträge. Das ist eine von Hand angestoßene Abfrage, keine
CRM-Anbindung im Programm; die bleibt in v1 ausgeschlossen. Gegen die Datenbank abgeglichen
trifft die Liste 35 Firmennamen. Zwei Arten von Treffern sind zu prüfen: eigenständige
Händler, die den Markennamen eines Kunden tragen, und Konzernteile, die an der Börse
eigenständig sind, aber über den Namen des Mutterkonzerns treffen.

## Geprüft

- Die Liste gegen alle Firmennamen der Datenbank abgeglichen: genau 7 Treffer zu sechs der
  sieben Firmen, alle gemeint, keiner falsch. Die siebte Firma kommt in der Datenbank nicht
  vor.
- 276 Tests grün, darunter fünf neue zum Abgleich und zur Spalte in der Mappe.

## Nachtrag 12.12.2026: Spalte „Branche“ doch gebaut — die Messung zu Punkt 4 war falsch

Punkt 4 oben wurde mit einer Zählung verworfen, die die falschen Daten gezählt hat: die
Branchenangabe in Worten aus Artikel, Website und Wikidata („Filtrationsspezialisten“). Die
Bewertung ordnet aber jede Firma ohnehin einer der 19 Branchen der Spezifikation zu
(ADR-0024, Feld `firma_branche`); der Wert steht im Merkmalsblock der Begründung und ging bisher
nur in `branche_fit` ein, nie in die Mappe. Nachgezählt an den 539 Bewertungen seit dem
01.10.2026: 480 haben eine Branche, 59 „unbekannt“. Die häufigsten: sonstige Produktion 86,
IT/Telekommunikation 77, Maschinenbau 63, Handel 41, Automotive 37.

Entscheidung: Eine Spalte **„Branche“** hinter „Beziehung LC“ in allen drei Arbeitsblättern, mit
lesbaren Namen (`excel.BRANCHE_KLARTEXT`), gelesen aus der Bewertung der Zeile. Kein eigenes Blatt
„Nach Branche“: Der Filter im Spaltenkopf gruppiert, und ein Fall bleibt in genau einem Blatt
(ADR-0039). Kein Modellaufruf, keine Kosten. Bewertungen ohne Merkmalsblock bekommen eine leere
Zelle statt einer geratenen Branche.

Die Branchen-Negativliste bleibt verworfen: Abgelehnt wird weiter wegen Größe, fehlendem Anlass
und Formalie, nicht wegen Branche.

Am selben Tag: Das Menü „Ihre Entscheidung“ hat nur noch vier Einträge — offen, in Arbeit,
abgelehnt, zurückgestellt. „in Arbeit“ wird als Freigabe gespeichert, als Ausnahme-Freigabe
(ADR-0013), wenn eine harte Regel den Fall vor der Bewertung gestoppt hatte — dieselbe Teilung wie
bei „Zurückholen“. Gespeichert wird weiter mit den bisherigen Werten, die Eichgrundlage bleibt
vergleichbar; ältere Mappen mit „freigegeben“ werden weiter gelesen.
