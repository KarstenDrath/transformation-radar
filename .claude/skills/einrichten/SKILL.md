---
name: einrichten
description: Das Programm auf einem neuen Rechner betriebsbereit machen — prüfen was fehlt, nachinstallieren, den ersten Bericht erzeugen. Nutze diesen Ablauf bei "richte alles ein", "erste Schritte", "wir richten das jetzt ein", "installier das", "einrichten", "los geht's", "was muss ich als Erstes tun", oder wenn ein Befehl scheitert, weil uv oder die Programmbausteine fehlen.
---

# Das Programm betriebsbereit machen

**Deine Aufgabe: Du führst durch die Einrichtung. Der Mensch schaut zu und tippt nur, wo es
um seinen Zugang geht.**

Vor dir sitzt jemand ohne Programmierhintergrund, wahrscheinlich zu zweit vor einem
Bildschirm. **Sag vor jedem Schritt in einem Satz, was du tust und warum.** Nach jedem Schritt
sagst du, was du siehst — nicht „erledigt", sondern die Zahl oder die Zeile, an der man es
erkennt.

**Die Reihenfolge ist bewusst so.** Nach Schritt 4 liegt ein fertiger Bericht auf dem
Bildschirm — ohne dass ein Zugang eingerichtet oder ein Cent ausgegeben sein muss. Erst
danach kommt alles, was Geld kostet. **Zieh keinen späteren Schritt vor**, besonders nicht
`scanner report`: Der braucht den Zugang aus Schritt 5.

---

## Schritt 1 — Bestandsaufnahme

Führe der Reihe nach aus und berichte, was da ist und was fehlt:

```
git --version
uv --version
```

Auf Windows zusätzlich, um den Ablageort zu prüfen:

```
Get-Location
```

**Worauf du achtest:**

- **`git` fehlt** → Das ist ein Fall für den Menschen: <https://git-scm.com/downloads/win>
  herunterladen und den Installer starten, alle Vorgaben übernehmen. Danach dieses Fenster
  neu öffnen. Du kannst das nicht für ihn tun.
- **`uv` fehlt** → Das machst du in Schritt 2.
- **Der Pfad beginnt nicht mit `C:`** (also `D:`, `E:`, `F:` …) → **Halt.** Der Ordner wird
  gerade vom USB-Stick aus betrieben. Alles funktioniert scheinbar — bis der Stick gezogen
  wird, dann sind Datenbank und Berichte weg. Sag dem Menschen: Der Ordner muss auf die
  Festplatte, nach `C:\Users\<name>\transformation-scanner`. **Der Ordnername bleibt dabei
  genau so** — er steht in jeder Anleitung und in der Wochenautomatik.
- **Der Pfad enthält `OneDrive`** → **Halt.** Sag dem Menschen: Der Ordner liegt in einem
  Ordner, den OneDrive im Hintergrund abgleicht. Die Datenbank kann dabei beschädigt werden,
  während ein Lauf schreibt. Der Ordner gehört nach `C:\scanner` oder
  `C:\Users\<name>\transformation-scanner`, außerhalb von OneDrive. Erst verschieben, dann
  weitermachen.

## Schritt 2 — uv nachinstallieren, falls es fehlt

`uv` besorgt Python und alle Programmbausteine. Ohne läuft nichts.

**Windows:**
```
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

**macOS oder Linux:**
```
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**Danach musst du dem Menschen sagen:** Das Terminal — und bei der Desktop-App die ganze
Anwendung — muss einmal geschlossen und neu geöffnet werden. Sonst kennt es den neuen Befehl
nicht. **Das ist die häufigste Ursache dafür, dass es „nicht funktioniert".**

**Und sag ihm VOR dem Neustart:** Dabei geht dieses Gespräch verloren. Danach den
Ordner wieder auswählen und noch einmal „Richte alles ein“ sagen — es geht dann bei
Schritt 3 weiter, weil `uv` jetzt da ist. Ohne diesen Hinweis steht er ratlos vor einem
leeren Fenster.

Nach dem Neustart prüfst du mit `uv --version`, dass eine Versionsnummer kommt.

**Dann sofort Python dazuholen — das ist der große Brocken:**

```
uv python install 3.12
```

**Sag vorher an:** rund 30 MB, ein bis zwei Minuten, braucht Internet. Über ein Handynetz
kann es deutlich länger dauern. Machst du das hier nicht, holt Schritt 3 beides auf einmal,
und der Mensch sitzt vor einer Anzeige, die sich minutenlang nicht bewegt.

> **Bricht es ab:** Netz zu schwach. Anderes WLAN oder Handy-Hotspot. Ohne diesen Schritt
> geht es nicht weiter — es gibt keinen Umweg.

> **Fehler mit „Ausführungsrichtlinie" oder „execution policy":** Eine Firmenrichtlinie
> blockiert Skripte. Versuch es dann mit `winget install --id=astral-sh.uv -e`. Scheitert
> auch das, braucht der Mensch seine IT — sag es klar, statt weitere Wege zu probieren.

## Schritt 3 — Die Programmbausteine holen

```
uv sync
```

**Sag vorher an:** Das lädt rund 110 MB aus dem Netz und dauert ein bis zwei Minuten. **Ohne
Internetverbindung geht es nicht.**

**Wenn es abbricht:** Netz zu schwach. Frag nach einem anderen Zugang — anderes WLAN,
Handy-Hotspot. Es gibt keinen Weg um diesen Schritt herum.

Danach zur Kontrolle:

```
uv run scanner --help
```

**Sehen musst du** eine Liste von Befehlen, beginnend mit `collect`.

## Schritt 4 — Das Ergebnis zeigen · hier wird es sichtbar

**Kein Befehl. Die Arbeitsmappe liegt schon im Paket.**

Nenne dem Menschen den vollständigen Pfad der Datei im Berichtsordner (`berichte_ordner` in `config/lauf.yaml`, leer = `berichte/`) und bitte ihn, sie zu
öffnen. Sag dazu, was ihn erwartet: acht Blätter, das wichtigste heißt „Kandidaten", oben
stehen die Firmen mit der höchsten Priorität, rechts die Spalten für seine Eintragungen.

**Warum hier kein Befehl steht:** `uv run scanner report` würde für Kandidaten ohne
gespeicherten Gesprächsaufhänger je einen schreiben, und das sind Modellaufrufe. Der Zugang
dafür wird erst im nächsten Schritt eingerichtet — der Befehl bräche also mit einer
Schlüssel-Fehlermeldung ab, bevor überhaupt etwas zu sehen ist.

**An dieser Stelle ist bewiesen, dass die Daten vollständig angekommen sind.** Sag das
ausdrücklich.

> **Es liegt keine Arbeitsmappe im Berichtsordner:** Dann ist beim Kopieren etwas übersehen
> worden. Prüfe die Größe von `data/scanner.db` — unter einem Megabyte ist auch die Datenbank
> leer, und dann fehlt der halbe Ordner.

## Schritt 5 — Der Zugang zum Sprachmodell

> **Sag ihm VOR diesem Schritt:** Auch hier muss die Anwendung am Ende einmal geschlossen
> und neu geöffnet werden, und auch dabei geht das Gespräch verloren. Danach den Ordner
> wieder auswählen und „Richte alles ein" sagen — es geht dann bei Schritt 6 weiter. Ohne
> diesen Neustart kennt dein eigenes Fenster den Schlüssel nicht, und die Prüfung meldet
> „KEIN Schluessel gesetzt", obwohl der Mensch alles richtig eingetragen hat.

**Folge dem Ablauf `api-einrichten`** (in `.claude/skills/api-einrichten/`). Dort steht alles:
welche Fenster du öffnest, was der Mensch einträgt, und die eine Regel, die alles andere
schlägt — **du lässt dir den Schlüssel niemals nennen und schreibst ihn niemals irgendwohin.**

Danach zur Kontrolle:

```
uv run scanner collect --dry-run
```

Der Trockenlauf prüft Konfiguration und Ablauf, ohne eine Quelle oder das Modell aufzurufen.
Kostet nichts.

> **Achtung, er prüft den Schlüssel NICHT.** Der Trockenlauf fasst ihn nicht an. Ein
> abgeschnittener oder widerrufener Schlüssel besteht diese Probe trotzdem. Sag dem Menschen
> deshalb nicht „alles bereit", sondern: Konfiguration und Ablauf stimmen; ob der Schlüssel
> wirklich trägt, zeigt erst der erste Lauf.

## Schritt 6 — Der erste eigene Bericht

Jetzt, mit hinterlegtem Zugang, geht auch der Befehl:

```
uv run scanner report
```

**Kosten: wenige Cent**, meist unter 0,20 USD — er schreibt für Kandidaten ohne Aufhänger je
einen, und das ist ein Modellaufruf (gemessen 24.08.2026: 19 Stück für 0,19 USD).

**Sehen musst du** eine Zeile wie:
`[scanner] Bericht erstellt: C:\...\berichte\2026-08-25.xlsx`

Eine neue Datei — die alte bleibt liegen, es wird nie etwas überschrieben.

> **Bricht der Befehl mit einer Schlüssel-Meldung ab:** Schritt 5 hat nicht gegriffen, oder das
> Fenster ist älter als der Eintrag. Fenster schließen, neu öffnen, noch einmal.

## Schritt 7 — Was du zum Schluss sagst

Fasse in normaler Sprache zusammen, ohne Fachwörter:

1. **Was jetzt geht** — ein Bericht auf Knopfdruck aus den vorhandenen Daten, und ab jetzt
   auch neue Läufe
2. **Was ein Lauf kostet** — die Rechnung steht in `docs/kunde/UEBERGABE.md`, Abschnitt 2.
   Nenne die Größenordnung, nicht nur die Formel
3. **Was als Nächstes sinnvoll ist** — der erste eigene Wochenlauf. **Den startest du für
   ihn**, in einem eigenen Fenster (Befehl unten). Sag vorher: dauert zwanzig Minuten bis zwei
   Stunden, kostet ein bis drei US-Dollar, und das Fenster darf im Hintergrund stehen bleiben —
   am Ende öffnet sich der Bericht von selbst. Frag ihn, ob er das jetzt will
4. **Die wöchentliche Automatik** — steht in `docs/kunde/EINRICHTUNG-WINDOWS.md`, Schritt 7

---

## Was du in diesem Ablauf nie tust

- **`uv run scanner run` direkt ausführen.** Deine Befehle laufen höchstens zehn Minuten,
  ein Lauf braucht zwanzig Minuten bis zwei Stunden. Er würde mittendrin abgeschnitten, und
  die Wiederaufnahme `--resume` bezahlt Sammeln und Vorauswahl ein zweites Mal (gemessen
  24.08.2026: rund 1 USD je Versuch).

  **Stattdessen startest du ihn in einem eigenen Fenster** — dort läuft er unabhängig von dir
  weiter, und am Ende öffnet sich der Bericht von selbst:

  **Windows:**
  ```
  powershell -Command "Start-Process powershell -ArgumentList '-NoExit','-File','scripts\lauf-starten.ps1'"
  ```

  Der Umweg über `powershell -Command` ist Absicht: Dein Werkzeug läuft auf Windows
  möglicherweise als Git-Bash, und dort gibt es `Start-Process` nicht. So funktioniert der
  Befehl aus beiden Shells.

  **macOS:**
  ```
  open -a Terminal scripts/lauf-starten.sh
  ```

  **Sag dazu, was gleich passiert:** Ein zweites Fenster geht auf, darin läuft der Durchlauf
  sichtbar ab. Er dauert zwanzig Minuten bis zwei Stunden und kostet ein bis drei US-Dollar.
  Das Fenster darf im Hintergrund stehen bleiben; abbrechen geht jederzeit mit Strg+C, ohne
  dass etwas verloren geht. Wenn es fertig ist, öffnet sich die Excel-Datei automatisch.

  **Und sag, dass du dann nichts mehr davon mitbekommst** — du siehst nicht, was in dem
  Fenster passiert. Wer wissen will, wie es lief, sagt es dir hinterher, dann schaust du in
  den Bericht.
- **Einen vollen Lauf vorschlagen, um „zu testen".** Der Bericht aus Schritt 4 zeigt alles,
  worauf es ankommt, für wenige Cent.
- **`uv run scanner ansprechpartner` ausführen.** Das erzeugt personenbezogene Daten und löst
  eine Informationspflicht nach Art. 14 DSGVO aus. Erklären ja, ausführen nur auf
  ausdrückliche Bitte.
- **Den Befehl `entscheiden` oder `vertrieb` vorführen.** Beide erwarten die Nummer der
  **Bewertung**, nicht die Fund-Nummer aus der Excel-Spalte „Fund-Nr.“ und erst recht nicht
  den Rang. Wer die falsche eintippt, entscheidet über einen anderen Fund, ohne
  Fehlermeldung. Beide Befehle werden im Betrieb auch nicht mehr gebraucht: Seit ADR-0028
  trägt der Betreiber direkt in die Excel-Spalten „Ihre Entscheidung“, „Stand im Vertrieb“
  und „Ihre Notiz“ ein, und der nächste Lauf übernimmt das von selbst in die Datenbank.
  Verweise darauf — und sag dazu, dass die Datei dafür gespeichert und geschlossen sein muss.
- **Etwas als erledigt melden, das du nicht gesehen hast.** Jeder Schritt endet mit einer
  Ausgabe. Kommt sie nicht, sag das, statt weiterzumachen.
