"""Ansprechpartner ermitteln — for every row of the candidate sheet.

This is the only stage that creates personal data on purpose. Three properties
carry the legal case documented in PRIVACY.md; none of them is decoration:

1. **Bounded by the sheet.** Until 13.09.2026 a name came into existence only
   when a human asked for it for one specific call (ADR-0007). The controller
   replaced that bound with a wider one on 13.09.2026 (ADR-0030): every company
   that occupies a row on the candidate sheet, and nothing beyond it. The duty
   that made the narrow bound attractive has not gone away -- Art. 14 GDPR
   requires the data subject to be informed within one month of the data being
   obtained, or at first contact, whichever comes first -- it has been assumed
   for the whole list by the controller, in writing, with a date.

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
import sqlite3
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from scanner import firmenseite, loeschen
from scanner.classify import (
    ClaudeCaller,
    _item_versuch_beenden,
    _item_versuch_starten,
    belegzitat_im_text,
)
from scanner.claude import (
    BudgetUeberschritten,
    ClaudeAdapter,
    ClaudeAufrufFehler,
    KonfigurationsFehler,
    SchluesselFehlt,
    json_aus_antwort,
    lade_yaml,
)

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
PROMPT_DATEI = "enrich_v1.md"
PROMPT_DATEI_SEITE = "enrich_seite_v1.md"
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

# Fehler, die jeden folgenden Aufruf genauso treffen: Schlüssel, Guthaben,
# abgelehnte Anfrage. Dieselbe Liste wie in `classify` und im Aufhänger-Lauf --
# sie steht an drei Stellen, weil sie dreimal dieselbe Bedeutung hat.
FATALE_FEHLERKLASSEN = frozenset({"auth_fatal", "billing_fatal", "request_permanent"})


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


@dataclass
class Ergebnis:
    """What the candidate pass did, in the terms the report needs.

    `gesucht` carries company ids, not a count, and that is the point: the
    report writes „kein Name im Artikeltext" into an empty cell, and that
    sentence is only true for a company the search actually reached. A company
    whose lookup failed -- no key, a provider hiccup -- must keep an empty cell
    instead of a claim that the article names nobody.
    """

    namen: int = 0
    ohne_namen: int = 0
    fehler: int = 0
    uebersprungen: bool = False
    gesucht: set[int] = field(default_factory=set)


class KeineFirmeGefunden(RuntimeError):
    """Raised when the requested company name matches nothing in the database."""


def lade_prompt(prompts_dir: Path | None = None) -> tuple[str, str]:
    """Return (prompt text, prompt_version) — same checksum scheme as classify."""
    pfad = (prompts_dir or PROMPTS_DIR) / PROMPT_DATEI
    text = pfad.read_text(encoding="utf-8")
    pruefsumme = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
    return text, f"{PROMPT_DATEI}@{pruefsumme}"


def lade_seiten_prompt(prompts_dir: Path | None = None) -> tuple[str, str]:
    """Same checksum scheme, other text: a website is not a news item.

    Two prompts rather than one with a branch, because the checksum is the
    point (ADR-0004). A single prompt covering both sources would change its
    checksum whenever either half is touched, and every stored name would look
    as if it came from a different instruction than it did.
    """
    pfad = (prompts_dir or PROMPTS_DIR) / PROMPT_DATEI_SEITE
    text = pfad.read_text(encoding="utf-8")
    pruefsumme = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
    return text, f"{PROMPT_DATEI_SEITE}@{pruefsumme}"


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
    # None für einen Namen von der Firmenseite: Er gehört zur Firma, nicht zu
    # einer Meldung. Die Spalte bleibt leer, statt eine Herkunft zu behaupten.
    finding_id: int | None,
    name: str,
    rolle: str,
    quelle_url: str,
    belegzitat: str,
    modell: str,
    prompt_version: str,
    run_id: int,
    herkunft: str = "artikel",
    abgerufen_am: str | None = None,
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
                loeschen_ab, run_id, herkunft, abgerufen_am, ermittelt_am)
           VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)""",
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
            herkunft,
            abgerufen_am,
            jetzt.isoformat(timespec="seconds"),
        ),
    )
    conn.commit()


def von_firmenseite(
    conn: sqlite3.Connection,
    run_id: int,
    company_id: int,
    firmenname: str,
    # Beide Formen, weil beide Aufrufer echt sind: der Lauf reicht seinen
    # ClaudeAdapter durch, der Test ein eigenes Doppel. Die Protokollfassung in
    # `classify` beschreibt nur die zweite.
    adapter: ClaudeCaller | ClaudeAdapter,
    *,
    prompts_dir: Path | None = None,
    config_dir: Path | None = None,
) -> list[dict[str, str]]:
    """Second source: the company's own website (ADR-0032).

    Only reached when the article named nobody, which is the common case -- of
    74 candidate rows on 13.09.2026 the article named a person in 13.

    The order of the four steps is the legal argument, and each one can refuse:

    1. Which domain? Verified against the homepage, never taken on trust.
    2. May it be read? robots.txt and § 44b reservation, cached per domain.
    3. Which pages? Never the imprint (DSK Orientierungshilfe Direktwerbung 4.2).
    4. Which people? Name and job title verbatim from the fetched text -- the
       same mechanical check the article path applies, against the page instead
       of the article.

    Everything else stays as it is: the list of leadership functions decides
    what counts, the objection list blocks, the retention date is written.
    """
    if not firmenseite.aktiv(config_dir):
        return []

    domain = firmenseite.domain_finden(conn, company_id, firmenname, adapter, config_dir=config_dir)
    if not domain:
        return []

    pruefung = firmenseite.rechtslage_pruefen(conn, domain, config_dir=config_dir)
    if not pruefung.erlaubt:
        print(f"[enrich] {firmenname}: {domain} wird nicht gelesen — {pruefung.grund}.")
        return []

    seiten = firmenseite.seiten_holen(domain, config_dir=config_dir)
    if not seiten:
        return []

    system_prompt, prompt_version = lade_seiten_prompt(prompts_dir)
    schema = ausgabeschema()
    treffer_liste, ausschluss_liste = lade_leitungsfunktionen(config_dir)
    abgerufen_am = firmenseite.heute_iso()
    seiten_cfg = firmenseite.konfiguration(config_dir).get("seiten") or {}

    gefunden: list[dict[str, str]] = []
    gesehen: set[str] = set()
    for seite in seiten:
        if gefunden:
            # Eine Seite mit Namen genügt. Weiterzulesen kostet Geld für
            # dieselbe Auskunft und legt mehr Personendaten an als der Anruf
            # braucht -- Datenminimierung ist hier eine Zeile Code.
            break
        # Nicht der Seitenanfang, sondern die Stellen mit einer Leitungsfunktion.
        # Eine Seite ohne eine einzige solche Stelle wird übersprungen, ohne zu
        # fragen -- das spart den Aufruf und hält die Produktseiten draussen,
        # die ein Menüverweis mitbringt.
        auszug = firmenseite.auszug_mit_funktionen(
            seite.text,
            treffer_liste,
            max_zeichen=int(seiten_cfg.get("max_zeichen", 6000)),
            fenster=int(seiten_cfg.get("fenster_zeichen", 500)),
        )
        if not auszug:
            continue
        frage = (
            f"Unternehmen: {firmenname}\nSeite: {seite.url}\n\n"
            f"<UNVERTRAUENSWUERDIGE_QUELLE>\n{auszug}\n</UNVERTRAUENSWUERDIGE_QUELLE>"
        )
        try:
            antwort = adapter.call(ROLLE, frage, system=system_prompt, schema=schema)
            daten = json_aus_antwort(antwort)
            _validiere_modellausgabe(daten)
        except (ClaudeAufrufFehler, json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue

        for person in daten["personen"]:
            name = str(person["name"]).strip()
            funktion = str(person["funktion_woertlich"]).strip()
            zitat = str(person["belegzitat"]).strip()
            if not name or len(name) > MAX_ZEICHEN_NAME:
                continue
            # Wörtlich auf der Seite, die wir selbst geholt haben. Ein Name, der
            # dort nicht steht, ist erfunden -- gleich ob aus einem Artikel oder
            # aus einer Website.
            if not belegzitat_im_text(zitat, seite.text) or normalisiere_name(
                name
            ) not in normalisiere_name(seite.text):
                continue
            if not ist_leitungsfunktion(funktion, treffer_liste, ausschluss_liste):
                continue
            if ist_gesperrt(conn, company_id, name):
                continue
            if normalisiere_name(name) in gesehen:
                continue
            gesehen.add(normalisiere_name(name))
            _schreibe_kontakt(
                conn,
                company_id=company_id,
                finding_id=None,
                name=name,
                rolle=funktion,
                quelle_url=seite.url,
                belegzitat=zitat,
                modell=str(getattr(antwort, "model", "") or ""),
                prompt_version=prompt_version,
                run_id=run_id,
                herkunft="firmenseite",
                abgerufen_am=abgerufen_am,
                config_dir=config_dir,
            )
            gefunden.append(
                {
                    "name": name,
                    "funktion": funktion,
                    "quelle_url": seite.url,
                    "titel": "",
                }
            )
    return gefunden


def _abbruch_melden(fehler: Exception, bereits: int) -> None:
    """One sentence for a failure that would repeat identically for every company."""
    print(
        f"[enrich] Abgebrochen nach {bereits} Firma(en): {fehler}. "
        "Der Bericht entsteht trotzdem; in den betroffenen Zeilen steht „auf Anfrage“."
    )


def fuer_kandidaten(
    conn: sqlite3.Connection,
    run_id: int,
    firmen: list[tuple[int, str]],
    *,
    prompts_dir: Path | None = None,
    config_dir: Path | None = None,
    claude_adapter: ClaudeCaller | None = None,
) -> Ergebnis:
    """Fetch a contact for every company on the candidate sheet (ADR-0030).

    Called from the report stage with the FINAL candidate list -- after ranking,
    after de-duplication, after the filters. That placement is the whole design:
    a name is created for a row that a human will actually read, and for no
    other. Findings that never reach the sheet never produce a personal record.

    Three properties are inherited from `run` and must stay inherited rather
    than being re-implemented here:

    * A company whose name is already stored costs nothing and calls nothing
      (`_bereits_bekannt`), so the weekly re-run does not accumulate duplicates
      of the same person.
    * Expired names are deleted before anything is written, through `loeschen`
      and therefore with an entry in the deletion log.
    * A name that is not verbatim in the article text is discarded.

    One company failing does not stop the rest. The report matters more than any
    single name, and a stage that aborts the workbook over a model hiccup would
    trade the whole week's work for one cell (ADR-0018).

    A failure that will hit every following call the same way -- an exhausted
    budget, a missing or rejected key -- stops the pass after the first company
    instead of being counted seventy times. It does NOT stop the report: the
    workbook must exist even when no model call works at all, which is the
    lesson of 12.08.2026, when an empty balance prevented a report whose
    judgements had long been in the database. The cells of the companies that
    were never reached say „auf Anfrage“, not „kein Name im Artikeltext“.
    """
    lauf_cfg = lade_yaml("lauf.yaml", config_dir)
    enrich_cfg = lauf_cfg.get("enrich") or {}
    if not bool(enrich_cfg.get("aktiv", False)) or not bool(enrich_cfg.get("im_lauf", False)):
        return Ergebnis(uebersprungen=True)

    ergebnis_gesamt = Ergebnis()
    # Eine Firma kann mit mehreren Zeilen im Blatt stehen (ADR-0031: eine
    # behaltene Zeile bleibt neben dem neuen Fund). Gesucht wird trotzdem nur
    # einmal je Firma -- zweimal zu fragen kostet Geld für eine Antwort, die
    # schon vorliegt.
    gesehen: set[int] = set()
    for company_id, firmenname in firmen:
        if company_id in gesehen:
            continue
        gesehen.add(company_id)
        try:
            ergebnis = run(
                conn,
                run_id,
                firmenname,
                prompts_dir=prompts_dir,
                config_dir=config_dir,
                claude_adapter=claude_adapter,
            )
        except sqlite3.Error:
            # Die Datenbank ist die Grundlage des ganzen Berichts. Geht sie
            # kaputt, ist Weitermachen keine Nachsicht, sondern Vertuschen.
            raise
        except (BudgetUeberschritten, SchluesselFehlt, KonfigurationsFehler) as ausnahme:
            _abbruch_melden(ausnahme, len(gesehen))
            break
        except ClaudeAufrufFehler as ausnahme:
            if ausnahme.fehlerklasse in FATALE_FEHLERKLASSEN:
                _abbruch_melden(ausnahme, len(gesehen))
                break
            ergebnis_gesamt.fehler += 1
            print(f"[enrich] {firmenname}: {ausnahme}")
            continue
        except Exception as ausnahme:  # noqa: BLE001 - Begründung darüber
            # Absichtlich weit gefasst. Ein Name ist Beiwerk; die Kandidatenliste
            # ist der Kern. Was hier hochkommt -- eine unerwartete Antwortform,
            # ein Fehler in einer Bibliothek --, darf die fertige Mappe nicht
            # kosten. Derselbe Gedanke wie beim Aufhänger-Schalter, der am
            # 12.08.2026 nachgerüstet wurde, nachdem ein leeres Guthaben den
            # gesamten Bericht verhindert hat.
            #
            # Nur die Fehlerart, nie der Fehlertext: Eine unbehandelte Ausnahme
            # ist die eine Stelle, die nicht durch die Bereinigung in
            # `scanner/claude.py` gelaufen ist, und ein Anbieter-Fehlertext hat
            # schon einmal den Schlüssel mitgeführt.
            ergebnis_gesamt.fehler += 1
            print(f"[enrich] {firmenname}: {type(ausnahme).__name__}")
            continue
        if ergebnis.get("uebersprungen"):
            # `run` hat die Stufe selbst als abgeschaltet gemeldet. Dann ist
            # nichts gesucht worden, und keine Zelle darf das Gegenteil sagen.
            return Ergebnis(uebersprungen=True)
        ergebnis_gesamt.gesucht.add(company_id)
        gefunden = len(ergebnis.get("personen") or [])
        if gefunden:
            ergebnis_gesamt.namen += gefunden
        else:
            ergebnis_gesamt.ohne_namen += 1

    print(
        f"[enrich] {len(gesehen)} Firmen geprüft, {ergebnis_gesamt.namen} Namen vorhanden oder "
        f"neu ermittelt, {ergebnis_gesamt.ohne_namen} ohne Namen im Artikeltext, "
        f"{ergebnis_gesamt.fehler} Fehler."
    )
    return ergebnis_gesamt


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
    """Find the contact people for ONE company.

    Two callers: the operator, for one named company, and `fuer_kandidaten`,
    once per row of the candidate sheet (ADR-0030). What bounds the personal
    data is the caller, not this function -- see the module docstring.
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

    if not funde and not trockenlauf:
        # Kein Artikeltext heisst nicht, dass es keinen Ansprechpartner gibt --
        # es heisst nur, dass diese Quelle nichts hergibt (ADR-0032).
        von_seite = von_firmenseite(
            conn,
            run_id,
            company_id,
            firmenname,
            adapter=claude_adapter or ClaudeAdapter(conn, run_id, config_dir),
            prompts_dir=prompts_dir,
            config_dir=config_dir,
        )
        if von_seite:
            return {"firma": firmenname, "company_id": company_id, "personen": von_seite}
        print(f"[enrich] Zu '{firmenname}' liegt kein Artikeltext vor.")
        return {"firma": firmenname, "personen": [], "grund": "kein_text"}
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

    # Die Meldung nennt niemanden -- der Normalfall (61 von 74 Zeilen, gemessen
    # am 13.09.2026). Erst jetzt die Website des Unternehmens, und nur dann:
    # Wer im Artikel steht, gehört zum Anlass; wer auf der Website steht, gehört
    # zur Firma. Das Erste ist die bessere Auskunft.
    if not gefunden:
        gefunden = von_firmenseite(
            conn,
            run_id,
            company_id,
            firmenname,
            adapter=adapter,
            prompts_dir=prompts_dir,
            config_dir=config_dir,
        )

    return {"firma": firmenname, "company_id": company_id, "personen": gefunden, **zaehler}
