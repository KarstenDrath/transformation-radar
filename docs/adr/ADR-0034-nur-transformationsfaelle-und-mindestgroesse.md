# ADR-0034 — In die Liste kommen nur Transformationsfälle ab einer Mindestgröße

- Status: Akzeptiert
- Datum: 2026-11-21
- Bezug: Durchsicht der Mappe vom 16.11.2026 (Lauf 156) durch den Auftraggeber, Besprechung vom
  18.11.2026; schränkt ADR-0023 (Rangfolge statt Tor) und ADR-0025 ein, lässt ADR-0031
  unberührt; Code `scanner/report.py`, `scanner/groesse.py`, Konfiguration `config/lauf.yaml`
  (`bericht.nur_mit_phase`, `bericht.mindestgroesse`)

## Kontext

**Im Klartext: Die Liste war zu lang. Von 92 Zeilen haben die Leser 72 abgelehnt, die meisten
aus Gründen, die die Maschine selbst schon kannte: Sie hatte keinen Transformationsanlass
gefunden, oder die Firma war nachweislich zu klein.**

ADR-0023 hat aus dem Tor eine Rangfolge gemacht: Jeder bewertete Fund steht in der Liste,
schwache Fälle weiter unten. Das war richtig, solange fast nichts ankam. Bei 80 neuen Zeilen pro
Lauf verschiebt es aber nur die Arbeit: Die Leser sortieren von Hand aus, was die Maschine
bereits als „kein Fall“ erkannt hatte.

Nachgezählt an der Mappe vom 16.11.2026 mit den Eintragungen des Auftraggebers:

- **30 Zeilen hatten keine Phase** („noch keine Einordnung“). 29 davon wurden abgelehnt, die
  dreißigste war schon von Hand freigegeben. In dieser Gruppe stecken die übrigen genannten
  Ausschlussgründe fast vollständig: alle Insolvenzen, neun von zehn Umfirmierungen, die
  Finanzierungsrunden, Kapitalmaßnahmen und der Asset Deal, und alle Zeilen mit „Kein Aufhänger
  erzeugt“.
- **18 Zeilen wurden als „zu klein“ abgelehnt.** Die Untergrenze des Auftraggebers liegt bei
  400 Mio. € Umsatz und 500 Mitarbeitenden. Bisher wirkte die Größe nur als Gewicht in der
  Rangfolge (ADR-0011, Nachtrag); ausgeschlossen hat sie nichts.

Der Grundsatz des Auftraggebers: Findet die Maschine keinen Transformationsgrund, findet ihn der
Leser in aller Regel auch nicht. Gezeigt werden soll nur, was sich einer der drei Phasen
zuordnen lässt.

## Entscheidung

1. **Nur Zeilen mit Phase.** In die Kandidatenliste kommt nur ein Fund, den die Bewertung als
   ANBAHNUNG, ERFOLG oder KRISE einordnet. Schalter `bericht.nur_mit_phase`.

2. **Mindestgröße.** Ein Fund fällt heraus, sobald eine belegte Angabe unter ihrer Grenze liegt:
   weniger als 500 Mitarbeitende oder weniger als 400 Mio. € Umsatz. Eine Angabe genügt. So hat
   der Auftraggeber auch von Hand entschieden (LAUDA: 570 Mitarbeitende, aber 108 Mio. € Umsatz,
   abgelehnt). Ohne belegte oder ohne sicher lesbare Zahl bleibt die Firma in der Liste. Die
   Zahlen kommen aus der Spalte „Kennzahlen“ (ADR-0029, ADR-0033); Währungen werden nicht
   umgerechnet, weil die Grenze eine Größenordnung meint. Werte unter `bericht.mindestgroesse`,
   0 schaltet eine Grenze ab.

3. **Aussortiert heißt nicht verschwunden.** Beide Gruppen stehen mit Grund im Blatt
   „Aussortiert“ (Regel „keine Phase (ADR-0034)“ bzw. „Mindestgröße (ADR-0034)“). Die
   Datenbank bleibt unverändert.

4. **Freigegebene Zeilen bleiben.** Was der Leser freigegeben hat, bleibt in der Liste, auch ohne
   Phase und auch unter der Mindestgröße (ADR-0031).

5. **Reihenfolge im Bericht.** Erst die Kennzahlen, dann die Größenprüfung, dann Aufhänger und
   Ansprechpartner. Eine zu kleine Firma kostet so keinen Aufhänger und keine Namenssuche. Die
   Ränge werden erst danach vergeben und haben keine Lücken.

## Konsequenzen

**Positiv:**

- Nachgerechnet an der Mappe vom 16.11.2026: 52 statt 92 Zeilen. Von den 40 aussortierten waren
  39 abgelehnt und eine offen (Schleich, 450 Mitarbeitende). Keine freigegebene Zeile wäre
  verloren gegangen.
- Kein zusätzlicher Modellaufruf. Der Lauf wird eher billiger, weil für aussortierte Zeilen kein
  Aufhänger und kein Ansprechpartner mehr gesucht wird.
- Kein Prompt geändert. Beide Filter lesen nur, was schon in der Datenbank steht.

**Negativ / Tradeoff:**

- Ein echter Fall, den die Bewertung keiner Phase zuordnet, steht nicht mehr in der
  Arbeitsliste, sondern nur noch im Blatt „Aussortiert“. Gemessen kam das am 16.11.2026 einmal
  vor (valantic), und diese Zeile war bereits freigegeben.
- Die Größenprüfung greift nur, wo eine Zahl belegt ist. Etwa die Hälfte der von Hand als „zu
  klein“ abgelehnten Firmen hatte keine; sie bleiben in der Liste.
- „Kein Transformationsbezug erkennbar“ war der häufigste Ablehnungsgrund bei Zeilen **mit**
  Phase (etwa 20). Das lässt sich nicht über eine Regel lösen, sondern nur über die Bewertung
  selbst, und deren Prompt wird nicht ohne Messung geändert (Projektregel 5). Die abgelehnten
  Zeilen sind dafür die Messgrundlage.

## Alternativen erwogen

- **Eigene Regeln je Ausschlussgrund** (Umfirmierung, Finanzierungsrunde, Insolvenz, „kein
  Aufhänger“). Verworfen: Diese Fälle stecken fast alle schon in der Gruppe ohne Phase, und eine
  Wortliste für Umfirmierungen wiederholt den Fehler aus ADR-0022.
- **Größe stärker gewichten statt ausschließen.** Verworfen: Das verschiebt die Zeilen nach
  unten, die Leser müssen sie trotzdem durchgehen. Genau das sollte wegfallen.
- **Aussortierte ganz weglassen.** Verworfen auf Wunsch des Auftraggebers: Der Grund soll
  nachlesbar bleiben.

## Bezug

- Verwandte ADRs: ADR-0011, ADR-0023, ADR-0025, ADR-0029, ADR-0031, ADR-0033
- Code: `scanner/groesse.py`, `scanner/report.py` (`PHASEN`, Filter nach der Dublettenprüfung,
  Größenprüfung in der Aufhänger-Schleife), Tests `tests/test_groesse.py`,
  `tests/test_report.py::test_nur_faelle_mit_phase_und_ausreichender_groesse_in_der_liste`
