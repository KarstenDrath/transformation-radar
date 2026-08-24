# ADR-0008 — Ausgabe als Datei mit Gesprächsleitfaden, kein Versand und kein Mail-Entwurf

- Status: Akzeptiert
- Datum: 2026-08-05
- **Geändert am 05.08.2026:** Die ursprüngliche Fassung sah einen
  Mail-Entwurf in Apple Mail vor. Das entfällt. Stattdessen eine Datei mit Gesprächsleitfaden je
  Kandidat. Der Grundsatz „nichts wird versendet" bleibt und wird strenger — es entsteht nicht
  einmal mehr ein Entwurf.
- Nachtrag 2026-08-05: Berichtsaufbau siehe ADR-0013 (vierter Abschnitt für Ausgeschlossene),
  Sortierung siehe ADR-0012, Dateiformat siehe ADR-0014.
- Bezug: interne Vorgabe des Erstellers vom 03.08.2026; Kundendokument Agent-Farm, Abschnitte 2.2, 9.7, 11.2

## Kontext

**Im Klartext: Der Lauf legt eine Datei ab. Darin steht je Kandidat ein kurzer Gesprächsaufhänger,
damit der Vertrieb weiß, woran er anknüpfen kann. Es wird nichts verschickt, nichts zum Verschicken
vorbereitet, und es entsteht kein Entwurf in irgendeinem Postfach.**

Der Auftrag sagte ursprünglich „Ausgabe: E-Mail". Dem stand eine bindende interne Vorgabe des Erstellers gegenüber (kein
Mailversand vor fertigem Projekt und eigener Domain), weshalb die erste Fassung dieses ADR einen
Mail-Entwurf in Apple Mail vorsah — als Kompromiss zwischen Wunsch und Regel.

Am 05.08.2026 verworfen zugunsten einer besseren Lösung: **keinen Entwurf, sondern einen
Leitfaden.** Nicht ein fertiger Text zum Absenden, sondern eine Richtung für das Gespräch.

Das trifft die Spezifikation genauer als der Mail-Entwurf. Abschnitt 9.7 sieht genau das vor:

> *„Optionale Outreach-Unterstützung (spätere Phase): Ein weiterer Agent entwirft einen
> personalisierten Gesprächsaufhänger auf Basis des Signals. Der Versand bleibt in jedem Fall eine
> manuelle Aktion des Vertriebsteams."*

Und Abschnitt 2.2 (Nicht-Ziele): *„Kein automatisierter Versand von Kontaktaufnahmen. Jede
Außenkommunikation erfordert eine Freigabe durch das Vertriebsteam."*

### Der rechtliche Grund, warum der Aufhänger eine bestimmte Form haben muss

Bei der Prüfung der offenen DSGVO-Punkte kam ein Befund aus einer Behördenquelle, der die
Formulierung des Aufhängers bestimmt. Die Orientierungshilfe der Datenschutzkonferenz zur
Direktwerbung (Fassung Februar 2022) koppelt die DSGVO an das Wettbewerbsrecht: Ist eine
Kontaktaufnahme nach dem UWG (Gesetz gegen den unlauteren Wettbewerb) unzulässig, kann auch die
Interessenabwägung nach Art. 6 Abs. 1 lit. f DSGVO nicht zur Zulässigkeit führen. Für Telefonwerbung
gegenüber anderen Marktteilnehmern verlangt § 7 Abs. 2 Nr. 2 UWG eine **mutmaßliche Einwilligung**.

Praktisch: Ein Anruf bei einer Führungskraft ist nicht allein deshalb zulässig, weil ihr Name
öffentlich steht. Es braucht einen sachlichen Grund für die Annahme, dass das Gespräch erwünscht
ist. Ein Unternehmen, das gerade öffentlich ein Führungsprogramm ankündigt, liefert diesen Grund.
Ein bloßer Vorstandswechsel liefert ihn kaum.

**Genau deshalb muss der Aufhänger den Anknüpfungspunkt immer ausdrücklich benennen** — er ist das,
was die mutmaßliche Einwilligung trägt.

## Entscheidung

1. **Der Lauf erzeugt eine Datei** (Format in ADR-0014). Kein Mail-Entwurf, kein SMTP, kein
   Versanddienst, keine Absender-Konfiguration, keine orchard-Anbindung.

2. **Je Kandidat ein Gesprächsaufhänger**, zwei bis drei Sätze, erzeugt von einem eigenen Prompt.
   Pflichtbestandteil: **die konkrete öffentliche Ankündigung, an die angeknüpft wird**, mit Datum
   und Quelle. Nicht „Sie befinden sich in einer Transformation", sondern „Sie haben am 12. März ein
   Führungsprogramm für 200 Führungskräfte angekündigt".

3. **Der Aufhänger ist eine Richtung, kein fertiger Text.** Keine Anrede, keine Grußformel, nicht
   abschickbar. Wer ihn versenden will, muss ihn erst umschreiben — das ist beabsichtigt.

4. **Keine Bewertung der rechtlichen Zulässigkeit je Kandidat.** Wir liefern den Anknüpfungspunkt,
   nicht die juristische Einschätzung, ob ein Anruf zulässig ist. Das wäre Rechtsberatung, die wir
   nicht erbringen dürfen, und eine Ampel würde falsche Sicherheit erzeugen. **Der Hinweis auf
   § 7 UWG gehört einmalig in die Übergabe an Leadership Choices** — das Risiko trägt, wer anruft.

5. **Kein PDF, kein HTML** im Projektordner (Vorgabe des Erstellers).

## Konsequenzen

**Positiv:**

- Strenger als die Vorgabe des Erstellers verlangt: Es entsteht nicht einmal ein versandfertiger Text.
- Trifft Abschnitt 9.7 der Spezifikation wörtlich — der Kunde bekommt, was er selbst vorgesehen hat.
- Der Zwang, den Anknüpfungspunkt zu nennen, macht den Aufhänger gleichzeitig **besser** (konkreter,
  weniger Floskel) **und rechtlich tragfähiger**. Ein seltener Fall, in dem beides zusammenfällt.
- Keine Bindung mehr an Apple Mail und damit an den Mac. Der Umzug auf einen Server (ADR-0009)
  verliert eine Hürde.
- Kein Code, der später zurückgebaut werden müsste.

**Negativ / Tradeoff:**

- Die Datei kommt nicht von selbst beim Kunden an. Jemand muss sie weiterreichen. Bei wöchentlichem
  Takt ein Handgriff, aber es ist einer.
- Ein zusätzlicher Modellaufruf je durchgekommenem Kandidaten. Bei fünf Kandidaten die Woche im
  Cent-Bereich.
- Der UWG-Hinweis muss die Übergabe wirklich erreichen. Steht er nur hier, wirkt er nicht.

Folge-Aufgaben: `prompts/aufhaenger_v1.md` mit Pflichtbestandteil Anknüpfungspunkt;
`scanner/report.py` ohne orchard-Aufruf; UWG-Hinweis in `PRIVACY.md` und in die Übergabe-Notiz;
beim ersten Lauf prüfen, ob der Aufhänger den Anknüpfungspunkt tatsächlich immer nennt.

## Alternativen erwogen

- **Mail-Entwurf in Apple Mail** (ursprüngliche Fassung) — verworfen. Ein Entwurf lädt
  zum Absenden ein, ein Leitfaden nicht. Und er band unnötig an den Mac.
- **Eigener SMTP-Versand** — verworfen, verstößt gegen die Vorgabe des Erstellers und produziert ohne eigene
  Domain ein Zustellbarkeitsproblem.
- **Versanddienst (Resend, Postmark, Brevo)** — verworfen. Braucht verifizierte Domain, kostet Geld,
  bringt einen weiteren Auftragsverarbeitungsvertrag.
- **Ampel je Kandidat, wie tragfähig der Anknüpfungspunkt ist** — erwogen und verworfen. Wäre eine
  rechtliche Einschätzung, die wir nicht abgeben dürfen.

## Bezug

- Verwandte ADRs: ADR-0014 (Ausgabeformat), ADR-0012 (Score und Sortierung),
  ADR-0013 (Abschnitte), ADR-0007 (Ansprechpartner), ADR-0009 (Betrieb)
- Regel: interne Vorgabe des Erstellers, 03.08.2026
- Quellen: Kundendokument Agent-Farm, Abschnitte 2.2, 9.7, 11.2 ·
  https://www.datenschutzkonferenz-online.de/media/oh/OH-Werbung_Februar%202022_final.pdf
- Code: `scanner/report.py`, `prompts/aufhaenger_v1.md`
