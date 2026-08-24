<!-- docs/adr/TEMPLATE.md — Vorlage für neue Architecture Decision Records (Michael-Nygard-Format) -->
<!--
  Kopieren nach docs/adr/ADR-XXXX-<kebab-case-titel>.md, fortlaufende Nummer (aktuell höchste: ADR-0009).
  Stil wie die bestehenden ADRs: Klartext-Zeile zuerst (ein Satz, den auch ein Nicht-Techniker
  versteht), dann Details. Deutsche Prosa mit echten Umlauten, keine Methodik-Buzzwords, keine Emojis.
  Fachbegriffe beim ersten Auftreten in Klammern erklären.
  Status-Werte: Vorgeschlagen | Akzeptiert | Verworfen | Überholt (durch ADR-XXXX) | Veraltet.
-->

# ADR-XXXX — Kurzer, prägnanter Titel der Entscheidung

- Status: Vorgeschlagen
- Datum: YYYY-MM-DD
- Bezug: <!-- betroffene Stufe/Datei, abhängige ADRs, Recherche-Notiz -->

## Kontext

**Im Klartext: ein bis zwei Sätze, die ein Nicht-Techniker versteht.**

Welches Problem oder welche Frage motiviert diese Entscheidung? Ausgangslage in 2 bis 4 Sätzen:
technische, geschäftliche (Solo-/DACH-Rahmen) und DSGVO-relevante Kräfte. Was wäre das Risiko,
gar nicht zu entscheiden? Recherche-Befunde mit Quelle gehören hierher, nicht die Bewertung.

## Entscheidung

Was genau wird beschlossen und umgesetzt? Klare Aussage, kein "wir könnten". Bei mehreren
Teil-Entscheidungen nummerierte Liste mit Kurz-Begründung je Punkt.

## Konsequenzen

**Positiv:**

- <!-- z.B. solo-wartbar, messbar, kein neuer AVV -->

**Negativ / Tradeoff:**

- <!-- z.B. mehr Code, Skalen-Grenze ab X, manülle Beobachtung nötig -->

Folge-Aufgaben (Code, Doku, Konfiguration) hier kurz auflisten.

## Alternativen erwogen

- **Option A** — warum verworfen (Trade-off konkret benennen).
- **Option B** — warum verworfen.

## Bezug

- Verwandte ADRs:
- Quellen: <!-- offizielle Docs, Standards, mit URL -->
- Code:
