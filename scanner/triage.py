"""Triage — the cheap, visible pre-selection that replaced the keyword doorman.

Built for ADR-0022. Until 09.08.2026 a word list in config/kandidatenfilter.yaml
decided which articles were stored at all: it kept 19 of 431 and discarded 26
genuine cases with them, because it knows the noun "Übernahme" and not the verb
"übernimmt". Worse than the loss was its invisibility -- a discarded article
left no row anywhere, so nobody could count, review or release it.

This stage does the same job with three differences that matter:

1. **It judges instead of matching.** German inflection and compounding stop
   being a maintenance task. Anthropic on exactly this trade-off: "Traditional
   ML approaches often rely on bag-of-words models or simple pattern matching.
   Claude excels at understanding and applying underlying rules when classes
   are defined by conditions rather than examples."
2. **Every decision is a row.** Rejections land in `assessments` with
   `stufe='triage'` and a plain-language reason, which makes them countable and
   releasable through the review queue (ADR-0013).
3. **Doubt admits.** The prompt says so, and `_durchgelassen()` enforces it a
   second time in code: a low-confidence "no" is overruled when the word list
   did recognise an occasion type. Two weak noes do not add up to a strong one.

Cost is what makes this possible at all: roughly 0.30 USD for all 431 articles
of a run on the smallest model, against 17 USD to judge them all on Sonnet. The
word list existed to solve a volume problem this project does not have.

`conn` must come from `scanner.db.connect()` -- this module reads columns by
name, which needs `sqlite3.Row` as the row factory.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Imported from classify rather than re-implemented, for the same reason
# identify does it: both stages write per-finding attempts into `item_attempts`,
# and two hand-rolled writers of one table drift apart the first time the schema
# changes.
from scanner.classify import ClaudeCaller, _item_versuch_beenden, _item_versuch_starten
from scanner.claude import ClaudeAdapter, ClaudeAufrufFehler, json_aus_antwort, lade_yaml

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
PROMPT_DATEI = "triage_v1.md"
ROLLE = "triage"
STUFE = "triage"

ERGEBNIS_WEITER = "weiter"
ERGEBNIS_RAUSCHEN = "rauschen"

KONFIDENZSTUFEN = ["hoch", "mittel", "niedrig"]

# Mirrors the occasion types in config/kandidatenfilter.yaml plus two the word
# list cannot express: `sonstiges` for a real event of an unlisted kind, and
# `unklar` for "I am not sure", which is a legitimate answer here rather than a
# gap to be filled.
ANLASSARTEN = [
    "fuehrungswechsel",
    "fusion",
    "reorganisation",
    "stellenanzeige",
    "tarifvertrag",
    "direkt",
    "sonstiges",
    "unklar",
]

# Anthropic reports 90%+ classification accuracy "with just the ticket title and
# a brief description". 1500 characters is deliberately more generous than that
# -- roughly the first three paragraphs of a press item, which is where the
# event is named. It is still a cut, so it is a named constant and the
# measurement records it.
MAX_ZEICHEN_TEXT = 1500


class ZuVieleTriagefehler(RuntimeError):
    """Raised after the configured consecutive item-error ceiling."""

    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


def lade_prompt(prompts_dir: Path | None = None) -> tuple[str, str]:
    """Return (prompt text, prompt_version) -- checksum scheme of ADR-0004.

    The checksum doubles as the idempotency key: a finding already triaged
    under this exact prompt is never re-sent, and an edited prompt deliberately
    re-triages everything.
    """
    pfad = (prompts_dir or PROMPTS_DIR) / PROMPT_DATEI
    text = pfad.read_text(encoding="utf-8")
    pruefsumme = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
    return text, f"{PROMPT_DATEI}@{pruefsumme}"


def ausgabeschema() -> dict[str, Any]:
    """The forced JSON schema (ADR-0004 point 2).

    `konfidenz` and `anlassart` are string enums rather than numbers or free
    text: the forced-format API rejects `minimum`/`maximum` outright (HTTP 400,
    observed 2026-08-08 on identify), and a free-text occasion type would not
    join with the word list's vocabulary.
    """
    return {
        "type": "object",
        "properties": {
            "relevant": {"type": "boolean"},
            "anlassart": {"type": "string", "enum": ANLASSARTEN},
            "konfidenz": {"type": "string", "enum": KONFIDENZSTUFEN},
            "begruendung": {"type": "string"},
        },
        "required": ["relevant", "anlassart", "konfidenz", "begruendung"],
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
    if not isinstance(daten["relevant"], bool):
        raise TypeError("relevant ist kein Wahrheitswert")
    if not isinstance(daten["begruendung"], str):
        raise TypeError("begruendung ist kein Text")
    if daten["konfidenz"] not in KONFIDENZSTUFEN:
        raise ValueError(f"konfidenz '{daten['konfidenz']}' ist keine bekannte Stufe")
    if daten["anlassart"] not in ANLASSARTEN:
        raise ValueError(f"anlassart '{daten['anlassart']}' ist keine bekannte Art")


def durchgelassen(daten: dict[str, Any], anlassart_wortliste: str | None) -> tuple[bool, str]:
    """Decide admission, and say why in one sentence of plain German.

    The override is the point of this function. A "no" the model itself calls
    `niedrig` is a guess, and the word list -- which reads a different signal,
    the literal wording -- gets to overrule a guess. It cannot overrule a
    confident no, because that would make the stage pointless.

    Returns (admitted, reason). The reason is what a human reads in the report,
    so it names the deciding fact rather than a rule identifier.
    """
    if daten["relevant"]:
        return True, "Modell hält die Meldung für eine Organisations-Meldung mit Anlass."
    if daten["konfidenz"] == "niedrig" and anlassart_wortliste:
        return True, (
            "Modell verneint nur mit niedriger Zuversicht, die Stichwortliste erkennt aber "
            f"den Anlass '{anlassart_wortliste}'. Im Zweifel durchgelassen (ADR-0022)."
        )
    return False, "Modell stuft die Meldung als Rauschen ein."


def _anlassart_zusammenfuehren(
    daten: dict[str, Any], anlassart_wortliste: str | None
) -> str | None:
    """Model answer wins; the word list fills in only where the model has none.

    `unklar` is the model saying it does not know, not an answer -- so the word
    list's literal match is better than nothing there. Where the model names an
    occasion, it read the text and the list only matched a string.
    """
    art = daten["anlassart"]
    if art and art != "unklar":
        return str(art)
    return anlassart_wortliste


# --------------------------------------------------------------------- run

# Idempotent per finding AND prompt version, exactly like identify and classify.
# `findings.anlassart` comes along because the admission decision reads it.
_OFFENE_FUNDE_SQL = """
SELECT f.id AS finding_id, f.titel, f.quelle_url, f.quelle_domain,
       f.roh_text, f.anlassart
FROM findings f
WHERE NOT EXISTS (
    SELECT 1 FROM assessments a
    WHERE a.finding_id = f.id AND a.stufe = ? AND a.prompt_version = ?
)
  -- Age gate, added 10.08.2026. The stage used to judge EVERY unjudged
  -- finding in the database, regardless of age. That was harmless while
  -- collection ran against seven sources; with 42 sources and a 60-day
  -- collection window it put 2.426 findings into a queue whose assessment
  -- would have cost around 36 USD against a 16 USD emergency brake.
  -- What `collect` would no longer fetch should not be paid for either.
  -- NULL is kept on purpose: an unknown date is not an old date, and
  -- dropping it would silently lose findings whose source omits it.
  AND (f.seite_alter IS NULL OR SUBSTR(f.seite_alter, 1, 10) >= DATE('now', ?))
ORDER BY f.id
"""


def _schreibe_urteil(
    conn: sqlite3.Connection,
    *,
    finding_id: int,
    ergebnis: str,
    anlassart: str | None,
    konfidenz: str,
    begruendung: str,
    modell: str | None,
    prompt_version: str,
    run_id: int,
) -> None:
    """Append one triage verdict. Never overwrites -- CLAUDE.md rule 3."""
    conn.execute(
        """INSERT INTO assessments
               (finding_id, stufe, ergebnis, konfidenz, begruendung, anlassart,
                modell, prompt_version, bewertet_am, run_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            finding_id,
            STUFE,
            ergebnis,
            _konfidenz_als_zahl(konfidenz),
            begruendung,
            anlassart,
            modell,
            prompt_version,
            datetime.now(UTC).isoformat(timespec="seconds"),
            run_id,
        ),
    )


# `assessments.konfidenz` is REAL, while the forced format returns words (the
# API rejects numeric bounds in the schema). The mapping lives here, in one
# place, so the ordering in classify's cap can sort on a number.
_KONFIDENZ_ZAHL = {"hoch": 0.9, "mittel": 0.6, "niedrig": 0.3}


def _konfidenz_als_zahl(konfidenz: str) -> float:
    return _KONFIDENZ_ZAHL.get(konfidenz, 0.3)


def run(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    prompts_dir: Path | None = None,
    config_dir: Path | None = None,
    trockenlauf: bool = False,
    claude_adapter: ClaudeCaller | None = None,
) -> dict[str, int]:
    """Triage every finding not yet triaged under the current prompt.

    Returns counts per outcome. `triage.aktiv: false` in config/lauf.yaml turns
    the stage off; every finding then reaches `identify` unfiltered, which is
    the state ADR-0022 describes as "open" and is safe, only more expensive.
    """
    lauf_cfg = lade_yaml("lauf.yaml", config_dir)
    if not bool(lauf_cfg.get("triage", {}).get("aktiv", True)):
        print("[triage] Stufe ist in config/lauf.yaml abgeschaltet -- übersprungen.")
        return {"uebersprungen": 1}

    system_prompt, prompt_version = lade_prompt(prompts_dir)
    schema = ausgabeschema()
    max_folgefehler = max(1, int(lauf_cfg.get("max_folgefehler_ki", 3)))

    max_alter_tage = int(lauf_cfg.get("max_alter_tage", 60))
    funde = conn.execute(
        _OFFENE_FUNDE_SQL, (STUFE, prompt_version, f"-{max_alter_tage} days")
    ).fetchall()

    if trockenlauf:
        for fund in funde:
            print(f"[triage] Trockenlauf Fund {fund['finding_id']} ('{fund['titel']}'):")
            print(f"  System-Prompt-Version: {prompt_version}")
            print(f"  Nutzer-Prompt:\n{_finding_prompt(fund)}")
            print(f"  Schema: {json.dumps(schema, ensure_ascii=False)}")
        return {"trockenlauf_funde": len(funde)}

    adapter = claude_adapter or ClaudeAdapter(conn, run_id, config_dir)
    modell = str(lade_yaml("modelle.yaml", config_dir)["rollen"][ROLLE]["modell"])
    folgefehler = 0
    zaehler: dict[str, int] = {
        "weiter": 0,
        "rauschen": 0,
        "im_zweifel_behalten": 0,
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
                raise ZuVieleTriagefehler(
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
                raise ZuVieleTriagefehler(
                    f"{folgefehler} aufeinanderfolgende ungültige Modellausgaben",
                    retryable=False,
                ) from fehler
            continue

        anlassart_wortliste = fund["anlassart"]
        weiter, grund = durchgelassen(daten, anlassart_wortliste)
        _schreibe_urteil(
            conn,
            finding_id=finding_id,
            ergebnis=ERGEBNIS_WEITER if weiter else ERGEBNIS_RAUSCHEN,
            anlassart=_anlassart_zusammenfuehren(daten, anlassart_wortliste),
            konfidenz=daten["konfidenz"],
            begruendung=f"{grund} {daten['begruendung']}".strip(),
            modell=modell,
            prompt_version=prompt_version,
            run_id=run_id,
        )
        if weiter:
            zaehler["weiter"] += 1
            if not daten["relevant"]:
                zaehler["im_zweifel_behalten"] += 1
        else:
            zaehler["rauschen"] += 1

        conn.commit()
        _item_versuch_beenden(conn, attempt_id, status="success")
        folgefehler = 0

    conn.commit()
    return zaehler


__all__ = [
    "ANLASSARTEN",
    "ERGEBNIS_RAUSCHEN",
    "ERGEBNIS_WEITER",
    "PROMPT_DATEI",
    "ROLLE",
    "STUFE",
    "ZuVieleTriagefehler",
    "ausgabeschema",
    "durchgelassen",
    "lade_prompt",
    "run",
]
