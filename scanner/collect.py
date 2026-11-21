"""Collect raw findings. This stage judges nothing (CLAUDE.md rule 2).

Two ways in, chosen per domain in config/domains.yaml:

1. **Direct fetch** for domains under `abruf_direkt` — the WordPress REST API
   (`/wp-json/wp/v2/posts`). Free, complete (the full matching set in a
   handful of requests, counted by `x-wp-totalpages`), and reproducible (an
   exact date window instead of a search index's mood on the day). This is
   the path the acceptance checks exercise for real.
2. **Web search** for every other domain, through `ClaudeAdapter.call(...,
   mit_websuche=True)`. A search result carries only url/title/page_age and
   an encrypted body we cannot read — the article text has to come from the
   paired `web_fetch` tool in the SAME call, read out of the response's
   `web_fetch_tool_result` block, never out of the model's own text (that
   would silently cost output tokens for nothing).

Company identity: a finding's company is guessed mechanically — a regex
match on a known German legal-form suffix (GmbH/AG/SE/KG/KGaA/mbH), the same
"lookup, not judgement" spirit ADR-0016 uses elsewhere. No match means no
company (company_id stays NULL); that is a legitimate outcome, not a defect.
This heuristic was not specified in the plan and is the one judgement call
this file had to make on its own — see the collect.py delivery note.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from scanner.claude import (
    BudgetUeberschritten,
    ClaudeAdapter,
    ClaudeAufrufFehler,
    lade_yaml,
)
from scanner.db import DB_PATH, connect, init_schema

# ---------------------------------------------------------------- raw finding


@dataclass(frozen=True)
class RohFund:
    """One article, before any dedup, age filter, or company lookup."""

    titel: str
    quelle_url: str
    quelle_domain: str
    roh_text: str
    seite_alter: str | None  # WP post date or the search result's page_age
    gefunden_am: str
    suchauftrag_id: str | None
    anlassart: str | None


@dataclass(frozen=True)
class CollectResult:
    """Observable result of an isolated collection segment."""

    neue_funde: int = 0
    erfolgreiche_quellen: tuple[str, ...] = ()
    leere_quellen: tuple[str, ...] = ()
    fehlerhafte_quellen: tuple[str, ...] = ()
    globaler_fehler: ClaudeAufrufFehler | None = None

    def kombiniert_mit(self, anderes: CollectResult) -> CollectResult:
        return CollectResult(
            neue_funde=self.neue_funde + anderes.neue_funde,
            erfolgreiche_quellen=tuple(
                dict.fromkeys(self.erfolgreiche_quellen + anderes.erfolgreiche_quellen)
            ),
            leere_quellen=tuple(dict.fromkeys(self.leere_quellen + anderes.leere_quellen)),
            fehlerhafte_quellen=tuple(
                dict.fromkeys(self.fehlerhafte_quellen + anderes.fehlerhafte_quellen)
            ),
            globaler_fehler=self.globaler_fehler or anderes.globaler_fehler,
        )


@dataclass(frozen=True)
class _QuellenEintrag:
    source_id: str
    domain: str
    modus: str
    feed_url: str | None = None
    # Nur für den Modus `sitemap`, ergänzt am 12.08.2026:
    # `sitemap_url`  — welche Sitemap gelesen wird (viele Seiten führen mehrere)
    # `pfadmuster`   — nur Adressen, die dieses Stück enthalten, werden geholt
    # `zweck`        — 'bewertung' (Standard) oder 'verlauf'; siehe _sammle_sitemap
    sitemap_url: str | None = None
    pfadmuster: str | None = None
    zweck: str = "bewertung"


@dataclass(frozen=True)
class Kandidatenentscheidung:
    """Deterministic, explainable result of the cheap direct-source filter."""

    angenommen: bool
    anlassart: str | None
    positive_treffer: tuple[str, ...]
    ausschluss_treffer: tuple[str, ...]

    @property
    def suchauftrag_id(self) -> str | None:
        if not self.angenommen or self.anlassart is None:
            return None
        return f"direkt:{self.anlassart}"


def _jetzt_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


_ASCII_DOMAIN = re.compile(r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}")


def _quellen_eintraege(domains_cfg: dict[str, Any], modus: str) -> list[_QuellenEintrag]:
    """Read the v2 source registry, with a narrow v1 fixture fallback."""
    rows = domains_cfg.get("domains", [])
    if int(domains_cfg.get("version", 1)) >= 2:
        return [
            _QuellenEintrag(
                str(row["id"]),
                str(row["domain"]),
                str(row["modus"]),
                str(row["feed_url"]) if row.get("feed_url") else None,
                str(row["sitemap_url"]) if row.get("sitemap_url") else None,
                str(row["pfadmuster"]) if row.get("pfadmuster") else None,
                str(row.get("zweck") or "bewertung"),
            )
            for row in rows
            if row.get("aktiv", False) and row.get("modus") == modus
        ]

    direkt = {str(row["domain"]) for row in domains_cfg.get("abruf_direkt", [])}
    return [
        _QuellenEintrag(str(row.get("id", row["domain"])), str(row["domain"]), modus)
        for row in rows
        if (str(row["domain"]) in direkt) == (modus == "wordpress")
    ]


def _domain_ist_gueltig(domain: str) -> bool:
    """Claude's allowlist accepts ASCII hostnames, never URLs or paths."""
    return (
        domain.isascii()
        and domain == domain.lower()
        and _ASCII_DOMAIN.fullmatch(domain) is not None
    )


def _kurzmeldung(text: str | None) -> str | None:
    if not text:
        return None
    return re.sub(r"[\x00-\x1f\x7f]+", " ", text).strip()[:500]


def _naechster_quellenversuch(
    conn: sqlite3.Connection, run_id: int, source_id: str, task_id: str | None, connector: str
) -> int:
    row = conn.execute(
        """SELECT COALESCE(MAX(versuch), 0) + 1
           FROM source_attempts
           WHERE run_id = ? AND source_id = ? AND task_id IS ? AND connector = ?""",
        (run_id, source_id, task_id, connector),
    ).fetchone()
    return int(row[0])


def _quellenversuch_schreiben(
    conn: sqlite3.Connection,
    run_id: int,
    source_id: str,
    *,
    task_id: str | None,
    connector: str,
    status: str,
    gestartet_am: str,
    datensaetze: int = 0,
    http_status: int | None = None,
    fehlerklasse: str | None = None,
    request_id: str | None = None,
    fehlermeldung: str | None = None,
) -> None:
    """Append a sanitised terminal attempt row; never store provider payloads."""
    conn.execute(
        """INSERT INTO source_attempts
           (run_id, source_id, task_id, connector, versuch, status,
            gestartet_am, beendet_am, datensaetze, http_status,
            fehlerklasse, request_id, fehlermeldung)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            run_id,
            source_id,
            task_id,
            connector,
            _naechster_quellenversuch(conn, run_id, source_id, task_id, connector),
            status,
            gestartet_am,
            _jetzt_iso(),
            datensaetze,
            http_status,
            fehlerklasse,
            str(request_id)[:200] if request_id else None,
            _kurzmeldung(fehlermeldung),
        ),
    )
    conn.commit()


def _quelleneinheit_abgeschlossen(
    conn: sqlite3.Connection,
    run_id: int,
    source_id: str,
    task_id: str | None,
    connector: str,
) -> bool:
    """A successful/empty unit is idempotent when the same run is resumed."""
    row = conn.execute(
        """SELECT status, fehlerklasse FROM source_attempts
           WHERE run_id = ? AND source_id = ? AND task_id IS ? AND connector = ?
           ORDER BY id DESC LIMIT 1""",
        (run_id, source_id, task_id, connector),
    ).fetchone()
    return row is not None and (
        row["status"] in {"success", "empty"}
        or (row["status"] == "skipped" and row["fehlerklasse"] == "batch_not_observed")
    )


# ------------------------------------------------------------------ hashing


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalisierter_text(text: str) -> str:
    """Collapse whitespace and lowercase — the hashing basis for inhalt_hash.

    Two outlets that republish the same wire story rarely agree on exact
    spacing or capitalisation of surrounding boilerplate; this normalisation
    is what lets inhalt_hash catch that case at all.
    """
    return re.sub(r"\s+", " ", text).strip().lower()


# --------------------------------------------------------- candidate filter

# ADR-0022. ``merkmal`` keeps every article and lets the list annotate it;
# ``tuersteher`` is the pre-ADR-0022 behaviour and the rollback path, reachable
# by editing config/kandidatenfilter.yaml alone.
MODUS_MERKMAL = "merkmal"
MODUS_TUERSTEHER = "tuersteher"

# Origin marker for an article the keyword list did not recognise. It is not
# "unknown" -- we know exactly how it arrived, only not what kind of event it
# describes. Keeping it distinct from `direkt:<anlassart>` is what lets a query
# separate "the list had an opinion" from "the list was silent".
SUCHAUFTRAG_OHNE_ANLASS = "direkt:ohne_anlass"


def _unicode_suchtext(text: str) -> str:
    """NFKC + casefold + German umlaut equivalence for stable matching."""
    normalisiert = unicodedata.normalize("NFKC", text).casefold()
    normalisiert = normalisiert.translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue"}))
    # Dashes, slashes and HTML leftovers should behave like spaces. ``\w`` is
    # Unicode-aware, so the explicit boundaries still work for non-ASCII names.
    return re.sub(r"[^\w]+", " ", normalisiert).strip()


def _begriffsmuster(begriff: str) -> re.Pattern[str]:
    """Compile a configured phrase with explicit Unicode word boundaries."""
    teile = _unicode_suchtext(begriff).split()
    if not teile:
        raise ValueError("Leerer Begriff im Kandidatenfilter")
    kern = r"\s+".join(re.escape(teil) for teil in teile)
    return re.compile(rf"(?<!\w){kern}(?!\w)")


def _treffer_fuer_familien(text: str, familien: dict[str, Any], *, praefix: str) -> tuple[str, ...]:
    treffer: list[str] = []
    for familie, begriffe in familien.items():
        if not isinstance(begriffe, list):
            raise ValueError(f"Kandidatenfilter '{praefix}.{familie}' muss eine Liste sein")
        for begriff in begriffe:
            if _begriffsmuster(str(begriff)).search(text):
                treffer.append(f"{praefix}.{familie}:{begriff}")
                break
    return tuple(treffer)


def entscheide_kandidat(
    titel: str, kurztext: str, kandidatenfilter_cfg: dict[str, Any]
) -> Kandidatenentscheidung:
    """Select broad event candidates without judging company or cultural fit.

    Strong guide/provider indicators take precedence because these are articles
    *about selling advice*, not company events. Multiple positive occasion types
    are retained as ``mehrdeutig`` instead of being silently resolved by YAML
    order. Every match string includes category, family and configured term, so
    a discarded item remains explainable in aggregate logs.
    """
    text = _unicode_suchtext(f"{titel} {kurztext}")
    negative = _treffer_fuer_familien(
        text,
        kandidatenfilter_cfg.get("ausschlussindikatoren", {}),
        praefix="ausschluss",
    )

    positive: list[str] = []
    anlassarten: list[str] = []
    for anlassart, daten in kandidatenfilter_cfg.get("anlassarten", {}).items():
        familien = daten.get("begriffsfamilien", {}) if isinstance(daten, dict) else {}
        art_treffer = _treffer_fuer_familien(text, familien, praefix=str(anlassart))
        if art_treffer:
            anlassarten.append(str(anlassart))
            positive.extend(art_treffer)

    anlassart = None
    if anlassarten:
        anlassart = anlassarten[0] if len(anlassarten) == 1 else "mehrdeutig"

    if negative:
        # The occasion type travels even on a rejection since ADR-0022: an
        # article can carry both a real event and a provider phrase, and the
        # triage stage downstream needs to see the event to weigh it. Whether
        # the item is admitted stays a separate question -- `suchauftrag_id`
        # still returns None here, because a rejected item has no origin.
        return Kandidatenentscheidung(False, anlassart, tuple(positive), negative)
    if anlassart is None:
        return Kandidatenentscheidung(False, None, (), ())
    return Kandidatenentscheidung(True, anlassart, tuple(positive), ())


# ------------------------------------------------------------- company match

_RECHTSFORM_SUFFIX = r"(?:GmbH\s*&\s*Co\.?\s*KG|KGaA|GmbH|mbH|AG|SE|KG)"
_FIRMENNAME_MUSTER = re.compile(
    r"\b([A-ZÄÖÜ][A-Za-zÄÖÜäöüß0-9&\-.\s]{1,60}?\s" + _RECHTSFORM_SUFFIX + r")\b"
)
# IGNORECASE is required: once _SATZGRENZE strips a leading location clause
# ("Arnsberg. Bei der …"), the preposition ends up capitalised at the start of
# the remaining sentence, and a case-sensitive \bbei silently misses it.
_FIRMEN_KONTEXT_BEI = re.compile(r"^.*\bbei(?:\s+der|\s+dem|\s+den)?\s+(?=[A-ZÄÖÜ])", re.IGNORECASE)
# A preposition followed by a *definite article* is never part of a company
# name: "Mehrheitsbeteiligung an der Eco Kart GmbH" (observed 2026-08-08).
# The article is what makes this safe — "Bank für Sozialwirtschaft AG" has the
# same preposition but no article and must survive untouched, which is why the
# existing _FIRMEN_KONTEXT_BEI comment warns against matching ``für`` alone.
_FIRMEN_KONTEXT_PRAEPOSITION = re.compile(
    r"^.*\b(?:an|bei|durch|von|für|mit|über)\s+(?:der|dem|den|die|das)\s+(?=[A-ZÄÖÜ])",
    re.IGNORECASE,
)
# M&A headlines put the acquirer in front of the verb and the target behind it:
# "Fidelium Partners übernimmt Otto Fuchs Dülken GmbH & Co. KG". Keeping the
# whole phrase produced a company named after two firms at once. Cutting at the
# verb is also right on the merits — the target carries the transformation
# event, not the buyer. An explicit verb list rather than a generic pattern,
# for the same nachschlagen-statt-raten reason as ADR-0016.
_FIRMEN_KONTEXT_MA_VERB = re.compile(
    r"^.*\b(?:übernimmt|übernahm|kauft|erwirbt|erwarb|schluckt|fusioniert\s+mit|"
    r"beteiligt\s+sich\s+an|verkauft\s+an)\s+(?:der|die|das|den|dem)?\s*(?=[A-ZÄÖÜ])",
    re.IGNORECASE,
)
# ``^.*\b`` rather than a bare ``^``: the event noun is usually mid-sentence,
# as in "Fidelium Partners hat die Übernahme der Otto Fuchs Dülken GmbH & Co.
# KG abgeschlossen" (observed 2026-08-08). Anchored at the start only, this
# rule silently did nothing for exactly the headlines it was written for.
_FIRMEN_KONTEXT_EREIGNIS = re.compile(
    r"^.*\b(?:Führungswechsel|Neuaufstellung|Reorganisation|Fusion|Übernahme|Nachfolge|"
    r"Generationswechsel)\s+(?:der|des|von|bei(?:\s+der|\s+dem|\s+den)?)\s+",
    re.IGNORECASE,
)
_RECHTSFORM_ENTFERNEN = re.compile(
    r"\b(gmbh\s*&\s*co\.?\s*kg|kgaa|gmbh|mbh|ag|se|kg)\b", re.IGNORECASE
)
_SONDERZEICHEN = re.compile(r"[^a-z0-9äöüß\s]")
# The company-name regex above happily runs across sentence boundaries: the
# character class allows ".", so "Schweizer Bergsportmarke Mammut. Die Mammut
# Sports Group AG" matches as one candidate (soll-ist-nach-erstlauf-2026-08-08
# section 3). Cut at the last sentence-ending punctuation and keep only the
# tail — the legal-form suffix that anchored the match lives in the last
# sentence, never an earlier one.
#
# The two lookbehinds are not optional. Without them this rule DESTROYS more
# than it repairs:
#   - "GmbH & Co. KG" — the dot in "Co." is not a sentence end. A naive
#     version of this rule reduced "Hermann Vogt Bedachungen GmbH & Co. KG"
#     to bare "KG", i.e. every company using Germany's most common composite
#     legal form collapsed into one identity.
#   - "J. Müller GmbH" — a single capital before the dot is an initial, not a
#     sentence end.
# Requiring whitespace after the punctuation additionally protects decimals
# and domains ("logistik-heute.de") from being treated as boundaries.
_SATZGRENZE = re.compile(r"^.*(?<!\bCo)(?<![A-ZÄÖÜ])[.:;–|]\s", re.DOTALL)
# Headline grammar prefixes the entity with an article: "Die Mammut Sports
# Group AG". Dropping it is safe for identity because it is dropped
# consistently — the same company always normalises the same way.
_FIRMEN_ARTIKEL = re.compile(r"^(?:Die|Der|Das)\s+(?=[A-ZÄÖÜ])")


def erkenne_firmenname(text: str) -> str | None:
    """Mechanical extraction: a name directly followed by a legal-form suffix.

    Not an interpretation of content — a structural pattern match, the same
    kind of nachschlage-not-guess rule ADR-0016 applies to the hard filters.
    Returns None (unknown company) rather than guess from free text.
    """
    treffer = _FIRMENNAME_MUSTER.search(text)
    if not treffer:
        return None
    kandidat = re.sub(r"\s+", " ", treffer.group(1)).strip()
    # Headline grammar often starts before the legal entity, e.g.
    # "Führungswechsel bei der Beispiel GmbH". Keeping the whole phrase as
    # identity corrupts dedupe and every company-level rule. ``bei`` is a
    # sufficiently strong boundary; broader words such as ``für`` would break
    # legitimate names like "Bank für Sozialwirtschaft AG".
    # Order matters. Strip the preceding sentence FIRST — a leading location
    # clause ("Arnsberg. Bei der …") otherwise hides the preposition from every
    # rule below it. Then the grammatical prefixes, then the article that opens
    # whatever sentence is left.
    kandidat = _SATZGRENZE.sub("", kandidat).strip()
    kandidat = _FIRMEN_KONTEXT_BEI.sub("", kandidat).strip()
    kandidat = _FIRMEN_KONTEXT_PRAEPOSITION.sub("", kandidat).strip()
    kandidat = _FIRMEN_KONTEXT_MA_VERB.sub("", kandidat).strip()
    kandidat = _FIRMEN_KONTEXT_EREIGNIS.sub("", kandidat).strip()
    kandidat = _FIRMEN_ARTIKEL.sub("", kandidat).strip()
    if len(kandidat) > 80:
        # The lazy quantifier still backtracked across a whole clause
        # (e.g. a colon-led headline) — better no match than a bad one.
        return None
    return kandidat


def normalisierter_firmenname(name: str) -> str:
    """kleingeschrieben, Rechtsformzusatz weg, Sonderzeichen weg.

    Must match companies.name_normalisiert exactly (ADR-0003 point 3), or
    the same company silently gets a second row on the next run.
    """
    ohne_rechtsform = _RECHTSFORM_ENTFERNEN.sub(" ", name.lower())
    ohne_sonderzeichen = _SONDERZEICHEN.sub(" ", ohne_rechtsform)
    return re.sub(r"\s+", " ", ohne_sonderzeichen).strip()


def firma_id_fuer_namen(conn: sqlite3.Connection, name: str, wenn: str) -> int | None:
    """Look up or create the companies row for an already-extracted name.

    The single writer for `companies`. scanner/identify.py calls this with the
    model's answer and firma_id() below calls it with the pattern matcher's, so
    both sources normalise identically -- otherwise the same company would get
    a second row the moment the two disagreed on spacing or legal form
    (ADR-0003 point 3).
    """
    kandidat = name.strip()
    if not kandidat:
        return None
    normalisiert = normalisierter_firmenname(kandidat)
    if not normalisiert:
        return None
    zeile = conn.execute(
        "SELECT id FROM companies WHERE name_normalisiert = ?", (normalisiert,)
    ).fetchone()
    if zeile is not None:
        return int(zeile["id"])
    cursor = conn.execute(
        "INSERT INTO companies (name, name_normalisiert, erstmals_gesehen) VALUES (?, ?, ?)",
        (kandidat, normalisiert, wenn),
    )
    conn.commit()
    return cursor.lastrowid


def firma_id(conn: sqlite3.Connection, titel: str, roh_text: str, wenn: str) -> int | None:
    """Look up or create the company row for a finding. None if unrecognised."""
    kandidat = erkenne_firmenname(titel) or erkenne_firmenname(roh_text[:2000])
    if not kandidat:
        return None
    return firma_id_fuer_namen(conn, kandidat, wenn)


# ----------------------------------------------------------------- age filter


def _zu_alt(datumsangabe: str | None, max_alter_tage: int, jetzt: datetime) -> bool:
    """True only if the age is POSITIVELY known to exceed the window.

    An unparseable or missing date is not treated as too old: silently
    dropping what we cannot measure would repeat exactly the mistake ADR-0016
    calls "the most dangerous stage in the whole cascade" — a filter that
    discards without a trace. Anthropic currently returns human-readable
    English dates in ``page_age``; direct sources use ISO-8601.
    """
    if not datumsangabe:
        return False
    wert = datumsangabe.rstrip("Z").strip()
    try:
        datum = datetime.fromisoformat(wert)
    except ValueError:
        datum = None
        for format_string in ("%B %d, %Y", "%b %d, %Y"):
            try:
                datum = datetime.strptime(wert, format_string)
                break
            except ValueError:
                continue
        if datum is None:
            return False
    if datum.tzinfo is None:
        datum = datum.replace(tzinfo=UTC)
    return (jetzt - datum).days > max_alter_tage


# ------------------------------------------------------------------- storage


def _fund_einfuegen(conn: sqlite3.Connection, run_id: int, fund: RohFund) -> bool:
    """INSERT OR IGNORE — the database enforces de-duplication, not this code.

    Returns True only if a new row was actually created.
    """
    url_hash = sha256_hex(fund.quelle_url)
    inhalt_hash = sha256_hex(normalisierter_text(fund.roh_text))
    company_id = firma_id(conn, fund.titel, fund.roh_text, fund.gefunden_am)
    cursor = conn.execute(
        """INSERT OR IGNORE INTO findings
           (company_id, titel, quelle_url, quelle_domain, roh_text, seite_alter,
            url_hash, inhalt_hash, gefunden_am, suchauftrag_id, anlassart, run_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            company_id,
            fund.titel,
            fund.quelle_url,
            fund.quelle_domain,
            fund.roh_text,
            fund.seite_alter,
            url_hash,
            inhalt_hash,
            fund.gefunden_am,
            fund.suchauftrag_id,
            fund.anlassart,
            run_id,
        ),
    )
    neu = cursor.rowcount > 0
    if neu and company_id is not None:
        # The matcher's assignment goes into the history the moment it is made
        # (ADR-0020). Without this, a company the matcher recognised here and
        # `identify` later cleared would vanish without trace: the only
        # finding_companies row would be the model's, carrying NULL, and the
        # claim that every assignment is recorded would be false for exactly
        # the findings where it matters. The v6->v7 migration backfilled the
        # past; this covers the future.
        #
        # Written only when a company was actually recognised, matching the
        # migration's semantics: a row here means "the matcher assigned this",
        # not "the matcher looked".
        conn.execute(
            """INSERT OR IGNORE INTO finding_companies
                   (finding_id, company_id, firmenname, quelle, ist_gegenstand,
                    begruendung, prompt_version, erkannt_am, run_id)
               SELECT ?, ?, c.name, 'regex', 1,
                      'Muster-Erkenner der Erfassung: Name mit Rechtsform im Text gefunden.',
                      NULL, ?, ?
               FROM companies c WHERE c.id = ?""",
            (cursor.lastrowid, company_id, fund.gefunden_am, run_id, company_id),
        )
    conn.commit()
    return neu


# --------------------------------------------------------------- direct fetch

_TAG_MUSTER = re.compile(r"<[^>]+>")
# The exact set openpyxl rejects (its ILLEGAL_CHARACTERS_RE), minus tab,
# newline and carriage return, which the whitespace collapse handles.
_STEUERZEICHEN = re.compile(r"[\x00-\x08\x0b-\x0c\x0e-\x1f]")


def _html_bereinigen(html: str) -> str:
    """Strip WordPress's rendered HTML down to plain text for roh_text.

    Control characters are removed here, at the point of entry, rather than
    where they hurt. Observed 09.08.2026: five feed titles carried a literal
    BEL (0x07), and openpyxl refuses to put one in a cell -- so a single such
    article becoming a candidate would crash `report` with
    IllegalCharacterError at the very end of a run, after every model call had
    already been paid for. Cleaning at the source means the database never
    holds a value the report cannot render.

    Tab, newline and carriage return are deliberately not in the class: the
    whitespace collapse below turns them into ordinary spaces.
    """
    ohne_tags = _TAG_MUSTER.sub(" ", html)
    ohne_steuerzeichen = _STEUERZEICHEN.sub("", unescape(ohne_tags))
    return re.sub(r"\s+", " ", ohne_steuerzeichen).strip()


class _ArtikelText(HTMLParser):
    """Visible text of a web page, narrowed to the article where one is marked.

    For the sitemap path, which reads whole pages rather than an article body
    an interface hands over. The plain tag strip kept everything: inline
    scripts, menus, footers, teaser lists. Measured on 21.11.2026 on four
    trade-press sites: around 60.000 characters per page, of which the article
    was a small part -- and every character beyond it is paid for in the
    assessment and blurs what the model reads.

    Text inside `<article>` is collected per element; the longest one wins,
    because teaser boxes are often `<article>` too. Without one, `<main>`;
    without that, the whole page minus navigation.
    """

    _UEBERSPRINGEN = frozenset(
        {
            "script",
            "style",
            "template",
            "noscript",
            "svg",
            "nav",
            "header",
            "footer",
            "aside",
            "form",
            "button",
            "iframe",
        }
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._sprung = 0
        self._artikel_tiefe = 0
        self._main_tiefe = 0
        self._artikel: list[list[str]] = []
        self._main: list[str] = []
        self._alles: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag in self._UEBERSPRINGEN:
            self._sprung += 1
        elif tag == "article":
            if self._artikel_tiefe == 0:
                self._artikel.append([])
            self._artikel_tiefe += 1
        elif tag == "main":
            self._main_tiefe += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in self._UEBERSPRINGEN and self._sprung:
            self._sprung -= 1
        elif tag == "article" and self._artikel_tiefe:
            self._artikel_tiefe -= 1
        elif tag == "main" and self._main_tiefe:
            self._main_tiefe -= 1

    def handle_data(self, data: str) -> None:
        if self._sprung or not data.strip():
            return
        self._alles.append(data)
        if self._main_tiefe:
            self._main.append(data)
        if self._artikel_tiefe:
            self._artikel[-1].append(data)

    def text(self, mindestlaenge: int = 200) -> str:
        def sauber(teile: list[str]) -> str:
            return re.sub(r"\s+", " ", _STEUERZEICHEN.sub("", " ".join(teile))).strip()

        kandidaten = sorted((sauber(t) for t in self._artikel), key=len, reverse=True)
        for text in (*kandidaten[:1], sauber(self._main), sauber(self._alles)):
            if len(text) >= mindestlaenge:
                return text
        return sauber(self._alles)


def _seitentext(html: str) -> str:
    """Article text of a fetched page; the crude strip if the parser fails."""
    sammler = _ArtikelText()
    try:
        sammler.feed(html)
        sammler.close()
    except Exception:  # noqa: BLE001 -- broken HTML is the normal case on the web
        return _html_bereinigen(html)
    return sammler.text()


def _beitraege_zu_funden(
    beitraege: list[dict[str, Any]],
    domain: str,
    kandidatenfilter_cfg: dict[str, Any],
    statistik: Counter[str] | None = None,
    max_zeichen: int = 0,
) -> list[RohFund]:
    """Turn one page of WordPress posts into findings.

    Since ADR-0022 the keyword list no longer decides admission, it annotates:
    in mode ``merkmal`` every article is kept and ``anlassart`` carries the
    list's opinion for the stages downstream. Measured reason: the list kept
    19 of 431 articles and discarded 26 genuine cases along with them, and a
    discarded article left no row anywhere -- so nobody could count, review or
    release what it threw away. Mode ``tuersteher`` restores the old behaviour
    without touching code.
    """
    modus = str(kandidatenfilter_cfg.get("modus", MODUS_MERKMAL)).strip().lower()
    if modus not in {MODUS_MERKMAL, MODUS_TUERSTEHER}:
        raise ValueError(
            f"kandidatenfilter.yaml: modus '{modus}' ist unbekannt "
            f"(erlaubt: {MODUS_MERKMAL}, {MODUS_TUERSTEHER})"
        )
    jetzt = _jetzt_iso()
    funde = []
    for beitrag in beitraege:
        if statistik is not None:
            statistik["geprueft"] += 1
        titel = _html_bereinigen(beitrag.get("title", {}).get("rendered", ""))
        text = _html_bereinigen(beitrag.get("content", {}).get("rendered", ""))
        kurztext = _html_bereinigen(beitrag.get("excerpt", {}).get("rendered", ""))
        if not kurztext:
            # WordPress always exposes excerpt in the normal response. The
            # bounded fallback keeps a variant API high-recall without turning
            # the filter into a full-article semantic judgement.
            kurztext = text[:1000]
        if max_zeichen and len(text) > max_zeichen:
            # Measured 10.08.2026: one single finding -- mawi-on.de's monthly
            # "Handelsregister für Juli 2026" collection page -- carried
            # 374.615 characters and would alone have been a quarter of the
            # run's whole assessment input. A collection page is not an
            # article. Truncating keeps it visible and reviewable instead of
            # dropping it silently, which ADR-0022 argues against.
            text = text[:max_zeichen]
            if statistik is not None:
                statistik["text_gekuerzt"] += 1
        link = beitrag.get("link")
        if not text or not link:
            if statistik is not None:
                statistik["unvollstaendig"] += 1
            continue
        entscheidung = entscheide_kandidat(titel, kurztext, kandidatenfilter_cfg)
        if not entscheidung.angenommen:
            # The counters stay exactly as they were, but their meaning changed
            # with ADR-0022: in mode ``merkmal`` they record what the old
            # doorman WOULD have done, which is what makes the switch's effect
            # measurable against the 09.08.2026 baseline instead of merely
            # asserted.
            if statistik is not None:
                statistik["verworfen"] += 1
                if entscheidung.ausschluss_treffer:
                    for treffer in entscheidung.ausschluss_treffer:
                        statistik[treffer.split(":", 1)[0]] += 1
                else:
                    statistik["ohne_anlass"] += 1
            if modus == MODUS_TUERSTEHER:
                continue
            if statistik is not None:
                statistik["trotzdem_behalten"] += 1
        elif statistik is not None:
            statistik[f"anlass:{entscheidung.anlassart}"] += 1
        funde.append(
            RohFund(
                titel=titel,
                quelle_url=link,
                quelle_domain=domain,
                roh_text=text,
                seite_alter=beitrag.get("date"),
                gefunden_am=jetzt,
                suchauftrag_id=entscheidung.suchauftrag_id or SUCHAUFTRAG_OHNE_ANLASS,
                anlassart=entscheidung.anlassart,
            )
        )
    return funde


def _sammle_wp(
    client: Any,
    domain: str,
    seit: datetime,
    bis: datetime,
    kandidatenfilter_cfg: dict[str, Any],
    statistik: Counter[str],
    max_zeichen: int = 0,
) -> list[RohFund]:
    """One domain's WordPress REST API, all pages, per ADR context in the plan.

    Aborts and reports THIS domain only on an unexpected response — a
    wrong-shaped answer is documented and skipped, never guessed at
    (task instruction: "Abbruch: wenn die Schnittstelle einer Domain anders
    antwortet").
    """
    basis_url = f"https://www.{domain}/wp-json/wp/v2/posts"
    parameter: dict[str, Any] = {
        "after": seit.strftime("%Y-%m-%dT%H:%M:%S"),
        "before": bis.strftime("%Y-%m-%dT%H:%M:%S"),
        "per_page": 100,
        "page": 1,
    }
    try:
        antwort = client.get(basis_url, params=parameter, timeout=30.0)
    except httpx.HTTPError as fehler:
        statistik["abruf_fehler"] += 1
        statistik["retryable_error"] += 1
        print(
            f"[collect] {domain}: Direktabruf nicht erreichbar ({fehler.__class__.__name__}) "
            "-- Domain wird uebersprungen."
        )
        return []
    if antwort.status_code != 200:
        statistik["http_status"] = int(antwort.status_code)
        if antwort.status_code == 429 or antwort.status_code >= 500:
            statistik["retryable_error"] += 1
        else:
            statistik["permanent_error"] += 1
        print(
            f"[collect] {domain}: Direktabruf antwortet mit {antwort.status_code} "
            "statt 200 -- Domain wird uebersprungen, nicht geraten."
        )
        return []

    try:
        body = antwort.json()
        if not isinstance(body, list):
            raise ValueError("WordPress-Antwort ist keine Liste")
        funde = _beitraege_zu_funden(body, domain, kandidatenfilter_cfg, statistik, max_zeichen)
        # WordPress answers an empty result set with "x-wp-totalpages: 0".
        # Treating that as a broken contract was wrong: measured 10.08.2026,
        # it reported seven healthy sources as failures merely because they
        # had published nothing inside the date window. Only a negative count
        # is impossible.
        gesamtseiten = int(antwort.headers.get("x-wp-totalpages", "1"))
        if gesamtseiten < 0:
            raise ValueError("WordPress-Seitenzahl ist negativ")
    except (AttributeError, TypeError, ValueError):
        statistik["permanent_error"] += 1
        print(
            f"[collect] {domain}: Direktabruf hat ein unbekanntes Antwortschema "
            "-- Domain wird uebersprungen, nicht geraten."
        )
        return []
    for seite in range(2, gesamtseiten + 1):
        parameter["page"] = seite
        try:
            antwort = client.get(basis_url, params=parameter, timeout=30.0)
        except httpx.HTTPError as fehler:
            statistik["abruf_fehler"] += 1
            statistik["retryable_error"] += 1
            print(
                f"[collect] {domain}: Seite {seite} nicht erreichbar "
                f"({fehler.__class__.__name__}) -- restliche Seiten werden uebersprungen."
            )
            break
        if antwort.status_code != 200:
            statistik["http_status"] = int(antwort.status_code)
            if antwort.status_code == 429 or antwort.status_code >= 500:
                statistik["retryable_error"] += 1
            else:
                statistik["permanent_error"] += 1
            print(
                f"[collect] {domain}: Seite {seite} antwortet mit {antwort.status_code} "
                "-- restliche Seiten dieser Domain werden uebersprungen."
            )
            break
        try:
            body = antwort.json()
            if not isinstance(body, list):
                raise ValueError("WordPress-Antwort ist keine Liste")
            funde.extend(
                _beitraege_zu_funden(body, domain, kandidatenfilter_cfg, statistik, max_zeichen)
            )
        except (AttributeError, TypeError, ValueError):
            statistik["permanent_error"] += 1
            print(
                f"[collect] {domain}: Seite {seite} hat ein unbekanntes Antwortschema "
                "-- restliche Seiten werden uebersprungen."
            )
            break
    return funde


_ATOM = "{http://www.w3.org/2005/Atom}"
_CONTENT_ENCODED = "{http://purl.org/rss/1.0/modules/content/}encoded"


def _feed_datum(rohwert: str | None) -> datetime | None:
    """Parse the two date formats feeds actually use, never guess a third."""
    if not rohwert:
        return None
    text = rohwert.strip()
    try:  # RSS 2.0 uses RFC 822 ("Sat, 08 Aug 2026 09:20:00 +0200").
        return parsedate_to_datetime(text).replace(tzinfo=None)
    except (TypeError, ValueError, IndexError):
        pass
    try:  # Atom uses ISO 8601, sometimes with a trailing "Z".
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _feed_zu_beitraegen(
    rohxml: str,
    seit: datetime,
    bis: datetime,
    statistik: Counter[str],
) -> list[dict[str, Any]]:
    """Translate RSS 2.0 and Atom entries into the WordPress post shape.

    Deliberate design: the feed path produces exactly the dicts
    ``_beitraege_zu_funden`` already consumes. That way the new source type
    inherits the candidate filter, the ADR-0022 mode switch, the statistics
    and the dedup hashes unchanged, instead of growing a second, divergent
    admission path that nobody would keep in sync.

    Feeds carry no date window, so the caller's ``seit``/``bis`` is applied
    here. An entry without a parseable date is KEPT, not dropped -- losing a
    real article to a date format we failed to read would be the worse error,
    and the downstream age filter still sees it.
    """
    wurzel = ET.fromstring(rohxml)
    eintraege = wurzel.findall(".//item") or wurzel.findall(f".//{_ATOM}entry")
    beitraege: list[dict[str, Any]] = []
    for eintrag in eintraege:
        statistik["feed_eintraege"] += 1
        datum = _feed_datum(
            _feed_text(eintrag, "pubDate")
            or _feed_text(eintrag, f"{_ATOM}updated")
            or _feed_text(eintrag, f"{_ATOM}published")
        )
        if datum is not None and not (seit <= datum <= bis):
            statistik["feed_ausserhalb_zeitfenster"] += 1
            continue
        link = _feed_text(eintrag, "link")
        if not link:  # Atom puts the address in an attribute, not in the text.
            knoten = eintrag.find(f"{_ATOM}link")
            link = knoten.get("href") if knoten is not None else None
        # Longest wins: content:encoded carries the full article where the
        # publisher offers one, description often only a teaser.
        text = max(
            (
                _feed_text(eintrag, _CONTENT_ENCODED) or "",
                _feed_text(eintrag, "description") or "",
                _feed_text(eintrag, f"{_ATOM}content") or "",
                _feed_text(eintrag, f"{_ATOM}summary") or "",
            ),
            key=len,
        )
        beitraege.append(
            {
                "title": {"rendered": _feed_text(eintrag, "title") or ""},
                "content": {"rendered": text},
                "excerpt": {"rendered": ""},
                "link": link,
                "date": datum.isoformat() if datum else None,
            }
        )
    return beitraege


def _feed_text(eintrag: ET.Element, name: str) -> str | None:
    knoten = eintrag.find(name)
    if knoten is None:
        return None
    return "".join(knoten.itertext()).strip() or None


def _sammle_feed(
    client: Any,
    eintrag: _QuellenEintrag,
    seit: datetime,
    bis: datetime,
    kandidatenfilter_cfg: dict[str, Any],
    statistik: Counter[str],
    max_zeichen: int = 0,
) -> list[RohFund]:
    """One domain's RSS or Atom feed, isolated per ADR-0018 like the WP path."""
    domain = eintrag.domain
    if not eintrag.feed_url:
        statistik["permanent_error"] += 1
        print(f"[collect] {domain}: Modus 'feed' ohne feed_url -- Domain wird uebersprungen.")
        return []
    try:
        antwort = client.get(eintrag.feed_url, timeout=30.0, follow_redirects=True)
    except httpx.HTTPError as fehler:
        statistik["abruf_fehler"] += 1
        statistik["retryable_error"] += 1
        print(
            f"[collect] {domain}: Feed nicht erreichbar ({fehler.__class__.__name__}) "
            "-- Domain wird uebersprungen."
        )
        return []
    if antwort.status_code != 200:
        statistik["http_status"] = int(antwort.status_code)
        if antwort.status_code == 429 or antwort.status_code >= 500:
            statistik["retryable_error"] += 1
        else:
            statistik["permanent_error"] += 1
        print(
            f"[collect] {domain}: Feed antwortet mit {antwort.status_code} statt 200 "
            "-- Domain wird uebersprungen, nicht geraten."
        )
        return []
    try:
        beitraege = _feed_zu_beitraegen(antwort.text, seit, bis, statistik)
    except ET.ParseError:
        statistik["permanent_error"] += 1
        print(
            f"[collect] {domain}: Feed ist kein gueltiges XML "
            "-- Domain wird uebersprungen, nicht geraten."
        )
        return []
    return _beitraege_zu_funden(beitraege, domain, kandidatenfilter_cfg, statistik, max_zeichen)


def _sitemap_adressen(
    xml_text: str, pfadmuster: str | None, seit: datetime, bis: datetime, statistik: Counter[str]
) -> tuple[list[str], dict[str, str]]:
    """Adressen aus einer Sitemap, gefiltert nach Pfadmuster und Änderungsdatum.

    Eine Sitemap ist die maschinenlesbare Inhaltsangabe einer Website: eine
    Liste aller Adressen, meist mit dem Datum der letzten Änderung. Fast jede
    Seite führt eine, weil Suchmaschinen sie erwarten — und genau das macht sie
    zum dritten Abrufweg für alles, was weder Feed noch offene Schnittstelle
    anbietet.

    `lastmod` wird nur genutzt, wenn es da ist. Fehlt es, wandert die Adresse
    trotzdem in die Liste: Ein Archiv ohne Datumsangaben ist kein Grund, es
    liegen zu lassen — der Dublettenschutz über `url_hash` verhindert, dass
    dieselbe Seite zweimal Kosten erzeugt.
    """
    try:
        baum = ET.fromstring(xml_text)
    except ET.ParseError:
        statistik["permanent_error"] += 1
        return [], {}
    raum = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    adressen: list[str] = []
    daten: dict[str, str] = {}
    for eintrag in baum.iter(f"{raum}url"):
        ort = eintrag.findtext(f"{raum}loc")
        if not ort:
            continue
        if pfadmuster and pfadmuster not in ort:
            continue
        rohdatum = eintrag.findtext(f"{raum}lastmod")
        if rohdatum:
            datum = _feed_datum(rohdatum)
            if datum is not None and not (seit <= datum <= bis):
                statistik["ausserhalb_zeitraum"] += 1
                continue
        adressen.append(ort)
        if rohdatum:
            daten[ort] = rohdatum
    return adressen, daten


def _sitemap_holen(
    client: Any, ziel: str, domain: str, statistik: Counter[str], *, fatal: bool = True
) -> str | None:
    """Fetch one sitemap document; None on any failure.

    `fatal=False` is for the parts of an index: one broken part must not mark
    the whole source as failed while the other parts still deliver.
    """
    try:
        antwort = client.get(ziel, timeout=30.0, follow_redirects=True)
    except httpx.HTTPError as fehler:
        if fatal:
            statistik["abruf_fehler"] += 1
            statistik["retryable_error"] += 1
        else:
            statistik["untersitemap_fehler"] += 1
        print(f"[collect] {domain}: Sitemap {ziel} nicht erreichbar ({fehler.__class__.__name__}).")
        return None
    if antwort.status_code != 200:
        if fatal:
            statistik["http_status"] = int(antwort.status_code)
            if antwort.status_code == 429 or antwort.status_code >= 500:
                statistik["retryable_error"] += 1
            else:
                statistik["permanent_error"] += 1
        else:
            statistik["untersitemap_fehler"] += 1
        print(
            f"[collect] {domain}: Sitemap {ziel} antwortet mit {antwort.status_code} statt 200 "
            "-- nicht geraten."
        )
        return None
    return str(antwort.text)


def _sitemap_index(xml_text: str, seit: datetime) -> list[str] | None:
    """Part-sitemap addresses if this document is a sitemap index, else None.

    A part whose `lastmod` lies before the start of the window cannot hold a
    new address and is skipped -- that keeps an archive of old parts from
    being read on every run.
    """
    try:
        baum = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    raum = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    if baum.tag != f"{raum}sitemapindex":
        return None
    teile: list[str] = []
    for eintrag in baum.iter(f"{raum}sitemap"):
        ort = (eintrag.findtext(f"{raum}loc") or "").strip()
        if not ort:
            continue
        rohdatum = eintrag.findtext(f"{raum}lastmod")
        datum = _feed_datum(rohdatum) if rohdatum else None
        if datum is not None and datum < seit:
            continue
        teile.append(ort)
    return teile


def _neueste_zuerst(adressen: list[str], rohdaten: dict[str, str]) -> list[str]:
    """Dated addresses newest first, then the undated ones in reverse order.

    A single sitemap usually lists oldest first, so reversing it was enough.
    Several parts of an index are not in one order, and the cap per run must
    still keep the current articles, not those from the oldest part.
    """
    datiert: list[tuple[datetime, str]] = []
    ohne: list[str] = []
    for adresse in adressen:
        roh = rohdaten.get(adresse)
        datum = _feed_datum(roh) if roh else None
        if datum is None:
            ohne.append(adresse)
        else:
            datiert.append((datum, adresse))
    datiert.sort(key=lambda paar: paar[0], reverse=True)
    return [a for _, a in datiert] + list(reversed(ohne))


def _sammle_sitemap(
    client: Any,
    eintrag: _QuellenEintrag,
    seit: datetime,
    bis: datetime,
    kandidatenfilter_cfg: dict[str, Any],
    statistik: Counter[str],
    max_zeichen: int = 0,
    max_seiten: int = 60,
    max_untersitemaps: int = 20,
) -> list[RohFund]:
    """Der dritte Abrufweg: Sitemap lesen, Seiten holen, Text auslesen.

    Gebaut am 12.08.2026, weil neun geprüfte Quellen daran hingen. Personalien-
    Rubriken, Jury-Begründungen und Praxisbeispiele stehen fast nie in einem Feed
    und fast nie in einer offenen Schnittstelle — sie sind normale Webseiten. Ohne
    diesen Weg war die Recherche wertlos: gefunden, geprüft, nicht nutzbar.

    `max_seiten` deckelt den Abruf je Lauf. Ohne Deckel würde ein Archiv mit
    2.894 Einträgen beim ersten Lauf 2.894 Abrufe erzeugen — was technisch
    ginge, aber unhöflich gegenüber der Quelle ist und den Lauf über Stunden
    zieht. Der Deckel greift von den NEUESTEN Adressen aus; ältere kommen bei
    den folgenden Läufen dazu, weil der Dublettenschutz die bereits geholten
    überspringt.

    Ein Sitemap-Index (eine Sitemap, die nur auf weitere Sitemaps verweist)
    wird eine Ebene tief verfolgt. Große Systeme teilen ihre Inhaltsangabe so
    auf, etwa in Blöcke zu tausend Adressen. `max_untersitemaps` deckelt die
    Zahl der Teil-Sitemaps, die ein Lauf liest.
    """
    domain = eintrag.domain
    ziel = eintrag.sitemap_url or f"https://www.{domain}/sitemap.xml"
    text = _sitemap_holen(client, ziel, domain, statistik)
    if text is None:
        return []

    unter = _sitemap_index(text, seit)
    if unter is None:
        adressen, rohdaten = _sitemap_adressen(text, eintrag.pfadmuster, seit, bis, statistik)
    else:
        adressen, rohdaten = [], {}
        for unter_ziel in unter[:max_untersitemaps]:
            unter_text = _sitemap_holen(client, unter_ziel, domain, statistik, fatal=False)
            if unter_text is None:
                continue
            teil, teil_daten = _sitemap_adressen(
                unter_text, eintrag.pfadmuster, seit, bis, statistik
            )
            adressen.extend(teil)
            rohdaten.update(teil_daten)
    if not adressen:
        return []
    adressen = _neueste_zuerst(adressen, rohdaten)[:max_seiten]

    beitraege: list[dict[str, Any]] = []
    for adresse in adressen:
        try:
            seite = client.get(adresse, timeout=20.0, follow_redirects=True)
        except httpx.HTTPError:
            statistik["seite_nicht_erreichbar"] += 1
            continue
        if seite.status_code != 200:
            statistik["seite_http_fehler"] += 1
            continue
        text = _seitentext(seite.text)
        if len(text) < 200:
            statistik["seite_ohne_text"] += 1
            continue
        # Titel aus dem <title>, ohne Seitennamen dahinter. Der Titel trägt bei
        # Personalien-Meldungen Name, Position und Firma und ist damit oft
        # aussagekräftiger als der Fließtext.
        titel_treffer = re.search(r"<title[^>]*>(.*?)</title>", seite.text, re.S | re.I)
        titel = titel_treffer.group(1).strip() if titel_treffer else adresse
        titel = re.sub(r"\s*[|–-]\s*[^|–-]{0,40}$", "", _html_bereinigen(titel)).strip()
        # Dieselbe Struktur wie die WordPress-Antwort, damit `_beitraege_zu_funden`
        # beide Wege gleich behandelt. Der erste Entwurf nutzte eigene Feldnamen
        # (`url` statt `link`) — der Filter verwarf daraufhin JEDEN Beitrag als
        # unvollständig, ohne dass irgendwo ein Fehler erschien.
        beitraege.append(
            {
                "title": {"rendered": titel[:300] or adresse},
                "content": {"rendered": text},
                "excerpt": {"rendered": text[:1000]},
                "link": adresse,
                "date": rohdaten.get(adresse),
            }
        )
    return _beitraege_zu_funden(beitraege, domain, kandidatenfilter_cfg, statistik, max_zeichen)


def sammle_direktabruf(
    conn: sqlite3.Connection,
    run_id: int,
    domains_cfg: dict[str, Any],
    max_alter_tage: int,
    kandidatenfilter_cfg: dict[str, Any] | None = None,
) -> CollectResult:
    """Fetch every free source independently and ledger its outcome.

    Two connectors share this loop because they share everything that matters:
    the same isolation per source (ADR-0018), the same candidate filter, the
    same dedup. Only the fetch differs -- WordPress REST takes a date window,
    a feed does not and gets filtered after the fact.
    """
    filter_cfg = kandidatenfilter_cfg or lade_yaml("kandidatenfilter.yaml")
    max_zeichen = int(lade_yaml("lauf.yaml").get("max_zeichen_je_fund", 0))
    jetzt = datetime.now(UTC)
    seit = (jetzt - timedelta(days=max_alter_tage)).replace(tzinfo=None)
    bis = jetzt.replace(tzinfo=None)

    neu = 0
    erfolgreich: list[str] = []
    leer: list[str] = []
    fehlerhaft: list[str] = []
    quellen = [
        eintrag
        for connector in ("wordpress", "feed", "sitemap", "gleif")
        for eintrag in _quellen_eintraege(domains_cfg, connector)
    ]
    # follow_redirects: measured 10.08.2026 -- 12 of 41 sources answered 301
    # because they redirect www to apex or http to https. Without this the
    # scanner reported them as broken and silently lost a third of the free
    # sources. A redirect is a normal answer, not a contract violation.
    with httpx.Client(
        headers={"User-Agent": "transformation-scanner/0.1 (+HDS)"},
        follow_redirects=True,
    ) as client:
        for eintrag in quellen:
            domain = eintrag.domain
            connector = eintrag.modus
            if _quelleneinheit_abgeschlossen(conn, run_id, eintrag.source_id, None, connector):
                print(f"[collect] {domain}: im Lauf bereits abgeschlossen -- übersprungen.")
                continue
            gestartet_am = _jetzt_iso()
            statistik: Counter[str] = Counter()
            try:
                if connector == "feed":
                    funde = _sammle_feed(
                        client, eintrag, seit, bis, filter_cfg, statistik, max_zeichen
                    )
                elif connector == "sitemap":
                    funde = _sammle_sitemap(
                        client, eintrag, seit, bis, filter_cfg, statistik, max_zeichen
                    )
                elif connector == "gleif":
                    # Deferred import breaks the cycle: gleif.py imports RohFund
                    # from this module, so it can only be imported once this
                    # module has finished loading, not at collect.py's own top.
                    from scanner.gleif import sammle_gleif

                    funde = sammle_gleif(client, domain, eintrag.feed_url or "", statistik)
                else:
                    funde = _sammle_wp(
                        client, domain, seit, bis, filter_cfg, statistik, max_zeichen
                    )
            except Exception as fehler:
                statistik["permanent_error"] += 1
                funde = []
                print(
                    f"[collect] {domain}: unerwarteter Connectorfehler "
                    f"({fehler.__class__.__name__}) -- Domain wird übersprungen."
                )
            verwertbare_funde = 0
            for fund in funde:
                if _zu_alt(fund.seite_alter, max_alter_tage, jetzt):
                    statistik["zu_alt"] += 1
                    continue
                verwertbare_funde += 1
                if _fund_einfuegen(conn, run_id, fund):
                    neu += 1
                    statistik["gespeichert"] += 1
                else:
                    statistik["duplikat"] += 1
            details = ", ".join(f"{name}={anzahl}" for name, anzahl in sorted(statistik.items()))
            print(f"[collect] {domain}: Kandidatenfilter {details or 'keine Beitraege'}")
            if statistik["retryable_error"]:
                status = "retryable_error"
                fehlerklasse = "source_transient"
                fehlerhaft.append(eintrag.source_id)
            elif statistik["permanent_error"]:
                status = "permanent_error"
                fehlerklasse = "source_contract"
                fehlerhaft.append(eintrag.source_id)
            elif verwertbare_funde:
                status = "success"
                fehlerklasse = None
                erfolgreich.append(eintrag.source_id)
            else:
                status = "empty"
                fehlerklasse = None
                leer.append(eintrag.source_id)
            _quellenversuch_schreiben(
                conn,
                run_id,
                eintrag.source_id,
                task_id=None,
                connector=connector,
                status=status,
                gestartet_am=gestartet_am,
                datensaetze=verwertbare_funde,
                http_status=int(statistik["http_status"]) or None,
                fehlerklasse=fehlerklasse,
                fehlermeldung=(
                    "WordPress-Quelle nach isoliertem Abruffehler übersprungen."
                    if fehlerklasse
                    else None
                ),
            )
    return CollectResult(neu, tuple(erfolgreich), tuple(leer), tuple(fehlerhaft))


# ------------------------------------------------------------------ web search


def _websuche_domains(domains_cfg: dict[str, Any]) -> list[str]:
    """Every active and locally valid web-search hostname, deterministically sorted."""
    domains = [row.domain for row in _quellen_eintraege(domains_cfg, "web_search")]
    return sorted({domain for domain in domains if _domain_ist_gueltig(domain)})


def _websuche_prompt(beschreibung: str) -> str:
    """The auftrag's `beschreibung` goes in verbatim — it is the only steering
    the search has, since the web search tool takes no query parameter."""
    return (
        f"{beschreibung}\n\n"
        "Nutze die Websuche, um aktuelle deutsche Presseartikel zu diesem Thema zu "
        "finden. Rufe fuer JEDES Suchergebnis, das zum Thema passt, zusaetzlich "
        "web_fetch auf den genauen Treffer-Link auf, damit der Volltext geladen wird. "
        "Fasse nichts zusammen und bewerte nichts inhaltlich -- der Volltext wird "
        "ausschliesslich aus dem Werkzeug-Ergebnis gelesen, nicht aus deiner Antwort."
    )


def _block_feld(block: Any, name: str, default: Any = None) -> Any:
    """Read a field whether the SDK hands back an object or a dict (mirrors
    claude.py's own _feld helper, kept local to avoid a second cross-import
    for one four-line function)."""
    if block is None:
        return default
    if isinstance(block, dict):
        return block.get(name, default)
    return getattr(block, name, default)


def _webantwort_auswerten(
    antwort: Any, suchauftrag_id: str
) -> tuple[list[RohFund], set[str], set[str]]:
    """Pull full article text out of web_fetch_tool_result blocks.

    UNTESTED (no API key at build time). Block layout follows Anthropic's
    documented shape for the web_fetch_20260318 tool pinned in
    config/modelle.yaml: a `web_fetch_tool_result` block whose `content` is a
    result object carrying a `content` document with `source.data` as the
    full text. If the live shape differs, this function returns an empty
    list rather than raising -- check here first if a real run comes back
    with zero web-search findings.
    """
    funde: list[RohFund] = []
    fetch_fehler_domains: set[str] = set()
    beobachtete_domains: set[str] = set()
    jetzt = _jetzt_iso()
    bloecke = _block_feld(antwort, "content", []) or []
    alter_je_url: dict[str, str] = {}
    fetch_url_je_id: dict[str, str] = {}
    for block in bloecke:
        if (
            _block_feld(block, "type") == "server_tool_use"
            and _block_feld(block, "name") == "web_fetch"
        ):
            tool_id = _block_feld(block, "id")
            url = _block_feld(_block_feld(block, "input", {}), "url")
            if tool_id and url:
                fetch_url_je_id[str(tool_id)] = str(url)
        if _block_feld(block, "type") != "web_search_tool_result":
            continue
        for ergebnis in _block_feld(block, "content", []) or []:
            if _block_feld(ergebnis, "type") != "web_search_result":
                continue
            url = _block_feld(ergebnis, "url")
            page_age = _block_feld(ergebnis, "page_age")
            if url:
                domain = urlsplit(str(url)).netloc.removeprefix("www.")
                if domain:
                    beobachtete_domains.add(domain)
                if page_age:
                    alter_je_url[str(url)] = str(page_age)

    for block in bloecke:
        if _block_feld(block, "type") != "web_fetch_tool_result":
            continue
        ergebnis = _block_feld(block, "content")
        dokument = _block_feld(ergebnis, "content")
        quelle = _block_feld(dokument, "source")
        text = _block_feld(quelle, "data")
        url = (
            _block_feld(ergebnis, "url")
            or _block_feld(dokument, "url")
            or fetch_url_je_id.get(str(_block_feld(block, "tool_use_id", "")))
        )
        if not text:
            if url:
                domain = urlsplit(str(url)).netloc.removeprefix("www.")
                if domain:
                    fetch_fehler_domains.add(domain)
                    beobachtete_domains.add(domain)
            continue
        if not url:
            continue
        domain = urlsplit(str(url)).netloc.removeprefix("www.")
        if domain:
            beobachtete_domains.add(domain)
        titel = _block_feld(dokument, "title") or url
        # ``retrieved_at`` is the fetch time, not the publication date. Using
        # it would make an old article look new on every weekly run.
        alter = alter_je_url.get(str(url)) or _block_feld(dokument, "page_age")
        funde.append(
            RohFund(
                titel=_html_bereinigen(str(titel)),
                quelle_url=str(url),
                quelle_domain=urlsplit(str(url)).netloc.removeprefix("www."),
                roh_text=_html_bereinigen(str(text)),
                seite_alter=str(alter) if alter else None,
                gefunden_am=jetzt,
                suchauftrag_id=suchauftrag_id,
                anlassart=None,
            )
        )
    return funde, fetch_fehler_domains, beobachtete_domains


def _extrahiere_websuche_funde(antwort: Any, suchauftrag_id: str) -> list[RohFund]:
    """Compatibility wrapper for callers interested only in stored findings."""
    return _webantwort_auswerten(antwort, suchauftrag_id)[0]


def _quarantaene_aktiv(
    conn: sqlite3.Connection, source_id: str, quarantaene_stunden: int, jetzt: datetime
) -> bool:
    """Only a decisive outcome controls health; observation rows do not extend cooldown."""
    row = conn.execute(
        """SELECT status, beendet_am
           FROM source_attempts
           WHERE source_id = ? AND beendet_am IS NOT NULL
             AND COALESCE(fehlerklasse, '') <> 'source_quarantine_active'
           ORDER BY id DESC LIMIT 1""",
        (source_id,),
    ).fetchone()
    if row is None or row["status"] != "quarantined":
        return False
    try:
        beendet = datetime.fromisoformat(str(row["beendet_am"]))
    except ValueError:
        return False
    if beendet.tzinfo is None:
        beendet = beendet.replace(tzinfo=UTC)
    return jetzt - beendet < timedelta(hours=quarantaene_stunden)


def _webversuche_fuer_antwort_schreiben(
    conn: sqlite3.Connection,
    run_id: int,
    eintraege: list[_QuellenEintrag],
    task_id: str,
    gestartet_am: str,
    funde: list[RohFund],
    fetch_fehler_domains: set[str],
    beobachtete_domains: set[str],
) -> tuple[list[str], list[str], list[str]]:
    funde_je_domain = Counter(fund.quelle_domain for fund in funde)
    erfolgreich: list[str] = []
    leer: list[str] = []
    fehlerhaft: list[str] = []
    for eintrag in eintraege:
        anzahl = int(funde_je_domain[eintrag.domain])
        if eintrag.domain in fetch_fehler_domains:
            status = "retryable_error"
            fehlerhaft.append(eintrag.source_id)
        elif eintrag.domain not in beobachtete_domains:
            status = "skipped"
        else:
            status = "success" if anzahl else "empty"
            (erfolgreich if anzahl else leer).append(eintrag.source_id)
        _quellenversuch_schreiben(
            conn,
            run_id,
            eintrag.source_id,
            task_id=task_id,
            connector="web_search",
            status=status,
            gestartet_am=gestartet_am,
            datensaetze=anzahl,
            fehlerklasse=(
                "web_fetch_failed"
                if status == "retryable_error"
                else "batch_not_observed"
                if status == "skipped"
                else None
            ),
            fehlermeldung=(
                "Mindestens ein Web-Fetch dieser Quelle lieferte kein Dokument."
                if status == "retryable_error"
                else "Domain war erlaubt, ist aber in der Batch-Antwort nicht einzeln belegt."
                if status == "skipped"
                else None
            ),
        )
    return erfolgreich, leer, fehlerhaft


def sammle_websuche(
    conn: sqlite3.Connection,
    run_id: int,
    adapter: ClaudeAdapter,
    suchauftraege_cfg: dict[str, Any],
    domains_cfg: dict[str, Any],
    max_alter_tage: int,
    *,
    trockenlauf: bool = False,
    aktiv: bool = True,
) -> CollectResult:
    """Web search + fetch for every active auftrag, on the non-direct domains.

    trockenlauf=True assembles and prints the request without sending it --
    the only way to check this path before an API key exists.

    `aktiv=False` returns immediately without a single call. The switch lives
    in config/lauf.yaml and is read by run() rather than here, so this
    function keeps no hidden dependency on configuration -- a caller that
    wants the search gets it.

    Off by default since 09.08.2026. The whole project history, measured: the
    free direct fetch produced 33 findings and both target signals, the web
    search produced 3 findings and none, at 3.90 USD per run. Unlike every
    other stage it is not idempotent, so it charges that in full on every
    single start, including one that finds nothing new.
    """
    if not aktiv:
        print(
            "[collect] Websuche ist in config/lauf.yaml abgeschaltet -- "
            "es wird nur der kostenlose Direktabruf genutzt."
        )
        return CollectResult()

    jetzt = datetime.now(UTC)
    alle_eintraege = _quellen_eintraege(domains_cfg, "web_search")
    ids_nach_domain: dict[str, _QuellenEintrag] = {}
    fehlerhaft: list[str] = []
    for eintrag in alle_eintraege:
        if not _domain_ist_gueltig(eintrag.domain) or eintrag.domain in ids_nach_domain:
            fehlerhaft.append(eintrag.source_id)
            _quellenversuch_schreiben(
                conn,
                run_id,
                eintrag.source_id,
                task_id=None,
                connector="web_search",
                status="permanent_error",
                gestartet_am=_jetzt_iso(),
                fehlerklasse="source_config_invalid",
                fehlermeldung="Domain muss ein eindeutiger kleingeschriebener ASCII-Hostname sein.",
            )
            continue
        ids_nach_domain[eintrag.domain] = eintrag

    quarantaene_stunden = int(adapter.lauf.get("quarantaene_stunden", 168))
    aktive_eintraege: list[_QuellenEintrag] = []
    quarantined_eintraege: list[_QuellenEintrag] = []
    for eintrag in ids_nach_domain.values():
        if _quarantaene_aktiv(conn, eintrag.source_id, quarantaene_stunden, jetzt):
            fehlerhaft.append(eintrag.source_id)
            quarantined_eintraege.append(eintrag)
            continue
        aktive_eintraege.append(eintrag)

    erlaubte_domains = sorted(eintrag.domain for eintrag in aktive_eintraege)
    neu = 0
    erfolgreich: list[str] = []
    leer: list[str] = []
    globaler_fehler: ClaudeAufrufFehler | None = None
    websuche_abgebrochen = False
    max_korrigierte_retries = min(
        1, max(0, int(adapter.lauf.get("max_korrigierte_domain_retries", 1)))
    )
    for auftrag in suchauftraege_cfg.get("auftraege", []):
        if not auftrag.get("aktiv", False):
            continue
        task_id = str(auftrag["id"])
        prompt = _websuche_prompt(auftrag["beschreibung"])

        for eintrag in quarantined_eintraege:
            if _quelleneinheit_abgeschlossen(
                conn, run_id, eintrag.source_id, task_id, "web_search"
            ):
                continue
            _quellenversuch_schreiben(
                conn,
                run_id,
                eintrag.source_id,
                task_id=task_id,
                connector="web_search",
                status="quarantined",
                gestartet_am=_jetzt_iso(),
                fehlerklasse="source_quarantine_active",
                fehlermeldung="Quelle bleibt bis zum Ende der Abkühlzeit ausgesetzt.",
            )

        task_domains = [
            domain
            for domain in erlaubte_domains
            if not _quelleneinheit_abgeschlossen(
                conn, run_id, ids_nach_domain[domain].source_id, task_id, "web_search"
            )
        ]

        if websuche_abgebrochen or not task_domains:
            for domain in task_domains:
                eintrag = ids_nach_domain[domain]
                _quellenversuch_schreiben(
                    conn,
                    run_id,
                    eintrag.source_id,
                    task_id=task_id,
                    connector="web_search",
                    status="skipped",
                    gestartet_am=_jetzt_iso(),
                    fehlerklasse=(
                        "request_permanent" if websuche_abgebrochen else "no_active_source"
                    ),
                    fehlermeldung="Suchauftrag nach dauerhaftem Websuchfehler übersprungen.",
                )
            continue

        if trockenlauf:
            werkzeuge = adapter._werkzeuge(  # noqa: SLF001
                erlaubte_domains, max_suchen=int(auftrag["max_uses"])
            )
            print(f"[collect] Trockenlauf Suchauftrag '{auftrag['id']}':")
            print(f"  Prompt: {prompt}")
            print(f"  Domains ({len(erlaubte_domains)}): {erlaubte_domains}")
            print(f"  Werkzeuge: {werkzeuge}")
            continue

        antwort: Any | None = None
        request_domains = list(task_domains)
        gestartet_am = _jetzt_iso()
        for korrektur in range(max_korrigierte_retries + 1):
            try:
                antwort = adapter.call(
                    "collect",
                    prompt,
                    domains=request_domains,
                    mit_websuche=True,
                    max_suchen=int(auftrag["max_uses"]),
                )
                break
            except ClaudeAufrufFehler as fehler:
                if fehler.unzugaengliche_domains:
                    blockiert = [
                        domain
                        for domain in fehler.unzugaengliche_domains
                        if domain in request_domains and domain in ids_nach_domain
                    ]
                    if not blockiert:
                        websuche_abgebrochen = True
                        globaler_fehler = fehler
                        break
                    for domain in blockiert:
                        eintrag = ids_nach_domain[domain]
                        fehlerhaft.append(eintrag.source_id)
                        _quellenversuch_schreiben(
                            conn,
                            run_id,
                            eintrag.source_id,
                            task_id=task_id,
                            connector="web_search",
                            status="quarantined",
                            gestartet_am=gestartet_am,
                            http_status=fehler.status_code,
                            fehlerklasse=fehler.fehlerklasse,
                            request_id=fehler.request_id,
                            fehlermeldung=str(fehler),
                        )
                    request_domains = [d for d in request_domains if d not in blockiert]
                    erlaubte_domains = [d for d in erlaubte_domains if d not in blockiert]
                    if korrektur < max_korrigierte_retries and request_domains:
                        gestartet_am = _jetzt_iso()
                        continue
                    break

                for domain in request_domains:
                    eintrag = ids_nach_domain[domain]
                    fehlerhaft.append(eintrag.source_id)
                    _quellenversuch_schreiben(
                        conn,
                        run_id,
                        eintrag.source_id,
                        task_id=task_id,
                        connector="web_search",
                        status=("retryable_error" if fehler.retryable else "permanent_error"),
                        gestartet_am=gestartet_am,
                        http_status=fehler.status_code,
                        fehlerklasse=fehler.fehlerklasse,
                        request_id=fehler.request_id,
                        fehlermeldung=str(fehler),
                    )
                if fehler.fehlerklasse in {"auth_fatal", "billing_fatal"}:
                    globaler_fehler = fehler
                    websuche_abgebrochen = True
                elif fehler.fehlerklasse == "request_permanent":
                    globaler_fehler = fehler
                    websuche_abgebrochen = True
                break

        if antwort is None:
            continue

        funde, fetch_fehler_domains, beobachtete_domains = _webantwort_auswerten(antwort, task_id)
        verwertbare_funde: list[RohFund] = []
        for fund in funde:
            if _zu_alt(fund.seite_alter, max_alter_tage, jetzt):
                continue
            verwertbare_funde.append(fund)
            if _fund_einfuegen(conn, run_id, fund):
                neu += 1
        versuchs_eintraege = [ids_nach_domain[d] for d in request_domains]
        ok_ids, empty_ids, fetch_error_ids = _webversuche_fuer_antwort_schreiben(
            conn,
            run_id,
            versuchs_eintraege,
            task_id,
            gestartet_am,
            verwertbare_funde,
            fetch_fehler_domains,
            beobachtete_domains,
        )
        erfolgreich.extend(ok_ids)
        leer.extend(empty_ids)
        fehlerhaft.extend(fetch_error_ids)
    return CollectResult(
        neu,
        tuple(dict.fromkeys(erfolgreich)),
        tuple(dict.fromkeys(leer)),
        tuple(dict.fromkeys(fehlerhaft)),
        globaler_fehler,
    )


# ----------------------------------------------------------------------- run


def run(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    trockenlauf_websuche: bool = False,
    lauf_abschliessen: bool = True,
) -> int:
    """Collect raw findings for one run. Returns the number of NEW findings rows.

    Ends a stand-alone run row in an orderly way even on BudgetUeberschritten -- the
    adapter has already written abbruchgrund by the time that exception
    reaches here (claude.py pruefe_budget()). The shared pipeline passes
    ``lauf_abschliessen=False`` so observers do not see a half-finished run
    as complete while rules, classify and report are still working.
    """
    domains_cfg = lade_yaml("domains.yaml")
    suchauftraege_cfg = lade_yaml("suchauftraege.yaml")
    lauf_cfg = lade_yaml("lauf.yaml")
    max_alter_tage = int(lauf_cfg["max_alter_tage"])

    ergebnis = CollectResult()
    try:
        ergebnis = ergebnis.kombiniert_mit(
            sammle_direktabruf(conn, run_id, domains_cfg, max_alter_tage)
        )

        adapter = ClaudeAdapter(conn, run_id)
        ergebnis = ergebnis.kombiniert_mit(
            sammle_websuche(
                conn,
                run_id,
                adapter,
                suchauftraege_cfg,
                domains_cfg,
                max_alter_tage,
                trockenlauf=trockenlauf_websuche,
                aktiv=bool(lauf_cfg.get("websuche", {}).get("aktiv", True)),
            )
        )
        if ergebnis.globaler_fehler is not None:
            print(f"[collect] Websuche beendet: {ergebnis.globaler_fehler}")
            # Auth and billing make every following Claude stage impossible.
            # An unknown web-search request contract, however, is local to
            # this connector: direct findings can still pass rules/classify
            # and must produce a visibly partial report (ADR-0018).
            if ergebnis.globaler_fehler.fehlerklasse in {"auth_fatal", "billing_fatal"}:
                conn.execute(
                    "UPDATE runs SET abbruchgrund = ? WHERE id = ?",
                    (_kurzmeldung(str(ergebnis.globaler_fehler)), run_id),
                )
    except BudgetUeberschritten as fehler:
        print(f"[collect] Abbruch: {fehler}")
    finally:
        gesamt_funde = int(
            conn.execute("SELECT COUNT(*) FROM findings WHERE run_id = ?", (run_id,)).fetchone()[0]
        )
        if lauf_abschliessen:
            conn.execute(
                "UPDATE runs SET beendet_am = ?, gefunden = ? WHERE id = ?",
                (_jetzt_iso(), gesamt_funde, run_id),
            )
        else:
            conn.execute("UPDATE runs SET gefunden = ? WHERE id = ?", (gesamt_funde, run_id))
        conn.commit()
    return gesamt_funde


def _neuen_lauf_anlegen(conn: sqlite3.Connection) -> int:
    cursor = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe) VALUES (?, 'collect')",
        (_jetzt_iso(),),
    )
    conn.commit()
    neue_id = cursor.lastrowid
    assert neue_id is not None, "SQLite garantiert lastrowid nach einem INSERT"
    return neue_id


if __name__ == "__main__":
    import sys

    db_pfad = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else None
    trockenlauf_flag = "--trockenlauf-websuche" in sys.argv

    verbindung = connect(db_pfad)
    init_schema(verbindung)
    lauf_id = _neuen_lauf_anlegen(verbindung)
    print(f"[collect] Lauf {lauf_id} gestartet (Datenbank: {db_pfad or DB_PATH}).")
    anzahl_neu = run(verbindung, lauf_id, trockenlauf_websuche=trockenlauf_flag)
    print(f"[collect] Fertig. {anzahl_neu} neue Funde in findings.")
    verbindung.close()
