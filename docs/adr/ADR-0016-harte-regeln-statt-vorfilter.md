# ADR-0016 — Harte Regeln vor der KI, und der Modell-Vorfilter entfällt

- Status: Akzeptiert, **teilweise geändert durch
  [ADR-0020](ADR-0020-ki-firmenerkennung-vor-den-regeln.md)** (08.08.2026) und
  **[ADR-0022](ADR-0022-vorauswahl-oeffnen.md)** (09.08.2026)
- **Änderungsvermerk 09.08.2026:** Punkt 2 dieses ADR („Die Stufe `screen` entfällt") gilt nicht
  mehr unverändert. Eine billige Vorstufe ist unter dem Namen `triage` zurückgekehrt — aber mit
  einer anderen Frage. `screen` prüfte Zielgruppen-Kriterien (börsennotiert, Private Equity,
  Größe); die bleiben hart entschieden, daran ändert sich nichts. `triage` prüft nur die
  Textsorte: Organisations-Meldung oder Rauschen. Und sie liest 1500 statt der vollen Zeichen,
  wodurch die Kostenrechnung dieses ADR (Faktor zwei) zu Faktor fünfzig wird. Ausgelöst hat die
  Änderung die in diesem ADR selbst genannte Bedingung: die Fundmenge ist gewachsen — auf 598
  Artikel je Lauf, von denen die Stichwortliste 32 behielt.
- Datum: 2026-08-06
- Zur Entscheidung gestellt: ob die Stufe ihren Nutzen und damit ihre Kosten wert
  ist oder nicht. Hauptsache das Ergebnis ist das, was wir wollen."*
- **Ändert ADR-0005** (Modell-Kaskade: Vorfilter auf Haiku) und **ADR-0011** (Ausschlusskriterien
  Gruppe A wurden in `screen` geprüft)
- Anlass am 06.08.2026: Es braucht mechanische, nachvollziehbare Regeln, damit es
  nicht am Prompt scheitert."*

## Kontext

**Im Klartext: Alles, was sich ohne Urteil entscheiden lässt, wird künftig im Programm entschieden —
mit Listen und Vergleichen, nicht mit einer Frage an die KI. Und weil danach für den billigen
Vorfilter nur noch Urteilsfragen übrig bleiben, für die er nie gedacht war, entfällt er.**

Bisher prüfte die Stufe `screen` fünf Kriterien per Modellaufruf: Hauptsitz Deutschland, Größe
zwischen 100 und 50.000, Börsennotierung, Private-Equity-Eigentümerschaft, Finanzdienstleistung.

ADR-0005 begründet das ausdrücklich damit, dass diese Fragen leicht seien:

> *„Der Zielgruppen-Vorfilter ist mechanisch … Das sind Nachschlage-Entscheidungen, kein Urteil."*

Das ist richtig beobachtet — und führt zum gegenteiligen Schluss: **Wenn es Nachschlage-Entscheidungen
sind, soll auch nachgeschlagen werden, statt zu fragen.** Ein Sprachmodell zu fragen, ob die
Deutsche Telekom börsennotiert ist, ist eine Schätzung. Ein Blick in eine Indexliste ist eine
Antwort.

### Warum das kein reines Sparthema ist

Drei Befunde vom 06.08.2026, in dieser Reihenfolge nach Gewicht:

**Erstens, Qualität.** ADR-0005 nennt den Vorfilter selbst *„die gefährlichste Stelle der ganzen
Kaskade: Was Stufe 2 verwirft, kann Stufe 3 nicht retten."* Ein Fehler dort erzeugt keine
Fehlermeldung, sondern nur weniger Ergebnisse — und niemand merkt, was fehlt. Diese Gefahr trägt
ausgerechnet das schwächste Modell im System.

**Zweitens, Zuständigkeit.** Sobald die harten Regeln die nachschlagbaren Kriterien übernehmen,
bleiben dem Vorfilter nur die Urteilsfragen: Wie groß ist eine unbekannte Firma? Wem gehört sie?
Das ist genau die Art Frage, für die ADR-0005 ihn **nicht** vorgesehen hat.

**Drittens, Kosten — und die sind das schwächste Argument.** Nachgerechnet mit den belegten Preisen
kostet der Vorfilter mehr, als er spart, weil Haiku denselben Artikeltext lesen muss wie Sonnet und
nur halb so wenig kostet (Faktor zwei, nicht Faktor zehn):

| | Rechnung | Summe je Lauf |
|---|---|---|
| Mit Vorfilter | 40 × Haiku (0,12) + 25 × Sonnet (0,125) | 0,245 USD |
| Ohne Vorfilter | 40 × Sonnet | 0,20 USD |

Eine Modell-Kaskade lohnt bei Tausenden von Funden. Bei vierzig frisst sie ihren eigenen Vorteil.

### Das Gegenargument aus ADR-0005, und warum es nicht mehr trägt

ADR-0005 verwarf „alles auf Sonnet" mit dem Trennschärfe-Argument:

> *„Der Vorfilter beantwortet eine andere Art von Frage als das Kernkriterium, und beides in einem
> Prompt zu vermischen macht beide Teile schlechter messbar."*

Das wäre richtig, wenn beide Fragen zu **einer** Antwort verschmölzen. Sie tun es nicht: Das
erzwungene Antwortformat (ADR-0004) bekommt **getrennte Felder** — eines für die Firmen-Passung,
eines für das inhaltliche Urteil. Beide bleiben einzeln gegen das Eval-Set messbar, und zwar besser
als vorher, weil beide Urteile jetzt am **selben** Text hängen statt an zwei Aufrufen.

## Entscheidung

1. **Neue Stufe `rules` vor jedem Modellaufruf**, umgesetzt in `scanner/rules.py`. Sie fragt kein
   Modell. Geprüft wird gegen Listen und Zeichenvergleiche in `config/`:

   | Kriterium | Wie hart entschieden wird |
   |---|---|
   | Börsennotierung | Namensabgleich gegen `config/boersennotiert.yaml` (DAX, MDAX, SDAX, TecDAX plus bekannte notierte Familienunternehmen) |
   | Finanzdienstleistung | Wortliste in `config/branchen_ausschluss.yaml` (Bank, Sparkasse, Volksbank, Versicherung, Kapitalanlage, Vermögensverwaltung, Leasing) |
   | Private Equity | Liste bekannter Beteiligungsgesellschaften und ihrer deutschen Portfoliofirmen in `config/pe_gesellschaften.yaml` — **ausdrücklich unvollständig**, siehe Konsequenzen |
   | Rechtsform-Hinweis | Aus dem Firmennamen: „SE", „AG", „KGaA" als Kapitalmarkt-Hinweis; kein Ausschluss für sich allein, sondern ein Merkmal in `company_facts` |
   | Alter der Meldung | `page_age` aus dem Suchergebnis gegen die Höchstgrenze in `config/lauf.yaml`. Die Websuche kennt **keinen** Zeitraum-Parameter, deshalb wird hier gefiltert |

   Ergebnis wird als Zeile in `assessments` mit `stufe='rules'` geschrieben — auch Ablehnungen,
   mit dem Namen der Regel als Begründung.

2. **Die Stufe `screen` entfällt.** Kein Haiku-Aufruf, kein `prompts/screen_v1.md`, kein
   `scanner/screen.py`. Der Wert `'screen'` bleibt im Feld `assessments.stufe` erlaubt, damit ein
   späterer Wiedereinbau keine Schema-Änderung braucht.

3. **Die verbleibenden Kriterien aus ADR-0011 Gruppe A wandern nach `classify`**, in eigene Felder
   des erzwungenen Antwortformats: `firma_hauptsitz_de`, `firma_groessenklasse`,
   `firma_eigentuemer`, jeweils mit eigener Begründung. Sie werden getrennt vom inhaltlichen Urteil
   gemessen.

4. **Reihenfolge im Formular: das inhaltliche Urteil steht vor dem Firmen-Urteil.** Damit soll
   verhindert werden, dass eine negative Firmen-Einschätzung das Kernkriterium einfärbt
   (Halo-Effekt). Ob das genügt, wird im Eval-Lauf geprüft — der Verdacht ist eine Einschätzung,
   keine Messung.

5. **ADR-0011 Gruppe B bleibt unverändert:** Das kategorieabhängige Insolvenz-Kriterium wird
   weiterhin **nach** der Bewertung als reine Feldlogik geprüft, ohne zweiten Modellaufruf.

6. **Kein Ausschluss löscht etwas.** Auch was die harten Regeln verwerfen, steht mit Grund im
   Bericht und ist über die Review-Warteschlange freigebbar (ADR-0013).

## Konsequenzen

**Positiv:**

- Die gefährlichste Stelle der Kaskade verschwindet: Kein schwaches Modell entscheidet mehr über
  das, was das starke nie zu sehen bekommt.
- Was hart entscheidbar ist, wird hart entschieden. Die Börsennotierung der Deutschen Telekom hängt
  nicht mehr davon ab, wie ein Prompt formuliert ist.
- Ein Prompt weniger, eine Stufe weniger, ein Fehlerort weniger.
- Die harten Regeln sind **prüfbar ohne KI-Aufruf** — ein normaler Test genügt, und er kostet nichts.
- Billiger als vorher, obwohl das nicht der Grund war.

**Negativ / Tradeoff:**

- **Die PE-Liste ist unvollständig und bleibt es.** Es gibt keine frei zugängliche vollständige
  Liste deutscher Portfoliounternehmen. Was die Liste nicht kennt, muss das Modell schätzen — und
  diese Schätzung ist schwächer als ein Nachschlagen. Das gehört als Befund an den Kunden, nicht
  stillschweigend in den Code.
- Listen veralten. Ein Börsengang oder ein Verkauf ändert die Lage, ohne dass jemand es merkt.
  Deshalb trägt jede Liste ein `stand`-Datum, und die Prüfung gehört in die halbjährliche Pflege.
- Der Halo-Effekt ist ein neues, wenn auch kleineres Risiko (Punkt 4). Er ist messbar, das
  unsichtbare Wegwerfen war es nicht.
- Wenn die Fundmenge stark wächst — etwa weil der Kunde viele Domains ergänzt — kann eine
  Vorfilterstufe wieder sinnvoll werden. Der Schema-Wert bleibt deshalb erhalten.

Folge-Aufgaben: `scanner/rules.py`; die drei Listen in `config/` mit Stand-Datum; Schritt 7 aus der
Plan-Datei entfernen; Schritt 5 um die Firmen-Felder erweitern; ADR-0005 und ADR-0011 mit
Änderungsvermerk versehen; PE-Unvollständigkeit in die Kundenunterlage aufnehmen.

## Alternativen erwogen

- **Vorfilter behalten, harte Regeln zusätzlich davorschalten** — verworfen. Dann bliebe eine Stufe
  bestehen, deren eigene Begründung entfallen ist, und mit ihr das unsichtbare Wegwerfen.
- **Harte Regeln erst nach der Bewertung** — verworfen. Dann liest das teure Modell auch Texte über
  Banken und Konzerne, die von vornherein ausgeschlossen sind.
- **Alle Kriterien hart entscheiden, ohne Modell** — verworfen, geht nicht. Mitarbeiterzahl und
  Eigentümerstruktur stehen selten strukturiert im Artikeltext.
- **Vorfilter auf Sonnet statt Haiku** — verworfen. Löst das Trennschärfe-Argument nicht und kostet
  einen zweiten vollen Aufruf über denselben Text.

## Bezug

- Ändert: ADR-0005 (Kaskade), ADR-0011 (Gruppe A)
- Verwandte ADRs: ADR-0004 (erzwungenes Format), ADR-0006 (Eval-Set), ADR-0013 (Ventil)
- Code: `scanner/rules.py`, `scanner/classify.py`, `config/boersennotiert.yaml`,
  `config/branchen_ausschluss.yaml`, `config/pe_gesellschaften.yaml`
