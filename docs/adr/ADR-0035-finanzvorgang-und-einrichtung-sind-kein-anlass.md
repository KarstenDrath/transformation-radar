# ADR-0035 — Reiner Finanz- oder Rechtsvorgang und Einrichtungen ohne Unternehmensform sind kein Anlass

- Status: Akzeptiert
- Datum: 2026-11-21
- Bezug: Mappe vom 16.11.2026 (Lauf 156) mit den Eintragungen des Auftraggebers; ergänzt
  ADR-0025 und ADR-0034; Anweisungstext `prompts/classify_v1.md` (Version
  `classify_v1.md@27f3993e` → `classify_v1.md@2c575b25`); Messwerkzeuge
  `scripts/mappe_als_messlatte.py` und `scripts/bewertung_nachmessen.py`

## Kontext

**Im Klartext: Auch nach den Filtern aus ADR-0034 stehen Zeilen in der Liste, die die Leser aus
einem Grund ablehnen, den die Bewertung hätte erkennen können: eine Anteilsübertragung, ein
Registereintrag, eine Hochschule. Die Bewertung hielt sie für einen Anlass.**

Regel 5 des Projekts verlangt vor jeder Änderung am Anweisungstext eine Messung an echten Funden.
Als Messlatte dienten die Entscheidungen des Auftraggebers in der Mappe vom 16.11.2026: 48 Zeilen,
die nach ADR-0034 in der Liste stünden oder schon früher freigegeben waren, davon 15 freigegeben
und 33 abgelehnt. Gemessen wurde gegen eine Kopie der Datenbank; der Betrieb blieb unberührt.

Zwei Bedingungen galten: Kein freigegebener Fall darf seine Phase verlieren, und möglichst viele
abgelehnte sollen sie verlieren.

## Entscheidung

Der Anweisungstext bekommt einen Abschnitt „Zwei Fälle, die wie ein Anlass aussehen und keiner
sind“. Beide erhalten die Phase `keine`:

1. **Ein reiner Finanz- oder Rechtsvorgang** — Finanzierungsrunde, Kapitalerhöhung,
   Umfirmierung, Registereintrag, rein gesellschaftsrechtliche Neuordnung, Verkauf einzelner
   Vermögenswerte. Ausgenommen sind die Übernahme mitsamt Belegschaft (eine Fusion) und jeder
   Vorgang, bei dem die Meldung zugleich einen Führungswechsel, Umbau oder Stellenabbau nennt.
2. **Eine Einrichtung, die kein Unternehmen ist** — Kommune, Behörde, Hochschule, Kammer,
   Verband, Gewerkschaft, Partei, Verein. Öffentliche Unternehmen in Unternehmensform
   (Stadtwerke, Bahn, Krankenhausgesellschaften) bleiben Unternehmen.

Ausdrücklich bleiben echte Anlässe: ein Führungswechsel, den die Meldung als Kontinuität
darstellt, und ein Umbau, der nur mit Kosten begründet wird.

## Messung

| | Entwurf A (verworfen) | Entwurf B (übernommen) |
|---|---|---|
| Freigegebene, die ihre Phase verlieren | 5 von 15 | **0 von 15** |
| Abgelehnte, die ihre Phase verlieren | 11 von 33 | **4 von 33** |
| Kosten der Messung | 3,03 USD | 2,59 USD |

Entwurf B fing die Universität Erfurt (Hochschule), voestalpine High Performance Metals
(Registereintrag einer Verschmelzung), Walbusch (Anteilsübertragung ohne Führungswechsel) und
Sven Waschke Dachtechnik (Werbetext ohne Anlass, nicht durch die neuen Regeln, sondern durch
abweichendes Urteil des Modells).

Unter den Zeilen der Liste steigt die Trefferquote damit rechnerisch von etwa 13 % auf 15 %.

## Konsequenzen

- **Der Effekt ist klein, aber ohne Schaden.** Die großen Ablehnungsgründe — Führungswechsel ohne
  erkennbaren Transformationsbezug, und Firmen, die vermutlich zu klein sind, aber ohne belegte
  Zahl — löst dieser Text nicht.
- **48 Fälle sind wenig.** Das Modell urteilt nicht jedes Mal gleich; einzelne der vier gefangenen
  Fälle können Zufall sein. Belastbar ist vor allem, dass kein Lead verloren ging. Die
  eigentliche Gegenprobe ist die nächste zurückgegebene Mappe, gemessen mit
  `scripts/mappe_als_messlatte.py`.
- **Neue Prüfsumme.** Bereits bewertete Meldungen innerhalb von `max_alter_tage` werden beim
  nächsten Lauf einmal mit dem neuen Text bewertet. Ältere behalten ihr altes Urteil.

## Alternativen erwogen

- **Entwurf A** ergänzte zusätzlich eine Regel, nach der ein Führungswechsel mit betonter
  Kontinuität („bleibt dem Haus verbunden“, „Nachfolge aus den eigenen Reihen“) kein Anlass ist.
  Verworfen: Er kostete fünf freigegebene Leads, darunter Schott, Luther und PFERD. Ob ein
  Führungswechsel ein Anlass ist, lässt sich an der Wortwahl der Meldung nicht ablesen. Wer
  diese Regel erneut vorschlägt, findet hier das Ergebnis.
- **Die Ausschlüsse als harte Regeln im Code** (Stichwortliste „Umfirmierung“,
  „Finanzierungsrunde“). Verworfen: Dieselben Wörter stehen in Meldungen, die zugleich einen
  Führungswechsel nennen, und genau diese Fälle sollen bleiben.

## Bezug

ADR-0004 (Prüfsumme des Anweisungstexts), ADR-0025, ADR-0027, ADR-0034.
