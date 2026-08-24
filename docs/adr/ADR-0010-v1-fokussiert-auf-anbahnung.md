# ADR-0010 — v1 misst nur die Kategorie ANBAHNUNG

- Status: Akzeptiert
- Datum: 2026-08-05
- Bezug: Kundendokument „LC FuncSpec Agent-Farm Transformation 2026-07", Abschnitte 5.1, 13, 14;
  ändert den Messumfang aus ADR-0006

## Kontext

**Im Klartext: Von den drei Kategorien misst v1 nur eine — die, bei der eine Transformation
bevorsteht. Die anderen beiden werden weiter vergeben, aber wir versprechen für sie keine
Trefferquote. Das ist genau der Umfang, den der Kunde selbst als ersten Schritt vorgeschlagen hat.**

Bis zur Lektüre der Originalspezifikation am 05.08.2026 war v1 auf alle drei Kategorien angelegt.
Das Dokument selbst spricht dagegen, aus drei voneinander unabhängigen Gründen:

**Erstens sein eigener Phasenplan** (Abschnitt 14): *„Phase 1, MVP: Umsetzung von Agent 2 (Pipeline
Scanner) mit zwei bis drei Kernquellen"*. Agent 1 (Success) und Agent 3 (Recovery) sind dort
ausdrücklich Phase 2. Ein v1 mit allen drei Kategorien wäre breiter als der MVP-Vorschlag des Kunden.

**Zweitens seine eigene Priorisierung** (Abschnitt 5.1): *„Dies ist die Kategorie mit der höchsten
Priorität, da der Beratungsbedarf zeitnah entsteht und ein früher Kontakt den größten Einfluss auf
die Auftragschance hat."*

**Drittens die Machbarkeit.** Das Kernkriterium verlangt einen *„erkennbaren Wille der Führung"*.
Ein Wille äußert sich in Ankündigungen, Zitaten, Berufungen und Programmen — und das steht in der
Wirtschaftspresse. Die *Wirkung* dieses Willens steht dort nicht. Für ANBAHNUNG genügt der Wille.
Für ERFOLG genügt er nicht: Abschnitt 4.1 verlangt *„nachweisbare Verbesserung sowohl bei
betriebswirtschaftlichen Kennzahlen als auch bei Mitarbeiterstimmung"*, Abschnitt 4.3 eine
*„Zeitreihen-Analyse von Bewertungsverläufen"*. Die dafür nötigen historischen Bewertungs- und
Befragungsdaten sind öffentlich nicht verfügbar und in v1 ohnehin ausgeschlossen.

Der Kunde benennt das als sein Risiko Nummer eins (Abschnitt 13): *„Signale zu psychologischer
Sicherheit und Employee Engagement sind schwerer automatisiert zu erfassen als harte Kennzahlen."*

## Entscheidung

1. **Das Eval-Set aus ADR-0006 misst ANBAHNUNG gegen „kein Zielsignal".** Die 30 Fälle verteilen
   sich auf diese beiden Klassen, mit weiterhin mindestens der Hälfte Grenzfällen.

2. **ERFOLG und KRISE bleiben vollständig im System.** Der Klassifikator vergibt sie weiter, sie
   werden gespeichert und erscheinen im Bericht. Sie werden nur nicht gemessen — und deshalb dem
   Kunden gegenüber auch nicht mit einer Trefferquote versprochen.

3. **Der Bericht weist die Kategorien getrennt aus**, mit einem Satz dazu, dass die Zahl für v1
   ausschließlich für ANBAHNUNG gilt.

4. **Der Klassifikations-Prompt bleibt für alle drei Kategorien geschrieben.** Ein Prompt, der nur
   ANBAHNUNG kennt, müsste für Phase 2 neu gebaut werden; einer, der drei Kategorien kennt und von
   denen eine gemessen wird, wächst mit.

## Konsequenzen

**Positiv:**

- Die Labelarbeit halbiert sich (Schritt 4 der Plan-Datei), und die verbleibende Zahl wird
  aussagekräftiger, weil sie auf einer Klasse mit ausreichend Fällen ruht statt auf drei mit je zehn.
- Wir versprechen nichts, was die verfügbaren Daten nicht hergeben. Eine schwache ERFOLG-Zahl im
  Kundentermin wäre schädlicher als gar keine.
- Deckt sich mit dem Phasenplan des Kunden — die Demonstration zeigt genau das, was er als ersten
  Schritt vorgesehen hat, und wirkt dadurch abgestimmt statt eigenmächtig.
- Wir treffen die Kategorie mit dem höchsten Geschäftswert zuerst.

**Negativ / Tradeoff:**

- Wirkt auf den ersten Blick weniger vollständig als „alle drei Kategorien". Das muss im
  Kundentermin aktiv erklärt werden — mit dem Hinweis auf seinen eigenen Phasenplan, sonst liest es
  sich als Rückzug statt als Fokus.
- Falsche Einordnungen zwischen ERFOLG und KRISE bleiben in v1 unentdeckt, weil sie nicht gemessen
  werden.
- Sollte der Kunde auf ERFOLG bestehen, ist die ehrliche Antwort nicht „geht nicht", sondern „geht
  nur mit Datenquellen, die Geld kosten" — Mitarbeiterbefragungs-Indizes und
  Bewertungsportal-Verläufe. Das ist eine Budget-Entscheidung, keine technische.

Folge-Aufgaben: Schritt 4 und 5 der Plan-Datei auf ANBAHNUNG einengen; Berichtsvorlage um den
Geltungshinweis ergänzen; Kundenfrage aufnehmen, ob dieser Zuschnitt seinem Phasenplan entspricht.

## Alternativen erwogen

- **Alle drei Kategorien messen** — verworfen. Kostet rund vier zusätzliche Stunden von zwanzig und
  liefert für ERFOLG eine Zahl, die mangels Datengrundlage schwach ausfällt. Eine schwache Zahl ist
  schlechter als keine, weil sie die belastbare Zahl für ANBAHNUNG mit entwertet.
- **Nur ANBAHNUNG, andere Kategorien ganz weglassen** — verworfen. Der Klassifikator müsste dann für
  Phase 2 neu gebaut werden, und Rohfunde der anderen Kategorien gingen verloren, obwohl sie später
  wertvolles Eval-Material wären.

## Bezug

- Verwandte ADRs: ADR-0006 (Eval-Set), ADR-0011 (Ausschlusskriterien), ADR-0013 (Bericht)
- Quelle: Spezifikation des Auftraggebers (Agent Farm), Abschnitte 4.1, 4.3, 5.1, 13, 14
- Entscheidung: der Auftraggeber, 05.08.2026
