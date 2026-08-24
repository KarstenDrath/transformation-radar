# ADR-0004 — Nachvollziehbarkeit: Prompt-Prüfsumme, Belegzitat, erzwungenes Ausgabeformat

- Status: Akzeptiert
- Datum: 2026-08-05
- Bezug: erfüllt die Kundenforderung "keine Blackbox-Entscheidungen"; baut auf ADR-0001 und ADR-0003

## Kontext

**Im Klartext: Jede Entscheidung des Systems muss auch in einem halben Jahr noch erklärbar sein —
welches Modell, welcher Prompt-Text, welche Quelle, und welcher Satz genau die Einordnung begründet
hat. Ohne diese vier Angaben ist eine Bewertung nach wenigen Wochen nicht mehr nachvollziehbar.**

Der Kunde fordert das ausdrücklich. Es ist aber nicht nur eine Kundenanforderung, sondern die
Voraussetzung dafür, das System überhaupt verbessern zu können: Wenn nicht feststeht, welcher
Prompt-Text eine Entscheidung erzeugt hat, lässt sich auch nicht sagen, ob eine Änderung geholfen hat.

Ein zweites Problem kommt dazu. Eine Sprach-KI kann eine Begründung schreiben, die überzeugend
klingt, aber im Quelltext gar nicht steht. Bei einer Zusammenfassung fällt das kaum auf. Bei einem
System, das aufgrund dieser Begründung eine Firma als Geschäftsanbahnung vorschlägt, ist es der
teuerste denkbare Fehler — der Berater ruft an und beruft sich auf etwas, das nie gesagt wurde.

## Entscheidung

Vier Festlegungen, die zusammen greifen.

1. **Prompt-Fassung als Prüfsumme, nicht als Versionsnummer.** Der Prompt liegt als Datei im Repo
   (`prompts/classify_v1.md`). In der Datenbank steht Dateiname plus die ersten acht Zeichen der
   SHA-256-Prüfsumme des Inhalts, etwa `classify_v1@3f9a2c81`. Eine Versionsnummer von Hand
   hochzuzählen vergisst man; eine Prüfsumme kann man nicht vergessen. Jede Entscheidung lässt
   sich damit auf den exakt wirksamen Text zurückführen, auch nach zwanzig Änderungen.

2. **Das Ausgabeformat wird von der Schnittstelle erzwungen, nicht erbeten.** Die Bewertungsstufe
   nutzt strukturierte Ausgaben (`output_config.format` mit JSON-Schema). Das Modell kann formal
   nichts anderes zurückgeben als die vereinbarten Felder. Damit entfällt der ganze frühere
   Behelfsbau aus Textmustern, Abbruchzeichen und Wiederholschleifen beim Auswerten.

   Pflichtfelder: `ergebnis` (zielsignal / kein_zielsignal), `kategorie` (ERFOLG / ANBAHNUNG / KRISE /
   keine), `konfidenz` (0 bis 1), `begruendung` (Fließtext), `belegzitat` (wörtlich).

3. **Das Belegzitat wird maschinell gegengeprüft.** Das Modell muss den Satz wörtlich nennen, der
   seine Einordnung trägt. Der Code prüft danach, ob dieser Satz tatsächlich im gespeicherten
   Rohtext vorkommt (nach Normalisierung von Leerzeichen). Kommt er nicht vor, ist die Begründung
   erfunden: der Kandidat wird zurückgestellt und im Bericht gesondert ausgewiesen, nicht still
   übernommen.

   Das ist eine mechanische, deterministische Prüfung — kein zweites Modell, das man auch wieder
   glauben müsste. Sie prüft die stärkere Eigenschaft als eine URL-Lebendprüfung: nicht "gibt es
   die Seite", sondern "steht das dort wirklich".

4. **Ablehnungen werden gespeichert wie Treffer.** Gleiche Tabelle, gleiche Pflichtfelder. Für die
   Demonstration sind sie das wertvollere Material, weil sie belegen, dass das Kernkriterium greift
   und nicht einfach alles durchwinkt.

## Konsequenzen

**Positiv:**

- Jede Entscheidung ist auf vier Achsen rekonstruierbar: Modell, Prompt-Text, Quelle, Belegsatz.
- Erfundene Begründungen werden mechanisch gefiltert, nicht durch Vertrauen.
- Der Vergleich zweier Prompt-Fassungen wird zu einer Datenbankabfrage.
- Die Ablehnungen bilden die überzeugendste Hälfte der Kundendemonstration.

**Negativ / Tradeoff:**

- Das Belegzitat kostet Ausgabe-Token bei jeder Bewertung. Bei den Mengen hier (unter hundert
  Bewertungen je Woche) ist das im Cent-Bereich.
- Die wörtliche Prüfung schlägt auch fehl, wenn das Modell korrekt, aber sinngemäß zitiert
  (Umformulierung, Kürzung). Deshalb wird nicht verworfen, sondern zurückgestellt — ein
  ausgewiesener Zweifelsfall, kein stiller Ausschluss. Wie oft das auftritt, wird beim ersten
  Eval-Lauf gemessen; bei zu vielen Fehlalarmen wird die Prüfung gelockert, nicht abgeschafft.
- Prompt-Änderungen wirken erst nach erneutem Lauf. Alte Bewertungen behalten ihre alte
  Prompt-Prüfsumme — das ist gewollt, sonst wäre die Historie wertlos.

Folge-Aufgaben: Prüfsummen-Bildung in `scanner/claude.py`; Belegzitat-Prüfung als eigene, testbare
Funktion; Bericht weist zurückgestellte Fälle gesondert aus.

## Alternativen erwogen

- **Fortlaufende Versionsnummer im Prompt-Kopf** — verworfen. Wird beim schnellen Ändern vergessen,
  und dann zeigt die Datenbank eine Version, die nie so gelaufen ist. Das ist schlimmer als keine
  Angabe, weil es falsche Sicherheit erzeugt.
- **Zweites Modell prüft die Begründung** — verworfen für v1. Kostet doppelt und ersetzt eine
  ungeprüfte Behauptung durch eine zweite. Die Zeichenkettenprüfung ist billiger und härter.
- **URL-Lebendprüfung per HTTP-Abfrage** — verworfen. Die Websuche liefert echte Indextreffer, keine
  erfundenen Links (ADR-0002). Die Prüfung würde also etwas absichern, das kein Risiko ist, und das
  eigentliche Risiko — falsch zugeordnete Aussagen — ungeprüft lassen.
- **Freitext-Antwort selbst auswerten** — verworfen. Strukturierte Ausgaben sind seit 2025 der
  vorgesehene Weg; eigene Auswertung von Freitext ist Eigenbau gegen eine vorhandene
  Schnittstellen-Funktion.

## Bezug

- Verwandte ADRs: ADR-0001, ADR-0003 (Schema), ADR-0005 (Modelle), ADR-0006 (Eval-Set)
- Quellen: Claude-API-Referenz zu strukturierten Ausgaben (`output_config.format`)
- Code: `prompts/`, `scanner/claude.py`, `scanner/classify.py`
