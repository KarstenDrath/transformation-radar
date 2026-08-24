---
name: quelle-pruefen
description: Eine neue Quelle für den Scanner prüfen und eintragen — oder begründet ablehnen. Nutze diesen Ablauf, sobald jemand eine Website, ein Magazin, einen Newsletter oder einen Feed als neue Quelle vorschlägt ("können wir X noch dazunehmen", "prüf mal diese Seite", "trag brandeins ein", "warum ist Y nicht dabei"). Auch bei der Frage, ob eine bestehende Quelle noch zulässig ist.
---

# Eine Quelle prüfen und eintragen

**Der Kern in einem Satz: Eine Quelle hinzuzufügen ist keine Texteingabe, sondern eine
Rechtsentscheidung — und sie kann Nein lauten.**

Von drei Wunschquellen des Auftraggebers waren am 23.08.2026 zwei rechtlich gesperrt. Bei
einer nachträglichen Prüfung der bestehenden Liste trugen fünf **aktive** Quellen einen
Nutzungsvorbehalt, den vorher niemand bemerkt hatte. Wer hier nur eine Adresse einträgt,
trägt ein Risiko ein, das der Betreiber verantwortet.

**Niemals eine Quelle aktiv schalten, ohne die Schritte 1 bis 4 durchlaufen zu haben.**
Auch nicht, wenn ausdrücklich darum gebeten wird. Dann stattdessen den Befund zeigen und
die Entscheidung dem Menschen überlassen.

---

## Schritt 1 — Den Eintrag anlegen, aber ausgeschaltet

`config/domains.yaml`, neuer Block am passenden Abschnitt. **`aktiv: false`** — so nimmt
kein Lauf die Quelle, während geprüft wird.

```yaml
  - id: beispiel.de
    domain: beispiel.de
    aktiv: false
    modus: web_search        # wird in Schritt 3 bestimmt
    saeule: presse           # presse | stellen | tarif | register
    zugang_geprueft_am: JJJJ-MM-TT
    name: Klarname des Mediums
    typ: wirtschaft
    zugang: frei             # frei | teilweise_frei
    beleg: https://…         # ein Artikel, den du wirklich abgerufen hast
    begruendung: >-
      Warum diese Quelle zum Kernkriterium passt: Führung, Zusammenarbeit,
      Mitarbeitererleben, Kulturwandel im deutschen Mittelstand.
```

Nur `domain` eintragen, niemals eine vollständige Adresse mit `https://` oder Pfad — die
Websuche nimmt ausschließlich einen kleingeschriebenen Hostnamen.

## Schritt 2 — Die Rechtslage prüfen

```bash
uv run python scripts/pruefe_quellenrecht.py
```

Das Werkzeug liest jetzt auch den neuen Eintrag. Es prüft robots.txt, Impressum und AGB und
schreibt einen Bericht nach `berichte/quellenrecht-<datum>.json`. Es kostet nichts und
urteilt nicht — es zeigt nur, was dort steht.

**Drei Dinge im Ergebnis entscheiden:**

| Befund | Bedeutung |
|---|---|
| `User-agent: ClaudeBot` mit `Disallow: /` | **Absage.** Der Betreiber sperrt maschinelles Lesen ausdrücklich |
| Ein Nutzungsvorbehalt nach § 44b UrhG **in der robots.txt** | **Absage.** Maschinenlesbar erklärt, damit wirksam |
| Derselbe Vorbehalt nur als Fließtext in Impressum oder AGB | **Grenzfall, siehe unten** |

**Der Grenzfall, und warum er einer ist:** Nach dem Urteil des OLG Hamburg vom 10.12.2025
(5 U 104/24) wirkt ein Vorbehalt nach § 44b Abs. 3 UrhG nur, wenn er maschinenlesbar erklärt
ist. Ein Satz im Impressum erfüllt das nach diesem Maßstab wahrscheinlich nicht. Eine
AGB-Klausel ist etwas anderes als ein Urheberrechts-Vorbehalt: Sie bindet nur, wenn ein
Vertrag zustande kam, und bei einer frei zugänglichen Seite ohne Anmeldung fehlt der
Vertragsschluss.

**Das ist eine Abwägung, keine Rechnung. Sie gehört dem Betreiber, nicht dir.** Lege den
Wortlaut vor, nenne beide Lesarten, und frage. Trage das Ergebnis samt Begründung als
Kommentar in den Eintrag — beim nächsten Mal weiß dann jemand, warum so entschieden wurde.

## Schritt 3 — Die Betriebsart bestimmen

Vier Wege gibt es, an die Artikel zu kommen. Der richtige ist der, der funktioniert — das
lässt sich nur ausprobieren, nicht ansehen.

| Modus | Wann | Wie prüfen |
|---|---|---|
| `feed` | Die Seite bietet einen RSS- oder Atom-Feed | `curl -sI https://<domain>/feed` — Inhaltstyp `xml` |
| `wordpress` | Läuft auf WordPress | `curl -s "https://<domain>/wp-json/wp/v2/posts?per_page=1"` liefert JSON |
| `sitemap` | Weder noch, aber eine Sitemap ist da | `curl -sI https://<domain>/sitemap.xml` |
| `web_search` | Direktabruf scheitert, etwa an einem Schutzdienst | Letzte Wahl: Die Suche kommt durch, wo der eigene Abruf 403 bekommt |

**Ein 403 beim Direktabruf ist kein Ausschlussgrund**, sondern ein Hinweis auf `web_search`.
So wurde brand eins angebunden: Cloudflare weist jede Kennung ab, die Suche kommt durch.

**Eine harte Bezahlschranke ist dagegen ein Ausschlussgrund.** Die Suche findet dann nur die
Überschrift, und die Bewertungsstufe bekommt keinen Text — die Quelle kostet Geld und liefert
nichts. Prüfe an dem Artikel aus `beleg`, ob der Volltext ohne Anmeldung lesbar ist.

## Schritt 4 — Einschalten und beweisen, dass etwas ankommt

`aktiv: true` setzen, dann:

```bash
uv run scanner collect --dry-run
```

Der Trockenlauf prüft nur Konfiguration und Ablauf und kostet nichts. Danach ein echter
Sammellauf — **der kostet, deshalb vorher fragen**:

```bash
uv run scanner collect
```

**Beweis ist eine Zahl, keine Behauptung:** In der Ausgabe muss die neue Domain mit einer
Fundzahl über null auftauchen. Steht dort eine Null, ist die Betriebsart falsch oder die
Quelle liefert nichts Passendes — dann Schritt 3 wiederholen, nicht die Sache für erledigt
erklären.

## Schritt 5 — Was in die Antwort gehört

Immer diese vier Punkte, in dieser Reihenfolge:

1. **Was gefunden wurde** — robots.txt, Impressum, AGB, im Wortlaut wo es zählt
2. **Wie eingeordnet** — zulässig, gesperrt oder Grenzfall, mit Begründung
3. **Was getan wurde** — eingetragen und aktiv, eingetragen und aus, oder nicht eingetragen
4. **Was der Mensch entscheiden muss** — falls etwas offen ist

---

## Wenn die Antwort Nein ist

Eine Absage ist ein Ergebnis, kein Scheitern. Sie gehört als Eintrag mit `aktiv: false` in
die Datei, mit dem Wortlaut der Sperre als Kommentar und dem Datum. Sonst schlägt in einem
halben Jahr jemand dieselbe Quelle wieder vor, und die Prüfung läuft von vorn.

Wo ein Antragsweg besteht — etwa eine Adresse für Inhalte-Lizenzen im Impressum —, gehört er
in den Kommentar. Eine Absage heute ist nicht endgültig.

## Was du hier nie tust

- Eine Quelle aktiv schalten, deren robots.txt den Abrufer sperrt. **Auch nicht auf Bitten.**
- Die Kennung des Abrufers ändern, um eine Sperre zu umgehen.
- Bewertungsportale oder berufliche Netzwerke anbinden (Kununu, Glassdoor, LinkedIn, Xing) —
  deren Bedingungen untersagen maschinelles Auslesen, das ist in `CLAUDE.md` entschieden.
- Eine Quelle außerhalb Deutschlands aufnehmen. Österreich und Schweiz sind ausgeschlossen.
- Behaupten, eine Quelle liefere etwas, ohne die Fundzahl aus Schritt 4 gesehen zu haben.
