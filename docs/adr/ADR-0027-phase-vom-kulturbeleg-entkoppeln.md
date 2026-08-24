# ADR-0027 — Die Phase wird vom Kulturbeleg entkoppelt

- Status: Akzeptiert
- Datum: 2026-08-12
- Bezug: Entscheidung der Auftraggeber 12.08.2026; korrigiert eine Lücke aus ADR-0025; betrifft
  ADR-0010, ADR-0012, ADR-0023

## Kontext

**Im Klartext: In der Excel stand bei 204 von 209 Kandidaten „noch keine Einordnung" in der
Spalte Phase. Das sah aus wie ein Loch, war aber die Folge einer Regel, die wir eine Woche
vorher an einer Stelle geändert hatten und an der zweiten nicht.**

Der Bewertungs-Auftrag (`prompts/classify_v1.md`) knüpfte jede der drei Phasen an das
Kernkriterium. ANBAHNUNG hieß dort wörtlich „Ein Veränderungsvorhaben **mit Kulturanspruch**
steht bevor". Fehlte der Kulturbeleg, vergab das Modell folgerichtig `kategorie: keine` —
gemessen an der Datenbank am 12.08.2026 bei **351 von 354** Funden mit dem Urteil
`kein_zielsignal`.

ADR-0025 hatte am 10.08.2026 entschieden, dass ein echter Anlass — Führungswechsel, Fusion,
Reorganisation, Stellenausschreibung, Tarifvertrag — **auch ohne Kulturbeleg** als eigenständiger
Lead zählt. Die Liste wurde geöffnet, der Bewertungs-Auftrag blieb unverändert. Ergebnis: 92 Fälle
standen als Lead im Bericht, ohne dass ihnen jemand eine Phase gab.

Das ist derselbe Fehlertyp, den Regel 8 in `CLAUDE.md` beschreibt: eine Einstellung wurde
verschoben, die davon abhängige zweite nicht mitgezogen — und nichts hat sich beschwert.

## Entscheidung

**Das Urteil und die Einordnung sind zwei verschiedene Fragen und werden getrennt beantwortet.**

1. **`ergebnis` bleibt unverändert streng.** „Passt zum Kriterium" verlangt weiterhin einen
   belegten Anspruch an Führung, Zusammenarbeit oder Mitarbeitererleben. Daran ändert dieser ADR
   nichts — das ist die eigentliche Wertschöpfung des Projekts.

2. **`kategorie` beantwortet allein die Frage, wo im Verlauf ein Unternehmen steht.** Ein echter
   Anlass bekommt seine Phase nach dem Zeitbezug, auch wenn im Text kein Wort über Kultur steht.
   Ein angekündigter Führungswechsel ist ANBAHNUNG und trägt trotzdem das Urteil
   `kein_zielsignal`.

3. **KRISE bleibt an den Führungsbezug gebunden.** Dort ist er das definierende Merkmal: Ohne ihn
   wäre jede Insolvenz und jeder Umsatzeinbruch eine KRISE, was der Auftrag ausdrücklich
   ausschließt. Diese Kategorie ist von der Entkopplung ausgenommen.

4. **Das Belegzitat darf den Anlass belegen**, wenn es keinen Kulturanspruch zu belegen gibt.
   Vorher verlangte der Auftrag ausdrücklich die Kulturstelle — bei einem Fund ohne Kulturteil
   war das eine Aufforderung, etwas zu zitieren, das nicht da ist.

## Konsequenzen

**Wirkung, an den 209 Kandidaten des Berichts vom 12.08.2026 nachgerechnet:** 92 Fälle bekommen
eine Phase, die vorher keine hatten — 63 Führungswechsel, 16 Fusionen, 12 Reorganisationen, eine
Zukunftsvereinbarung. Statt 5 haben dann 97 Kandidaten eine Einordnung. Die übrigen 112 sind
Ereignisse ohne Anlass im Sinne der Zielgruppe und bleiben zu Recht ohne.

**Die Rangfolge ändert sich, und das ist beabsichtigt.** `config/scoring.yaml` gibt ANBAHNUNG den
Dringlichkeits-Grundwert 1.0, „keine" nur 0.5. Die 92 Fälle verdoppeln damit ihren
Dringlichkeitsanteil, der mit 30 Prozent in die Priorität eingeht. Kandidaten mit frischem,
echtem Anlass rutschen nach oben — genau das, was der Abschnitt 5.2 mit „Eingangssignale"
meint. **Die Kandidatenliste selbst bleibt dieselbe; nur ihre Reihenfolge wird schärfer.**

**Preis:** Die Änderung am Auftrag verschiebt die Prompt-Prüfsumme von `@038bb6e5` auf
`@d859f684` und löst damit eine vollständige Neubewertung des Bestands aus — 388 Funde, nach der
Messung an Lauf 68 (78 Bewertungen für 6,08 USD) rund **30 USD und etwa drei Stunden**. Danach
zahlt nur noch der Zuwachs, gemessen rund 1 USD je Woche.

**Was bewusst nicht getan wurde:** Die Phase nachträglich aus der gespeicherten `anlassart`
abzuleiten wäre billiger gewesen, hätte aber nicht getragen. Der Zeitbezug steht nur als Fließtext
in der Begründung und nicht als eigenes Feld — ohne ihn lässt sich ANBAHNUNG nicht von ERFOLG
trennen. Ein geratener Zeitbezug wäre schlechter als eine ehrliche Neubewertung.

## Alternativen erwogen

- **Alles lassen wie es ist.** Verworfen: Die Spezifikation verlangt in Abschnitt 3 ausdrücklich
  alle drei Kategorien, und `CLAUDE.md` hält fest „Alle drei werden vergeben und berichtet".
  Der Zustand widersprach der eigenen Festlegung.
- **Eine zweite, billige Stufe nur für die Phase.** Rund 0,30 USD statt 30. Verworfen: Sie hätte
  den Bestand repariert und den Fehler im Auftrag stehen gelassen, sodass jede weitere Woche
  wieder Fälle ohne Phase erzeugt hätte — ein Pflaster über der Ursache.
- **Die Kategorie ganz aus dem Bericht nehmen.** Verworfen: Für einen Anruf ist der Unterschied
  zwischen „steht bevor" und „liegt zwei Jahre zurück" die wichtigste Einzelinformation.

## Bezug

- Verwandte ADRs: ADR-0025 (Anlass zählt auch ohne Kulturbeleg — diese Lücke wird hier
  geschlossen), ADR-0010 (v1 misst ANBAHNUNG), ADR-0012 (Score mit offenen Gewichten),
  ADR-0023 (Rangfolge statt Tor)
- Entscheidung: der Auftraggeber, 12.08.2026 („aber krise, anbahnung usw. sollen ja da rein, was auch
  immer zutrifft")
- Code: `prompts/classify_v1.md`, `config/scoring.yaml` (`dringlichkeit.kategorie_grundwert`)
