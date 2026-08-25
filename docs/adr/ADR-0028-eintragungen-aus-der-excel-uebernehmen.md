# ADR-0028 — Eintragungen aus der Excel werden bei jedem Lauf übernommen

- Status: Akzeptiert
- Datum: 2026-08-25
- Bezug: Entscheidung des Auftraggebers 25.08.2026; betrifft ADR-0013, ADR-0014, ADR-0003;
  Code `scanner/uebernahme.py`, `scanner/report.py`, `scanner/excel.py`, `scanner/db.py`

## Kontext

**Im Klartext: Wer in der Excel-Datei eine Entscheidung, einen Vertriebsstand oder eine Notiz
eintrug, fand die Eintragung im nächsten Wochenbericht nicht wieder. Sie stand nur in der alten
Datei.**

Drei Spalten der Arbeitsmappe gehören dem Leser: „Ihre Entscheidung", „Stand im Vertrieb" und
„Ihre Notiz". Zwei davon haben eine Entsprechung in der Datenbank (`review_decisions`,
`sales_outcomes`), die dritte hatte keine. Gefüllt wurden alle drei nur über die Befehlszeile
(`scanner entscheiden`, `scanner vertrieb`) — die Notiz überhaupt nicht.

Der Bericht wird bei jedem Lauf vollständig neu aus der Datenbank erzeugt. Was nur in der Datei
stand, war damit beim nächsten Lauf weg. Die alte Datei blieb zwar liegen (es wird nie etwas
überschrieben), aber die Arbeit wanderte nicht mit.

Erschwerend: Die beiden Befehle verlangen die `assessments.id`, und die stand in keiner Spalte der
Arbeitsmappe. Der Ablauf `einrichten` warnt deshalb ausdrücklich davor, sie dem Betreiber
vorzuführen — wer den Rang eintippt, entscheidet über einen fremden Fund, ohne Fehlermeldung. Der
dokumentierte Weg war praktisch unbenutzbar, der benutzbare Weg verlor die Daten.

## Entscheidung

**Der Bericht liest die zuletzt erzeugte Arbeitsmappe, bevor er die neue schreibt.**

1. **Die Zuordnung läuft über die `findings.id`, nicht über die `assessments.id`.** Ein Fund ist
   unveränderlich (ADR-0003); eine Bewertung entsteht bei jeder Prompt-Änderung neu. Nach der
   Neubewertung aus ADR-0027 hätte eine Zuordnung über die Bewertungsnummer sämtliche Eintragungen
   verloren — genau in dem Moment, in dem der Bestand am wertvollsten ist. Die Datenbankabfrage des
   Berichts löst Entscheidungen ohnehin schon je Fund auf, nicht je Bewertung; die Übernahme folgt
   dieser Linie.

2. **Die Arbeitsmappe trägt dafür eine Spalte „Fund-Nr."** als letzte Spalte, mit dem Hinweis, sie
   nicht zu verändern. Eine unsichtbare Zuordnung über ein verstecktes Blatt wäre aufgeräumter und
   im Fehlerfall nicht nachvollziehbar; eine sichtbare Spalte lässt sich prüfen, und die vorhandene
   Spaltensuche über den Kopftext (`_spalten_nach_kopf`) trägt sie ohne neue Mechanik. Sortieren
   und Filtern schaden nicht — die Nummer wandert mit ihrer Zeile.

3. **Die Notiz bekommt eine eigene, anhängende Tabelle `report_notizen`.** Kein Feld an
   `assessments`: das wäre eine Änderung an einer Zeile, die nie geändert werden darf. Der aktuelle
   Stand ist die neueste Zeile je Fund, wie bei `company_status` und `company_facts` auch.

4. **Geschrieben wird nur, was sich geändert hat.** Ohne diesen Vergleich hinge nach zwanzig Läufen
   an jedem Fund zwanzigmal dieselbe Entscheidung. Das wäre nicht nur Ballast: `review_decisions`
   ist die Datengrundlage, an der die Score-Gewichte später geeicht werden sollen (ADR-0012), und
   eine zwanzigfach gezählte Entscheidung verfälscht diese Eichung.

5. **Die Übernahme ist Teil von `report` und läuft ohne Zutun.** Sie kostet nichts — sie liest eine
   Datei und schreibt in SQLite, kein Modellaufruf ist beteiligt. Ein eigener Befehl, den man
   vergessen kann, hätte den Zweck verfehlt.

6. **Eine unlesbare Vormappe hält den Lauf nicht auf.** Fehlt die Spalte, ist die Datei beschädigt
   oder stammt aus einer älteren Fassung, wird die Übernahme mit einer Meldung übersprungen und der
   Bericht trotzdem geschrieben. Ein Lauf, der an der Datei der Vorwoche scheitert, kostet mehr als
   er schützt (ADR-0018).

## Konsequenzen

**Positiv:**

- Eintragungen überleben den Wochenlauf und stehen in der neuen Mappe wieder in der richtigen
  Zeile — auch dann, wenn der Fund zwischenzeitlich neu bewertet wurde oder seinen Rang gewechselt
  hat.
- Die Notiz ist zum ersten Mal überhaupt dauerhaft. Bisher ging sie in jedem Fall verloren.
- Der Betreiber braucht die Befehlszeile für Entscheidung und Vertriebsstand nicht mehr. Beide
  Befehle bleiben unverändert bestehen, sie sind jetzt aber der Sonderweg statt des einzigen Wegs.
- Die Übernahme schreibt durch dieselben Funktionen wie die Befehle (`entscheiden`,
  `vertriebsergebnis`), es gibt also weiterhin genau eine Tür in `review_decisions`.

**Negativ / Tradeoff:**

- Eine Spalte mehr in einer schon breiten Arbeitsmappe.
- Wer die Spalte „Fund-Nr." löscht oder überschreibt, verliert die Übernahme für die betroffenen
  Zeilen. Die Mappe sagt das am Spaltenkopf, verhindern kann sie es nicht.
- Übernommen wird ausschließlich aus der **zuletzt geschriebenen** Mappe. Wer in einer drei Wochen
  alten Datei nachträgt, während neuere existieren, wird nicht gelesen.
- Die Spalte „Person gesucht?" ist bewusst **nicht** Teil der Übernahme. Ihr Zustand wird aus dem
  Vorhandensein eines Namens abgeleitet; ein gespeicherter Haken wäre eine zweite Wahrheit über
  denselben Sachverhalt. Ein Haken ohne anschließenden Abruf bleibt damit folgenlos.

Folge-Aufgaben: Schema-Version 9 auf 10 mit Migration; `CLAUDE.md`-Tabelle ergänzen;
`docs/kunde/UEBERGABE.md` um den Abschnitt zur Arbeit in der Datei erweitern.

## Alternativen erwogen

- **Die vorherige Datei fortschreiben statt neu erzeugen.** Also die alte Mappe öffnen, Zeilen
  ergänzen und speichern — so arbeitet `ansprechpartner --aus-excel` heute. Verworfen: Rangfolge,
  Bewertung und Aufhänger ändern sich bei jedem Lauf, die Mappe müsste also ohnehin größtenteils
  neu geschrieben werden. Und es gäbe nur noch **eine** Datei; die Nachvollziehbarkeit, welcher
  Bericht wann welchen Stand hatte, wäre dahin.
- **Zuordnung über den Firmennamen.** Verworfen: Eine Firma kann in einem Bericht mehrfach
  vorkommen — je Fund einmal. Die Notiz zu einem Führungswechsel landete dann womöglich an einer
  Meldung über den Tarifabschluss derselben Firma.
- **Zuordnung über den Rang.** Verworfen: Der Rang ist eine Sortiernummer und ändert sich jede
  Woche. Genau dieser Fehler ist im Ablauf `einrichten` bereits als Falle beschrieben.
- **Die Notiz in `sales_outcomes.notiz` ablegen.** Verworfen: Dieses Feld setzt einen
  Vertriebsstatus voraus. Eine Notiz ohne Vertriebsvorgang hätte einen erfunden.

## Bezug

- Verwandte ADRs: ADR-0013 (Review-Entscheidung mitschreiben — die Tür dorthin bleibt eine),
  ADR-0014 (Excel als Ausgabeformat), ADR-0003 (anhängend speichern), ADR-0012 (Eichung der
  Gewichte, deren Datengrundlage hier geschützt wird), ADR-0018 (Fehler isolieren)
- Entscheidung: der Auftraggeber, 25.08.2026 („der alte Stand sollte wieder mit eingelesen werden
  jedes Mal, damit alle veränderten Zeilen und Spalten beim nächsten Scan wieder da sind in der
  richtigen Reihe")
- Code: `scanner/uebernahme.py`, `scanner/report.py`, `scanner/excel.py`, `scanner/db.py`
