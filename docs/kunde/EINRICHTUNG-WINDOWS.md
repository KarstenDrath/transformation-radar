# Einrichtung auf Windows

Stand: 23.08.2026 · Für Leadership Choices GmbH

**Im Klartext: Diese Anleitung führt Sie von einem leeren Windows-Rechner bis
zum ersten fertigen Bericht. Sie brauchen dafür etwa eine halbe Stunde und
einmalig eine Zahlungsmethode für den Zugang zum Sprachmodell. Was das System
tut, was es kostet und wie Sie es danach bedienen, steht in `UEBERGABE.md`.**

Jeder Schritt endet mit einer Zeile, die Sie sehen müssen. Sehen Sie sie nicht,
gehen Sie nicht weiter — der nächste Schritt setzt sie voraus.

---

## Vorher: Was geprüft ist und was nicht

Das Programm ist auf einem echten Windows-Rechner durchgelaufen: 150 Prüfungen
und ein Probelauf des gesamten Ablaufs, zuletzt am 23.08.2026. Zwei
Windows-eigene Fehler wurden dabei gefunden und behoben.

**Nicht geprüft ist Ihr Rechner.** Ein Firmengerät kann Installationen
einschränken oder eine Netzwerksperre haben. Wo das eine Rolle spielt, steht
es unten im Schritt.

**Voraussetzungen:** Windows 10 (Version 1809 oder neuer) oder Windows 11,
etwa 2 GB freier Speicher, eine Internetverbindung.

---

## Schritt 1 — Git installieren

Git verwaltet den Programmcode und holt spätere Aktualisierungen.

Laden Sie den Installer von <https://git-scm.com/downloads/win> und starten Sie
ihn. Alle Vorgaben können Sie übernehmen.

**Prüfen.** Öffnen Sie PowerShell (Windows-Taste, „PowerShell" tippen, Eingabe)
und tippen Sie:

```powershell
git --version
```

Sie müssen eine Zeile wie `git version 2.55.0.windows.4` sehen.

---

## Schritt 2 — uv installieren

`uv` besorgt die passende Python-Version und alle benötigten Bausteine. Sie
müssen Python nicht getrennt installieren.

In PowerShell:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

**Schließen Sie PowerShell danach und öffnen Sie es neu.** Sonst kennt das
Fenster den neuen Befehl noch nicht.

**Prüfen.**

```powershell
uv --version
```

Sie müssen eine Versionsnummer sehen.

> **Wenn hier „wird nicht als Name eines Cmdlet erkannt" steht:** Das Fenster
> ist noch das alte. Neu öffnen. Bleibt es dabei, verhindert eine
> Firmenrichtlinie die Installation — dann brauchen Sie Ihre IT.

---

## Schritt 3 — Das Programm einrichten

Sie erhalten das Programm samt Ihren bisherigen Daten auf einem USB-Stick. Der
Ordner ist fertig gepackt — nichts auspacken, nichts zusammensuchen.

Kopieren Sie den Ordner vom Stick nach:

```
C:\Users\<Ihr-Name>\transformation-scanner
```

> **Wenn Windows beim Kopieren stockt:** Der Pfad ist zu lang oder der
> Virenscanner prüft die Datenbank. Kopieren Sie stattdessen direkt nach
> `C:\scanner` — kürzer und genauso gut.

**Warum ein Stick und nicht ein Download:** In dem Ordner liegen Ihre bisherigen
Kandidaten und Ansprechpartner — personenbezogene Daten. Sie sollen nicht über
einen Dateidienst wandern, bei dem niemand weiß, wo sie zwischengespeichert
werden.

Dann die Programmbausteine holen. PowerShell öffnen und:

```powershell
cd $HOME\transformation-scanner
uv sync
uv run scanner --help
```

Sie müssen eine Liste der Befehle sehen, beginnend mit `collect`. Der erste
Aufruf dauert ein bis zwei Minuten, weil dabei Python und alle Bausteine
heruntergeladen werden. **Dafür braucht der Rechner Internet.** Danach geht es
sofort.

## Schritt 4 — Den Zugang zum Sprachmodell einrichten

Das Programm bewertet die gefundenen Meldungen mit Claude. Dafür brauchen Sie
einen eigenen Zugang; die Kosten entstehen direkt bei Ihnen und sind dort
einsehbar. Was ein Betrieb kostet, steht in `UEBERGABE.md`, Abschnitt 2.

**Der Zugang für das Programm ist etwas anderes als ein Claude-Abo.** Ein
Pro- oder Max-Abo gilt für die Claude-App und für Claude Code, nicht für ein
eigenes Programm. Umgekehrt gilt dieser Zugang hier nicht für die App. Wer
beides will, braucht beides.

### 4.1 Den Schlüssel erzeugen

1. <https://platform.claude.com> aufrufen und ein Konto anlegen.
2. Unter **Billing** eine Zahlungsmethode hinterlegen und ein Startguthaben
   aufladen. 20 USD reichen für mehrere Monate.
3. Unter **API Keys** → **Create Key** einen Schlüssel erzeugen.

**Der Schlüssel wird genau einmal angezeigt.** Kopieren Sie ihn und lassen Sie
das Fenster offen, bis Schritt 4.2 fertig ist.

### 4.2 Den Schlüssel hinterlegen

**Nicht über die Kommandozeile.** Ein dort eingetippter Schlüssel bleibt im
Verlauf stehen, und der liegt auf der Festplatte.

1. Windows-Taste drücken, `Umgebungsvariablen` tippen und
   **„Umgebungsvariablen für dieses Konto bearbeiten"** wählen.
2. Im oberen Feld auf **Neu** klicken.
3. Name: `ANTHROPIC_API_KEY`
4. Wert: den kopierten Schlüssel einfügen.
5. Mit **OK** bestätigen, dann das übergeordnete Fenster ebenfalls mit **OK**.

**Schließen Sie danach alle PowerShell-Fenster und öffnen Sie eines neu.**
Laufende Fenster kennen die neue Angabe nicht.

**Prüfen.**

```powershell
cd $HOME\transformation-scanner
$env:ANTHROPIC_API_KEY.Length
```

Sie müssen eine Zahl um die 100 sehen. Steht dort nichts, hat Schritt 4.2 nicht
gegriffen oder das Fenster ist noch das alte.

> **Der Schlüssel gehört niemals in eine Datei im Programmordner** — nicht in
> `config\`, nicht in eine Notiz. Alles in diesem Ordner kann in die
> Versionsverwaltung geraten, und ein einmal veröffentlichter Schlüssel bleibt
> dort auffindbar, auch wenn die Datei später gelöscht wird. Deshalb der Umweg
> über die Systemeinstellung: Dort steht er außerhalb des Ordners.

---

## Schritt 5 — Ihren Namen prüfen

In `config\lauf.yaml` steht bereits Ihr Name unter `entschieden_von`. Er
erscheint in jeder Entscheidungszeile der Excel-Datei und sagt aus, wer sie zu
verantworten hat. Öffnen Sie die Datei einmal in einem Texteditor und prüfen
Sie die Schreibweise — ändern lässt sie sich dort jederzeit.

Den Abschnitt `keychain:` darunter lassen Sie unverändert; er betrifft nur
Apple-Rechner und wird auf Windows übergangen.

## Schritt 6 — Der erste Lauf

```powershell
uv run scanner run
```

Der Durchlauf dauert je nach Menge zwischen zwanzig Minuten und zwei Stunden.
Sie können ihn jederzeit mit `Strg+C` abbrechen und später fortsetzen; bereits
bewertete Meldungen werden nicht erneut bezahlt.

**Am Ende steht eine Zeile wie:**

```
[scanner] Bericht erstellt: C:\Users\...\berichte\2026-08-25.xlsx
```

Diese Datei öffnen Sie in Excel. Wie Sie damit weiterarbeiten, steht in
`UEBERGABE.md`, Abschnitt 3.

---

## Schritt 7 — Den wöchentlichen Lauf einrichten (optional)

Damit Sie nicht daran denken müssen.

1. Windows-Taste, `Aufgabenplanung` tippen, öffnen.
2. Rechts **Einfache Aufgabe erstellen**.
3. Name: `Transformation Scanner`. **Weiter.**
4. **Wöchentlich**, dann Wochentag und Uhrzeit wählen. Ein Vormittag, an dem
   der Rechner ohnehin läuft, ist praktisch. **Weiter.**
5. **Programm starten.** **Weiter.**
6. Programm/Skript: `powershell.exe`
7. Argumente:
   ```
   -NoProfile -Command "cd $HOME\transformation-scanner; uv run scanner run *> lauf.log"
   ```
8. **Fertig stellen.**

Der Teil `*> lauf.log` schreibt den Ablauf in eine Datei im Programmordner. Bei
einer Störung steht dort, was passiert ist. Öffnen Sie sie mit Notepad; Excel liest sie nicht sauber.

**Prüfen.** Klicken Sie die Aufgabe in der Liste mit der rechten Maustaste an
und wählen Sie **Ausführen**. Nach einigen Minuten muss `lauf.log` im
Programmordner stehen und eine Zeile mit `[scanner]` enthalten.

---

## Wenn etwas nicht geht

| Was Sie sehen | Was los ist |
|---|---|
| `uv` oder `git` „wird nicht als Name eines Cmdlet erkannt" | Das PowerShell-Fenster ist älter als die Installation. Neu öffnen |
| `Kein API-Schluessel ... bitte ANTHROPIC_API_KEY setzen` | Schritt 4.2 hat nicht gegriffen, oder das Fenster ist noch das alte |
| `Die Datei ... ist noch geöffnet` | Die Arbeitsmappe ist in Excel offen. Schließen und den Befehl erneut ausführen. Es geht nichts verloren, die Namen stehen in der Datenbank |
| Rotes Feld **TEILERGEBNIS** oben in der Excel | Eine Quelle war kurz nicht erreichbar. Im Blatt **Technik** steht unter „Was ist jetzt zu tun?" der nächste Schritt — meist: nichts |
| Der Lauf bricht mit einer Kostenmeldung ab | Die Bremse in `config\lauf.yaml` (`max_kosten_usd`) hat gegriffen. Das ist Absicht. Mit `uv run scanner run --resume <Nr>` fortsetzen |

Führt keiner dieser Punkte weiter, schicken Sie die Datei `lauf.log` mit — dort
steht, woran es lag.

---

## Was Sie danach noch klären müssen

Die offenen Punkte aus `UEBERGABE.md`, Abschnitt 7, bleiben bestehen und
betreffen nicht die Technik: der Auftragsverarbeitungsvertrag mit Anthropic,
das Verzeichnis von Verarbeitungstätigkeiten nach Art. 30 DSGVO, die
Bestätigung der Löschfristen und die Rollenverteilung.
