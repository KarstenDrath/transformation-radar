# Transformations-Radar

Wöchentlicher Lauf, der öffentlich zugängliche Quellen nach Unternehmen durchsucht, die vor,
in oder nach einer Transformation stehen — geprüft gegen ein inhaltliches Kernkriterium und
zugestellt als Bericht.

Gemeinsames Projekt mit der **Leadership Choices GmbH**, Wiesbaden.

## Was das System tut

Ein Lauf beginnt mit den Aufbewahrungsfristen und durchläuft danach sieben fachliche Stufen,
jede einzeln ausführbar und wiederholbar:

| Stufe | Was passiert |
|---|---|
| `loeschen` | Wendet die Aufbewahrungsfristen an. Läuft zu Beginn jedes Gesamtlaufs, damit ein späterer Abbruch sie nicht überspringt |
| `collect` | Erfasst Anlasskandidaten aus kuratierten öffentlichen Quellen und dedupliziert sie |
| `triage` | Sortiert offensichtliches Rauschen mit einem billigen Modell aus, bevor die teuren Stufen zahlen |
| `identify` | Erkennt das gemeinte Unternehmen, bevor die harten Regeln greifen |
| `anhaeufung` | Gruppiert Funde zu Firmenereignissen und pflegt den vorhandenen Firmenstatus |
| `rules` | Wendet harte, nachvollziehbare Ausschlussregeln ohne Modellaufruf an |
| `classify` | Prüft das inhaltliche Kernkriterium, liest ausschließlich aus der Datenbank |
| `report` | Erzeugt die **Excel-Datei mit acht Blättern**. **Versendet nichts** |

`anhaeufung` läuft ein zweites Mal nach `classify`: Funde, deren Anlassart erst das Modell
bestimmen konnte, lassen sich vorher nicht zuordnen. Reine Datenbankarbeit, kostenlos.

Scheitert eine Stufe, endet der Lauf nicht mehr: Nur `rules` und `report` sind blockierend, der
Rest wird protokolliert und übersprungen, das Ergebnis als Teilergebnis gekennzeichnet. Fällt die
Vorauswahl vollständig aus, entfallen `identify` und `classify` in diesem Lauf — ohne Filter
würde beides für ungeprüftes Rauschen bezahlen.

Warum die Trennung: KI-gestützte Websuche liefert bei jedem Lauf andere Ergebnisse. Steckten Suche
und Bewertung in einem Schritt, ließe sich nie messen, ob eine Verbesserung wirklich eine war.
Ausführlich in [ADR-0001](docs/adr/ADR-0001-erfassung-und-bewertung-trennen.md).

## Stack

- Python 3.12+ mit [uv](https://docs.astral.sh/uv/) als Paketverwalter
- `pydantic` für Formprüfung an den Systemgrenzen, `openpyxl` für die Excel-Ausgabe
- `sqlite3` aus der Standardausstattung — eine Datei, kein Server
- Claude API mit serverseitigem Websuch-Werkzeug
- `ruff` (Prüfer und Formatierer), `pyright` (Typprüfung), `pytest`

Kein Web-Frontend, kein Server, kein Abo.

## Einrichtung

**Der schnellste Weg: [`START-HIER.md`](START-HIER.md).** Ordner in Claude Desktop
öffnen, „Richte alles ein" sagen — den Rest erledigt Claude, einschließlich
`uv` nachinstallieren und dem ersten Bericht.

**Schritt für Schritt von Hand auf Windows:**
[`docs/kunde/EINRICHTUNG-WINDOWS.md`](docs/kunde/EINRICHTUNG-WINDOWS.md).

**Von Hand auf macOS oder Linux:** In den Ordner wechseln und die
Programmbausteine holen —

```bash
cd transformation-scanner
uv sync
```

Dann einen API-Schlüssel bei <https://platform.claude.com> anlegen und
hinterlegen. Zwei Wege, je nach System:

**Auf einem Mac** — der Schlüssel liegt in der Keychain und taucht nirgends im
Klartext auf. Der Befehl fragt ihn interaktiv ab, nichts landet im
Terminal-Verlauf:

```bash
security add-generic-password -a "<ihr-name>" -s "anthropic-transformation-scanner" -w
```

Der Name muss mit dem übereinstimmen, was in `config/lauf.yaml` unter
`keychain.account` steht — dort eintragen, wer den Schlüssel angelegt hat.

**Auf Linux** — über eine Umgebungsvariable. Sie hat Vorrang vor der Keychain:

```bash
export ANTHROPIC_API_KEY="sk-ant-..."
```

Damit sie nach einem Neustart erhalten bleibt, gehört die Zeile in die
Startdatei der Shell (`~/.bashrc`, `~/.zshrc`) oder in die Dienstkonfiguration.

**Auf Windows** — dieselbe Umgebungsvariable, aber nicht über die
Kommandozeile: Ein dort eingetippter Schlüssel bleibt im Verlauf stehen. Der
Weg über die Systemeinstellung und die vollständige Einrichtung von einem
leeren Rechner an stehen in
[`docs/kunde/EINRICHTUNG-WINDOWS.md`](docs/kunde/EINRICHTUNG-WINDOWS.md).

**Der Schlüssel gehört niemals in eine Datei im Projektordner** — nicht in
`config/`, nicht in `.env`, nicht in eine Notiz. Alles im Projektordner kann in
die Versionsverwaltung geraten, und ein einmal veröffentlichter Schlüssel bleibt
in deren Geschichte auffindbar, auch wenn die Datei später gelöscht wird.

Die Kosten laufen über diesen Schlüssel und sind in der Anthropic-Konsole
einsehbar. Was ein Betrieb kostet, steht in `docs/kunde/UEBERGABE.md`.

## Befehle

```bash
uv run scanner collect          # sucht und speichert Rohfunde
uv run scanner rules            # harte Regeln, ohne KI-Aufruf (ADR-0016)
uv run scanner classify         # Kernkriterium pruefen
uv run scanner anhaeufung       # gleiche Firmenanlaesse zusammenfassen
uv run scanner report           # Excel-Datei erzeugen (kein Versand)
uv run scanner entscheiden <nr> <entscheidung>   # Freigabe/Ablehnung festhalten
uv run scanner vertrieb <nr> <status>             # beobachteten Vertriebsausgang festhalten
uv run scanner run              # alle Stufen nacheinander
uv run scanner run --resume 7   # unvollständigen Lauf 7 ohne neuen Kostentopf fortsetzen

# Ansprechpartner — seit ADR-0030 Teil von `run`, für jede Zeile des Kandidatenblatts.
# Diese Befehle bleiben für den Einzelfall:
uv run scanner ansprechpartner --top 10           # die obersten Kandidaten der Rangfolge
uv run scanner ansprechpartner "<Firma>"          # eine einzelne Firma

uv run eval/run_eval.py --help  # Offline-Messung; benoetigt Label- und Vorhersagedatei
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run pyright
```

`--dry-run` prüft Konfiguration und Ablauf ohne Quelle, Claude-Aufruf oder Bericht, zum Beispiel
`uv run scanner run --dry-run`. Die Statuswerte für `vertrieb` sind `kontaktiert`, `gespraech`,
`opportunity`, `gewonnen` und `verloren`.

Ein Gesamtlauf endet mit Exitcode `0` bei `completed`, `2` bei einem nutzbaren, sichtbar als
`partial` markierten Teilergebnis und `1` bei einem fatalen Fehler. Quellen-, Stufen- und
Einzelfehler stehen getrennt in `source_attempts`, `stage_attempts` und `item_attempts`. `empty`
bedeutet: Die Domain war in der Batch-Antwort belegt, aber lieferte keinen verwertbaren Treffer;
`skipped/batch_not_observed` bedeutet ausdrücklich, dass die erlaubte Domain in der gemeinsamen
Suchantwort nicht einzeln nachweisbar war. Bereits erfolgreiche Einheiten werden beim Resume nicht
erneut ausgeführt; nach einer wiederholten Stufe laufen ihre abhängigen Folgestufen erneut.

Den letzten Betriebsstatus zeigt eine schreibgeschützte SQL-Abfrage:

```bash
sqlite3 "file:data/scanner.db?immutable=1" \
  "SELECT id,status,gestartet_am,beendet_am,gefunden,klassifiziert,kosten_usd,abbruchgrund FROM runs ORDER BY id DESC LIMIT 5;"
```

Hier stand bis zum 16.08.2026 `sqlite3 -readonly data/scanner.db`. Das schlägt
mit `unable to open database file (14)` fehl, sobald die Datenbank im
WAL-Modus läuft: `-readonly` braucht dafür Schreibrechte für eine Begleitdatei.
`immutable=1` kommt ohne aus.

## Ausgabe

Eine Excel-Datei je Lauf unter `berichte/JJJJ-MM-TT.xlsx` mit acht Blättern: **Übersicht**,
**Kandidaten** (die Firmenereignisse mit Score, Anlass, Begründung, Belegzitat,
Gesprächsaufhänger, Review- und Vertriebsstatus, Ankreuzspalte für den Ansprechpartner sowie
leerer Notiz-Spalte), **Aussortiert**, **Unklar**, **Veränderungen**, **Quellen**, **Legende**
und **Technik** (Prompt-Fassung, Modelle, Kosten, Löschnachweis und sichtbarer Hinweis auf noch
ungeeichte Gewichte). Die vollständige Historie bleibt in SQLite; Excel ist nur die operative
Ansicht. Bei `partial` oder `failed` tragen **Kandidaten** und **Technik** ein rotes
`TEILERGEBNIS`-Banner; das Technikblatt nennt fehlende beziehungsweise quarantänisierte Quellen
und den Status jeder Stufe. Eine vorhandene oder in Excel geöffnete Tagesdatei wird nicht
überschrieben.

Die Kandidatenzahl ist nicht gedeckelt (`bericht.max_kandidaten: 0`): Die Rangfolge entscheidet,
was zuerst gelesen wird, statt einer Abschneidung, die den Rest verbirgt
([ADR-0023](docs/adr/ADR-0023-rangfolge-statt-tor.md)).

**Das System versendet nichts.** Kein Mailversand, kein Entwurf. Der Gesprächsaufhänger nennt immer
die konkrete öffentliche Ankündigung, an die angeknüpft wird — das ist rechtlich bedeutsam, siehe
[PRIVACY.md](PRIVACY.md) zum Zusammenspiel von DSGVO und § 7 UWG.

## Datensicherung

Der gesamte Zustand liegt in einer Datei:

**Windows (PowerShell):**

```powershell
uv run python -c "import sqlite3; sqlite3.connect('data/scanner.db').execute('VACUUM INTO ?', ('backup.db',))"
```

**macOS und Linux:**

```bash
uv run python -c "import sqlite3,datetime; sqlite3.connect('data/scanner.db').execute('VACUUM INTO ?', (f'backup-{datetime.date.today()}.db',))"
```

Nicht einfach kopieren: Die Datenbank läuft im WAL-Modus, offene Änderungen liegen
dann in einer Nebendatei, und eine schlichte Kopie wäre unvollständig. `VACUUM INTO`
schreibt eine in sich geschlossene Datei — und braucht kein zusätzliches Programm.

## Datenschutz

Das System verarbeitet personenbezogene Daten (Namen von Führungskräften aus öffentlich
zugänglichen Quellen). Siehe [PRIVACY.md](PRIVACY.md),
[ADR-0007](docs/adr/ADR-0007-kontaktermittlung-als-eigene-spaete-stufe.md) und
[ADR-0030](docs/adr/ADR-0030-ansprechpartner-fuer-alle-kandidaten.md), das ADR-0007 umkehrt:
Namen entstehen seit dem 13.09.2026 für jede Zeile der Kandidatenliste, nicht mehr nur auf
Abruf.

Die Datenbank und die erzeugten Berichte sind aus dem Repo ausgeschlossen. Der aktuelle Code ist
ein **Pilot**, kein freigegebener Produktivbetrieb: Er speichert Quellvolltexte für die mechanische
Belegprüfung. Die Aufbewahrungsfristen werden seit dem 16.08.2026 automatisch angewandt — zu
Beginn jedes Gesamtlaufs, mit Nachweis im Blatt „Technik". Vor echten Kundendaten müssen Rollen,
AVV und ZDR-/Tool-Konfiguration verbindlich geklärt sein.

## Dokumentation

- **[docs/kunde/UEBERGABE.md](docs/kunde/UEBERGABE.md) — hier anfangen, wenn Sie
  den Betrieb übernehmen.** Was das System tut, was es kostet, wie es bedient
  wird, und vor allem: was vor dem Produktivbetrieb noch zu klären ist.
- [PRIVACY.md](PRIVACY.md) — Datenschutz, Interessenabwägung, UWG-Kopplung
- [CLAUDE.md](CLAUDE.md) — Auftrag, Kernkriterium, Abgrenzung
- [docs/adr/](docs/adr/) — Architektur-Entscheidungen mit Begründung
- `docs/kunde/UEBERGABE.md` — Betrieb, Kosten, Bedienung, offene Punkte

## Lizenz

Privat. Keine Weitergabe ohne Absprache.
