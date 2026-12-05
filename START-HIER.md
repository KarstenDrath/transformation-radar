# Hier anfangen

**In einem Satz: Öffne diesen Ordner in Claude Desktop und sag „Richte alles ein." Den Rest
macht Claude.**

---

## So geht es los

0. **Zuerst den Ordner vom Stick auf die Festplatte kopieren**, nach
   `C:\Users\<Ihr-Name>\transformation-scanner`. **Den Namen dabei nicht ändern** — er steht
   in jeder Anleitung und im wöchentlichen Lauf. Vom Stick aus arbeiten geht schief, sobald
   Sie ihn abziehen.
1. **Claude Desktop öffnen** → Reiter **Code** → **Local** → **Select folder** → diesen Ordner
2. **Diesen Satz eingeben:**

   > Richte alles ein.

3. Claude prüft, was auf dem Rechner fehlt, installiert es, holt die Programmbausteine und
   erzeugt einen ersten Bericht. Es sagt bei jedem Schritt, was es tut und was zu sehen ist.

**Nach etwa zehn Minuten liegt eine Excel-Datei im Berichtsordner — das ist Ihr Ergebnis.**
Welcher Ordner das ist, steht in `config/lauf.yaml` unter `berichte_ordner`; ist dort nichts
eingetragen, ist es `berichte\` im Projektordner.

---

## Weitere Sätze, die funktionieren

| Was Sie sagen | Was passiert |
|---|---|
| „Richte den API-Zugang ein." | Claude öffnet die nötigen Fenster. Den Schlüssel tragen Sie selbst ein — Claude sieht ihn nie |
| „Zeig mir den letzten Bericht." | Die aktuelle Excel-Datei |
| „Starte den Lauf." | Claude öffnet ein zweites Fenster, darin läuft der Durchlauf. Dauert 20 Minuten bis 2 Stunden, kostet 1 bis 3 USD. **Am Ende öffnet sich der Bericht von selbst** |
| „Prüf mal, ob wir <Medium> als Quelle nehmen können." | Claude prüft die Rechtslage und legt Ihnen die Entscheidung vor |
| „Was kostet ein Lauf?" | Die Rechnung aus der Bedienanleitung |

---

## Warum der Lauf in einem eigenen Fenster läuft

Ein Durchlauf dauert zwanzig Minuten bis zwei Stunden. Befehle, die Claude direkt ausführt,
werden nach zehn Minuten abgeschnitten — der Lauf bräche also mittendrin ab, und das
Fortsetzen würde erneut kosten.

Deshalb öffnet Claude ein zweites Fenster. Darin läuft der Durchlauf sichtbar ab, unabhängig
davon, was Sie mit Claude weiter machen. **Am Ende öffnet sich die Excel-Datei automatisch.**

Das Fenster darf im Hintergrund stehen bleiben. Abbrechen geht jederzeit mit Strg+C — es geht
nichts verloren und nichts wird doppelt bezahlt.

**Noch bequemer: die wöchentliche Automatik.** Dann startet der Lauf von selbst, auch wenn
Claude gar nicht offen ist. Eingerichtet in `docs\kunde\EINRICHTUNG-WINDOWS.md`, Schritt 7.

---

## Wenn Sie lieber selbst tippen

Alles geht auch ohne Claude, direkt in PowerShell:

```powershell
cd $HOME\transformation-scanner
uv sync
uv run scanner report
```

---

## Die drei Dokumente

- **`docs\kunde\UEBERGABE.md`** — was das System tut, was es kostet, wie Sie es bedienen, und
  was Sie datenschutzrechtlich noch klären müssen. **Das wichtigste Dokument.**
- **`docs\kunde\EINRICHTUNG-WINDOWS.md`** — die Einrichtung Schritt für Schritt, falls Sie sie
  von Hand machen wollen
- **`PRIVACY.md`** — Datenschutzdokumentation, Löschfristen, Rechtsgrundlagen

---

## Ein Hinweis, der Ärger erspart

Dieser Ordner darf **nicht** in OneDrive liegen. Steht im Datei-Explorer ein Wolken- oder
Häkchen-Symbol daneben, verschieben Sie ihn nach `C:\scanner`. OneDrive gleicht die Datenbank
im Hintergrund ab und kann sie beschädigen, während ein Lauf schreibt.
