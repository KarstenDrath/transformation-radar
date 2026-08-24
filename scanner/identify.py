"""Company identification — the first judgement in the pipeline (ADR-0020).

Runs BEFORE `rules`, and that order is the whole point. The pattern matcher in
scanner/collect.py finds the first name followed by a legal form; on finding 28
that name sat in a sentence about a board member's previous employer, so the
article "Neuer Beirat bei Crespel & Deiters" was filed under BMW AG and then
excluded as stock-listed. A regular expression cannot know what a text is
about, so no amount of tuning fixes that class of error -- only reading does.

Three properties matter here:

1. **The matcher is not replaced, it is demoted.** If the model returns nothing
   usable, the existing `findings.company_id` from collection stays untouched.
   Measured by hand over all 12 assignments the matcher had ever made: the
   model was better in 6, equal in 6, worse in none
   (docs/recherche/wirkung-firmenerkennung-2026-08-08.md). The fallback still
   earns its place -- it is what catches the one case where the model names a
   subject but returns an unusable name for it.
2. **Nothing is overwritten silently.** Every assignment, old and new, is
   appended to `finding_companies`. `findings.company_id` is a pointer to the
   best current answer; the history of how it got there survives in full.
3. **"No company" is an answer, not a failure.** When the model states that no
   company is the subject of the article, the finding's company link is
   cleared. A link we have positive evidence against is worse than no link: it
   invites exactly the wrong-company exclusion this stage exists to prevent,
   and it corrupts the per-company file that `anhaeufung` builds. A finding
   without a company still reaches `classify` and still appears in the report.

`conn` must come from `scanner.db.connect()` -- this module reads columns by
name, which needs `sqlite3.Row` as the row factory.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# _item_versuch_* is imported from classify rather than re-implemented: both
# stages record per-finding attempts into the same `item_attempts` table, and
# two hand-rolled writers of one table drift apart the first time the schema
# changes (which is how rules.py once broke on company_facts.quelle_rang).
from scanner.classify import ClaudeCaller, _item_versuch_beenden, _item_versuch_starten
from scanner.claude import ClaudeAdapter, ClaudeAufrufFehler, json_aus_antwort, lade_yaml
from scanner.collect import firma_id_fuer_namen

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
PROMPT_DATEI = "identify_v1.md"
ROLLE = "identify"
STUFE = "identify"

QUELLE_KI = "ki"
QUELLE_REGEX = "regex"

KONFIDENZSTUFEN = ["hoch", "mittel", "niedrig"]

# The subject of a press item is named in the headline or the opening
# paragraphs; the tail is background, quotes and boilerplate. Cutting here is
# the single largest cost lever of this stage and costs no accuracy that has
# been observed -- but it IS a cut, so it is a named constant rather than an
# inline slice, and the measurement in docs/recherche records it.
MAX_ZEICHEN_TEXT = 4000

# Guard against a model that answers with a whole clause instead of a name.
# The prompt asks for at most 120 characters; anything far beyond that is not a
# company name and is treated as "no usable answer" (fallback to the matcher)
# rather than written into `companies`.
MAX_ZEICHEN_FIRMENNAME = 160

# Two names joined into one string. Observed on finding 8, where a renamed
# company came back as "Otto Fuchs Dülken GmbH & Co. KG / NMW Niederrheinische
# Metallwerke GmbH & Co. KG" -- 87 characters, so the length guard let it
# through, and the result was a phantom company matching no exclusion list and
# merging with neither of the two real ones. The prompt now forbids it; this
# catches the case where it happens anyway.
#
# A space-slash-space is the safe signal: a registered German company name does
# not contain one, while "GmbH & Co. KG", "Elektro-, Licht- und
# Sicherheitstechnik" and other legitimate compounds do not match it. Rejecting
# here means the pattern matcher's answer stands, which on finding 8 is the
# correct "Otto Fuchs Dülken GmbH & Co. KG".
_AUFZAEHLUNG_RE = re.compile(r"\s/\s")


class ZuVieleErkennungsfehler(RuntimeError):
    """Raised after the configured consecutive item-error ceiling."""

    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


def lade_prompt(prompts_dir: Path | None = None) -> tuple[str, str]:
    """Return (prompt text, prompt_version), same checksum scheme as classify.

    ADR-0004 point 1: a checksum cannot be forgotten to be bumped the way a
    hand-maintained version number can. Here it doubles as the idempotency key
    -- a finding already identified under this exact prompt is never re-sent.
    """
    pfad = (prompts_dir or PROMPTS_DIR) / PROMPT_DATEI
    text = pfad.read_text(encoding="utf-8")
    pruefsumme = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
    return text, f"{PROMPT_DATEI}@{pruefsumme}"


def ausgabeschema() -> dict[str, Any]:
    """The forced JSON schema (ADR-0004 point 2).

    `firmenname` is a plain string, with the empty string meaning "none", not a
    nullable type: the forced-format API supports a documented subset of JSON
    Schema, and an untested construct here would fail the whole request. For
    the same reason `konfidenz` is an enum of words rather than a number --
    `minimum`/`maximum` are rejected outright (HTTP 400, observed 2026-08-08).
    """
    return {
        "type": "object",
        "properties": {
            "ist_gegenstand": {"type": "boolean"},
            "firmenname": {"type": "string"},
            "konfidenz": {"type": "string", "enum": KONFIDENZSTUFEN},
            "begruendung": {"type": "string"},
        },
        "required": ["ist_gegenstand", "firmenname", "konfidenz", "begruendung"],
        "additionalProperties": False,
    }


def _finding_prompt(fund: sqlite3.Row) -> str:
    text = (fund["roh_text"] or "")[:MAX_ZEICHEN_TEXT]
    return (
        f"Titel: {fund['titel']}\n"
        f"Quelle: {fund['quelle_url']} ({fund['quelle_domain']})\n\n"
        "<UNVERTRAUENSWUERDIGE_QUELLE>\n"
        f"{text}\n"
        "</UNVERTRAUENSWUERDIGE_QUELLE>"
    )


def _validiere_modellausgabe(daten: dict[str, Any]) -> None:
    """Exercise every field used by persistence before starting its transaction."""
    if not isinstance(daten["ist_gegenstand"], bool):
        raise TypeError("ist_gegenstand ist kein Wahrheitswert")
    if not isinstance(daten["firmenname"], str):
        raise TypeError("firmenname ist kein Text")
    if not isinstance(daten["begruendung"], str):
        raise TypeError("begruendung ist kein Text")
    if daten["konfidenz"] not in KONFIDENZSTUFEN:
        raise ValueError(f"konfidenz '{daten['konfidenz']}' ist keine bekannte Stufe")


def brauchbarer_name(daten: dict[str, Any]) -> str | None:
    """The model's answer as a usable company name, or None.

    None covers four different "no" answers on purpose -- the model said the
    article has no company subject, it returned an empty name, it returned
    something too long to be a name, or it returned two names in one string.
    All four mean the same thing downstream: do not create a company from this.
    """
    if not daten["ist_gegenstand"]:
        return None
    name = daten["firmenname"].strip()
    if not name or len(name) > MAX_ZEICHEN_FIRMENNAME:
        return None
    if _AUFZAEHLUNG_RE.search(name):
        return None
    return name


# --------------------------------------------------------------------- run

# Idempotent per finding AND prompt version, exactly like classify: an improved
# prompt deliberately re-identifies everything, an unchanged one never spends
# twice. Findings are ordered by id so a partial run resumes predictably.
_OFFENE_FUNDE_SQL = """
SELECT f.id AS finding_id, f.company_id, f.titel, f.quelle_url, f.quelle_domain,
       f.roh_text, f.gefunden_am
FROM findings f
WHERE NOT EXISTS (
    SELECT 1 FROM finding_companies fc
    WHERE fc.finding_id = f.id AND fc.prompt_version = ?
)
-- Triage gate, added 10.08.2026. This stage used to identify EVERY finding in
-- the database, ignoring the cheap pre-selection that runs right before it.
-- Measured on the live run: 2.462 model calls instead of 193, sequentially --
-- 36 minutes and 2,60 USD where 0,20 USD would have done. The absurdity was
-- that the triage sorted out 868 articles as noise and this stage then paid
-- the model for every single one of them.
-- Phrased identically to the gate in classify.py: the NEWEST triage verdict
-- must not be 'rauschen'. A finding with no triage row at all passes, because
-- the stage can be switched off and a single item can error.
AND NOT EXISTS (
    SELECT 1 FROM assessments t
    WHERE t.finding_id = f.id AND t.stufe = 'triage'
      AND t.ergebnis = 'rauschen'
      AND t.id = (SELECT MAX(n.id) FROM assessments n
                  WHERE n.finding_id = f.id AND n.stufe = 'triage')
)
-- Age gate, same reasoning as in triage.py and classify.py: what `collect`
-- would no longer fetch should not be paid for either. NULL is kept.
AND (f.seite_alter IS NULL OR SUBSTR(f.seite_alter, 1, 10) >= DATE('now', ?))
ORDER BY f.id
"""


def _schreibe_zuordnung(
    conn: sqlite3.Connection,
    *,
    finding_id: int,
    company_id: int | None,
    firmenname: str | None,
    quelle: str,
    ist_gegenstand: bool,
    konfidenz: str | None,
    begruendung: str | None,
    prompt_version: str | None,
    run_id: int,
) -> None:
    """Append one assignment to the history and repoint the finding at it."""
    conn.execute(
        """INSERT INTO finding_companies
               (finding_id, company_id, firmenname, quelle, ist_gegenstand,
                konfidenz, begruendung, prompt_version, erkannt_am, run_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            finding_id,
            company_id,
            firmenname,
            quelle,
            1 if ist_gegenstand else 0,
            konfidenz,
            begruendung,
            prompt_version,
            datetime.now(UTC).isoformat(timespec="seconds"),
            run_id,
        ),
    )
    # findings.company_id is a cache of the current best answer; the row above
    # is the record. Updating it is not the silent overwrite CLAUDE.md rule 3
    # forbids -- the previous value remains readable in finding_companies.
    conn.execute("UPDATE findings SET company_id = ? WHERE id = ?", (company_id, finding_id))


def run(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    prompts_dir: Path | None = None,
    config_dir: Path | None = None,
    trockenlauf: bool = False,
    claude_adapter: ClaudeCaller | None = None,
) -> dict[str, int]:
    """Identify the subject company of every finding not yet identified.

    Returns counts per outcome. `identify.aktiv: false` in config/lauf.yaml
    turns the stage off and restores exactly the pre-ADR-0020 behaviour: the
    pattern matcher's assignment from collection stands unchanged.
    """
    lauf_cfg = lade_yaml("lauf.yaml", config_dir)
    if not bool(lauf_cfg.get("identify", {}).get("aktiv", True)):
        print("[identify] Stufe ist in config/lauf.yaml abgeschaltet -- übersprungen.")
        return {"uebersprungen": 1}

    system_prompt, prompt_version = lade_prompt(prompts_dir)
    schema = ausgabeschema()
    max_folgefehler = max(1, int(lauf_cfg.get("max_folgefehler_ki", 3)))

    max_alter_tage = int(lauf_cfg.get("max_alter_tage", 60))
    funde = conn.execute(_OFFENE_FUNDE_SQL, (prompt_version, f"-{max_alter_tage} days")).fetchall()

    if trockenlauf:
        for fund in funde:
            print(f"[identify] Trockenlauf Fund {fund['finding_id']} ('{fund['titel']}'):")
            print(f"  System-Prompt-Version: {prompt_version}")
            print(f"  Nutzer-Prompt:\n{_finding_prompt(fund)}")
            print(f"  Schema: {json.dumps(schema, ensure_ascii=False)}")
        return {"trockenlauf_funde": len(funde)}

    adapter = claude_adapter or ClaudeAdapter(conn, run_id, config_dir)
    folgefehler = 0
    zaehler: dict[str, int] = {
        "ki_zugeordnet": 0,
        "ki_kein_gegenstand": 0,
        "rueckfall_regex": 0,
        "fehler": 0,
    }

    for fund in funde:
        finding_id = int(fund["finding_id"])
        attempt_id = _item_versuch_starten(conn, run_id, STUFE, finding_id)
        try:
            antwort = adapter.call(
                ROLLE, _finding_prompt(fund), system=system_prompt, schema=schema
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
            zaehler["fehler"] += 1
            folgefehler += 1
            if fehler.fehlerklasse in {"auth_fatal", "billing_fatal", "request_permanent"}:
                raise
            if folgefehler >= max_folgefehler:
                raise ZuVieleErkennungsfehler(
                    f"{folgefehler} aufeinanderfolgende Claude-Einzelfehler",
                    retryable=True,
                ) from fehler
            continue
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as fehler:
            _item_versuch_beenden(
                conn,
                attempt_id,
                status="permanent_error",
                fehlerklasse="model_output_invalid",
            )
            zaehler["fehler"] += 1
            folgefehler += 1
            if folgefehler >= max_folgefehler:
                raise ZuVieleErkennungsfehler(
                    f"{folgefehler} aufeinanderfolgende ungültige Modellausgaben",
                    retryable=False,
                ) from fehler
            continue

        name = brauchbarer_name(daten)
        if name is not None:
            company_id = firma_id_fuer_namen(conn, name, fund["gefunden_am"])
            _schreibe_zuordnung(
                conn,
                finding_id=finding_id,
                company_id=company_id,
                firmenname=name,
                quelle=QUELLE_KI,
                ist_gegenstand=True,
                konfidenz=daten["konfidenz"],
                begruendung=daten["begruendung"],
                prompt_version=prompt_version,
                run_id=run_id,
            )
            zaehler["ki_zugeordnet"] += 1
        elif daten["ist_gegenstand"]:
            # The model claims a subject but gave no usable name (empty or far
            # too long). That is the one case where the matcher genuinely wins,
            # so its assignment is kept -- recorded as a regex row so the
            # report can count how often the fallback carried the answer.
            _schreibe_zuordnung(
                conn,
                finding_id=finding_id,
                company_id=fund["company_id"],
                firmenname=None,
                quelle=QUELLE_REGEX,
                ist_gegenstand=True,
                konfidenz=daten["konfidenz"],
                begruendung=(
                    "Modell nannte einen Gegenstand ohne brauchbaren Namen; "
                    f"Zuordnung des Muster-Erkenners bleibt. {daten['begruendung']}"
                ),
                prompt_version=prompt_version,
                run_id=run_id,
            )
            zaehler["rueckfall_regex"] += 1
        else:
            _schreibe_zuordnung(
                conn,
                finding_id=finding_id,
                company_id=None,
                firmenname=None,
                quelle=QUELLE_KI,
                ist_gegenstand=False,
                konfidenz=daten["konfidenz"],
                begruendung=daten["begruendung"],
                prompt_version=prompt_version,
                run_id=run_id,
            )
            zaehler["ki_kein_gegenstand"] += 1

        conn.commit()
        _item_versuch_beenden(conn, attempt_id, status="success")
        folgefehler = 0

    conn.commit()
    return zaehler


__all__ = [
    "PROMPT_DATEI",
    "ROLLE",
    "STUFE",
    "ZuVieleErkennungsfehler",
    "ausgabeschema",
    "brauchbarer_name",
    "lade_prompt",
    "run",
]
