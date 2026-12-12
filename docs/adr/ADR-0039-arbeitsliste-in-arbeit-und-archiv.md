# ADR-0039 — Arbeitsliste: Blätter „In Arbeit“ und „Archiv“, Lead und nächster Schritt, Zurückholen aus „Aussortiert“

- Status: Akzeptiert
- Datum: 2026-12-12
- Bezug: löst ADR-0031 ab (Spalte „Behalten“); erweitert ADR-0028 (Übernahme aus der Mappe) und
  ADR-0013 (Ventil für Ausgeschlossene); Code `scanner/report.py` (`in_arbeit`, `im_archiv`,
  `_eingaben_verlauf`, `_entscheidungszaehler`), `scanner/uebernahme.py`, `scanner/excel.py`;
  Tabelle `report_eingaben` (Schema-Version 14)

## Kontext

**Im Klartext: Die Liste wurde mit jeder Woche länger, weil nichts sie wieder verließ. Wer an
einem Fall arbeitete, schrieb Lead und nächsten Schritt in die Notiz.**

Grundlage sind das Feedback vom 08.12.2026, der Abstimmungstermin vom 11.12.2026 und die Mappe vom
05.12.2026 (Lauf 157):

- Freigegebene Fälle blieben nach ADR-0031 im Blatt „Kandidaten“, markiert mit „Behalten = ja“.
  Neue und bearbeitete Fälle standen gemischt in einem Blatt. Die Spalte „Behalten“ wurde im
  Feedback ausdrücklich zur Streichung vorgeschlagen.
- Es gab keinen Zustand für „erledigt“. Ein gewonnener, verlorener oder versandeter Fall stand
  weiter in der Arbeitsliste.
- Wer den Fall führt und was als Nächstes geschieht, stand als Freitext in „Ihre Notiz“. Zählen
  oder filtern ließ sich das nicht.
- Im Blatt „Aussortiert“ war ein Fall sichtbar, aber nicht mit einem Handgriff zurückzuholen;
  der Weg führte über die Befehlszeile.

Der Ausschreibungs-Aggregator von Leadership Choices löst dieselbe Aufgabe mit eigenen Blättern
für die laufende Arbeit und das Archiv, mit einer Spalte „Verlauf“ und einer Freigabe-Spalte im
Blatt „Aussortiert“. Dieses Muster wird übernommen.

## Entscheidung

1. **Jeder Fall steht in genau einem Blatt.** „Kandidaten“ enthält nur noch Fälle ohne Freigabe.
   Freigegebene Fälle stehen in „In Arbeit“, abgeschlossene in „Archiv“, abgelehnte und von
   Regeln ausgeschlossene in „Aussortiert“, zurückgestellte in „Unklar“. Die Eindeutigkeit ist die
   Voraussetzung für die Übernahme: Stünde ein Fall in zwei Blättern, wäre offen, welche
   Eintragung gilt.
2. **Ein neuer Vertriebsstand „abgeschlossen“** steht neben „gewonnen“ und „verloren“. Er
   bedeutet: abgehakt ohne Auftrag und ohne Absage. Alle drei verschieben den Fall ins Archiv.
   „Erledigt“ ist bewusst ein Vertriebsstand und keine Entscheidung: `review_decisions` ist die
   Eichgrundlage aus ADR-0012 und soll nur das Urteil über den Fund enthalten, nicht den Fortgang
   der Akquise.
3. **Zwei neue Eingabespalten, „Lead“ und „Nächster Schritt“**, beide Freitext. Gespeichert wird
   in einer neuen, anhängenden Tabelle `report_eingaben` (Fund, Feld, Wert). Ein Feld je Zeile
   statt einer Tabelle je Feld, weil keines der beiden gezählt oder geeicht wird.
4. **Eine Spalte „Verlauf“** zeigt die eigenen Eintragungen mit Datum: Entscheidung, Stand im
   Vertrieb, Lead. Sie wird bei jedem Lauf aus den drei anhängenden Tabellen gebildet, braucht
   keinen eigenen Speicher und kann ihnen daher nicht widersprechen.
5. **Die Spalte „Behalten“ entfällt.** Was sie anzeigte, sagt jetzt das Blatt. Die Wirkung aus
   ADR-0031 bleibt: Eine freigegebene Zeile übersteht jeden späteren Filter, jetzt in „In Arbeit“.
   Dasselbe gilt für abgeschlossene Fälle, damit das Archiv nicht durch einen Filter Lücken
   bekommt.
6. **Im Blatt „Aussortiert“ gibt es die Spalte „Zurückholen“** und die Spalte „Fund-Nr.“. Ein „ja“
   schreibt beim nächsten Lauf eine Freigabe. Ist der Fund nie inhaltlich bewertet worden, weil
   eine harte Regel ihn vorher gestoppt hat, ist es die Ausnahme-Freigabe aus ADR-0013, sonst die
   gewöhnliche.
7. **Die Übernahme liest jedes Blatt mit einer Spalte „Fund-Nr.“**, nicht nur „Kandidaten“.
   Zugeordnet wird weiter über den Fund. Taucht derselbe Fund in zwei Blättern auf, etwa durch
   Kopieren, gilt die erste Zeile, die zweite wird gemeldet.
8. **Die Übersicht bekommt eine zweite Zeile mit Zahlen:** Fälle in Arbeit, im Archiv, und wie
   viele Fälle bisher freigegeben, abgelehnt und zurückgestellt sind. Gezählt wird jeder Fall
   einmal, mit seiner letzten Entscheidung.

## Konsequenzen

**Positiv:**

- „Kandidaten“ zeigt nur, was neu zu entscheiden ist. „In Arbeit“ bleibt kurz, weil
  Abgeschlossenes ins Archiv wandert.
- Lead und nächster Schritt sind filterbar. Der Verlauf macht sichtbar, wer wann was entschieden
  hat, ohne die Datenbank zu öffnen.
- Ein Fall aus „Aussortiert“ lässt sich ohne Befehlszeile zurückholen.

**Negativ / Tradeoff:**

- Eine Eintragung wirkt erst beim nächsten Lauf. Ein freigegebener Fall steht bis dahin weiter in
  „Kandidaten“. Das galt für jede Eintragung schon seit ADR-0028.
- Der Rang zählt je Blatt. „Rang 1“ in „In Arbeit“ ist ein anderer Fall als „Rang 1“ in
  „Kandidaten“.
- Ein Fall mit „abgelehnt“ und „verloren“ steht in „Aussortiert“, nicht im Archiv. Die Ablehnung
  gilt zuerst.
- Neue Spalten verschieben die Spaltenbuchstaben. Wer Auswertungen mit festen Buchstaben gebaut
  hat, muss sie anpassen. Im Programm selbst wird jede Spalte über ihre Überschrift gefunden.
- Der Vertriebsstand lässt sich nicht leeren, nur ändern. Wer einen Fall aus dem Archiv
  zurückholt, setzt ihn auf einen anderen Stand, etwa „gespraech“.

## Geprüft

- 271 Tests grün, darunter drei neue: Wanderung nach „In Arbeit“ mit Lead, nächstem Schritt und
  Verlauf; Wanderung ins Archiv, jeder Fall in genau einem Blatt; Zurückholen aus „Aussortiert“.
- Unverändert gelesene Eintragungen werden nicht erneut geschrieben: Nach einem vierten Lauf ohne
  Änderung stehen weiter genau eine Entscheidung und zwei Eingaben in der Datenbank.
- **Nicht geprüft:** ein echter Lauf mit der Mappe vom 05.12.2026. Erst der nächste Lauf zeigt, wie
  viele Fälle aus der bisherigen Liste nach „In Arbeit“ wandern.
