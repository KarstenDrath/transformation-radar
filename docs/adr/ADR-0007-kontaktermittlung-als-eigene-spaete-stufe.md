# ADR-0007 — Kontaktermittlung als eigene, späte, abschaltbare Stufe

- Status: Akzeptiert
- Datum: 2026-08-05
- Bezug: Entscheidung der Auftraggeber 05.08.2026; DSGVO-relevant; baut auf ADR-0001 und ADR-0003

## Kontext

**Im Klartext: Namen von Ansprechpartnern werden erst gesucht, nachdem ein Unternehmen das inhaltliche
Kriterium bestanden hat — nicht vorher. Damit entstehen personenbezogene Daten nur für die wenigen
Fälle, die wirklich zählen, statt für hundert Rohfunde die Woche.**

Der Bericht soll laut Auftrag "falls auffindbar einen Namen als Ansprechpartner" enthalten. Das ist
nachvollziehbar — ein Berater, der anrufen will, braucht einen Namen.

Personenbezug entsteht in diesem System an zwei sehr unterschiedlich schweren Stellen:

Erstens enthalten Nachrichtentexte ohnehin Namen und Zitate von Führungskräften, und diese Texte
gehen zur Bewertung an Anthropic. Das lässt sich nicht vermeiden, solange überhaupt Pressemeldungen
ausgewertet werden.

Zweitens wäre eine Tabelle, die Namen systematisch sammelt, eine andere Größenordnung: daraus wird
eine Personendatenbank mit Informationspflicht nach Art. 14 DSGVO, Löschkonzept und der Frage, wer
eigentlich Verantwortlicher ist.

Die ursprüngliche Empfehlung war, Punkt zwei in v1 wegzulassen. der Auftraggeber hat am 05.08.2026 anders
entschieden — und die bessere Lösung genannt: Namen ja, aber über eine **eigene Stufe an anderer
Stelle der Verarbeitung, mit eigener Tabelle.**

## Entscheidung

1. **`enrich` ist eine eigene, fünfte Stufe** und läuft **nach** `classify`, ausschließlich für
   Kandidaten, die das Kernkriterium bestanden haben. Eigener Prompt, eigener Modellaufruf, eigener
   Einstiegspunkt.

2. **Eigene Tabelle `contacts`**, verknüpft nur über `company_id`. Sie enthält Name, Rolle,
   Quell-URL und Ermittlungszeitpunkt — sonst nichts. `DELETE FROM contacts WHERE company_id = ?`
   entfernt alle Personendaten eines Unternehmens, **ohne den Signalverlauf zu zerstören.** Genau
   dafür ist die Trennung da; sie stand bereits so im Auftrag.

3. **Ein Konfigurationsschalter (`enrich.aktiv`) schaltet die Stufe ab.** Steht er auf `false`, läuft
   das System vollständig weiter und der Bericht nennt keinen Namen. Kein Codeeingriff, keine
   Sonderfälle — die Stufe fällt einfach aus.

4. **Datensparsamkeit ist strukturell erfüllt, nicht durch Disziplin.** Weil `enrich` erst nach der
   Bewertung läuft, entstehen personenbezogene Daten nur für die Handvoll durchgekommener Fälle je
   Woche statt für alle Rohfunde. Das erfüllt Art. 5 Abs. 1 lit. c DSGVO (Datenminimierung) durch
   die Bauart. Würde die Ermittlung schon in `collect` laufen, wäre derselbe Grundsatz nur noch eine
   Absichtserklärung.

5. ~~**Nur berufliche Kontaktdaten aus öffentlich zugänglichen Quellen** (Firmenwebsite, Impressum,
   Pressemeldung).~~ **Korrigiert am 12.08.2026 — siehe Nachtrag unten.** Das Impressum ist als
   Quelle gestrichen. Es bleibt bei beruflichen Angaben aus Pressemeldungen, und die Quell-URL wird
   mitgespeichert, damit die Herkunftsangabe nach Art. 14 Abs. 2 lit. f möglich ist. Keine
   Netzwerkportale, kein Kununu, kein Glassdoor, kein LinkedIn — steht bereits in der
   v1-Ausschlussliste und gilt hier ausdrücklich weiter.

## Nachtrag vom 12.08.2026 — zwei Korrekturen

**Im Klartext: Das Impressum darf nicht ausgewertet werden, und die Namen werden erst dann
ermittelt, wenn jemand tatsächlich anrufen will — nicht auf Vorrat.**

### Korrektur 1 — das Impressum fällt weg

Punkt 5 nannte das Impressum als zulässige Quelle. Das ist falsch. Die Datenschutzkonferenz
stellt in ihrer Orientierungshilfe zur Direktwerbung (Februar 2022, Abschnitt 4.2) fest, dass
Impressumsangaben **nicht freiwillig** veröffentlicht werden, sondern in Erfüllung einer
gesetzlichen Pflicht nach § 5 DDG. Eine Verarbeitung für Werbezwecke ist deshalb regelmäßig
unzulässig — die betroffene Person hat mit dieser Verwendung nicht zu rechnen.

Der Umkehrschluss trägt übrigens auch nicht: Aus der Freiwilligkeit einer Pressemeldung folgt
**keine** Zulässigkeit. Der Europäische Datenschutzausschuss widerlegt das ausdrücklich
(Guidelines 1/2024 zum berechtigten Interesse): „even when the photos were made public **by the
data subjects themselves**, they could not reasonably expect that their photos would be processed
and published by a third party." Die Freiwilligkeit des Unternehmens ist nicht die Freiwilligkeit
der Person — ein Vorstand hat nicht entschieden, dass seine Bestellung gemeldet wird, die
Pressestelle hat das. Deshalb trägt die Stufe eine geschriebene Abwägung in `PRIVACY.md`, keinen
Umkehrschluss.

### Korrektur 2 — auf Abruf statt auf Vorrat

Punkt 1 sah vor, die Stufe für alle bestandenen Kandidaten laufen zu lassen. Das kollidiert mit
der Informationspflicht nach Art. 14. Die DSK-Orientierungshilfe (Abschnitt 2.2, Seite 9) sagt:

> „Die Information muss […] innerhalb einer angemessenen Frist, jedenfalls zum Zeitpunkt der
> ersten Kommunikation […], spätestens aber **innerhalb eines Monats nach Erhalt der Daten**
> erfolgen. Es kommt also darauf an, welche Bedingung zuerst eintritt."

Wer hundert Namen speichert und zehn anruft, müsste die übrigen neunzig Menschen ohne jeden
Anlass anschreiben — oder verstößt neunzigfach. **Deshalb entsteht ein Name erst, wenn jemand ihn
für einen konkreten Anruf abruft:** `uv run scanner ansprechpartner <Firma>`. Die Stufe ist kein
Teil von `scanner run` und läuft nie automatisch. Das stärkt zugleich die Abwägung, weil
Art. 5 Abs. 1 lit. c (Datenminimierung) strukturell erfüllt ist statt nur behauptet.

## Konsequenzen

**Positiv:**

- Der Bericht ist unmittelbar handlungsfähig, ohne dass der Berater erst suchen muss.
- Personenbezogene Daten entstehen für geschätzt fünf Fälle je Woche statt für hundert.
- Löschen ist eine Abfrage und zerstört nichts anderes.
- Abschaltbar, falls die Rechtslage im Kundengespräch anders bewertet wird — ohne Umbau.
- Die Stufe ist einzeln prüfbar, weil sie einzeln läuft.

**Negativ / Tradeoff — hier stehen echte Pflichten, keine Formalien:**

- **`PRIVACY.md` ist Pflicht** und muss vor dem ersten scharfen Lauf stehen: Rechtsgrundlage
  (Art. 6 Abs. 1 lit. f, berechtigtes Interesse), Zweck, Datenherkunft, Speicherdauer, Löschweg,
  Widerspruchsrecht.
- **Informationspflicht nach Art. 14 DSGVO.** Die Daten werden nicht bei der betroffenen Person
  erhoben. Praktisch wird sie beim Erstkontakt erfüllt: Herkunft der Daten nennen, Zweck,
  Widerspruchsmöglichkeit. **Das trifft den Kunden beim Anruf, nicht uns beim Speichern — der Kunde
  muss es aber wissen.** Gehört in die Übergabe an Leadership Choices.
- **Die Verantwortlichen-Frage ist offen.** Betreibt HDS den Scanner und nutzt Leadership Choices die
  Ergebnisse: gemeinsame Verantwortliche nach Art. 26 oder Auftragsverarbeitung nach Art. 28? Das ist
  **vor Produktivbetrieb** zu klären, nicht vor der Demonstration. Bis dahin läuft das System auf
  HDS-Rechnung mit HDS-Daten.
- **AVV mit Anthropic prüfen.** Personenbezogene Daten fließen ohnehin über die Texte an Anthropic
  (siehe Kontext). Ob ein Auftragsverarbeitungsvertrag vorliegt und welche Aufbewahrung gilt, ist
  **noch nicht geprüft** und steht als Aufgabe in der Plan-Datei.
- Die genannten DSGVO-Einordnungen stammen aus Fachliteratur, **nicht aus einer Behördenquelle**.
  Für eine belastbare Aussage vor Produktivbetrieb ist gegen BfDI beziehungsweise die
  Datenschutzkonferenz gegenzuprüfen.

Folge-Aufgaben: `PRIVACY.md` schreiben; `scanner/enrich.py` mit Schalter; Löschbefehl in der README
dokumentieren; AVV-Prüfung Anthropic; Verantwortlichen-Frage in die Kundenfragen aufnehmen;
Art.-14-Hinweis in die Übergabe an Leadership Choices.

## Alternativen erwogen

- **Gar keine Namen in v1** (ursprüngliche Empfehlung) — vom Auftraggeber verworfen. Der Bericht wäre
  weniger handlungsfähig gewesen; die gewählte Lösung erreicht fast dieselbe Datensparsamkeit, weil
  die Stufe spät und getrennt läuft.
- **Namen direkt in `collect` mitnehmen** — verworfen. Wäre der einfachste Bau und der schlechteste:
  personenbezogene Daten für jeden Rohfund, auch für die 95 Prozent, die nie im Bericht auftauchen.
- **Namen in `companies` speichern** — verworfen. Dann zerstört jede Löschung einer Person den
  Signalverlauf des Unternehmens. Die getrennte Tabelle stand aus genau diesem Grund schon im Auftrag.

## Bezug

- Verwandte ADRs: ADR-0001 (Stufen), ADR-0003 (Schema), ADR-0008 (Bericht)
- Entscheidung: der Auftraggeber, 05.08.2026
- Quellen: https://www.activemind.de/magazin/informationspflichten/ ·
  https://www.bitkom.org/sites/main/files/2019-09/190916_lf_informationspflichten-der-dsgvo_online.pdf
  (Fachliteratur, Behördenquelle steht aus)
- Code: `scanner/enrich.py`, `PRIVACY.md`
