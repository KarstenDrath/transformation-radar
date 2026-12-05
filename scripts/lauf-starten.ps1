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

if ($Resume -gt 0) {
    Write-Host " Setze Lauf $Resume fort."
    uv run scanner run --resume $Resume
} else {
    uv run scanner run
}
# 0 = sauber durch, 2 = Teilergebnis (eine Quelle war nicht erreichbar) -- beides
# ergibt eine brauchbare Mappe. Alles andere ist ein echter Fehlschlag.
$erfolg = ($LASTEXITCODE -eq 0 -or $LASTEXITCODE -eq 2)
$teilergebnis = ($LASTEXITCODE -eq 2)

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
