# ADR-0005 — Modell-Kaskade, gemessene Modellwahl, harte Kostenobergrenze

- Status: Akzeptiert, **in Punkt 1 überholt durch ADR-0016 (06.08.2026)**
- **Wichtig: Punkt 1 gilt nicht mehr.** Der Haiku-Vorfilter `screen` entfällt. Begründung in
  ADR-0016: Die harten Regeln übernehmen genau die Nachschlage-Entscheidungen, mit denen dieses
  ADR den Vorfilter begründet — danach bleibt ihm nur Urteil, wofür er nie gedacht war. Die Punkte
  2 bis 6 (Sonnet für die Kernbewertung, gemessene Modellwahl, Eskalation, Kostenbremsen, keine
  Kennungen im Code) gelten unverändert weiter.
- Nachtrag 2026-08-05: Die Aufteilung der Ausschlusskriterien im Vorfilter regelt ADR-0011 —
  kategorieabhängige Kriterien werden erst nach `classify` geprüft.
- Nachtrag 2026-08-06: `scanner run` verwendet eine gemeinsame `runs`-Zeile für alle Stufen. Vor
  jedem Modellaufruf reserviert `scanner/claude.py` konservativ Eingabe, maximale Ausgabe sowie
  konfigurierte Such-/Abrufmengen und bricht vor Schlüsselzugriff ab, wenn die lokale Obergrenze
  nicht reicht. Das ist eine lokale Notbremse, keine Garantie über die Anbieterrechnung.
- Nachtrag 2026-08-06: `max_uses` aus jedem einzelnen Suchauftrag wird an das Websuch-Werkzeug
  weitergegeben und in dessen Reserve eingerechnet. Bei `pause_turn` wird dieselbe Server-Tool-
  Arbeit höchstens so oft fortgesetzt, wie `max_pause_turn_fortsetzungen` erlaubt; auch jede
  Fortsetzung passiert erneut die Kostenbremse.
- Datum: 2026-08-05
- Bezug: Stufen aus ADR-0001; Kostenziel des Kunden (deutlich unter 50 USD im Monat)

## Kontext

**Im Klartext: Billiges Modell für die mechanische Vorauswahl, stärkeres Modell für die eine
schwierige Entscheidung. Und: welches Modell die schwierige Entscheidung übernimmt, wird gemessen
statt geraten — das kostet unter einen Dollar und entscheidet die teuerste offene Frage mit Zahlen.**

Die Stufen aus ADR-0001 stellen unterschiedlich schwere Fragen.

Der Zielgruppen-Vorfilter ist mechanisch: deutsches Unternehmen, 100 bis 50.000 Mitarbeitende, nicht
börsennotiert, kein Private-Equity-Portfoliounternehmen, keine Finanzdienstleistung. Das sind
Nachschlage-Entscheidungen, kein Urteil.

Das Kernkriterium ist das Gegenteil. "Erkennbarer Wille der Führung, neben betriebswirtschaftlichen
Kennzahlen auch Stimmung, psychologische Sicherheit und Employee Engagement nachhaltig zu steigern" —
das ist eine feine Unterscheidung, und sie ist die gesamte Wertschöpfung des Systems. Genau hier
entscheidet die Modellqualität unmittelbar über den Produktwert. Ob das gewählte Modell diese
Unterscheidung trifft, ist eine offene Frage und keine Annahme.

Größenordnung der Preise (Stand 08.2026, je Million Token Eingabe/Ausgabe): Haiku etwa 1/5 USD,
Sonnet etwa 3/15 USD, Opus etwa 5/25 USD. Websuche 10 USD je 1.000 Suchen zuzüglich Token für die
gefundenen Texte.

**Die genauen Modellkennungen und tagesaktuellen Preise stehen ausschließlich in
`config/modelle.yaml` mit Stand-Datum.** In Prosa wird nur von Haiku, Sonnet und Opus gesprochen —
volle Kennungen veralten mit jedem Release und machen den Text still falsch
(HDS-Regel `rules/architecture.md`, Abschnitt Modell-Versions-Agnostik).

## Entscheidung

1. **Vorfilter `screen` läuft auf Haiku.** Mechanische Ausschlusskriterien brauchen kein starkes
   Modell. Der Hauptzweck ist Rauschreduktion vor der teuren Stufe, der Kostenvorteil ist Beifang.

2. **Kernbewertung `classify` läuft auf Sonnet.** Das ist die ausdrückliche Vorgabe des
   Projekt-Auftrags und bleibt so.

3. **Die Modellwahl für `classify` wird gemessen, nicht angenommen.** Sobald das Eval-Set aus
   ADR-0006 steht, laufen dieselben 30 Fälle einmal gegen Sonnet und einmal gegen Opus.
   Größenordnung: **unter einem Dollar.** Ergebnis wird in (interne Recherche, nicht Teil dieser Ablage)
   festgehalten und entscheidet. Wenn Sonnet gleich gut trifft, bleibt es dabei — und wir haben
   einen Beleg statt einer Vermutung. Wenn nicht, wissen wir es vor dem Kundentermin.

4. **Eskalation bei niedriger Zuversicht.** Liegt `konfidenz` unter einer Schwelle (Startwert 0,6,
   im Eval-Lauf nachjustiert), wird derselbe Fall einmal auf Opus nachbewertet. Beide Bewertungen
   bleiben in `assessments` stehen — die zweite überschreibt die erste nicht.

5. **Zwei unabhängige Kostenbremsen.**
   - **Vorab:** `max_uses` begrenzt die Suchen je Aufruf (ADR-0002).
   - **Laufend:** Nach jedem Modellaufruf werden die tatsächlichen Kosten aus den
     `usage`-Feldern der Antwort berechnet und in `runs.kosten_usd` fortgeschrieben. **Vor** jedem
   weiteren Aufruf wird konservativ geprüft, ob Eingabe, maximale Ausgabe und konfigurierte
   Tool-Nutzung noch unter die Obergrenze passen. Wenn nein: Der Lauf bricht vor Schlüssel- und
   API-Zugriff geordnet ab und `runs.abbruchgrund` wird gesetzt.

   Startwert der Obergrenze: **2,00 USD je Lauf.** Das ist rund das Doppelte des erwarteten
   Verbrauchs — eng genug, dass eine fehlerhafte Schleife auffällt, weit genug, dass ein normaler
   Lauf nicht abbricht.

6. **Keine festen Modellkennungen im Programmcode.** Sie stehen in `config/modelle.yaml`. Ein
   Modellwechsel ist eine Zeile in einer Textdatei.

## Konsequenzen

**Positiv:**

- Erwartete Kosten je Lauf unter 1 USD, im Monat unter 5 USD. Das Kundenziel von unter 50 USD wird
  mit großem Abstand erreicht.
- Die schwierigste offene Frage — reicht Sonnet für das Kernkriterium — wird mit Zahlen beantwortet
  statt mit Bauchgefühl, und zwar zu vernachlässigbaren Kosten.
- Eine fehlerhafte Schleife wird vor dem nächsten nicht mehr reservierbaren Aufruf gestoppt. Die
  lokale Rechnung bleibt von korrekter Preis- und Toolkonfiguration abhängig; eine absolute
  Rechnungsgrenze kann nur der Anbieter selbst garantieren.
- Beide Bewertungen eines eskalierten Falls bleiben lesbar — sichtbar wird damit auch, wo die Modelle
  auseinandergehen.

**Negativ / Tradeoff:**

- Drei Modelle statt einem heißt drei Prompt-Fälle, die gepflegt werden wollen.
- Der Vorfilter kann etwas fälschlich aussortieren, bevor das starke Modell es je sieht. Deshalb
  gehören **Vorfilter-Ablehnungen ins Eval-Set** (ADR-0006), sonst bleibt dieser Fehler unsichtbar.
  Das ist die gefährlichste Stelle der ganzen Kaskade: Was Stufe 2 verwirft, kann Stufe 3 nicht
  retten.
- Die Kostenberechnung muss den Preisen folgen. Preisänderungen wirken still — deshalb stehen die
  Preise als Daten in `config/modelle.yaml` mit Stand-Datum, nicht im Code.

Die Kostenprüfung und die Nachbewertung unterhalb der konfigurierten Konfidenzschwelle sind im
bestehenden Ablauf umgesetzt. Offen bleiben der Modellvergleich nach Aufbau des echten Eval-Sets
und die Aufnahme der regelbasierten Ablehnungen in dieses Abnahmeset.

## Alternativen erwogen

- **Alles auf Sonnet, keine Kaskade** — verworfen, aber knapp. Bei diesen Mengen wäre der
  Kostenunterschied im Cent-Bereich, das Argument ist also nicht Geld, sondern Trennschärfe: Der
  Vorfilter beantwortet eine andere Art von Frage als das Kernkriterium, und beides in einem Prompt
  zu vermischen macht beide Teile schlechter messbar.
- **Alles auf Opus** — verworfen. Widerspricht der Auftrags-Vorgabe. Falls die Messung zeigt, dass
  Opus deutlich besser trifft, ist das eine Entscheidung für der Auftraggeber und den Kunden, keine, die
  hier vorweggenommen wird.
- **Modellwahl nach Bauchgefühl festlegen** — verworfen. Sie kostet unter einen Dollar zu messen und
  bestimmt den Produktwert. Das ist das günstigste Wissen im ganzen Projekt.

## Bezug

- Verwandte ADRs: ADR-0001 (Stufen), ADR-0002 (`max_uses`), ADR-0004 (Prompt-Fassung),
  ADR-0006 (Eval-Set)
- Quellen: https://platform.claude.com/docs/en/about-claude/pricing
- Code: `scanner/claude.py`, `config/modelle.yaml`
