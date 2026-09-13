# ADR-0032 — Die Firmenwebsite als zweite Namensquelle

- Status: Akzeptiert
- Datum: 2026-09-13
- Bezug: `scanner/firmenseite.py` (neu), `scanner/enrich.py`, `config/personensuche.yaml`,
  `prompts/enrich_seite_v1.md`, Schema v11; baut auf ADR-0030 auf, erweitert Projektregel 2

## Kontext

**Im Klartext: Wenn die Meldung niemanden namentlich nennt — und das ist der Normalfall —,
liest das Programm die Seiten, auf denen das Unternehmen seine eigene Leitung vorstellt.**

Seit ADR-0030 wird für jede Zeile der Kandidatenliste ein Ansprechpartner gesucht. Gemessen am
13.09.2026 blieb das bei 61 von 74 Zeilen ohne Ergebnis, und zwar nicht wegen eines Fehlers:
Die einzige Quelle war der Artikeltext, und Presse berichtet Ereignisse, nicht
Zuständigkeiten. Die Stufe tat also genau das, was sie sollte, und half trotzdem nicht.

Der Verantwortliche hat am 13.09.2026 die Prüfung der Quellenfrage beauftragt. Geprüft wurden
acht Unternehmen der laufenden Kandidatenliste mit den Bausteinen aus
`scripts/pruefe_quellenrecht.py`. Befund, vollständig in
`berichte/personensuche-rechtspruefung-2026-09-13.json`:

- Keine der acht Domains sperrt ClaudeBot, Claude-User oder Claude-SearchBot in der robots.txt.
- Keine der acht erklärt einen Nutzungsvorbehalt nach § 44b UrhG maschinenlesbar.
- Eine von acht (boellhoff.com) erklärt ihn im Impressum als Fliesstext.
- Alle acht sind ohne Botschutz und ohne Bezahlschranke erreichbar.
- Ergiebigkeit an vier Unternehmen gemessen: Bei zwei stehen Name und Funktion der Leitung
  direkt auf der „Über uns"-Seite, bei zweien führt ein Menüpunkt tiefer.

Auf dieser Grundlage hat der Verantwortliche die Umsetzung entschieden.

## Entscheidung

1. **Die Firmenwebsite ist die zweite Quelle, nie die erste.** Gefragt wird sie nur, wenn der
   Artikeltext niemanden nennt. Wer im Artikel steht, gehört zum Anlass; wer auf der Website
   steht, gehört zur Firma. Das Erste ist die bessere Auskunft.
2. **Der Scanner holt die Seiten selbst, statt das Modell im Netz suchen zu lassen.** Nur so
   sind robots.txt, Nutzungsvorbehalt und der Ausschluss des Impressums durchsetzbar. Ein
   Modell mit freier Websuche liest, was es für passend hält — die Grenze muss im Code stehen,
   nicht in einem Prompt. Das Modell wird zweimal gebraucht: einmal, um die Adresse der
   offiziellen Website zu finden (mit Websuche, einmal je Firma überhaupt), und einmal, um
   Name und Funktion aus dem selbst geholten Text wiederzugeben.

   Genau benannt, weil es sonst zu gut klingt: Beim ersten der beiden Aufrufe hat das Modell
   Webzugriff, und welche Seiten es dabei ansieht, bestimmen wir nicht. Zurück kommt aus
   diesem Aufruf jedoch ausschliesslich ein Hostname — kein Text, kein Zitat, kein Name.
   Personenbezogene Daten entstehen erst aus Seiten, die der Scanner selbst geholt und geprüft
   hat.
3. **Jede Domain wird vor dem ersten Lesen geprüft**, das Ergebnis gespeichert und nach 90
   Tagen erneuert. Gespeichert wird auch ein Nein: Eine Domain, die maschinelles Lesen
   untersagt, darf nicht jede Woche erneut gefragt werden.
4. **Ein Vorbehalt wird beachtet, auch wenn er nur im Fliesstext steht.** Nach dem Urteil des
   OLG Hamburg vom 10.12.2025 (5 U 104/24) wirkt ein Vorbehalt nach § 44b Abs. 3 UrhG nur,
   wenn er maschinenlesbar erklärt ist; ein Satz im Impressum erfüllt das wahrscheinlich
   nicht. Wir halten uns trotzdem daran — nicht weil er wirksam wäre, sondern weil der
   erkennbare Wille eines Unternehmens es nicht wert ist, für einen einzelnen Namen bestritten
   zu werden. Kosten dieser Vorsicht laut Stichprobe: eine von acht Firmen. Der Schalter dafür
   steht in `config/personensuche.yaml` und ist als Entscheidung gekennzeichnet.
5. **Das Impressum wird nie gelesen**, obwohl dort fast immer ein Name steht. Die
   Datenschutzkonferenz wertet Impressumsdaten als unter gesetzlicher Pflicht veröffentlicht,
   nicht als freiwillig bereitgestellt (Orientierungshilfe Direktwerbung, Abschnitt 4.2).
   Gesperrt sind ausserdem berufliche Netzwerke, Bewertungsportale und Auskunfteien.
6. **An das Modell geht nicht der Seitenanfang, sondern die Stellen mit einer
   Leitungsfunktion.** Beobachtet an hengst.com: 195.565 Zeichen Text, die Leitung genannt bei
   Zeichen 193.045. Eine Seite ohne eine einzige solche Stelle wird übersprungen, ohne zu
   fragen — das spart den Aufruf und hält die Produktseiten draussen, die ein Menüverweis
   mitbringt.
7. **Die Herkunft steht am Namen.** `contacts.herkunft` unterscheidet `artikel` und
   `firmenseite`, in der Mappe erscheint „(Firmenwebsite, Stand TT.MM.JJJJ)". Ein Name von der
   Website passt zur Firma, aber nicht unbedingt zum Anlass, und er ist so aktuell wie die
   Website — beides muss sehen, wer zum Hörer greift.
8. **Projektregel 2 („nur `collect` ruft Quellwebseiten ab") wird um diesen Fall erweitert.**
   Firmenseiten sind keine Quellen für Funde: Sie liefern keine Meldung, keinen Anlass und
   keinen Fund, sondern eine Telefonauskunft zu einem Fund, der längst bewertet ist.

Unverändert bleibt alles, was die Rechtsgrundlage sonst trägt: Name und Funktion müssen
wörtlich im gelesenen Text stehen, die Funktionsliste in
`config/leitungsfunktionen.yaml` entscheidet, was zählt, die Frist beträgt 180 Tage, und ein
Widerspruch wirkt sofort und dauerhaft.

## Konsequenzen

**Positiv:**

- Die Stufe liefert dort Namen, wo die Meldung keine hergibt — nach der Stichprobe bei einem
  erheblichen Teil der bislang leeren Zeilen.
- Jede Einschränkung ist im Code durchgesetzt und einzeln geprüft, nicht einem Prompt
  anvertraut.
- Kosten bleiben klein und sinken: Die Domain wird einmal je Firma gesucht und gespeichert,
  die Rechtsprüfung gilt 90 Tage, ein gefundener Name 180 Tage, und eine Seite ohne
  Leitungsfunktion kostet gar nichts.
- Deutsche wie englische Funktionsbezeichnungen werden erkannt; die englischen Stämme sind mit
  dieser Entscheidung in `config/leitungsfunktionen.yaml` ergänzt.

**Negativ / Tradeoff:**

- Der Scanner ruft jetzt an zwei Stellen Webseiten ab. Die Regel „nur `collect`" war eine
  klare Linie, und sie ist jetzt eine Linie mit einer benannten Ausnahme.
- Ein Name von der Website ist schwächer als einer aus der Meldung: Er kann veraltet sein und
  gehört nicht zum Anlass. Deshalb steht die Herkunft dabei — sichtbar, nicht in einer Fussnote.
- Es entstehen mehr Personendatensätze als zuvor, mit derselben Informationspflicht nach
  Art. 14 DSGVO. Das ist die Fortsetzung der Entscheidung aus ADR-0030, nicht eine neue.
- Die Stichprobe umfasst acht Domains, nicht alle. Deshalb prüft der Lauf je Firma erneut,
  statt sich auf diese acht zu berufen.

## Alternativen erwogen

- **Das Modell frei im Netz suchen lassen.** Einfacher zu bauen und deutlich ergiebiger, aber
  nicht kontrollierbar: Weder Impressum noch Bewertungsportal noch robots.txt liessen sich
  durchsetzen, und die Einhaltung stünde nur in einem Prompt. Verworfen.
- **Das Impressum mitlesen.** Dort steht fast immer ein Name, und es wäre eine Zeile Code.
  Verworfen wegen der Bewertung der Datenschutzkonferenz: Pflichtangaben sind keine
  freiwillige Bereitstellung.
- **Den Fliesstext-Vorbehalt ignorieren.** Rechtlich vertretbar (OLG Hamburg), aber der
  Verantwortliche müsste es im Zweifel erklären. Der Schalter bleibt, die Voreinstellung ist
  Zurückhaltung.
- **Nur die „Über uns"-Seite lesen, ohne Menüverweise zu verfolgen.** Zu eng: kutter.de und
  weisser-web.com führen ihre Ansprechpartner unter eigenen Pfaden.

## Bezug

- Verwandte ADRs: ADR-0007, ADR-0015, ADR-0030, ADR-0031
- Quellen: § 44b UrhG; OLG Hamburg, Urteil vom 10.12.2025, 5 U 104/24; Datenschutzkonferenz,
  Orientierungshilfe Direktwerbung, Abschnitt 4.2; Art. 6 Abs. 1 lit. f, Art. 14 DSGVO
- Prüfbericht: `berichte/personensuche-rechtspruefung-2026-09-13.json`
- Code: `scanner/firmenseite.py`, `scanner/enrich.py` (`von_firmenseite`),
  `config/personensuche.yaml`, `prompts/enrich_seite_v1.md`
