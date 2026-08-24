# ADR-0023 — Rangfolge statt Tor, und eine Auswertung, die man ohne Erklärung versteht

- Status: Akzeptiert
- Datum: 2026-08-09
- Entschieden: ueber Scoring und Rangfolge loesen, damit sich das auch am
  Ende hat und sauber rechnen kann"* und *„die Auswertungs-Excel müsste mal von Grund auf neu
  gebaut werden: 1. schön, 2. interaktiv, 3. sofort für jeden Laien verstanden werden kann"*
- **Ergänzt ADR-0012** (Score), **ergänzt ADR-0014** (Excel als Ausgabeformat)
- Anlass: Die Prüfung der Kundenspezifikation am 09.08.2026 legte eine echte Abweichung offen

## Kontext

**Im Klartext: Die Maschine hat bisher aussortiert, wo der Kunde sortieren wollte. Wer das
inhaltliche Kriterium nicht erfüllte, verschwand aus dem Bericht. Die Spezifikation verlangt aber
aufgeschrieben, dass solche Fälle weiter unten stehen sollen — nicht, dass sie verschwinden.**

### Die Abweichung, wörtlich belegt

Abschnitt 5.2 der Kundenspezifikation, Abgrenzungshinweis:

> *„Reine Kosten- oder Strukturmaßnahmen ohne erkennbaren Bezug zur Mitarbeiterdimension, etwa ein
> isolierter Stellenabbau ohne begleitendes Kultur- oder Führungsprogramm, werden nicht als
> Zielsignal gewertet und **fließen entsprechend niedriger in das Scoring ein**."*

Das ist eine **Rangfolge**. Gebaut war ein **Tor**: `scanner/report.py` nahm nur Zeilen mit
`ergebnis = 'zielsignal'` in die Kandidatenliste auf, alles andere erschien auf keinem einzigen
Blatt. Gemessen an der Produktivdatenbank vom 09.08.2026 hieß das: von 66 bewerteten Funden
erreichte **einer** den Bericht, 64 verschwanden spurlos.

Das ist derselbe Denkfehler wie der Türsteher aus ADR-0022, nur eine Stufe später — und er
erklärt, warum bisher fast nie etwas ankam.

### Warum ein Multiplikator und keine vierte Komponente

Naheliegend wäre gewesen, das inhaltliche Urteil als vierten Summanden neben Passung,
Signalstärke und Dringlichkeit zu stellen. Verworfen, weil ein Summand **überstimmbar** ist: Eine
reine Kostenmaßnahme bei einem perfekt passenden Unternehmen könnte dann vor einem echten
Kulturvorhaben bei einem mittelmäßig passenden landen. Genau die Reihenfolge, die die Spezifikation
ausschließen will.

Der Multiplikator garantiert sie: Ein Zielsignal steht immer über einem Nicht-Zielsignal
derselben Passung, und trotzdem geht nichts verloren.

## Entscheidung

1. **Neuer Faktor `kernkriterium_faktor`** in `config/scoring.yaml`. Er multipliziert den
   fertigen Score:

   | Urteil | Faktor | Bedeutung im Bericht |
   |---|---|---|
   | `zielsignal` | 1,0 | „Passt zum Kriterium" |
   | `ausnahme_freigegeben` | 1,0 | „Von Hand freigegeben" — der Mensch hat entschieden |
   | `unsicher` | 0,55 | „Unklar - bitte selbst ansehen" |
   | `kein_zielsignal` | 0,25 | „Ereignis ohne Menschen-Bezug" |

   Alle Werte geschätzt, nicht geeicht (ADR-0012 gilt unverändert).

2. **Das Tor entfällt.** Jeder bewertete Fund erscheint in der Kandidatenliste. Nur `weiter`
   (die Regeln haben durchgelassen, die Bewertung lief noch nicht) bleibt unberichtet, weil es
   dort nichts zu ordnen gibt.

3. **Kein Zeilenlimit mehr.** `bericht.max_kandidaten` steht auf 0. Die alte 10 stammt aus der
   Zeit, als ohnehin fast nichts ankam; bei einer sortierten und filterbaren Liste würde sie
   genau das wegschneiden, was die Rangfolge sichtbar macht.

4. **Gesprächsaufhänger nur oberhalb einer Schwelle.** `bericht.aufhaenger_ab_kernkriterium: 0.5`
   — ein Aufhänger kostet einen Modellaufruf, und für ein „Ereignis ohne Menschen-Bezug" wäre er
   Geld für einen Anruf, den niemand führt. Bei 192 Kandidaten spart das rund 5 USD je Lauf,
   ohne dass eine Zeile verschwindet. Statt eines Aufhängers steht dort ein Satz, der erklärt,
   warum keiner erzeugt wurde.

5. **Die Arbeitsmappe wird neu gebaut**, in einem eigenen Modul `scanner/excel.py`. `report.py`
   sammelt und ordnet, `excel.py` entscheidet über die Darstellung. Sechs Blätter mit
   Klartext-Namen: Übersicht, Kandidaten, Aussortiert, Unklar, Veränderungen, Technik.

   - **Schön:** eine Schrift (Arial), ein Strukturblau, Farbe nur dort, wo sie etwas bedeutet —
     Priorität und Bewertung. Nichts sonst ist eingefärbt, weil ein Blatt, auf dem alles
     hervorgehoben ist, nichts hervorhebt.
   - **Interaktiv:** Filter auf jeder Spalte, fixierte Kopfzeile, Farbskala auf der Priorität,
     Auswahlmenüs auf den beiden Spalten, die dem Leser gehören. Die Zähler auf der Übersicht
     rechnen mit `SUBTOTAL` und folgen damit dem Filter des Lesers.
   - **Für Laien:** Spaltenköpfe sind Fragen („Was ist passiert?", „Warum dieser Kandidat?"),
     kein Maschinenwort erreicht das Blatt (`zielsignal`, `fuehrungswechsel` und `ANBAHNUNG`
     werden übersetzt), die Priorität ist ein Prozentwert statt 0,643, und jedes Blatt beginnt
     mit einem Satz, der sagt, was es ist.

## Konsequenzen

**Positiv:**

- Der Bericht zeigt erstmals, was die Maschine tatsächlich gefunden hat. Von 66 bewerteten Funden
  erscheinen jetzt 34 statt 1 — sortiert, mit sichtbarer Begründung für jeden Platz.
- Die Reihenfolge folgt der Kundenspezifikation statt einer Erfindung von uns.
- Ein abgewerteter Fall bleibt prüfbar und über die Review-Warteschlange freigebbar (ADR-0013).
- Die Mappe ist ohne Begleiterklärung benutzbar. Das war Voraussetzung dafür, sie überhaupt an
  dem Auftraggeber zu geben.

**Negativ / Tradeoff:**

- **Die Liste wird lang.** 34 heute, bei offener Vorauswahl (ADR-0022) rund 192. Ohne Filter ist
  das unübersichtlich — die Interaktivität ist deshalb keine Kür, sondern trägt die Entscheidung.
- **Die Faktoren sind geraten.** 0,55 und 0,25 sind gesetzt, nicht gemessen. Ob ein unsicherer
  Fall wirklich gut doppelt so wertvoll ist wie ein verneinter, weiß erst das Eval-Set (ADR-0006).
- **Drei Fehlerklassen bei den Formeln sind aufgetreten und behoben**, alle drei stumm: ein
  Semikolon als Trennzeichen (Excel speichert intern Kommas), eine fest verdrahtete erste
  Datenzeile (ein Warnbanner verschiebt alles um eins) und ein Bereich ohne zweiten
  Spaltenbuchstaben (`D4:5000` statt `D4:D5000`). Keiner davon wirft einen Fehler — sie erzeugen
  eine Titelseite, die still nichts anzeigt. Ein Test sichert jetzt alle drei ab.
- **Nicht maschinell nachgerechnet.** Die Tabellen-Konvention verlangt, Formeln mit LibreOffice
  zu prüfen; LibreOffice ist auf diesem Rechner nicht installiert. Geprüft ist die Syntax
  (Trennzeichen, Bereichsform, Startzeile, Speicherung als Formel) und die Funktionswahl
  (`SUBTOTAL` und `COUNTIF` sind Excel-2007-Bestand). **Dass Excel die Werte tatsächlich
  ausrechnet, ist nicht verifiziert** und beim ersten Öffnen zu prüfen.

## Alternativen erwogen

- **Das Tor lassen und `kein_zielsignal` auf ein eigenes Blatt legen** — verworfen. Es wäre die
  Trennung, die die Spezifikation gerade nicht beschreibt: Verlangt wird eine Liste mit einer Reihenfolge,
  keine zweite Liste, in die niemand schaut.
- **Vierter Summand statt Multiplikator** — verworfen, siehe oben.
- **Die bestehende Mappe nur aufhübschen** — verworfen auf ausdrückliche Ansage („von Grund auf
  neu"). Der eigentliche Grund ist aber inhaltlich: Die Spaltenreihenfolge folgte der Denkweise
  des Erbauers (vier Score-Bestandteile zuerst), nicht der eines Lesers.
- **Excel-Tabellen-Objekt (ListObject) statt AutoFilter** — verworfen. Es brächte Streifenoptik
  und Filter in einem, kollidiert aber mit dem Warnbanner über der Kopfzeile bei Teilläufen.

## Bezug

- Ergänzt: ADR-0012 (Score), ADR-0014 (Excel)
- Verwandte ADRs: ADR-0013 (Ventil), ADR-0021 (Rangfolge wirksam machen), ADR-0022 (Vorauswahl)
- Kundenspezifikation: Abschnitt 5.2 (Abgrenzungshinweis), 8.2 (Fit-Kriterien), 9 (Prozess)
- Code: `scanner/excel.py` (neu), `scanner/report.py`, `config/scoring.yaml`, `config/lauf.yaml`
