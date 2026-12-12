# CLAUDE.md — Transformations-Radar

Arbeitsanweisungen für Claude Code in diesem Projekt.
Projekt-Übersicht: `@README.md` · Bedienung: `docs/kunde/UEBERGABE.md`

## Kontext

Auftraggeber ist die Leadership Choices GmbH, Wiesbaden — Organisations-Coaching, Executive
Coaching, Führungskräfteentwicklung. Grundlage ist die Spezifikation des Auftraggebers
(*Agent Farm für Business Development*, Fassung V0.2 vom 09.08.2026).

**Die Spezifikation beschreibt die Endausbaustufe, nicht den Umfang dieser Fassung.** Was v1
leistet und was ausdrücklich nicht, steht unten.

## Ziel von v1

Ein wöchentlicher Lauf, der öffentlich zugängliche Quellen durchsucht, Kandidaten gegen ein
inhaltliches Kriterium prüft und das Ergebnis als **Excel-Datei mit Gesprächsleitfaden** ablegt.
**Es wird nichts versendet und kein Entwurf erzeugt** (ADR-0008 und ADR-0014).

## Das inhaltliche Kernkriterium

Dies ist die eigentliche Wertschöpfung. Alles andere ist Infrastruktur.

> Transformation bedeutet nicht die reine Restrukturierung oder Reorganisation eines Unternehmens.
> Entscheidend ist ein erkennbarer Wille der Führung, neben betriebswirtschaftlichen Kennzahlen
> auch die Stimmung in der Belegschaft, die psychologische Sicherheit und das Employee Engagement
> nachhaltig zu steigern.
>
> Rein kostengetriebene Restrukturierungen ohne erkennbaren Bezug zu Führung, Zusammenarbeit oder
> Mitarbeitererleben gelten nicht als Zielsignal. Strukturelle Ereignisse wie ein Führungswechsel,
> eine Fusion oder eine Reorganisation werden nur dann als Auslöser gewertet, wenn zusätzliche
> Hinweise auf diesen Anspruch vorliegen.

Gegenbeispiel: „Konzern streicht 400 Stellen" ist kein Zielsignal. „Konzern streicht 400 Stellen
und startet begleitendes Führungsprogramm" ist eines.

**Seit ADR-0025 gilt das Kriterium unverändert streng für das Urteil `zielsignal` — aber ein Fund
mit echtem Anlass (Führungswechsel, Fusion, Reorganisation, Stellenausschreibung, Tarifvertrag)
zählt auch ohne Kulturbeleg als eigenständiger Lead**, eine Stufe darunter. Grund: Presse berichtet
Ereignisse, nicht Absichten; der Kulturteil steht selten in der Meldung.

## Die drei Kategorien

| Kategorie | Erkennt | In v1 gemessen? |
|---|---|---|
| ANBAHNUNG | Transformation steht bevor oder beginnt gerade — höchste Priorität | **ja** |
| ERFOLG | Transformation erfolgreich abgeschlossen | nein |
| KRISE | Transformation gescheitert oder Unternehmen in Führungs-/Kulturkrise | nein |

Alle drei werden vergeben und berichtet. Gemessen und mit einer Trefferquote hinterlegt wird in v1
nur ANBAHNUNG (ADR-0010) — der Phasenplan der Spezifikation sieht für Phase 1 ausschließlich diese
Kategorie vor.

## Zielgruppen-Filter

**Harter Ausschluss** (Abschnitt 8.1 der Spezifikation, dazu die Branchenliste aus V0.2):

- Hauptsitz außerhalb Deutschlands
- Private-Equity-Portfoliounternehmen · Finanzdienstleistungsbranche
- Regelinsolvenz ohne Sanierungsplan (Ausnahme: KRISE-Kandidaten)
- Vier Branchen laut `config/branchen_ausschluss.yaml`; die übrigen aus der Liste der Spezifikation
  wirken über die Größe statt über die Branche (ADR-0024)

Der Ausschluss börsennotierter Unternehmen ist seit dem 12.08.2026 abgeschaltet — Begründung in
`config/boersennotiert.yaml`.

**Bevorzugt** — die sechs Fit-Kriterien aus Abschnitt 8.2. Sie schließen nichts aus, sondern
bestimmen die Reihenfolge. Zuordnung „Beobachtung → Zahl" in `config/scoring.yaml` unter
`fit_abbildung`.

**Zwei Widersprüche in der Spezifikation**, beide als Rückfrage offen: Abschnitt 5.2 nennt den
Einstieg eines Finanzinvestors als Eingangssignal, 8.1 PE-Eigentümerschaft als Ausschluss — das
Signal läuft ins Leere. Und 6.2 sieht die Auswertung von Kursverläufen börsennotierter Unternehmen
vor, die nach 8.1 ausgeschlossen wären. Umgang in v1: ausschließen wie in 8.1, den Fall aber
sichtbar führen und über die Review-Warteschlange freigebbar machen (ADR-0013).

## Ausdrücklich NICHT in v1

Keine CRM-Anbindung · kein Kununu, Glassdoor oder LinkedIn (technisch gesperrt, rechtlich
ungeklärt; gleichwertigen Ersatz gibt es nicht, ADR-0015) · keine kostenpflichtigen Datenquellen ·
keine Entity Resolution über das Handelsregister · keine Benutzerrollen · keine tägliche Taktung.

**Die Websuche nach Personen war bis zum 13.09.2026 ausgeschlossen.** Sie ist es nicht mehr, aber
in engen Grenzen: Gelesen wird die Website des Unternehmens selbst, nach geprüfter robots.txt und
ohne Impressum; berufliche Netzwerke, Bewertungsportale und Auskunfteien bleiben gesperrt
(ADR-0032). Eine neue Quelle wird **niemals** ohne den Ablauf `quelle-pruefen` freigeschaltet.

**Ansprechpartner laufen seit ADR-0030 im Lauf mit** (`scanner/enrich.py`), für jede Zeile des
Kandidatenblatts und für keine Meldung darüber hinaus. Das kehrt ADR-0007 um; die Entscheidung
und die damit übernommene Informationspflicht nach Art. 14 DSGVO stehen dort und in `PRIVACY.md`.
Zwei Quellen, in dieser Reihenfolge: der Artikeltext, und wenn der niemanden nennt, die Website
des Unternehmens (ADR-0032, `scanner/firmenseite.py`).

**Bei jeder Erweiterung prüfen, ob sie in dieser Liste steht. Wenn ja: notieren, nicht bauen.**

## Stack

Python 3.12+ · `uv` · `ruff` · `pyright` · `pytest` · SQLite unter `data/scanner.db`.

API-Zugang auf macOS über die Keychain (Account und Dienst unter `keychain` in
`config/lauf.yaml`), auf Windows und Linux über die Umgebungsvariable
`ANTHROPIC_API_KEY` — die hat immer Vorrang. Einrichtung: Ablauf `api-einrichten`. Der Schlüssel gehört nie in `CLAUDE.md`, `.env`, Logs oder Notizen.

Modelle: Haiku für Vorauswahl und Firmenerkennung, Sonnet für Bewertung und Aufhänger, Opus für die
Eskalation. Kennungen und Preise stehen mit Stand-Datum in `config/modelle.yaml`.

## Wichtige Befehle

```bash
# Reihenfolge: loeschen -> collect -> triage -> identify -> anhaeufung -> rules -> classify -> report
# anhaeufung läuft zusätzlich nach classify (reine Datenbankarbeit, kostenlos)
uv run scanner <stufe>     # collect | triage | identify | anhaeufung | rules | classify | report | run
uv run scanner run --resume <nr>                  # unvollständigen Lauf fortsetzen, ohne doppelt zu zahlen
uv run scanner entscheiden <nr> <freigegeben|abgelehnt|zurueckgestellt|ausnahme_freigegeben>
uv run scanner vertrieb <nr> <kontaktiert|gespraech|opportunity|gewonnen|verloren>

# Ansprechpartner — seit ADR-0030 Teil von `run`, für jede Zeile des Kandidatenblatts.
# Diese Befehle bleiben für den Einzelfall und für Nacharbeit:
uv run scanner ansprechpartner "<Firma>"
uv run scanner ansprechpartner --top 12
uv run scanner kontakte-loeschen "<Firma>"
uv run scanner kontakt-sperren "<Firma>" "<Name>"     # Widerspruch nach Art. 21 DSGVO

uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest
```

## Projektspezifische Regeln

1. **Der Claude-Aufruf liegt hinter genau einer Datei** (`scanner/claude.py`). Dort und nur dort
   sitzen Kostenzählung, Obergrenzen-Prüfung und Modellwahl.
2. **Nur `collect` ruft Quellwebseiten ab.** Alle anderen Stufen lesen aus SQLite.
   Eine benannte Ausnahme seit ADR-0032: `scanner/firmenseite.py` ruft die Website des
   jeweiligen Unternehmens ab, um einen Ansprechpartner zu finden. Das ist keine Quelle
   für Funde — es entsteht keine Meldung und kein Anlass, nur eine Telefonauskunft.
   Seit ADR-0033 liest derselbe Weg auch Firmenkennzahlen, und `scanner/wikidata.py` ruft
   einzelne Wikidata-Einträge ab — ausschließlich den Pfad `Special:EntityData`, den die
   robots.txt erlaubt, nie die gesperrte Suche.
3. **`findings` ist anhängend.** Nie überschreiben. Gelöscht wird ausschließlich durch die
   Aufbewahrungsfristen in `scanner/loeschen.py`, und dort wird der Text geleert, nicht die Zeile
   entfernt — sonst gehen die Prüfsummen verloren, an denen ein bereits gesammelter Artikel
   erkannt wird.
4. **Keine festen Werte im Code**, die sich ändern können: Modellkennungen, Preise, Domains,
   Schwellenwerte und Aufbewahrungsfristen stehen in `config/`.
5. **Kein Prompt-Wechsel ohne Messung** an echten Funden.
6. **Nichts wird versendet.** Die Ausgabe ist eine Excel-Datei mit Gesprächsaufhänger je Kandidat.
   Die Darstellung liegt in `scanner/excel.py`, das Sammeln und Ordnen in `scanner/report.py`.
   Der Aufhänger ist keine Rechtsfreigabe; für einen B2B-Telefonanruf gilt § 7 Abs. 2 Nr. 1 UWG,
   siehe `PRIVACY.md`.
   Seit ADR-0028 ist die Mappe zugleich **Eingabe**: `report` liest vor dem Schreiben die
   zuletzt erzeugte Datei und übernimmt „Ihre Entscheidung", „Grund" (ADR-0036), „Stand im Vertrieb",
   „Lead", „Nächster Schritt" und „Ihre Notiz" in die Datenbank (`scanner/uebernahme.py`), aus
   jedem Blatt mit `Fund-Nr.` — jeder Fall steht in genau einem Blatt (ADR-0039). Zugeordnet wird über die Spalte
   `Fund-Nr.` — die `findings.id`, **nicht** die `assessments.id` und **nicht** den Rang.
   Geschrieben wird nur, was sich geändert hat: `review_decisions` ist die Eichgrundlage aus
   ADR-0012, und eine mehrfach gezählte Entscheidung verfälscht sie.
   Die Mappe liegt im Ordner `berichte_ordner` aus `config/lauf.yaml`, seit 05.12.2026 ein
   per OneDrive synchronisierter SharePoint-Ordner (`report.berichte_ordner()`). „Neueste
   Mappe" heißt: das Datum im Dateinamen, nicht die Änderungszeit — im geteilten Ordner kann
   jeder einen alten Bericht anfassen. Tests schreiben nie dorthin (`tests/conftest.py`).
7. **Berichte und Datenbank gehören nie ins Repo.** Sie enthalten Kunden- und Personendaten.
8. **Eine Einstellung, die sich auf eine andere Einstellung bezieht, ist ein Fehler.** Am 10.08.2026
   kippte die Aufhänger-Schwelle lautlos ins Gegenteil, weil sie als Abstand zu einer Zahl definiert
   war, die verschoben wurde — 78 statt 4 Modellaufrufe, ohne Fehlermeldung.
9. **Ein Wert, der für einen Sonderlauf angehoben wird, wird im selben Arbeitsgang gesenkt.** Eine
   Absicht im Kommentar ist keine Senkung: `max_kosten_usd` und `max_alter_tage` standen dreimal
   auf Sonderwerten, viermal war die Rücksetzung angekündigt, keinmal geschehen. Folge war ein
   Bestand von 2613 unbewerteten Meldungen aus acht Wochen.

## Architektur-Entscheidungen

Alle in `docs/adr/`, Vorlage in `docs/adr/TEMPLATE.md`. Die tragenden:

| ADR | Entscheidung |
|---|---|
| [0001](docs/adr/ADR-0001-erfassung-und-bewertung-trennen.md) | Erfassung und Bewertung strikt trennen |
| [0003](docs/adr/ADR-0003-speicher-sqlite-eine-datei.md) | Speicher: SQLite, eine Datei, Rohfunde anhängend |
| [0004](docs/adr/ADR-0004-nachvollziehbarkeit-prompt-version-und-belegzitat.md) | Prompt-Prüfsumme, Belegzitat, erzwungenes Ausgabeformat |
| [0005](docs/adr/ADR-0005-modell-kaskade-und-kostenobergrenze.md) | Modell-Kaskade und Kostenobergrenze |
| [0007](docs/adr/ADR-0007-kontaktermittlung-als-eigene-spaete-stufe.md) | Ansprechpartner als eigene, späte Stufe — nur auf Abruf |
| [0008](docs/adr/ADR-0008-ausgabe-mit-gespraechsleitfaden.md) | Ausgabe mit Gesprächsleitfaden, kein Versand |
| [0010](docs/adr/ADR-0010-v1-fokussiert-auf-anbahnung.md) | v1 misst nur die Kategorie ANBAHNUNG |
| [0012](docs/adr/ADR-0012-score-mit-offenen-gewichten.md) | Score mit offengelegten Gewichten, gekennzeichnet als ungeeicht |
| [0013](docs/adr/ADR-0013-review-entscheidung-und-ventil.md) | Review-Entscheidung mitschreiben, Ausgeschlossene sichtbar lassen |
| [0014](docs/adr/ADR-0014-excel-als-ausgabeformat.md) | Excel als Ausgabeformat |
| [0017](docs/adr/ADR-0017-quellenstrategie-korrigiert.md) | Quellenstrategie: Stellenanzeigen und Tarifverträge statt nur Presse |
| [0018](docs/adr/ADR-0018-fehlerisolation-und-teilstatus.md) | Fehler je Quelle isolieren, Teilstatus ausweisen |
| [0020](docs/adr/ADR-0020-ki-firmenerkennung-vor-den-regeln.md) | Firmenerkennung vor den harten Regeln |
| [0021](docs/adr/ADR-0021-passung-und-anlassart-wirksam-machen.md) | Alle sechs Fit-Kriterien befüllen, Anlassart gewichten |
| [0022](docs/adr/ADR-0022-vorauswahl-oeffnen.md) | Vorauswahl öffnen: ein billiges Modell sortiert sichtbar aus |
| [0023](docs/adr/ADR-0023-rangfolge-statt-tor.md) | Rangfolge statt Tor: bewertete Funde rutschen nach unten statt zu verschwinden |
| [0024](docs/adr/ADR-0024-branchen-und-signale-nach-v02.md) | Spezifikation V0.2: 19 Branchenwerte, Anlassarten nach Rangfolge |
| [0025](docs/adr/ADR-0025-anlass-zaehlt-auch-ohne-kulturbeleg.md) | Ein echter Anlass zählt auch ohne Kulturbeleg als Lead |
| [0026](docs/adr/ADR-0026-anhaeufung-wirkt-auf-die-rangfolge.md) | Die gesammelte Firmengeschichte wirkt auf die Rangfolge |
| [0027](docs/adr/ADR-0027-phase-vom-kulturbeleg-entkoppeln.md) | Die Phase ist vom Kulturbeleg entkoppelt |
| [0028](docs/adr/ADR-0028-eintragungen-aus-der-excel-uebernehmen.md) | Eintragungen aus der Excel werden bei jedem Lauf übernommen |
| [0029](docs/adr/ADR-0029-kennzahlen-aus-dem-artikeltext.md) | Kennzahlen zum Unternehmen aus dem Artikeltext, mit Belegpflicht |
| [0030](docs/adr/ADR-0030-ansprechpartner-fuer-alle-kandidaten.md) | Ansprechpartner für alle Kandidaten, als Teil des Laufs — kehrt ADR-0007 um |
| [0031](docs/adr/ADR-0031-freigegebene-zeilen-bleiben-in-der-liste.md) | Eine freigegebene Zeile bleibt in der Liste — abgelöst durch ADR-0039 |
| [0032](docs/adr/ADR-0032-firmenwebsite-als-zweite-namensquelle.md) | Firmenwebsite als zweite Namensquelle, mit Rechtsprüfung je Domain |
| [0033](docs/adr/ADR-0033-kennzahlen-aus-website-und-wikidata.md) | Kennzahlen: sieben Angaben, aus Artikel, Firmenwebsite und Wikidata, je mit Herkunft |
| [0034](docs/adr/ADR-0034-nur-transformationsfaelle-und-mindestgroesse.md) | In die Liste nur Fälle mit Phase und ab Mindestgröße (500 MA / 400 Mio. €); der Rest steht im Blatt „Aussortiert“ |
| [0035](docs/adr/ADR-0035-finanzvorgang-und-einrichtung-sind-kein-anlass.md) | Reiner Finanz- oder Rechtsvorgang und Einrichtungen ohne Unternehmensform bekommen keine Phase — gemessen an 48 Entscheidungen, kein Lead verloren |
| [0036](docs/adr/ADR-0036-grund-als-feste-kategorie.md) | Der Grund einer Entscheidung als feste Kategorie in eigener Tabelle — zählbar, ohne die Eichgrundlage doppelt zu zählen |
| [0037](docs/adr/ADR-0037-szenario-firmenablehnung-eine-zeile-je-firma.md) | Spalte „Transformationsszenario“ (anstehend / abgeschlossen / gescheitert); Freigabe schlägt späteren Regelausschluss; Ablehnung „zu klein“, „Zielgruppe“ gilt für die Firma („bereits Kunde“ seit ADR-0040 nicht mehr); eine Zeile je Firma; Anlass „sonstiges“ ohne Szenario |
| [0038](docs/adr/ADR-0038-zitatpruefung-und-meldungen-ohne-firma.md) | Zitatprüfung liest Überschrift und Text und verzeiht Schreibweisen, nicht Umformulierungen; Meldungen ohne einzelne Firma stehen im Blatt „Aussortiert“ |
| [0039](docs/adr/ADR-0039-arbeitsliste-in-arbeit-und-archiv.md) | Jeder Fall in genau einem Blatt: Kandidaten, „In Arbeit“ (freigegeben), „Archiv“ (gewonnen / verloren / abgeschlossen), Aussortiert mit Spalte „Zurückholen“; Spalten „Lead“, „Nächster Schritt“, „Verlauf“; „Behalten“ entfällt |
| [0040](docs/adr/ADR-0040-beziehung-lc-und-gemessene-verzichte.md) | Spalte „Beziehung LC“ aus `config/beziehungen.yaml` (von Git ignoriert); „bereits Kunde“ gilt nur für die Meldung; Spalte „Branche“ aus der Bewertung; Menü „Ihre Entscheidung“: offen / in Arbeit / abgelehnt / zurückgestellt; unbekannte Größe, Rollenfilter für Führungswechsel und Branchen-Negativliste nach Messung nicht gebaut |
| [0041](docs/adr/ADR-0041-sicherung-nach-jedem-lauf.md) | Nach jedem Lauf eine Kopie von Datenbank und Kundenliste in den SharePoint-Ordner „Backup“, die vier neuesten bleiben; Löschkonzept in `PRIVACY.md` dafür noch nachzutragen |

Vollständige Liste inklusive der überholten: `ls docs/adr/`.

## Wo was liegt

| Ort | Inhalt |
|---|---|
| `docs/adr/` | Architektur-Entscheidungen mit Begründung — die Entscheidungsschicht |
| `START-HIER.md` | Einstieg für den Betreiber — die Sätze, die funktionieren |
| `docs/kunde/UEBERGABE.md` | Betrieb, Kosten, Bedienung, offene Punkte |
| `docs/kunde/EINRICHTUNG-WINDOWS.md` | Einrichtung auf Windows, Schritt für Schritt |
| `config/` | Alles, was sich ohne Codeänderung ändern darf |
| `prompts/` | Die Anweisungstexte an das Modell, je mit Prüfsumme versioniert |
| `scripts/` | Auswertungs- und Messwerkzeuge, kein Teil des Laufs |
| `eval/` | Offline-Messung gegen Labeldateien |
| `PRIVACY.md` | Datenschutz, Löschregeln, UWG-Kopplung, offene Punkte |

## Wenn der Betreiber mit dir arbeitet

Dieses Projekt läuft nicht nur in der Entwicklung, sondern im Betrieb beim Auftraggeber. Dort
bedient es ein Mensch ohne Programmierhintergrund — über ein Gespräch mit dir, nicht über die
Befehlszeile. Vier Sätze wirst du regelmäßig hören:

| Was gesagt wird | Was zu tun ist |
|---|---|
| „Richte alles ein" / „erste Schritte" | Ablauf `einrichten` unter `.claude/skills/`. Prüft was fehlt, installiert nach, erzeugt den ersten Bericht |
| „Starte den Lauf" | **In einem eigenen Fenster starten, nie direkt** — deine Befehle laufen höchstens zehn Minuten, ein Lauf braucht länger. Windows: `powershell -Command "Start-Process powershell -ArgumentList '-NoExit','-File','scripts\lauf-starten.ps1'"` — der Umweg über `powershell -Command` ist nötig, weil dein Werkzeug dort als Git-Bash laufen kann, das `Start-Process` nicht kennt. Der Bericht öffnet sich am Ende von selbst |
| „Prüf mal diese Quelle" / „Können wir X dazunehmen" | Ablauf `quelle-pruefen` unter `.claude/skills/`. **Niemals eine Quelle aktiv schalten ohne die Rechtsprüfung** — auch nicht auf ausdrückliche Bitte |
| „Warum steht bei Firma Y kein Name?" | In der Excel steht „kein Name im Artikeltext". Bei etwa zwei von drei Firmen ist das normal (14 von 20, gemessen 16.08.2026) — nicht als Fehler behandeln, die Meldung nennt schlicht niemanden |
| „Bleiben meine Eintragungen erhalten?" | Ja, seit ADR-0028: „Ihre Entscheidung", „Grund", „Stand im Vertrieb", „Lead", „Nächster Schritt" und „Ihre Notiz" werden beim nächsten Lauf aus der letzten Mappe übernommen, aus jedem Blatt mit `Fund-Nr.` (ADR-0039), dazu „Zurückholen" im Blatt „Aussortiert". Bedingung: Datei gespeichert, geschlossen, Spalte `Fund-Nr.` unangetastet. Die Spalte „Verlauf" ist eine Anzeige und wird nicht übernommen |
| „Das kostet zu viel" | `max_kosten_usd` in `config/lauf.yaml` senken, oder `effort` in `config/modelle.yaml` von `high` auf `medium` (halbiert die Bewertungskosten, siehe `docs/kunde/UEBERGABE.md`) |

**Drei Dinge, die im Betrieb anders wiegen als in der Entwicklung:**

1. **Jeder Modellaufruf kostet den Betreiber echtes Geld.** Vor jedem bezahlten Befehl sagen,
   was er ungefähr kostet — die Rechnung dafür steht in `UEBERGABE.md`, Abschnitt 2. Niemals
   einen Lauf „zum Ausprobieren" starten.
2. **Die Aufbewahrungsfristen und die Widerspruchs-Sperrliste sind Rechtspflichten, keine
   Einstellungen.** Wer sie ändert, ändert die Rechtsgrundlage. Fristen in `config/lauf.yaml`
   nur nach ausdrücklicher Ansage ändern, `PRIVACY.md` gar nicht.
3. **Erklären statt nur ausführen.** Der Betreiber verantwortet, was hier passiert. Was er
   nicht versteht, kann er nicht verantworten — also in jeder Antwort sagen, was getan wurde
   und was es bewirkt, in normaler Sprache.

## Arbeitsweise in diesem Repository

- Kleine, nachvollziehbare Schritte. Nach jedem Baustein prüfen, ob die Daten so ankommen wie
  erwartet — beobachtet, nicht behauptet.
- Recherche vor dem Bau, ADR bei jeder Entscheidung mit Tragweite.
- Sprache: Code, Kommentare, Commits und Konfigurationsschlüssel auf Englisch. Doku, ADRs und alle
  nutzerseitigen Texte auf Deutsch mit echten Umlauten.
- **Code-Kommentare begründen die Sache, nicht ihre Entstehung.** Sie nennen keine Personen, keine
  Gesprächszitate und keinen Verlauf einer Diskussion. Wer wissen will, warum etwas so ist, findet
  den Grund; wer wissen will, wer das gesagt hat, findet ihn nicht — das gehört nicht in Quellcode,
  der weitergegeben wird.
