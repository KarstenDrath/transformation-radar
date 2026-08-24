# ADR-0009 — Betrieb: launchd auf der internen Platte, später Server in Deutschland

- Status: Akzeptiert
- Datum: 2026-08-05
- Bezug: Betriebsvorgabe aus dem Auftrag ("zunächst lokal per Zeitplaner, später kleiner Server")

## Kontext

**Im Klartext: Der wöchentliche Lauf wird vom macOS-eigenen Zeitplaner gestartet, und das Projekt
liegt auf der internen Festplatte — nicht auf dem externen Laufwerk. Sonst fällt der Lauf still aus,
wenn das Laufwerk nicht angeschlossen ist.**

Zwei Fallen, die beide erst nach Wochen auffallen und beide dieselbe Form haben: Es passiert nichts,
und niemand merkt es.

Erstens der Ablageort. Der Entwicklungsrechner nutzt fuer die meisten Projekte ein externes Laufwerk.
Ein Zeitplaner-Lauf auf einem externen Laufwerk schlägt fehl, wenn das Laufwerk nicht eingehängt ist
— ohne Fehlermeldung im Blickfeld. Bei einem wöchentlichen Lauf fällt das frühestens nach zwei
Wochen auf, wenn der Kunde nachfragt.

Zweitens die Wahl des Zeitplaners. `cron` führt einen verpassten Termin nicht nach: War der Mac
Freitag um acht zugeklappt, fällt die Woche aus. `launchd` (der macOS-eigene Dienst zum Starten von
Programmen) holt mit `StartCalendarInterval` einen verpassten Lauf nach, sobald der Rechner wieder
wach ist. Bei einem wöchentlichen Takt ist das der Unterschied zwischen "einmal ausgefallen" und
"eine Woche zu spät gemerkt".

## Entscheidung

1. **Projektort ist die interne Festplatte**, nicht das externe Laufwerk.
   Die Datenbank liegt zwingend hier mit, nicht auf einem externen Laufwerk.

2. **Zeitplaner ist `launchd`**, mit
   `StartCalendarInterval` für den wöchentlichen Termin. Bewusst nicht `cron`. Das Muster ist im

3. **Der API-Schlüssel liegt in der macOS-Keychain**, gelesen über
   `security find-generic-password`. Niemals in einer Datei im Projekt, niemals in `.env`. Dienstname
   `anthropic-transformation-scanner`.

4. **Ein Lauf schreibt immer eine Zeile in `runs`** — auch wenn er scheitert. Ohne diesen Eintrag
   lässt sich ein ausgefallener Lauf nicht von einem Lauf ohne Funde unterscheiden. Das ist die
   Rückmeldung, die verhindert, dass ein stiller Ausfall unbemerkt bleibt.

5. **Umzug auf einen kleinen Server in Deutschland ist vorbereitet, aber nicht vorgebaut.** Was dann
   anfällt: Datenbankdatei kopieren, `launchd` gegen `systemd`-Timer tauschen, und einen Weg
   festlegen, wie die erzeugte Excel-Datei vom Server zum Empfänger kommt. Alles andere — Python,
   SQLite, Prompts, Konfiguration — wandert unverändert mit. Kein Vorratscode dafür heute.

## Konsequenzen

**Positiv:**

- Verpasste Termine werden nachgeholt statt übersprungen.
- Kein Ausfall durch ein nicht eingehängtes Laufwerk.
- Der Schlüssel liegt am einzigen richtigen Ort und taucht in keinem Backup und keinem Repo auf.
- Ein ausgefallener Lauf ist an einer leeren Stelle in `runs` erkennbar.
- Umzug auf einen Server bleibt ein kleiner, klar umrissener Schritt.

**Negativ / Tradeoff:**

- Bindet an den Mac. Ist er länger aus, läuft nichts — bei wöchentlichem Takt vertretbar, bei
  täglichem nicht.
- Die Ausgabe ist eine Datei auf genau diesem Rechner (ADR-0008, ADR-0014). Jemand muss sie
  weiterreichen; beim Serverumzug muss sie zusätzlich vom Server geholt werden.
- Weicht vom sonst ueblichen Projektort ab. Der Grund steht hier, damit niemand es spaeter
  "korrigiert".

verlinken; Keychain-Eintrag anlegen (interaktiv, ohne Klartext im Terminal-Verlauf); `runs`-Eintrag
auch im Fehlerfall sicherstellen; Vorgehen für einen ausgefallenen Lauf in die README.

## Alternativen erwogen

- **`cron`** — verworfen. Holt verpasste Termine nicht nach.
- **Projekt auf einem externen Laufwerk** — verworfen. Stiller Ausfall, wenn es nicht eingehaengt ist.
- **Sofort auf einen Server** — verworfen. Aufwand und laufende Kosten stehen in der ersten
  Fassung in keinem Verhältnis zum Nutzen. Der Umzug ist später klein.
- **GitHub Actions als Zeitplaner** — verworfen. Der Schlüssel müsste zu GitHub, die Datenbank
  wäre zustandslos, und personenbezogene Daten (ADR-0007) landeten bei einem US-Anbieter ohne
  geklärte Grundlage.

## Bezug

- Verwandte ADRs: ADR-0003 (Datenbankdatei), ADR-0007 (personenbezogene Daten), ADR-0008 (Zustellung)
  Hard-Codings — Pfade über `$HOME`)
