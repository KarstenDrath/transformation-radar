# ADR-0018 — Fehler je Quelle isolieren und Teilergebnisse sichtbar machen

- Status: Akzeptiert
- Datum: 2026-08-06
- Anlass: Der erste netzwerkfähige Echtlauf brach wegen einer einzigen unzugänglichen Domain ab
- Bezug: Kundenspezifikation Agent Farm, Abschnitte 3.1, 3.3 und 11.3; ADR-0001, ADR-0003,
  ADR-0005, ADR-0009 und ADR-0017

## Kontext

**Im Klartext: Eine kaputte Quelle darf nicht mehr den ganzen Wochenlauf stoppen. Gleichzeitig darf
ein unvollständiger Lauf nie wie ein vollständiger Kundenbericht aussehen.**

Lauf 2 speicherte 35 Rohfunde aus fünf direkten Quellen. Der erste Claude-Websuchauftrag enthielt
anschließend alle übrigen Domains in einer gemeinsamen `allowed_domains`-Liste. Anthropic lehnte
den kompletten Request mit HTTP 400 ab, weil `manager-magazin.de` für den User-Agent nicht
zugänglich war. Damit blieben bereits vorhandene Rohfunde unklassifiziert und es entstand kein
echter Bericht.

Anthropics Server-Tool-Dokumentation beschreibt Domainfilter als Request-Vertrag: ungültige
Domainwerte werden mit 400 abgelehnt. Die API-Fehlerdokumentation unterscheidet dauerhafte 4xx von
transienten Verbindungs-, 429- und 5xx-Fehlern; das offizielle SDK wiederholt transiente Fehler
begrenzt mit Backoff. Diese Unterscheidung muss im Scanner sichtbar bleiben.

## Entscheidung

1. **Vier Laufstatus:** `running`, `completed`, `partial`, `failed`.
   - `completed`: alle fünf Pflichtstufen erfolgreich, Excel atomar geschrieben.
   - `partial`: verwertbare Verarbeitung/Excel vorhanden, aber mindestens eine Quelle, Aufgabe
     oder Einzeleinheit ist fehlgeschlagen oder quarantänisiert.
   - `failed`: kein fachlich interpretierbarer Bericht entstand.
   - `running`: Lauf ist noch nicht abschließend bewertet.

2. **Fehler werden an der kleinsten sicheren Einheit behandelt:** Quelle, Suchauftrag, Artikel,
   Modellfall oder Berichtstext. Ein lokaler Fehler wird protokolliert und andere Einheiten laufen
   weiter. Authentifizierung, Abrechnung, unbekannter Requestvertrag, Datenbankintegrität und
   Kostenreserve sind globale Stopps für die jeweils abhängigen Stufen.

3. **Jeder Versuch wird persistiert.** `stage_attempts`, `source_attempts` und `item_attempts`
   enthalten Status, Zähler und eine bereinigte Kurzdiagnose. API-Schlüssel, Prompt, Quellvolltext
   und personenbezogene Rohdaten gehören nie in Fehlerfelder.

4. **Unzugängliche Domains werden eng korrigiert.** Nur wenn Anthropic eine Domain aus der
   tatsächlich gesendeten Allowlist eindeutig als unzugänglich meldet, wird genau diese Domain
   quarantänisiert und derselbe Suchauftrag höchstens einmal ohne sie erneut gesendet. Unbekannte
   400er werden nicht erraten oder in Schleifen wiederholt.

5. **Resume benutzt denselben Lauf und dasselbe Budget.** Erfolgreiche Stufen/Einheiten werden
   übersprungen; offene Einheiten werden idempotent fortgesetzt. Ein neuer Lauf darf nicht als
   zweiter Budgettopf für dieselbe Verarbeitung dienen.

6. **Excel zeigt Teilergebnisse deutlich.** `partial` steht als `TEILERGEBNIS` im Kandidatenblatt
   und mit aggregierten Quellen-/Stufenfehlern im Blatt `Messung`. Ein Teilbericht ist intern
   prüfbar, aber nicht still kundenfertig.

7. **Keine Vollständigkeitsbehauptung.** Gemessen wird die Abdeckung des konfigurierten
   Quellenuniversums. „Alle Firmen“ setzt später eine definierte Firmen-Grundgesamtheit und
   zulässige amtliche oder lizenzierte Quellen voraus.

## Konsequenzen

**Positiv:** Ein einzelner Quellenfehler vernichtet keine bereits erfasste Arbeit; Kosten und
Fehler sind je Einheit nachvollziehbar; Betreiberin und Kunde können leer, teilweise und
vollständig unterscheiden; ein unterbrochener Lauf ist ohne Duplikate fortsetzbar.

**Negativ:** Mehr Status- und Versuchsdaten erhöhen Schema und Tests. Ein Teilbericht kann weniger
Kandidaten enthalten und muss deshalb bewusst geprüft werden. Quarantäne ist eine Betriebshilfe,
kein Beweis, dass die Quelle dauerhaft ungeeignet ist.

## Alternativen erwogen

- Nur `manager-magazin.de` entfernen — verworfen; behebt die bekannte Domain, nicht die
  Fehlerklasse.
- Ein Modellaufruf je Domain — verworfen; zu viele Requests, höhere Kosten und mehr Rate-Limit-
  Risiko.
- Jeden Fehler schlucken und immer „erfolgreich“ melden — verworfen; erzeugt irreführende
  Kundenberichte.
- Sofort eine Queue-/Serverplattform bauen — verworfen; SQLite und ein einzelner Schreiber reichen
  für den wöchentlichen Pilot.

## Bezug

- Umsetzung in sieben Schritten, intern geplant
- Code: `scanner/db.py`, `scanner/claude.py`, `scanner/collect.py`, `scanner/__main__.py`,
  `scanner/classify.py`, `scanner/report.py`
- Quellen: https://platform.claude.com/docs/en/agents-and-tools/tool-use/server-tools ·
  https://platform.claude.com/docs/en/api/errors ·
  https://platform.claude.com/docs/en/api/rate-limits
