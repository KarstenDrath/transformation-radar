# ADR-0003 — Speicher: SQLite, eine Datei, Rohfunde anhängend

- Status: Akzeptiert
- Datum: 2026-08-05
- Bezug: Schema für alle Stufen aus ADR-0001; Grundlage für ADR-0004 und ADR-0007

## Kontext

**Im Klartext: Der gesamte Zustand des Systems liegt in einer einzigen Datei. Sichern heißt: Datei
kopieren. Umziehen heißt: Datei mitnehmen. Es gibt keinen Datenbankserver, den jemand betreiben
müsste.**

Der Kunde hat gesagt, er brauche keine Datenbank — will aber gleichzeitig neue von bereits bekannten
Kandidaten unterschieden haben. Das zweite erzwingt das erste: Ohne gespeicherten Zustand gibt es kein
"neu". SQLite löst den Widerspruch, weil es für den Nutzer unsichtbar ist: kein Server, keine
Installation, kein Betriebsaufwand. Python bringt es in der Standardausstattung mit.

Zweite Kraft: ADR-0001 verlangt, dass Rohfunde erhalten bleiben, damit Bewertungen wiederholbar sind.
Das geht nur mit daürhaftem Speicher.

Dritte Kraft: Der Kunde fordert "keine Blackbox-Entscheidungen". Auch abgelehnte Kandidaten müssen
mit Begründung nachlesbar bleiben — die Ablehnungen sind für die Demonstration wichtiger als die
Treffer, weil sie zeigen, dass das Kriterium wirklich greift.

## Entscheidung

Eine SQLite-Datei unter `data/scanner.db`, Zugriff über das Standardmodul `sqlite3`. Kein ORM
(Zwischenschicht, die Datenbank-Zeilen in Objekte übersetzt) — bei neun Tabellen ist handgeschriebenes
SQL kürzer, schneller lesbar und eine Abhängigkeit weniger. Pydantic übernimmt die Formprüfung an
den Systemgrenzen, nicht die Datenbankabbildung.

**Schema:**

> **Erweitert am 06.08.2026 nach der Einwand** („in dieser Tabelle darf nichts überschrieben
> werden"). Zwei Tabellen kamen dazu: `company_facts`, weil Branche und Größe vorher direkt in
> `companies` standen und ein zweiter Lauf sie überschrieben hätte; und `events`, weil das
> Kundendokument in Abschnitt 10 ausdrücklich eine *„Aggregation mehrerer Signale zu einem
> fachlichen Ereignis"* verlangt und uns diese Entität schlicht fehlte. Aus sieben Tabellen wurden
> neun. Weitere additive Tabellen bilden inzwischen Firmenstatus, wiederverwendbare Textausgaben
> und Vertriebsausgänge ab. Maßgeblich ist das versionierte Schema in `scanner/db.py`; diese ADR
> beschreibt dessen fachliche Rollen, nicht eine eingefrorene Tabellenzahl.

```
companies    id · name · name_normalisiert · domain · erstmals_gesehen
             -- nur IDENTITÄT. Alles Veränderliche steht in company_facts,
             -- damit kein späterer Wert einen früheren löscht.

company_facts  id · company_id · merkmal · wert · quelle_url · quelle_typ ·
             quelle_rang · konfidenz · festgestellt_am · run_id
             -- ANHÄNGEND. Der beste Quellenrang gewinnt; Aktualität löst
             -- nur Gleichstände. Der Verlauf bleibt vollständig lesbar.

events       id · company_id · titel · art · erstes_signal_am ·
             letztes_signal_am · erstellt_am · zusammenfuehrung_offen
             -- Drei Medien über denselben Vorgang sind EIN Ereignis,
             -- nicht drei Kandidaten (Kundendokument Abschnitt 10).

findings     id · company_id · event_id · titel · quelle_url · quelle_domain ·
             roh_text · seite_alter · url_hash · inhalt_hash · gefunden_am ·
             suchauftrag_id · anlassart · run_id
             -- ANHÄNGEND: nie überschreiben, nie löschen
             -- roh_text ist der VOLLTEXT aus web_fetch, nicht der Such-Anriss:
             -- ein Suchergebnis liefert nur url/title/page_age plus einen
             -- verschlüsselten Inhalt, den wir nicht lesen können. Ohne
             -- echten Text ist die Belegzitat-Prüfung wertlos.

event_findings  id · event_id · finding_id · zugeordnet_am · run_id
             -- additive Zuordnung eines unveränderten Rohfunds zum Ereignis;
             -- findings.event_id bleibt nur für historische Daten lesbar.

assessments  id · finding_id · stufe · ergebnis · kategorie · konfidenz ·
             begruendung · belegzitat · sensibel · modell · prompt_version ·
             anlassart · firma_name · firma_status · bewertet_am · run_id
             -- auch Ablehnungen; die id ist die Nummer im Bericht
             -- sensibel: Krisenfall, der trotz fehlender finanzieller
             -- Grundgesundheit weiterlaeuft (ADR-0011)

review_decisions  id · assessment_id · entscheidung · begruendung ·
             entschieden_von · entschieden_am
             -- freigegeben | abgelehnt | zurueckgestellt | ausnahme_freigegeben
             -- Datengrundlage fuer die spaetere Kalibrierung (ADR-0013)

sales_outcomes  id · assessment_id · company_id · outcome · notiz ·
             erfasst_von · erfasst_am · run_id
             -- tatsächlicher Vertriebsverlauf, getrennt vom Qualitätslabel

generated_texts  id · assessment_id · art · prompt_version · modell · text ·
             erstellt_am · run_id
             -- verhindert erneute Modellkosten beim unveränderten Export

contacts     id · company_id · name · rolle · quelle_url · ermittelt_am
             -- getrennt, damit personenbezogene Daten löschbar sind,
             -- ohne den Signalverlauf des Unternehmens zu zerstören (ADR-0007)

runs         id · gestartet_am · beendet_am · stufe · gefunden ·
             klassifiziert · durchgekommen · suchen · kosten_usd · abbruchgrund

company_status  id · company_id · zustand · grund · gueltig_ab · run_id
             -- neu | gemeldet | entschieden | ruhend, als Historie

evals        id · finding_id · label_kategorie · label_ergebnis ·
             gelabelt_von · gelabelt_am · notiz
             -- Bindeglied zum Eval-Set (ADR-0006): verweist auf einen
             -- echten eigenen Rohfund, nicht auf ein erfundenes Beispiel
```

Vier Festlegungen, die später schwer nachzurüsten wären:

1. **`findings` ist anhängend.** Ein Rohfund wird nie verändert. Korrekturen entstehen als neue
   Zeile in `assessments`, nie als Überschreibung. Auch die Ereigniszuordnung wird deshalb in
   `event_findings` angehängt und nicht nachträglich in den Rohfund geschrieben.
2. **Doppelte werden über zwei Prüfsummen erkannt:** `url_hash` fängt dieselbe Seite, `inhalt_hash`
   fängt dieselbe Meldung unter anderer URL (Presseagentur-Übernahmen). Beide als eindeutiger
   Index, damit die Datenbank das erzwingt und nicht der Programmcode.
3. **`companies.name_normalisiert`** (kleingeschrieben, Rechtsformzusatz entfernt, Sonderzeichen weg)
   ist die Zusammenführ-Grundlage. Bewusst einfach: keine Handelsregister-Abfrage, keine
   Ähnlichkeitssuche — beides steht in der v1-Ausschlussliste.
4. **`assessments.id` ist die Nummer im Bericht.** Damit ist jeder Kandidat, den der Kunde per
   Rückmeldung beanstandet, in einer Abfrage auffindbar (siehe ADR-0006).

Betriebsmodus `WAL` (Write-Ahead-Logging — erlaubt Lesen während geschrieben wird). Sicherung ist
`sqlite3 data/scanner.db ".backup ..."`, nicht das bloße Kopieren der Datei.

## Konsequenzen

**Positiv:**

- Kein Betriebsaufwand. Kein Server, kein Abo, keine Zugangsdaten, keine Netzwerkfreigabe.
- Umzug auf einen kleinen Server in Deutschland (ADR-0009) ist das Verschieben einer Datei. Kein
  Datenbankwechsel nötig, auch nicht bei Produktivbetrieb.
- Sicherung und Wiederherstellung sind eine Zeile.
- Die Datenbank ist gleichzeitig das Prüfprotokoll: jede Entscheidung, auch jede Ablehnung, ist mit
  Begründung, Modell und Prompt-Fassung nachlesbar.

**Negativ / Tradeoff:**

- Nur ein Schreiber gleichzeitig. Bei einem wöchentlichen Lauf ohne Belang; bei paralleler
  Verarbeitung wäre es eine Grenze.
- Kein Zugriff von außen. Wenn der Kunde später selbst in die Daten sehen will, braucht es einen
  Export oder eine Oberfläche — beides steht nicht in v1.
- Handgeschriebenes SQL heißt: Schema-Änderungen sind Handarbeit. Die additiven Migrationstests
  für alte Versionen sind deshalb Teil der Pflichtprüfung.

Folge-Aufgaben: `scanner/db.py` mit Schema-Anlage und Migrationszähler; `data/` liegt in `.gitignore`,
weil die Datenbank Kandidaten, Bewertungen und personenbezogene Kontaktdaten enthält; Sicherungsweg
in der README beschreiben.

## Alternativen erwogen

- **Kein Speicher, nur Dateien je Lauf** — verworfen. Die Unterscheidung neu gegen bekannt braucht
  Zustand, und ohne Datenbank wäre jede Auswertung über mehrere Läufe Handarbeit.
- **Postgres (etwa Supabase)** — verworfen. Bringt Server, Zugangsdaten, laufende Kosten und einen
  Auftragsverarbeitungsvertrag mit, ohne dass v1 irgendetwas davon braucht. Wenn das Projekt jemals
  mehrere Nutzer bekommt, ist der Wechsel ein Tagesprojekt — heute wäre er Vorratsarbeit.
- **ORM (SQLAlchemy oder pydantic-sqlite)** — verworfen. Eine Abhängigkeit und eine
  Übersetzungsschicht mehr für neun Tabellen mit festem Schema.

## Bezug

- Verwandte ADRs: ADR-0001 (Trennung), ADR-0004 (Nachvollziehbarkeit), ADR-0006 (Eval-Set),
  ADR-0007 (Kontaktdaten), ADR-0009 (Betrieb)
- Code: `scanner/db.py`, `data/scanner.db`
