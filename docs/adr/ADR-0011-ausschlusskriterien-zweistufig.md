# ADR-0011 — Ausschlusskriterien zweistufig: kategorieunabhängig vorher, kategorieabhängig nachher

- Status: Akzeptiert, **Prüfort von Gruppe A geändert durch ADR-0016 (06.08.2026)**;
  **Mitarbeiterzahl aus Gruppe A entfernt am 09.08.2026 (siehe Nachtrag unten)**
- **Die Zweiteilung bleibt richtig und unverändert — nur der Ort ändert sich.** Gruppe A wurde in
  der Stufe `screen` geprüft; diese Stufe entfällt. Was hart entscheidbar ist (Börsennotierung,
  Finanzbranche, teilweise Private Equity), prüft jetzt `scanner/rules.py` **ohne Modell**. Der
  Rest von Gruppe A (Hauptsitz, Größenklasse, Eigentümerstruktur) wandert in eigene Felder des
  Antwortformats von `classify`. **Gruppe B ist unberührt:** Das kategorieabhängige
  Insolvenz-Kriterium wird weiterhin erst nach der Bewertung geprüft, als reine Feldlogik.
- Datum: 2026-08-05
- Bezug: behebt einen Reihenfolgefehler in ADR-0001 und ADR-0005; Quelle: Kundendokument Agent-Farm,
  Abschnitt 8.1

## Kontext

**Im Klartext: Ein Teil der Ausschlussgründe lässt sich erst beurteilen, wenn man weiß, um welche
Art von Fall es geht. Prüft man sie zu früh, wirft man genau die Fälle weg, die man sucht.**

Die bisherige Verarbeitung prüft alle Ausschlusskriterien in der Stufe `screen`, also **vor** der
inhaltlichen Bewertung. Das ist für die meisten Kriterien richtig und billig.

Für eines ist es falsch. Der Kunde schreibt in Abschnitt 8.1 wörtlich:

> *„Fehlende finanzielle Grundgesundheit, das heißt ein laufendes Regelinsolvenzverfahren ohne
> Sanierungsplan. **Ausnahme: Bei Agent-3-Kandidaten (Recovery Scanner) ist eine Unternehmenskrise
> gerade das relevante Signal und führt nicht automatisch zum Ausschluss**, wird aber als sensibel
> markiert."*

Damit hängt dieses Ausschlusskriterium von der Kategorie ab. Unsere Stufe `screen` kennt die
Kategorie zu diesem Zeitpunkt aber noch gar nicht — sie läuft vor `classify`. Sie würde
Krisenkandidaten aussortieren, bevor irgendjemand feststellen kann, dass die Krise genau das gesuchte
Signal ist.

In der Plan-Datei stand bereits „unsicher geht weiter". Das mildert den Fehler, behebt ihn aber
nicht: Es macht das richtige Verhalten vom Zufall abhängig statt von der Absicht.

Ein zweiter Punkt aus derselben Passage: Ausschlüsse gelten *„sofern sie nicht ausdrücklich über die
Review-Warteschlange freigegeben werden"*. Ein Ausschluss ist also nie endgültig, sondern eine
Vorentscheidung mit menschlichem Ventil (siehe ADR-0013).

## Entscheidung

Die Ausschlusskriterien werden in zwei Gruppen geteilt und an zwei verschiedenen Stellen geprüft.

**Gruppe A — kategorieunabhängig, geprüft in `screen` (vor der Bewertung):**

- Hauptsitz nicht Deutschland
- Mitarbeiterzahl außerhalb 100 bis 50.000
- Börsennotierung
- Private-Equity-Eigentümerschaft
- Finanzdienstleistungsbranche

Diese Merkmale hängen am Unternehmen, nicht am Ereignis. Sie sind unabhängig davon richtig oder
falsch, welche Kategorie der Fall später bekommt.

**Gruppe B — kategorieabhängig, geprüft nach `classify`:**

- Fehlende finanzielle Grundgesundheit (laufendes Regelinsolvenzverfahren ohne Sanierungsplan) —
  **greift nicht, wenn die Kategorie KRISE ist.** In diesem Fall wird der Kandidat stattdessen mit
  `sensibel = true` markiert, wie vom Kunden gefordert.

**Zusätzlich:** Kein Ausschluss löscht etwas. Ausgeschlossene Kandidaten werden mit Grund in
`assessments` gespeichert und erscheinen im Bericht in einem eigenen kurzen Abschnitt (ADR-0013).

## Konsequenzen

**Positiv:**

- Krisenkandidaten überleben den Vorfilter. Ohne diese Trennung wäre eine ganze Kategorie strukturell
  unerreichbar gewesen — und zwar unbemerkt, weil ein zu scharfer Vorfilter keine Fehlermeldung
  erzeugt, sondern nur weniger Ergebnisse.
- Die teure Bewertung läuft weiterhin nur auf dem, was Gruppe A überstanden hat. Der Kostenvorteil
  des Vorfilters bleibt fast vollständig erhalten, weil Gruppe A die große Mehrheit der Ausschlüsse
  trägt.
- Die Aufteilung macht sichtbar, warum ein Kriterium wo steht. Wer später ein neues Kriterium
  ergänzt, muss sich entscheiden — und diese Entscheidung ist die richtige Frage.

**Negativ / Tradeoff:**

- Ein Kandidat mit laufendem Insolvenzverfahren, der am Ende nicht KRISE ist, durchläuft die teure
  Bewertung umsonst. Das ist der Preis und er ist gering: Diese Konstellation ist selten, und die
  Bewertung kostet Bruchteile eines Cents.
- Zwei Prüforte statt einem. Die Gefahr, dass jemand später ein kategorieabhängiges Kriterium
  versehentlich nach Gruppe A schreibt, bleibt bestehen — deshalb steht die Begründung hier und in
  einem Kommentar an beiden Codestellen.

Umsetzungsstand 06.08.2026: Gruppe A läuft deterministisch in `scanner/rules.py`. Gruppe B wird nach
der strukturierten Bewertung in `scanner/classify.py` deterministisch angewendet; `sensibel` liegt
in `assessments`. Die Klassifikation kann einen Fall also nicht mehr trotz erkanntem harten
Zielgruppenausschluss als Top-Lead ausgeben.

## Nachtrag 09.08.2026 — die Mitarbeiterzahl verlässt Gruppe A

**Klartext: Ein Unternehmen fliegt nicht mehr raus, weil es zu klein oder zu groß ist. Es rankt
stattdessen niedriger.** Entscheidung der Auftraggeber vom 08.08.2026, wörtlich: *„das mit der
Mitarbeiterzahl, nee, nicht hart rausfliegen"*.

**Warum das eine Korrektur ist und keine Lockerung:** Der Kunde führt die Mitarbeiterzahl in
Abschnitt **8.2** seiner Spezifikation — das ist die Liste der **Fit-Kriterien**. In Abschnitt
**8.1**, der Liste der **K.O.-Kriterien**, steht sie nicht. Der harte Ausschluss war eine
Abweichung von der Spezifikation, die nie als Entscheidung festgehalten wurde; sie fiel beim
Abgleich am 08.08.2026 auf ((interne Recherche, nicht Teil dieser Ablage)).

Gruppe A besteht damit nur noch aus den vier Kriterien, die 8.1 tatsächlich nennt: Hauptsitz
außerhalb Deutschlands, Private Equity, Börsennotierung, Finanzdienstleistungsbranche.

Die Mitarbeiterzahl wirkt ab jetzt über `mitarbeiterzahl_fit` in die Zielgruppen-Passung
(`config/scoring.yaml`, Abschnitt `fit_abbildung`): Werte innerhalb des Korridors 100 bis 50.000
bekommen 1.0, die Ränder 0.2.

**Wie stark das wirkt — nachgerechnet, nicht geschätzt.** Eine erste Fassung dieses Nachtrags
behauptete, ein Unternehmen außerhalb des Korridors lande „hinter jedem Kandidaten im
Zielkorridor". Das ist **falsch** und wurde am 09.08.2026 durch eine Gegenprüfung widerlegt: Das
Kriterium trägt 0,15 innerhalb der Passung, die Passung wiederum 0,4 des Gesamt-Scores — der
maximale Unterschied beträgt damit **0,048 Punkte**. Eine Firma mit 80 Beschäftigten, die sonst
ideal passt, rankt weiterhin vor einer Korridor-Firma mit schwacher Passung.

Das ist die logische Folge von „Gewicht statt Ausschluss" und kein Fehler — aber es ist eine
andere Wirkung, als der Satz „rankt niedriger" nahelegt. Wer die Größe härter gewichtet sehen
will, erhöht `fit_kriterien.mitarbeiterzahl.gewicht` und senkt ein anderes (die Summe muss 1.0
bleiben). Das ist eine kaufmännische Entscheidung und gehört der Auftraggeber vorgelegt, nicht still
nachgezogen.

**Folge, ehrlich benannt:** Es kommen mehr Kandidaten in die Liste, darunter Firmen, die der Kunde
am Ende nicht will. Der Preis dafür ist eine längere Liste; der Gewinn ist, dass ein knapp
verfehlter Korridor (etwa 95 Beschäftigte, laut Modellschätzung) keinen guten Fall mehr
lautlos verschwinden lässt. Rückgängig zu machen wäre der Schritt durch Wiedereinsetzen der zwei
Zeilen in `_zielgruppen_ausschluss`.

## Alternativen erwogen

- **Alle Ausschlusskriterien nach `classify`** — verworfen. Dann läuft die teure Bewertung auf jedem
  Rohfund, auch auf denen aus der falschen Branche oder Größenklasse. Das ist die Mehrheit.
- **Alle Ausschlusskriterien vor `classify`, KRISE-Ausnahme ignorieren** — verworfen. Widerspricht der
  Spezifikation und macht eine der drei Kategorien unerreichbar.
- **`screen` schätzt die Kategorie vorab mit** — verworfen. Dann macht der billige Vorfilter genau die
  Unterscheidung, für die das stärkere Modell zuständig ist. Fehler dort sind unsichtbar und
  endgültig.

## Bezug

- Verwandte ADRs: ADR-0001 (Stufen), ADR-0003 (Schema), ADR-0005 (Kaskade), ADR-0013 (Ventil)
- Quelle: Kundendokument Agent-Farm, Abschnitt 8.1
- Code: `scanner/rules.py`, `scanner/classify.py`
