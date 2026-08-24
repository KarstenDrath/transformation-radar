# ADR-0017 — Quellenstrategie korrigiert: der Wille steht nicht in der Presse

- Status: **Akzeptiert — freigegeben von der Auftraggeber am 06.08.2026**
- Datum: 2026-08-06
- Anlass: Vier-Agenten-Schwarm zur Quellenlage, beauftragt von der Auftraggeber am 06.08.2026
- Ändert: ADR-0002 (Quellen: Websuche auf Domain-Liste) und ADR-0016 (zwei der harten Regeln)
- Belege: (interne Recherche, nicht Teil dieser Ablage), `quellen-standard-praxis.md`,
  `quellen-amtliche-register.md`, `quellen-erweiterung-medien.md`

## Kontext

**Im Klartext: Wir haben nachgezählt, statt zu vermuten — und das Ergebnis war null. Auf unseren
zwanzig Medien erschien in acht Wochen keine einzige Meldung, die Draths Kriterium erfüllt und
gleichzeitig durch seinen Zielgruppenfilter kommt. Der Grund ist nicht unsere Umsetzung, sondern
eine Eigenschaft der Wirklichkeit: Firmen, die anfangen, an ihrer Kultur zu arbeiten, schreiben
darüber keine Pressemitteilung.**

### Der Befund, der alles ausgelöst hat

Ein Agent mit ausdrücklichem Widerlegungs-Auftrag hat den Zeitraum 10.06. bis 06.08.2026 geprüft:
zwanzig Meldungen kamen überhaupt in die Nähe des Kriteriums, **null erfüllten es vollständig**.
Die Trefferliste steht mit URL und Datum in `quellen-mengenpruefung.md`. Das Muster ist
aufschlussreicher als die Zahl — die zwanzig zerfallen in drei Gruppen, die alle aus je eigenem
Grund durchfallen:

1. **Anbieter statt Zielunternehmen.** Acht der zwanzig stammen von Trainern, Beratungen,
   Zertifizierern, Akademien. Bei der Suche nach „Führungskräfteentwicklung" fanden sich 145
   Treffer — **keiner** von einem Zielunternehmen.
2. **Fertig statt anfangend.** Die einzigen Meldungen, in denen ein passendes Unternehmen selbst
   über Befragung und Kultur spricht, sind Auszeichnungen (Great Place To Work, Top Job). Sie
   belegen formal eine Mitarbeiterbefragung, signalisieren aber „bei uns ist alles gut" — das
   strukturelle Gegenteil von ANBAHNUNG, der einzigen Kategorie, die v1 misst (ADR-0010).
   Verschärfend: Great Place To Work veröffentlicht **nur Gewinnerlisten, nie Teilnehmerlisten**.
   Wer befragt hat und schlecht abschnitt — also genau unser Kandidat — bleibt unsichtbar.
3. **Ausgeschlossen statt passend.** Der inhaltlich stärkste Fund (BarmeniaGothaer,
   Führungsleitlinien-Workshops nach Fusion) ist eine Versicherung und fällt nach Abschnitt 8.1
   heraus. Drei weitere betrafen börsennotierte Konzerne.

**Die Verallgemeinerung, auf die es ankommt:** Der *erkennbare Wille*, den das Kriterium verlangt,
entsteht in Vorstandssitzungen und Budgetentscheidungen — nicht in Pressemitteilungen. Wer öffentlich
über Kultur spricht, hat es entweder schon geschafft oder verkauft etwas.

### Und der Fund, der es auflöst

Draths eigenes Dokument nennt in Abschnitt 7 als Datenquelle für **Agent 2** — also genau unseren
Agenten — wörtlich:

> *„Karriere- und Business-Netzwerke | Positionswechsel von Entscheidungsträgern,
> **Stellenausschreibungen** | Agent 2"*

**Wir haben diese Quelle gestrichen.** In `CLAUDE.md` steht unter „Ausdrücklich NICHT in v1" das
LinkedIn-Scraping — und mit ihm ist die ganze Zeile weggefallen. Der Denkfehler: „Karriere-Netzwerke"
wurde als LinkedIn und Xing gelesen. Eine Stellenanzeige bei der **Bundesagentur für Arbeit** ist
aber kein Netzwerkprofil, sondern eine öffentliche Bekanntmachung.

Der Standard-Praxis-Agent hat unabhängig davon dieselbe Quellenart als wichtigste identifiziert:
Dealfront führt Stellenanzeigen unter seinen Auslösern, ein deutscher Anbieter baut daraus ein
Produkt speziell für Personalberatungen (85 Mio. Anzeigen jährlich). Seine Formulierung trifft den
Kern: eine ausgeschriebene Stelle ist **bezahlter statt interpretierter Wille**.

Der Medien-Agent hat den Zugang geprüft: `arbeitsagentur.de/jobsuche` erzeugt die Trefferliste
serverseitig (also ohne JavaScript lesbar), Arbeitgeber und Ort stehen im Quelltext, und die
`robots.txt` gibt alles frei.

## Entscheidung

1. **Die Quellenstrategie bekommt drei Säulen statt einer.**

   | Säule | Was sie liefert | Warum sie trägt |
   |---|---|---|
   | **Wirtschafts- und Fachpresse** (bisher) | Den Anlass: Fusion, Führungswechsel, Umbau | Bleibt nötig, reicht allein aber nicht — belegt durch die Nullzählung |
   | **Stellenanzeigen** (neu) | Den *bezahlten* Willen: „Leiter Organisationsentwicklung", „Head of People and Culture", „Referent Kulturwandel" | Eine geschaffene Stelle ist ein bewilligtes Budget. Draths Abschnitt 7 sieht sie ausdrücklich vor |
   | **Tarif- und Gewerkschaftsmeldungen** (neu) | Die *einklagbare* Zusage: Zukunftstarifverträge koppeln Beschäftigungssicherung an Qualifizierung | Trennt Kostenmaßnahme von begleitetem Wandel schärfer als jede Formulierung. IG-Metall-Presse ist frei |

2. **Stellenanzeigen ausschließlich über `arbeitsagentur.de/jobsuche`**, und nur über die normale
   serverseitige Suche. **Keine inoffizielle Schnittstelle**, kein Abgriff kommerzieller Jobbörsen.
   Begründung: Die Bundesagentur bietet keine offizielle Schnittstelle an, die kursierende
   inoffizielle ist rechtlich ungeklärt, und die Nutzungsbedingungen kommerzieller Portale
   (geprüft wurde `stepstone.de`) sind ungeklärt. Was `robots.txt` freigibt und eine Suchmaschine
   ohnehin indexiert, ist ein anderer Vorgang als das Abgreifen einer API.

3. **Zwei harte Regeln aus ADR-0016 werden durch amtliche Quellen ersetzt**, statt sie selbst zu
   pflegen — das entspricht der HDS-Reihenfolge amtlich vor etabliert vor Selbstbau:

   | Bisher geplant | Jetzt | Warum |
   |---|---|---|
   | `config/boersennotiert.yaml` mit DAX/MDAX/SDAX/TecDAX | **ESMA FIRDS**, tägliche freie Datei aller EU-gehandelten Instrumente | Indexlisten sind nur eine Teilmenge; eine notierte Firma außerhalb der vier Indizes wäre durchgerutscht |
   | `config/branchen_ausschluss.yaml` als Wortliste | **BaFin-Unternehmensdatenbank**, amtliche Positivliste, täglich aktualisiert | Eine Wortliste findet „Kreissparkasse" und übersieht die Vermögensverwaltung mit Fantasienamen |

4. **Fünfzehn geprüfte Domains kommen dazu**, alle mit echtem Artikelabruf belegt
   (`quellen-erweiterung-medien.md`). Darunter `pressebox.de` und `openpr.de`: Ihre frühere
   Verwerfung beruhte auf einem 403 beim **direkten** Abruf — dem falschen Prüfweg, weil unsere
   Suche serverseitig läuft.

5. **Zwei bestehende Domains fliegen raus:** `manager-magazin.de` ist für automatisierte Zugriffe
   gesperrt (Suche und Abruf scheitern beide), und die Unternehmensmeldungs-Rubrik von
   `mittelstand-nachrichten.de` endet im **Juli 2025**. Beide standen als geprüft in der Liste.

## Konsequenzen

**Positiv:**

- Das Signal wird **härter, nicht weicher**: Eine geschaffene Stelle und ein unterschriebener
  Tarifvertrag sind belastbarer als eine Pressemitteilungsformulierung.
- Wir kehren zu Draths eigenem Konzept zurück, statt davon abzuweichen. Das ist im Kundengespräch
  eine Stärke, kein Eingeständnis.
- Zwei selbstgepflegte Listen entfallen zugunsten amtlicher Quellen, die sich täglich selbst
  aktualisieren.
- Die Nullzählung ist ein **Verkaufsargument**: Für unter einen Dollar Recherche wurde eine Lücke
  gefunden, die in einer 15-seitigen Spezifikation nicht auffiel — bevor jemand Zeit investiert hat.

**Negativ / Tradeoff:**

- **Noch nicht gemessen.** Die drei neuen Quellenarten sind identifiziert, nicht gezählt. Ob sie
  wöchentlich genug hergeben, weiß erst der erste echte Lauf. Dieser ADR behebt eine belegte
  Fehlannahme; er belegt noch keine neue.
- Der Zielgruppenfilter bleibt hart: Auch bei Stellenanzeigen fallen Konzerne, Banken und
  PE-Portfolios heraus.
- **Maschinenbau und Pharma bleiben dünn.** `vdma.org` scheidet technisch aus (Artikel erst per
  JavaScript erzeugt, unser Abruf kann das nicht), und für Pharma ist nur der Verband `vfa.de`
  frei, der über Politik statt über einzelne Hersteller berichtet.
- Stellenanzeigen sind personenbezogen unkritisch (es geht um Positionen, nicht um Personen), aber
  die Quellenerweiterung gehört in `PRIVACY.md` nachgetragen.
- **Private Equity bleibt unlösbar**, jetzt mit Rechtsgrund: Das Transparenzregister ist seit dem
  EuGH-Urteil vom 22.11.2022 geschlossen (§ 23 Abs. 1 Nr. 3 GwG), automatisierter Zugang ist
  Behörden vorbehalten. Ebenso das Handelsregister: § 9 Abs. 1 HGB erlaubt Einsicht nur „durch
  einzelne Abrufe", § 52 HRV verpflichtet die Justiz, Sammelabrufe technisch zu verhindern.
- **Die Mitarbeiterzahl bleibt eine Schätzung.** Sie ist zwar Pflichtangabe (§ 285 Nr. 7 HGB), aber
  die Offenlegungsfrist von einem Jahr macht die Werte 12 bis 24 Monate alt, es gibt keine
  Abrufschnittstelle, und Personengesellschaften fehlen ganz — dort sitzt ein Teil des
  Familienmittelstands.

Folge-Aufgaben: `config/domains.yaml` um die geprüften Neuzugänge erweitern und die zwei toten
Einträge entfernen; `config/suchauftraege.yaml` um Stellenanzeigen- und Tarif-Aufträge ergänzen;
ADR-0016 Punkt 1 auf FIRDS und BaFin umstellen; ADR-0002 mit Änderungsvermerk versehen; die vier
Recherchedateien in `CLAUDE.md` verlinken; `PRIVACY.md` um die neuen Quellenarten ergänzen; die
Nullzählung in die Kundenunterlage aufnehmen.

## Alternativen erwogen

- **Bei der reinen Pressestrategie bleiben** — verworfen. Null Treffer in acht Wochen sind kein
  Feinjustierungsproblem.
- **Das Kernkriterium aufweichen und strukturelle Auslöser allein gelten lassen** — verworfen. Das
  wäre genau das, was Drath ausdrücklich nicht will („Rein kostengetriebene Restrukturierungen
  ohne erkennbaren Bezug… gelten nicht als Zielsignal") und was jeder Anbieter am Markt bereits
  liefert. Damit verlöre das Produkt sein einziges Unterscheidungsmerkmal.
- **Auszeichnungen als Hauptsignal** — verworfen. Sie zeigen den fertigen Zustand, nicht den
  Anfang, und die Teilnehmerlisten sind nicht öffentlich.
- **Kommerzielle Stellenanzeigen-Datenbank zukaufen** — verworfen für v1: kostenpflichtig, und das
  Projekt hat kein Budget. Bleibt eine Option für den Produktivbetrieb.

## Bezug

- Ändert: ADR-0002 (Quellen), ADR-0016 (harte Regeln, Punkt 1)
- Verwandte ADRs: ADR-0010 (nur ANBAHNUNG), ADR-0015 (Quellenlage Kultursignale)
- Quelle: Kundendokument Agent-Farm, Abschnitt 7 (Datenquellen-Tabelle, Zeile „Karriere- und
  Business-Netzwerke")
- Code: `config/domains.yaml`, `config/suchauftraege.yaml`, `scanner/rules.py`
