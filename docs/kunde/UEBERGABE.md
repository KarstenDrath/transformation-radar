# Übergabe des Transformations-Radars

Stand: 15.08.2026; Kosten, Quellenzahl und Eintragungen in der Excel nachgeführt am 21.11.2026 · Für Leadership Choices GmbH

**Im Klartext: Dieses Dokument beschreibt, was Sie bekommen, was es kostet, was
Sie tun müssen und was noch offen ist. Der letzte Abschnitt ist der wichtigste —
dort steht, was vor dem Produktivbetrieb geklärt sein muss.**

---

## 1. Was das System tut

Einmal pro Woche durchsucht es rund 55 frei zugängliche deutsche Wirtschafts- und
Fachmedien, Kammer- und Verbandsseiten (Stand 21.11.2026) nach Meldungen über Unternehmen, bei denen gerade etwas passiert, das
Bedarf an Führungs- und Organisationsentwicklung auslösen kann: ein Wechsel an
der Spitze, eine Fusion, ein Umbau, eine Kulturinitiative.

Jede Meldung durchläuft fünf Stufen. Zuerst wird sie kostenlos eingesammelt.
Dann sortiert ein günstiges KI-Modell offensichtliches Rauschen aus. Danach wird
bestimmt, über welche Firma die Meldung überhaupt handelt. Erst dann greifen die
harten Ausschlusskriterien aus Ihrem Abschnitt 8.1. Was übrig bleibt, wird gegen
Ihr inhaltliches Kernkriterium bewertet — das ist der teure und der wertvolle
Schritt. Am Ende entsteht eine Excel-Datei mit Rangfolge, Begründung, Belegzitat
und Gesprächsaufhänger.

**Das System versendet nichts.** Es legt eine Datei ab, die ein Mensch prüft.

---

## 2. Was ein Betrieb kostet

Die Kosten hängen fast vollständig davon ab, **wie viele neue Meldungen
inhaltlich bewertet werden**. Alles andere ist Kleingeld. Deshalb hier keine
einzelne Wochenzahl, sondern die Rechnung dahinter — sie stimmt auch dann noch,
wenn eine Woche einmal ruhig oder besonders voll ist.

| Posten | Preis | Grundlage |
|---|---|---|
| Artikel einsammeln | 0,00 USD | Direktabruf bei den Quellen, keine bezahlte Suche |
| Grundlast je Lauf | rund 0,30 USD | Vorauswahl, Firmenerkennung, Bericht |
| **je inhaltlich bewerteter Meldung** | **0,066 USD** | 395 Bewertungen für 26,15 USD, gemessen bis 16.08.2026 |
| je abgerufenem Ansprechpartner | rund 0,003 USD | 20 Firmen für 0,068 USD |

**Was das praktisch bedeutet.** Von allen bisher eingesammelten Meldungen gingen
**13,9 Prozent** in die teure Bewertung — der Rest wurde vorher aussortiert,
kostenlos oder für Bruchteile eines Cents. Ein Lauf kostet also ungefähr:

> 0,30 USD + (neue Meldungen × 0,139 × 0,066 USD)

Bei 100 neuen Meldungen in der Woche sind das **rund 1,20 USD**, bei 300 rund
**3 USD**. Zwei gemessene Läufe zum Vergleich: einer ohne neue Meldungen kostete
**0,36 USD**, einer mit 107 Bewertungen **6,16 USD**.

**Eine echte Messung vom 24.08.2026, nach acht Tagen Pause:** 466 neue Meldungen
eingesammelt, davon gingen 65 in die inhaltliche Bewertung. **Kosten: 4,79 USD.** Die Formel
oben hätte 4,58 USD vorhergesagt — sie ist also belastbar. Darin enthalten sind rund 1,90 USD,
die durch zwei überflüssige Wiederaufnahmen entstanden (siehe unten); ein glatter Lauf hätte
etwa 2,90 USD gekostet.

**Zum Vergleich, was ein normaler Wochenlauf kostet:** Bei wöchentlichem Betrieb kommen etwa
halb so viele Meldungen zusammen, also rund **1,50 bis 2,50 USD je Lauf** oder **6 bis 10 USD
im Monat**.

> **Stand 21.11.2026 — ein Lauf kostet heute deutlich mehr als oben gerechnet.** Die Zahlen
> oben stammen vom August. Seitdem sind drei Dinge dazugekommen, die je Kandidat Geld kosten:
> die Suche nach einem Ansprechpartner für **jede** Zeile (seit 13.09.2026), die Kennzahlen zu
> jedem Unternehmen aus Website und Wikidata, und mehr Quellen. Zwei gemessene Läufe:
>
> | Lauf | Neue Meldungen | Inhaltlich bewertet | Kosten |
> |---|---|---|---|
> | 06.10.2026 | 383 | 75 | 8,97 USD |
> | 16.11.2026 (nach sechs Wochen Pause) | 884 | 148 | 14,73 USD |
>
> Als Faustregel gilt heute **rund 10 bis 12 Cent je inhaltlich bewerteter Meldung**, alles
> eingerechnet, statt 6,6 Cent. Seit dem 21.11.2026 liest das Radar zusätzlich vier
> Industrie-Fachmedien und „Wirtschaft im Südwesten“; das bringt bis zu 300 weitere Meldungen
> je Lauf in die Vorauswahl. **Für den Lauf am 05.12.2026 sind deshalb rund 16 bis 17 USD
> zu erwarten.** Bei wöchentlichem Betrieb fallen die einzelnen Läufe kleiner aus, weil
> weniger Meldungen auflaufen.

**Der Bericht selbst kostet auch etwas** — er schreibt für jeden neuen Kandidaten einen
Gesprächsaufhänger, und der entsteht durch einen Modellaufruf. Gemessen: 19 Aufhänger für
0,19 USD, also rund einen Cent je Kandidat.

> **Wichtig zur Wiederaufnahme:** `uv run scanner run --resume <Nr>` setzt **nicht** dort fort,
> wo abgebrochen wurde. Es startet alle Stufen neu und überspringt nur, was bereits bezahlt
> ist. Sammeln und Vorauswahl laufen also erneut und kosten erneut — gemessen rund 1 USD je
> Wiederaufnahme. **Wurde der Lauf erst in der Bewertungsstufe unterbrochen, ist der günstigste
> Weg `uv run scanner report`**: Das holt nur den fehlenden letzten Schritt.

**Wie viele Meldungen wirklich pro Woche dazukommen, ist noch offen.** An den
beiden Tagen nach Umstellung auf das reguläre Zeitfenster waren es 20 und 10 —
das ist wenig, kann aber daran liegen, dass die Quellen zu diesem Zeitpunkt
frisch abgesucht waren. **Für eine belastbare Wochenzahl braucht es vier Wochen
Regelbetrieb.** Bis dahin ist die Formel oben verlässlicher als jede
Wochenangabe.

Die Abrechnung läuft über einen eigenen Anthropic-Zugang, den Sie selbst
anlegen. Die Kosten entstehen direkt bei Ihnen und sind dort einsehbar.

**Die harte Bremse:** In `config/lauf.yaml` steht `max_kosten_usd: 20.0` (seit
21.11.2026, vorher 16). Wird dieser Betrag in einem Lauf erreicht, bricht das
Programm ab, **bevor** es den nächsten Aufruf sendet — nicht danach. Ein Lauf kann
diesen Betrag also nicht überschreiten. Wer vorsichtiger sein will, senkt die
Zahl — liegt sie unter dem, was ein normaler Lauf braucht, bleibt der Bericht
allerdings unvollständig.

**Eine Stellschraube, die den größten Posten halbieren kann:** In
`config/modelle.yaml` steht bei der Bewertungsstufe `effort: high` — die
Denk-Tiefe des Modells. Eine Messung vom 15.08.2026 an acht Fällen zeigte: Das
Modell kommt bei zweimaliger Befragung mit *derselben* Einstellung nur auf
62 Prozent identische Urteile; der Vergleich mit `medium` lag bei 50 Prozent.
Der Unterschied liegt also innerhalb der ohnehin vorhandenen Schwankung. Wer
`medium` einträgt, spart etwa die Hälfte der Bewertungskosten. Die Stichprobe
ist mit acht Fällen klein — wir haben die Einstellung deshalb unverändert
gelassen und legen Ihnen die Entscheidung vor.

---

## 3. Wie Sie es bedienen

Alles läuft über eine Kommandozeile. Vier Befehle genügen im Alltag:

```bash
uv run scanner run                            # der wöchentliche Durchlauf
uv run scanner ansprechpartner "<Firma>"      # Name für eine einzelne Firma nachholen
uv run scanner ansprechpartner --top 10       # Namen für die obersten Kandidaten
uv run scanner report                         # Excel neu erzeugen
```

> **Ihre Entscheidungen tragen Sie direkt in die Excel ein** — in die Spalten „Ihre
> Entscheidung“, „Grund“, „Stand im Vertrieb“, „Lead“, „Nächster Schritt“ und „Ihre Notiz“.
> Seit dem 25.08.2026 (ADR-0028) liest jeder Lauf vor dem Schreiben die zuletzt erzeugte Mappe
> und übernimmt diese Spalten aus jedem Blatt, in dem der Fall steht, in die Datenbank; der nächste Bericht zeigt sie wieder an. Drei Bedingungen: Die Datei ist
> **gespeichert und geschlossen**, sie liegt im Berichtsordner (siehe unten, „Berichte auf SharePoint“), und die Spalte
> **„Fund-Nr.“** bleibt unangetastet — über sie wird jede Zeile zugeordnet, nicht über den
> Rang, der sich bei jedem Lauf ändert. Die Spalte „Verlauf“ ist nur eine Anzeige und wird
> nicht übernommen.
>
> Die Befehle `uv run scanner entscheiden` und `uv run scanner vertrieb` gibt es noch, sie
> werden aber nicht mehr gebraucht. Bitte nicht benutzen: Sie erwarten eine interne
> Bewertungsnummer, die in der Mappe nicht steht — die „Fund-Nr.“ ist eine andere Zahl.

> **Der Wochenlauf läuft in einem eigenen Fenster.** Sagen Sie zu Claude „Starte den Lauf",
> dann öffnet es ein zweites Fenster, in dem der Durchlauf sichtbar abläuft — unabhängig
> davon, was Sie mit Claude weiter machen. **Am Ende öffnet sich der Bericht von selbst.**
>
> Der Grund: Befehle, die Claude direkt ausführt, werden nach zehn Minuten abgeschnitten.
> Ein Lauf braucht länger. Bräche er ab, kostet das Fortsetzen erneut, weil Sammeln und
> Vorauswahl von vorn beginnen.
>
> Von Hand geht es genauso — `scripts\lauf-starten.ps1` doppelklicken oder in PowerShell
> `uv run scanner run` tippen.

Der wöchentliche Durchlauf dauert je nach Menge zwischen zwanzig Minuten und
zwei Stunden. Er kann jederzeit abgebrochen und später fortgesetzt werden:
Bereits bewertete Meldungen werden nicht erneut bezahlt.

### Der übliche Ablauf

1. `uv run scanner run` — der Durchlauf erzeugt die Excel im Berichtsordner auf SharePoint.
   Die Ansprechpartner stehen schon drin: Seit dem 13.09.2026 wird für **jede
   Zeile** der Liste gesucht, nicht mehr nur für die obersten zehn.
2. Die Datei öffnen und durchsehen.
3. Bei den Fällen, die Sie weiterverfolgen wollen, in der Spalte **„Ihre
   Entscheidung"** **„in Arbeit"** auswählen. Das Menü hat vier Einträge: offen,
   in Arbeit, abgelehnt, zurückgestellt. Beim nächsten Lauf stehen sie im
   Blatt **„In Arbeit“** und bleiben dort, auch wenn zur selben Firma eine neuere
   Meldung dazukommt. Im Blatt „Kandidaten“ stehen dann nur noch neue Fälle.
   Bei **„abgelehnt"** und **„zurückgestellt"** in der Spalte **„Grund"** einen
   Grund aus dem Menü wählen, und zwar gleich mit: Eine abgelehnte Zeile steht
   in der nächsten Liste nicht mehr, sondern im Blatt „Aussortiert“, zusammen mit
   ihrem Grund. Die Spalte **„Branche“** filtert die Liste nach Branchen: im
   Spaltenkopf auf den Pfeil klicken und die gewünschten Branchen anhaken.
4. Im Blatt **„In Arbeit“** tragen Sie **„Lead“** (wer den Fall führt),
   **„Nächster Schritt“** und den **„Stand im Vertrieb“** ein. Steht der Stand
   auf **gewonnen**, **verloren** oder **abgeschlossen** (abgehakt ohne Ergebnis),
   wandert der Fall beim nächsten Lauf ins Blatt **„Archiv“**. So bleibt „In
   Arbeit“ kurz.
5. Einen Fall aus **„Aussortiert“** zurückholen: in der Spalte **„Zurückholen“**
   „ja“ eintragen. Beim nächsten Lauf steht er in „In Arbeit“.
6. Datei **speichern und schließen**. Das ist wichtig — solange Excel sie
   geöffnet hält, kann der nächste Lauf Ihre Eintragungen nicht lesen.

Seit dem 12.12.2026 (ADR-0039) steht jeder Fall in genau einem Blatt: neu in
„Kandidaten“, freigegeben in „In Arbeit“, abgeschlossen im „Archiv“, abgelehnt
in „Aussortiert“, zurückgestellt in „Unklar“. Die Spalte **„Verlauf“** zeigt,
was zu dem Fall bisher eingetragen wurde, mit Datum. Die Übersicht zählt, wie
viele Fälle in Arbeit und im Archiv sind und wie Sie bisher entschieden haben.

In der Spalte **„Ansprechpartner"** kann dreierlei stehen. Ein Name ohne Zusatz
stammt aus der Meldung selbst. Ein Name mit **„(Firmenwebsite, Stand …)"** stammt
von der Unternehmensseite — er passt zur Firma, aber nicht unbedingt zu diesem
Anlass. **„kein Name im Artikeltext"** heißt: gesucht und nichts gefunden, weder
in der Meldung noch auf der Website. Hier müssen Sie selbst schauen.

### Ihre Eintragungen bleiben erhalten

Sechs Spalten der Arbeitsmappe gehören Ihnen: **„Ihre Entscheidung"**,
**„Grund"**, **„Stand im Vertrieb"**, **„Lead"**, **„Nächster Schritt"** und
**„Ihre Notiz"**, dazu **„Zurückholen"** im Blatt „Aussortiert“. Was Sie dort
hineinschreiben, steht im Bericht der nächsten Woche wieder da — in der Zeile
derselben Firma, auch wenn diese inzwischen an einer ganz anderen Stelle oder in
einem anderen Blatt steht.

**Warum es „Grund“ neben „Ihre Notiz“ gibt** (seit 05.12.2026, ADR-0036): In der
Notiz heißt derselbe Grund jedes Mal etwas anders, etwa „Umfirmierung“, „nur
Registereintrag“ oder „Registereintrag“. Das kann man nicht zählen. Ein Grund aus dem Menü lässt
sich zählen. Häuft sich einer, kann das Radar solche Fälle künftig selbst
aussortieren. Was nicht ins Menü passt: „Sonstiges“ wählen und in Worten in die
Notiz schreiben. Die Liste der Gründe steht in `config/ablehnungsgruende.yaml`
und lässt sich dort ändern.

**Manche Gründe gelten für die ganze Firma** (seit 05.12.2026, ADR-0037): Lehnen
Sie einen Fall als „zu klein“ oder „Zielgruppe ausgeschlossen“
ab, kommt auch die nächste Meldung zu dieser Firma nicht mehr in die Liste. Sie
steht dann im Blatt „Aussortiert“ mit einem Verweis auf Ihre Ablehnung. Alle
anderen Gründe, etwa „kein echter Anlass“, „Insolvenz“ oder „bereits Kunde“,
gelten nur für die eine Meldung.

**Spalte „Beziehung LC“** (seit 12.12.2026, ADR-0040): Steht hier „bestehende
Beziehung“ oder „im Gespräch“, arbeitet Leadership Choices mit dieser Firma
schon. Die Liste dieser Firmen steht in `config/beziehungen.yaml`. Sie liegt nur
auf diesem Rechner und nicht im Repository, weil sie Kundendaten enthält.
Ergänzen: Claude sagen „Nimm Firma X in die Beziehungen auf“. An Rang und
Aussortieren ändert die Spalte nichts. Wollen Sie eine Firma doch wieder sehen, geben Sie die neue Meldung
frei.

Das passiert von selbst. Jeder Lauf liest zuerst die zuletzt erzeugte Mappe und
übernimmt Ihre Eintragungen, bevor er die neue schreibt. Es kostet nichts und
dauert Sekunden.

Drei Dinge müssen dafür stimmen:

1. **Die Datei ist gespeichert und geschlossen.** Was nur auf dem Bildschirm
   steht und noch nicht gespeichert ist, kann niemand lesen.
2. **Die letzte Spalte „Fund-Nr." bleibt unangetastet.** Sie ist die Verbindung
   zwischen Ihrer Zeile und der Datenbank. Sortieren und Filtern schadet nicht —
   die Nummer wandert mit ihrer Zeile. Löschen oder Überschreiben schon: Dann
   findet der nächste Lauf nicht mehr, wohin Ihre Eintragung gehörte.
3. **Übernommen wird nur aus dem neuesten Bericht**, erkannt am Datum im
   Dateinamen. Wer in einem drei Wochen alten Bericht nachträgt, während neuere
   daneben liegen, wird nicht gelesen. Den Dateinamen deshalb nicht ändern, oder
   so, dass das Datum erhalten bleibt (etwa „Radar_2026-11-16.xlsx“).

Am Anfang des Laufs steht in der Ausgabe eine Zeile wie
`Übernahme aus 2026-08-25.xlsx: 3 Entscheidung(en), 1 Notiz(en) übernommen.`
Stimmt etwas nicht — eine unbekannte Firma, ein Wort, das nicht ins Auswahlmenü
gehört —, sagt die nächste Zeile, welche Excel-Zeile gemeint ist und warum sie
übergangen wurde. Der Bericht entsteht in jedem Fall.

**Eine Ausnahme:** Die Spalte **„Verlauf"** wird nicht übernommen, weil sie
keine Eingabe ist. Sie entsteht bei jedem Lauf neu aus der Datenbank.

### Berichte auf SharePoint

Seit dem 05.12.2026 schreibt das Radar die Arbeitsmappe nicht mehr nach
`berichte/`, sondern in den SharePoint-Ordner
**„LC Shaking the tree › 30 Organizational Coaching › 10 LC Transformation Radar“**.
Dort liest der nächste Lauf auch Ihre Eintragungen wieder ein. Die Einstellung
heißt `berichte_ordner` und steht in `config/lauf.yaml`.

Die Mappe heißt „LC Transformation Radar“ mit dem Datum des Laufs dahinter,
z. B. „LC Transformation Radar 2026-12-12.xlsx“. Am Datum sehen Sie, ob Sie die
aktuelle Fassung vor sich haben. Der Name steht unter `bericht_dateiname` in
`config/lauf.yaml`.

So funktioniert es: Der SharePoint-Ordner ist auf dem Rechner, auf dem das Radar
läuft, mit OneDrive synchronisiert. Für das Programm ist er ein ganz normaler
Ordner, und OneDrive gleicht ihn mit SharePoint ab. Sie können die Mappe in
SharePoint im Browser öffnen oder in Excel. Die Auswahlmenüs funktionieren in
beiden.

Drei Dinge sollten Sie wissen:

1. **Nach dem letzten Eintrag ein, zwei Minuten warten**, bevor der Lauf
   startet. So lange braucht OneDrive, bis die Änderung auf dem Rechner des
   Radars angekommen ist. Sonst liest der Lauf den Stand davor.
2. **Andere Dateien dürfen im Ordner liegen.** Gelesen wird nur ein Bericht mit
   Datum im Namen. Eine Datei wie „LC Transformation Radar.xlsx“ wird nicht
   angefasst.
3. **Fehlt der Ordner auf dem Rechner**, etwa weil OneDrive nicht angemeldet
   ist, bricht der Lauf gleich am Anfang ab. Das kostet dann nichts. Die Meldung
   nennt den Ordner. Wer ohne SharePoint arbeiten will, trägt bei
   `berichte_ordner` nichts ein; dann gilt wieder `berichte/`.

Die Mappen enthalten Namen von Ansprechpartnern. Wer den SharePoint-Ordner
sehen darf, sieht auch diese Namen; der Kreis sollte deshalb auf die Menschen
beschränkt bleiben, die damit arbeiten. Alte Mappen löscht das Radar bisher
nicht, weder in `berichte/` noch auf SharePoint. Die Aufbewahrungsfristen gelten
für die Datenbank. Wie lange Mappen liegen bleiben dürfen, ist eine offene Frage
für `PRIVACY.md`.

### Sicherung (seit 12.12.2026, ADR-0041)

Nach jedem Lauf legt das Radar eine Kopie der Datenbank und der Kundenliste in den
Unterordner **„Backup“** des SharePoint-Ordners, etwa `scanner-2026-12-12-lauf160.db` und
`beziehungen-2026-12-12-lauf160.yaml`. Die vier neuesten bleiben liegen, ältere löscht das
Radar selbst. Im Protokoll steht am Ende „Sicherung: … Datei(en) nach …“; steht dort
„ACHTUNG: Sicherung fehlgeschlagen“, ist der Bericht trotzdem fertig, aber die Kopie fehlt.

**Wiederherstellen**, etwa auf einem neuen Rechner: die neueste `scanner-….db` als
`data\scanner.db` in den Projektordner legen und die passende `beziehungen-….yaml` als
`config\beziehungen.yaml`. Danach prüfen, ob seit dem Datum der Kopie ein Widerspruch nach
Art. 21 DSGVO eingegangen ist, und ihn mit `kontakt-sperren` erneut eintragen.

### Wenn etwas schiefgeht

Ein Fehler in einem einzelnen Schritt beendet den Lauf in aller Regel nicht mehr.
Die Excel entsteht trotzdem, trägt oben ein rotes Feld **„TEILERGEBNIS"** und im
Blatt **„Technik"** in der Zeile **„Was ist jetzt zu tun?"** steht der nächste
Schritt im Klartext — meist: nichts tun, eine Quelle war kurz nicht erreichbar
und wird beim nächsten Lauf erneut versucht.

Zwei Schritte halten den Lauf weiterhin an, und zwar mit Absicht: die harten
**Ausschlussregeln**, weil ohne sie die teure Bewertung für längst
ausgeschlossene Firmen bezahlt würde, und die **Berichtserstellung**, weil ein
Lauf ohne Datei kein Ergebnis hat. Fällt die günstige Vorauswahl komplett aus,
werden die beiden bezahlten Schritte danach übersprungen — sonst würde für
ungefiltertes Rauschen bezahlt. In beiden Fällen bleibt der bisherige Stand
erhalten, und der nächste Lauf holt das Fehlende nach, ohne etwas doppelt zu
bezahlen.

Was genau ausgefallen ist, steht im selben Blatt unter „Die einzelnen Stufen".

Die vollständige Installationsanleitung steht in `README.md`. **Für Windows
Schritt für Schritt von einem leeren Rechner an: `EINRICHTUNG-WINDOWS.md`**
im selben Ordner wie dieses Dokument.

---

## 4. Die Ansprechpartner — und warum nicht bei allen einer steht

Sie kreuzen an, zu welchen Firmen Sie den Namen brauchen. Das System sucht ihn
dann und trägt ihn in dieselbe Zeile ein.

**Bei etwa jeder dritten Firma findet es keinen.** Gemessen am 16.08.2026:
14 Namen bei 20 abgefragten Firmen. Dann steht in der Spalte
**„kein Name gefunden"** und daneben **„im Artikel nicht genannt"** — dort
müssen Sie selbst nachsehen. Eine leere Zelle bekommen Sie nicht; Sie sehen
immer, ob gefragt wurde und was dabei herauskam.

**Was Sie dabei übernehmen.** Wer einen Namen speichert, muss die betreffende
Person nach Art. 14 DSGVO binnen eines Monats darüber informieren — oder
spätestens beim ersten Kontakt, je nachdem, was zuerst eintritt. Seit dem
13.09.2026 wird für jede Zeile der Kandidatenliste gesucht; das sind rund 25 bis
30 neue Namen je Woche. Für jeden einzelnen gilt diese Pflicht, auch wenn der
Anruf nie stattfindet. Das ist Ihre Entscheidung vom 13.09.2026, festgehalten in
`PRIVACY.md` und ADR-0030.

Zwei Grenzen setzt das Programm selbst durch:

- **Gesucht wird nur für die Kandidatenliste.** Was es nicht in das Blatt
  „Kandidaten" schafft, erzeugt keinen Datensatz.
- **Jeder Name löscht sich nach 180 Tagen von selbst.** Das Datum steht bei
  jedem Namen einzeln in der Datenbank und wird bei jedem Abruf geprüft, nicht
  bei Gelegenheit. Eine spätere Änderung dieser Zahl verlängert die
  Aufbewahrung bereits gespeicherter Namen nicht.

Mit `uv run scanner kontakte-loeschen "<Firma>"` schaffen Sie sofort Platz.

**Die Namen stammen ausschließlich aus dem Artikel**, der auch den Anlass trägt.
Kein Impressum (dessen Auswertung für Werbezwecke hält die Datenschutzkonferenz
für unzulässig), kein LinkedIn, keine Suche im Netz, keine erratenen
E-Mail-Adressen. Jeder Name wird maschinell gegen den Artikeltext geprüft: Was
dort nicht wörtlich steht, erscheint nicht.

Widerspricht jemand am Telefon, genügt ein Befehl — die Person wird sofort
gelöscht und nie wieder ermittelt:
`uv run scanner kontakt-sperren "<Firma>" "<Name>"`

---

## 5. Was Sie beim Anruf sagen müssen

Der Wortlaut steht im Blatt „Legende" jeder Excel-Datei. Sinngemäß: woher der
Name stammt, wozu er genutzt wird, dass widersprochen werden kann.

**Zusätzlich, davon unabhängig:** Für einen Werbeanruf im geschäftlichen Bereich
verlangt § 7 Abs. 2 Nr. 1 UWG eine mutmaßliche Einwilligung. Ein Anruf ist nicht
allein deshalb zulässig, weil der Name öffentlich steht — es braucht einen
sachlichen Grund für die Annahme, dass das Gespräch erwünscht ist. Der
Gesprächsaufhänger in der Excel nennt Ihnen diesen Grund, ist aber **keine
rechtliche Freigabe**. Die Einzelfallprüfung bleibt bei Ihnen.

---

## 6. Was das System bewusst nicht kann

Es wertet keine Bewertungsportale aus (Kununu, Glassdoor) und keine beruflichen
Netzwerke (LinkedIn, Xing) — deren Nutzungsbedingungen untersagen maschinelles
Auslesen. **Das ist die größte inhaltliche Lücke:** Stimmungsdaten von
Beschäftigten gibt es sonst nirgends öffentlich, und einen gleichwertigen Ersatz
haben wir nicht gefunden.

Es nutzt keine kostenpflichtigen Datenquellen, führt keine Zusammenführung über
das Handelsregister durch und hat keine CRM-Anbindung.

Von den drei Kategorien wird in dieser Fassung nur ANBAHNUNG gemessen und mit
einer Trefferquote hinterlegt. ERFOLG und KRISE werden vergeben und berichtet,
aber nicht belegt.

---

## 7. Was vor dem Produktivbetrieb geklärt sein muss

Diese Punkte sind offen. Sie betreffen nicht die Technik, sondern den
rechtlichen Rahmen — und sie liegen jetzt bei Ihnen als Verantwortlichem.

**Erstens: der Auftragsverarbeitungsvertrag mit Anthropic — geklärt, aber
abzulegen.** Die Artikeltexte gehen zur Bewertung an einen Anbieter mit Sitz in
den USA. Ein Auftragsverarbeitungsvertrag ist dafür Pflicht. Die gute Nachricht:
Er muss nicht verhandelt werden. In Anthropics Commercial Terms, Abschnitt C,
steht wörtlich, dass das Data Processing Addendum „incorporated into these Terms
by reference" ist — wer einen API-Zugang anlegt, hat ihn damit.

Zu tun bleibt: den Vertragstext einmal herunterladen und ablegen. Bei einer
Datenschutzprüfung muss er vorgezeigt werden, und dann reicht es nicht zu wissen,
dass er existiert.

**Zweitens: das Verzeichnis von Verarbeitungstätigkeiten** nach Art. 30 DSGVO
und die Prüfung, ob eine Datenschutz-Folgenabschätzung nach Art. 35 nötig ist.

**Drittens: die Löschfristen — gebaut, aber von Ihnen zu bestätigen.** Seit dem
16.08.2026 löscht das System selbständig: Artikeltexte samt der daraus
stammenden Zitate und Gesprächsaufhänger nach 180 Tagen, Ansprechpartner
ebenfalls nach 180 Tagen (seit dem 13.09.2026, vorher 30). Die Widerspruchs-Sperrliste bleibt dauerhaft, sonst würde jeder
Widerspruch nach kurzer Zeit wirkungslos.

Die Löschung läuft als erster Schritt jedes Durchlaufs und wird protokolliert,
auch wenn nichts abgelaufen war. Was zuletzt gelöscht wurde, steht im Blatt
„Technik" der Excel, Abschnitt 5 — dort auch das Datum des ältesten noch
lesbaren Artikels als Gegenprobe.

**Die 180 Tage sind ein Vorschlag mit Begründung, keine gesetzliche Frist.** Das
Gesetz nennt keine; es verlangt, dass Sie als Verantwortlicher sie aus dem Zweck
herleiten und dokumentieren. Unsere Herleitung steht in `PRIVACY.md`. Wenn bei
Ihnen jemand auch nach acht Monaten noch auf einen alten Kandidaten zurückkommt,
ist die Zahl zu niedrig — sie steht in `config/lauf.yaml` unter `aufbewahrung`
und ist eine Zeile.

**Viertens: die Rollenverteilung.** Solange HDS das System betrieben hat, war die
Arbeitsannahme: Leadership Choices ist Verantwortlicher, HDS verarbeitet
weisungsgebunden. Mit der Übergabe des Betriebs entfällt diese Konstruktion —
Sie sind dann in jeder Hinsicht Verantwortlicher. Das ist rechtlich einfacher,
verlagert aber auch alle Pflichten zu Ihnen.

Die vollständige Datenschutzdokumentation steht in `PRIVACY.md`, die
Begründungen aller Architekturentscheidungen in `docs/adr/`.

---

## 8. Ein Widerspruch, der ungelöst ist

Ihre Website nennt 71 Referenzkunden. Darunter sind mindestens elf
börsennotierte Unternehmen, neun aus der Finanzdienstleistung und rund achtzehn
mit über 50.000 Beschäftigten — Volkswagen, Daimler, Bosch, Siemens, Deutsche
Bahn, Lufthansa, Allianz, KfW.

Die Ausschlusskriterien aus Ihrem Abschnitt 8.1 filtern genau diese Firmen
heraus. Das System sucht also gezielt nicht nach Unternehmen der Art, mit der
Sie bisher Ihr Geld verdienen.

Das ist keine technische Frage, sondern eine der Zielgruppendefinition. Solange
sie offen ist, arbeitet das System nach Ihrem geschriebenen Kriterium — und das
schließt Ihre bisherigen Referenzkunden aus. Die betroffenen Fälle sind im
Blatt „Aussortiert" sichtbar und lassen sich einzeln freigeben.
