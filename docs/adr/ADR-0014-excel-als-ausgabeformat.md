# ADR-0014 — Excel als Ausgabeformat, vier Blätter

- Status: Akzeptiert
- Datum: 2026-08-05
- Bezug: Entscheidung der Auftraggeber 05.08.2026; ersetzt das Markdown-Format aus ADR-0008;
  Inhalte aus ADR-0012 (Score) und ADR-0013 (Abschnitte)

## Kontext

**Im Klartext: Der Lauf schreibt eine Excel-Datei. Ein Vertriebler arbeitet mit Listen — er will
sortieren, filtern, Spalten ausblenden und eigene Notizen danebenschreiben. Das kann eine
Textdatei nicht.**

Die erste Fassung sah eine Markdown-Datei vor (ein Textformat mit einfacher Auszeichnung). Für
Entwickler ist das bequem, für den Empfänger nicht. Der Bericht geht an ein
Business-Development-Team, das mit Kandidatenlisten arbeitet.

Drei Gründe sprechen für Excel:

**Erstens Bedienbarkeit.** Sortieren, filtern, Zeilen abhaken, Notizen in eine freie Spalte
schreiben — alles, was mit einer Kandidatenliste tatsächlich passiert, geht in einer Tabelle und in
Fließtext nicht.

**Zweitens die Brücke zum CRM.** HubSpot, das der Kunde nutzt, importiert Excel und CSV. Die
CRM-Übergabe, die in der Spezifikation Phase 3 ist (Abschnitt 9.6), wird damit ein Dateiimport statt
einer Programmieraufgabe. Ohne dass wir dafür etwas bauen.

**Drittens die Demonstration.** Eine Tabelle mit fünfzehn Zeilen, in der der Kunde selbst
herumfiltern kann, wirkt fertiger als ein Textdokument — und sie lädt zum Ausprobieren ein, was bei
einer Demonstration das Ziel ist.

Der Speicher bleibt davon unberührt: SQLite ist die Wahrheit (ADR-0003), Excel ist die Ausgabe. Die
Datei lässt sich jederzeit neu erzeugen und ist kein Zustand, der gepflegt werden müsste.

## Entscheidung

1. **Ausgabe ist `berichte/JJJJ-MM-TT.xlsx`**, erzeugt mit `openpyxl`. Keine Markdown-Datei, kein
   PDF, kein HTML (Vorgabe des Erstellers).

2. **Vier Blätter**, je Zweck eines:

   | Blatt | Inhalt |
   |---|---|
   | **Kandidaten** | Standardmäßig die zehn höchsten Scores; neue und bekannte über `neu` |
   | **Ausgeschlossen** | Name, Ausschlussgrund, Nummer — das Ventil aus ADR-0013 |
   | **Zurückgestellt** | Fälle, bei denen das Belegzitat nicht im Quelltext stand (ADR-0004) |
   | **Messung** | Eval-Zahlen, Prompt-Prüfsumme, Modell, Laufdatum, Kosten, Eichungs-Status |

3. **Spalten im Blatt Kandidaten:** Nummer (`assessments.id`), neu, Firma, Kategorie, Anlass, Score,
   Passung, Signalstärke, Dringlichkeit, Begründung, Belegzitat, Quell-Link, Gesprächsaufhänger,
   Ansprechpartner, Rolle, sensibel, Reviewstatus, Vertriebsstatus, **Notiz** (leer, für den
   Vertrieb).

   Die drei Einzelwerte neben dem Score stehen dort, weil ADR-0012 Nachvollziehbarkeit statt
   magischer Zahl verlangt. Die leere Notiz-Spalte ist Absicht: Sie signalisiert, dass die Datei zum
   Bearbeiten gedacht ist.

4. **Das Blatt Messung ist das, was die Demonstration trägt.** Es beantwortet „woher weiß ich, dass
   das stimmt", ohne dass jemand fragen muss: gemessene Treffergenauigkeit und Vollständigkeit,
   welche Prompt-Fassung und welches Modell gelaufen sind, was der Lauf gekostet hat, und ob die
   Score-Gewichte geeicht sind.

5. **Alle vier Blätter existieren immer**, auch wenn eines leer ist. Ein fehlendes Blatt wäre nicht
   von einem leeren zu unterscheiden.

6. **Kein Rechenblatt, keine Formeln, keine Diagramme.** Reine Werte. Formeln würden beim Öffnen neu
   rechnen und könnten von der Datenbank abweichen — dann gäbe es zwei Wahrheiten.

7. **Gesprächsaufhänger werden je Assessment und Prompt-Prüfsumme gespeichert.** Ein unveränderter
   erneuter Export verwendet denselben Text und löst keinen weiteren Modellaufruf aus.

8. **Ein fachliches Ereignis belegt höchstens einen Rangplatz.** Melden zwei Quellen denselben
   Vorgang, gewinnt die höher bewertete Zeile. Ohne Ereigniszuordnung gilt als vorsichtiger
   Rückfall höchstens eine Zeile je Firma; unbekannte Firmen bleiben je Fund prüfbar.

## Konsequenzen

**Positiv:**

- Der Empfänger kann sofort damit arbeiten, ohne etwas umzuwandeln.
- Der Weg ins CRM ist ein Import, keine Entwicklung.
- Die Notiz-Spalte lädt zur Rückmeldung ein — und Rückmeldung ist der Rohstoff für die Eichung
  (ADR-0012) und für das wachsende Eval-Set (ADR-0006).
- Das Messungs-Blatt macht die Nachvollziehbarkeit sichtbar, statt sie nur in der Datenbank zu haben.

**Negativ / Tradeoff:**

- Eine Abhängigkeit mehr (`openpyxl`). Etablierte Bibliothek, aktiv gepflegt, vertretbar.
- Excel-Dateien sind nicht mit `diff` vergleichbar. Wer zwei Wochen vergleichen will, muss in die
  Datenbank schauen — das geht, ist aber ein Zwischenschritt.
- Wenn jemand die Datei bearbeitet und speichert, weichen seine Notizen und die Datenbank
  auseinander. **Deshalb ist die Datei ausdrücklich Ausgabe, nicht Eingabe:** Rückmeldungen kommen
  über den Befehl aus ADR-0013, nicht durch Zurückschicken der Datei.

Folge-Aufgaben: `openpyxl` als Abhängigkeit; `scanner/report.py` schreibt die vier Blätter;
`berichte/` in `.gitignore` (enthält Kunden- und Personendaten); im Kundengespräch klären, ob
zusätzlich CSV gewünscht ist.

## Alternativen erwogen

- **Markdown** (ursprüngliche Fassung) — verworfen. Für den Empfänger unbrauchbar, nicht sortierbar,
  nicht filterbar, kein CRM-Import.
- **CSV** — verworfen als Hauptformat. Kann keine mehreren Blätter, keine Spaltenbreiten, keine
  Formatierung. Bleibt als Zusatzformat möglich, wenn der Kunde es für den Import braucht.
- **PDF** — verworfen. HDS-Regel, und ein PDF ist nicht bearbeitbar.
- **Webansicht** — verworfen. Braucht Server, Anmeldung, laufende Kosten und einen weiteren
  Auftragsverarbeitungsvertrag. Für einen Nutzer, der einmal die Woche eine Liste ansieht, ist die
  Liste die bessere Oberfläche.

## Bezug

- Verwandte ADRs: ADR-0008 (Ausgabe und Aufhänger), ADR-0012 (Score-Spalten),
  ADR-0013 (Abschnitte und Rückmeldung), ADR-0003 (Speicher bleibt SQLite)
- Quelle: Kundendokument Agent-Farm, Abschnitt 9.6 (CRM-Übergabe)
- Code: `scanner/report.py`
