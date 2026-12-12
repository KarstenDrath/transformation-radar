# ADR-0041 — Sicherung von Datenbank und Kundenliste nach jedem Lauf

- Status: Akzeptiert
- Datum: 2026-12-12
- Bezug: `scanner/sicherung.py`, `scanner/__main__.py` (Ende von `run`), `config/lauf.yaml`
  (`sicherung_ordner`, `sicherung_anzahl`), ADR-0028, ADR-0040, `PRIVACY.md`

## Kontext

**Im Klartext: Die Datenbank lag nur auf einem Rechner. Fällt er aus, sind alle Entscheidungen,
Gründe und Kennzahlen weg — die Excel-Mappen im geteilten Ordner zeigen nur einen Teil davon.**

Die Mappen liegen seit dem 05.12.2026 im SharePoint-Ordner. `data/scanner.db` und
`config/beziehungen.yaml` liegen in `C:\Transformation Radar`, außerhalb des mit OneDrive
synchronisierten Bereichs; geprüft am 12.12.2026. In der Datenbank steht, was keine Mappe
enthält: jede Entscheidung mit Datum (die Eichgrundlage aus ADR-0012), die Gründe (ADR-0036), der
Verlauf, die gesammelten Kennzahlen und die Widerspruchs-Sperrliste. Die Kundenliste ist mit
Absicht nicht in Git (ADR-0040).

## Entscheidung

1. **Am Ende jedes vollständigen oder teilweisen Laufs** entsteht eine Kopie der Datenbank und,
   wenn vorhanden, der Kundenliste. Name mit Datum und Laufnummer, etwa
   `scanner-2026-12-12-lauf160.db`.
2. **Ziel ist ein Unterordner „Backup“ im SharePoint-Ordner der Mappen.** So kann auch jemand
   anderes als der Betreiber den Stand wiederherstellen. Der Pfad steht vollständig in
   `config/lauf.yaml`, nicht als Bezug auf `berichte_ordner` (Projektregel 8).
3. **Die Kopie entsteht über die Sicherungsfunktion von SQLite**, nicht durch Kopieren der Datei,
   und wird unter vorläufigem Namen geschrieben und erst fertig umbenannt. OneDrive lädt so nie
   eine halbe Datei hoch, die wie eine fertige Sicherung aussieht.
4. **Es bleiben die vier neuesten Kopien liegen** (`sicherung_anzahl`), ältere werden gelöscht.
5. **Eine misslungene Sicherung bricht den Lauf nicht ab**, steht aber mit „ACHTUNG“ im Protokoll.
   Der Bericht ist zu dem Zeitpunkt schon geschrieben und bezahlt.

## Konsequenzen

**Positiv:**

- Ein Rechnerausfall kostet höchstens die Arbeit seit dem letzten Lauf.
- Wiederherstellen heißt: die neueste Kopie als `data/scanner.db` und die Liste als
  `config/beziehungen.yaml` zurücklegen.

**Negativ / Tradeoff:**

- **Personendaten liegen jetzt an zweiter Stelle.** Jede Kopie enthält Ansprechpartner und
  Artikeltexte. Was die Löschfristen in der Datenbank leeren, steht in einer Kopie noch höchstens
  vier Läufe lang, also rund vier Wochen. Das ist im Löschkonzept in `PRIVACY.md` noch nicht
  beschrieben; die Datei wird hier bewusst nicht geändert (Rechtsgrundlage, siehe CLAUDE.md). Der
  Nachtrag dort ist eine offene Aufgabe für den Verantwortlichen.
- **Der Kreis der Lesenden wächst** auf alle, die den SharePoint-Ordner sehen. Die Mappen dort
  enthalten dieselben Namen schon heute; die Kundenliste kommt neu hinzu.
- Eine wiederhergestellte ältere Kopie kennt Widersprüche nicht, die danach eingegangen sind.
  Nach einer Wiederherstellung die Sperrliste gegen die Eingänge seit dem Datum der Kopie prüfen.
- Rund 70 MB je Kopie, also knapp 300 MB im Ordner.
