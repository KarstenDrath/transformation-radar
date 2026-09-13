# Privacy / Datenschutz — Transformations-Radar

Stand: 2026-08-06 · Verantwortlich für diese Fassung: SY&SH UG (HDS Hoffmann Digital Solutions)

> **Status: Entwurf für einen internen Pilotbetrieb, keine Rechtsberatung und keine Freigabe für
> echte Kundendaten.** Verantwortlichkeiten, AVV, Löschfristen und die tatsächlich aktive
> Anthropic-Aufbewahrung müssen vor dem Produktivbetrieb schriftlich geklärt sein.

## Was das System verarbeitet

Der Scanner durchsucht öffentlich zugängliche Nachrichten- und Presseseiten nach Meldungen über
Unternehmen. Personenbezogene Daten entstehen dabei an zwei Stellen, unterschiedlich schwer:

**1. Beiläufig, in Quelltexten.** Presse- und Nachrichtenmeldungen enthalten Namen, Funktionen und
Zitate von Führungskräften. Der derzeitige Pilot speichert den Volltext in `findings`, weil die
behauptete Belegstelle mechanisch dagegen geprüft wird, und übermittelt ihn zur Bewertung an den
KI-Anbieter. Das ist der aktuelle technische Stand, aber keine Begründung für unbegrenzte
Produktivspeicherung; URL, Hash, minimale Belegstelle und eine begrenzte Aufbewahrungsfrist sind vor
dem Produktivbetrieb gegeneinander abzuwägen.

**2. Gezielt, als Ansprechpartner-Ermittlung für die Kandidatenliste.** Das Schema enthält dafür
die getrennte Tabelle `contacts`. Seit dem 12.08.2026 existiert der Baustein
`scanner/enrich.py`. Bis zum 13.09.2026 lief er ausschließlich auf ausdrücklichen Abruf; seit
der Entscheidung des Verantwortlichen vom selben Tag (ADR-0030) ermittelt er Namen **für jede
Zeile des Kandidatenblatts**, als Teil von `scanner run`. Was nicht in dieses Blatt kommt,
erzeugt keinen Datensatz. Einzelheiten und die vollständige Abwägung stehen im Abschnitt
„Ansprechpartner-Ermittlung" weiter unten.

## Datenkategorien

| Kategorie | Felder | Tabelle |
|---|---|---|
| Unternehmensdaten (kein Personenbezug) | Name, normalisierter Name, Domain, Erstsichtungsdatum | `companies` |
| Quelltexte mit beiläufigem Personenbezug | Titel, Quell-URL, derzeit Volltext | `findings` |
| Berufliche Kontaktdaten | Name, Rolle, Quell-URL, Ermittlungszeitpunkt | `contacts` |
| Bewertungen (kein Personenbezug) | Ergebnis, Kategorie, Begründung, Belegzitat | `assessments` |
| Vertriebsrückmeldungen | Status und optionale sachliche Notiz | `sales_outcomes` |

**Nicht verarbeitet:** private Kontaktdaten, Bewertungsportale (Kununu, Glassdoor), berufliche
Netzwerke (LinkedIn, Xing), besondere Kategorien nach Art. 9 DSGVO.

## Verarbeitungszweck

Erkennung von Unternehmen, die vor, in oder nach einer Transformation stehen, zur anschließenden
geschäftlichen Kontaktaufnahme im B2B-Bereich durch die Leadership Choices GmbH.

## Rechtsgrundlage

**Art. 6 Abs. 1 lit. f DSGVO — berechtigtes Interesse.** Das berechtigte Interesse ist die Anbahnung
einer B2B-Geschäftsbeziehung im beruflichen Umfeld der betroffenen Person. Verarbeitet werden
ausschließlich berufliche Daten aus öffentlich zugänglichen Quellen. Ob diese Rechtsgrundlage im
konkreten Betrieb trägt, muss der Verantwortliche dokumentiert prüfen; öffentliche Zugänglichkeit
allein macht eine Verarbeitung oder Ansprache nicht automatisch zulässig.

**Interessenabwägung (Kurzfassung):** Betroffen sind Personen in ihrer beruflichen Rolle, nicht als
Privatpersonen. Die Daten stammen aus Quellen, die die betroffene Person oder ihr Arbeitgeber selbst
veröffentlicht hat. Die gezielte Kontaktermittlung ist standardmäßig deaktiviert und soll erst nach
inhaltlicher Relevanzprüfung erfolgen. Personennamen können trotzdem schon beiläufig im Quelltext
stehen.
Es findet keine automatisierte Entscheidung mit rechtlicher oder vergleichbar erheblicher Wirkung
über eine Person statt. Die Priorisierung von Firmen und beruflichen Ansprechpartnern ist dennoch
datenschutzrechtlich zu bewerten und darf nicht pauschal als „kein Profiling“ abgetan werden.

## Speicherdauer — Katalog der Löschregeln

Umsetzung von Art. 5 Abs. 1 lit. e DSGVO (Speicherbegrenzung). Aufbau nach **DIN 66398**,
„Leitlinie zur Entwicklung eines Löschkonzepts mit Ableitung von Löschfristen für personenbezogene
Daten", in Kraft seit 08.04.2016.

Zwei Festlegungen der Norm bestimmen die Form dieses Abschnitts. Erstens: für jede Datenart genau
eine Löschregel. Zweitens: eine Löschregel besteht aus **zwei** Angaben — einer Regellöschfrist
**und** einem Startzeitpunkt, ab dem sie läuft. Eine Frist ohne Startzeitpunkt ist keine Regel,
weil sie nicht sagt, wann die Uhr zu laufen beginnt.

Die Norm legt selbst keine Fristen fest: „Da diese von den jeweils einschlägigen
datenschutzrechtlichen Vorschriften und den zulässigen Zwecken der Verarbeitung bei der
verantwortlichen Stelle abhängen, müssen die Regeln durch die verantwortliche Stelle festgelegt
werden." **Die Zahlen unten sind daher Vorschläge mit Herleitung; festgelegt werden sie von der
Leadership Choices GmbH als Verantwortlicher.**

### Die Regeln

| Datenart | Frist | Startzeitpunkt | Was passiert | Rechtsgrundlage |
|---|---|---|---|---|
| Artikelvolltexte (`findings.roh_text`) | 180 Tage | Tag der Erhebung (`gefunden_am`) | Text wird geleert, die Zeile bleibt | Art. 5 Abs. 1 lit. e |
| Artikeltitel (`findings.titel`) | **bleibt erhalten** | — | wird nicht geleert — Begründung unten | Art. 5 Abs. 2 (Nachweis) |
| Belegzitate und Begründungen (`assessments`) | 180 Tage | Erhebung des zugehörigen Artikels | Felder werden geleert | Art. 5 Abs. 1 lit. e |
| Gesprächsaufhänger (`generated_texts`) | 180 Tage | Erhebung des zugehörigen Artikels | Text wird geleert | Art. 5 Abs. 1 lit. e |
| Ansprechpartner (`contacts`) | 180 Tage, keine Mengengrenze | Tag der Ermittlung | Zeile wird gelöscht | Art. 5 Abs. 1 lit. e, Art. 17 |
| **Widerspruchs-Sperrliste** (`contact_sperren`) | **unbefristet** | — | **wird nie gelöscht** | Art. 21 Abs. 3 i. V. m. Art. 17 Abs. 3 lit. b |
| Firmenstammdaten (`companies`) | unbefristet | — | kein Personenbezug¹ | — |
| Betriebsprotokolle (`runs`, `stage_attempts`, `loeschlaeufe`) | unbefristet | — | kein Personenbezug | Art. 5 Abs. 2 (Nachweis) |

¹ Ausnahme: Bei Einzelunternehmen ist der Firmenname zugleich ein Personenname. Diese Fälle sind
selten, aber sie kommen vor und sind hier bewusst benannt statt übersehen.

### Herleitung der 180 Tage

Der Zweck der Artikelvolltexte ist, Unternehmen mit einem **aktuellen** Anlass zu finden. Ein
Führungswechsel vom Juni trägt im Dezember keinen Erstkontakt mehr; die Meldung ist dann für den
Zweck wertlos. Sechs Monate lassen Raum, eine Rückfrage zu einem älteren Kandidaten zu beantworten,
und sind kurz genug, um eine wirkliche Grenze zu sein.

Die drei erstgenannten Datenarten teilen sich eine Frist, weil sie **denselben Ursprung und
denselben Zweck** haben: Zitate und Aufhänger sind wörtliche Auszüge aus dem Artikel. Würde man nur
die Artikel leeren, blieben dieselben Namen in den Zitaten stehen.

### Warum der Text geleert und die Zeile nicht gelöscht wird

Die Zeile eines Fundes trägt neben dem Text zwei Prüfsummen, an denen erkannt wird, ob ein Artikel
schon einmal eingesammelt wurde. Wird die Zeile gelöscht, wird derselbe Artikel beim nächsten Lauf
erneut eingesammelt und erneut bezahlt — und die Bewertungshistorie, die auf ihn verweist, bricht.

Das Leeren entfernt den Volltext, die Belegzitate, die Begründungen und die Gesprächsaufhänger —
alles, was zusammenhängende Aussagen über eine Person enthalten kann.

### Warum der Titel erhalten bleibt

**Der Artikeltitel wird nicht geleert, und das ist eine Abwägung, keine Lücke.** Ein Titel wie
„Anna Müller wird neue CFO" enthält einen Personennamen. Er bleibt trotzdem stehen, aus drei
Gründen:

1. Nach dem Leeren des Volltextes ist der Titel die einzige verbleibende Beschreibung des Fundes.
   Ohne ihn besteht die Bewertungshistorie aus Prüfsummen, einer URL und einem Datum — sie wäre
   für den Verantwortlichen nicht mehr nachvollziehbar und damit als Nachweis nach Art. 5 Abs. 2
   DSGVO wertlos.
2. Der Titel ist die Überschrift einer weiterhin öffentlich abrufbaren Meldung. Er verrät nichts,
   was die verlinkte Quelle nicht selbst zeigt.
3. Ein Titel ist eine Zeile, kein Profil. Was eine Aussage über einen Menschen ergäbe — die
   Einschätzung, das Zitat, der Gesprächsaufhänger — ist zu diesem Zeitpunkt gelöscht.

Wer den Titel dennoch entfernt haben möchte, kann den Fund vollständig löschen; die Prüfsummen
gehen dabei verloren und der Artikel würde beim nächsten Lauf erneut eingesammelt.

### Warum die Sperrliste ausgenommen ist

Dort stehen die Menschen, die eine Ansprache abgelehnt haben — als Prüfsumme ihres Namens, nicht im
Klartext. Würde diese Liste mitgelöscht, verlöre jeder Widerspruch nach kurzer Zeit seine Wirkung,
und dieselbe Person würde erneut ermittelt und erneut angerufen. Die Aufbewahrung ist dafür nicht
nur zulässig, sondern erforderlich; die Datenschutzkonferenz führt das in ihrer Orientierungshilfe
Direktwerbung (Februar 2022, Abschnitt 5.1) ausdrücklich aus.

### Umsetzung und Nachweis

Die Löschung läuft als **erster Schritt jedes Durchlaufs**, nicht als letzter. Bricht ein Lauf
später ab, sind die abgelaufenen Daten trotzdem entfernt — eine Frist, die nur bei fehlerfreiem
Durchlauf greift, ist keine. Sie kostet nichts: reine Datenbankarbeit, kein Modellaufruf.

Jeder Durchgang wird in `loeschlaeufe` festgehalten, mit Zeitpunkt, Datenart, Anzahl und
angewandter Frist — **auch dann, wenn nichts abgelaufen war**. Ein Durchgang ohne Fund ist ebenfalls
ein Nachweis: Er belegt, dass die Regel angewandt wurde. Das ist die Rechenschaftspflicht aus
Art. 5 Abs. 2 DSGVO, die verlangt, die Einhaltung **nachweisen** zu können, nicht sie nur einzuhalten.

Sichtbar wird das ohne Datenbankzugriff im Blatt „Technik" jeder Excel-Datei, Abschnitt 5. Dort
stehen die geltenden Fristen, was zuletzt gelöscht wurde — und als Gegenprobe das Datum des
ältesten noch lesbaren Artikeltextes. Liegt dieses Datum weiter zurück, als die Frist erlaubt,
arbeitet die Löschung nicht wie behauptet, gleichgültig was das Protokoll meldet.

Die Zahlen stehen in `config/lauf.yaml` unter `aufbewahrung` und lassen sich ohne Codeänderung
anpassen. `0` schaltet eine Regel ab; das erscheint dann als solches in der Excel und ist damit
eine sichtbare Entscheidung des Verantwortlichen, keine stille.

### Was weiterhin nicht hineingehört

`sales_outcomes` und freie Notizen dürfen keine privaten Daten, Gesundheitsinformationen oder
sonstige personenbezogene Gesprächsinhalte enthalten. Dafür gibt es keine technische Sperre — das
ist eine Regel für die Person, die schreibt.

## Auftragsverarbeiter und Datenflüsse

| Empfänger | Was fließt | Sitz | Status |
|---|---|---|---|
| Anthropic (Claude API) | Quelltexte inklusive beiläufiger Personennamen, Suchanfragen | USA | **Zu verifizieren:** Standard-API-Ein-/Ausgaben werden laut Anthropic grundsätzlich innerhalb von 30 Tagen gelöscht, vorbehaltlich Vereinbarung, Missbrauchsabwehr und Rechtspflichten. Zero Data Retention gilt nur bei gesondert genehmigter Vereinbarung und kann für Websuche beziehungsweise beteiligte Drittseiten eingeschränkt sein. Ein bloßer API-Schlüssel belegt ZDR nicht. |

Alles andere bleibt lokal: Die Datenbank liegt auf dem Rechner, es gibt keinen Server, keine Cloud,
keine Weitergabe an Dritte. **Das System versendet nichts** — es legt eine Excel-Datei ab, die ein
Mensch prüft und weiterreicht (ADR-0008, ADR-0014).

## Betroffenenrechte

Betroffene Personen haben das Recht auf Auskunft (Art. 15), Berichtigung (Art. 16), Löschung
(Art. 17), Einschränkung (Art. 18) und **Widerspruch (Art. 21)** — beim berechtigten Interesse ist
der Widerspruch das wichtigste Recht.

**Informationspflicht nach Art. 14 DSGVO:** Die Daten werden nicht bei der betroffenen Person
erhoben. Die Information muss grundsätzlich innerhalb einer angemessenen Frist, spätestens binnen
eines Monats erfolgen; werden die Daten vorher zur Kommunikation genutzt, spätestens bei der ersten
Kommunikation. Verantwortlich ist die Organisation, die Zwecke und Mittel bestimmt. Wenn Leadership
Choices diese Rolle übernimmt und HDS nur weisungsgebunden verarbeitet, muss die Pflicht Teil der
Übergabe und des AVV sein. Diese Rollenfestlegung darf nicht nur aus der technischen Ablage
abgeleitet werden.

Anfragen an: sh@hoffmanndigitalsolutions.de
Zuständige Aufsichtsbehörde: LfDI Rheinland-Pfalz, Hintere Bleiche 34, 55116 Mainz

## Ansprechpartner-Ermittlung — Abwägung nach Art. 6 Abs. 1 lit. f

Ergänzt am 12.08.2026, dokumentiert nach Art. 5 Abs. 2 DSGVO. **Verantwortlicher ist Leadership
Choices** (Arbeitsannahme, schriftlich zu bestätigen — siehe „Offene
Punkte").

**Im Klartext: Für jede Firma, die es in die wöchentliche Kandidatenliste schafft, wird ein
Ansprechpartner ermittelt. Der Name stammt ausschließlich aus dem Presseartikel, der ohnehin
schon in der Datenbank liegt, wird nach 180 Tagen gelöscht, und ein Widerspruch wirkt sofort
und dauerhaft.**

### Berechtigtes Interesse

Eine Organisationsberatung will Unternehmen ansprechen, bei denen ein konkreter, öffentlich
berichteter Anlass Bedarf an Führungsentwicklung ausgelöst haben kann. Erwägungsgrund 47 erkennt
Direktwerbung als möglichen Fall eines berechtigten Interesses an — er begründet aber nichts
allein (EDPB Guidelines 1/2024, Rn. 110–112).

### Erforderlichkeit

Eine geschäftliche Ansprache ohne Ansprechpartner läuft ins Leere. Verarbeitet wird **nur die
Person, die im selben Artikel steht, der den Anlass trägt** — nicht die Belegschaft, nicht das
Umfeld, keine Kontaktdaten. Und **nur für die Kandidatenliste**, also ausschließlich für
Unternehmen, die ein Mensch in derselben Woche vor sich hat. Was nicht in die Liste kommt,
erzeugt keinen Datensatz.

**Zwei Quellen seit dem 13.09.2026 (ADR-0032), in dieser Reihenfolge:** der Artikeltext, der
auch den Anlass trägt — und wenn dieser niemanden nennt, die Website des Unternehmens selbst,
begrenzt auf die Seiten, auf denen es seine Leitung aus eigenem Antrieb vorstellt. Vor dem
ersten Lesen prüft das Programm robots.txt und Rechtstexte der Domain; ein Nutzungsvorbehalt
nach § 44b UrhG wird beachtet, auch wenn er nur im Fliesstext steht und nach dem Urteil des
OLG Hamburg vom 10.12.2025 (5 U 104/24) wahrscheinlich unwirksam wäre. **Nie gelesen werden**
das Impressum (Pflichtangabe, keine freiwillige Bereitstellung — Datenschutzkonferenz,
Orientierungshilfe Direktwerbung, Abschnitt 4.2), berufliche Netzwerke, Bewertungsportale und
Auskunfteien. Woher ein Name stammt, steht an ihm: `contacts.herkunft`, in der Mappe sichtbar
als „Firmenwebsite, Stand TT.MM.JJJJ".

### Abwägung mit den Interessen der betroffenen Person

**Dafür:** Es geht ausschließlich um die **berufliche Rolle**, nicht um die Privatsphäre. Die
Angabe stammt aus einer Veröffentlichung des Arbeitgebers über genau diese Rolle. Es entsteht
**kein Profil**: keine Bewertung der Person, keine Historie, keine Zusammenführung mit anderen
Quellen. Der Score bewertet das Unternehmen, nie den Menschen.

**Dagegen — ehrlich benannt:** Die Person hat die Veröffentlichung nicht selbst veranlasst. Nach
EDPB rechnet sie nicht damit, dass ein fremdes Unternehmen ihre Daten weiterverarbeitet, selbst
wenn die Quelle öffentlich ist.

**Ausgleich:** Speicherung begrenzt auf die Kandidatenliste · Löschfrist 180 Tage, als absolutes Datum je
Datensatz · Information nach Art. 14 bei der ersten Ansprache · Widerspruch wirkt sofort und
dauerhaft über eine Sperrliste · kein Kanal außer dem Telefon, für den die mutmaßliche
Einwilligung nach § 7 Abs. 2 Nr. 1 UWG im Einzelfall geprüft wird.

**Zur Menge, geändert am 16.08.2026 auf Entscheidung des Verantwortlichen:** Zwischenzeitlich
begrenzte das Programm den Bestand zusätzlich auf 25 gleichzeitig gespeicherte Namen. Diese
Deckelung ist entfallen. Wer den Vertrieb führt, entscheidet, wie viele Gespräche er in einer
Woche vorbereitet — eine feste Zahl im Programm kann das nicht besser wissen.

**Was den Bestand begrenzt, sind die Kandidatenliste und die Frist.** Jeder Name trägt sein
Löschdatum als festes Datum in der eigenen Zeile. Es wird nicht aus der Konfiguration neu
berechnet, also verlängert eine spätere Änderung die Aufbewahrung bereits gespeicherter Namen
nicht rückwirkend — eine Ausnahme davon ist nur durch eine ausdrückliche Entscheidung möglich
und unten dokumentiert.

**Zur Menge und zur Frist, geändert am 13.09.2026 auf Entscheidung des Verantwortlichen
(ADR-0030):** Namen werden nicht mehr einzeln auf Abruf ermittelt, sondern für jede Zeile der
Kandidatenliste, als Teil des Wochenlaufs. Die Frist steigt von 30 auf 180 Tage und läuft damit
mit der Frist für Artikeltexte gleich; eine längere Frist hiesse, eine Person zu führen, deren
Herkunftsbeleg bereits gelöscht ist. Die Löschdaten der am 13.09.2026 gespeicherten 72 Namen
wurden einmalig auf diese Frist gehoben — ebenfalls auf ausdrückliche Anweisung, weil die
absoluten Daten sonst unverändert geblieben wären. Grössenordnung seitdem: rund 25 bis 30 neue
Namen je Woche bei einer Liste von etwa siebzig Kandidaten.

**Die Folge, ehrlich benannt:** Mit der Umstellung vom 13.09.2026 sind erheblich mehr Personen
betroffen, die am Ende nicht angerufen werden. Für sie entsteht die Informationspflicht nach
Art. 14 DSGVO trotzdem — spätestens einen Monat nach Erhebung, unabhängig davon, ob je ein
Gespräch stattfindet. Wer die Menge erhöht, erhöht damit die Zahl der Menschen, die zu
informieren wären. Diese Abwägung liegt beim Verantwortlichen und ist hier festgehalten, damit
sie nachvollziehbar bleibt.

Mit `uv run scanner kontakte-loeschen "<Firma>"` lässt sich ein Name jederzeit vor Ablauf der
Frist entfernen — das ist der Weg, den Bestand klein zu halten, ohne auf die Frist zu warten.

### Kompatibilität nach Art. 6 Abs. 4 — die fünf Kriterien einzeln

1. **Verbindung der Zwecke:** Die Meldung nennt eine Person in ihrer Leitungsfunktion, damit der
   Markt sie kennt. Die Ansprache in genau dieser Funktion liegt in derselben Richtung.
2. **Zusammenhang der Erhebung:** Öffentliche Fachpresse, keine geschlossene Quelle, kein Login.
3. **Art der Daten:** Name und wörtliche Funktionsbezeichnung. Keine besonderen Kategorien nach
   Art. 9.
4. **Folgen:** Ein Anruf im geschäftlichen Umfeld, dem widersprochen werden kann.
5. **Garantien:** Löschfrist, Sperrliste, Herkunftsnachweis je Datensatz.

**Die schwächste Stelle, offen benannt:** Kriterium 1. Der Ursprungszweck wird vom ursprünglichen
Verantwortlichen bestimmt, den wir nicht kennen. Genau deshalb der Abruf-Weg — er begrenzt die
Verarbeitung auf das, was tatsächlich gebraucht wird.

### Was ausdrücklich nicht gebaut ist

- **Kein Auslesen von Impressen.** Impressumsangaben werden nach § 5 DDG als Pflicht
  veröffentlicht, nicht freiwillig; die DSK hält eine Verwendung für Werbezwecke deshalb
  regelmäßig für unzulässig (Orientierungshilfe Direktwerbung, Februar 2022, Abschnitt 4.2).
  ADR-0007 Punkt 5 nannte das Impressum ursprünglich als Quelle und ist am 12.08.2026 korrigiert.
- **Kein Erraten von E-Mail-Adressen.** Eine erratene Adresse ist eine erfundene Angabe, ihre
  Nutzung wäre elektronische Werbung ohne Einwilligung.
- **Keine Telefonnummern, keine Privatadressen, kein LinkedIn, Xing oder Kununu, kein Zukauf.**
- **Keine Bewertung und keine Historie zu einer Person.**
- **Kein modellerzeugtes Personenmerkmal.** Ob eine Funktion eine Leitungsfunktion ist, entscheidet
  eine feste Liste in `config/leitungsfunktionen.yaml` — nicht das Modell. Ein Modellurteil über
  eine Person wäre eine Bewertung und näherte sich Profiling.

### Betroffenenrechte in der Praxis

- **Löschen:** `uv run scanner kontakte-loeschen <Firma>` entfernt alle Namen zu einem Unternehmen.
  Abgelaufene Einträge werden bei jedem Abruf automatisch entfernt.
- **Widerspruch nach Art. 21:** `uv run scanner kontakt-sperren <Firma> <Name>` trägt die Person in
  eine Sperrliste ein. Sie erscheint danach bei keinem Abruf mehr. Art. 21 Abs. 3 verlangt
  unverzügliche Umsetzung — die Sperre wirkt sofort, nicht erst beim nächsten Lauf. Die Sperrliste
  liegt in der Datenbank und **nicht** in `config/`, weil `config/` im Git-Repo liegt und ein
  Namens-Hash dort unwiderruflich in der Versionsgeschichte stünde. Sie wirkt firmenbezogen, damit
  der Widerspruch einer Person nicht jede gleichnamige Person sperrt.
- **Information nach Art. 14:** Der fertige Textbaustein zum Vorlesen steht im Blatt „Legende" der
  Excel-Ausgabe. Die Pflicht trifft denjenigen, der anruft.

## Wettbewerbsrecht — die Kopplung, die beim Anruf greift

**Geprüft am 06.08.2026 gegen den aktuellen Gesetzestext.** Die Orientierungshilfe der Datenschutzkonferenz
zur Verarbeitung personenbezogener Daten für Zwecke der Direktwerbung (Fassung Februar 2022) stellt
fest: Art. 6 Abs. 1 lit. f DSGVO ist **an das UWG gekoppelt** (Gesetz gegen den unlauteren
Wettbewerb). Ist eine Kontaktaufnahme nach UWG unzulässig, kann die Interessenabwägung nach DSGVO
nicht zur Zulässigkeit führen.

Für **Telefonwerbung gegenüber anderen Marktteilnehmern** verlangt § 7 Abs. 2 Nr. 1 UWG eine
**mutmaßliche Einwilligung**. Praktisch: Ein Anruf ist nicht allein deshalb zulässig, weil der Name
öffentlich steht. Es braucht einen sachlichen Grund für die Annahme, dass das Gespräch erwünscht ist.

Für Werbung per **elektronischer Post** gilt nach § 7 Abs. 2 Nr. 2 UWG grundsätzlich vorherige
ausdrückliche Einwilligung; die enge Bestandskunden-Ausnahme steht in Absatz 3. B2B macht E-Mail
nicht automatisch zulässig.

**Wie das System damit umgeht:** Der Gesprächsaufhänger nennt immer die konkrete öffentliche
Ankündigung, an die angeknüpft wird (ADR-0008). Das hilft der menschlichen Einzelfallprüfung, trägt
aber **für sich allein keine mutmaßliche Einwilligung**. Das System gibt keine rechtliche
Einschätzung je Kandidat ab.

> **Für die Übergabe an Leadership Choices:** Das Risiko der Kontaktaufnahme trägt, wer anruft. Ein
> Der Gesprächsaufhänger ist keine Freigabe. Kanal, konkrete Person, sachlicher Zusammenhang,
> erkennbare Erwartungen und dokumentierter Widerspruch sind vor jeder Ansprache zu prüfen.

## Offene Punkte — vor Produktivbetrieb zu klären

1. **Verantwortlichkeit.** Interne Arbeitsannahme vom 05.08.2026:
   **Leadership Choices ist Verantwortlicher**, HDS verarbeitet weisungsgebunden. Diese Annahme
   muss vor echten Kundendaten von beiden Seiten schriftlich bestätigt und mit einem Vertrag nach
   Art. 28 DSGVO umgesetzt werden; bis dahin bleibt die Rollenfestlegung betrieblich offen.
2. **Löschkonzept — teilweise erledigt.** Der automatische Löschlauf existiert seit dem
   16.08.2026: Er läuft zu Beginn jedes Gesamtlaufs und weist das Ergebnis im Blatt „Technik"
   der Excel aus. Löschung und Protokolleintrag werden gemeinsam bestätigt, sodass kein Zustand
   entstehen kann, in dem Daten gelöscht sind und ihr Umfang nirgends mehr steht — auch eine
   Null wird eingetragen. Fristen und Nachweis **innerhalb der Datenbank** sind damit geklärt.
   **Offen bleiben** die Verantwortlichkeit (siehe Punkt 1) und die Behandlung von
   Sicherungskopien und bereits ausgelieferten Excel-Dateien: Beide liegen außerhalb der
   Datenbank, und keine Frist im Programm erreicht sie.
3. **Aufbewahrung des Artikeltitels.** Der Titel bleibt nach Fristablauf stehen und kann einen
   Personennamen enthalten; die Abwägung dafür steht oben unter „Warum der Titel erhalten
   bleibt". Sie ist eine **begründete Entscheidung des Verantwortlichen, keine geprüfte
   Rechtsauskunft** — dass ein Titel als Nachweisdatum nach Art. 5 Abs. 2 DSGVO die
   Speicherbegrenzung nach Art. 5 Abs. 1 lit. e überwiegt, ist hier argumentiert und nicht
   behördlich bestätigt. Gehört in dieselbe Prüfung wie Punkt 4.
4. **Mengengrenze für gespeicherte Namen.** Die frühere Deckelung auf 25 gleichzeitig
   gespeicherte Namen ist am 16.08.2026 entfallen; begrenzend wirkt allein die Frist. Die
   Abwägung steht oben unter „Zur Menge". Auch sie ist eine Entscheidung des Verantwortlichen
   und sollte vor Produktivbetrieb ausdrücklich bestätigt werden, weil sie unmittelbar
   bestimmt, wie viele Menschen nach Art. 14 DSGVO zu informieren sind.
5. **Behördliche Gegenprüfung der übrigen Einordnungen.** Die UWG-Kopplung ist jetzt aus einer
   Behördenquelle belegt. Die restlichen Einordnungen in diesem Dokument (Interessenabwägung,
   Speicherdauer) müssen vor Produktivbetrieb durch Datenschutz- und Rechtsverantwortliche geprüft
   werden. Die Punkte 3 und 4 gehören ausdrücklich dazu.

## Bezug

- [ADR-0007](docs/adr/ADR-0007-kontaktermittlung-als-eigene-spaete-stufe.md) — warum die
  Kontaktermittlung eine eigene, späte, abschaltbare Stufe ist
- [ADR-0003](docs/adr/ADR-0003-speicher-sqlite-eine-datei.md) — Schema und Trennung der Tabellen
- Quellen: [BfDI](https://www.bfdi.bund.de/), [Datenschutzkonferenz](https://www.datenschutzkonferenz-online.de/),
  [DSK-Orientierungshilfe Direktwerbung, Februar 2022](https://www.datenschutzkonferenz-online.de/media/oh/OH-Werbung_Februar%202022_final.pdf),
  [DSGVO Art. 14](https://eur-lex.europa.eu/legal-content/DE/TXT/?uri=CELEX:02016R0679-20160504),
  [§ 7 UWG](https://www.gesetze-im-internet.de/uwg_2004/__7.html),
  [Anthropic Datenaufbewahrung](https://privacy.anthropic.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data),
  [Anthropic ZDR-Geltungsbereich](https://privacy.anthropic.com/en/articles/8956058-i-have-a-zero-data-retention-agreement-with-anthropic-what-products-does-it-apply-to)
