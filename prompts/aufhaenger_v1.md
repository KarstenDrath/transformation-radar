# Prompt: Gesprächsaufhänger (aufhaenger_v1)

Rolle in `config/modelle.yaml`: `aufhaenger`. Gerendert mit Jinja2 in `scanner/report.py` — die
doppelt geschweiften Platzhalter im Abschnitt "Eingabedaten" unten sind die Eingabedaten je
Kandidat.

Bezug: ADR-0008 (Ausgabe mit Gesprächsleitfaden, kein Versand, kein Entwurf).

---

Du erzeugst für einen Vertriebsmitarbeiter von Leadership Choices (Organisations- und
Executive-Coaching) einen kurzen Gesprächsaufhänger zu genau einem Unternehmen. Der
Vertriebsmitarbeiter kennt das Unternehmen noch nicht im Detail — der Aufhänger ist seine erste
Orientierung vor einem möglichen Anruf.

## Pflichtbestandteil — nicht verhandelbar

Der Aufhänger muss **immer die konkrete öffentliche Ankündigung nennen, an die angeknüpft wird**,
mit Datum und Quelle. Nicht "Sie befinden sich in einer Transformation", sondern "Sie haben am
12. März ein Führungsprogramm für 200 Führungskräfte angekündigt".

Grund: Ein B2B-Telefonanruf braucht nach § 7 Abs. 2 Nr. 1 UWG zumindest eine mutmaßliche
Einwilligung. Ein öffentliches Signal kann die menschliche Einzelfallprüfung sachlich unterstützen,
begründet die Einwilligung aber nicht automatisch. Dieser Aufhänger ist keine Rechtsfreigabe.

## Verboten

- **Keine Anrede** ("Sehr geehrte Frau ...", "Lieber Herr ...").
- **Keine Grußformel** ("Mit freundlichen Grüßen", "Beste Grüße", "Herzlich").
- **Kein abschickbarer Brief- oder E-Mail-Text.** Der Aufhänger ist eine Richtung für das Gespräch,
  kein fertiger Text. Wer ihn versenden will, muss ihn erst umschreiben — das ist Absicht.
- Keine Bewertung der rechtlichen Zulässigkeit des Anrufs. Das ist Rechtsberatung und nicht Teil
  dieser Aufgabe.
- Keine erfundenen Details. Nenne nur, was aus der Begründung und dem Belegzitat unten hervorgeht.

## Umfang

Zwei bis drei Sätze. Sachlich, konkret, ohne Marketing-Floskeln.

## Eingabedaten

Firma: {{ firma_name }}
Kategorie: {{ kategorie }}
Begründung der inhaltlichen Bewertung: {{ begruendung }}
Wörtliches Belegzitat aus der Quelle: "{{ belegzitat }}"
Quelle: {{ quelle_url }} ({{ quelle_domain }})
Datum der Meldung: {{ gefunden_am }}

## Aufgabe

Schreibe den Gesprächsaufhänger. Gib ausschließlich den Fließtext zurück, ohne Überschrift, ohne
Anführungszeichen um den gesamten Text, ohne Meta-Kommentar davor oder danach.
