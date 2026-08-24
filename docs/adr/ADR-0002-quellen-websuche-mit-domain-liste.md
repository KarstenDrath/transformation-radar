# ADR-0002 — Quellen v1: Claude-Websuche, eingeschränkt auf eine kuratierte Domain-Liste

- Status: Akzeptiert
- Datum: 2026-08-05
- Bezug: Erfassungsstufe `collect` aus ADR-0001; beantwortet Kundenfrage 4 (welche Quellen liest das Team)

## Kontext

**Im Klartext: Wir suchen nicht im ganzen Netz, sondern nur auf einer festen Liste von rund zwanzig
deutschen Wirtschafts- und Fachmedien. Das kostet nichts extra, macht die Ergebnisse deutlich
brauchbarer und ist gleichzeitig die Antwort auf die Frage, welche Quellen das Kundenteam heute liest.**

Die Spezifikation gibt für v1 vor: ausschließlich Websuche über die Claude API, keine eigenen
Konnektoren (Programmteile, die eine fremde Datenquelle anzapfen), keine Lizenzen, keine
Registrierung. Das ist eine sinnvolle Beschränkung für eine erste Fassung.

Die Recherche zeigt zwei Dinge, die diese Vorgabe besser machen, ohne sie zu verletzen:

Erstens nimmt das Websuch-Werkzeug der Claude API vier Parameter, die kaum jemand nutzt:
`allowed_domains` und `blocked_domains` (Einschränkung auf oder Ausschluss von bestimmten Webseiten),
`user_location` (Ortsbezug für die Ergebnis-Rangfolge) und `max_uses` (harte Obergrenze an Suchen je
Aufruf). Quelle: offizielle Werkzeug-Referenz der Claude API. Damit lässt sich eine freie Suche in
eine halb-strukturierte Quelle verwandeln — ohne Konnektor, ohne Lizenz, ohne Registrierung.

Zweitens: Die Suche läuft serverseitig bei Anthropic gegen einen echten Suchindex und liefert
Belegstellen mit. **Erfundene Quell-Links sind hier also kein realistisches Risiko**, anders als wenn
ein Modell frei aus dem Gedächtnis zitiert. Ein nachgelagerter Prüfschritt, der jede URL erst
anpingt, wäre Aufwand ohne Gegenwert.

Zu den nicht gewählten Wegen: RSS (ein festes Format, in dem Webseiten neue Beiträge veröffentlichen)
wäre technisch der berechenbarere Weg. `presseportal.de` — Tochter der dpa — bietet solche Feeds
kostenlos an. Google News RSS scheidet dagegen aus: Googles Nutzungsbedingungen untersagen
automatisierten Zugriff. Beides ist für v1 nicht im Auftrag.

## Entscheidung

1. **Einzige Quelle in v1 ist die Claude-Websuche**, wie in der Spezifikation vorgegeben.
2. **Die Suche wird auf eine kuratierte Domain-Liste eingeschränkt** (`config/domains.yaml`,
   Startgröße 15 bis 25 deutsche Wirtschafts- und Fachmedien) und mit `user_location` auf
   Deutschland gestellt.
3. **`max_uses` begrenzt die Suchen je Aufruf** als erste von zwei Kostenbremsen (die zweite steht
   in ADR-0005).
4. **Die Suchaufträge stehen als Daten in `config/suchauftraege.yaml`, nicht im Code.** Ein neuer
   Suchauftrag ist eine Zeile in einer Textdatei, kein Programmiervorgang.
5. **Die Erfassung liegt hinter genau einer Schnittstelle** mit einem einheitlichen Rückgabe-Objekt
   (`Finding`: Titel, URL, Text, Quelle, Fundzeitpunkt). Eine zweite Quelle später — etwa
   presseportal-RSS — wird ein zweiter Adapter hinter derselben Schnittstelle, kein Umbau.
6. **Keine URL-Lebendprüfung.** Stattdessen speichert die Bewertungsstufe das wörtliche Belegzitat
   (siehe ADR-0004). Das prüft die stärkere Eigenschaft: nicht "gibt es die Seite", sondern
   "steht das dort wirklich".

## Konsequenzen

**Positiv:**

- Deutlich weniger Müll in den Rohfunden. Die Bewertungsstufe bekommt Material aus Quellen, denen
  das Kundenteam ohnehin vertraut.
- Die Domain-Liste ist gleichzeitig ein Gesprächsgegenstand mit dem Kunden. Seine Antwort auf die
  Frage "welche Fachzeitschriften lest ihr" wird direkt zur Konfigurationsdatei — aus einer offenen
  Frage wird ein Bauteil.
- Bleibt vollständig innerhalb der Vorgabe "ausschließlich Websuche", holt aber den größten Teil
  dessen, was RSS brachte: nachvollziehbare Herkunft und stabilere Ergebnisse.
- Kostenbremse auf Quellenebene bereits eingebaut (`max_uses`).

**Negativ / Tradeoff:**

- Eine eingeschränkte Liste übersieht per Bauart alles außerhalb. Ein Transformations-Signal, das
  nur in einer Regionalzeitung steht, wird nicht gefunden. Das ist eine bewusste Entscheidung für
  Treffergenauigkeit auf Kosten der Vollständigkeit — und es ist genau die Abwägung, die
  Kundenfrage 6 aufwirft ("was ist schlimmer: eine übersehene Firma oder zehn unpassende
  Vorschläge"). Die Antwort des Kunden kann diese Entscheidung kippen.
- Die Liste braucht Pflege. Sie veraltet still — niemand merkt, wenn ein Medium eingestellt wird.
- Die Erfassungsstufe bleibt nicht wiederholbar (siehe ADR-0001). Die Domain-Liste mildert das, hebt
  es aber nicht auf.

Folge-Aufgaben: `config/domains.yaml` mit Startliste anlegen und im Kundengespräch gegenprüfen;
`config/suchauftraege.yaml` anlegen; Adapter-Schnittstelle `Finding` definieren; in der Plan-Datei
als offene Kundenfrage führen, ob Vollständigkeit oder Treffergenauigkeit wichtiger ist.

## Alternativen erwogen

- **Freie Websuche ohne Domain-Einschränkung** — verworfen. Kostet dasselbe, liefert mehr Rauschen
  und macht die Herkunft der Funde unerklärbar. Der Parameter kostet eine Zeile.
- **presseportal.de per RSS** — für v1 verworfen, weil außerhalb des Auftrags ("keine eigenen
  Konnektoren"). Bleibt der erste Kandidat für v2 und passt ohne Umbau hinter dieselbe Schnittstelle.
- **Google News RSS** — verworfen, und zwar daürhaft, nicht nur für v1. Googles
  Nutzungsbedingungen untersagen automatisierten Zugriff. Das ist kein technisches, sondern ein
  rechtliches Ausschlusskriterium.
- **Bezahlte Nachrichten-Schnittstelle** — verworfen. Die Spezifikation schließt kostenpflichtige
  Datenquellen für v1 aus, und ohne Budget traegt der Ersteller die Kosten.

## Bezug

- Verwandte ADRs: ADR-0001 (Trennung), ADR-0004 (Belegzitat statt URL-Prüfung), ADR-0005 (Kosten)
- Quellen: Werkzeug-Referenz Claude API Websuche (`allowed_domains`, `user_location`, `max_uses`) ·
  https://platform.claude.com/docs/en/about-claude/pricing ·
  https://support.google.com/googlenews/thread/4460054 ·
  https://www.presseportal.de/pm/6344/593294
