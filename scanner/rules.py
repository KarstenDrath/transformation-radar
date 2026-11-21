"""Rule-based screening stage (ADR-0016, amended by ADR-0020) — no model call.

Runs AFTER `identify` and `anhaeufung` and before `classify`: the customer's
Muss-Anforderung 9-1 asks for "Zusammenführung aller Signale auf eine
Unternehmens-ID, gefolgt von der Anwendung der Ausschlusskriterien", and until
ADR-0020 this pipeline did precisely the reverse. The stage ledger proves the
order per run: `SELECT stufe, gestartet_am FROM stage_attempts WHERE run_id = ?
ORDER BY id`.

The exclusion checks judge the COMPANY, not the article, and each company is
judged once per run and that verdict applied to all of its findings — two
articles about the same company can no longer land on opposite sides.

Everything here is a list lookup or a string/date comparison; nothing here
needs judgement, so nothing here is guessed. Five checks, each writing its
own name into `assessments.begruendung` so a rejection is checkable with
`grep`, not with an API key:

1. boersennotiert    — stock listing, config/boersennotiert.yaml
2. branche           — financial-services word list, config/branchen_ausschluss.yaml
3. private_equity    — known PE firms and their known German portfolio
                        companies, config/pe_gesellschaften.yaml
                        (deliberately incomplete — see that file's header)
4. rechtsform_hinweis — SE/AG/KGaA in the name; NOT an exclusion on its own,
                        written to company_facts for `classify` to weigh
5. alter             — finding age against config/lauf.yaml: max_alter_tage

Checks 1-3 and 5 run in that order; the first one that fires wins and the
loop stops (one row per finding, one reason). Check 4 always runs and never
excludes anything by itself (ADR-0016, decision 1).

`conn` must come from `scanner.db.connect()` — this module reads columns by
name (`row["..."]`), which needs `sqlite3.Row` as the row factory.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path

from scanner.claude import lade_yaml

# ----------------------------------------------------------------- rule names
#
# These strings are the contract: they land verbatim in assessments.begründung
# so a rejection can be traced without a model call, per the acceptance test
# in the plan file (Schritt 7).

REGEL_BOERSE = "regel_boersennotiert"
REGEL_BRANCHE = "regel_branchenausschluss"
REGEL_PE = "regel_private_equity"
REGEL_ALTER = "regel_alter_ueberschritten"
REGEL_BESTANDEN = "regel_keine_ausschlussregel"
# ADR-0020: a finding whose company is unknown was never CHECKED against the
# exclusion lists -- it only looks clean. Writing REGEL_BESTANDEN there was a
# false all-clear on 23 of 35 findings in the live database, which is worse
# than an admitted gap because it is indistinguishable from a real pass.
REGEL_OHNE_FIRMA = "regel_nicht_pruefbar_ohne_firma"

MERKMAL_RECHTSFORM_HINWEIS = "rechtsform_kapitalmarkt_hinweis"

# ------------------------------------------------------------ name matching

# Legal-form suffixes stripped before comparison, longest first so "gmbh & co.
# kg" is removed as one phrase rather than leaving a stray "kg" for the
# shorter "gmbh" pattern to miss. Matching is exact equality on the result,
# never substring — "Siemens" must not accidentally catch "Siemens Energy".
_LEGAL_FORM_PHRASES = [
    "gmbh & co. kgaa",
    "gmbh & co. kg",
    "ag & co. kgaa",
    "ag & co. kg",
    "kommanditgesellschaft auf aktien",
    "aktiengesellschaft",
    "gmbh",
    "mbh",
    "kgaa",
    "kg",
    "ug",
    "ag",
    "se",
    "e.v.",
    "ev",
]


def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    """Build a whole-word pattern tolerant of extra whitespace around '&'/'.'."""
    teile = [re.escape(stueck) for stueck in phrase.split(" ")]
    return re.compile(rf"\b{r'\s+'.join(teile)}\b")


_LEGAL_FORM_PATTERNS = [_phrase_pattern(p) for p in _LEGAL_FORM_PHRASES]
_PUNKT_RE = re.compile(r"[^\w\s]", re.UNICODE)
_LEER_RE = re.compile(r"\s+")

# SE/AG/KGaA are capitalised exactly this way by convention when used as a
# legal-form suffix; matching case-sensitively avoids false positives on
# lowercase text that happens to contain "ag" or "se" as ordinary syllables.
_RECHTSFORM_HINWEIS_RE = re.compile(r"\b(KGaA|SE|AG)\b")


def normalisiere_firmenname(name: str) -> str:
    """Fold a company name to a comparable key: lowercase, legal form stripped.

    Used to match `companies.name` against the entries in
    config/boersennotiert.yaml and config/pe_gesellschaften.yaml. Comparison
    after this function is exact equality, not substring.
    """
    text = name.lower()
    for pattern in _LEGAL_FORM_PATTERNS:
        text = pattern.sub(" ", text)
    text = _PUNKT_RE.sub(" ", text)
    return _LEER_RE.sub(" ", text).strip()


def _rechtsform_hinweis(firma_name: str) -> str | None:
    treffer = _RECHTSFORM_HINWEIS_RE.search(firma_name)
    return treffer.group(1) if treffer else None


def _branche_treffer(firma_name: str, woerter: list[str]) -> str | None:
    for wort in woerter:
        if re.search(rf"\b{re.escape(wort)}\b", firma_name, re.IGNORECASE):
            return wort
    return None


# ---------------------------------------------------------------- age check


def _alter_in_tagen(seite_alter: str | None, heute: date) -> int | None:
    """How many days old the finding's page is, or None if unknown/unparsed.

    Accepts an ISO date (direct sources), an English ``page_age`` date from
    Anthropic web search, or a plain day count. Unknown formats remain None
    and are reviewed rather than silently rejected.
    """
    if not seite_alter:
        return None
    text = seite_alter.strip()
    if text.isdigit():
        return int(text)
    try:
        gefunden = date.fromisoformat(text[:10])
    except ValueError:
        gefunden = None
        for format_string in ("%B %d, %Y", "%b %d, %Y"):
            try:
                gefunden = datetime.strptime(text, format_string).date()
                break
            except ValueError:
                continue
        if gefunden is None:
            return None
    return (heute - gefunden).days


# ------------------------------------------------------------- config loading


def regelversion(config_dir: Path | None) -> str:
    """Checksum over the three exclusion configs, stored per verdict.

    Added 11.08.2026 after a silent failure: Telefónica was added to
    config/boersennotiert.yaml, and O2 Telefónica stayed a candidate through the
    next full run because its rules verdict already existed and nothing asked
    whether it was still current. The entry looked applied; the ranking ignored
    it. Any future curation of these lists would have failed identically.

    Hashing the parsed content rather than the file bytes on purpose: a comment
    or a reordering must not force a re-check, a changed value must.
    """
    teile: list[str] = []
    for name in ("boersennotiert.yaml", "branchen_ausschluss.yaml", "pe_gesellschaften.yaml"):
        daten = lade_yaml(name, config_dir)
        teile.append(json.dumps(daten, sort_keys=True, ensure_ascii=False, default=str))
    return hashlib.sha256("\n".join(teile).encode("utf-8")).hexdigest()[:12]


def _lade_boersennotiert(config_dir: Path | None) -> dict[str, str]:
    """Normalised name -> original list entry, for the rejection message.

    Returns an empty mapping when the list carries `aktiv: false`. Since
    12.08.2026 it does: the customer decided that a stock listing no longer
    excludes anyone (his own reference list is full of listed companies). The
    list itself stays curated, because ownership structure is one of the six
    fit criteria in section 8.2 -- being listed may still push a candidate
    down the ranking, it just no longer removes them.

    The switch lives in the list file rather than in lauf.yaml on purpose:
    `regelversion` hashes exactly these three configs, so a change here forces
    a re-check of every existing verdict. In lauf.yaml it would have been
    silently ineffective -- the same failure mode as the O2 Telefónica entry
    on 11.08.
    """
    daten = lade_yaml("boersennotiert.yaml", config_dir)
    if daten.get("aktiv", True) is False:
        return {}
    ergebnis: dict[str, str] = {}
    for eintrag in daten.get("unternehmen", []):
        ergebnis[normalisiere_firmenname(eintrag["name"])] = eintrag["name"]
    return ergebnis


def _lade_branchenwoerter(config_dir: Path | None) -> list[str]:
    daten = lade_yaml("branchen_ausschluss.yaml", config_dir)
    return [str(wort) for wort in daten.get("ausschlusswoerter", [])]


def _lade_pe_portfolio(config_dir: Path | None) -> dict[str, tuple[str, str]]:
    """Normalised portfolio-company name -> (Gesellschaft, Original-Name)."""
    daten = lade_yaml("pe_gesellschaften.yaml", config_dir)
    ergebnis: dict[str, tuple[str, str]] = {}
    for gesellschaft in daten.get("gesellschaften", []):
        for firma in gesellschaft.get("bekannte_portfoliofirmen", []):
            name = firma["name"] if isinstance(firma, dict) else str(firma)
            ergebnis[normalisiere_firmenname(name)] = (gesellschaft["name"], name)
    return ergebnis


# --------------------------------------------------------------------- run

# A finding is open when it was never ruled on, OR when the company it was
# ruled on is no longer the company it belongs to.
#
# The second half is what makes ADR-0020 actually take effect: finding 28 was
# excluded as "BMW AG entspricht Listeneintrag 'BMW'". Once `identify` moves it
# to Crespel & Deiters, that verdict is about a company the article never
# discussed. Without this re-check the correction would sit in the database and
# change nothing -- the stale exclusion would still be the finding's verdict.
#
# The comparison is on the judged company NAME, stored in assessments.firma_name
# (a column classify already fills for its own rows). Names, not ids, because
# the name is what every rule here actually matches against.
#
# The second condition below repairs the false all-clear itself. Rows written
# before ADR-0020 carry no firma_name at all, so for a finding that had no
# company then and has none now, the name comparison alone reports "still
# current" and the wrong verdict survives untouched -- measured: 14 of 35
# findings kept their false all-clear after the first re-check was built with
# only the name comparison. A row claiming REGEL_BESTANDEN for a finding with
# no company is therefore always stale. It self-heals in one pass: the rewrite
# carries REGEL_OHNE_FIRMA, which no longer matches this condition.
#
# THIRD condition, added 11.08.2026: the verdict must have been taken with the
# CURRENT exclusion lists. Until then a list change had no effect on anything
# already judged, and that failure was silent. Measured case: Telefónica was
# added to config/boersennotiert.yaml after O2 Telefónica had already passed;
# the company stayed a candidate through the next full run, listed seventh,
# although stock listing is a hard exclusion under section 8.1. Every future
# curation of these lists would have failed the same way -- the entry looks
# applied, the ranking ignores it.
#
# `prompt_version` carries a checksum over the three exclusion configs, reusing
# the column ADR-0004 introduced for prompt checksums. Same idea, same column,
# no schema change: a verdict is only current if it was taken under the same
# rules. Re-judging costs nothing here (this stage never calls a model), so the
# safe direction is to re-check everything whenever the lists move.
_OFFENE_FUNDE_SQL = """
SELECT f.id AS finding_id, f.company_id, f.seite_alter, f.quelle_url,
       c.name AS firma_name
FROM findings f
LEFT JOIN companies c ON c.id = f.company_id
WHERE NOT EXISTS (
    SELECT 1 FROM assessments a
    WHERE a.finding_id = f.id AND a.stufe = 'rules'
      AND a.id = (SELECT MAX(neu.id) FROM assessments neu
                  WHERE neu.finding_id = f.id AND neu.stufe = 'rules')
      AND COALESCE(a.firma_name, '') = COALESCE(c.name, '')
      AND NOT (c.name IS NULL AND a.begruendung LIKE 'regel_keine_ausschlussregel%')
      AND COALESCE(a.prompt_version, '') = ? || '@' || SUBSTR(
            LOWER(REPLACE(COALESCE(c.name, '-'), '.', ' ')), 1, 24)
)
ORDER BY f.id
"""

# Every table whose rows point at an assessment. A superseded rules verdict is
# replaced, and whatever pointed at it must move to its replacement first --
# tests/test_rules_verweise.py checks this list against the schema, so a new table with
# such a reference cannot be forgotten here.
_VERWEISE_AUF_URTEILE = ("review_decisions", "sales_outcomes", "generated_texts")

# The newest existing rules verdict, used to suppress a duplicate row when the
# re-check produces exactly the same outcome. assessments stays append-only;
# this only avoids appending noise that says nothing new.
_LETZTES_REGELURTEIL_SQL = """
SELECT ergebnis, begruendung, firma_name FROM assessments
WHERE finding_id = ? AND stufe = 'rules'
ORDER BY id DESC LIMIT 1
"""


def run(conn: sqlite3.Connection, run_id: int, config_dir: Path | None = None) -> dict[str, int]:
    """Judge every finding whose company verdict is missing or out of date.

    No model call, ever. Returns counts per outcome; the four keys are disjoint
    and add up to the number of findings examined.

    Idempotent per finding AND per judged company: a finding keeps its verdict
    until `identify` moves it to a different company, at which point the old
    verdict is about a company the article never discussed and is re-taken. A
    re-check that confirms the previous verdict writes nothing.
    """
    lauf = lade_yaml("lauf.yaml", config_dir)
    max_alter_tage = int(lauf["max_alter_tage"])
    boersen = _lade_boersennotiert(config_dir)
    branchen_woerter = _lade_branchenwoerter(config_dir)
    pe_portfolio = _lade_pe_portfolio(config_dir)
    regel_version = regelversion(config_dir)
    heute = date.today()
    jetzt = datetime.now(UTC).isoformat(timespec="seconds")

    zaehler: dict[str, int] = {"weiter": 0, "ausgeschlossen": 0, "ohne_firma": 0, "unveraendert": 0}

    # The exclusion criteria are properties of a COMPANY, not of an article
    # (Muss-Anforderung 9-1). Judging each company once and applying that one
    # verdict to all of its findings is what makes the outcome consistent: two
    # articles about the same company can no longer end up on opposite sides.
    firmenurteile: dict[str, tuple[str, str] | None] = {}

    def firmenurteil(firma_name: str) -> tuple[str, str] | None:
        if firma_name in firmenurteile:
            return firmenurteile[firma_name]
        firma_normalisiert = normalisiere_firmenname(firma_name)
        urteil: tuple[str, str] | None = None

        treffer_boerse = boersen.get(firma_normalisiert)
        if treffer_boerse:
            urteil = (REGEL_BOERSE, f"'{firma_name}' entspricht Listeneintrag '{treffer_boerse}'")

        if urteil is None:
            wort = _branche_treffer(firma_name, branchen_woerter)
            if wort:
                urteil = (
                    REGEL_BRANCHE,
                    f"Firmenname '{firma_name}' enthaelt Ausschlusswort '{wort}'",
                )

        if urteil is None:
            pe_treffer = pe_portfolio.get(firma_normalisiert)
            if pe_treffer:
                gesellschaft, portfolio_name = pe_treffer
                urteil = (
                    REGEL_PE,
                    f"'{firma_name}' als Portfoliofirma von '{gesellschaft}' "
                    f"gelistet (Eintrag: '{portfolio_name}')",
                )

        firmenurteile[firma_name] = urteil
        return urteil

    for fund in conn.execute(_OFFENE_FUNDE_SQL, (regel_version,)).fetchall():
        firma_name: str | None = fund["firma_name"]
        regel: str | None = None
        detail: str | None = None

        if firma_name:
            urteil = firmenurteil(firma_name)
            if urteil is not None:
                regel, detail = urteil

        # The age of a page is a property of the finding, not of the company,
        # so it stays per-finding and applies with or without a company.
        if regel is None:
            alter_tage = _alter_in_tagen(fund["seite_alter"], heute)
            if alter_tage is not None and alter_tage > max_alter_tage:
                regel = REGEL_ALTER
                detail = f"Meldung ist {alter_tage} Tage alt, Grenze sind {max_alter_tage}"

        if regel is not None:
            ergebnis = "ausgeschlossen"
            begruendung = f"{regel}: {detail}"
            ausgang = "ausgeschlossen"
        elif not firma_name:
            # Passed on, but explicitly NOT cleared. The finding still reaches
            # `classify`, which derives the company from the article text and
            # applies the judgement-based exclusions itself (ADR-0011). Marking
            # it excluded here instead was measured as harmful: it removed 19
            # of 35 findings, most of them legitimate candidates.
            ergebnis = "weiter"
            begruendung = (
                f"{REGEL_OHNE_FIRMA}: Zu diesem Fund ist keine Firma bestimmt, "
                "die Ausschlusslisten konnten deshalb nicht angewendet werden. "
                "Das ist KEINE Entwarnung."
            )
            ausgang = "ohne_firma"
        else:
            ergebnis = "weiter"
            begruendung = (
                f"{REGEL_BESTANDEN}: keine der Ausschlussregeln hat bei '{firma_name}' gegriffen"
            )
            ausgang = "weiter"

        # Re-checks are frequent (every corrected company triggers one) and
        # usually confirm the previous verdict. Appending an identical row each
        # time would bury the real changes in noise -- and a fresh 'weiter' row
        # appearing after a classification would additionally make the finding
        # drop off every report sheet, because a 'weiter' outcome is reportable
        # on none of them.
        # firma_name is part of the comparison, not decoration: it is the key
        # the open-findings query above uses to decide whether a verdict is
        # current. A row written before ADR-0020 carries NULL there, so if its
        # text happens to be identical to the new verdict -- easy for
        # `regel_boersennotiert: 'BMW AG' entspricht Listeneintrag 'BMW'` --
        # comparing text alone would skip the write, leave firma_name NULL, and
        # the finding would be re-judged on every future run without ever
        # settling. Costs nothing (no model call) but never converges.
        vorher = conn.execute(_LETZTES_REGELURTEIL_SQL, (fund["finding_id"],)).fetchone()
        unveraendert = (
            vorher is not None
            and vorher["ergebnis"] == ergebnis
            and vorher["begruendung"] == begruendung
            and (vorher["firma_name"] or "") == (firma_name or "")
        )
        zaehler["unveraendert" if unveraendert else ausgang] += 1
        if unveraendert:
            continue

        # Der Schlüssel (Fund, Stufe, Fassung) darf genau einmal vorkommen — das
        # erzwingt idx_assessments_prompt_version. Der Fix vom 12.08.2026 nahm
        # die Firma in die Fassung auf und löste damit den Fall "Fund wechselt
        # die Firma". Der Fall "gleiche Firma, gleicher Regelstand, aber anderes
        # Urteil" blieb offen, und er tritt auf: Ändert sich nur die Begründung
        # — etwa weil ein Fund inzwischen eine Firma hat und deshalb nicht mehr
        # unter `regel_nicht_pruefbar_ohne_firma` fällt —, gilt die Zeile als
        # verändert, die Fassung bleibt aber dieselbe. Der INSERT kollidierte,
        # und weil das mitten in der Regelstufe passiert, starb der GANZE Lauf
        # mit IntegrityError. Beobachtet am 16.08.2026 in Lauf 100 und 101;
        # 1854 Funde tragen mehr als ein Regelurteil und kamen dafür in Frage.
        #
        # Erst löschen, dann schreiben — nicht ON CONFLICT DO UPDATE. Der
        # Unterschied ist nicht kosmetisch: Alle Abfragen bestimmen das gültige
        # Urteil über MAX(id). Ein UPDATE ließe die alte, niedrige id stehen,
        # sodass ein Urteil zu einer anderen Firma mit höherer id weiterhin als
        # das neuere gälte — die Korrektur wäre geschrieben und trotzdem
        # wirkungslos. Die Historie zu ANDEREN Firmen bleibt unberührt; ersetzt
        # wird ausschließlich die Zeile mit exakt derselben Fassung, und die ist
        # per Definition überholt.
        #
        # Ein überholtes Urteil kann noch Verweise tragen: Seit ADR-0028 hängt
        # eine aus der Excel übernommene Entscheidung („abgelehnt") an genau dem
        # Urteil, das in der Mappe stand — und ein ausgeschlossener Fund steht
        # dort mit seinem Regelurteil. Das Löschen scheiterte dann am
        # Fremdschlüssel, und mit ihm der ganze Lauf. Die Verweise wandern
        # deshalb auf das neue Urteil desselben Fundes, bevor das alte geht: Die
        # Entscheidung galt dem Fund, und sie bleibt ihm erhalten. Dafür wird
        # die neue Zeile zuerst unter einer Zwischenfassung geschrieben, weil
        # der eindeutige Index zwei Zeilen derselben Fassung nicht zulässt.
        fassung = f"{regel_version}@{normalisiere_firmenname(firma_name or '-')[:24]}"
        alte = conn.execute(
            "SELECT id FROM assessments WHERE finding_id = ? AND stufe = 'rules' "
            "AND prompt_version = ?",
            (fund["finding_id"], fassung),
        ).fetchone()
        neue_id = conn.execute(
            """
            INSERT INTO assessments
                (finding_id, stufe, ergebnis, konfidenz, begruendung, firma_name,
                 prompt_version, bewertet_am, run_id)
            VALUES (?, 'rules', ?, 1.0, ?, ?, ?, ?, ?)
            """,
            (
                fund["finding_id"],
                ergebnis,
                begruendung,
                firma_name,
                # Die Firma gehört in die Prüfsumme, nicht nur die Regellisten.
                # Gefunden am 12.08.2026 durch einen abgebrochenen Lauf: Ordnet
                # `identify` einen Fund einer ANDEREN Firma zu, verlangt die
                # Abfrage zu Recht eine neue Prüfung — der eindeutige Index über
                # (finding_id, stufe, prompt_version) verbietet die zweite Zeile
                # aber, weil die Regellisten unverändert sind. Betroffen waren 86
                # Funde, der Lauf starb mit IntegrityError in der Regelstufe.
                #
                # Mit der Firma im Schlüssel ist jede Kombination aus Fund, Firma
                # und Regelstand genau einmal vertreten. Die Historie bleibt
                # vollständig: Die alte Zeile mit der alten Firma bleibt stehen.
                fassung if alte is None else f"{fassung}~ersatz",
                jetzt,
                run_id,
            ),
        ).lastrowid
        if alte is not None:
            for tabelle in _VERWEISE_AUF_URTEILE:
                conn.execute(
                    f"UPDATE {tabelle} SET assessment_id = ? WHERE assessment_id = ?",
                    (neue_id, alte["id"]),
                )
            conn.execute("DELETE FROM assessments WHERE id = ?", (alte["id"],))
            conn.execute(
                "UPDATE assessments SET prompt_version = ? WHERE id = ?", (fassung, neue_id)
            )

        if firma_name and fund["company_id"] is not None:
            hinweis = _rechtsform_hinweis(firma_name)
            if hinweis:
                # Imported locally: anhäufung is the single writer for
                # company_facts and derives quelle_rang from quelle_typ. Writing
                # the row directly here broke with NOT NULL on quelle_rang once
                # the schema moved to version 2 — this module and the schema
                # change were built in parallel and missed each other.
                # quelle_typ is 'presse': the legal form is read off the company
                # name as it appears in a press item, not from a register.
                from scanner.anhaeufung import schreibe_merkmal

                schreibe_merkmal(
                    conn,
                    company_id=fund["company_id"],
                    merkmal=MERKMAL_RECHTSFORM_HINWEIS,
                    wert=hinweis,
                    quelle_url=fund["quelle_url"],
                    quelle_typ="presse",
                    festgestellt_am=jetzt,
                    run_id=run_id,
                    konfidenz=1.0,
                )

    conn.commit()
    return zaehler


__all__ = [
    "MERKMAL_RECHTSFORM_HINWEIS",
    "REGEL_ALTER",
    "REGEL_BESTANDEN",
    "REGEL_BOERSE",
    "REGEL_BRANCHE",
    "REGEL_OHNE_FIRMA",
    "REGEL_PE",
    "normalisiere_firmenname",
    "run",
]
