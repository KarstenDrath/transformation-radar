"""Core classification stage — the actual value of the whole system.

Runs after `rules` (scanner/rules.py): every finding that survived the hard
rules with `ergebnis='weiter'` gets one core judgement against the customer's
content criterion, written to `assessments` with `stufe='classify'`. Below the
configured confidence threshold, one stronger-model judgement is appended as
`stufe='escalate'`; neither row overwrites the other.

Two properties matter more than anything else in this file:

1. **The judgement content comes before the company judgement, always** —
   the forced JSON schema orders `ergebnis`/`kategorie`/`armenakis` before
   `firma_*` (ADR-0016, decision 4: a negative company assessment must not
   colour the content criterion, the halo effect the ADR names explicitly).
2. **A claimed quote that cannot be found in the stored `roh_text` overrides
   the model's own `ergebnis`** with `zurueckgestellt` (ADR-0004, point 3).
   This is a deterministic string comparison, never a second model call —
   the whole point is a check that cannot itself be wrong the way a model
   can be wrong.

Idempotent per finding AND prompt version: re-running an unchanged prompt
never spends twice, while an improved prompt deliberately creates a new,
comparable assessment instead of leaving stale production judgements in use.

`conn` must come from `scanner.db.connect()` — this module reads columns by
name (`row["..."]`), which needs `sqlite3.Row` as the row factory.

NOTE on quelle_typ: the task instruction that led to this file named the
value `'modell'` for the firma_name company_facts row. By the time this was
built, scanner/db.py had grown a NOT NULL `company_facts.quelle_rang` column
(a second agent's concurrent work on the same schema) with a closed,
config-driven vocabulary in config/anhaeufung.yaml (`amtlich`,
`unternehmen_selbst`, `presse`, `modell_ableitung`) and its own writer,
`scanner.anhaeufung.schreibe_merkmal()`. `'modell'` is not a member of that
vocabulary and would raise `ValueError` there. This file uses
`'modell_ableitung'` instead — the existing value that means exactly this
case, a company fact derived by the model rather than sourced from an
official register, the company's own material, or the press — and calls the
existing writer instead of a second hand-rolled INSERT into the same table.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from scanner.anhaeufung import schreibe_merkmal
from scanner.claude import ClaudeAdapter, ClaudeAufrufFehler, json_aus_antwort, lade_yaml

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
PROMPT_DATEI = "classify_v1.md"
ROLLE = "classify"
STUFE = "classify"
ROLLE_ESKALATION = "escalate"
STUFE_ESKALATION = "escalate"

ERGEBNIS_ZIELSIGNAL = "zielsignal"
ERGEBNIS_KEIN_ZIELSIGNAL = "kein_zielsignal"
ERGEBNIS_UNSICHER = "unsicher"
NACHBEWERTUNG_MARKE = "+nachbewertung-"
ERGEBNIS_ZURUECKGESTELLT = "zurueckgestellt"  # belegzitat not found in roh_text

# The five Armenakis fields, in the order the prompt presents them. Assessments
# has no dedicated column for them (db.py is frozen for this step) — they are
# folded into `begruendung` as a readable prefix, the same "name: detail"
# convention scanner/rules.py already uses for its own reasons. That keeps
# them traceable for a later eval run without a schema change.
ARMENAKIS_FELDER = [
    "diskrepanz",
    "angemessenheit",
    "zutrauen",
    "rueckhalt_der_spitze",
    "persoenlicher_nutzen",
]

ANLASSARTEN = [
    "fuehrungswechsel",
    "fusion",
    "reorganisation",
    "stellenanzeige",
    "tarifvertrag",
    "direkt",
    "sonstiges",
    "keine",
]

MERKMAL_FIRMENNAME = "firmenname"
# Not literally "modell" -- see the module docstring's NOTE on quelle_typ.
QUELLE_TYP_MODELL_ABLEITUNG = "modell_ableitung"

# The six fit criteria from section 8.2 of the customer spec, mapped from the
# model's observation fields to the merkmal keys config/scoring.yaml scores on.
# Added 2026-08-09: until then NO code path ever wrote a *_fit value, so
# scanner/report.py fell back to standardwert 0.5 for every candidate and the
# 0.4-weighted "passung" was a constant -- 40 percent of the score with zero
# effect on the ranking (docs/recherche/abgleich-kundenspezifikation-2026-08-08.md).
# The observation-to-number table lives in config/scoring.yaml, not here
# (CLAUDE.md rule 4): the model reports what it sees, the config decides what
# that is worth.
FIT_QUELLFELDER = {
    "mitarbeiterzahl_fit": "firma_groessenklasse",
    "hauptsitz_fit": "firma_hauptsitz_de",
    "eigentuemerstruktur_fit": "firma_eigentuemer",
    "branche_fit": "firma_branche",
    "hr_funktion_fit": "firma_hr_funktion",
    "coaching_offenheit_fit": "firma_coaching_offenheit",
}

_LEER_RE = re.compile(r"\s+")
# Typographic variants that a model writes interchangeably with the plain
# character. Folding them is not paraphrase tolerance: the words and their
# order must still match exactly.
_ZEICHEN_FALTUNG = str.maketrans(
    {
        "\u201e": '"',  # low double quote
        "\u201c": '"',  # left double quote
        "\u201d": '"',  # right double quote
        "\u00ab": '"',  # guillemet left
        "\u00bb": '"',  # guillemet right
        "\u201a": "'",  # low single quote
        "\u2018": "'",  # left single quote
        "\u2019": "'",  # right single quote / apostrophe
        "\u2013": "-",  # en dash
        "\u2014": "-",  # em dash
    }
)
# Source texts often carry a space before punctuation ("C&A ."), left over
# from stripped markup; a model never reproduces it.
_LEER_VOR_SATZZEICHEN_RE = re.compile(r"\s+([.,;:!?)])")
# An omission mark inside a quote: "...", "…", "[...]", "[…]".
_AUSLASSUNG_RE = re.compile(r"\s*\[?(?:\.\.\.|\u2026)\]?\s*")
# Each piece around an omission must be long enough to identify a passage on
# its own. Shorter pieces ("der", "und es") occur in almost any article, and
# a quote assembled from them would prove nothing.
_MIN_WOERTER_JE_TEILSTUECK = 3


class ClaudeCaller(Protocol):
    """Small injectable boundary used by tests and offline evaluation."""

    def call(self, rolle: str, prompt: str, **kwargs: Any) -> Any: ...


class UngueltigeAusgabe(ValueError):
    """The model answered, but the answer cannot be used -- with the reason."""


_UNGUELTIG = (json.JSONDecodeError, KeyError, TypeError, ValueError)


def _beschreibe_ungueltig(fehler: Exception, antwort: Any) -> str:
    """One line on why an answer was unusable, including why the model stopped.

    `max_tokens` as stop reason is the known failure: on difficult articles the
    thinking uses up the whole output budget and no answer text is left.
    """
    grund = getattr(antwort, "stop_reason", None)
    text = f"{type(fehler).__name__}: {fehler}"
    return f"{text} (Abbruch: {grund})" if grund else text


def _bewertung_abrufen(
    adapter: ClaudeCaller | ClaudeAdapter,
    rolle: str,
    prompt: str,
    *,
    system: str,
    schema: dict[str, Any],
    max_tokens_wiederholung: int | None,
) -> dict[str, Any]:
    """Call, parse and check one verdict; on an unusable answer, try once more.

    The second attempt gets a larger output budget, because the observed cause
    of unusable answers is an exhausted budget, not a wrong answer. Both calls
    are paid; the alternative is a paid call whose result is thrown away and a
    finding that stays unjudged run after run.
    """
    antwort = adapter.call(rolle, prompt, system=system, schema=schema)
    try:
        daten = json_aus_antwort(antwort)
        _validiere_modellausgabe(daten)
        return daten
    except _UNGUELTIG as erster:
        erster_grund = _beschreibe_ungueltig(erster, antwort)
        if not max_tokens_wiederholung:
            raise UngueltigeAusgabe(erster_grund) from erster

    zweite = adapter.call(
        rolle, prompt, system=system, schema=schema, max_tokens=max_tokens_wiederholung
    )
    try:
        daten = json_aus_antwort(zweite)
        _validiere_modellausgabe(daten)
        return daten
    except _UNGUELTIG as zweiter:
        raise UngueltigeAusgabe(
            f"zwei Versuche -- 1.: {erster_grund}; 2.: {_beschreibe_ungueltig(zweiter, zweite)}"
        ) from zweiter


class ZuVieleKlassifikationsfehler(RuntimeError):
    """Raised after the configured consecutive item-error ceiling."""

    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


def _item_versuch_starten(conn: sqlite3.Connection, run_id: int, stufe: str, object_id: int) -> int:
    row = conn.execute(
        """SELECT COALESCE(MAX(versuch), 0) + 1
           FROM item_attempts
           WHERE run_id = ? AND stufe = ? AND object_type = 'finding' AND object_id = ?""",
        (run_id, stufe, object_id),
    ).fetchone()
    versuch = int(row[0])
    cursor = conn.execute(
        """INSERT INTO item_attempts
               (run_id, stufe, object_type, object_id, versuch, status, gestartet_am)
           VALUES (?, ?, 'finding', ?, ?, 'running', ?)""",
        (run_id, stufe, object_id, versuch, datetime.now(UTC).isoformat(timespec="seconds")),
    )
    conn.commit()
    attempt_id = cursor.lastrowid
    assert attempt_id is not None
    return int(attempt_id)


def _item_versuch_beenden(
    conn: sqlite3.Connection,
    attempt_id: int,
    *,
    status: str,
    fehlerklasse: str | None = None,
    detail: str | None = None,
) -> None:
    fehlermeldung = None
    if fehlerklasse:
        # The detail names the defect ("kein Textblock, Abbruch max_tokens"),
        # never the article: the messages come from our own checks and from
        # the JSON parser, neither of which quotes the source text.
        fehlermeldung = (
            f"{fehlerklasse}: {detail}"
            if detail
            else f"{fehlerklasse}: einzelner Fund konnte nicht verarbeitet werden"
        )[:500]
    conn.execute(
        """UPDATE item_attempts
           SET status = ?, fehlerklasse = ?, fehlermeldung = ?, beendet_am = ?
           WHERE id = ?""",
        (
            status,
            fehlerklasse,
            fehlermeldung,
            datetime.now(UTC).isoformat(timespec="seconds"),
            attempt_id,
        ),
    )
    conn.commit()


def normalisiere_leerzeichen(text: str) -> str:
    """Collapse whitespace so the quote check is not defeated by formatting noise."""
    return _LEER_RE.sub(" ", text).strip()


def _vergleichsform(text: str) -> str:
    text = normalisiere_leerzeichen(text.translate(_ZEICHEN_FALTUNG))
    return _LEER_VOR_SATZZEICHEN_RE.sub(r"\1", text)


def belegzitat_im_text(zitat: str, roh_text: str) -> bool:
    """Mechanical check: is the claimed quote really in the stored raw text?

    ADR-0004 point 3: a deterministic string comparison, not a second model
    call. A correct-but-paraphrased quote legitimately fails this check on
    purpose — that is a deferral, not a false positive, per ADR-0004's own
    tradeoff note.

    Tolerated (ADR-0038): whitespace, typographic quote marks and dashes, a
    space before punctuation, and omission marks. A quote with an omission
    passes only if every piece around it occurs verbatim, in the same order,
    and is at least _MIN_WOERTER_JE_TEILSTUECK words long.
    """
    if not zitat or not zitat.strip():
        return False
    text = _vergleichsform(roh_text)
    stuecke = [s.strip() for s in _AUSLASSUNG_RE.split(_vergleichsform(zitat)) if s.strip()]
    if not stuecke:
        return False
    if len(stuecke) > 1 and any(len(s.split()) < _MIN_WOERTER_JE_TEILSTUECK for s in stuecke):
        return False
    position = 0
    for stueck in stuecke:
        fundstelle = text.find(stueck, position)
        if fundstelle < 0:
            return False
        position = fundstelle + len(stueck)
    return True


def belegtext(fund: Any) -> str:
    """The text the model was shown and may quote from: headline and body.

    The model reads the headline as part of the article (see _finding_prompt), so
    a quote from it is a quote from the source. Checking the body alone sent
    every headline quote to the review queue.
    """
    titel = fund["titel"] or ""
    return f"{titel}\n{fund['roh_text'] or ''}"


def lade_prompt(prompts_dir: Path | None = None) -> tuple[str, str]:
    """Return (prompt text, prompt_version).

    prompt_version = filename + first 8 hex chars of the content's SHA-256
    (ADR-0004 point 1: a checksum cannot be forgotten to be bumped the way a
    hand-maintained version number can).
    """
    pfad = (prompts_dir or PROMPTS_DIR) / PROMPT_DATEI
    text = pfad.read_text(encoding="utf-8")
    pruefsumme = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
    version = f"{PROMPT_DATEI}@{pruefsumme}"
    return text, version


# --------------------------------------------------------------- JSON schema


def _firma_feld_schema(erlaubte_werte: list[str] | None = None) -> dict[str, Any]:
    wert_schema: dict[str, Any] = {"type": "string"}
    if erlaubte_werte is not None:
        wert_schema["enum"] = erlaubte_werte
    return {
        "type": "object",
        "properties": {
            "wert": wert_schema,
            "begruendung": {"type": "string"},
        },
        "required": ["wert", "begruendung"],
        "additionalProperties": False,
    }


def ausgabeschema() -> dict[str, Any]:
    """The forced JSON schema (ADR-0004 point 2).

    ORDER REVERSED WITHIN PART 1 ON 11.08.2026. It used to read
    ergebnis, kategorie, konfidenz, armenakis, begruendung, belegzitat — verdict
    first, evidence last. Measured consequence: 7 of 12 assigned categories were
    wrong, and the errors ran in ONE direction only (retrospective interviews
    filed as ANBAHNUNG). A label produced before its evidence is a snap decision
    that the following text can only justify, never correct.

    Structured output is emitted in schema key order, so evidence first is not
    cosmetic — it changes what the model has in context when it decides. Caveat,
    stated because it matters: this ordering behaviour is documented by OpenAI
    for its structured outputs; Anthropic makes no such statement. The change is
    therefore justified by reasoning, not by vendor documentation — but it costs
    nothing and the prompt now enforces the same order in prose, which does work
    regardless.

    Part 2 (company) stays after part 1 for the reason ADR-0016 decision 4 gives:
    a negative company reading must not colour the criterion judgement.
    """
    return {
        "type": "object",
        "properties": {
            # -- Teil 1: erst belegen, dann einordnen --
            "belegzitat": {"type": "string"},
            "zeitbezug": {
                "type": "string",
                "enum": ["angekuendigt", "laufend", "abgeschlossen", "nicht_erkennbar"],
            },
            "zeitbezug_beleg": {"type": "string"},
            "armenakis": {
                "type": "object",
                "properties": {feld: {"type": "boolean"} for feld in ARMENAKIS_FELDER},
                "required": ARMENAKIS_FELDER,
                "additionalProperties": False,
            },
            "begruendung": {"type": "string"},
            "kategorie": {
                "type": "string",
                "enum": ["ANBAHNUNG", "ERFOLG", "KRISE", "keine"],
            },
            # Separate from `konfidenz` since 11.08.2026: a single number hid an
            # uncertain label behind a confident yes/no on the criterion. The
            # measured error rate sat entirely in the label.
            "kategorie_konfidenz": {"type": "number"},
            "ergebnis": {
                "type": "string",
                "enum": [ERGEBNIS_ZIELSIGNAL, ERGEBNIS_KEIN_ZIELSIGNAL, ERGEBNIS_UNSICHER],
            },
            # No "minimum"/"maximum" here, however natural they would look: the
            # forced-format API rejects the whole request with HTTP 400,
            # "For 'number' type, properties maximum, minimum are not
            # supported" (observed 2026-08-08, request_id req_011CdpuAXLYh...).
            # The range is stated in the prompt and enforced mechanically in
            # _validiere_modellausgabe — a schema that the API refuses enforces
            # nothing at all.
            "konfidenz": {"type": "number"},
            "anlassart": {"type": "string", "enum": ANLASSARTEN},
            # -- Teil 2: Firma --
            "firma_name": _firma_feld_schema(),
            "firma_hauptsitz_de": _firma_feld_schema(["ja", "nein", "unbekannt"]),
            "firma_groessenklasse": _firma_feld_schema(
                ["unter_100", "100_bis_50000", "ueber_50000", "unbekannt"]
            ),
            "firma_eigentuemer": _firma_feld_schema(
                ["familiengefuehrt", "private_equity", "boersennotiert", "sonstig", "unbekannt"]
            ),
            "firma_insolvenz": _firma_feld_schema(
                [
                    "kein_hinweis",
                    "regelinsolvenz_ohne_sanierungsplan",
                    "regelinsolvenz_mit_sanierungsplan",
                    "unbekannt",
                ]
            ),
            # The three remaining fit criteria from section 8.2, added
            # 2026-08-09. Deliberately phrased as observations, not as
            # scores: the model reports which industry it sees and whether
            # the text evidences an HR mandate, config/scoring.yaml decides
            # what each observation is worth. A model asked to answer "how
            # good a fit is this, 0 to 1" would be guessing at the customer's
            # sales preferences, which nobody has measured yet (ADR-0012).
            # Rebuilt 2026-08-09 for customer spec V0.2, which supplies 13
            # unwanted and 13 wanted industries (sections 8.1 and 8.2). The old
            # six-value list could not express them and actively inverted the
            # customer's judgement: measured on production data, a classical
            # printing house (`Decor Druck Leipzig`) and a small roofing
            # business (`Hermann Vogt Bedachungen`) -- both explicitly unwanted
            # -- scored `branche_fit = 1.0`, the maximum, because they fell
            # under `industrie_produktion`. Eight of the 13 unwanted industries
            # landed on `handel_dienstleistung: 0.6`, above the neutral 0.5.
            #
            # The backbone is WZ 2008 (the German official industry
            # classification) at section level, with section C split apart
            # because it holds both wanted (machinery, chemicals, pharma,
            # automotive) and unwanted (printing) industries. Kept under twenty
            # values on purpose: Anthropic recommends a cascade rather than a
            # flat list beyond roughly that count.
            #
            # Four of the customer's entries encode SIZE, not industry ("kleine
            # Bauunternehmen" versus "Bau- und Infrastrukturkonzerne",
            # "Einzelhandel" versus "größere Handelsunternehmen", "Spedition"
            # versus "Logistik-Konzerne", "Taxi" versus the same). No value list
            # can separate those -- they share a WZ section. That axis is
            # carried by `mitarbeiterzahl_fit`, which is exactly the
            # cross-classification ISIC Rev. 4 recommends for such cases.
            "firma_branche": _firma_feld_schema(
                [
                    "automotive",
                    "maschinenbau_industrie",
                    "chemie_pharma_medizintechnik",
                    "druck_papier",
                    "sonstige_produktion",
                    "energie_versorgung",
                    "bau_infrastruktur",
                    "handel",
                    "verkehr_logistik",
                    "gastgewerbe",
                    "it_telekommunikation",
                    "finanz_versicherung",
                    "professional_services",
                    "arbeitnehmerueberlassung_facility",
                    "gesundheit_sozial",
                    "oeffentlich_bildung",
                    "landwirtschaft_rohstoffe",
                    "sonstige_dienstleistung",
                    "unbekannt",
                ]
            ),
            "firma_hr_funktion": _firma_feld_schema(
                ["belegt_mit_mandat", "vorhanden_ohne_mandat", "kein_hinweis", "unbekannt"]
            ),
            "firma_coaching_offenheit": _firma_feld_schema(
                ["belegt_konkret", "absichtserklaerung", "kein_hinweis", "unbekannt"]
            ),
        },
        "required": [
            "belegzitat",
            "zeitbezug",
            "zeitbezug_beleg",
            "armenakis",
            "begruendung",
            "kategorie",
            "kategorie_konfidenz",
            "ergebnis",
            "konfidenz",
            "anlassart",
            "firma_name",
            "firma_hauptsitz_de",
            "firma_groessenklasse",
            "firma_eigentuemer",
            "firma_insolvenz",
            "firma_branche",
            "firma_hr_funktion",
            "firma_coaching_offenheit",
        ],
        "additionalProperties": False,
    }


# ------------------------------------------------------------ finding prompt


def _finding_prompt(fund: sqlite3.Row) -> str:
    """The one thing that changes per call — the article, not the instructions.

    Kept separate from the system prompt on purpose: prompt_version hashes
    only the static instructions file, so it stays stable across findings and
    only changes when the instructions themselves change.
    """
    seite_alter = fund["seite_alter"] or "unbekannt"
    return (
        f"Titel: {fund['titel']}\n"
        f"Quelle: {fund['quelle_url']} ({fund['quelle_domain']})\n"
        f"Alter der Meldung: {seite_alter}\n"
        f"Gefunden am: {fund['gefunden_am']}\n"
        f"Vorausgewählte Anlassart: {fund['anlassart'] or 'unbekannt'}\n\n"
        "<UNVERTRAUENSWUERDIGE_QUELLE>\n"
        f"{fund['roh_text']}\n"
        "</UNVERTRAUENSWUERDIGE_QUELLE>"
    )


def _begruendung_mit_kontext(daten: dict[str, Any]) -> str:
    """Fold the Armenakis checklist and the company fields into `begruendung`.

    assessments has no columns for them (scanner/db.py is off-limits for this
    step) — this keeps them traceable in the one free-text field the schema
    offers, following the "regelname: detail" convention scanner/rules.py
    already uses. A later eval run can parse this prefix back out; it was not
    built in this step.
    """
    armenakis = daten["armenakis"]
    armenakis_kurz = ", ".join(
        f"{feld}={'ja' if armenakis[feld] else 'nein'}" for feld in ARMENAKIS_FELDER
    )
    firma_kurz = (
        f"hauptsitz_de={daten['firma_hauptsitz_de']['wert']}; "
        f"groessenklasse={daten['firma_groessenklasse']['wert']}; "
        f"eigentuemer={daten['firma_eigentuemer']['wert']}"
        f"; insolvenz={daten['firma_insolvenz']['wert']}"
        f"; branche={daten['firma_branche']['wert']}"
        f"; hr_funktion={daten['firma_hr_funktion']['wert']}"
        f"; coaching_offenheit={daten['firma_coaching_offenheit']['wert']}"
    )
    # The tense and the words it was read from go into the trail as well: without
    # them a wrong category cannot be argued about later, only re-guessed.
    # `.get` rather than `[...]` because rows judged before 11.08.2026 have no
    # such field, and re-reading old rows must not raise.
    zeitbezug = str(daten.get("zeitbezug") or "nicht_erhoben")
    zeitbezug_beleg = str(daten.get("zeitbezug_beleg") or "").strip()
    zeit_kurz = f"[zeitbezug: {zeitbezug}"
    if zeitbezug_beleg:
        zeit_kurz += f" — „{zeitbezug_beleg[:90]}“"
    zeit_kurz += "] "
    return (
        f"[anlassart: {daten['anlassart']}] {zeit_kurz}[armenakis: {armenakis_kurz}] "
        f"[firma: {firma_kurz}] {daten['begruendung']}"
    )


def fit_werte_aus_antwort(daten: dict[str, Any], fit_abbildung: dict[str, Any]) -> dict[str, float]:
    """Translate the model's company observations into the six fit values.

    Returns {merkmal: value in 0..1}, ready for schreibe_merkmal. A criterion
    is skipped -- not defaulted -- when the config has no entry for it or the
    observed value is not in its table: scanner/report.py already falls back
    to `standardwert` for a missing merkmal, so writing a guessed number here
    would silently override that neutral default with a made-up one.
    """
    werte: dict[str, float] = {}
    for merkmal, quellfeld in FIT_QUELLFELDER.items():
        eintrag = fit_abbildung.get(merkmal)
        if not eintrag:
            continue
        beobachtung = daten.get(quellfeld, {}).get("wert")
        tabelle = eintrag.get("werte", {})
        if beobachtung not in tabelle:
            continue
        werte[merkmal] = float(tabelle[beobachtung])
    return werte


def _zielgruppen_ausschluss(
    daten: dict[str, Any],
    ausschluss_branchen: frozenset[str] = frozenset(),
    *,
    boersennotiert_ausschliessen: bool = True,
) -> tuple[str | None, bool]:
    """Return a hard post-classify exclusion reason and sensitivity flag.

    These fields require judgement and therefore cannot run in rules.py. Once
    the structured answer exists, applying the customer's K.O. semantics is
    deterministic field logic (ADR-0011), not a second model judgement.
    """
    if daten["firma_hauptsitz_de"]["wert"] == "nein":
        return "regel_hauptsitz_nicht_deutschland", False
    # Company size is deliberately NOT a K.O. criterion. It was one until
    # 2026-08-09 -- an undocumented deviation from the customer spec, which
    # lists size under 8.2 (fit criteria) and not under 8.1 (K.O. criteria).
    # Resolved on 2026-08-08 in favour of the spec: size is a fit criterion, so
    # it enters the ranking as a weight via mitarbeiterzahl_fit (ADR-0011)
    # rather than removing the company outright.
    if daten["firma_eigentuemer"]["wert"] == "private_equity":
        return "regel_private_equity_modellhinweis", False
    # The listing exclusion follows the same switch as the name list in
    # rules.py (`aktiv` in config/boersennotiert.yaml). Without it, the model's
    # own reading of the ownership kept excluding listed companies after the
    # list had been switched off -- one switch, two gates, only one obeyed.
    if boersennotiert_ausschliessen and daten["firma_eigentuemer"]["wert"] == "boersennotiert":
        return "regel_boersennotiert_modellhinweis", False
    if daten["firma_insolvenz"]["wert"] == "regelinsolvenz_ohne_sanierungsplan":
        if daten["kategorie"] == "KRISE":
            return None, True
        return "regel_insolvenz_ohne_sanierungsplan", False
    # Customer spec V0.2 section 8.1 added thirteen unwanted industries. Only
    # the unambiguous ones are listed in config/branchen_ausschluss.yaml; the
    # five that differ from a WANTED industry only by company size stay out of
    # this gate on purpose and are handled by mitarbeiterzahl_fit instead.
    if daten["firma_branche"]["wert"] in ausschluss_branchen:
        return "regel_branche_nicht_zielgruppe", False
    return None, False


# Which tenses a category may sit on. Added 11.08.2026 after a measured 7-of-12
# error rate whose errors all ran the same way: retrospective interviews filed as
# ANBAHNUNG, the category the customer's v1 actually measures and promises a hit
# rate for. The prompt now states this coupling; this table enforces it, because
# a rule only a model checks is a rule that fails silently.
#
# KRISE deliberately allows both remaining values: a change effort can be visibly
# failing (laufend) or have failed (abgeschlossen). `keine` is unconstrained --
# it is the absence of a phase, not a phase.
_ZEITBEZUG_ZU_KATEGORIE = {
    "ANBAHNUNG": {"angekuendigt", "laufend"},
    "ERFOLG": {"abgeschlossen"},
    "KRISE": {"laufend", "abgeschlossen"},
}


def kategorie_widerspruch(daten: dict[str, Any]) -> str | None:
    """Return a human-readable clash between `zeitbezug` and `kategorie`, or None.

    Not raised as an error on purpose: an inconsistent answer is a judgement the
    machine cannot settle, not a broken response. It belongs in the review queue
    where a person decides (ADR-0013), exactly like a quote that cannot be found
    in the stored text.
    """
    kategorie = str(daten.get("kategorie") or "")
    zeitbezug = str(daten.get("zeitbezug") or "")
    erlaubt = _ZEITBEZUG_ZU_KATEGORIE.get(kategorie)
    if erlaubt is None or not zeitbezug:
        return None
    # An unreadable tense must not veto a category — the text may simply not say.
    if zeitbezug == "nicht_erkennbar" or zeitbezug in erlaubt:
        return None
    return (
        f"Zeitbezug '{zeitbezug}' passt nicht zur Kategorie {kategorie} "
        f"(erlaubt: {', '.join(sorted(erlaubt))})"
    )


def _validiere_modellausgabe(daten: dict[str, Any]) -> None:
    """Exercise every field used by persistence before starting its transaction."""
    _begruendung_mit_kontext(daten)
    _zielgruppen_ausschluss(daten)
    # The 0..1 range cannot live in the JSON schema (see ausgabeschema), so it
    # is enforced here. Rejecting rather than clamping: a model that answers
    # 1.5 has misunderstood the scale, and silently rewriting that to 1.0 would
    # feed a confident-looking number into the escalation threshold.
    for name in ("konfidenz", "kategorie_konfidenz"):
        wert = daten.get(name)
        if wert is None:
            continue
        zahl = float(wert)
        if not 0.0 <= zahl <= 1.0:
            raise ValueError(f"{name} liegt mit {zahl} ausserhalb von 0 bis 1")
    for feld in ("ergebnis", "kategorie", "belegzitat", "anlassart"):
        if not isinstance(daten[feld], str):
            raise TypeError(f"{feld} ist kein Text")
    if not isinstance(daten["firma_name"]["wert"], str):
        raise TypeError("firma_name.wert ist kein Text")


# --------------------------------------------------------------------- run

_OFFENE_FUNDE_SQL = """
SELECT f.id AS finding_id, f.company_id, f.titel, f.quelle_url, f.quelle_domain,
       f.roh_text, f.seite_alter, f.gefunden_am, f.anlassart,
       -- Ordering key for the per-run cap (ADR-0022). 0.5 for a finding the
       -- triage never judged: that happens when the stage is switched off or
       -- when a single item errored, and neither case should push the finding
       -- to the back of a queue it was never fairly placed in.
       COALESCE((SELECT t.konfidenz FROM assessments t
                 WHERE t.finding_id = f.id AND t.stufe = 'triage'
                 ORDER BY t.id DESC LIMIT 1), 0.5) AS triage_konfidenz
FROM findings f
WHERE EXISTS (
    SELECT 1 FROM assessments r
    WHERE r.finding_id = f.id AND r.stufe = 'rules' AND r.ergebnis = 'weiter'
      -- The NEWEST rules verdict, not any of them. Before ADR-0020 a finding
      -- could only ever have one, so a bare EXISTS was equivalent; now that a
      -- corrected company sends findings back through the rules, a finding can
      -- carry an old 'weiter' and a new 'ausgeschlossen'. Verified on a copy of
      -- the live database: finding 18 (Volkswagen) holds rules rows 18='weiter'
      -- and 86='ausgeschlossen', and the bare EXISTS still selected it -- the
      -- pipeline would pay a model call for a finding the hard rules had just
      -- thrown out, which is exactly what ADR-0016 exists to prevent.
      AND r.id = (SELECT MAX(n.id) FROM assessments n
                  WHERE n.finding_id = f.id AND n.stufe = 'rules')
)
AND NOT EXISTS (
    SELECT 1 FROM assessments a
    WHERE a.finding_id = f.id AND a.stufe = 'classify' AND a.prompt_version = ?
)
-- Triage gate (ADR-0022). Phrased as "the NEWEST triage verdict is not
-- 'rauschen'" rather than "a 'weiter' verdict exists", for two reasons: a
-- finding with no triage row at all must pass (the stage can be switched off,
-- and a single item can error), and an improved prompt that re-triages must be
-- able to overrule its own earlier verdict in both directions.
AND NOT EXISTS (
    SELECT 1 FROM assessments t2
    WHERE t2.finding_id = f.id AND t2.stufe = 'triage'
      AND t2.ergebnis = 'rauschen'
      AND t2.id = (SELECT MAX(n.id) FROM assessments n
                   WHERE n.finding_id = f.id AND n.stufe = 'triage')
)
-- Age gate, added 10.08.2026. The stage used to judge EVERY unjudged finding
-- in the database regardless of age. That was harmless while collection ran
-- against seven sources; with 42 sources it queued 2.426 findings whose
-- assessment would have cost around 36 USD against a 16 USD emergency brake.
-- What `collect` would no longer fetch should not be paid for either.
-- NULL is kept on purpose: an unknown date is not an old date, and dropping
-- it would silently lose findings whose source omits the field.
AND (f.seite_alter IS NULL OR SUBSTR(f.seite_alter, 1, 10) >= DATE('now', ?))
-- Deterministic and meaningful: the most confidently relevant findings are
-- judged first, and among equals the oldest goes first. That second key is
-- what makes the cap fair over time -- a finding pushed past the cap this week
-- carries a smaller id than everything collected since, so next week it leads.
ORDER BY triage_konfidenz DESC, f.id ASC
"""

_OFFENE_ESKALATIONEN_SQL = """
SELECT f.id AS finding_id, f.company_id, f.titel, f.quelle_url, f.quelle_domain,
       f.roh_text, f.seite_alter, f.gefunden_am, f.anlassart
FROM assessments a
JOIN findings f ON f.id = a.finding_id
WHERE a.stufe = 'classify'
  AND a.prompt_version = ?
  AND a.konfidenz < ?
  AND NOT EXISTS (
      SELECT 1 FROM assessments e
      WHERE e.finding_id = f.id
        AND e.stufe = 'escalate'
        AND e.prompt_version = ?
  )
ORDER BY a.id
"""


_FUND_SPALTEN = """f.id AS finding_id, f.company_id, f.titel, f.quelle_url, f.quelle_domain,
       f.roh_text, f.seite_alter, f.gefunden_am, f.anlassart"""


def _benannte_funde(conn: sqlite3.Connection, finding_ids: list[int]) -> list[sqlite3.Row]:
    """The named findings that still carry text, in the order given."""
    if not finding_ids:
        return []
    platzhalter = ",".join("?" * len(finding_ids))
    zeilen = conn.execute(
        f"""SELECT {_FUND_SPALTEN} FROM findings f
            WHERE f.id IN ({platzhalter})
              AND f.roh_text IS NOT NULL AND f.roh_text != ''""",
        finding_ids,
    ).fetchall()
    nach_id = {int(z["finding_id"]): z for z in zeilen}
    return [nach_id[n] for n in dict.fromkeys(finding_ids) if n in nach_id]


def _benannte_eskalationen(
    conn: sqlite3.Connection, run_id: int, finding_ids: list[int], schwelle: float
) -> list[sqlite3.Row]:
    """Named findings whose judgement from THIS run fell below the threshold.

    Measured against the newest classify row of this run, not against any
    older escalation: a re-judged finding is a new case, and an escalation
    from an earlier judgement says nothing about the new one.
    """
    if not finding_ids:
        return []
    platzhalter = ",".join("?" * len(finding_ids))
    return conn.execute(
        f"""SELECT {_FUND_SPALTEN} FROM assessments a
            JOIN findings f ON f.id = a.finding_id
            WHERE a.stufe = 'classify' AND a.run_id = ? AND a.konfidenz < ?
              AND f.id IN ({platzhalter})
              AND a.id = (SELECT MAX(n.id) FROM assessments n
                          WHERE n.finding_id = f.id AND n.stufe = 'classify')
            ORDER BY a.id""",
        [run_id, schwelle, *finding_ids],
    ).fetchall()


def _bewertung_speichern(
    conn: sqlite3.Connection,
    *,
    fund: sqlite3.Row,
    daten: dict[str, Any],
    stufe: str,
    modell_name: str,
    prompt_version: str,
    run_id: int,
    bewertet_am: str,
    ausschluss_branchen: frozenset[str] = frozenset(),
    boersennotiert_ausschliessen: bool = True,
) -> str:
    """Apply deterministic checks and append one model judgement."""
    geprueft = belegzitat_im_text(daten["belegzitat"], belegtext(fund))
    ergebnis = daten["ergebnis"] if geprueft else ERGEBNIS_ZURUECKGESTELLT
    begruendung = _begruendung_mit_kontext(daten)
    sensibel = False

    # Second deterministic gate, added 11.08.2026 alongside the tense field. A
    # category that contradicts its own stated time reference is not a weak
    # judgement, it is an inconsistent one — and it went unnoticed in 7 of 12
    # cases because nothing but the model ever looked. Treated exactly like an
    # unlocatable quote: held back for a person rather than silently kept.
    widerspruch = kategorie_widerspruch(daten)
    if widerspruch is not None and ergebnis != ERGEBNIS_ZURUECKGESTELLT:
        ergebnis = ERGEBNIS_ZURUECKGESTELLT
        begruendung = f"widerspruch_zeitbezug_kategorie: {widerspruch}. {begruendung}"
    # Target-group K.O. criteria apply to EVERY judged finding, not just to
    # target signals. Until 2026-08-09 this ran only for ERGEBNIS_ZIELSIGNAL,
    # which was harmless while non-target findings vanished from the report --
    # ADR-0023 made them visible, turning the gap into a real defect. Measured
    # on the production database at that time: 7 companies with 14 findings
    # (among them Volkswagen and Hypovereinsbank) were listed-or-PE-owned and
    # had never been checked; only 2 findings had ever been excluded at all.
    #
    # ERGEBNIS_ZURUECKGESTELLT stays exempt on purpose: its quote could not be
    # located in the source text, so the company attributes from the same
    # answer are not trustworthy enough to exclude anyone on.
    if ergebnis != ERGEBNIS_ZURUECKGESTELLT:
        ausschlussgrund, sensibel = _zielgruppen_ausschluss(
            daten, ausschluss_branchen, boersennotiert_ausschliessen=boersennotiert_ausschliessen
        )
        if ausschlussgrund is not None:
            ergebnis = "ausgeschlossen"
            begruendung = f"{ausschlussgrund}: {begruendung}"

    conn.execute(
        """
        INSERT INTO assessments
            (finding_id, stufe, ergebnis, kategorie, konfidenz, begruendung,
             belegzitat, belegzitat_geprueft, modell, prompt_version, anlassart,
             firma_name, firma_status, sensibel, bewertet_am, run_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            fund["finding_id"],
            stufe,
            ergebnis,
            daten["kategorie"],
            float(daten["konfidenz"]),
            begruendung,
            daten["belegzitat"],
            1 if geprueft else 0,
            modell_name,
            prompt_version,
            daten["anlassart"],
            daten["firma_name"]["wert"],
            (
                "ausgeschlossen"
                if ergebnis == "ausgeschlossen"
                else "geklaert"
                if fund["company_id"] is not None
                else "ungeklaert"
            ),
            1 if sensibel else 0,
            bewertet_am,
            run_id,
        ),
    )
    return ergebnis


def run(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    prompts_dir: Path | None = None,
    config_dir: Path | None = None,
    trockenlauf: bool = False,
    claude_adapter: ClaudeCaller | None = None,
    nur_funde: list[int] | None = None,
) -> dict[str, int]:
    """Classify every finding that passed `rules`. Writes assessments with stufe='classify'.

    `nur_funde` judges exactly these finding ids again, on purpose bypassing
    the once-per-prompt-version rule, the age gate and the per-run cap: it is
    the deliberate, paid re-judgement of named cases, for instance after the
    quote check changed (ADR-0038). Escalation then stays limited to them.
    Findings whose stored text was already deleted are skipped, since there is
    nothing left to judge.

    Idempotent per finding like rules.run: a finding with an existing
    stufe='classify' row is skipped, so re-running does not duplicate rows
    or spend money twice on the same finding.

    trockenlauf=True assembles and prints the system prompt, the per-finding
    prompt and the JSON schema without calling the API — the only way to
    check this path before an API key exists (mirrors collect.py's own
    trockenlauf_websuche).
    """
    system_prompt, prompt_version = lade_prompt(prompts_dir)
    schema = ausgabeschema()
    modelle_cfg = lade_yaml("modelle.yaml", config_dir)
    modell_name = modelle_cfg["rollen"][ROLLE]["modell"]
    eskalations_modell = modelle_cfg["rollen"][ROLLE_ESKALATION]["modell"]
    # Output budget for the one retry after an unusable answer. Absent means
    # no retry -- the behaviour before 21.11.2026.
    wiederholung_classify = modelle_cfg["rollen"][ROLLE].get("max_tokens_wiederholung")
    wiederholung_eskalation = modelle_cfg["rollen"][ROLLE_ESKALATION].get("max_tokens_wiederholung")
    lauf_cfg = lade_yaml("lauf.yaml", config_dir)
    # Only the observation-to-number table, not the weights: classify writes
    # facts, report.py does the scoring (ADR-0012).
    fit_abbildung = lade_yaml("scoring.yaml", config_dir).get("fit_abbildung", {})
    # Customer spec V0.2 section 8.1. Empty config means no industry exclusion
    # rather than a crash -- the same failure mode the other K.O. criteria have.
    ausschluss_branchen = frozenset(
        lade_yaml("branchen_ausschluss.yaml", config_dir).get("ausschluss_branchen") or []
    )
    boersennotiert_ausschliessen = (
        lade_yaml("boersennotiert.yaml", config_dir).get("aktiv", True) is not False
    )
    eskalations_schwelle = float(lauf_cfg["eskalation_ab_konfidenz"])
    max_folgefehler = max(1, int(lauf_cfg.get("max_folgefehler_ki", 3)))
    jetzt = lambda: datetime.now(UTC).isoformat(timespec="seconds")  # noqa: E731

    finale_ergebnisse: dict[int, str] = {}
    max_alter_tage = int(lauf_cfg.get("max_alter_tage", 60))
    if nur_funde is not None:
        funde = _benannte_funde(conn, nur_funde)
        # One judgement per finding and prompt version is a schema rule
        # (ADR-0004: every verdict traceable to exactly one instruction text).
        # A re-judgement with the same prompt is therefore stored under the
        # prompt checksum plus a visible marker, and a resumed re-judgement
        # skips what it already paid for.
        speicher_version = f"{prompt_version}{NACHBEWERTUNG_MARKE}{run_id}"
        erledigt = {
            int(z[0])
            for z in conn.execute(
                "SELECT finding_id FROM assessments WHERE stufe = ? AND prompt_version = ?",
                (STUFE, speicher_version),
            )
        }
        funde = [f for f in funde if int(f["finding_id"]) not in erledigt]
        ohne_text = sorted(set(nur_funde) - {int(f["finding_id"]) for f in funde})
        if ohne_text:
            print(
                f"[classify] Ohne gespeicherten Artikeltext oder unbekannt, übersprungen: "
                f"{', '.join(str(n) for n in ohne_text)}"
            )
    else:
        speicher_version = prompt_version
        funde = conn.execute(
            _OFFENE_FUNDE_SQL, (prompt_version, f"-{max_alter_tage} days")
        ).fetchall()

    # Per-run spending control, distinct from the cost brake (ADR-0022 point 5).
    # The brake catches a programming error; this decides how much yield gets
    # paid for in a week. Announced out loud on purpose: a silent cap would
    # reproduce the very failure the same ADR removed, where work vanished with
    # no row to show for it.
    deckel = int(lauf_cfg.get("max_bewertungen_je_lauf", 0) or 0)
    wartend = 0
    if nur_funde is None and deckel > 0 and len(funde) > deckel:
        wartend = len(funde) - deckel
        funde = funde[:deckel]
        print(
            f"[classify] Deckel greift: {deckel} von {deckel + wartend} offenen Funden werden "
            f"bewertet, {wartend} warten auf den nächsten Lauf (zuerst die mit der höchsten "
            "Triage-Zuversicht, bei Gleichstand der ältere Fund). "
            "Zu ändern in config/lauf.yaml unter max_bewertungen_je_lauf."
        )

    if trockenlauf:
        for fund in funde:
            print(f"[classify] Trockenlauf Fund {fund['finding_id']} ('{fund['titel']}'):")
            print(f"  System-Prompt-Version: {prompt_version}")
            print(f"  Nutzer-Prompt:\n{_finding_prompt(fund)}")
            print(f"  Schema: {json.dumps(schema, ensure_ascii=False)}")
        return {"trockenlauf_funde": len(funde)}

    adapter = claude_adapter or ClaudeAdapter(conn, run_id, config_dir)
    folgefehler = 0

    for fund in funde:
        finding_id = int(fund["finding_id"])
        attempt_id = _item_versuch_starten(conn, run_id, STUFE, finding_id)
        nutzer_prompt = _finding_prompt(fund)
        try:
            daten = _bewertung_abrufen(
                adapter,
                ROLLE,
                nutzer_prompt,
                system=system_prompt,
                schema=schema,
                max_tokens_wiederholung=wiederholung_classify,
            )
        except ClaudeAufrufFehler as fehler:
            _item_versuch_beenden(
                conn,
                attempt_id,
                status="retryable_error" if fehler.retryable else "permanent_error",
                fehlerklasse=fehler.fehlerklasse,
            )
            folgefehler += 1
            if fehler.fehlerklasse in {"auth_fatal", "billing_fatal", "request_permanent"}:
                raise
            if folgefehler >= max_folgefehler:
                raise ZuVieleKlassifikationsfehler(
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
                detail=str(fehler),
            )
            folgefehler += 1
            if folgefehler >= max_folgefehler:
                raise ZuVieleKlassifikationsfehler(
                    f"{folgefehler} aufeinanderfolgende ungültige Modellausgaben",
                    retryable=False,
                ) from fehler
            continue

        ergebnis = _bewertung_speichern(
            conn,
            fund=fund,
            daten=daten,
            stufe=STUFE,
            modell_name=modell_name,
            prompt_version=speicher_version,
            run_id=run_id,
            bewertet_am=jetzt(),
            ausschluss_branchen=ausschluss_branchen,
            boersennotiert_ausschliessen=boersennotiert_ausschliessen,
        )
        # The model's own name extraction, kept as a second, sourced fact
        # rather than overwriting companies.name (OFFENER PUNKT aus Schritt 3).
        # LIMITATION, documented rather than papered over: company_facts.
        # company_id is NOT NULL, and findings is append-only (CLAUDE.md
        # rule 3) so a finding that came through `collect` without a
        # recognised company (company_id IS NULL) cannot be backfilled here
        # -- that would require either updating findings or inventing a link
        # this schema does not have. Only findings that already carry a
        # company_id get this fact written. The open point in the plan file
        # ("wie viele Funde bleiben ohne company_id") is therefore still
        # open after this step, not closed by it.
        if fund["company_id"] is not None:
            schreibe_merkmal(
                conn,
                fund["company_id"],
                MERKMAL_FIRMENNAME,
                daten["firma_name"]["wert"],
                fund["quelle_url"],
                QUELLE_TYP_MODELL_ABLEITUNG,
                jetzt(),
                run_id,
            )
            # The six fit criteria of section 8.2, written as company facts so
            # scanner/report.py can score them (added 2026-08-09). Same
            # quelle_typ as the name above: a later official value outranks a
            # model inference rather than being overwritten by it.
            for merkmal, wert in fit_werte_aus_antwort(daten, fit_abbildung).items():
                schreibe_merkmal(
                    conn,
                    fund["company_id"],
                    merkmal,
                    f"{wert}",
                    fund["quelle_url"],
                    QUELLE_TYP_MODELL_ABLEITUNG,
                    jetzt(),
                    run_id,
                )
        conn.commit()
        _item_versuch_beenden(conn, attempt_id, status="success")
        folgefehler = 0
        finale_ergebnisse[finding_id] = ergebnis

    # The stronger-model path was already part of ADR-0005 and config. Query
    # the database after phase one so a prior run that stopped between both
    # calls is resumed instead of permanently skipping its second judgement.
    if nur_funde is not None:
        eskalationen = _benannte_eskalationen(conn, run_id, nur_funde, eskalations_schwelle)
    else:
        eskalationen = conn.execute(
            _OFFENE_ESKALATIONEN_SQL,
            (prompt_version, eskalations_schwelle, prompt_version),
        ).fetchall()
    for fund in eskalationen:
        finding_id = int(fund["finding_id"])
        attempt_id = _item_versuch_starten(conn, run_id, STUFE_ESKALATION, finding_id)
        try:
            daten = _bewertung_abrufen(
                adapter,
                ROLLE_ESKALATION,
                _finding_prompt(fund),
                system=system_prompt,
                schema=schema,
                max_tokens_wiederholung=wiederholung_eskalation,
            )
        except ClaudeAufrufFehler as fehler:
            _item_versuch_beenden(
                conn,
                attempt_id,
                status="retryable_error" if fehler.retryable else "permanent_error",
                fehlerklasse=fehler.fehlerklasse,
            )
            folgefehler += 1
            if fehler.fehlerklasse in {"auth_fatal", "billing_fatal", "request_permanent"}:
                raise
            if folgefehler >= max_folgefehler:
                raise ZuVieleKlassifikationsfehler(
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
                detail=str(fehler),
            )
            folgefehler += 1
            if folgefehler >= max_folgefehler:
                raise ZuVieleKlassifikationsfehler(
                    f"{folgefehler} aufeinanderfolgende ungültige Modellausgaben",
                    retryable=False,
                ) from fehler
            continue

        finale_ergebnisse[finding_id] = _bewertung_speichern(
            conn,
            fund=fund,
            daten=daten,
            stufe=STUFE_ESKALATION,
            modell_name=eskalations_modell,
            prompt_version=speicher_version,
            run_id=run_id,
            bewertet_am=jetzt(),
            ausschluss_branchen=ausschluss_branchen,
            boersennotiert_ausschliessen=boersennotiert_ausschliessen,
        )
        # Escalation is the stronger model looking at the same article, so its
        # company reading supersedes phase one's. Until 2026-08-09 this path
        # wrote no company_facts at all -- the expensive second judgement was
        # kept for `assessments` and thrown away for the company. Same
        # quelle_rang as above, newer festgestellt_am, so _fit_werte in
        # scanner/report.py picks this one up (ORDER BY quelle_rang ASC,
        # festgestellt_am DESC).
        if fund["company_id"] is not None:
            schreibe_merkmal(
                conn,
                fund["company_id"],
                MERKMAL_FIRMENNAME,
                daten["firma_name"]["wert"],
                fund["quelle_url"],
                QUELLE_TYP_MODELL_ABLEITUNG,
                jetzt(),
                run_id,
            )
            for merkmal, wert in fit_werte_aus_antwort(daten, fit_abbildung).items():
                schreibe_merkmal(
                    conn,
                    fund["company_id"],
                    merkmal,
                    f"{wert}",
                    fund["quelle_url"],
                    QUELLE_TYP_MODELL_ABLEITUNG,
                    jetzt(),
                    run_id,
                )
        conn.commit()
        _item_versuch_beenden(conn, attempt_id, status="success")
        folgefehler = 0

    zaehler: dict[str, int] = {}
    for ergebnis in finale_ergebnisse.values():
        zaehler[ergebnis] = zaehler.get(ergebnis, 0) + 1
    if wartend:
        # Part of the returned counts, not only a printed line: the stage
        # summary is what ends up in the run log, and a number that exists only
        # on stdout is a number nobody finds again.
        zaehler["wartend_wegen_deckel"] = wartend

    conn.execute(
        """UPDATE runs
           SET klassifiziert = klassifiziert + ?,
               durchgekommen = durchgekommen + ?
           WHERE id = ?""",
        (len(finale_ergebnisse), zaehler.get(ERGEBNIS_ZIELSIGNAL, 0), run_id),
    )
    conn.commit()
    return zaehler


def _neuen_lauf_anlegen(conn: sqlite3.Connection) -> int:
    cursor = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe) VALUES (?, 'classify')",
        (datetime.now(UTC).isoformat(timespec="seconds"),),
    )
    conn.commit()
    neue_id = cursor.lastrowid
    assert neue_id is not None, "SQLite garantiert lastrowid nach einem INSERT"
    return neue_id


if __name__ == "__main__":
    import sys

    from scanner.db import DB_PATH, connect, init_schema

    db_pfad = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else None
    trockenlauf_flag = "--trockenlauf" in sys.argv

    verbindung = connect(db_pfad)
    init_schema(verbindung)
    lauf_id = _neuen_lauf_anlegen(verbindung)
    print(f"[classify] Lauf {lauf_id} gestartet (Datenbank: {db_pfad or DB_PATH}).")
    ergebnis_zaehler = run(verbindung, lauf_id, trockenlauf=trockenlauf_flag)
    print(f"[classify] Fertig. {ergebnis_zaehler}")
    verbindung.close()
