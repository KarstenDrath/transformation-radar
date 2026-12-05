"""The fixed reason list behind the "Grund" column (ADR-0036).

A decision says *that* a case was rejected; the reason says *why*. Only the
second can be counted: free text in "Ihre Notiz" names the same reason in a
dozen spellings ("Umfirmierung", "nur Registereintrag", "Registereintrag"),
and no rule can be tuned against that without reading every note by hand.

The list lives in config/ablehnungsgruende.yaml. The database stores the
stable `schluessel`, the workbook shows the readable `text`; renaming a reason
therefore never orphans what was recorded under its old wording.

No model call, no network access, no cost.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from scanner.claude import KonfigurationsFehler, lade_yaml

KONFIG_DATEI = "ablehnungsgruende.yaml"

# Excel refuses a list validation whose comma-joined values exceed 255
# characters. Failing at load time names the config file; failing in Excel
# produces a workbook that opens with a repair prompt and no drop-down.
MAX_ZEICHEN_AUSWAHL = 250


@dataclass(frozen=True)
class Grund:
    schluessel: str
    text: str
    aktiv: bool = True
    # Whether the reason describes the company rather than the one article
    # (ADR-0037): a company that is too small stays too small when the next
    # article about it arrives, an article without an occasion says nothing
    # about the next one.
    gilt_fuer_firma: bool = False


def lade_gruende(config_dir: Path | None = None) -> tuple[Grund, ...]:
    """All reasons in config order, inactive ones included (they stay readable)."""
    daten = lade_yaml(KONFIG_DATEI, config_dir)
    eintraege = daten.get("gruende")
    if not isinstance(eintraege, list) or not eintraege:
        raise KonfigurationsFehler(f"{KONFIG_DATEI}: Liste 'gruende' fehlt oder ist leer.")

    gruende: list[Grund] = []
    for eintrag in eintraege:
        if not isinstance(eintrag, dict):
            raise KonfigurationsFehler(f"{KONFIG_DATEI}: Eintrag ist kein Objekt: {eintrag!r}")
        schluessel = str(eintrag.get("schluessel") or "").strip()
        text = str(eintrag.get("text") or "").strip()
        if not schluessel or not text:
            raise KonfigurationsFehler(
                f"{KONFIG_DATEI}: Jeder Grund braucht 'schluessel' und 'text': {eintrag!r}"
            )
        if "," in text:
            # The comma separates values in an Excel list validation.
            raise KonfigurationsFehler(f"{KONFIG_DATEI}: Kein Komma im Text erlaubt: {text!r}")
        gruende.append(
            Grund(
                schluessel,
                text,
                bool(eintrag.get("aktiv", True)),
                bool(eintrag.get("gilt_fuer_firma", False)),
            )
        )

    for feld in ("schluessel", "text"):
        werte = [getattr(g, feld) for g in gruende]
        doppelt = {w for w in werte if werte.count(w) > 1}
        if doppelt:
            raise KonfigurationsFehler(f"{KONFIG_DATEI}: '{feld}' doppelt: {sorted(doppelt)}")

    laenge = len(",".join(g.text for g in gruende if g.aktiv))
    if laenge > MAX_ZEICHEN_AUSWAHL:
        raise KonfigurationsFehler(
            f"{KONFIG_DATEI}: Die aktiven Texte ergeben {laenge} Zeichen, Excel erlaubt "
            f"im Auswahlmenü höchstens {MAX_ZEICHEN_AUSWAHL}. Texte kürzen."
        )
    return tuple(gruende)


def auswahl(gruende: tuple[Grund, ...]) -> list[str]:
    """The texts offered in the drop-down: active reasons only."""
    return [g.text for g in gruende if g.aktiv]


def als_text(schluessel: str, gruende: tuple[Grund, ...]) -> str:
    """Stored key -> readable text. An unknown key is shown as it is, not hidden."""
    for g in gruende:
        if g.schluessel == schluessel:
            return g.text
    return schluessel


def als_schluessel(text: str, gruende: tuple[Grund, ...]) -> str | None:
    """Cell text -> key, or None if the text is not on the list.

    Case and surrounding spaces are ignored, because a reason typed by hand
    instead of picked from the menu is still the same reason. Inactive reasons
    are accepted: a workbook written before the reason was retired still says
    what was meant.
    """
    gesucht = text.strip().casefold()
    for g in gruende:
        if gesucht in (g.text.casefold(), g.schluessel.casefold()):
            return g.schluessel
    return None


def aktueller_grund(conn: sqlite3.Connection, finding_id: int) -> str:
    """The key currently recorded for a finding, or "" for none or cleared."""
    zeile = conn.execute(
        "SELECT grund FROM review_gruende WHERE finding_id = ? ORDER BY id DESC LIMIT 1",
        (finding_id,),
    ).fetchone()
    return str(zeile[0]) if zeile is not None else ""


def grund_speichern(
    conn: sqlite3.Connection,
    finding_id: int,
    schluessel: str,
    erfasst_von: str,
    *,
    run_id: int | None = None,
) -> None:
    """Append one reason. An empty key is valid: it means "cleared".

    Deliberately a table of its own rather than a new `review_decisions` row.
    A reason can be picked or corrected after the decision was carried over;
    recording that as another decision would count the same rejection twice in
    the data the score weights are calibrated against (ADR-0012).
    """
    conn.execute(
        """INSERT INTO review_gruende (finding_id, grund, erfasst_von, erfasst_am, run_id)
           VALUES (?, ?, ?, ?, ?)""",
        (
            finding_id,
            schluessel,
            erfasst_von,
            datetime.now(UTC).isoformat(timespec="seconds"),
            run_id,
        ),
    )
    conn.commit()


__all__ = [
    "Grund",
    "aktueller_grund",
    "als_schluessel",
    "als_text",
    "auswahl",
    "grund_speichern",
    "lade_gruende",
]
