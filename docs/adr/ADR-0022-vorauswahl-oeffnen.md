# ADR-0022 — Die Vorauswahl öffnen: alles speichern, ein billiges Modell sortiert sichtbar aus

- Status: Akzeptiert
- Datum: 2026-08-09
- Entscheidung von der Auftraggeber: *„es muss offener sein, die Quellen die kommen usw. also besser und
  weniger blockieren, lieber die KI-Auswertung machen und werfen als dass sie nicht genommen
  werden."*
- **Ändert ADR-0016 Punkt 2** (der Modell-Vorfilter entfiel) und **ADR-0002** (die Stichwortliste
  als Türsteher der Erfassung)
- **Erfüllt die Bedingung, die ADR-0016 selbst gesetzt hat:** *„Wenn die Fundmenge stark wächst …
  kann eine Vorfilterstufe wieder sinnvoll werden. Der Schema-Wert bleibt deshalb erhalten."*

## Kontext

**Im Klartext: Am Eingang stand bisher ein Türsteher mit einer Namensliste. Wer nicht draufstand,
kam nicht rein — auch wenn er offensichtlich dazugehörte. Künftig kommt jeder rein und wird
aufgeschrieben; ein billiges Modell schaut sich jeden an und sagt, ob er weiterdarf. Wegwerfen ist
erlaubt, unsichtbar wegwerfen nicht.**

### Der gemessene Schaden

`scripts/messe_quellenausbeute.py`, gemessen am 09.08.2026 über 60 Tage:

| Beobachtung | Zahl |
|---|---|
| Artikel in den freien Feeds | 431 |
| Davon behält die Stichwortliste | 19 (4,4 %) |
| Davon nachweislich zu Unrecht verworfen | 26 |
| Trefferquote der Wortliste, geschätzt | rund 42 % (19 von 45) |

Die Ursache ist strukturell, nicht eine Frage der Pflege: Die Liste kennt das Substantiv
„Übernahme", deutsche Schlagzeilen schreiben aber „übernimmt". Sie liest zudem nur Titel und
Anriss (`scanner/collect.py:583`), nie den Volltext — ein Artikel, der erst im vierten Absatz vom
Führungsprogramm berichtet, wird nie gespeichert.

Entscheidend ist nicht die Höhe des Verlusts, sondern seine **Unsichtbarkeit**. Ein verworfener
Artikel hinterlässt keine Zeile in der Datenbank. Was der Türsteher abweist, kann niemand prüfen,
niemand freigeben und niemand zählen. Das widerspricht ADR-0013 („kein Ausschluss löscht etwas")
an der einen Stelle, an der die Regel bisher nicht galt.

### Was die Fachwelt sagt — beide Seiten

**Für einen Stichwort-Vorfilter** spricht die Praxis. Ein Job-Klassifikator senkte damit das
Volumen um 75 % und verlor dabei *„only a handful"* echter Treffer
([teotti.com](https://teotti.com/how-to-increase-recall-on-a-job-classifier-with-heuristics-ml-and-a-smarter-llm/)).
Derselbe Bericht nennt aber genau unseren Fehler beim Namen: *„Title-only filters missed ambiguous
roles"* — und empfiehlt, Stichworte auf Titel **und** Beschreibung anzuwenden, nicht nur auf den
Titel.

**Gegen einen Stichwort-Vorfilter** spricht Anthropic für genau diese Aufgabenart:
*„Traditional ML approaches often rely on bag-of-words models or simple pattern matching. Claude
excels at understanding and applying underlying rules when classes are defined by conditions rather
than examples."* Das Kundenkriterium dieses Projekts ist eine Bedingung („erkennbarer Wille der
Führung"), kein Wortschatz. Zur Textmenge hält Anthropic Titel plus kurze Beschreibung für
ausreichend: *„aiming for 90%+ accuracy with just the ticket title and a brief description"*
([Ticket routing guide](https://platform.claude.com/docs/en/docs/about-claude/use-case-guides/ticket-routing)).

### Der Punkt, an dem sich die beiden Seiten entscheiden: die Menge

Ein Stichwort-Vorfilter existiert, **weil das Volumen sonst unbezahlbar wird**. Im zitierten
Praxisfall waren es 125.000 Datensätze. Hier sind es 431 je Lauf.

**Korrigierte Fassung vom 09.08.2026, nach der Messung.** Die zuerst hier stehende Schätzung von
0,30 USD war um Faktor sieben zu niedrig, weil sie den System-Prompt vergaß: Er ist 4.822 Zeichen
lang und wird bei **jedem** Aufruf mitgeschickt, weil `scanner/claude.py:502` ihn ohne
`cache_control` übergibt. Die Zahlen unten sind gemessen, nicht gerechnet
(`data/messung-triage.db`, 598 Artikel).

| | Rechnung | Summe je Lauf |
|---|---|---|
| Haiku-Triage über **alle** Artikel | 598 Artikel, gemessen | **2,12 USD** |
| davon allein der 598-mal wiederholte System-Prompt | 598 × rund 1.380 Token | rund 0,83 USD (39 %) |
| Alle Artikel direkt auf Sonnet bewerten | 598 × 0,04 USD | 23,92 USD |
| Bisher: was die Wortliste behielt | 32 × 0,04 USD | 1,28 USD |

Der Schluss trägt trotz des Rechenfehlers, weil der Abstand groß genug ist: 2,12 USD gegen
23,92 USD ist Faktor elf. Die Vorstufe rechnet sich, nur weniger deutlich als behauptet.

**Zwei belegte Hebel bleiben liegen und gehören in einen eigenen Schritt** (weil beide
`scanner/claude.py` berühren und damit alle Stufen, und weil jede Prompt-Änderung eine
vollständige Neubewertung auslöst — die zahlt man besser einmal):

1. **Prompt-Zwischenspeicher.** Der System-Prompt ist 598-mal identisch. Einmal schreiben plus
   597-mal lesen kostet rund 0,08 statt 0,83 USD — **Ersparnis rund 0,75 USD je Lauf**.
2. **Kürzere Begründungen.** Der Prompt verlangt „ein Satz", das Modell liefert im Mittel
   483 Zeichen. Auf die verlangte Länge gebracht: rund 0,35 USD weniger.

Zusammen brächte das die Triage auf etwa 1,00 USD je Lauf.

### Warum das kein Rückfall hinter ADR-0016 ist

ADR-0016 schaffte die Stufe `screen` ab, weil sie **die falsche Frage** stellte: Sie prüfte
Zielgruppen-Kriterien (börsennotiert? Private Equity? Mitarbeiterzahl?) — Nachschlagefragen, die
seither hart gegen Listen entschieden werden. Das bleibt richtig und bleibt unverändert.

Die neue Stufe `triage` stellt eine andere Frage: **Ist das überhaupt eine Unternehmensmeldung mit
einem Ereignis, oder ist es Rauschen?** Das ist eine Textsortenfrage, keine Nachschlagefrage — und
damit genau die Art Aufgabe, für die Anthropic das kleinste Modell empfiehlt. Zwei weitere
Unterschiede zum alten `screen`:

1. `screen` las den vollen Artikeltext und kostete deshalb fast so viel wie die Kernbewertung
   (ADR-0016: „Faktor zwei, nicht Faktor zehn"). `triage` liest 1500 Zeichen und kostet
   ein Fünfzigstel.
2. `screen` warf unsichtbar weg — ADR-0016 nennt das „die gefährlichste Stelle der ganzen
   Kaskade". `triage` schreibt jede Ablehnung mit Begründung in `assessments` und macht sie über
   die Review-Warteschlange freigebbar (ADR-0013).

## Entscheidung

1. **`collect` verwirft nichts mehr.** Jeder Artikel aus dem Direktabruf wird in `findings`
   gespeichert. Die Wortliste aus `config/kandidatenfilter.yaml` bleibt bestehen, wirkt aber nur
   noch als **Merkmal**: Sie liefert die Anlassart und ihre Trefferliste als Hinweis für die
   folgenden Stufen. Der Schalter `modus` in derselben Datei stellt das alte Verhalten
   (`tuersteher`) ohne Code-Änderung wieder her.

2. **Neue Stufe `triage` vor `identify`**, umgesetzt in `scanner/triage.py` nach dem Muster von
   `scanner/identify.py`. Modell: Haiku. Textmenge: Titel, Quelle und die ersten 1500 Zeichen.
   Erzwungenes Antwortformat mit vier Feldern: `relevant`, `anlassart`, `konfidenz`,
   `begruendung`.

3. **Im Zweifel wird durchgelassen.** Das steht als Anweisung im Prompt und zusätzlich als
   Programmregel: Ein `relevant: false` mit `konfidenz: niedrig` wird überstimmt, wenn die
   Wortliste eine Anlassart erkannt hat. Zwei schwache Nein ergeben kein starkes.

4. **Kein Ausschluss löscht etwas** — ADR-0013 gilt jetzt auch hier. Jede Triage-Entscheidung ist
   eine Zeile in `assessments` mit `stufe='triage'` und Begründung im Klartext.

5. **Ein Deckel steuert die Kosten, nicht die Notbremse.** `max_bewertungen_je_lauf` in
   `config/lauf.yaml` begrenzt, wie viele Funde je Lauf die teure Kernbewertung erreichen.
   Sortiert wird nach Triage-Konfidenz, bei Gleichstand ältester Fund zuerst. Was wartet, bleibt
   offen und kommt beim nächsten Lauf vorrangig dran — und die Wartezahl steht im Lauf-Protokoll.
   Ein stiller Deckel wäre derselbe Fehler wie der stille Türsteher.

6. **Abschaltbar.** `triage.aktiv: false` in `config/lauf.yaml` stellt den Zustand vor diesem ADR
   wieder her, genau wie es `identify.aktiv` für ADR-0020 tut.

## Konsequenzen

**Positiv:**

- Der unsichtbare Verlust verschwindet. Was aussortiert wird, ist zählbar, begründet und
  freigebbar — die Ausbeute wird damit erstmals messbar statt geschätzt.
- Die Vorauswahl versteht deutsche Flexionen und Komposita, ohne dass jemand eine Wortliste
  pflegt. Das Problem „`uebernahme` steht drin, `übernimmt` nicht" kann nicht wiederkehren.
- Die Wortliste wird vom Engpass zum Hinweis und behält ihren Wert für Anlassart und Scoring.
- Zwei schwache Nein überstimmen sich nicht mehr gegenseitig zu einem starken.

**Negativ / Tradeoff — ehrlich benannt:**

- **Es kostet Geld, wo vorher keins floss.** Gemessen 2,12 USD Triage je Lauf, und die
  Kernbewertung steigt von rund 1,7 auf 4,80 USD (Deckel bei 120 Fällen). Zusammen rund 7 USD je
  Lauf, bei wöchentlichem Betrieb rund 30 USD im Monat statt 7. Mit den beiden Hebeln oben
  ließen sich daraus rund 24 USD machen. **Das ist die ehrliche Zahl, und sie ist der Preis
  dafür, dass 566 statt 32 Artikel überhaupt angesehen werden.**
- **Ein zu strenger Prompt macht denselben Fehler wie die Wortliste, nur teurer.** Deshalb ist
  eine Trockenmessung vor dem ersten vollen Lauf Pflicht, und die Handprüfung von 20 abgelehnten
  Beispielen gehört dazu.
- **Die Datenbank wächst um rund 400 statt 20 Zeilen je Lauf.** Für SQLite bedeutungslos, für die
  Berichte nicht: Der Bericht muss die Triage-Ablehnungen von den inhaltlichen Ausschlüssen
  getrennt ausweisen, sonst wird das Blatt „Ausgeschlossen" unlesbar.
- **Ein zweites Modellurteil kann irren.** Anders als eine Wortliste ist es nicht reproduzierbar
  identisch. Dagegen hilft nur das Eval-Set (ADR-0006), das weiterhin fehlt.
- **Wenn die Fundmenge stark wächst** — etwa weil der Kunde viele Domains ergänzt —, wird die
  Rechnung oben irgendwann falsch. Bei rund 5.000 Artikeln je Lauf kostet allein die Triage
  3,50 USD. Dann ist eine billige Vorstufe vor der Triage wieder zu prüfen; die Wortliste steht
  dafür weiter bereit und muss nur der Schalter umgelegt werden.

## Alternativen erwogen

- **Die Wortliste erweitern** (Verbformen, Komposita, Kulturbegriffe ergänzen) — verworfen. Das
  war Schritt 2 des Vorgängerplans und behebt den Einzelfall, nicht die Bauart. Jede neue
  Formulierung in der deutschen Wirtschaftspresse erzeugt dieselbe Lücke erneut, und niemand
  merkt es, weil das Weggeworfene unsichtbar bleibt.
- **Gar nicht vorsortieren, alles direkt auf Sonnet bewerten** — verworfen. 17,20 USD je Lauf,
  über der Notbremse und ohne erkennbaren Qualitätsgewinn gegenüber einer Haiku-Vorstufe.
- **Die Triage in `identify` einbauen** statt als eigene Stufe — erwogen und knapp verworfen. Es
  wäre weniger Code und nur rund 0,30 USD teurer. Dagegen: ADR-0020 hält `identify` bewusst als
  eng umrissene Frage **ohne Werturteil**; Relevanz ist ein Werturteil. Getrennt bleiben beide
  einzeln gegen das Eval-Set messbar und einzeln justierbar, ohne dass eine Prompt-Änderung die
  jeweils andere Stufe neu auslöst.
- **Eine Wortliste auf dem Volltext statt nur auf Titel und Anriss** — verworfen als
  Zwischenlösung. Sie behebt den zweiten der drei Verlustgründe und keinen der beiden anderen,
  und sie kostet dieselbe Pflege wie heute.

## Bezug

- Ändert: ADR-0016 (Punkt 2, Vorfilter), ADR-0002 (Wortliste als Türsteher)
- Verwandte ADRs: ADR-0004 (erzwungenes Format), ADR-0005 (Kaskade), ADR-0006 (Eval-Set),
  ADR-0013 (Ventil), ADR-0020 (Firmenerkennung), ADR-0021 (Rangfolge)
- Intern geplant am 09.08.2026
- Code: `scanner/triage.py`, `scanner/collect.py`, `scanner/classify.py`,
  `prompts/triage_v1.md`, `config/kandidatenfilter.yaml`, `config/lauf.yaml`,
  `config/modelle.yaml`
