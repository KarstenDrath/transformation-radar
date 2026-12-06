# ADR-0038 — Zitatprüfung liest auch die Überschrift, Meldungen ohne einzelne Firma verlassen die Liste

- Status: Akzeptiert
- Datum: 2026-12-06
- Bezug: präzisiert ADR-0004 Punkt 3 (mechanische Zitatprüfung); ergänzt ADR-0034 und ADR-0037
  (wer in die Liste kommt); ADR-0020 (Firmenerkennung vor den Regeln); Konfiguration
  `config/lauf.yaml` (`bericht.ohne_gegenstand_aussortieren`); Code `scanner/classify.py`
  (`belegzitat_im_text`, `belegtext`), `scanner/report.py` (`_funde_ohne_gegenstand`)

## Kontext

**Im Klartext: Bewertungen landeten im Blatt „Unklar“, obwohl ihr Zitat wörtlich in der Meldung
stand, nämlich in der Überschrift. Und in der Liste standen zwei Zeilen, hinter denen gar kein
einzelnes Unternehmen steckte.**

Auswertung am 06.12.2026, an der Mappe vom 05.12.2026 (Lauf 157) und an allen 1.692 Bewertungen
mit gespeichertem Artikeltext:

- **56 Bewertungen hatten ein Zitat, das die Prüfung nicht fand.** Die meisten davon zitierten
  die Überschrift. Das Modell bekommt Titel und Text zu sehen, die Prüfung suchte nur im Text.
  Weitere Gründe: Auslassungszeichen („…“) im Zitat, typografische statt gerader Anführungszeichen
  und ein Leerzeichen vor dem Satzpunkt im Quelltext („C&A .“).
- **Zwei Zeilen ohne Firma in der Liste:** ein Branchenüberblick zu VW, BMW und Mercedes und ein
  Flächentarif der Metall- und Elektroindustrie. Die Firmenerkennung hatte beide ausdrücklich als
  „kein einzelnes Unternehmen“ eingestuft. Die Bewertung setzte trotzdem einen Namen
  („Volkswagen“, „unbekannt“) in ihr eigenes Feld. Bis zum 06.12.2026 sind 8 solcher Fälle von
  Hand entschieden worden, alle 8 abgelehnt.

## Entscheidung

1. **Die Zitatprüfung sucht in Überschrift und Text** — in dem, was das Modell gelesen hat.
2. **Sie verzeiht Schreibweisen, nicht Umformulierungen:** Leerraum, typografische Anführungszeichen
   und Gedankenstriche, ein Leerzeichen vor Satzzeichen. Ein Zitat mit Auslassung („…“, „...“,
   „[…]“) besteht nur, wenn jedes Teilstück wörtlich und in derselben Reihenfolge vorkommt und
   mindestens drei Wörter lang ist. Kürzere Stücke kämen in fast jedem Artikel vor und belegten
   nichts.
3. **Eine Meldung, bei der die Firmenerkennung ausdrücklich kein einzelnes Unternehmen gefunden
   hat, steht im Blatt „Aussortiert“** mit dem Grund „keine einzelne Firma“. Maßgeblich ist die
   jüngste Erkennung. Ist die Erkennung ausgefallen oder nie gelaufen, bleibt die Zeile. Eine
   freigegebene Zeile bleibt immer (ADR-0031).

## Konsequenzen

**Positiv:**

- Gemessen an allen 1.692 Bewertungen: 41 der 56 verworfenen Zitate bestehen jetzt, kein bisher
  bestandenes fällt durch. Die verbleibenden 15 sind echte Umformulierungen.
- Die Liste enthält nur noch Zeilen, bei denen jemand anrufbar ist.

**Negativ / Tradeoff:**

- Bereits gespeicherte Bewertungen werden nicht neu geprüft: Ihr ursprüngliches Urteil wurde bei
  der Zurückstellung durch „zurueckgestellt“ ersetzt und ist nicht gespeichert. Wer die Fälle aus
  „Unklar“ zurückholen will, muss sie neu bewerten lassen (etwa 0,10 USD je Fall).
- Die Prüfung ist etwas großzügiger. Die Grenze von drei Wörtern je Teilstück ist gesetzt, nicht
  gemessen.

## Alternativen erwogen

- **Dem Modell die Überschrift verbergen** — verworfen: Sie trägt oft den Anlass („wird CFO von
  C&A“), und ohne sie urteilt das Modell schlechter.
- **Ähnlichkeitsmaß statt Wortgleichheit** — verworfen: ADR-0004 will eine Prüfung, die selbst
  nicht irren kann wie ein Modell. Eine Schwelle für Ähnlichkeit wäre eine neue Stellschraube ohne
  Eichung.
- **Zeilen ohne Firma nach dem Namen „unbekannt“ erkennen** — verworfen: Der VW-Fall trug einen
  echten Namen. Maßgeblich ist das Urteil der Firmenerkennung, nicht das Namensfeld der Bewertung.

## Bezug

- Verwandte ADRs: ADR-0004, ADR-0020, ADR-0031, ADR-0034, ADR-0037
- Code: `scanner/classify.py`, `scanner/report.py`; Tests `tests/test_belegzitat.py`,
  `tests/test_report.py::test_meldung_ohne_einzelne_firma_steht_unter_aussortiert`
