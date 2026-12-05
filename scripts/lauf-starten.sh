#!/usr/bin/env bash
# Dasselbe wie lauf-starten.ps1, fuer macOS und Linux.
#
# Ein Lauf dauert zwanzig Minuten bis zwei Stunden. Befehle aus Claude Code
# heraus werden nach spaetestens zehn Minuten abgeschnitten. Deshalb gehoert
# der Lauf in ein eigenes Fenster, das unabhaengig weiterlaeuft.
#
# Aufruf:  open -a Terminal scripts/lauf-starten.sh    (macOS)
#          bash scripts/lauf-starten.sh                (direkt)
set -uo pipefail

PROJEKT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJEKT"

echo
echo "====================================================="
echo " Transformations-Radar - Wochenlauf"
echo "====================================================="
echo
echo " Ordner:  $PROJEKT"
echo " Start:   $(date '+%H:%M:%S')"
echo
echo " Der Lauf dauert je nach Menge 20 Minuten bis 2 Stunden."
echo " Dieses Fenster kann im Hintergrund stehen bleiben."
echo " Abbrechen jederzeit mit Strg+C - es geht nichts verloren."
echo
echo "-----------------------------------------------------"
echo

# Ohne Zugang laeuft das Sammeln durch und die Bewertung scheitert erst nach
# Minuten. Lieber sofort und verstaendlich abbrechen.
if [ -z "${ANTHROPIC_API_KEY:-}" ] && ! security find-generic-password -s "anthropic-transformation-scanner" >/dev/null 2>&1; then
  echo " ABBRUCH: Es ist kein Zugang hinterlegt."
  echo
  echo " Weder ANTHROPIC_API_KEY noch ein Keychain-Eintrag gefunden."
  echo
  read -r -p " Eingabetaste zum Schliessen"
  exit 1
fi

uv run scanner run
ERFOLG=$?

echo
echo "-----------------------------------------------------"
echo " Ende:    $(date '+%H:%M:%S')"
echo

# Der Ordner steht in config/lauf.yaml (berichte_ordner); das Programm loest ihn auf.
ORDNER=$(uv run python -c "from scanner.report import berichte_ordner; print(berichte_ordner())" 2>/dev/null | tail -1)
[ -n "$ORDNER" ] || ORDNER=berichte
BERICHT=$(ls -t "$ORDNER"/*.xlsx 2>/dev/null | grep -v '/~\$' | head -1)

if [ "$ERFOLG" -eq 0 ] && [ -n "$BERICHT" ]; then
  echo " Bericht: $BERICHT"
  echo " Wird jetzt geoeffnet."
  open "$BERICHT" 2>/dev/null || xdg-open "$BERICHT" 2>/dev/null || true
elif [ "$ERFOLG" -eq 0 ]; then
  echo " Der Lauf ist durchgelaufen, aber es ist keine Arbeitsmappe entstanden."
else
  echo " Der Lauf wurde nicht sauber beendet."
  echo
  echo " Die Meldungen oben sagen, woran es lag. Es ist nichts verloren und"
  echo " nichts doppelt bezahlt."
  echo
  echo " Wurde der Lauf erst in der Bewertung unterbrochen, ist der guenstigste"
  echo " Weg NICHT die Wiederaufnahme, sondern:  uv run scanner report"
fi

echo
read -r -p " Eingabetaste zum Schliessen"
