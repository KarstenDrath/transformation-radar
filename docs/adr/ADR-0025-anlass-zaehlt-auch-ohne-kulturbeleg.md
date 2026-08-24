# ADR-0025 — Ein echter Anlass zählt auch ohne Kulturbeleg als Lead

- Status: Akzeptiert
- Datum: 2026-08-10
- Bezug: `config/scoring.yaml` (Dringlichkeit, Kernkriterium-Faktor, neue Liste
  `anlass_zaehlt_als_lead`), `scanner/report.py` (`urteil_klartext`),
  `scanner/excel.py` (Farbe, Übersichtskacheln, Legende). Ergänzt ADR-0023 und ADR-0012,
  ändert keine Bewertungslogik und keinen Prompt.

## Kontext

**Im Klartext: Bisher musste ein Fund zwei Dinge gleichzeitig zeigen, um als Kandidat zu gelten —
dass etwas passiert ist UND dass die Führung dabei etwas für die Belegschaft vorhat. Wo das zweite
fehlte, rutschte der Fall so weit nach unten, dass ihn niemand mehr las. Ab jetzt reicht das erste
für eine eigene, sichtbare Stufe.**

Gemessen am Lauf vom 10.08.2026: Von 82 Kandidaten trugen **78 das Urteil `kein_zielsignal`**.
Darunter waren keine Restposten, sondern **17 Führungswechsel, 9 Fusionen und 8 Reorganisationen** —
also genau die Ereignisse, die der Auftraggeber in Abschnitt 5.2 seiner Spezifikation als
Eingangssignale für Agent 2 aufzählt. Sie landeten alle im Bereich Score 0,07 bis 0,10, während die
vier belegten Fälle bei 0,27 bis 0,44 standen.

Zwei Ursachen wirkten zusammen, beide unbeabsichtigt:

1. In `kategorie_grundwert` fehlte ein Schlüssel für die Kategorie `keine`. `scanner/report.py`
   liest ihn mit `.get(kategorie, 0.0)` und fiel deshalb still auf null zurück — jeder Fund ohne
   Kulturbeleg verlor seine **Dringlichkeit vollständig**. Ein Führungswechsel von gestern stand
   damit gleichauf mit einem drei Wochen alten.
2. Der Kernkriterium-Faktor von 0,25 multiplizierte das Ergebnis noch einmal auf ein Viertel.

Das Zusammenspiel machte aus der Rangfolge, die ADR-0023 ausdrücklich statt eines Tors einführen
wollte, praktisch wieder ein Tor — nur ohne die Ehrlichkeit eines solchen. Verstärkt wurde der
Eindruck durch die Beschriftung: Alle 78 trugen dieselbe graue Zeile „Ereignis ohne Menschen-Bezug",
die einen Führungswechsel bei einem passenden Mittelständler genauso aussehen ließ wie eine
Messeankündigung.

Auslöser der Entscheidung ist der Ansage vom 10.08.2026: *„das mit dem Kultur und Führung
nicht so streng — es muss nicht beides passieren damit es als Lead zählt."*

## Entscheidung

1. **Das Kernkriterium selbst bleibt unangetastet.** Der Bewertungs-Prompt (`prompts/classify_v1.md`)
   wird nicht geändert, das Urteil `zielsignal` bleibt exakt so streng wie zuvor. Damit bleibt die
   gegenüber dem Kunden versprochene Trefferquote auf ANBAHNUNG (ADR-0010) messbar und die
   Begründungstexte behalten ihre Schärfe. Geändert wird ausschließlich, wie ein bereits gefälltes
   Urteil gewichtet und benannt wird.

2. **Neue Liste `anlass_zaehlt_als_lead` in `config/scoring.yaml`**, mit fünf Anlassarten:
   `fuehrungswechsel`, `fusion`, `reorganisation`, `stellenanzeige`, `tarifvertrag`. Wer einen
   davon trägt, ist ein eigenständiger Lead, auch ohne belegten Kulturanspruch.

3. **`kategorie_grundwert.keine: 0.5`** ergänzt. Ein strukturelles Ereignis hat einen eigenen
   Handlungsdruck; der halbe Wert gegenüber ANBAHNUNG hält den Abstand zum belegten Fall. Als
   Nebeneffekt wirkt für diese Fälle erstmals der Zeitverfall — frisch schlägt alt.

4. **`kernkriterium_faktor.kein_zielsignal` von 0,25 auf 0,6** angehoben.

5. **`anlassart_faktor` für `sonstiges` und `keine` von 0,75 auf 0,4** gesenkt. Das ist die
   Kehrseite: Diese beiden sind keine benannten Anlässe, sondern Auffangbecken, und trugen 45 der
   82 Kandidaten. Ohne diese Senkung hätte die Lockerung vor allem Restposten nach oben gespült.

6. **Eigene Beschriftung und Farbe:** „Anlass, Kulturbeleg fehlt" in Hellblau statt der grauen
   Sammelzeile. Die Übersicht zeigt statt einer unscharfen Kachel („davon passend zum Kriterium",
   die auch die unsicheren Fälle mitzählte) **zwei getrennte Zahlen**: „Kriterium belegt" und
   „Anlass, Beleg fehlt".

## Konsequenzen

**Was besser wird.** Der Bericht zeigt drei unterscheidbare Stufen statt zwei Extreme. Nachgerechnet
an denselben 82 Kandidaten bleiben die belegten Fälle auf den Plätzen eins bis vier; echte Anlässe
steigen von rund 0,10 auf rund 0,25 und ordnen sich untereinander erstmals nach Frische und
Anlassart. der Vertrieb bekommt damit Fälle zu sehen, bei denen der Kulturteil schlicht nicht
in der Pressemeldung stand — was nach den Messungen vom 09.08.2026 der Normalfall ist, weil Presse
Ereignisse berichtet und keine Absichten.

**Was schlechter wird, offen benannt.** Die Kandidatenliste enthält jetzt mehr Fälle, bei denen sich
im Gespräch herausstellen kann, dass gar kein Bedarf an Organisations-Coaching besteht. Das ist ein
bewusster Tausch: mehr Vorauswahl-Arbeit beim Menschen gegen weniger übersehene Anlässe. der
Erfolgsmetrik „Falsch-positiv-Rate je Agent" (Abschnitt 12) wird dadurch steigen — sie muss künftig
getrennt je Stufe ausgewiesen werden, sonst vergleicht sie Ungleiches.

**Verhältnis zur Kundenspezifikation.** Abschnitt 1.1 verlangt den Kulturanspruch für ein
*Zielsignal* — das bleibt erfüllt. Der Abgrenzungshinweis in Abschnitt 5.2 sagt, reine Kosten- oder
Strukturmaßnahmen flössen „entsprechend **niedriger** in das Scoring ein". Niedriger, nicht heraus:
Genau das leistet diese Entscheidung, und der bisherige Zustand tat es nachweislich nicht.
**Trotzdem ist das eine Abweichung, die der Auftraggeber vorgelegt werden muss** — er hat das Kriterium als
Kern seiner Wertschöpfung beschrieben, und die Frage, ob ein Führungswechsel ohne Kulturhinweis für
ihn ein Lead ist, kann nur er beantworten. Sie gehört zu den offenen Kundenfragen.

**Alle Zahlen bleiben ungeeicht** (ADR-0012). Sie stammen aus einer Nachrechnung an einem einzigen
Lauf, nicht aus Vertriebsergebnissen. Sobald Rückmeldungen über `scanner vertrieb` vorliegen, sind
sie der erste Kandidat für eine Korrektur.

**Rücknahme.** Vier Zahlen in `config/scoring.yaml` zurücksetzen (0.0 beziehungsweise Schlüssel
entfernen, 0.25, 0.75, 0.75) und die Liste `anlass_zaehlt_als_lead` leeren — dann verhält sich der
Bericht wieder wie vorher, ohne Codeänderung.
