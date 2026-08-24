# ADR-0015 — Quellenlage für Kultur- und Engagement-Signale: was es gibt und was nicht

- Status: Akzeptiert
- Datum: 2026-08-05
- Bezug: Auftrag der Auftraggeber 05.08.2026 („brauchen Alternative zu Kununu und Co");
  Kundendokument Agent-Farm, Abschnitte 4.2, 6.2, 7, 13

## Kontext

**Im Klartext: Die Spezifikation stützt sich an mehreren Stellen auf Bewertungsportale wie Kununu
und Glassdoor. Die sind für uns gesperrt. Wir haben drei Alternativen geprüft. Die beste ist
rechtlich gerade weggebrochen, die zweite hilft nur begrenzt, und die dritte ist das, was übrig
bleibt. Ein echter Ersatz existiert nicht — er ist für v1 aber auch nicht nötig.**

Die Spezifikation nennt Bewertungsportale an drei Stellen: Abschnitt 4.2 (Agent 1, Bewertungsverlauf
als Erfolgsbeleg), Abschnitt 6.2 (Agent 3, „deutlicher Verfall der Bewertungen"), Abschnitt 7
(Datenquellen-Tabelle). Der Kunde erkennt die Schwierigkeit selbst als Risiko Nummer eins
(Abschnitt 13): *„Signale zu psychologischer Sicherheit und Employee Engagement sind schwerer
automatisiert zu erfassen als harte Kennzahlen."*

Das Dokument selbst verlangt zudem (Abschnitt 7): *„Vor dem produktiven Einsatz sind
Lizenzbedingungen und Nutzungsbedingungen der jeweiligen Anbieter zu prüfen; wo möglich werden
lizenzierte Anbieter-APIs gegenüber ungeschütztem Auslesen von Webseiten bevorzugt."*

## Geprüfte Alternativen und Befund

### 1. Nachhaltigkeitsberichte nach CSRD — wäre ideal gewesen, fällt aus

Der europäische Berichtsstandard **ESRS S1 „Eigene Belegschaft"** verlangt genau die gesuchten
Angaben: Arbeitsbedingungen, Vergütung, Gleichstellung, Arbeitsschutz sowie die Einbindung der
Belegschaft — insgesamt siebzehn Angabepflichten. Öffentlich, strukturiert, jährlich.

**Warum es trotzdem ausfällt:** Die Omnibus-Änderungsrichtlinie **(EU) 2026/470**, veröffentlicht am
26. Februar 2026 und in Kraft seit 18. März 2026, hat die Schwelle auf **über 1.000 Mitarbeitende
und über 450 Millionen Euro Jahresumsatz** angehoben, kumulativ. Statt ursprünglich rund 13.000
Unternehmen sind in Deutschland **weniger als 500** betroffen — ein Rückgang von über 90 Prozent.
Die Berichtspflicht beginnt einheitlich mit dem Geschäftsjahr 2027, veröffentlicht wird 2028.

Für eine Zielgruppe von 100 bis 50.000 Mitarbeitenden fällt damit der weit überwiegende Teil heraus,
und selbst die verbliebenen Großen liefern erst 2028. **Als Quelle für v1 unbrauchbar.**

### 2. Arbeitgeber-Zertifizierungen — begrenzt brauchbar

Great Place to Work veröffentlicht jährliche Gewinnerlisten (100 Unternehmen für 2025, ab 50
Mitarbeitende), eine Zertifizierung gilt zwölf Monate. Im deutschen Markt existieren rund 84
verschiedene Arbeitgebersiegel.

**Die Grenze:** Veröffentlicht werden nur die Gewinnerlisten, nicht alle Teilnehmer. Man sieht also,
wer bereits gut ist — nicht, wer sich gerade auf den Weg macht. Für Agent 1 (ERFOLG) ein
brauchbares Signal, für Agent 2 (ANBAHNUNG) fast wertlos.

### 3. Was bleibt und tatsächlich trägt

Pressemeldungen über Auszeichnungen, Karriere- und Newsroom-Seiten der Unternehmen selbst,
Geschäfts- und Nachhaltigkeitsberichte der Großen, sowie öffentliche Aussagen der
Unternehmensführung. Alles frei zugänglich, alles über die Websuche erreichbar.

## Entscheidung

1. **Kein Ersatz für Bewertungsportale wird in v1 gebaut.** Es gibt keinen. Wer die *Wirkung* von
   Kulturarbeit messen will, braucht bezahlte Daten — das steht in der v1-Ausschlussliste.

2. **Für v1 ist das unkritisch, und zwar aus einem strukturellen Grund:** Alle Signale aus
   Bewertungsportalen gehören zu ERFOLG (Bewertungsverlauf) und KRISE (Bewertungsverfall). Der
   v1-Fokus liegt auf **ANBAHNUNG** (ADR-0010), und dort zählen Ankündigungen, Berufungen und
   öffentliche Aussagen — alles Dinge, die in der Presse stehen.

3. **CSRD wird nicht weiterverfolgt**, auch nicht für Phase 2, solange die Omnibus-Schwellen gelten.
   Frühestens 2028 neu zu bewerten, und dann nur für Unternehmen über 1.000 Mitarbeitenden.

4. **Arbeitgeber-Auszeichnungen kommen als Suchauftrag in die Erfassung**, nicht als eigener
   Konnektor. „Great Place to Work 2026 ausgezeichnet" ist eine Suchanfrage, keine Anbindung.

5. **Die Lücke wird dem Kunden gegenüber offen benannt.** Sie zu verschweigen wäre der Fehler:
   Er hat Bewertungsportale selbst in die Spezifikation geschrieben und wird nachfragen.

## Konsequenzen

**Positiv:**

- Keine Zeit in einen Konnektor investiert, der rechtlich oder faktisch nicht trägt.
- Die Begründung ist belegt statt behauptet — mit Richtliniennummer und Schwellenwerten.
- Die Grenze des Systems ist dokumentiert, bevor sie jemand entdeckt.

**Negativ / Tradeoff:**

- Agent 1 und Agent 3 bleiben in Phase 2 schwächer, als die Spezifikation vorsieht. Das ist kein
  Umsetzungsmangel, sondern eine Grenze der frei verfügbaren Daten.
- Wenn der Kunde auf diese Signale besteht, ist die ehrliche Antwort nicht „geht nicht", sondern
  „geht nur mit bezahlten Datenquellen" — eine Budget-Entscheidung, keine technische.

Folge-Aufgaben: Suchaufträge für Arbeitgeber-Auszeichnungen in `config/suchauftraege.yaml`;
Befund in die Kundenfragen aufnehmen; bei Phase-2-Planung erneut prüfen, ob sich die Datenlage
geändert hat.

## Alternativen erwogen

- **Bewertungsportale trotzdem auslesen** — verworfen. Technisch gesperrt, rechtlich ungeklärt, in
  der v1-Ausschlussliste, und die Spezifikation selbst verlangt die Prüfung der
  Nutzungsbedingungen.
- **Bezahlte Anbieter für Engagement-Daten** — verworfen für v1 (keine kostenpflichtigen Quellen).
  Bleibt der ehrliche Weg, falls der Kunde die Signale wirklich braucht.
- **Aus Stellenanzeigen auf Kultur schließen** — verworfen. Zu indirekt, und die Spezifikation
  weist selbst darauf hin, dass Stellenausschreibungen ein nachlaufender Indikator sind
  (Abschnitt 5.2).

## Bezug

- Verwandte ADRs: ADR-0002 (Quellen), ADR-0010 (Fokus ANBAHNUNG)
- Quellen: https://cubemos.com/blog/csrd-berichtspflicht ·
  https://saim.de/content-hub/blog/eu-omnibus-verordnung-aenderungen-fuer-csrd-csddd ·
  https://dfge.de/umsetzung-des-esrs-s1-eigene-belegschaft/ ·
  https://greatplacetowork.de/deutschlands-beste-arbeitgeber/de-2025/ ·
  https://www.talention.de/blog/84-arbeitgebersiegel-und-auszeichnungen-auf-einem-blick
  (Fachquellen; die Richtlinie (EU) 2026/470 selbst wurde nicht im Volltext geprüft)
