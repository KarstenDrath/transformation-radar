# ADR-0029 — Kennzahlen zum Unternehmen aus dem Artikeltext

- Status: Akzeptiert
- Datum: 2026-08-26
- Bezug: Wunsch des Auftraggebers 26.08.2026; betrifft ADR-0004, ADR-0026, ADR-0005;
  Code `scanner/kennzahlen.py`, `prompts/kennzahlen_v1.md`, `scanner/report.py`,
  `scanner/excel.py`

## Kontext

**Im Klartext: Wer entscheiden soll, welche Firma er anruft, will wissen, wie groß sie ist. In
der Mappe stand das nirgends — und in der Datenbank auch nicht.**

`company_facts` enthielt zu Größe und Umsatz ausschließlich **Passungswerte zwischen 0 und 1**:
`mitarbeiterzahl_fit = 1.0` heißt „die Größe liegt im Zielkorridor", nicht „1200 Beschäftigte".
Die eigentliche Zahl wurde nie erhoben. Bemerkenswert: `config/anhaeufung.yaml` reservierte für
das Merkmal `mitarbeiterzahl` von Anfang an eine Gültigkeit von 24 Monaten, mit Begründung aus
§ 325 und § 285 Nr. 7 HGB — die Ablage war vorgesehen, nur befüllte sie niemand.

Keine angeschlossene Quelle liefert diese Zahlen. GLEIF führt Rechtsform, Sitz, Status und
Nachfolge, aber weder Beschäftigte noch Umsatz. Kostenpflichtige Wirtschaftsdatenbanken und das
Handelsregister sind in `CLAUDE.md` ausdrücklich ausgeschlossen.

**Vor dem Bau gemessen, an 324 bewerteten Funden mit gespeichertem Artikeltext:**

| Angabe | steht im Text |
|---|---|
| Mitarbeiterzahl | 97 von 324 — **30 %** |
| Standorte / Länder | 24 von 324 — 7,4 % |
| Umsatz | 8 von 324 — **2,5 %** |
| mindestens eine | 107 von 324 — 33 % |

Das ist die Obergrenze dessen, was eine Extraktion je erreichen kann: Was nicht im Text steht,
findet auch ein Modell nicht. Zwei Drittel der Zeilen bleiben leer.

## Entscheidung

**Die Zahlen werden aus dem bereits gespeicherten Artikeltext gelesen — und nur von dort.**

1. **Eine eigene, billige Rolle `kennzahlen` auf Haiku.** Reines Wiedergeben mit anschließender
   mechanischer Prüfung, kein Abwägen. Sie in `classify` mitzuerledigen hätte den Prompt geändert
   und damit eine vollständige Neubewertung des Bestands ausgelöst — nach der Messung aus
   ADR-0027 rund 30 USD für eine Nebenangabe.

2. **Drei Sperren gegen erfundene Zahlen**, weil eine falsche Mitarbeiterzahl in einem
   Verkaufsgespräch schlimmer ist als gar keine:
   - Der Prompt verbietet das Raten ausdrücklich und nennt den Grund.
   - Jede Zahl braucht ein **wörtliches Belegzitat**, maschinell im gespeicherten Text gesucht
     (ADR-0004 Punkt 3).
   - Die **Ziffern der Zahl selbst** müssen im Text vorkommen. Ein echtes Zitat mit einer
     daneben erfundenen Zahl ist der gefährlichste Fall und wird genau hier abgefangen.

3. **Abgelegt wird je Firma, nicht je Fund** — als `company_facts` mit `quelle_typ: presse`.
   Damit wächst die Abdeckung von allein: Taucht dieselbe Firma später wieder auf, ist die Zahl
   schon da, auch wenn die neue Meldung sie nicht nennt. Das ist dieselbe Anhäufungslogik wie in
   ADR-0026.

4. **Auch das leere Ergebnis wird vermerkt**, in `generated_texts` unter `art = 'kennzahlen'`.
   Ohne diesen Vermerk würde jeder Artikel ohne Zahlen — also zwei von drei — in **jedem
   Folgelauf erneut bezahlt**, für dieselbe Firma, unbegrenzt. Der Vermerk hält fest, dass die
   Frage gestellt wurde, nicht dass die Antwort brauchbar war.

5. **Ein leeres Feld sagt, warum es leer ist.** In der Zelle steht „keine Angabe im Artikel".
   Eine leere Zelle in einem Kundendokument liest sich als Defekt; dieser Satz liest sich als
   Antwort.

6. **Fatale Fehler schlagen durch, inhaltliche nicht.** Ein toter Schlüssel, ein leeres Guthaben
   oder eine dauerhaft abgelehnte Anfrage (`auth_fatal`, `billing_fatal`, `request_permanent`)
   beenden den Lauf — genau wie beim Gesprächsaufhänger. Sie hier zu verschlucken hieße, für
   jeden weiteren Kandidaten erneut in denselben Fehler zu laufen. Eine unbrauchbare Antwort zu
   einem einzelnen Artikel wird dagegen übergangen: Die Zeile ist auch ohne Zahl vollständig.

7. **Die Spalte steht an vierter Stelle**, direkt hinter dem Firmennamen und als erste Spalte,
   die beim Blättern nach rechts wegwandert. Die Größe entscheidet mit, wen man anruft, gehört
   also nach vorn; eine vierte festgehaltene Spalte (`freeze_panes` steht auf D) nähme zu viel
   Breite.

## Konsequenzen

**Positiv:**

- Die wichtigste Einordnung eines Kandidaten — wie groß ist die Firma — steht erstmals in der
  Mappe.
- Das Merkmal `mitarbeiterzahl`, seit jeher konfiguriert, wird endlich befüllt und steht damit
  auch anderen Auswertungen zur Verfügung.
- Kosten sinken über die Zeit: Je Artikel wird höchstens einmal gefragt, je Firma höchstens bis
  zur ersten gefundenen Zahl.

**Negativ / Tradeoff:**

- **Zwei von drei Zeilen bleiben zunächst ohne Zahl, der Umsatz fast immer.** Das ist gemessen
  und wird nicht besser dargestellt, als es ist — weder in der Spaltenerklärung noch hier.
- Eine zwölfte Spalte in einer schon breiten Mappe.
- Laufende Kosten: ein Haiku-Aufruf je Kandidat, dessen Firma noch nichts hat. Beim aktuellen
  Bestand rund 0,15 USD im ersten Lauf, danach deutlich weniger. Abschaltbar über
  `bericht.kennzahlen_ermitteln` in `config/lauf.yaml`.
- Die Zahl stammt aus einer Pressemeldung und ist so aktuell wie diese. `quelle_rang` bildet das
  ab: Eine amtliche Angabe würde sie später überstimmen, ohne sie zu löschen.

Folge-Aufgaben: Rechtsprüfung des Unternehmensregisters (Bundesanzeiger) als eigener Schritt —
dort stünden belastbare Umsatz- und Beschäftigtenzahlen statt zufälliger. Ergebnis offen, die
Prüfung kann Nein ergeben.

## Alternativen erwogen

- **Kostenpflichtige Wirtschaftsdatenbank.** Verworfen: `CLAUDE.md` schließt kostenpflichtige
  Datenquellen für v1 aus.
- **Die Extraktion in `classify` mitlaufen lassen.** Verworfen: Prompt-Änderung heißt neue
  Prüfsumme heißt Neubewertung des gesamten Bestands — rund 30 USD für eine Nebenangabe.
- **Nur die vorhandenen Passungswerte in Worten anzeigen** („Größe im Zielkorridor"). Verworfen:
  Das ist ein Urteil über die Firma, keine Kennzahl. Es hätte die Spalte gefüllt, ohne die Frage
  zu beantworten.
- **Ohne Belegprüfung extrahieren.** Verworfen: Ein Modell, das nach der Mitarbeiterzahl eines
  ihm bekannten Unternehmens gefragt wird, liefert eine plausible Zahl auch dann, wenn sie im
  Text nicht steht. Genau das darf nicht in ein Kundendokument.
- **Zahlen je Fund statt je Firma ablegen.** Verworfen: Dann hätte jede Meldung ihre eigene
  Wahrheit über dieselbe Firma, und die Abdeckung würde nie wachsen.

## Bezug

- Verwandte ADRs: ADR-0004 (Belegzitat und erzwungenes Format), ADR-0026 (Anhäufung je Firma),
  ADR-0005 (Modell-Kaskade), ADR-0027 (warum eine Prompt-Änderung teuer ist), ADR-0028 (die
  Mappe als Ein- und Ausgabe)
- Entscheidung: der Auftraggeber, 26.08.2026 — Kennzahlen gewünscht, Textextraktion jetzt und
  Registerprüfung danach
- Code: `scanner/kennzahlen.py`, `prompts/kennzahlen_v1.md`, `config/modelle.yaml` (Rolle
  `kennzahlen`), `config/lauf.yaml` (`bericht.kennzahlen_ermitteln`), `config/anhaeufung.yaml`
