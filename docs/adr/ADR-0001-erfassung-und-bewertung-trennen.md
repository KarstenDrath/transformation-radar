# ADR-0001 — Erfassung und Bewertung strikt trennen

- Status: Akzeptiert
- Datum: 2026-08-05
- Bezug: Kern-Architektur, Grundlage für ADR-0004 (Nachvollziehbarkeit) und ADR-0006 (Eval-Set)

## Kontext

**Im Klartext: Suchen und Bewerten passieren in zwei getrennten Arbeitsschritten, nicht in einem.
Sonst können wir nie messen, ob eine Verbesserung wirklich eine war.**

Der naheliegende Bau wäre ein einziger Aufruf an die KI: "Suche im Netz nach Transformations-Signalen
und sag mir, welche passen." Das funktioniert und ist in zwanzig Minuten gebaut. Es hat aber einen
Fehler, der sich erst nach Wochen zeigt.

KI-gestützte Websuche ist nicht wiederholbar. Dieselbe Anfrage, dasselbe Modell, dieselbe Einstellung
liefern unterschiedliche Ergebnisse — das liegt sowohl am Modell selbst als auch daran, dass sich das
Netz ständig ändert (Thinking Machines Lab, "Defeating Nondeterminism in LLM Inference";
arXiv 2512.04307 zu Web-Agenten). Wenn Suche und Bewertung in einem Schritt stecken, misst jeder
Vergleich zweier Prompt-Fassungen also im Wesentlichen das Rauschen der Suche, nicht die Qualität
des Prompts.

Der Kunde fordert in seiner Spezifikation ausdrücklich "keine Blackbox-Entscheidungen". Eine
Entscheidung, die sich nicht reproduzieren lässt, ist genau das.

## Entscheidung

Die Verarbeitung läuft in vier getrennten Stufen. Jede ist einzeln ausführbar und jede kann
wiederholt werden, ohne die vorherige erneut zu bezahlen.

1. **`collect`** — sucht im Netz und schreibt **ausschließlich Rohfunde** in die Tabelle `findings`:
   Titel, Quell-URL, Textausschnitt, Fundzeitpunkt. Keine Bewertung, keine Auswahl, kein Urteil.
2. **`screen`** — Zielgruppen-Vorfilter (Land, Größe, Branche, Börsennotierung, PE-Zugehörigkeit).
   Mechanische Ausschlusskriterien, billiges Modell.
3. **`classify`** — prüft das inhaltliche Kernkriterium. **Liest ausschließlich aus der Datenbank,
   nie aus dem Netz.**
4. **`report`** — rendert den Bericht aus der Datenbank.

Die Regel, die das Ganze trägt: **Ab Stufe 2 fasst keine Stufe mehr das Netz an.** Die einzige
Ausnahme ist ADR-0007 (Kontaktermittlung), die bewusst später und getrennt läuft.

`findings` ist **anhängend** (append-only): ein Rohfund wird nie überschrieben und nie gelöscht.
Bewertungen landen in einer eigenen Tabelle `assessments` und verweisen auf den Rohfund.

## Konsequenzen

**Positiv:**

- Die Bewertungsstufe ist voll wiederholbar. Zehn Prompt-Fassungen gegen dieselben 30 Fälle liefern
  echte Unterschiede statt Suchrauschen. Ohne das ist das Eval-Set aus ADR-0006 wertlos.
- Eine Prompt-Änderung kann rückwirkend auf allen jemals erfassten Rohfunden geprüft werden, ohne
  einen einzigen neuen Suchaufruf und ohne einen einzigen Cent Suchkosten.
- Ein Fehler in der Bewertung kostet keine erneute Suche. Bewertung neu laufen lassen ist billig,
  Suche ist der teure Teil.
- Die Quelle lässt sich später austauschen oder erweitern (siehe ADR-0002), ohne die Bewertung
  anzufassen.

**Negativ / Tradeoff:**

- Mehr Code als der Ein-Schritt-Bau: vier Einstiegspunkte statt einem, plus Zustand dazwischen.
- Die Datenbank wächst auch mit Rohfunden, die nie durchkommen. Bei wenigen hundert Einträgen pro
  Woche ist das über Jahre unkritisch, aber es ist ein bewusst in Kauf genommener Zuwachs.
- Zwei Modellaufrufe je Kandidat statt einem. Kostet mehr Token, spart aber an anderer Stelle
  (siehe ADR-0005), und die Rohfunde müssen nur einmal bezahlt werden.

Folge-Aufgaben: Schema mit `findings` anhängend anlegen; jede Stufe als eigener Einstiegspunkt mit
eigenem Befehl; `runs`-Tabelle zählt je Stufe mit.

## Alternativen erwogen

- **Ein Aufruf, der sucht und bewertet** — verworfen. Schnell gebaut, aber nicht messbar und damit
  nicht verbesserbar. Genau die Fähigkeit, die diesen Scanner von einem selbstgebauten
  Chat-Prompt unterscheidet, wäre weg.
- **Rohfunde nur im Arbeitsspeicher, nicht speichern** — verworfen. Dann entsteht das Eval-Set aus
  von Hand zusammengesuchtem Material statt aus echten eigenen Rohdaten (siehe ADR-0006), und der
  Vergleich neu gegen bekannt aus der Kundenanforderung braucht ohnehin Zustand.

## Bezug

- Verwandte ADRs: ADR-0002 (Quellen), ADR-0004 (Nachvollziehbarkeit), ADR-0006 (Eval-Set)
- Quellen: https://thinkingmachines.ai/blog/defeating-nondeterminism-in-llm-inference/ ·
  https://arxiv.org/pdf/2512.04307
