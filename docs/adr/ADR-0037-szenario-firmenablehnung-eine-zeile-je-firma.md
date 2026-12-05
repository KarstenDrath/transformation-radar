# ADR-0037 — Transformationsszenario, Ablehnung für die ganze Firma, eine Zeile je Firma

- Status: Akzeptiert
- Datum: 2026-12-05
- Bezug: ergänzt ADR-0034 (nur Fälle mit Szenario) und ADR-0036 (Grund als Kategorie);
  präzisiert ADR-0031 (freigegebene Zeilen bleiben); Konfiguration `config/lauf.yaml`
  (`anlass_ohne_szenario`, `firmenname_fuellwoerter`) und `config/ablehnungsgruende.yaml`
  (`gilt_fuer_firma`); Code `scanner/report.py`, `scanner/excel.py`, `scanner/gruende.py`

## Kontext

**Im Klartext: Die Mappe vom 16.11.2026 zeigte Fälle, die schon abgelehnt waren, dieselbe
Firma mehrfach und viele Treffer ohne echten Anlass. Die Spalte mit dem Szenario war da,
hieß aber „Phase“ und wurde nicht als solche erkannt.**

Auswertung am 05.12.2026, an der Mappe vom 16.11.2026 (92 Zeilen, 72 abgelehnt) und an allen
158 Entscheidungen in der Datenbank:

- **Anlassart „sonstiges“: 53 abgelehnt, 1 freigegeben.** Die übrigen Anlassarten liegen weit
  darüber: Reorganisation 11 zu 5, Führungswechsel 47 zu 7, Fusion 23 zu 2.
- **Eine Ablehnung galt nur für die eine Meldung.** Brunnhuber (Insolvenz) und HENN (zu klein)
  kamen mit einer neuen Meldung zurück in die Liste.
- **Dieselbe Firma stand mehrfach in der Liste.** O2 Telefónica und Tegut je zweimal, weil zwei
  Berichte über denselben Vorgang als zwei Ereignisse abgelegt waren. Dazu Namensvarianten als
  getrennte Firmen: „Dr. Beckmann Group“ und „Dr. Beckmann“, dreimal Laurens Spethmann.
- **Eine Freigabe ging verloren.** Die Regelstufe prüft den Bestand bei jedem Lauf neu. Am
  05.12.2026 schloss sie die freigegebene Meldung zu Wortmann KG wegen der Altersgrenze aus.
  Der Bericht nahm dann das Regelurteil statt der Bewertung, und die Zeile verschwand. Sie
  stand nicht einmal mit dem Hinweis „freigegeben“ im Blatt „Aussortiert“. Das widerspricht
  ADR-0031.

## Entscheidung

1. **Die Spalte „Phase“ heißt „Transformationsszenario“.** Die Werte sind „Transformation
   anstehend“, „Transformation abgeschlossen“ und „Transformation gescheitert / Krise“.
   Ohne Szenario steht dort „kein Szenario erkennbar“. Das sind dieselben drei Kategorien wie
   bisher (ANBAHNUNG, ERFOLG, KRISE), nur in den Worten, in denen der Auftraggeber sie nennt.
2. **Eine Freigabe schlägt einen späteren Regelausschluss.** Hat der Leser eine Meldung
   freigegeben, zählt für den Bericht ihre inhaltliche Bewertung, auch wenn die Regelstufe
   sie danach ausschließt.
3. **Gründe, die das Unternehmen beschreiben, gelten für die ganze Firma.** In
   `config/ablehnungsgruende.yaml` sind das „zu klein“, „Zielgruppe ausgeschlossen“ und
   „bereits Kunde“ (`gilt_fuer_firma: true`). Eine spätere Meldung zur selben Firma kommt nicht
   in die Kandidatenliste, sondern steht im Blatt „Aussortiert“, mit Verweis auf Fund-Nr. und
   Datum der Ablehnung. „Insolvenz“ ist bewusst ausgenommen: Auf eine Insolvenz folgt oft ein
   neuer Eigentümer oder ein Sanierungsplan, also genau der Anlass, den das Radar sucht. Wer
   eine Firma trotzdem verfolgen will, gibt die neue Meldung frei.
4. **Eine Zeile je Firma.** Erkannt wird die Firma am Namen, nicht nur an der internen
   Firmennummer: ohne Rechtsform und ohne die Füllwörter aus `firmenname_fuellwoerter`
   (Gruppe, Group, Holding, …). Die am besten bewertete Zeile steht für die Firma, jede weitere
   steht im Blatt „Aussortiert“ mit Verweis auf sie. ADR-0031 gilt weiter: Eine freigegebene
   Zeile bleibt neben einer neueren Meldung stehen. Neu ist nur, dass von zwei freigegebenen
   Zeilen derselben Firma die bessere bleibt.
5. **Anlassart „sonstiges“ trägt kein Szenario.** Solche Meldungen stehen im Blatt
   „Aussortiert“, gleich welches Szenario die Bewertung vergeben hat. Die Liste der
   Anlassarten steht in `anlass_ohne_szenario`. Eine freigegebene Zeile bleibt.

Keiner der fünf Punkte ändert einen Prompt oder kostet einen Modellaufruf. Die Bewertung selbst
bleibt, wie sie ist. Geändert wird nur, was der Bericht daraus zeigt.

## Konsequenzen

**Positiv:**

- Die Liste zeigt jede Firma einmal, und einmal Abgelehntes kommt nicht wieder.
- Nichts verschwindet lautlos: Jede aussortierte Zeile steht mit Grund im Blatt „Aussortiert“.
- Gemessen in einer Simulation auf einer Kopie der Datenbank vom 05.12.2026 (ohne Modellaufrufe
  und ohne Website-Abruf): siehe Abschnitt „Messung“.

**Negativ / Tradeoff:**

- Der Namensabgleich kann zwei verschiedene Firmen zusammenlegen, wenn sie sich nur in einem
  Füllwort unterscheiden. Darum stehen in der Liste nur Wörter, die keine eigene Firma
  bezeichnen. „Fiege Digital“ und „Fiege-Gruppe“ bleiben zwei Firmen.
- Ein freigegebener Fall mit Notiz kann ins Blatt „Aussortiert“ rutschen, wenn dieselbe Firma
  eine zweite, besser bewertete freigegebene Zeile hat. Die Notiz bleibt in der Datenbank.
- Eine Ablehnung „zu klein“ hält auch dann, wenn die Firma wächst. Abhilfe: die neue Meldung
  freigeben.

## Alternativen erwogen

- **Ablehnung per Firmennummer statt per Namen übertragen.** Verworfen, weil die
  Firmenerkennung Namensvarianten als getrennte Firmen anlegt. Die Liste hätte dann genau die
  Fälle weiter gezeigt, über die sich der Leser beschwert hat.
- **Führungswechsel schärfer fassen.** Das verlangt eine Änderung des Prompts und damit eine
  Messung (Projektregel 5). Es wird gesondert entschieden.
- **Firmen ohne bekannte Größe nach unten sortieren.** Das berührt ADR-0034 und wird gesondert
  entschieden.

## Messung

Simulation vom 05.12.2026 auf einer Kopie der Datenbank, Lauf 157, ohne Modellaufrufe:

- Programmstand vor dieser Entscheidung: 27 Zeilen, darunter O2 Telefónica zweimal. Die
  freigegebene Meldung zu Wortmann KG fehlte.
- Programmstand mit dieser Entscheidung: 27 Zeilen, jede Firma einmal. Wortmann KG steht wieder
  in der Liste. Fünf Zeilen gingen nach „Aussortiert“: vier weitere Meldungen zu Firmen, die
  schon eine Zeile haben (O2 Telefónica, Schott, GWSPA, Schleich), und POS Tuning wegen der
  früheren Ablehnung „zu klein“. Anlassart „sonstiges“ traf in diesem Bestand keine Zeile, die
  nicht schon wegen fehlenden Szenarios aussortiert war. Valantic bleibt als freigegebene
  Zeile.

## Bezug

- Verwandte ADRs: ADR-0025, ADR-0031, ADR-0034, ADR-0035, ADR-0036
- Code: `scanner/report.py` (`firmenschluessel`, `_abgelehnte_firmen`, `_LETZTE_BEWERTUNG_SQL`),
  `scanner/excel.py`, `scanner/gruende.py`
