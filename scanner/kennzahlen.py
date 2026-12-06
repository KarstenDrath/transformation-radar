"""Quick facts about a company: size, revenue, seat, line of business, age, owner.

The workbook is meant to help somebody decide whom to call, and the size of a
company is part of that decision. None of those figures existed anywhere in the
system before: `company_facts` held only fit SCORES between 0 and 1
(`mitarbeiterzahl_fit = 1.0` means "the size fits", not "1200 people").

Three sources, in this order, each asked only while something is still missing:

1. The stored article text (ADR-0029). Measured over 324 judged findings: the
   employee count appears in 30 percent, locations in 7, revenue in 2.5.
2. The company's own website (ADR-0033), through the same domain, the same
   robots.txt and reservation check and the same imprint exclusion as the
   contact search (ADR-0032).
3. Wikidata (ADR-0033, scanner/wikidata.py), switched off until the operator
   has decided the access question.

Figures are stored per COMPANY, not per finding, so coverage grows on its own:
a company seen again in a later week already has its number.

Three rules keep invented values out of a customer document:

1. The prompt forbids guessing and names the reason.
2. Every value needs a verbatim quote, checked mechanically against the text it
   came from with classify.belegzitat_im_text (ADR-0004 point 3).
3. The value itself must be backed by that text too: for a figure its digits,
   for a word value (seat, line of business, owner) the words themselves,
   inside the quote. A quote can be real while the value attached to it is not.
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

import httpx

from scanner import firmenseite, wikidata
from scanner.anhaeufung import gueltiger_wert, schreibe_merkmal
from scanner.classify import belegzitat_im_text, normalisiere_leerzeichen
from scanner.claude import ClaudeAufrufFehler, json_aus_antwort, lade_yaml

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
PROMPT_DATEI = "kennzahlen_v1.md"
ROLLE = "kennzahlen"

# Display order is the order of this tuple: size first, because size decides
# whom to call. The first three names are the ones config/anhaeufung.yaml
# reserved a validity period for from the start. The word-valued ones carry a
# suffix (`sitz_ort`, not `sitz`) so they cannot be mistaken for the coded
# values `branche` and `eigentuemerstruktur` that the fit criteria use.
MERKMALE = (
    "mitarbeiterzahl",
    "umsatz",
    "standorte",
    "sitz_ort",
    "branche_angabe",
    "gruendungsjahr",
    "eigentuemer_angabe",
)

# Backed by their digits. The rest are backed by their words.
ZAHL_MERKMALE = frozenset({"mitarbeiterzahl", "umsatz", "standorte", "gruendungsjahr"})

# What the reader sees in front of each value.
BESCHRIFTUNG = {
    "mitarbeiterzahl": "Mitarbeitende",
    "umsatz": "Umsatz",
    "standorte": "Standorte",
    "sitz_ort": "Sitz",
    "branche_angabe": "Branche",
    "gruendungsjahr": "Gegründet",
    "eigentuemer_angabe": "Eigentümer",
}

# Where a value came from, in the reader's words. Shown behind every value:
# a figure from the company's own website and one from a newspaper deserve
# different trust, and whoever opens a call with it should know which it is.
# Wikidata dates a figure ("1.700, Stand 2011"). A figure that old is still
# shown, because no figure would hide what is known, but marked, so nobody
# quotes it on the phone as current.
_STAND_JAHR_RE = re.compile(r"Stand (\d{4})")
VERALTET_HINWEIS = "– veraltet, bitte prüfen"

HERKUNFT = {
    "presse": "Artikel",
    "unternehmen_selbst": "Website",
    "nachschlagewerk": "Wikidata",
    "amtlich": "Register",
}

LEER_HINWEIS = "keine belegte Angabe gefunden"

# Failures that are about the account or the request shape rather than about
# this one article. They must reach the caller, or the run keeps paying for
# calls that cannot succeed. The set matches report.py's Aufhaenger handling --
# two different lists here would drift the first time one is extended.
FATALE_FEHLERKLASSEN = frozenset({"auth_fatal", "billing_fatal", "request_permanent"})

QUELLE_FIRMENSEITE = "firmenseite"

# Longest value we will store. The prompt asks for 60; this is the guard for
# when it does not comply, so one runaway answer cannot widen the column.
MAX_LAENGE = 60

_ZIFFERN_RE = re.compile(r"\d")
_NICHT_ZIFFER_RE = re.compile(r"[^\d]")
_JAHR_RE = re.compile(r"(1[0-9]|20)\d\d")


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

    Flat strings rather than nested objects: the forced-format API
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


def wert_belegt(merkmal: str, wert: str, beleg: str, text: str) -> bool:
    """Does this text back this one value? Pure, never raises.

    The quote must be in the text verbatim. Then the value must be backed: a
    figure by its digits in the text, a word value by occurring inside the
    quote -- "Maschinenbauer" in the quote backs "Maschinenbauer", not
    "Maschinenbau". Comparing inside the quote rather than the whole text keeps
    a word that merely appears somewhere on a long page from passing.
    """
    if not wert or len(wert) > MAX_LAENGE:
        return False
    if not belegzitat_im_text(beleg, text):
        return False
    if merkmal in ZAHL_MERKMALE:
        if not _ZIFFERN_RE.search(wert) or not zahl_im_text(wert, text):
            return False
        if merkmal == "gruendungsjahr" and not _JAHR_RE.fullmatch(wert.strip()):
            return False
        return True
    return normalisiere_leerzeichen(wert).casefold() in normalisiere_leerzeichen(beleg).casefold()


def pruefe(daten: dict[str, Any], roh_text: str) -> list[Kennzahl]:
    """Keep only the values that survive the checks. Never raises on content.

    A rejected value is dropped silently rather than failing the finding: the
    others may well be sound, and a text without figures is the normal case,
    not an error.
    """
    behalten: list[Kennzahl] = []
    for merkmal in MERKMALE:
        wert = str(daten.get(merkmal) or "").strip()
        beleg = str(daten.get(f"{merkmal}_beleg") or "").strip()
        if wert_belegt(merkmal, wert, beleg, roh_text):
            behalten.append(Kennzahl(merkmal, wert, beleg))
    return behalten


def _veraltet(wert: str, veraltet_nach_jahren: int, heute_jahr: int) -> bool:
    """A value carrying "Stand <year>" older than the configured span."""
    if veraltet_nach_jahren <= 0:
        return False
    treffer = _STAND_JAHR_RE.search(wert)
    return bool(treffer) and heute_jahr - int(treffer.group(1)) > veraltet_nach_jahren


def als_text(
    werte: dict[str, str | None],
    herkunft: dict[str, str] | None = None,
    *,
    veraltet_nach_jahren: int = 0,
    heute_jahr: int | None = None,
) -> str:
    """The cell content: what is known, in the reader's words, one value a line.

    Never an empty cell. An empty cell in a customer document reads as a defect;
    this reads as an answer. `herkunft` maps merkmal to quelle_typ; when given,
    each line names its source.
    """
    zeilen: list[str] = []
    for merkmal in MERKMALE:
        wert = werte.get(merkmal)
        if not wert:
            continue
        zeile = f"{BESCHRIFTUNG[merkmal]}: {wert}"
        quelle = HERKUNFT.get((herkunft or {}).get(merkmal, ""))
        if quelle:
            zeile += f" ({quelle})"
        if _veraltet(wert, veraltet_nach_jahren, heute_jahr or datetime.now(UTC).year):
            zeile += f" {VERALTET_HINWEIS}"
        zeilen.append(zeile)
    return "\n".join(zeilen) if zeilen else LEER_HINWEIS


def vorhandene_werte(conn: sqlite3.Connection, company_id: int | None) -> dict[str, str | None]:
    """The values currently on record for a company, best source first."""
    return _vorhanden_mit_herkunft(conn, company_id)[0]


def _vorhanden_mit_herkunft(
    conn: sqlite3.Connection, company_id: int | None
) -> tuple[dict[str, str | None], dict[str, str]]:
    werte: dict[str, str | None] = dict.fromkeys(MERKMALE)
    herkunft: dict[str, str] = {}
    if company_id is None:
        return werte, herkunft
    for merkmal in MERKMALE:
        eintrag = gueltiger_wert(conn, company_id, merkmal)
        if eintrag is not None:
            werte[merkmal] = str(eintrag["wert"])
            herkunft[merkmal] = str(eintrag["quelle_typ"])
    return werte, herkunft


def zelle(
    conn: sqlite3.Connection, company_id: int | None, *, veraltet_nach_jahren: int = 0
) -> str:
    """The finished cell for one company, each value with its source."""
    werte, herkunft = _vorhanden_mit_herkunft(conn, company_id)
    return als_text(werte, herkunft, veraltet_nach_jahren=veraltet_nach_jahren)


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


# ------------------------------------------------------ further sources


def konfiguration(config_dir: Path | None = None) -> dict[str, Any]:
    return lade_yaml("kennzahlen.yaml", config_dir)


def kuerzlich_gefragt(conn: sqlite3.Connection, company_id: int, quelle: str, tage: int) -> bool:
    """Was this company looked up at this source within the last `tage` days?"""
    zeile = conn.execute(
        """SELECT abgefragt_am FROM kennzahlen_abfragen
           WHERE company_id = ? AND quelle = ?
           ORDER BY abgefragt_am DESC LIMIT 1""",
        (company_id, quelle),
    ).fetchone()
    if zeile is None:
        return False
    zuletzt = datetime.fromisoformat(str(zeile["abgefragt_am"]))
    if zuletzt.tzinfo is None:
        zuletzt = zuletzt.replace(tzinfo=UTC)
    return (datetime.now(UTC) - zuletzt).days < tage


def merke_abfrage(
    conn: sqlite3.Connection,
    company_id: int,
    quelle: str,
    *,
    gespeichert: dict[str, str],
    grund: str,
    run_id: int,
    prompt_version: str | None = None,
) -> None:
    """Ledger row for one lookup, including -- above all -- an empty one."""
    conn.execute(
        """INSERT INTO kennzahlen_abfragen
           (company_id, quelle, prompt_version, ergebnis, grund, abgefragt_am, run_id)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            company_id,
            quelle,
            prompt_version,
            json.dumps(gespeichert, ensure_ascii=False, sort_keys=True),
            grund,
            datetime.now(UTC).isoformat(timespec="seconds"),
            run_id,
        ),
    )
    conn.commit()


def ist_fatal(fehler: ClaudeAufrufFehler) -> bool:
    return fehler.fehlerklasse in FATALE_FEHLERKLASSEN


def von_firmenseite(
    conn: sqlite3.Connection,
    adapter: Any,
    *,
    company_id: int,
    firma_name: str,
    prompt_version: str,
    system_prompt: str,
    run_id: int,
    client: httpx.Client | None = None,
    config_dir: Path | None = None,
) -> dict[str, str]:
    """Fill gaps from the company's own website (ADR-0033). Returns what was stored.

    Every step that can refuse refuses quietly and is recorded, so the same
    refusal is not paid for again next week: no domain, reading not allowed,
    no page with a figure on it. A transient model failure is NOT recorded --
    the question was never answered, so the next run may ask.
    """
    cfg = konfiguration(config_dir).get("firmenseite") or {}
    if not cfg.get("aktiv", False) or not firmenseite.aktiv(config_dir):
        return {}
    vorhanden = vorhandene_werte(conn, company_id)
    if all(vorhanden.values()):
        return {}
    tage = int(cfg.get("wiederholen_nach_tagen", 180))
    if kuerzlich_gefragt(conn, company_id, QUELLE_FIRMENSEITE, tage):
        return {}

    def merke(gespeichert: dict[str, str], grund: str) -> None:
        merke_abfrage(
            conn,
            company_id,
            QUELLE_FIRMENSEITE,
            gespeichert=gespeichert,
            grund=grund,
            run_id=run_id,
            prompt_version=prompt_version,
        )

    if cfg.get("domain_suchen", True):
        try:
            domain = firmenseite.domain_finden(
                conn, company_id, firma_name, adapter, client=client, config_dir=config_dir
            )
        except ClaudeAufrufFehler as fehler:
            if ist_fatal(fehler):
                raise
            return {}
        except ValueError:
            return {}
    else:
        zeile = conn.execute("SELECT domain FROM companies WHERE id = ?", (company_id,)).fetchone()
        domain = str(zeile["domain"] or "") if zeile is not None else ""
    if not domain:
        merke({}, "keine geprüfte Website")
        return {}

    pruefung = firmenseite.rechtslage_pruefen(conn, domain, client=client, config_dir=config_dir)
    if not pruefung.erlaubt:
        merke({}, f"Website darf nicht gelesen werden: {pruefung.grund}")
        return {}

    seiten = firmenseite.seiten_holen(
        domain, client=client, config_dir=config_dir, seiten_cfg=cfg, mit_startseite=True
    )
    stichworte = [str(w) for w in (cfg.get("stichworte") or [])]
    max_zeichen = int(cfg.get("max_zeichen", 9000))
    je_seite = max_zeichen // max(1, len(seiten))
    teile: list[str] = []
    for seite in seiten:
        auszug = firmenseite.auszug_mit_funktionen(
            seite.text,
            stichworte,
            max_zeichen=je_seite,
            fenster=int(cfg.get("fenster_zeichen", 300)),
        )
        if auszug:
            teile.append(f"[Seite: {seite.url}]\n{auszug}")
    if not teile:
        merke({}, "keine Seite mit Kennzahlen")
        return {}

    frage = (
        f"Unternehmen: {firma_name}\n"
        "Quelle: Website des Unternehmens\n\n"
        "<UNVERTRAUENSWUERDIGE_QUELLE>\n" + "\n\n".join(teile) + "\n</UNVERTRAUENSWUERDIGE_QUELLE>"
    )
    try:
        antwort = adapter.call(ROLLE, frage, system=system_prompt, schema=ausgabeschema())
        daten = json_aus_antwort(antwort)
    except ClaudeAufrufFehler as fehler:
        if ist_fatal(fehler):
            raise
        return {}
    except ValueError:
        return {}

    # Checked against the page each value came from, never against the excerpt
    # or a concatenation: a quote stitched across two pages is not a quote.
    jetzt = datetime.now(UTC).isoformat(timespec="seconds")
    gespeichert: dict[str, str] = {}
    for merkmal in MERKMALE:
        if vorhanden.get(merkmal):
            continue
        wert = str(daten.get(merkmal) or "").strip()
        beleg = str(daten.get(f"{merkmal}_beleg") or "").strip()
        if not wert:
            continue
        seite = next((s for s in seiten if wert_belegt(merkmal, wert, beleg, s.text)), None)
        if seite is None:
            continue
        schreibe_merkmal(
            conn, company_id, merkmal, wert, seite.url, "unternehmen_selbst", jetzt, run_id
        )
        gespeichert[merkmal] = wert
    merke(gespeichert, "" if gespeichert else "keine belegte Angabe auf der Website")
    return gespeichert


def ergaenze(
    conn: sqlite3.Connection,
    adapter: Any,
    *,
    company_id: int | None,
    firma_name: str,
    prompt_version: str,
    system_prompt: str,
    run_id: int,
    client: httpx.Client | None = None,
    config_dir: Path | None = None,
) -> None:
    """After the article: website, then Wikidata -- each only for what is missing."""
    if company_id is None:
        return
    von_firmenseite(
        conn,
        adapter,
        company_id=company_id,
        firma_name=firma_name,
        prompt_version=prompt_version,
        system_prompt=system_prompt,
        run_id=run_id,
        client=client,
        config_dir=config_dir,
    )
    if all(vorhandene_werte(conn, company_id).values()):
        return
    wikidata.ergaenze(
        conn,
        adapter,
        company_id=company_id,
        firma_name=firma_name,
        run_id=run_id,
        config_dir=config_dir,
    )


__all__ = [
    "BESCHRIFTUNG",
    "HERKUNFT",
    "LEER_HINWEIS",
    "MERKMALE",
    "ZAHL_MERKMALE",
    "Kennzahl",
    "als_text",
    "ausgabeschema",
    "ergaenze",
    "ermittle",
    "ist_fatal",
    "konfiguration",
    "kuerzlich_gefragt",
    "lade_prompt",
    "merke_abfrage",
    "pruefe",
    "von_firmenseite",
    "vorhandene_werte",
    "wert_belegt",
    "zahl_im_text",
    "zelle",
]
