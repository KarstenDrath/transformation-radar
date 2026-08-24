# ADR-0021 — Die Rangfolge wirksam machen: Passung befüllen, Anlassart gewichten

- Status: Akzeptiert
- Datum: 2026-08-09
- Bezug: ergänzt ADR-0012 (Score mit offenen Gewichten), ändert ADR-0011 teilweise
  (Mitarbeiterzahl verlässt Gruppe A). Quelle: Kundendokument Agent-Farm, Abschnitte 3.1, 5.2, 8.2
- Grundlage: (interne Recherche, nicht Teil dieser Ablage)

## Kontext

**Klartext: Die Maschine hat bis heute die richtigen Kandidaten gefunden, sie aber in einer
Reihenfolge ausgegeben, die zu großen Teilen bedeutungslos war.**

Der Score besteht laut Abschnitt 3.1 der Kundenspezifikation aus drei Teilen. Der Abgleich am
08.08.2026 hat für zwei davon einen Fehler belegt:

**Die Zielgruppen-Passung war eine Konstante.** Sie trägt mit 0,4 das höchste Gewicht der drei
Bestandteile. `config/scoring.yaml` beschreibt sechs Fit-Kriterien, `scanner/report.py` rechnet sie
korrekt zusammen — aber **kein einziger Programmteil hat jemals einen `*_fit`-Wert geschrieben**.
Die Leseabfrage `_fit_werte` fiel deshalb bei jedem Kandidaten auf `standardwert: 0.5` zurück.

Nachgezählt in der Produktivdatenbank am 09.08.2026:

```
sqlite3 data/scanner.db "SELECT merkmal, COUNT(*) FROM company_facts GROUP BY merkmal;"
firmenname|11
rechtsform_kapitalmarkt_hinweis|4
```

Kein `mitarbeiterzahl_fit`, kein `branche_fit`, keines der sechs. Vierzig Prozent des Scores waren
für jeden Kandidaten identisch und damit ohne jede Wirkung auf die Reihenfolge. Das ist die
gefährlichste Sorte Fehler: Es sieht funktionierend aus, es rechnet, es liefert Zahlen — sie
unterscheiden nur nichts.

**Die Anlassart kam im Score gar nicht vor.** Der Kunde schreibt in Abschnitt 5.2 unter „Hinweis
zum Timing" ausdrücklich:

> *„Stellenausschreibungen sind ein nachlaufender Indikator … Der Agent gewichtet daher frühere
> Signale (Führungswechsel, M&A-Ankündigung) höher als Stellenausschreibungen."*

Die Dringlichkeit rechnete allein mit dem Alter der Meldung. Eine Stellenanzeige und ein frischer
Führungswechsel desselben Datums landeten auf demselben Platz — obwohl der eine das Ereignis
ankündigt und der andere seine Spätfolge ist.

## Entscheidung

**1. Die Bewertungsstufe beobachtet, die Konfiguration bewertet.**

Das Antwortformat von `classify` bekommt drei zusätzliche Felder — `firma_branche`,
`firma_hr_funktion`, `firma_coaching_offenheit` —, sodass alle sechs Fit-Kriterien aus Abschnitt
8.2 aus einer Modellantwort ableitbar sind. Die Felder verlangen **Beobachtungen**, keine Noten:
welche Branche, ob eine HR-Funktion mit erkennbarem Mandat vorkommt, ob eine Maßnahme benannt ist
oder nur eine Absicht.

Die Übersetzung dieser Beobachtungen in Zahlen zwischen 0 und 1 steht in `config/scoring.yaml`
unter `fit_abbildung` — nicht im Code (Projektregel 4) und **nicht im Prompt**. Begründung: Ein
Modell, das gefragt wird „wie gut passt dieser Kandidat, 0 bis 1", rät an einer Vertriebsvorliebe
herum, die niemand gemessen hat. Ein Modell, das gefragt wird „welche Branche steht im Text",
beantwortet eine Beobachtungsfrage. Die Bewertung gehört an die Stelle, an der sie später mit
Rückmeldungen geeicht werden kann (ADR-0012, Punkt 5).

**2. Die Anlassart wird ein Faktor auf die Dringlichkeit**, konfiguriert in `scoring.yaml` unter
`dringlichkeit.anlassart_faktor`. Sie multipliziert, sie ersetzt nicht: Ein später Anlass wird
abgewertet, verschwindet aber nicht aus der Liste.

**3. Die Mitarbeiterzahl wird vom Ausschluss zum Gewicht** — Begründung und Folgen im Nachtrag zu
ADR-0011.

**4. Der Eskalationspfad schreibt seine Firmenmerkmale ebenfalls.** Bis heute warf er sie weg: Das
stärkere Modell bekam den Fall zur zweiten Beurteilung, sein Firmenurteil landete aber in keiner
Firmenakte. Da `_fit_werte` nach `quelle_rang ASC, festgestellt_am DESC` liest, überschreibt das
spätere, stärkere Urteil das frühere.

## Konsequenzen

**Positiv:**

- Die Passung unterscheidet Kandidaten wieder. Nachgerechnet mit den neuen Tabellen: 1,000 für
  einen Kandidaten, der auf allen sechs Kriterien passt, 0,650 für einen mittleren, 0,355 für einen
  schwachen — statt 0,500 für alle.
- Die Anlassart wirkt: bei gleichem Alter und gleicher Kategorie liegt ein Führungswechsel bei
  Gesamt-Score 0,750, eine Stellenanzeige bei 0,650.
- Die Spezifikation ist in den Abschnitten 3.1, 5.2 und 8.2 damit erfüllt, nicht nur nachgebaut.

**Negativ / Tradeoff, ehrlich:**

- **Alle Zahlen in `fit_abbildung` und `anlassart_faktor` sind geschätzt, nicht geeicht.** Sie
  bestimmen die Reihenfolge, nicht die Wahrheit. `geeicht: false` in `scoring.yaml` bleibt stehen
  und wird im Bericht ausgewiesen. Eine schlechte Schätzung sortiert falsch — schlechter als eine
  Konstante kann sie aber kaum sein, denn eine Konstante sortiert gar nicht.
- **Drei zusätzliche Felder im Antwortformat ändern die Prompt-Prüfsumme.** Das löst eine
  vollständige Neubewertung des Bestands aus (zuletzt 1,67 USD für 33 Funde) — beabsichtigt, sonst
  bliebe die Passung im Altbestand konstant und die Änderung wirkungslos. Deshalb wurde die
  Kostenbremse in `config/lauf.yaml` am selben Tag von 3,0 auf 10,0 USD je Lauf angehoben
  (Entscheidung der Auftraggeber).
- **Das Modell schätzt Merkmale, die es aus einem Presseartikel oft nicht wissen kann.** Ein Bericht
  über eine Fusion sagt selten etwas über die Personalfunktion. Der Prompt verlangt dafür
  ausdrücklich `unbekannt` statt einer wohlwollenden Vermutung, und `unbekannt` bildet auf 0.5 ab.
  Trotzdem bleibt hier die größte Unsicherheit der ganzen Änderung.
- **Funde ohne `company_id` bekommen keine Merkmale.** Die Einschränkung besteht seit ADR-0020
  unverändert und wird hier nicht behoben.

## Was die Gegenprüfung am selben Tag korrigiert hat

Ein frischer Prüfer mit ausdrücklichem Widerlegungs-Auftrag hat die erste Fassung beschossen. Zwei
Befunde waren blockierend und sind behoben, zwei bleiben als benannte Grenze stehen.

**Behoben — der Kernfehler: Nicht-Wissen wurde als schlechte Nachricht gewertet.** In der ersten
Fassung bildeten `unbekannt` und `kein_hinweis` auf niedrige Zahlen ab (0.2 bei den beiden
Textmerkmalen). Ergebnis, nachgerechnet: Ein Kandidat **mit** erkannter Firma im Zielkorridor kam
auf Passung **0,49**, ein Fund **ohne jede** Firmenerkennung auf **0,50**. Bei 23 von 35 Funden
ohne `company_id` hätte das die Rangfolge praktisch umgekehrt — die Liste hätte sich oben mit
„Unbekannt" gefüllt.

Der Denkfehler dahinter ist grundsätzlich und deshalb hier festgehalten: *„Der Artikel sagt nichts
zur Personalfunktion"* ist eine Aussage über den **Artikel**, nicht über die **Firma**. Ein
Fusionsbericht schweigt naturgemäß zur Personalabteilung. Der Prompt verlangt für diesen Fall
ausdrücklich `unbekannt` — diese Antwort dann abzustrafen, bestraft die Ehrlichkeit des Modells
und misst die Quellenlage statt des Unternehmens.

**Die Regel ab jetzt:** Nur echte Beobachtungen über das Unternehmen stehen in `fit_abbildung`.
Fehlt ein Wert, schreibt `classify` das Merkmal gar nicht, und der neutrale `standardwert` greift.
Nach der Korrektur: 0,625 mit Firma gegen 0,500 ohne. Zweiter Gewinn derselben Regel: Ein späterer
Artikel, der schweigt, kann einen früheren echten Beleg nicht mehr überschreiben — er schreibt
nichts.

**Behoben — Werte unterhalb des Neutralwerts für positive Befunde.** `vorhanden_ohne_mandat` stand
auf 0.4 und lag damit unter dem neutralen 0.5: Eine belegte Personalabteilung zählte schlechter als
gar keine Information. Jetzt 0.6.

**Bleibt als benannte Grenze — ein schwächerer Beleg kann einen stärkeren verdrängen.** `_fit_werte`
in `scanner/report.py` liest nach `quelle_rang ASC, festgestellt_am DESC, id DESC`. Alle hier
geschriebenen Werte tragen denselben Rang (`modell_ableitung`), also entscheidet die Aktualität.
Meldet ein späterer Artikel `absichtserklaerung` (0.6) für eine Firma, für die früher
`belegt_konkret` (1.0) belegt war, gewinnt der schwächere Wert. Nach der Korrektur oben betrifft
das nur noch den Fall **zwei verschiedene positive Beobachtungen**, nicht mehr Beleg gegen
Schweigen. Ein sauberer Fix wäre eine Bestwert-Regel je Merkmal statt „neuester gewinnt" — das ist
ein eigener Schritt, keine Zeile.

**Bleibt als benannte Grenze — der Eskalationspfad läuft nach der Hauptschleife.** Damit schreibt
ein eskalierter, also unsicherer Fund seine Firmenmerkmale zuletzt und kann einen früheren,
sicheren Fund derselben Firma verdrängen. Dieselbe Bestwert-Regel würde auch das lösen.

## Alternativen erwogen

- **Das Modell direkt nach einer Passungsnote fragen** — verworfen. Es würde eine kaufmännische
  Präferenz raten, die niemand gemessen hat, und die Zahl wäre nicht mehr nachvollziehbar auf eine
  Textstelle zurückzuführen. Die Trennung Beobachtung/Bewertung erhält beides.
- **Nur die drei kostenlosen Kriterien befüllen** (Größe, Hauptsitz, Eigentümer stehen schon in der
  Antwort) — verworfen am 09.08.2026 durch der Auftraggeber. Es hätte die Neubewertung vermieden, aber
  genau die drei inhaltlich stärksten Kriterien weggelassen, und der Altbestand von 33 Funden wäre
  dauerhaft ohne Passungswerte geblieben. Später wäre dieselbe Neubewertung bei größerem Bestand
  teurer geworden.
- **Die Gewichte 0,4 / 0,3 / 0,3 anpassen** — verworfen. An Gewichten zu drehen, solange ein
  Bestandteil eine Konstante ist, ändert nichts. Geeicht wird nach ADR-0012 erst mit 30 bis 50 vom
  Kunden bewerteten Fällen.

## Nachtrag 09.08.2026 — das Branchen-Merkmal hat eine Lücke

**Im echten Lauf aufgefallen, nicht in der Prüfung.** Das Aufzählungsfeld `firma_branche` kennt
sieben Werte: Industrie, Technologie, Pharma, Handel/Dienstleistung, Öffentlich/Sozial, Sonstige,
Unbekannt. **Es hat keinen Wert für Finanzdienstleistung** — also ausgerechnet für die Branche, die
Abschnitt 8.1 hart ausschließt.

Folge, beobachtet an Fund 17: Für einen Versicherungskonzern antwortete das Modell
`handel_dienstleistung` und der Fall bekam Passung 0,685 statt eines Ausschlusses. Die harte
Branchenregel griff ebenfalls nicht, weil sie nur Firmennamen gegen eine Wortliste prüft
(`config/branchen_ausschluss.yaml` benennt diese Grenze selbst) und „BarmeniaGothaer" kein
Branchenwort enthält.

Damit ist eine fast geschenkte zweite Erkennung ungenutzt geblieben: Das Modell liest den Artikel
und weiß, dass es um eine Versicherung geht — es hatte nur kein Feld, das zu sagen.

**Nicht sofort behoben, Entscheidung der Auftraggeber 09.08.2026:** Erst wird mit der Auftraggeber geklärt, ob
Versicherungen überhaupt zur ausgeschlossenen Finanzdienstleistung zählen oder ob er nur Banken
meint (Frage 7 in (interner Entwurf, nicht Teil dieser Ablage)). Der Grund ist
kaufmännisch, nicht technisch: Es ist bislang der **einzige** Fund, der das inhaltliche
Kernkriterium erfüllt hat. Ihn wegzuwerfen, bevor der Kunde bestätigt hat, dass er ihn nicht will,
wäre voreilig — und die Nachrüstung löst wieder eine kostenpflichtige Neubewertung aus.

**Bis zur Antwort gilt:** Ein solcher Fall kann im Bericht als Kandidat erscheinen. Das ist
bekannt und dokumentiert, nicht übersehen.

## Offen, gehört der Auftraggeber vorgelegt

- **Was „Signalstärke" bedeuten soll.** Sie misst heute die Konfidenz des Modells, also seine
  Sicherheit — nicht die Stärke des Signals. Zwei verschiedene Dinge; entweder umbenennen oder
  anders rechnen. Nicht Teil dieser Entscheidung.
- **Die Zusatzgewichtung bei internationaler Geschäftstätigkeit** aus Abschnitt 8.2, die durch den
  harten Hauptsitz-Ausschluss (Entscheidung der Auftraggeber 06.08.2026) derzeit nicht greift.

## Bezug

- Verwandte ADRs: ADR-0011 (Ausschlusskriterien), ADR-0012 (Score), ADR-0016 (harte Regeln),
  ADR-0020 (Firmenerkennung)
- Quelle: Kundendokument Agent-Farm, Abschnitte 3.1, 5.2, 8.2
- Code: `scanner/classify.py`, `scanner/report.py`, `config/scoring.yaml`,
  `config/suchauftraege.yaml`, `config/lauf.yaml`, `prompts/classify_v1.md`
