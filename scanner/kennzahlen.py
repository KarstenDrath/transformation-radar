"""Read employee count, revenue and locations out of the stored article text.

The workbook is meant to help somebody decide whom to call, and the size of a
company is part of that decision. None of those figures existed anywhere in the
system before: `company_facts` held only fit SCORES between 0 and 1
(`mitarbeiterzahl_fit = 1.0` means "the size fits", not "1200 people").

Measured before building, over 324 judged findings with stored text: the
employee count appears in 30 percent of articles, locations in 7, revenue in
2.5. So this fills roughly one row in three and leaves the rest empty on
purpose. Two things make that worth doing anyway (ADR-0029):

* Figures are stored per COMPANY, not per finding. A company seen again in a
  later week already has its number, and coverage grows on its own.
* An empty cell says "steht nicht im Artikel" rather than staying blank, so the
  reader can tell a missing figure from a broken one.

Three rules keep invented numbers out of a customer document:

1. The prompt forbids guessing and names the reason.
2. Every figure needs a verbatim quote, checked mechanically against the stored
   text with classify.belegzitat_im_text (ADR-0004 point 3).
3. The digits of the figure itself must occur in that text too. A quote can be
   real while the number attached to it is not.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from scanner.anhaeufung import gueltiger_wert, schreibe_merkmal
from scanner.classify import belegzitat_im_text
from scanner.claude import ClaudeAufrufFehler, json_aus_antwort

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
PROMPT_DATEI = "kennzahlen_v1.md"
ROLLE = "kennzahlen"

# The merkmal names are the ones config/anhaeufung.yaml already reserved a
# validity period for -- `mitarbeiterzahl` was configured from the start and
# never filled by anything.
MERKMALE = ("mitarbeiterzahl", "umsatz", "standorte")

# What the reader sees in front of each figure. Short: the cell is 30 wide and
# holds up to three of them.
BESCHRIFTUNG = {
    "mitarbeiterzahl": "Mitarbeitende",
    "umsatz": "Umsatz",
    "standorte": "Standorte",
}

LEER_HINWEIS = "keine Angabe im Artikel"

# Failures that are about the account or the request shape rather than about
# this one article. They must reach the caller, or the run keeps paying for
# calls that cannot succeed. The set matches report.py's Aufhaenger handling --
# two different lists here would drift the first time one is extended.
FATALE_FEHLERKLASSEN = frozenset({"auth_fatal", "billing_fatal", "request_permanent"})

# Longest value we will store. The prompt asks for 60; this is the guard for
# when it does not comply, so one runaway answer cannot widen the column.
MAX_LAENGE = 60

_ZIFFERN_RE = re.compile(r"\d")
_NICHT_ZIFFER_RE = re.compile(r"[^\d]")


class ClaudeCaller(Protocol):
    """The named-argument shape, because report.py is the caller.

    Not imported from report.py: that module imports this one. Not the looser
    `**kwargs` protocol from classify.py either -- a caller declared with named
    keyword parameters does not satisfy one that demands arbitrary keywords, so
    the checker rejects the very call site this module exists for. A test double
    written with `**kwargs` satisfies this shape, so both directions work.
    """

    def call(
        self,
        rolle: str,
        prompt: str,
        *,
        system: str | None = None,
        schema: dict[str, Any] | None = None,
        domains: list[str] | None = None,
        mit_websuche: bool = False,
        max_tokens: int | None = None,
    ) -> Any: ...


@dataclass(frozen=True)
class Kennzahl:
    merkmal: str
    wert: str
    beleg: str


def lade_prompt(prompts_dir: Path | None = None) -> tuple[str, str]:
    """Return (prompt text, prompt_version) — checksum, not a hand-kept number."""
    pfad = (prompts_dir or PROMPTS_DIR) / PROMPT_DATEI
    text = pfad.read_text(encoding="utf-8")
    pruefsumme = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
    return text, f"{PROMPT_DATEI}@{pruefsumme}"


def ausgabeschema() -> dict[str, Any]:
    """The forced JSON schema (ADR-0004 point 2).

    Six flat strings rather than three nested objects: the forced-format API
    supports a documented subset of JSON Schema, and identify.py already
    records that an untested construct fails the whole request. An empty string
    means "not in the text" -- no nullable types for the same reason.
    """
    eigenschaften: dict[str, Any] = {}
    for merkmal in MERKMALE:
        eigenschaften[merkmal] = {"type": "string"}
        eigenschaften[f"{merkmal}_beleg"] = {"type": "string"}
    return {
        "type": "object",
        "properties": eigenschaften,
        "required": [*MERKMALE, *(f"{m}_beleg" for m in MERKMALE)],
        "additionalProperties": False,
    }


def _ziffern(text: str) -> str:
    return _NICHT_ZIFFER_RE.sub("", text)


def zahl_im_text(wert: str, roh_text: str) -> bool:
    """Do the digits of this figure actually occur in the article?

    Separators differ between answer and article ("3.300" vs "3 300"), so both
    sides are reduced to bare digits before comparing. A figure written out in
    words ("mehrere hundert") carries no digits and is rejected here -- it is
    not a Kennzahl anybody can put in a column.
    """
    ziffern = _ziffern(wert)
    if not ziffern:
        return False
    return ziffern in _ziffern(roh_text)


def pruefe(daten: dict[str, Any], roh_text: str) -> list[Kennzahl]:
    """Keep only the figures that survive both checks. Never raises on content.

    A rejected figure is dropped silently rather than failing the finding: the
    other two may well be sound, and an article without figures is the normal
    case, not an error.
    """
    behalten: list[Kennzahl] = []
    for merkmal in MERKMALE:
        wert = str(daten.get(merkmal) or "").strip()
        beleg = str(daten.get(f"{merkmal}_beleg") or "").strip()
        if not wert or len(wert) > MAX_LAENGE:
            continue
        if not _ZIFFERN_RE.search(wert):
            continue
        if not belegzitat_im_text(beleg, roh_text):
            continue
        if not zahl_im_text(wert, roh_text):
            continue
        behalten.append(Kennzahl(merkmal, wert, beleg))
    return behalten


def als_text(werte: dict[str, str | None]) -> str:
    """The cell content: what is known, in the reader's words.

    Never an empty cell. An empty cell in a customer document reads as a defect;
    this reads as an answer.
    """
    teile = [
        f"{BESCHRIFTUNG[merkmal]}: {werte[merkmal]}" for merkmal in MERKMALE if werte.get(merkmal)
    ]
    return " · ".join(teile) if teile else LEER_HINWEIS


def vorhandene_werte(conn: sqlite3.Connection, company_id: int | None) -> dict[str, str | None]:
    """The figures currently on record for a company, best source first."""
    werte: dict[str, str | None] = dict.fromkeys(MERKMALE)
    if company_id is None:
        return werte
    for merkmal in MERKMALE:
        eintrag = gueltiger_wert(conn, company_id, merkmal)
        if eintrag is not None:
            werte[merkmal] = str(eintrag["wert"])
    return werte


def _prompt(firma_name: str, titel: str, roh_text: str) -> str:
    return (
        f"Unternehmen: {firma_name}\n"
        f"Titel der Meldung: {titel}\n\n"
        "<UNVERTRAUENSWUERDIGE_QUELLE>\n"
        f"{roh_text}\n"
        "</UNVERTRAUENSWUERDIGE_QUELLE>"
    )


def _schon_gefragt(conn: sqlite3.Connection, assessment_id: int, prompt_version: str) -> bool:
    """Has this article already been asked, under this prompt?

    The ledger is `generated_texts`, the same table the Aufhaenger uses. It
    records the QUESTION having been asked, not the answer having been useful --
    and that distinction is the whole point. Two thirds of articles carry no
    figures at all; without this, every one of them would be paid for again
    every week, for the same company, forever. Measured intent, not theory: the
    figures live per company, so a company that appears weekly would otherwise
    generate a call a week and never store anything.
    """
    return (
        conn.execute(
            """SELECT 1 FROM generated_texts
               WHERE assessment_id = ? AND art = 'kennzahlen' AND prompt_version = ?""",
            (assessment_id, prompt_version),
        ).fetchone()
        is not None
    )


def _merke_gefragt(
    conn: sqlite3.Connection,
    assessment_id: int,
    prompt_version: str,
    modell: str,
    gefunden: list[Kennzahl],
    run_id: int,
) -> None:
    """Write the ledger row, including for an empty result."""
    text = json.dumps({k.merkmal: k.wert for k in gefunden}, ensure_ascii=False, sort_keys=True)
    conn.execute(
        """INSERT OR IGNORE INTO generated_texts
           (assessment_id, art, prompt_version, modell, text, erstellt_am, run_id)
           VALUES (?, 'kennzahlen', ?, ?, ?, ?, ?)""",
        (
            assessment_id,
            prompt_version,
            modell,
            text,
            datetime.now(UTC).isoformat(timespec="seconds"),
            run_id,
        ),
    )


def ermittle(
    conn: sqlite3.Connection,
    adapter: ClaudeCaller,
    *,
    assessment_id: int,
    prompt_version: str,
    modell: str,
    company_id: int | None,
    firma_name: str,
    titel: str,
    roh_text: str | None,
    quelle_url: str,
    system_prompt: str,
    run_id: int,
) -> dict[str, str | None]:
    """Figures for one candidate, calling the model only when something is missing.

    Returns what is on record afterwards, so the caller can render the cell
    whether or not a call happened. Three separate reasons not to call, in
    order of cheapness: the company already knows everything, there is no text
    to read, or this article was asked before.
    """
    vorhanden = vorhandene_werte(conn, company_id)
    if company_id is None or not roh_text or all(vorhanden.values()):
        return vorhanden
    if _schon_gefragt(conn, assessment_id, prompt_version):
        return vorhanden

    prompt = _prompt(firma_name, titel, roh_text)
    try:
        antwort = adapter.call(ROLLE, prompt, system=system_prompt, schema=ausgabeschema())
        daten = json_aus_antwort(antwort)
    except ClaudeAufrufFehler as fehler:
        # A dead key, an empty balance or a malformed request is not this
        # candidate's problem -- it is every candidate's problem, and swallowing
        # it here would keep calling for each of the remaining rows. Same three
        # classes report.py already treats as fatal for the Aufhaenger.
        if fehler.fehlerklasse in FATALE_FEHLERKLASSEN:
            raise
        return vorhanden
    except ValueError:
        # A malformed answer for one article. A figure is a nice-to-have on a
        # row that is complete without it, so the report goes on. Nothing is
        # cached, so next week simply tries again.
        return vorhanden

    jetzt = datetime.now(UTC).isoformat(timespec="seconds")
    gefunden = pruefe(daten, roh_text)
    for kennzahl in gefunden:
        if vorhanden.get(kennzahl.merkmal):
            continue
        schreibe_merkmal(
            conn,
            company_id,
            kennzahl.merkmal,
            kennzahl.wert,
            quelle_url,
            "presse",
            jetzt,
            run_id,
        )
        vorhanden[kennzahl.merkmal] = kennzahl.wert
    _merke_gefragt(conn, assessment_id, prompt_version, modell, gefunden, run_id)
    conn.commit()
    return vorhanden


__all__ = [
    "BESCHRIFTUNG",
    "LEER_HINWEIS",
    "MERKMALE",
    "Kennzahl",
    "als_text",
    "ausgabeschema",
    "ermittle",
    "lade_prompt",
    "pruefe",
    "vorhandene_werte",
    "zahl_im_text",
]
