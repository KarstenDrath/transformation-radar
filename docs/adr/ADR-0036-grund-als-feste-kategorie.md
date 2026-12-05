# ADR-0036 — Der Grund einer Entscheidung wird als feste Kategorie erfasst

- Status: Akzeptiert
- Datum: 2026-12-05
- Bezug: ergänzt ADR-0013 (Review-Entscheidung) und ADR-0028 (Übernahme aus der Excel);
  schützt die Eichgrundlage aus ADR-0012; Liste `config/ablehnungsgruende.yaml`;
  Code `scanner/gruende.py`, `scanner/uebernahme.py`, `scanner/report.py`, `scanner/excel.py`

## Kontext

**Im Klartext: Die Mappe hält fest, *dass* ein Fall abgelehnt wurde, aber nicht in zählbarer
Form, *warum*. Der Grund steht als freier Text in „Ihre Notiz“, und dort heißt derselbe Grund
jedes Mal ein wenig anders.**

Stand 05.12.2026: 81 Entscheidungen (69 abgelehnt, 12 freigegeben), 68 der Ablehnungen mit einer
Notiz. Die Notizen nennen wenige Gründe immer wieder, nur in unterschiedlicher Schreibweise:
„zu klein“ (25), „Umfirmierung“ / „Registereintrag“ / „nur Registereintrag“ (13), „Insolvenz“
und einmal „nsolvenz“ (7). ADR-0035 hat aus 48 dieser Entscheidungen eine Regel gemacht, und
dafür musste jede Notiz von Hand gelesen werden. Das Feld `review_decisions.begruendung` hilft
nicht weiter: Bei jeder Entscheidung aus der Mappe steht dort derselbe Platzhalter „aus der
Excel-Datei übernommen“.

Die Anregung kam als Entwurf vom 04.12.2026 („Idee Entscheidung mit Grund-Kategorie“). Der
Entwurf ging davon aus, „Ihre Entscheidung“ habe noch keine festen Werte. Die hat sie aber seit
ADR-0028. Seine Kategorien („kein Kontakt“, „falscher Zeitpunkt“) passen nicht zu den Gründen,
die tatsächlich in den Notizen stehen.

## Entscheidung

1. **Neue Spalte „Grund“ direkt neben „Ihre Entscheidung“**, mit Auswahlmenü. Freier Text
   bleibt in „Ihre Notiz“. Eine zweite Freitextspalte gibt es nicht.
2. **Die Liste steht in `config/ablehnungsgruende.yaml`.** Sie ist aus den 68 Ablehnungsnotizen
   abgeleitet und nicht ausgedacht: zu klein, nur Formalie, Insolvenz, nur Personalwechsel,
   kein echter Anlass, schon vorbei, Verkauf oder Finanzvorgang, Zielgruppe ausgeschlossen,
   dazu „bereits Kunde“ (dem Radar bisher ganz unbekannt) und „Sonstiges“. In der Datenbank
   steht ein fester Schlüssel, in der Mappe der lesbare Text. Ein Grund lässt sich deshalb
   umbenennen oder stilllegen (`aktiv: false`), ohne dass Gespeichertes seine Bedeutung
   verliert.
3. **Eigene Tabelle `review_gruende`, keine neue Zeile in `review_decisions`.** Wer den Grund
   nach der Entscheidung wählt oder korrigiert, würde sonst eine zweite Entscheidung erzeugen.
   Dieselbe Ablehnung zählte dann doppelt, und genau davor warnt Projektregel 6. Wie bei den
   Notizen hängt die Tabelle am Fund und nimmt nur neue Zeilen auf; eine geleerte Zelle wird
   als „geleert“ festgehalten.
4. **Ein Wert außerhalb der Liste wird gemeldet, nicht gespeichert.** Groß- und Kleinschreibung
   und Leerzeichen zählen nicht, damit ein von Hand getippter Grund trotzdem erkannt wird.
5. **Im Blatt „Aussortiert“ steht der Grund** statt des Platzhalters, also zum Beispiel
   „Von Hand abgelehnt: nur Formalie“.

## Konsequenzen

**Positiv:**

- Die Ablehnungsgründe lassen sich zählen, ohne dass jemand die Notizen liest. Häufen sich
  „zu klein“ oder „nur Formalie“, zeigt das eine Lücke in ADR-0034 oder ADR-0035, die sich
  gezielt messen lässt.
- Keine Modellkosten: reine Datenbankarbeit beim Lesen der Mappe.
- Die Eichgrundlage aus ADR-0012 bleibt unverfälscht.

**Negativ / Tradeoff:**

- Eine abgelehnte Zeile verlässt die Liste mit dem nächsten Bericht. Ihr Grund muss also in
  derselben Sitzung eingetragen werden wie die Ablehnung; danach steht die Zeile nur noch im
  Blatt „Aussortiert“, das nicht zurückgelesen wird.
- Die 68 bisherigen Notizen bleiben Freitext. Eine Zuordnung zu den Kategorien wäre ein
  einmaliges Nachtragen, das hier nicht beschlossen ist.
- Excel begrenzt ein Auswahlmenü auf 255 Zeichen. Das Laden prüft deshalb die aktiven Texte
  gegen 250 Zeichen und lehnt eine längere Liste mit Hinweis auf die Datei ab.

Die Gründe fließen noch nicht in Bewertung oder Rangfolge ein. Wer das will, ändert einen
Anweisungstext oder eine Regel, und dafür gilt wie immer Regel 5: erst messen.

## Alternativen erwogen

- **Spalte `grund` in `review_decisions`** — verworfen: Ein nachgetragener Grund wäre eine
  neue Entscheidungszeile und würde doppelt zählen (Punkt 3).
- **Feste Werte für „Ihre Notiz“** — verworfen: Die Notiz trägt auch Zuständigkeit und
  Gesprächsstand („Uwe ==> Cornelia“), und dafür braucht es freien Text.
- **Die Kategorien aus dem Entwurf vom 04.12.2026** — verworfen: „kein Kontakt“ ist ein
  Vertriebsstand, „falscher Zeitpunkt“ deckt sich mit „zurückgestellt“, und die häufigsten
  tatsächlichen Gründe (Formalie, Insolvenz) fehlten.

## Bezug

- Verwandte ADRs: ADR-0012, ADR-0013, ADR-0028, ADR-0031, ADR-0034, ADR-0035
- Code: `scanner/gruende.py`, `scanner/uebernahme.py` (`_uebernimm_grund`),
  `scanner/db.py` (Schema 13), `tests/test_gruende.py`, `tests/test_uebernahme.py`
