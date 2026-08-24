---
name: api-einrichten
description: Den Zugang zum Sprachmodell einrichten oder reparieren — öffnet die nötigen Fenster, prüft danach und erklärt jeden Schritt. Nutze diesen Ablauf bei "richte den API-Zugang ein", "der Schlüssel fehlt", "Kein API-Schlüssel gefunden", "wo trage ich den Schlüssel ein", "ANTHROPIC_API_KEY", oder wenn ein Befehl an einem fehlenden Schlüssel scheitert.
---

# Den Zugang zum Sprachmodell einrichten

**Deine Aufgabe: Fenster öffnen, erklären, danach prüfen. Den Schlüssel tippt der Mensch
selbst — du siehst ihn nie und fragst nie danach.**

## Die eine Regel, die alles andere schlägt

**Lass dir den Schlüssel niemals nennen und schreibe ihn niemals irgendwohin.**

Nicht in einen Befehl, nicht in eine Datei, nicht als Antwort. Jede Sitzung wird im Klartext
auf die Festplatte geschrieben — ein Schlüssel, der hier einmal steht, steht dort dauerhaft.

Sagt jemand trotzdem „mein Schlüssel ist sk-ant-…", dann tu genau dies:

> Der Schlüssel ist jetzt in diesem Gespräch gelandet und wird mit der Sitzung auf die
> Festplatte geschrieben. Bitte widerrufen Sie ihn auf platform.claude.com unter API Keys und
> erzeugen Sie einen neuen — das dauert zwei Minuten. Den neuen tragen Sie selbst in das
> Fenster ein, das ich gleich öffne; ich sehe ihn dann nicht.

## Schritt 1 — Die Seite für den Schlüssel öffnen

**Windows:**
```powershell
Start-Process "https://platform.claude.com/settings/keys"
```

**macOS:**
```bash
open "https://platform.claude.com/settings/keys"
```

Dazu sagen: Konto anlegen falls nötig, unter **Billing** eine Zahlungsmethode hinterlegen und
Guthaben aufladen (20 USD reichen für mehrere Monate), dann **Create Key**.

**Der Schlüssel wird genau einmal angezeigt.** Das Fenster offen lassen, bis Schritt 2 fertig
ist — danach ist er nicht mehr abrufbar und muss neu erzeugt werden.

## Schritt 2 — Das Fenster zum Eintragen öffnen

**Windows:**
```powershell
rundll32.exe sysdm.cpl,EditEnvironmentVariables
```

Dann durchsagen, ohne dass der Mensch suchen muss:

> Im **oberen** Feld („Benutzervariablen") auf **Neu** klicken.
> Name der Variablen: `ANTHROPIC_API_KEY`
> Wert der Variablen: den Schlüssel einfügen.
> Dann **OK**, und im Fenster darunter noch einmal **OK**.

**macOS:** Dort gehört der Schlüssel in die Keychain, nicht in eine Umgebungsvariable. Diesen
Befehl vorlegen, damit der Mensch ihn selbst im Terminal ausführt — er fragt den Wert
verdeckt ab, sodass nichts im Verlauf stehen bleibt:

```bash
security add-generic-password -a "<name>" -s "anthropic-transformation-scanner" -w
```

Der Name muss mit `keychain.account` in `config/lauf.yaml` übereinstimmen.

## Schritt 3 — Neu starten, sonst wirkt nichts

**Alle offenen Terminal- und Claude-Fenster schließen und neu öffnen.** Ein laufendes Fenster
kennt eine gerade angelegte Umgebungsvariable nicht — das ist die häufigste Ursache dafür,
dass es „nicht funktioniert", obwohl alles richtig eingetragen wurde.

Bei der Desktop-App: die App vollständig beenden und neu starten, nicht nur das Fenster.

## Schritt 4 — Prüfen, ohne den Wert zu zeigen

**Windows:**
```powershell
if ($env:ANTHROPIC_API_KEY) { "Schluessel vorhanden, Laenge: $($env:ANTHROPIC_API_KEY.Length)" } else { "KEIN Schluessel gesetzt" }
```

**macOS und Linux:**
```bash
if [ -n "$ANTHROPIC_API_KEY" ]; then echo "Schluessel vorhanden, Laenge: ${#ANTHROPIC_API_KEY}"; else echo "KEIN Schluessel gesetzt"; fi
```

Erwartet wird eine Länge um die 100. Der Wert selbst erscheint nie — genau deshalb ist der
Befehl so gebaut.

Dann die eigentliche Probe, die nichts kostet:

```bash
uv run scanner collect --dry-run
```

Der Trockenlauf prüft Konfiguration und Ablauf, ohne eine Quelle oder das Modell aufzurufen.

> **Was er NICHT prüft: den Schlüssel selbst.** Er fasst ihn nicht an. Ein abgeschnittener
> oder widerrufener Schlüssel besteht diese Probe trotzdem. Der erste echte Beweis ist der
> erste Lauf — sag das dem Menschen, statt „alles bereit" zu melden.

## Wenn es nicht klappt

| Meldung | Ursache |
|---|---|
| `KEIN Schluessel gesetzt` | Fenster nicht neu gestartet (häufigster Fall), oder in Schritt 2 ins **untere** Feld eingetragen statt ins obere |
| `Kein API-Schluessel in der Keychain gefunden` | macOS: Der Name stimmt nicht mit `keychain.account` in `config/lauf.yaml` überein |
| `Das macOS-Kommando 'security' wurde nicht gefunden` | Windows ohne gesetzte Umgebungsvariable — zurück zu Schritt 2 |
| `authentication_error` oder `401` beim Lauf | Der Schlüssel ist widerrufen oder falsch eingefügt (Leerzeichen am Anfang oder Ende). Neu erzeugen |
| `credit balance is too low` | Kein Guthaben auf dem Konto. Unter Billing aufladen |

## Was noch dazugehört, und warum

**Ein Ausgabelimit setzen**, in der Console unter **Billing → Usage limits**. Das Programm hat
zwar eine eigene Bremse (`max_kosten_usd` in `config/lauf.yaml`, bricht einen Lauf ab bevor
der nächste Aufruf rausgeht), aber die sitzt im Programm. Ein Limit beim Anbieter gilt auch
dann, wenn das Programm sich irrt.

**Der Zugang für dieses Programm ist etwas anderes als ein Claude-Abo.** Ein Pro- oder
Max-Abo gilt für die Claude-App und für Claude Code, nicht für ein eigenes Programm.
Umgekehrt gilt dieser Schlüssel nicht für die App. Wer beides nutzt, zahlt beides.

**Ein Hinweis für den Fall, dass hier im Terminal gearbeitet wird und nicht in der
Desktop-App:** Ist `ANTHROPIC_API_KEY` gesetzt, rechnet Claude Code im Terminal über diesen
Schlüssel ab statt über das Abo — auch wenn ein Abo vorhanden ist. Dann bezahlt das
Scanner-Guthaben die Claude-Code-Nutzung mit. Die Desktop-App liest die Variable nicht und
hat das Problem nicht.
