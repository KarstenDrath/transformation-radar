# Offline-Evaluation

Das Eval misst bereits erzeugte Vorhersagen gegen menschlich gelabelte Fälle. Es ruft kein Modell
und kein Netzwerk auf. Reale Kundenfälle, Quelltexte und personenbezogene Daten gehören nicht ins
Repository.

## Eingaben

Beide Eingaben dürfen CSV oder JSONL sein. Die Fall-ID muss dauerhaft stabil und in beiden Dateien
identisch sein.

`faelle.csv`:

```csv
case_id,expected_label,accepted
synthetic-001,ANBAHNUNG,true
synthetic-002,KEIN_ZIELSIGNAL,false
synthetic-003,,
```

- `expected_label`: menschliches Ground-Truth-Label; leer bedeutet noch nicht geprüft.
- `accepted`: optionale menschliche Annahme des Kandidaten. Nur vollständige Angaben erlauben die
  Berechnung der Kosten je akzeptiertem Kandidaten.

`vorhersagen.jsonl`:

```jsonl
{"case_id":"synthetic-001","predicted_label":"ANBAHNUNG","score":0.91,"cost_usd":0.03}
{"case_id":"synthetic-002","predicted_label":"ANBAHNUNG","score":0.63,"cost_usd":0.02}
{"case_id":"synthetic-003","predicted_label":"KEIN_ZIELSIGNAL","score":0.11,"cost_usd":0.01}
```

- `score`: höher bedeutet relevanter; für Precision@K muss jeder ausgewertete Fall einen Score
  besitzen.
- `cost_usd`: gesamte diesem Fall zurechenbare Modell- und Toolkosten. Teilkosten werden nicht als
  vollständige Kostenkennzahl ausgegeben.

Die Beispiele sind rein synthetisch und keine Abnahmefälle.

## Lauf

```bash
uv run eval/run_eval.py \
  --cases /sicherer/pfad/faelle.csv \
  --predictions /sicherer/pfad/vorhersagen.jsonl \
  --output /sicherer/pfad/ergebnis.json \
  --prompt-version <pruefsumme> \
  --model-id <modellkennung>
```

Ohne `--output` erscheint das JSON auf stdout. Identische Eingaben und Argumente erzeugen
identische JSON-Ausgaben; bewusst gibt es keinen automatisch wechselnden Zeitstempel.

## Messung und Split

- Die Zuordnung zu `development` oder `holdout` wird aus Seed, Ground-Truth-Label und Fall-ID
  gehasht. Sie ist von Reihenfolge und neu hinzukommenden, anderen Fällen unabhängig.
- Der Hash-Schwellenwert wird innerhalb jedes Labels angewendet. Der Split ist damit stratifiziert
  in Erwartung, erzwingt bei sehr kleinen Klassen aber absichtlich keine beweglichen Mindestmengen.
- Ausgegeben werden Precision, Recall und F1 je Label, Makromittel, Accuracy, Konfusionsmatrix,
  Precision@K mit Wilson-95%-Intervall und optional Kosten je akzeptiertem Kandidaten.
- Werte mit weniger als 50 Fällen sind als `pilot_value` markiert. Kleine Holdouts können zufällig
  leer sein und dürfen dann nicht als Qualitätsnachweis interpretiert werden.
- Fehlende Vorhersagen für gelabelte Fälle führen zu einem harten Fehler, statt die Messung
  unbemerkt zu schönen.

## Datenbankgrenze

Die bestehende Tabelle `evals` speichert Ground Truth je `finding_id`, aber keine versionierten
Eval-Läufe oder Vorhersagen. Dieses Werkzeug schreibt deshalb ausschließlich JSON. Für dauerhafte
DB-Historie braucht es additive Tabellen für Läufe und Einzelvorhersagen; die bestehende
Ground-Truth-Tabelle darf nicht dafür überladen werden.
