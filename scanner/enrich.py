"""Ansprechpartner ermitteln — on demand, never as part of a run.

This is the only stage that creates personal data on purpose, and the only one
a scheduled run must never trigger. Three properties carry the legal case
documented in PRIVACY.md and ADR-0007's addendum; none of them is decoration:

1. **On demand.** A name comes into existence when a human asks for it for a
   specific call, not for every candidate on a list. Art. 14 GDPR requires the
   data subject to be informed within one month of the data being obtained, or
   at first contact, whichever comes first. Storing a hundred names to call ten
   would mean writing to ninety people for no reason -- or breaching the duty
   ninety times.

2. **From the article only.** The input is the raw text already in `findings`.
   No web access, no imprint (DSK Orientierungshilfe Direktwerbung 4.2: imprint
   data is published under a legal duty, not voluntarily), no networks, no
   guessed addresses.

3. **No judgement about a person.** The model reports a name and a job title
   verbatim; whether that title counts is decided by a fixed list in
   config/leitungsfunktionen.yaml. Letting the model rule on a person's
   importance would be an assessment of that person and edges towards profiling.

Every name is checked verbatim against the stored article text before it is
written -- an unverifiable name is a hallucinated one -- and carries an absolute
deletion date. Objections are honoured through `contact_sperren` and take effect
immediately, as Art. 21(3) demands.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import unicodedata
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from scanner import loeschen
from scanner.classify import (
    ClaudeCaller,
    _item_versuch_beenden,
    _item_versuch_starten,
    belegzitat_im_text,
)
from scanner.claude import ClaudeAdapter, ClaudeAufrufFehler, json_aus_antwort, lade_yaml

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
PROMPT_DATEI = "enrich_v1.md"
ROLLE = "enrich"
STUFE = "enrich"

# Same cut as identify: a press item names its people in the opening
# paragraphs, the tail is background and boilerplate.
MAX_ZEICHEN_TEXT = 6000

# A name far beyond this is a sentence, not a name.
MAX_ZEICHEN_NAME = 120

# How many findings of one company are searched. The newest first: a name from
# a two-month-old article is more likely to be out of date than wrong.
MAX_FUNDE_JE_FIRMA = 3

# Upper bound for a single `--top N` batch. NOT a ceiling on how many names may
# exist at once -- that ceiling was removed on 16.08.2026 by decision of the
# controller, who operates the outreach and judged the volume appropriate to it.
#
# What still limits the stock is the retention period below, and that date sits
# in each row rather than being recomputed, so the limit cannot be extended
# retroactively. Objections through `contact_sperren` are unaffected and remain
# permanent.
#
# This number only keeps a single command from running away -- a mistyped
# `--top 5000` would otherwise walk the whole database in one go.
MAX_SAMMELABRUF = 500


def aufbewahrung_tage(config_dir: Path | None = None) -> int:
    """How long a retrieved name may be kept, in days.

    Read from the configuration rather than held as a constant here, because
    the deletion pass reads it from there too. Two numbers for one legal period
    is how they drift: until 16.08.2026 this module wrote 7 days while every
    customer-facing document promised 30, and the configuration value that
    looked like it governed the period was in fact read by nobody.

    The value is turned into an absolute date at the moment a name is stored
    (see `_schreibe_kontakt`), never recomputed afterwards -- otherwise raising
    this number would retroactively extend the retention of names already held.

    A period of zero is rejected instead of being interpreted. For article texts
    zero means "rule switched off"; applying that reading to personal data would
    silently store names forever, and the opposite reading would delete them the
    same day. Neither is a decision this function may take on its own.
    """
    tage = loeschen.fristen(config_dir)["ansprechpartner"]
    if tage <= 0:
        raise ValueError(
            "aufbewahrung.ansprechpartner_tage_ab_ermittlung ist 0 oder fehlt in lauf.yaml. "
            "Ohne Aufbewahrungsfrist werden keine Namen gespeichert (Art. 5 Abs. 1 lit. e DSGVO)."
        )
    return tage


class KeineFirmeGefunden(RuntimeError):
    """Raised when the requested company name matches nothing in the database."""


def lade_prompt(prompts_dir: Path | None = None) -> tuple[str, str]:
    """Return (prompt text, prompt_version) — same checksum scheme as classify."""
    pfad = (prompts_dir or PROMPTS_DIR) / PROMPT_DATEI
    text = pfad.read_text(encoding="utf-8")
    pruefsumme = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
    return text, f"{PROMPT_DATEI}@{pruefsumme}"


def ausgabeschema() -> dict[str, Any]:
    """The forced JSON schema (ADR-0004 point 2).

    No confidence field and no relevance field on purpose: both would be the
    model judging a person. See the module docstring.
    """
    return {
        "type": "object",
        "properties": {
            "personen": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "funktion_woertlich": {"type": "string"},
                        "belegzitat": {"type": "string"},
                    },
                    "required": ["name", "funktion_woertlich", "belegzitat"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["personen"],
        "additionalProperties": False,
    }


def normalisiere_name(name: str) -> str:
    """Lower-cased, transliterated, whitespace-collapsed form of a name.

    Used for the block list and for duplicate detection, never for display.

    German umlauts are EXPANDED (ü -> ue) before any accent folding, and the
    order matters: folding first turns "Jürgen" into "jurgen" while "Juergen"
    stays "juergen", so the same person written two perfectly normal ways would
    produce two different hashes -- and an objection filed under one spelling
    would not stop a lookup that returned the other. Someone who has objected
    must not have to guess our spelling.
    """
    text = name.strip().lower()
    for umlaut, ersatz in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(umlaut, ersatz)
    zerlegt = unicodedata.normalize("NFKD", text)
    ohne_akzente = "".join(z for z in zerlegt if not unicodedata.combining(z))
    return " ".join(ohne_akzente.split())


def name_hash(name: str) -> str:
    """Stable hash of a normalised name, for the block list.

    Hashed rather than stored in the clear so that honouring an objection does
    not itself create a readable register of people who objected.
    """
    return hashlib.sha256(normalisiere_name(name).encode("utf-8")).hexdigest()


def lade_leitungsfunktionen(config_dir: Path | None = None) -> tuple[list[str], list[str]]:
    """(accepted stems, excluded stems), run through the SAME normalisation as the text.

    Both sides must be normalised identically or the comparison silently fails
    on every German word: the job title becomes "geschaeftsfuehrer" while the
    configured stem stays "geschäftsführ", and nothing ever matches. Normalising
    here means the config file may be written in proper German with umlauts.
    """
    cfg = lade_yaml("leitungsfunktionen.yaml", config_dir)
    treffer = [
        normalisiere_name(str(w)) for w in cfg.get("leitungsfunktionen", []) if str(w).strip()
    ]
    ausschluss = [normalisiere_name(str(w)) for w in cfg.get("ausschluss", []) if str(w).strip()]
    return [w for w in treffer if w], [w for w in ausschluss if w]


def ist_leitungsfunktion(funktion: str, treffer: list[str], ausschluss: list[str]) -> bool:
    """Does this verbatim job title count as a leadership function?

    Exclusion wins over inclusion. "Pressesprecher und Leiter der
    Unternehmenskommunikation" contains a leadership stem but is exactly the
    role this project does not want: quoted in every article, deciding nothing.
    """
    text = normalisiere_name(funktion)
    if not text:
        return False
    if any(wort in text for wort in ausschluss):
        return False
    return any(wort in text for wort in treffer)


def _finding_prompt(fund: sqlite3.Row, firmenname: str) -> str:
    text = (fund["roh_text"] or "")[:MAX_ZEICHEN_TEXT]
    return (
        f"Unternehmen: {firmenname}\n"
        f"Titel: {fund['titel']}\n"
        f"Quelle: {fund['quelle_url']}\n\n"
        "<UNVERTRAUENSWUERDIGE_QUELLE>\n"
        f"{text}\n"
        "</UNVERTRAUENSWUERDIGE_QUELLE>"
    )


def _validiere_modellausgabe(daten: dict[str, Any]) -> None:
    """Exercise every field used by persistence before starting its transaction."""
    personen = daten["personen"]
    if not isinstance(personen, list):
        raise TypeError("personen ist keine Liste")
    for person in personen:
        for feld in ("name", "funktion_woertlich", "belegzitat"):
            if not isinstance(person[feld], str):
                raise TypeError(f"{feld} ist kein Text")


def firma_finden(conn: sqlite3.Connection, suchbegriff: str) -> sqlite3.Row:
    """Resolve a company by name, normalised name, or rank number from the report.

    A digit-only argument is treated as the rank in the last workbook, because
    that is what a reader actually has in front of them when they decide to
    call someone.
    """
    begriff = suchbegriff.strip()
    if not begriff:
        raise KeineFirmeGefunden("Kein Suchbegriff angegeben.")

    treffer = conn.execute(
        """SELECT id, name FROM companies
           WHERE name = ? COLLATE NOCASE OR name_normalisiert = ?
           ORDER BY id LIMIT 2""",
        (begriff, normalisiere_name(begriff)),
    ).fetchall()
    if not treffer:
        treffer = conn.execute(
            """SELECT id, name FROM companies
               WHERE name LIKE ? COLLATE NOCASE
               ORDER BY LENGTH(name), id LIMIT 2""",
            (f"%{begriff}%",),
        ).fetchall()

    if not treffer:
        raise KeineFirmeGefunden(
            f"Keine Firma zu '{suchbegriff}' gefunden. "
            "Schreibweise wie in der Spalte 'Unternehmen' der Excel verwenden."
        )
    if len(treffer) > 1:
        namen = ", ".join(str(z["name"]) for z in treffer)
        raise KeineFirmeGefunden(
            f"'{suchbegriff}' passt auf mehrere Firmen ({namen}). Bitte genauer angeben."
        )
    return treffer[0]


def anrufbare_kandidaten(conn: sqlite3.Connection, anzahl: int) -> list[sqlite3.Row]:
    """The top N companies worth a call, newest judgement per finding.

    Deliberately narrower than "everything in the report": only cases with a
    real occasion (a leadership change, merger, reorganisation, job ad or
    collective agreement) and a phase that says something is under way or has
    gone wrong. Findings the model filed as background observations are not
    call material, so no name is created for them -- the whole point of doing
    this on demand is that a personal record exists only where somebody
    actually intends to pick up the phone.
    """
    grenze = max(1, min(int(anzahl), MAX_SAMMELABRUF))
    return conn.execute(
        """SELECT c.id AS company_id, c.name AS firma,
                  MAX(a.kategorie) AS kategorie, MAX(a.anlassart) AS anlassart
           FROM assessments a
           JOIN findings f ON f.id = a.finding_id
           JOIN companies c ON c.id = f.company_id
           WHERE a.stufe = 'classify'
             AND a.id = (SELECT MAX(n.id) FROM assessments n
                         WHERE n.finding_id = a.finding_id AND n.stufe = 'classify')
             AND a.ergebnis IN ('zielsignal', 'kein_zielsignal')
             AND a.kategorie IN ('ANBAHNUNG', 'KRISE')
             AND a.anlassart IN ('fuehrungswechsel', 'fusion', 'reorganisation',
                                 'stellenanzeige', 'tarifvertrag', 'direkt')
           GROUP BY c.id, c.name
           ORDER BY MAX(a.konfidenz) DESC, c.id ASC
           LIMIT ?""",
        (grenze,),
    ).fetchall()


def loesche_abgelaufene(conn: sqlite3.Connection, run_id: int | None = None) -> int:
    """Delete contacts whose retention date has passed. Returns the count.

    Called at the start of every lookup rather than by a scheduled job: the
    stage has no scheduler, and a retention rule that only runs when someone
    remembers to run it is not a retention rule.

    Delegates to `loeschen`, and that is the entire point of this function
    existing at all. Until 16.08.2026 it deleted on its own -- same rows, but
    without an entry in `loeschlaeufe`. Two deletion paths of which only one is
    provable is worse than one: the log is the evidence under Art. 5(2) GDPR,
    and rows removed by the silent path simply never appeared in it.
    """
    return loeschen.loesche_abgelaufene_kontakte(conn, run_id)


def ist_gesperrt(conn: sqlite3.Connection, company_id: int, name: str) -> bool:
    """Has this person objected to being contacted at this company?"""
    zeile = conn.execute(
        "SELECT 1 FROM contact_sperren WHERE company_id = ? AND name_hash = ?",
        (company_id, name_hash(name)),
    ).fetchone()
    return zeile is not None


def sperre_setzen(
    conn: sqlite3.Connection, company_id: int, name: str, grund: str | None = None
) -> None:
    """Record an objection (Art. 21) and remove anything already stored.

    Both halves matter: without the deletion the objection would only stop
    future lookups while the existing row stayed readable, and Art. 21(3)
    requires the processing to stop, not merely to stop repeating.
    """
    conn.execute(
        """INSERT OR IGNORE INTO contact_sperren
               (company_id, name_hash, rohname_hash, grund, erfasst_am)
           VALUES (?, ?, ?, ?, ?)""",
        (
            company_id,
            name_hash(name),
            hashlib.sha256(name.strip().encode("utf-8")).hexdigest(),
            grund,
            datetime.now(UTC).isoformat(timespec="seconds"),
        ),
    )
    conn.execute(
        "DELETE FROM contacts WHERE company_id = ? AND name_normalisiert = ?",
        (company_id, normalisiere_name(name)),
    )
    conn.commit()


def kontakte_loeschen(conn: sqlite3.Connection, company_id: int) -> int:
    """Delete every contact of one company. Returns the count."""
    zeiger = conn.execute("DELETE FROM contacts WHERE company_id = ?", (company_id,))
    conn.commit()
    return zeiger.rowcount or 0


def _offene_funde(conn: sqlite3.Connection, company_id: int) -> list[sqlite3.Row]:
    """The newest findings of this company that carry usable text."""
    return conn.execute(
        """SELECT id AS finding_id, titel, quelle_url, roh_text, seite_alter
           FROM findings
           WHERE company_id = ? AND roh_text IS NOT NULL AND TRIM(roh_text) <> ''
           ORDER BY COALESCE(SUBSTR(seite_alter, 1, 10), '') DESC, id DESC
           LIMIT ?""",
        (company_id, MAX_FUNDE_JE_FIRMA),
    ).fetchall()


def _bereits_bekannt(conn: sqlite3.Connection, company_id: int) -> list[sqlite3.Row]:
    """Contacts already stored for this company and not yet expired.

    Checked BEFORE any model call. Two reasons, and the second is the important
    one: asking again costs money for an answer we already have, and every
    repeat call would write another row for the same person -- observed on
    12.08.2026, where a second lookup stored Klaus J. Rudolph twice. Duplicated
    personal data is the one kind of duplicate that is not merely untidy.
    """
    return conn.execute(
        """SELECT name, rolle, quelle_url, finding_id, ermittelt_am, loeschen_ab
           FROM contacts WHERE company_id = ?
           ORDER BY id DESC""",
        (company_id,),
    ).fetchall()


def _schreibe_kontakt(
    conn: sqlite3.Connection,
    *,
    company_id: int,
    finding_id: int,
    name: str,
    rolle: str,
    quelle_url: str,
    belegzitat: str,
    modell: str,
    prompt_version: str,
    run_id: int,
    config_dir: Path | None = None,
) -> None:
    jetzt = datetime.now(UTC)
    tage = aufbewahrung_tage(config_dir)
    # Second guard, independent of the "already known" short-circuit above: even
    # if that check is ever bypassed, the same person must not accumulate rows.
    # Replacing rather than skipping keeps the retention date honest -- the
    # newest lookup is what the period should run from.
    conn.execute(
        "DELETE FROM contacts WHERE company_id = ? AND name_normalisiert = ?",
        (company_id, normalisiere_name(name)),
    )
    conn.execute(
        """INSERT INTO contacts
               (company_id, finding_id, name, name_normalisiert, rolle, quelle_url,
                belegzitat, belegzitat_geprueft, modell, prompt_version,
                loeschen_ab, run_id, ermittelt_am)
           VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)""",
        (
            company_id,
            finding_id,
            name,
            normalisiere_name(name),
            rolle,
            quelle_url,
            belegzitat,
            modell,
            prompt_version,
            (jetzt + timedelta(days=tage)).date().isoformat(),
            run_id,
            jetzt.isoformat(timespec="seconds"),
        ),
    )
    conn.commit()


class ExcelNichtLesbar(RuntimeError):
    """Raised when the workbook cannot be used as input — with a fixable reason."""


def _juengster_bericht(berichte_dir: Path) -> Path:
    """The most recently written workbook in berichte/."""
    dateien = [p for p in berichte_dir.glob("*.xlsx") if not p.name.startswith("~$")]
    if not dateien:
        raise ExcelNichtLesbar(
            f"In {berichte_dir} liegt keine Excel-Datei. Zuerst einen Lauf ausführen."
        )
    return max(dateien, key=lambda p: p.stat().st_mtime)


def _pruefe_nicht_geoeffnet(pfad: Path) -> None:
    """Refuse to touch a workbook Excel still has open.

    Excel keeps a `~$name.xlsx` lock file alive while the document is open, and
    it writes the whole file back on save. Editing underneath that would either
    be overwritten seconds later or would discard what the reader just typed --
    both silently. Better to stop with a sentence they can act on.
    """
    sperre = pfad.with_name(f"~${pfad.name}")
    if sperre.exists():
        raise ExcelNichtLesbar(
            f"Die Datei {pfad.name} ist noch in Excel geöffnet. "
            "Bitte speichern, schließen und den Befehl erneut ausführen."
        )


def _kopfzeile_finden(ws: Any) -> int:
    """Row number of the header, located by its content rather than by position.

    The header sits in row 2 normally and in row 3 when the partial-result
    banner is present. Hard-coding either one means the command works until the
    first incomplete run and then silently reads the wrong row.
    """
    for zeile in range(1, 6):
        if str(ws.cell(zeile, 1).value or "").strip() == "Rang":
            return zeile
    raise ExcelNichtLesbar(
        "Im Blatt 'Kandidaten' wurde keine Kopfzeile mit 'Rang' gefunden. "
        "Stammt die Datei aus diesem Programm?"
    )


def _spalten_nach_kopf(ws: Any, kopfzeile: int) -> dict[str, int]:
    """{header text: column number}. Never a fixed letter — columns move."""
    return {
        str(zelle.value).strip(): zelle.column for zelle in ws[kopfzeile] if zelle.value is not None
    }


def _dateizustand(pfad: Path) -> tuple[int, int]:
    """Modification time in nanoseconds and size — the fingerprint of a version."""
    zustand = pfad.stat()
    return (zustand.st_mtime_ns, zustand.st_size)


def _pruefe_unveraendert(pfad: Path, zustand_vorher: tuple[int, int]) -> None:
    """Refuse to overwrite a file somebody else has written to meanwhile.

    The lock-file check happens once, before the model calls, and those calls
    take seconds to minutes. In that window the reader can open the workbook,
    type a note only this copy holds, save and close -- at which point the lock
    file is gone again and the check would pass. Replacing the file then costs
    them work that exists nowhere else.

    Checking the lock file a second time does not catch this: the file is closed
    by then. What identifies the situation is that the file on disk is no longer
    the one that was loaded.
    """
    if _dateizustand(pfad) != zustand_vorher:
        raise ExcelNichtLesbar(
            f"{pfad.name} wurde geändert, während die Namen ermittelt wurden. "
            "Die Namen stehen in der Datenbank und gehen nicht verloren — die Datei "
            "bleibt unverändert, damit nichts von Hand Eingetragenes überschrieben wird. "
            "Bitte die Datei schließen und den Befehl erneut ausführen."
        )


def _pruefe_keine_verbundenen_zellen(ws: Any, zeilen: list[int], spalten: list[int]) -> None:
    """Stop before the paid work if a target cell cannot be written to.

    In a merged range only the top-left cell is writable; every other one is a
    read-only MergedCell, and openpyxl raises AttributeError on assignment --
    `ws.cell(row, col, value)` included, since it assigns internally too. Left
    unchecked that error lands after the model calls are made and paid for, with
    the names in the database and the workbook untouched: the operator sees a
    crash and no result, and a second attempt pays again.
    """
    verbunden = {
        (zeile, spalte)
        for bereich in ws.merged_cells.ranges
        for zeile in range(bereich.min_row, bereich.max_row + 1)
        for spalte in range(bereich.min_col, bereich.max_col + 1)
    }
    treffer = sorted(
        {zeile for zeile in zeilen for spalte in spalten if (zeile, spalte) in verbunden}
    )
    if treffer:
        liste = ", ".join(str(zeile) for zeile in treffer[:10])
        raise ExcelNichtLesbar(
            f"In {'Zeile' if len(treffer) == 1 else 'den Zeilen'} {liste} sind Zellen "
            "verbunden. In eine verbundene Zelle kann kein Name geschrieben werden. "
            "Bitte die Verbindung in diesen Zeilen aufheben und den Befehl erneut "
            "ausführen — es wurde noch nichts abgerufen und nichts bezahlt."
        )


def _speichere_atomar(wb: Any, pfad: Path, zustand_vorher: tuple[int, int] | None = None) -> None:
    """Write via a temp file in the same directory, then rename in one step.

    Same approach as report.aktualisiere_betriebsstatus. If anything fails
    mid-write, the reader's file is still the intact old one rather than half a
    workbook -- and it may well contain notes they typed and nobody else has.

    `zustand_vorher` is re-checked in the LAST statement before `os.replace`,
    not at the start. Writing the temp file and verifying it takes seconds on a
    large workbook, and a check before that leaves exactly those seconds open:
    somebody saving in that window still lost their work. Verified as a real
    gap on 16.08.2026, not a theoretical one.

    What remains is the interval between that check and the rename itself --
    two adjacent system calls. It cannot be closed with a check, because any
    check-then-act pair has a gap by construction; closing it would need an
    atomic compare-and-swap that the file system does not offer. The gap is
    named here rather than papered over.
    """
    handle, temp_name = tempfile.mkstemp(prefix=f".{pfad.stem}-", suffix=".xlsx", dir=pfad.parent)
    os.close(handle)
    temp_pfad = Path(temp_name)
    try:
        wb.save(temp_pfad)
        wb.close()
        pruefung = load_workbook(temp_pfad, read_only=True)
        pruefung.close()
        if zustand_vorher is not None:
            _pruefe_unveraendert(pfad, zustand_vorher)
        try:
            os.replace(temp_pfad, pfad)
        except PermissionError as fehler:
            # Windows locks an open file and refuses the replace; POSIX allows
            # it. The lock-file check above runs before the model calls and so
            # cannot see a workbook opened during them. Without this branch a
            # Windows operator gets "[WinError 5] Access is denied" instead of
            # a sentence they can act on. Measured 23.08.2026 on windows-latest.
            raise ExcelNichtLesbar(
                f"Die Datei {pfad.name} ist noch geöffnet und kann deshalb nicht "
                "geschrieben werden. Die ermittelten Namen stehen in der Datenbank "
                "und gehen nicht verloren — die Datei bleibt unverändert. Bitte in "
                "Excel schließen und den Befehl erneut ausführen."
            ) from fehler
    finally:
        wb.close()
        temp_pfad.unlink(missing_ok=True)


def aus_excel(
    conn: sqlite3.Connection,
    run_id: int,
    pfad: Path | None = None,
    *,
    berichte_dir: Path | None = None,
    prompts_dir: Path | None = None,
    config_dir: Path | None = None,
    claude_adapter: ClaudeCaller | None = None,
) -> dict[str, Any]:
    """Read the ticked rows from the workbook, fetch those names, write them back.

    This is the only place where the workbook is an INPUT rather than an output,
    and that inversion is deliberate: the decision which company is worth a call
    is made while reading the sheet, so that is where it should be recorded. A
    tick is not a fact about the world that belongs in the database -- it is a
    wish of the reader, and it lives in their file.

    The existing file is edited rather than regenerated. Regenerating would be
    simpler and would throw away the two columns that belong to the reader,
    "Ihre Entscheidung" and "Ihre Notiz", along with anything they typed there.
    """
    ziel = pfad or _juengster_bericht(berichte_dir or Path("berichte"))
    _pruefe_nicht_geoeffnet(ziel)

    # Read before loading, compared again before writing: the model calls in
    # between take long enough for somebody to edit and close the file.
    zustand_beim_laden = _dateizustand(ziel)
    wb = load_workbook(ziel)
    if "Kandidaten" not in wb.sheetnames:
        wb.close()
        raise ExcelNichtLesbar(f"In {ziel.name} gibt es kein Blatt 'Kandidaten'.")
    ws = wb["Kandidaten"]
    kopfzeile = _kopfzeile_finden(ws)
    spalten = _spalten_nach_kopf(ws, kopfzeile)

    for pflicht in ("Person gesucht?", "Unternehmen", "Ansprechpartner", "Rolle"):
        if pflicht not in spalten:
            wb.close()
            raise ExcelNichtLesbar(
                f"Die Spalte '{pflicht}' fehlt in {ziel.name}. "
                "Die Datei stammt aus einer älteren Fassung — bitte `scanner report` "
                "neu ausführen."
            )

    markiert: list[tuple[int, str]] = []
    ohne_firma: list[int] = []
    for zeile in range(kopfzeile + 1, ws.max_row + 1):
        wunsch = str(ws.cell(zeile, spalten["Person gesucht?"]).value or "").strip().lower()
        firma = str(ws.cell(zeile, spalten["Unternehmen"]).value or "").strip()
        if wunsch != "ja":
            continue
        if firma:
            markiert.append((zeile, firma))
        else:
            ohne_firma.append(zeile)

    # Eine Zeile mit „ja“, aber ohne Firma lässt sich nicht bearbeiten -- und
    # genau deshalb darf sie nicht stillschweigend übergangen werden: Steht
    # daneben noch ein früher ermittelter Name, hängt der jetzt an keiner Firma
    # mehr. Bei einer Person ist das keine Unschönheit, sondern eine falsche
    # Aussage über sie. Der Name verschwindet, die Zeile sagt warum.
    for zeile in ohne_firma:
        ws.cell(zeile, spalten["Person gesucht?"], "Firma fehlt in dieser Zeile")
        ws.cell(zeile, spalten["Ansprechpartner"], "")
        ws.cell(zeile, spalten["Rolle"], "")

    if not markiert:
        if ohne_firma:
            try:
                _pruefe_keine_verbundenen_zellen(
                    ws,
                    ohne_firma,
                    [spalten["Person gesucht?"], spalten["Ansprechpartner"], spalten["Rolle"]],
                )
                _speichere_atomar(wb, ziel, zustand_beim_laden)
            except ExcelNichtLesbar:
                wb.close()
                raise
            print(
                f"[enrich] {len(ohne_firma)} Zeile(n) mit „ja“ ohne Firmennamen: "
                f"{', '.join(str(z) for z in ohne_firma)}. Dort wurde nichts gesucht; "
                "ein zuvor eingetragener Name wurde entfernt, weil er zu keiner Firma "
                "mehr gehört."
            )
        else:
            wb.close()
            print(
                f"[enrich] In {ziel.name} ist keine Zeile mit „ja“ markiert. "
                "Nichts zu tun — es wurde nichts abgerufen und nichts bezahlt."
            )
        return {"datei": str(ziel), "markiert": 0, "gefunden": 0, "ohne_firma": len(ohne_firma)}

    try:
        _pruefe_keine_verbundenen_zellen(
            ws,
            [zeile for zeile, _ in markiert] + ohne_firma,
            [spalten["Person gesucht?"], spalten["Ansprechpartner"], spalten["Rolle"]],
        )
    except ExcelNichtLesbar:
        wb.close()
        raise

    print(f"[enrich] {len(markiert)} markierte Firmen in {ziel.name}.")

    gefunden_gesamt = 0
    ohne_namen: list[str] = []
    nicht_gefunden: list[str] = []
    abgeschaltet = False

    for zeile, firma in markiert:
        try:
            ergebnis = run(
                conn,
                run_id,
                firma,
                prompts_dir=prompts_dir,
                config_dir=config_dir,
                claude_adapter=claude_adapter,
            )
        except KeineFirmeGefunden as fehler:
            nicht_gefunden.append(f"{firma}: {fehler}")
            ws.cell(zeile, spalten["Person gesucht?"], "Firma nicht zuzuordnen")
            # Den Namen daneben mit entfernen. Beobachtet am 16.08.2026 bei der
            # Grenzfallprüfung: Wird der Firmenname in der Zeile geändert --
            # etwa weil jemand eine Schreibweise korrigiert --, bleibt der zuvor
            # ermittelte Ansprechpartner stehen und hängt danach an einer
            # anderen Firma. Bei einer Person ist das keine Unschönheit,
            # sondern eine falsche Aussage über sie: Am Telefon würde nach
            # jemandem gefragt, der dort nicht arbeitet.
            ws.cell(zeile, spalten["Ansprechpartner"], "")
            ws.cell(zeile, spalten["Rolle"], "")
            continue

        # Eine abgeschaltete Stufe hat nicht gesucht. Das ist etwas anderes als
        # erfolglos gesucht zu haben, und die Zeile muss es unterscheiden --
        # sonst behauptet die Datei eine Suche, die nie stattgefunden hat, und
        # niemand kommt auf die Idee, sie noch einmal anzustoßen.
        if ergebnis.get("uebersprungen"):
            abgeschaltet = True
            ws.cell(zeile, spalten["Person gesucht?"], "Suche abgeschaltet")
            continue

        personen = ergebnis.get("personen") or []
        if not personen:
            ws.cell(zeile, spalten["Person gesucht?"], "kein Name gefunden")
            # Auch die Nachbarspalten richtigstellen. Bliebe dort „auf Anfrage“
            # stehen, widerspräche die Zeile sich selbst: links steht, dass
            # gefragt wurde, rechts, dass noch zu fragen sei. Die Rolle gehört
            # zum Namen und darf einen früheren nicht überleben.
            ws.cell(zeile, spalten["Ansprechpartner"], "im Artikel nicht genannt")
            ws.cell(zeile, spalten["Rolle"], "")
            ohne_namen.append(firma)
            continue

        # Mehrere Namen je Firma stehen in EINER Zelle, getrennt durch Zeilen-
        # umbrüche. Zusätzliche Zeilen einzufügen würde jede andere Spalte
        # verschieben und die Notizen des Lesers von ihren Firmen trennen.
        #
        # Dass die Zielzellen beschreibbar sind, ist oben geprüft: `ws.cell` ist
        # KEIN Schutz gegen verbundene Zellen -- es weist intern ebenfalls auf
        # `.value` zu und wirft dort denselben AttributeError.
        ws.cell(zeile, spalten["Ansprechpartner"], "\n".join(str(p["name"]) for p in personen))
        ws.cell(
            zeile,
            spalten["Rolle"],
            "\n".join(str(p.get("funktion") or "") for p in personen),
        )
        if "Zum Artikel" not in spalten and "Quelle" in spalten:
            ws.cell(zeile, spalten["Quelle"], str(personen[0].get("quelle_url") or ""))
        ws.cell(zeile, spalten["Person gesucht?"], "erledigt")
        gefunden_gesamt += len(personen)

    # Zweimal geprüft, mit Absicht: hier, um das Schreiben der temporären Datei
    # zu sparen, wenn die Lage ohnehin schon verloren ist -- und ein zweites Mal
    # unmittelbar vor dem Ersetzen, weil zwischen beiden Punkten Sekunden
    # liegen, in denen erneut jemand speichern kann.
    try:
        _pruefe_unveraendert(ziel, zustand_beim_laden)
    except ExcelNichtLesbar:
        wb.close()
        raise
    _speichere_atomar(wb, ziel, zustand_beim_laden)

    print(f"[enrich] {gefunden_gesamt} Namen in {ziel.name} eingetragen.")
    if ohne_firma:
        print(
            f"[enrich] {len(ohne_firma)} Zeile(n) mit „ja“ ohne Firmennamen: "
            f"{', '.join(str(z) for z in ohne_firma)}. Dort wurde nichts gesucht; "
            "ein zuvor eingetragener Name wurde entfernt, weil er zu keiner Firma "
            "mehr gehört."
        )
    if abgeschaltet:
        print(
            "[enrich] Die Ansprechpartner-Suche ist in config/lauf.yaml abgeschaltet "
            "(enrich.aktiv). Es wurde nichts abgerufen und nichts bezahlt; in den "
            "betroffenen Zeilen steht „Suche abgeschaltet“."
        )
    if ohne_namen:
        print(
            f"[enrich] Ohne Namen geblieben ({len(ohne_namen)}): {', '.join(ohne_namen)}. "
            "In der Spalte steht „kein Name gefunden“ — dort bitte selbst nachsehen."
        )
    for meldung in nicht_gefunden:
        print(f"[enrich] {meldung}")

    return {
        "datei": str(ziel),
        "markiert": len(markiert),
        "gefunden": gefunden_gesamt,
        "ohne_namen": len(ohne_namen),
        "nicht_zuzuordnen": len(nicht_gefunden),
    }


def run(
    conn: sqlite3.Connection,
    run_id: int,
    suchbegriff: str,
    *,
    prompts_dir: Path | None = None,
    config_dir: Path | None = None,
    trockenlauf: bool = False,
    claude_adapter: ClaudeCaller | None = None,
) -> dict[str, Any]:
    """Find the contact people for ONE company, on explicit request.

    Never called by `scanner run` — see the module docstring for why that is a
    legal property and not a design preference.
    """
    lauf_cfg = lade_yaml("lauf.yaml", config_dir)
    if not bool(lauf_cfg.get("enrich", {}).get("aktiv", False)):
        print(
            "[enrich] Die Ansprechpartner-Ermittlung ist in config/lauf.yaml abgeschaltet "
            "(enrich.aktiv). Sie verarbeitet Personendaten und bleibt deshalb bewusst "
            "standardmäßig aus."
        )
        return {"uebersprungen": 1}

    firma = firma_finden(conn, suchbegriff)
    company_id = int(firma["id"])
    firmenname = str(firma["name"])

    geloescht = loesche_abgelaufene(conn, run_id)
    if geloescht:
        print(f"[enrich] {geloescht} abgelaufene Kontakte gelöscht (Frist erreicht).")

    # Already known? Then answer from the database and call nothing. Repeating
    # the lookup would cost money for a known answer and, worse, store the same
    # person a second time.
    bekannt = _bereits_bekannt(conn, company_id)
    if bekannt and not trockenlauf:
        return {
            "firma": firmenname,
            "company_id": company_id,
            "aus_dem_bestand": True,
            "personen": [
                {
                    "name": str(zeile["name"]),
                    "funktion": str(zeile["rolle"] or ""),
                    "quelle_url": str(zeile["quelle_url"]),
                    "titel": "",
                }
                for zeile in bekannt
            ],
        }

    system_prompt, prompt_version = lade_prompt(prompts_dir)
    schema = ausgabeschema()
    treffer_liste, ausschluss_liste = lade_leitungsfunktionen(config_dir)
    funde = _offene_funde(conn, company_id)

    if not funde:
        print(f"[enrich] Zu '{firmenname}' liegt kein Artikeltext vor.")
        return {"firma": firmenname, "personen": [], "grund": "kein_text"}

    if trockenlauf:
        for fund in funde:
            print(f"[enrich] Trockenlauf Fund {fund['finding_id']} ('{fund['titel']}'):")
            print(f"  Prompt-Version: {prompt_version}")
            print(f"  Nutzer-Prompt:\n{_finding_prompt(fund, firmenname)}")
        return {"trockenlauf_funde": len(funde)}

    adapter = claude_adapter or ClaudeAdapter(conn, run_id, config_dir)
    gefunden: list[dict[str, str]] = []
    gesehen: set[str] = set()
    zaehler = {"geprueft": 0, "verworfen_beleg": 0, "verworfen_funktion": 0, "gesperrt": 0}

    for fund in funde:
        finding_id = int(fund["finding_id"])
        attempt_id = _item_versuch_starten(conn, run_id, STUFE, finding_id)
        try:
            antwort = adapter.call(
                ROLLE, _finding_prompt(fund, firmenname), system=system_prompt, schema=schema
            )
            daten = json_aus_antwort(antwort)
            _validiere_modellausgabe(daten)
        except ClaudeAufrufFehler as fehler:
            _item_versuch_beenden(
                conn,
                attempt_id,
                status="retryable_error" if fehler.retryable else "permanent_error",
                fehlerklasse=fehler.fehlerklasse,
            )
            if fehler.fehlerklasse in {"auth_fatal", "billing_fatal", "request_permanent"}:
                raise
            continue
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            _item_versuch_beenden(
                conn, attempt_id, status="permanent_error", fehlerklasse="model_output_invalid"
            )
            continue

        roh_text = str(fund["roh_text"] or "")
        for person in daten["personen"]:
            zaehler["geprueft"] += 1
            name = str(person["name"]).strip()
            funktion = str(person["funktion_woertlich"]).strip()
            zitat = str(person["belegzitat"]).strip()

            if not name or len(name) > MAX_ZEICHEN_NAME:
                continue
            # The name must appear verbatim in the stored text. A name the
            # article does not contain was invented by the model, and inventing
            # a person is worse here than finding none.
            if not belegzitat_im_text(zitat, roh_text) or normalisiere_name(
                name
            ) not in normalisiere_name(roh_text):
                zaehler["verworfen_beleg"] += 1
                continue
            if not ist_leitungsfunktion(funktion, treffer_liste, ausschluss_liste):
                zaehler["verworfen_funktion"] += 1
                continue
            if ist_gesperrt(conn, company_id, name):
                zaehler["gesperrt"] += 1
                continue
            if normalisiere_name(name) in gesehen:
                continue

            gesehen.add(normalisiere_name(name))
            _schreibe_kontakt(
                conn,
                company_id=company_id,
                finding_id=finding_id,
                name=name,
                rolle=funktion,
                quelle_url=str(fund["quelle_url"]),
                belegzitat=zitat,
                modell=str(getattr(antwort, "model", "") or ""),
                prompt_version=prompt_version,
                run_id=run_id,
                config_dir=config_dir,
            )
            gefunden.append(
                {
                    "name": name,
                    "funktion": funktion,
                    "quelle_url": str(fund["quelle_url"]),
                    "titel": str(fund["titel"]),
                }
            )

        _item_versuch_beenden(conn, attempt_id, status="success")

    return {"firma": firmenname, "company_id": company_id, "personen": gefunden, **zaehler}
