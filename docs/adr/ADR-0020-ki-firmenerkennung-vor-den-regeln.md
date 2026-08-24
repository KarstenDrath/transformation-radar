# ADR-0020 — Die Firma wird von der KI bestimmt, bevor die harten Regeln greifen

- Status: Akzeptiert
- Datum: 2026-08-08
- **Ändert ADR-0016 teilweise** (dort: harte Regeln laufen vor jedem Modellaufruf)
- Anlass: der Auftrag am 08.08.2026 — *„bitte alles reparieren, es muss gehen"*, ausdrücklich
  mit der Frage, ob die Firmenerkennung eine KI braucht, auch wenn es teurer wird
- Nummer 0019 ist nicht verloren, sondern reserviert: Sie gehört zu „Plattform-Ausbaustufen" aus
  der internen Planung und wird dort geschrieben.
- Bezug: `scanner/identify.py`, `scanner/rules.py`, `scanner/db.py` (Schema 7),
  `prompts/identify_v1.md`, Messung in (interne Recherche, nicht Teil dieser Ablage),
  Befund in (interne Recherche, nicht Teil dieser Ablage)

## Kontext

**Im Klartext: Bisher hat das Programm die Firma zu einer Meldung erraten, indem es den ersten
Namen mit einer Rechtsform wie GmbH oder AG im Text gesucht hat. Steht dieser Name zufällig in
einem Nebensatz über eine Person, war die falsche Firma zugeordnet — und die Meldung flog raus.
Ab jetzt liest eine KI den Text und sagt, worum es geht, bevor irgendeine Ausschlussregel greift.**

Der Auslöser ist ein einzelner, belegter Fall aus der Produktivdatenbank. Fund 28 trägt den Titel
*„Neuer Beirat bei Crespel & Deiters begleitet Unternehmensführung"*. Im Fließtext steht über eine
neue Beirätin, sie sei „zuletzt bei der BMW AG" tätig gewesen. Der Muster-Erkenner (ein regulärer
Ausdruck, also eine reine Zeichenkettensuche) nahm den ersten Rechtsform-Treffer. Die Datenbank
zeigte die Folge wörtlich:

```
ergebnis = ausgeschlossen
grund    = regel_boersennotiert: 'BMW AG' entspricht Listeneintrag 'BMW'
```

Ein Kandidat aus der Zielgruppe, vernichtet durch eine Zeichenkettensuche.

Das ist kein Einzelfall, sondern eine **Fehlerklasse**. Ein Muster-Erkenner findet Zeichenfolgen;
er kann grundsätzlich nicht wissen, wovon ein Text handelt. Kein Feinschliff am Ausdruck behebt
das. Gemessen am Bestand kam dazu: Von 35 Funden hatten **23 gar keine Firma** — und alle 23 trugen
im Protokoll den Vermerk „keine Ausschlussregel hat gegriffen". Das liest sich wie eine Entwarnung,
war aber eine Nichtprüfung. Eine Falschaussage, die von einer echten Freigabe nicht zu
unterscheiden war.

Hinzu kommt eine Anforderung des Kunden, die bisher genau umgekehrt umgesetzt war. Muss-Anforderung
9-1 seiner Spezifikation verlangt *„Zusammenführung aller Signale auf eine Unternehmens-ID,
gefolgt von der Anwendung der Ausschlusskriterien"*. Die Pipeline schloss aus, bevor sie
zusammenführte.

**Was gegen eine Entscheidung sprach:** ADR-0016 hat gerade erst begründet, warum
Nachschlage-Entscheidungen im Programm und nicht im Modell getroffen werden. Diesen Grundsatz
teilweise umzukehren, braucht mehr als ein Bauchgefühl. Deshalb wurde vorher gemessen.

## Entscheidung

1. **Eine neue Stufe `identify` bestimmt die Firma, bevor eine Ausschlussregel greift.** Sie stellt
   dem Modell genau eine Frage: „Welches Unternehmen ist Gegenstand dieser Meldung?" Ausdrücklich
   ausgenommen sind Unternehmen, über die nur als früherer Arbeitgeber, Berater, Investor,
   Wettbewerber, Zitatgeber oder als Verlag der Meldung gesprochen wird.

2. **Der Muster-Erkenner bleibt als Rückfallebene.** Er wird nicht gelöscht, sondern
   zurückgestuft. Liefert das Modell keinen brauchbaren Namen, gilt weiter seine Zuordnung. Das ist
   gemessen begründet, nicht sentimental: Bei einer Handprüfung aller zwölf Zuordnungen, die er je
   getroffen hat, war die KI **6-mal besser, 6-mal gleich und in keinem Fall schlechter** — aber
   der Fall „Modell nennt einen Gegenstand ohne brauchbaren Namen" existiert und wird so aufgefangen.

3. **„Kein Unternehmen" ist eine gültige Antwort, kein Fehlschlag.** Sagt das Modell, die Meldung
   handle von keinem einzelnen Unternehmen, wird die Firmenzuordnung geleert. Eine Zuordnung, gegen
   die Belege vorliegen, ist schlechter als keine: Sie provoziert genau den Falschausschluss, den
   diese Stufe verhindern soll, und sie verfälscht die Firmenakte, die `anhaeufung` aufbaut. Der
   Fund wird trotzdem inhaltlich bewertet und erscheint weiter im Bericht.

4. **Die Ausschlussregeln bewerten die Firma, nicht den Artikel.** Jede Firma wird je Lauf einmal
   beurteilt, und dieses Urteil gilt für alle ihre Funde. Zwei Meldungen über dieselbe Firma können
   nicht mehr auf verschiedenen Seiten landen. Das erfüllt Muss-Anforderung 9-1.

5. **Ein Fund ohne Firma bekommt den Vermerk `regel_nicht_pruefbar_ohne_firma` statt einer
   Entwarnung.** Er läuft weiter zur inhaltlichen Bewertung, die die Firma aus dem Text selbst
   ableitet und die urteilsabhängigen Ausschlüsse anwendet (ADR-0011). Ihn stattdessen zu verwerfen
   wurde geprüft und verworfen: Das hätte 19 von 35 Funden gekostet, überwiegend echte Kandidaten.

6. **Jede Zuordnung wird angehängt, nie überschrieben.** Die neue Tabelle `finding_companies`
   (Schema-Version 7) hält jede Zuordnung mit Quelle (`ki` oder `regex`), Konfidenz und Begründung
   fest. `findings.company_id` bleibt der eine Zeiger, auf den alle übrigen Abfragen zugreifen —
   aber als Zwischenspeicher der aktuell besten Antwort, nicht als Aufzeichnung des Weges dorthin.
   Ohne diese Trennung hätte die Korrektur von Fund 28 den Beweis vernichtet, dass der Fehler je
   passiert ist.

7. **Ein korrigiertes Regelurteil braucht einen Auslöser.** `rules` bewertet einen Fund neu,
   sobald sich seine Firma geändert hat. Ohne diesen Schritt wäre Fund 28 trotz richtiger Firma
   weiter als BMW AG ausgeschlossen geblieben — die Korrektur hätte in der Datenbank gestanden und
   nichts bewirkt.

8. **Das kleinste Modell, ohne Denk-Tiefe-Parameter.** „Um welche Firma geht es" ist eine einfache
   Aufgabe. Die Rolle `identify` in `config/modelle.yaml` trägt bewusst **kein** `effort`: Das
   kleinste Modell nimmt den Parameter nicht an und antwortet mit einem Fehler. Das Weglassen ist
   die Konfiguration, kein Versehen.

9. **Abschaltbar.** `identify.aktiv: false` in `config/lauf.yaml` stellt exakt das Verhalten vor
   dieser Entscheidung wieder her. Das ist der Rückweg, falls die Stufe im Betrieb mehr schadet
   als nützt.

## Konsequenzen

**Positiv:**

- Funde mit erkannter Firma steigen von 12 auf 21 von 35, ohne dass eine neue Quelle nötig war.
- Falsche Entwarnungen im Protokoll: von 23 auf 0.
- Die Reparatur wirkt in beide Richtungen. Volkswagen (Fund 18) und Thyssenkrupp (Fund 25) werden
  jetzt korrekt als börsennotiert ausgeschlossen — vorher fand der Muster-Erkenner dort gar keine
  Firma, die Funde liefen ungeprüft durch.
- Firmenakten steigen von 12 auf 22. Erst damit kann die Signal-Anhäufung über Wochen überhaupt
  greifen.
- Muss-Anforderung 9-1 ist erfüllt und im Stufen-Protokoll nachweisbar:
  `SELECT stufe, gestartet_am FROM stage_attempts WHERE run_id = ? ORDER BY id`.

**Negativ / Tradeoff:**

- **Ein Modellaufruf mehr je Fund.** Gemessen 0,00355 USD je Fund, rund 0,12 USD je Woche bei
  der heutigen Fundmenge. Die Laufzeit steigt um rund 100 Sekunden je Lauf.
- **Der Grundsatz aus ADR-0016 gilt nicht mehr uneingeschränkt.** Er bleibt für alles richtig, was
  wirklich nachgeschlagen werden kann (Börsenlisten, Branchenwörter, PE-Portfolios). Er war nie
  richtig für die Frage, wovon ein Text handelt — die ist keine Nachschlage-Entscheidung, sondern
  Leseverständnis. Die Grenze verläuft ab jetzt dort.
- **Die Erkennung ist nicht bis aufs Zeichen reproduzierbar.** Ein Fund lieferte in zwei Läufen
  zwei leicht verschiedene Schreibweisen derselben Firma. Für die Zusammenführung mehrerer Meldungen
  zu einer Akte ist das relevant und bleibt offen.
- **Nur der Anfang des Artikels wird gelesen** (4.000 Zeichen). Der Gegenstand einer Meldung steht
  in Überschrift und ersten Absätzen; ein Gegenbeispiel ist bisher nicht aufgetreten, aber die
  Grenze ist eine bewusste Kürzung und steht als benannte Konstante im Code.
- **Ein ausgeschlossener Fund kann seine Nummer wechseln.** Die Nummer, die der Kunde im Bericht
  sieht und zurückzitiert, ist `assessments.id`. Wird ein Fund nach einer Firmenkorrektur neu
  beurteilt, entsteht eine neue Zeile mit neuer Nummer. Kandidaten sind nicht betroffen — deren
  Nummer stammt aus der inhaltlichen Bewertung, die nicht wiederholt wird. Vor der ersten
  Auslieferung an der Auftraggeber unkritisch; sobald er Nummern zurückmeldet, muss eine stabile Kennung her.
- **Ein Randfall im Bericht bleibt offen.** Kippt eine Neubeurteilung ein `ausgeschlossen` auf
  `weiter` und bricht die Bewertung danach in der Kostenbremse ab, steht der Fund vorübergehend auf
  keinem der vier Blätter — vorher stand er auf „Ausgeschlossen". Der nächste vollständige Lauf
  behebt das von selbst.

**Folge-Aufgaben:**

- `CLAUDE.md`: Stufenliste unter „Wichtige Befehle" und ADR-Tabelle ergänzt.
- `ADR-0016`: Verweis „teilweise geändert durch ADR-0020" eingetragen.
- Offen: ähnliche Schreibweisen derselben Firma zusammenführen.

## Alternativen erwogen

- **Den Muster-Erkenner verbessern.** Verworfen. Der Fehler ist keine Lücke im Ausdruck, sondern
  eine Eigenschaft der Methode: Eine Zeichenkettensuche kann nicht wissen, wovon ein Text handelt.
  Jede Verbesserung verschiebt nur, welche Nebensätze sie fehldeutet.
- **Die vorhandene Firmenerkennung der Bewertungsstufe nutzen.** Die inhaltliche Bewertung
  bestimmt den Firmennamen bereits — aber erst, nachdem die Ausschlussregeln gelaufen sind. Für
  Fund 28 kam sie also zu spät: Er war schon ausgeschieden. Genau diese Reihenfolge dreht die
  Entscheidung um.
- **Funde ohne Firma verwerfen** (Schritt S6 aus `bauplan-GESAMT-2026-08-08.md`). Verworfen, weil
  gemessen schädlich: Es hätte 19 von 35 Funden gekostet. Nach der Reparatur wären es 14 — darunter
  ausweislich der Handprüfung kein einziger echter Kandidat. Der Nutzen ist damit null, das Risiko
  bleibt.
- **Ein Handelsregister-Abgleich zur Firmenauflösung.** Verworfen: ausdrücklich nicht in v1
  (`CLAUDE.md`), und er löst das Problem auch nicht — er könnte einen Namen bestätigen, aber nicht
  entscheiden, welcher der drei Namen im Text der Gegenstand ist.

## Bezug

- Verwandte ADRs: [ADR-0016](ADR-0016-harte-regeln-statt-vorfilter.md) (teilweise geändert),
  [ADR-0011](ADR-0011-ausschlusskriterien-zweistufig.md),
  [ADR-0003](ADR-0003-speicher-sqlite-eine-datei.md),
  [ADR-0004](ADR-0004-nachvollziehbarkeit-prompt-version-und-belegzitat.md)
- Messung: (interne Recherche, nicht Teil dieser Ablage)
- Befund, der den Auftrag auslöste: (interne Recherche, nicht Teil dieser Ablage)
- Kundenanforderung: Spezifikation *Agent Farm für Business Development*, Abschnitt 9,
  Muss-Anforderung 9-1
- Code: `scanner/identify.py`, `scanner/rules.py`, `scanner/db.py`, `prompts/identify_v1.md`
