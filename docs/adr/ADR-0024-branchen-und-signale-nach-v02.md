# ADR-0024 — Branchen und Signale nach Kundenspezifikation V0.2; das Ausschlusstor öffnet für alle Ergebnisse

- Status: Akzeptiert
- Datum: 2026-08-09
- Bezug: ändert ADR-0011 und ADR-0012 teilweise, ergänzt ADR-0021 und ADR-0023.
  Betroffen: `scanner/classify.py`, `config/scoring.yaml`, `config/branchen_ausschluss.yaml`,
  `prompts/classify_v1.md`, `scanner/report.py`

## Kontext

**Im Klartext: Der Kunde hat gesagt, welche Branchen er nicht will. Beim Einarbeiten haben wir
gemessen, dass unsere Maschine genau diese Firmen bisher mit der Bestnote bewertet hat — und
dass die Prüfung auf ausgeschlossene Firmen bei den meisten Funden gar nicht lief.**

Die funktionale Spezifikation wurde am 09.08.2026 überarbeitet. Der vollständige
maschinelle Vergleich beider Fassungen zeigt vier Änderungen: die Eingangssignale in
Abschnitt 5.2 sind von neun auf vier gekürzt und nach Wichtigkeit sortiert, aus Abschnitt 7
ist die Quellzeile für M&A-Datenbanken entfernt, und die Abschnitte 8.1 und 8.2 haben je
dreizehn Branchen bekommen — ungewollte und gewollte.

Beim Einarbeiten kamen zwei eigene Mängel ans Licht, beide auf Produktivdaten gemessen:

1. **Die Branchen-Bewertung drehte das Kundenurteil um.** Die alte Werteliste kannte sechs
   Branchen. `Decor Druck Leipzig GmbH` (klassische Druckerei, ausgeschlossen)
   bekam `branche_fit = 1.0`, den Höchstwert, weil eine Druckerei unter `industrie_produktion`
   fiel. `Hermann Vogt Bedachungen GmbH & Co. KG` (kleiner Handwerksbetrieb) ebenso. Acht der
   dreizehn Ausschlussbranchen landeten auf `handel_dienstleistung: 0.6` — über dem neutralen
   Standardwert 0.5 und damit als Bonus.
2. **Das Ausschlusstor lief nur bei Zielsignalen.** `_zielgruppen_ausschluss` wurde nur
   aufgerufen, wenn das inhaltliche Urteil `zielsignal` lautete. Gemessen: 7 Firmen mit 14
   Funden waren börsennotiert oder in der Hand eines Finanzinvestors und wurden nie geprüft,
   darunter der Volkswagen-Konzern und die Hypovereinsbank. In der gesamten Projektlaufzeit
   wurden 2 Funde ausgeschlossen, bei 64 Funden ohne Zielsignal. Bis ADR-0023 war das
   folgenlos, weil solche Funde aus dem Bericht verschwanden; seit ADR-0023 bleiben sie
   sichtbar — damit wurde aus einem Schönheitsfehler ein Mangel.

Zur Frage, wie stark einzelne Anlässe zu gewichten sind, wurde extern recherchiert. Die einzige
belastbare öffentliche Messung (UserGems, 4,2 Mio. Unternehmen und 2,28 Mio. Verkaufschancen)
reiht Firmenereignisse nach ihrer Wirkung auf die Entstehung von Verkaufschancen: Funding 71 %,
Layoffs 69 %, Hiring 68 %, Übernahme 64 %, Führungswechsel 63 %. Cognism stuft dieselben
öffentlichen Ereignisarten einheitlich als „Signal strength = Medium" ein. **Eine Studie, die
misst, welche Ereignisart zu einem Beratungs- oder Coaching-Mandat führt, existiert nicht** —
sechs Suchrichtungen, kein Treffer.

## Entscheidung

1. **Das Ausschlusstor prüft jedes bewertete Ergebnis**, nicht nur Zielsignale. Ausgenommen
   bleibt `zurueckgestellt`: Dort konnte das Belegzitat nicht im Quelltext gefunden werden,
   also sind auch die Firmenangaben derselben Antwort nicht belastbar genug für einen
   Ausschluss.
2. **Die Branchen-Werteliste wird von sechs auf neunzehn Werte umgebaut**, entlang der
   Abschnitte der amtlichen Klassifikation WZ 2008, wobei das verarbeitende Gewerbe aufgeteilt
   wird, weil es gewollte (Maschinenbau, Chemie, Pharma, Automotive) und ungewollte
   (Druckereien) Branchen zugleich enthält. Bewusst unter zwanzig Werten: Anthropic empfiehlt
   oberhalb dieser Größenordnung eine gestufte statt einer flachen Abfrage.
3. **Acht der dreizehn Ausschlussbranchen wirken hart, fünf über das Gewicht.** Fünf von
   den Einträgen der Spezifikation unterscheiden sich von einer *gewollten* Branche nur durch die
   Unternehmensgröße („kleine Bauunternehmen" gegen „Bau- und Infrastrukturkonzerne",
   „Einzelhandel" gegen „größere Handelsunternehmen", „Spedition" und „Taxi" gegen
   „Logistik-Konzerne"). Beide Seiten teilen denselben Wirtschaftszweig; eine Branchenliste
   kann sie prinzipiell nicht trennen. Diese Achse trägt `mitarbeiterzahl_fit` — die
   Kreuzklassifikation, die ISIC Rev. 4 für genau solche Fälle vorsieht.
4. **Die Anlassart-Faktoren folgen der Rangfolge der Spezifikation, mit schmaler Spreizung** (0,75 bis 1,0
   statt bisher 0,5 bis 1,0). Die Reihenfolge folgt seinem Urteil; die Messung begründet nur,
   warum die Abstände klein bleiben — sie zeigt alle Firmensignale im Mittelfeld.
5. **Keine Anlassart wird gelöscht.** `fusion` und `tarifvertrag` stehen nicht mehr auf
   der Liste, bleiben aber erhalten und rangieren hinter den vier genannten. Eine Löschung
   hätte 41 Prozent des bewerteten Bestands die Einordnung genommen, ohne belegten Gewinn.
6. **`verfall_tage` bleibt unverändert.** Beim Nachrechnen zeigte sich, dass die Frische
   bereits dominiert: Der Abklingfaktor überstreicht den vollen Bereich von 1,0 auf 0,0,
   die Anlassart nur 0,75 bis 1,0.

## Konsequenzen

**Positiv:**

- Ausgeschlossene Unternehmen erscheinen nicht mehr unmarkiert in der Arbeitsmappe des Kunden.
- Die Zielgruppen-Passung bildet erstmals ab, was der Kunde tatsächlich gesagt hat.
- Die Trennung bleibt gewahrt: Das Modell beobachtet die Branche, die Konfiguration bewertet
  sie. Wer eine Gewichtung ändern will, ändert eine Zeile in `config/scoring.yaml`.
- Zwei neue Tests sichern die Mechanik ab, einer davon gegen den stillen Ausfall, bei dem ein
  Branchenwert ohne Eintrag in der Bewertungstabelle unbemerkt auf den neutralen Wert fällt.

**Negativ / Tradeoff:**

- Die Prompt-Änderung verlangt nach Projektregel 5 einen Messlauf. **Der steht noch aus** —
  bis dahin ist belegt, dass die Mechanik greift, nicht, wie zuverlässig das Modell neunzehn
  Branchen trifft.
- Alle Zahlen in `branche_fit` und `anlassart_faktor` sind weiterhin geschätzt, nicht geeicht
  (ADR-0012). Abschnitt 13 der Spezifikation nennt die Branchenabgrenzung selbst „vor der
  Umsetzung mit dem Vertrieb zu kalibrieren".
- Die Anlassart bleibt an fünf Orten unabhängig gepflegt. Ein fehlender Schlüssel in
  `config/scoring.yaml` löst weiterhin keinen Fehler aus, sondern fällt still zurück. Der
  Kommentar dort warnt jetzt ausdrücklich davor; eine echte Vereinheitlichung steht aus.
- Vier Rückfragen an den Kunden bleiben offen, dokumentiert in
  (interner Entwurf, nicht Teil dieser Ablage).

## Alternativen erwogen

- **Die dreizehn Branchen wörtlich als Werteliste übernehmen** — verworfen, weil fünf
  Einträge Branche und Größe vermischen und auf Branchenebene nicht trennbar sind.
- **Alle dreizehn Branchen hart ausschließen, wie Abschnitt 8.1 es formuliert** — verworfen,
  weil damit Bau-, Handels- und Logistikkonzerne mit wegfielen, die derselbe Kunde in
  Abschnitt 8.2 ausdrücklich will.
- **Die gestrichenen Anlassarten entfernen** — verworfen, siehe Entscheidung 5.
- **Auf die Antwort des Kunden warten, bevor gebaut wird** — verworfen: Beide Mängel sind von
  seiner Antwort unabhängig, und das vereinbarte Zeitfenster beträgt 10 bis 14 Tage.

## Bezug

- Verwandte ADRs: [0011](ADR-0011-ausschlusskriterien-zweistufig.md),
  [0012](ADR-0012-score-mit-offenen-gewichten.md),
  [0021](ADR-0021-passung-und-anlassart-wirksam-machen.md),
  [0023](ADR-0023-rangfolge-statt-tor.md)
- Quellen: UserGems, „Power up your pipeline" — <https://www.usergems.com/power-up-your-pipeline>
  (an der Primärquelle nachgeprüft). Cognism, „Buying signals" —
  <https://www.cognism.com/blog/buying-signals>. Klassifikation der Wirtschaftszweige WZ 2008,
  Statistisches Bundesamt. Vollständige Belege in
  (interne Recherche, nicht Teil dieser Ablage) und
  (interne Recherche, nicht Teil dieser Ablage).
- Code: `scanner/classify.py` (`_zielgruppen_ausschluss`, `ausgabeschema`),
  `config/scoring.yaml`, `config/branchen_ausschluss.yaml`, `prompts/classify_v1.md`,
  `scanner/report.py` (`AUSSCHLUSS_KLARTEXT`), `tests/test_classify.py`
