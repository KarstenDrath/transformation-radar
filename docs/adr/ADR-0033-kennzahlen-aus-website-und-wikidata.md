# ADR-0033 — Kennzahlen aus der Website des Unternehmens und aus Wikidata

- Status: Akzeptiert
- Datum: 2026-10-06
- Bezug: Wunsch des Auftraggebers 06.10.2026 („mehr Quick Facts in der Spalte Kennzahlen");
  erweitert ADR-0029, nutzt den Abrufweg aus ADR-0032; Code `scanner/kennzahlen.py`,
  `scanner/wikidata.py`, `scanner/firmenseite.py`, `prompts/kennzahlen_v1.md`,
  Konfiguration `config/kennzahlen.yaml`, Quellenbefund `config/domains.yaml` (`wikidata.org`)

## Kontext

**Im Klartext: Die Spalte „Kennzahlen" war meistens leer, weil sie nur den Artikel las — und
in Pressemeldungen steht die Größe einer Firma selten. Jetzt liest sie zusätzlich die Website
der Firma und Wikidata, und sie nennt mehr als nur drei Zahlen.**

Stand der Datenbank am 06.10.2026, nach sechs Wochen ADR-0029: 95 Artikel gefragt, 39 lieferten
etwas. Mitarbeiterzahl bei 29 Firmen, Standorte bei 17, Umsatz bei 5. Das entspricht der Messung
vor dem Bau (30 / 7 / 2,5 Prozent) — die Grenze liegt in der Quelle, nicht in der Extraktion.

Gewünscht wurden mehr Angaben je Firma. Drei Wege lagen vor:

1. **Mehr Arten von Angaben aus demselben Artikel.** Sitz, Branche, Gründungsjahr und
   Eigentümerform stehen in Meldungen häufiger als der Umsatz.
2. **Die Website des Unternehmens.** „Über uns"-Seiten und Startseiten nennen Mitarbeiterzahl,
   Standorte und Gründungsjahr oft ausdrücklich. Der Abrufweg samt Rechtsprüfung je Domain
   besteht seit ADR-0032 — dort aber nur zum Zweck der Ansprechpartner-Suche.
3. **Wikidata**, eine freie Wissensdatenbank mit Beschäftigten, Umsatz, Gründung, Sitz und
   Branche je Unternehmen.

Die Rechtsprüfung von Wikidata (06.10.2026, im Wortlaut in `config/domains.yaml`):

- Lizenz der strukturierten Daten: CC0, also gemeinfrei. Ein Vorbehalt nach § 44b UrhG ist
  damit gegenstandslos.
- robots.txt für jeden Abrufer: `Disallow: /w/` (sperrt die Such-Schnittstelle `api.php`),
  `Allow: /wiki/Special:EntityData/*.` (erlaubt den Abruf eines Eintrags über seine Kennung).
  Auf `query.wikidata.org`: `Disallow: /sparql` (sperrt den Abfragedienst).
- Wikimedia verlangt eine Abrufer-Kennung mit Kontaktweg (Policy:User-Agent_policy).

## Entscheidung

1. **Sieben Angaben statt drei**: Mitarbeitende, Umsatz, Standorte, Sitz, Branche,
   Gründungsjahr, Eigentümer. Ein Anweisungstext für alle Quellen (`prompts/kennzahlen_v1.md`,
   neue Prüfsumme). Die Merkmalsnamen der Wort-Angaben tragen einen Zusatz (`sitz_ort`,
   `branche_angabe`, `eigentuemer_angabe`), damit sie nie mit den kodierten Werten verwechselt
   werden, die die Passungskriterien unter `branche` und `eigentuemerstruktur` meinen.

2. **Die Belegpflicht gilt auch für Wort-Angaben.** Bisher prüfte die Maschine, ob die Ziffern
   einer Zahl im Text stehen. Für Sitz, Branche und Eigentümer prüft sie jetzt, ob das Wort
   selbst in der wörtlich belegten Textstelle steht. „Maschinenbauer" im Beleg trägt
   „Maschinenbauer", nicht „Anlagenbau". Ein Gründungsjahr muss ein vierstelliges Jahr sein.

3. **Die Website ist die zweite Quelle**, nach dem Artikel und nur für das, was dort fehlte.
   Der Zweck des Abrufwegs aus ADR-0032 wird damit erweitert: von Ansprechpartnern auf
   Firmenkennzahlen. Alles andere bleibt gleich und wird nicht ein zweites Mal gebaut —
   dieselbe geprüfte Domain, dieselbe robots.txt- und Vorbehaltsprüfung, derselbe Ausschluss
   von Impressum und Datenschutzseite. Gelesen werden die Startseite und bis zu drei Seiten
   wie „Über uns" oder „Zahlen und Fakten"; an das Modell geht nur das Umfeld von Wörtern wie
   „Mitarbeitende", „Standort", „gegründet". Rechtlich ist dieser Zweck leichter als der
   ursprüngliche: Firmenkennzahlen sind keine personenbezogenen Daten.

4. **Wikidata ist die dritte Quelle**, nur für das, was dann noch fehlt. Gelesen wird
   ausschließlich der erlaubte Pfad `Special:EntityData/<Kennung>.json`. Die gesperrten
   Suchwege werden nicht benutzt; die Kennung nennt eine Websuche des Modells, wie die Domain
   in ADR-0032. Sie wird nicht geglaubt: Alle unterscheidenden Wörter des Firmennamens müssen
   in einer Bezeichnung des Eintrags stehen, und das Land muss Deutschland sein. Die Werte
   selbst liest das Programm aus dem Eintrag, kein Modell. **Der Grenzfall — die Suche ist
   gesperrt, der Abruf erlaubt — wurde dem Betreiber mit beiden Lesarten vorgelegt und am
   06.10.2026 von ihm freigegeben.**

5. **Jede Angabe nennt ihre Herkunft.** In der Zelle steht je Angabe eine Zeile, dahinter
   „(Artikel)", „(Website)" oder „(Wikidata)". Wer mit einer Zahl ein Gespräch eröffnet, soll
   wissen, ob sie vom Unternehmen selbst stammt oder aus einer Zeitung.

6. **Rang bei Widerspruch**: die Website als Angabe des Unternehmens selbst (Rang 2) vor
   Presse und Wikidata (beide Rang 3, `config/anhaeufung.yaml`). Überschrieben wird nichts;
   gefüllt werden nur Lücken.

7. **Je Firma höchstens einmal im Halbjahr** wird auf Website und in Wikidata nachgeschlagen
   (`wiederholen_nach_tagen`), festgehalten in der neuen Tabelle `kennzahlen_abfragen` —
   auch und gerade das leere Ergebnis, aus demselben Grund wie in ADR-0029 Punkt 4.

## Konsequenzen

**Positiv:**

- Die Spalte kann für die meisten Firmen etwas sagen, nicht nur für jede dritte. Wie viel
  genau, ist noch nicht gemessen — siehe Folge-Aufgaben.
- Kein neuer Abrufweg für Websites: Erweiterung des geprüften Wegs aus ADR-0032.
- Kosten gering und fallend: ein Haiku-Aufruf je Firma für die Website (etwa 0,3 Cent), dazu
  einmalig die Suche nach Domain und Wikidata-Kennung, wo noch keine bekannt ist.

**Negativ / Tradeoff:**

- **Die Projektregel „nur `collect` ruft Webseiten ab" hat eine zweite Ausnahme**: Wikidata.
  Wie bei den Firmenseiten entsteht daraus keine Meldung und kein Anlass, nur eine Auskunft
  zu einer schon bekannten Firma.
- Wikidata ist gemeinschaftlich gepflegt und ohne Gewähr. Eine falsche Zahl dort landet als
  „(Wikidata)" in der Mappe; die Herkunftsangabe ist die Warnung.
- Ein falsch zugeordneter Wikidata-Eintrag bringt fremde Zahlen. Name und Land schließen das
  weitgehend aus, nicht völlig — etwa bei zwei deutschen Firmen gleichen Namens.
- Die Zelle wird höher: bis zu sieben Zeilen.
- Der neue Anweisungstext ändert die Prüfsumme. Jeder Artikel eines Kandidaten wird deshalb
  einmal neu gefragt — beim aktuellen Bestand rund 0,15–0,30 USD.

Folge-Aufgaben: Messung an echten Funden vor dem ersten Betriebslauf (Projektregel 5) —
Abdeckung je Angabe und Quelle, dazu eine Stichprobe der Wikidata-Zuordnungen von Hand.

## Alternativen erwogen

- **Wikidata über die eigene Such-Schnittstelle oder SPARQL.** Verworfen: Beide Pfade sperrt
  die robots.txt ausdrücklich.
- **Die Website auch dann lesen, wenn der Artikel schon alles nannte.** Verworfen: Geld und
  Last beim Unternehmen für eine Auskunft, die schon da ist.
- **Wikidata vor der Website.** Verworfen: Die Website ist die Angabe des Unternehmens selbst
  und deckt den Mittelstand besser ab; Wikidata ist bei kleineren Firmen lückenhaft.
- **Das Modell aus eigenem Wissen ergänzen lassen.** Verworfen wie in ADR-0029: plausible,
  unbelegte Zahlen sind das, was in ein Kundendokument nicht gehört.

## Bezug

- Verwandte ADRs: ADR-0029 (Kennzahlen aus dem Artikel, Belegpflicht), ADR-0032 (Firmenwebsite
  und ihre Rechtsprüfung), ADR-0004 (Belegzitat), ADR-0026 (Anhäufung je Firma)
- Entscheidung: der Auftraggeber, 06.10.2026 — alle drei Wege umsetzen; Wikidata nach Vorlage
  des Grenzfalls freigegeben
