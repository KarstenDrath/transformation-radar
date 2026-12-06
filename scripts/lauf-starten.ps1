# Startet den Wochenlauf in einem eigenen Fenster und oeffnet am Ende den Bericht.
#
# Warum es diese Datei gibt: Ein Lauf dauert zwanzig Minuten bis zwei Stunden.
# Befehle, die aus Claude Code heraus laufen, werden nach spaetestens zehn
# Minuten abgeschnitten -- der Lauf braeche also mittendrin ab, und die
# Wiederaufnahme bezahlt Sammeln und Vorauswahl ein zweites Mal.
#
# Diese Datei wird deshalb in einem EIGENEN Fenster gestartet. Sie laeuft dann
# unabhaengig weiter, gleichgueltig was das aufrufende Programm tut.
#
# Aufruf (aus Claude Code oder von Hand):
#   Start-Process powershell -ArgumentList '-NoExit','-File','scripts\lauf-starten.ps1'
#
# Einen abgebrochenen Lauf fortsetzen, ohne Sammeln und Vorauswahl erneut zu
# bezahlen:  scripts\lauf-starten.ps1 -Resume <Laufnummer>

param([int]$Resume = 0)

$ErrorActionPreference = 'Continue'
$projekt = Split-Path -Parent $PSScriptRoot
Set-Location $projekt

Write-Host ''
Write-Host '=====================================================' -ForegroundColor Cyan
Write-Host ' Transformations-Radar - Wochenlauf' -ForegroundColor Cyan
Write-Host '=====================================================' -ForegroundColor Cyan
Write-Host ''
Write-Host " Ordner:  $projekt"
Write-Host " Start:   $(Get-Date -Format 'HH:mm:ss')"
Write-Host ''
Write-Host ' Der Lauf dauert je nach Menge 20 Minuten bis 2 Stunden.'
Write-Host ' Dieses Fenster kann im Hintergrund stehen bleiben.'
Write-Host ' Abbrechen jederzeit mit Strg+C - es geht nichts verloren.'
Write-Host ''
Write-Host '-----------------------------------------------------'
Write-Host ''

# Vor dem Start pruefen, ob der Zugang ueberhaupt hinterlegt ist. Sonst laeuft
# das Sammeln durch und die Bewertung scheitert erst nach Minuten.
if (-not $env:ANTHROPIC_API_KEY) {
    Write-Host ' ABBRUCH: Es ist kein Zugang hinterlegt.' -ForegroundColor Red
    Write-Host ''
    Write-Host ' Die Umgebungsvariable ANTHROPIC_API_KEY fehlt in diesem Fenster.'
    Write-Host ' Entweder ist sie nie gesetzt worden, oder das Fenster wurde vor dem'
    Write-Host ' Eintragen geoeffnet. In dem Fall: Fenster schliessen, neu oeffnen,'
    Write-Host ' erneut starten.'
    Write-Host ''
    Read-Host ' Eingabetaste zum Schliessen'
    exit 1
}

# Wachhalten. Am 05.12.2026 brach ein Lauf nach 80 Minuten ohne Fehlermeldung
# ab: Der Rechner ging um 09:08 in den Standby (Windows-Ereignis 506), weil
# fuenf Minuten lang niemand Maus oder Tastatur beruehrt hatte. Ein Lauf
# braucht keine Eingabe und dauert Stunden -- ohne diese Anforderung schlaeft
# der Rechner also fast immer ein. Die Anforderung gilt nur, solange dieses
# Fenster offen ist, und aendert keine Energieeinstellung. Gegen das Zuklappen
# des Deckels oder den Ausschaltknopf hilft sie nicht.
$wachhalten = $false
try {
    Add-Type -Namespace Radar -Name Strom -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("kernel32.dll")]
public static extern uint SetThreadExecutionState(uint esFlags);
'@
    # ES_CONTINUOUS (0x80000000) | ES_SYSTEM_REQUIRED (0x00000001)
    $wachhalten = ([Radar.Strom]::SetThreadExecutionState([uint32]2147483649) -ne 0)
} catch {
    $wachhalten = $false
}
if ($wachhalten) {
    Write-Host ' Der Rechner bleibt waehrend des Laufs wach. Deckel bitte offen lassen.'
} else {
    Write-Host ' WARNUNG: Der Rechner kann waehrend des Laufs einschlafen.' -ForegroundColor Yellow
    Write-Host ' Bitte Maus gelegentlich bewegen oder Energiesparen kurz abschalten.' -ForegroundColor Yellow
}

# Protokoll. Ohne Mitschrift liess sich der Abbruch vom 05.12.2026 nur ueber das
# Windows-Ereignisprotokoll aufklaeren. Die Datei liegt unter logs/, das nicht
# in die Versionsverwaltung geht (Firmennamen und Adressen stehen darin).
# UTF-8 durchgaengig: Ohne PYTHONIOENCODING scheitert Python an Zeichen wie
# Pfeilen, sobald die Ausgabe in eine Datei umgeleitet statt ins Fenster
# geschrieben wird; ohne PYTHONUNBUFFERED erschiene die Ausgabe erst am Ende.
$logOrdner = Join-Path $projekt 'logs'
New-Item -ItemType Directory -Force -Path $logOrdner | Out-Null
$protokoll = Join-Path $logOrdner ("lauf-" + (Get-Date -Format 'yyyy-MM-dd-HHmm') + ".txt")
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUNBUFFERED = '1'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Write-Host " Protokoll: $protokoll"
Write-Host ''

# Das Programm schreibt das Protokoll selbst (scanner/ausgabe.py). Eine
# Umleitung ueber Tee-Object machte am 05.12.2026 alle Umlaute unlesbar:
# PowerShell 5.1 liest die Ausgabe in der falschen Kodierung und schreibt
# die Datei in UTF-16. Ohne Umleitung zeigt das Fenster die Ausgabe live.
$env:SCANNER_PROTOKOLL = $protokoll
if ($Resume -gt 0) {
    Write-Host " Setze Lauf $Resume fort."
    uv run scanner run --resume $Resume
} else {
    uv run scanner run
}
# Gleich danach sichern: Jeder weitere Befehl ueberschreibt $LASTEXITCODE.
$code = $LASTEXITCODE
$utf8 = New-Object System.Text.UTF8Encoding $false
[System.IO.File]::AppendAllText($protokoll, "Exitcode: $code  Ende: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')`r`n", $utf8)

# Wachhalten wieder freigeben (ES_CONTINUOUS allein).
if ($wachhalten) { [Radar.Strom]::SetThreadExecutionState([uint32]2147483648) | Out-Null }

# 0 = sauber durch, 2 = Teilergebnis (eine Quelle war nicht erreichbar) -- beides
# ergibt eine brauchbare Mappe. Alles andere ist ein echter Fehlschlag.
$erfolg = ($code -eq 0 -or $code -eq 2)
$teilergebnis = ($code -eq 2)

Write-Host ''
Write-Host '-----------------------------------------------------'
Write-Host " Ende:    $(Get-Date -Format 'HH:mm:ss')"
Write-Host ''

# Den Bericht oeffnen -- aber nur einen, der WAEHREND dieses Laufs entstanden
# ist. Sonst oeffnet ein gescheiterter Lauf die Mappe von letzter Woche, und
# niemand merkt, dass nichts Neues dazugekommen ist.
# Der Ordner steht in config/lauf.yaml (berichte_ordner); das Programm selbst
# loest ihn auf, damit Skript und Lauf nie verschiedene Ordner meinen.
$ordner = uv run python -c "from scanner.report import berichte_ordner; print(berichte_ordner())" 2>$null |
          Select-Object -Last 1
if (-not $ordner) { $ordner = Join-Path $projekt 'berichte' }
$bericht = Get-ChildItem -Path $ordner -Filter '*.xlsx' -ErrorAction SilentlyContinue |
           Where-Object { -not $_.Name.StartsWith('~$') } |
           Sort-Object LastWriteTime | Select-Object -Last 1

if ($erfolg -and $bericht -and $bericht.LastWriteTime -gt (Get-Date).AddHours(-3)) {
    Write-Host " Bericht: $($bericht.FullName)" -ForegroundColor Green
    if ($teilergebnis) {
        Write-Host ' Hinweis: Teilergebnis. Eine Quelle war nicht erreichbar -- im Blatt' -ForegroundColor Yellow
        Write-Host ' Technik steht, welche. Der naechste Lauf holt sie nach.' -ForegroundColor Yellow
    }
    Write-Host ' Wird jetzt geoeffnet.'
    Start-Process $bericht.FullName
} elseif ($erfolg) {
    Write-Host ' Der Lauf ist durchgelaufen, aber es ist keine frische Arbeitsmappe' -ForegroundColor Yellow
    Write-Host " entstanden. Bitte im Ordner $ordner nachsehen." -ForegroundColor Yellow
} else {
    Write-Host ' Der Lauf wurde nicht sauber beendet.' -ForegroundColor Yellow
    Write-Host ''
    Write-Host ' Die Meldungen oben sagen, woran es lag. Wichtig: Es ist nichts'
    Write-Host ' verloren und nichts doppelt bezahlt.'
    Write-Host ''
    Write-Host ' Wurde der Lauf erst in der Bewertung unterbrochen, ist der'
    Write-Host ' guenstigste Weg NICHT die Wiederaufnahme, sondern:'
    Write-Host '     uv run scanner report' -ForegroundColor Cyan
    Write-Host ' Das holt nur den fehlenden letzten Schritt.'
}

Write-Host ''
Read-Host ' Eingabetaste zum Schliessen'
