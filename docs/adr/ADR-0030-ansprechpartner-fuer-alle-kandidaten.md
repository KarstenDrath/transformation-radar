# ADR-0030 — Ansprechpartner für alle Kandidaten, als Teil des Laufs

- Status: Akzeptiert
- Datum: 2026-09-13
- Bezug: `scanner/enrich.py`, `scanner/report.py`, `config/lauf.yaml`, `PRIVACY.md`;
  kehrt ADR-0007 (Nachtrag vom 12.08.2026) um

## Kontext

**Im Klartext: Bisher wurden Namen nur für die zehn obersten Fälle geholt, und nur auf
ausdrücklichen Abruf. Ab jetzt bekommt jede Zeile der Kandidatenliste ihren Ansprechpartner,
und zwar im normalen Wochenlauf.**

ADR-0007 hat die Kontaktermittlung bewusst aus dem Lauf herausgehalten und an eine Bitte des
Betreibers gebunden. Die Begründung war nicht Technik, sondern Art. 14 DSGVO: Wer einen Namen
speichert, muss die betroffene Person binnen eines Monats informieren — oder beim ersten
Kontakt, je nachdem was zuerst kommt. Zehn Namen für zehn geplante Anrufe ist eine andere
Menge als siebzig Namen für zehn Anrufe.

Im Betrieb hat sich diese Konstruktion als unbrauchbar erwiesen, aus einem Grund, der mit der
Menge nichts zu tun hat: Auch die zehn obersten Ränge hatten überwiegend keinen Namen. Die
Quelle ist ausschließlich der Artikeltext, und die meisten Meldungen nennen niemanden
namentlich. Der Betreiber musste also für jede Firma einzeln nachfragen und bekam in zwei von
drei Fällen dieselbe Antwort wie ohne Nachfrage.

Der Verantwortliche (Leadership Choices GmbH) hat am 13.09.2026 entschieden, die Abwägung
neu zu treffen und die Informationspflicht für die gesamte Kandidatenliste zu übernehmen.

## Entscheidung

1. **Der Bericht ermittelt Ansprechpartner für jede Zeile des Kandidatenblatts.** Der
   Durchlauf sitzt in `scanner/report.py`, unmittelbar nachdem die Liste endgültig feststeht —
   nach Sortierung, Entdopplung, Filtern und Obergrenze. Damit entstehen Personendaten
   ausschließlich zu Meldungen, die ein Mensch tatsächlich vor sich hat. Was nicht ins Blatt
   kommt, erzeugt keinen Datensatz.
2. **Geschaltet wird über `enrich.im_lauf` in `config/lauf.yaml`.** `false` stellt den
   Zustand vor dieser Entscheidung wieder her. Der Schalter ist eine datenschutzrechtliche
   Einstellung und als solche kommentiert.
3. **Die Aufbewahrungsfrist steigt von 30 auf 180 Tage** und läuft damit mit der Frist für
   Artikeltexte gleich. Grund für genau diese Zahl: Nach 180 Tagen wird der Artikeltext
   geleert, aus dem der Name stammt. Eine längere Frist hiesse, eine Person zu führen, deren
   Herkunftsbeleg nicht mehr existiert — die Auskunft nach Art. 15 DSGVO wäre dann nicht mehr
   vollständig zu erteilen.
4. **Die Löschdaten der bereits gespeicherten Namen werden einmalig gehoben**, auf
   ausdrückliche Anweisung des Verantwortlichen, mit `scripts/frist_nachziehen.py`. Ohne
   diesen Schritt hätte die Erhöhung nur für neue Namen gegolten, weil das Löschdatum beim
   Speichern absolut in die Zeile geschrieben wird. Ausgeführt am 13.09.2026 für 72 Namen.
5. **Die Mappe ist keine Eingabe der Namenssuche mehr.** Die Spalte „Person gesucht?" und der
   Befehl `ansprechpartner --aus-excel` entfallen ersatzlos; beide hatten nur den Zweck, eine
   Auswahl zu treffen, die es nicht mehr gibt. `ansprechpartner "<Firma>"` und `--top N`
   bleiben für den Einzelfall.

Unverändert bleiben die drei Eigenschaften, die den Rest der Rechtsgrundlage tragen: Namen
stammen ausschließlich aus dem gespeicherten Artikeltext, jeder Name wird wörtlich gegen
diesen Text geprüft, und ein Widerspruch nach Art. 21 DSGVO wirkt sofort und dauerhaft über
`contact_sperren`.

## Konsequenzen

**Positiv:**

- Der Betreiber arbeitet mit der Liste, statt für jede Zeile nachzufragen.
- Kein Mehraufwand pro Woche: `enrich.run` antwortet aus dem Bestand, sobald ein Name
  gespeichert ist. Bezahlt wird je Firma einmal, nicht je Lauf.
- Die Kosten bleiben klein: Haiku, rund 0,30 bis 0,50 USD für einen vollen Erstdurchlauf über
  siebzig Firmen.
- Der Durchlauf kann den Bericht nicht mehr kosten. Ein Fehler je Firma wird gezählt und
  übersprungen; nur ein Fehler, der jeden weiteren Aufruf genauso trifft (Schlüssel, Guthaben),
  bricht ab.

**Negativ / Tradeoff:**

- Pro Lauf entstehen rund 25 bis 30 neue Personendatensätze, für die die Informationspflicht
  nach Art. 14 DSGVO gilt — unabhängig davon, ob je angerufen wird. Diese Pflicht trägt der
  Verantwortliche; sie ist in `PRIVACY.md` festgehalten, mit Datum.
- Der Bestand an Namen wächst deutlich, und er wächst länger, weil die Frist von 30 auf 180
  Tage steigt. Begrenzend wirken nur noch die Kandidatenliste und diese Frist.
- Die Trefferquote ändert sich durch diese Entscheidung **nicht**. Bei etwa zwei Dritteln der
  Firmen bleibt die Zelle leer, weil der Artikel niemanden nennt. Wer das ändern will, muss
  die Quellenfrage öffnen — das ist eine eigene Entscheidung und ausdrücklich nicht diese.

Folge-Aufgaben: erledigt in derselben Änderung — `config/lauf.yaml`, `scanner/enrich.py`,
`scanner/report.py`, `scanner/excel.py`, `PRIVACY.md`, `docs/kunde/UEBERGABE.md`, `CLAUDE.md`,
`README.md`, Tests in `tests/test_enrich.py` und `tests/test_report.py`.

## Alternativen erwogen

- **Bei zehn bleiben und die Quelle erweitern.** Hätte das eigentliche Problem getroffen (die
  Namen fehlen, nicht die Menge), verlangt aber eine Rechtsprüfung für Impressum oder
  Websuche. Die ist offen und wird getrennt geführt; sie schliesst diese Entscheidung nicht
  aus, sondern baut auf ihr auf.
- **Namen erst beim Öffnen der Mappe holen.** Verworfen: Die Mappe ist eine Datei, kein
  Programm. Ein Abruf beim Öffnen existiert nicht.
- **Frist ganz abschalten.** Nicht möglich, ohne die Rechtsgrundlage aufzugeben: Art. 5 Abs. 1
  lit. e DSGVO verlangt eine Speicherbegrenzung. `enrich.aufbewahrung_tage()` lehnt eine Frist
  von 0 deshalb weiterhin ab.

## Bezug

- Verwandte ADRs: ADR-0007 (umgekehrt), ADR-0008, ADR-0018 (Fehlerisolation), ADR-0031
- Quellen: Art. 5 Abs. 1 lit. e, Art. 14, Art. 15, Art. 21 DSGVO; Datenschutzkonferenz,
  Orientierungshilfe Direktwerbung, Abschnitt 4.2 und 5.1
- Code: `scanner/enrich.py` (`fuer_kandidaten`), `scanner/report.py`,
  `scripts/frist_nachziehen.py`
