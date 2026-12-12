"""Write the weekly report as an Excel workbook (ADR-0014).

Four sheets, always all four, even empty ones — a missing sheet would be
indistinguishable from an empty one:

1. Kandidaten     — the ten highest-scoring findings whose latest judgement
                    is 'zielsignal'.
2. Ausgeschlossen — every finding whose latest judgement is 'ausgeschlossen'
                    (ADR-0013's ventil: nothing is deleted, a human can pull
                    a case back in with `scanner entscheiden ... ausnahme_freigegeben`).
3. Zurueckgestellt — every finding whose latest judgement is 'zurueckgestellt'
                    (the belegzitat did not check out, ADR-0004).
4. Messung        — prompt checksum, model, run date, cost, and the explicit
                    "not calibrated" flag for the score weights (ADR-0012).

The score is a fixed formula (config/scoring.yaml), NEVER a model call
(ADR-0012, project rule "kein Score von einem Modell"). The conversation
starter text IS a model call — the only Claude-facing code in this module —
and goes through the single door in scanner/claude.py (project rule 1 in
CLAUDE.md), never a second one.

No sending, no draft, no orchard integration, no PDF, no HTML (ADR-0008).

Design decision this file had to make on its own, not spelled out in any ADR
or the plan: which assessments row is "the" judgement for a finding when a
finding can accumulate several rows across stages (rules, classify, escalate,
the Gruppe-B insolvency check after classify — ADR-0011). Every stage only
ever appends (ADR-0003), so the highest `id` for a given `finding_id` is
always the most recent, authoritative judgement — the query below picks
exactly that row and nothing else. A finding whose latest row is still
'weiter' (rules passed, classify has not run yet) or 'kein_zielsignal'
(content judged, no signal) has no reportable outcome and appears on none of
the four sheets; that is intentional, not an omission.

"neu" (new vs already known) comes from the append-only ``company_status``
history. Creating a report transitions a previously unseen company to
``gemeldet`` exactly once, so rerunning a report never presents it as new.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol, cast

from jinja2 import Template
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties
from openpyxl.worksheet.worksheet import Worksheet

from scanner import beziehungen, classify, enrich, excel, groesse, gruende, kennzahlen, loeschen
from scanner.anhaeufung import STATUS_NEU, effektiver_zustand, firma_gemeldet
from scanner.claude import (
    BudgetUeberschritten,
    ClaudeAdapter,
    ClaudeAufrufFehler,
    KonfigurationsFehler,
    SchluesselFehlt,
    ServerToolFortsetzungUeberschritten,
    lade_yaml,
)
from scanner.rules import normalisiere_firmenname
from scanner.uebernahme import aus_vorherigem_bericht

BERICHTE_DIR = Path(__file__).resolve().parent.parent / "berichte"


class BerichtsordnerFehlt(KonfigurationsFehler):
    """The configured report folder does not exist on this machine."""


def berichte_ordner(config_dir: Path | None = None) -> Path:
    """Where the workbook goes and where the next run reads entries back from.

    `berichte_ordner` in lauf.yaml, typically a SharePoint library synced by
    OneDrive; empty means `berichte/` in the project. A configured folder that
    is missing is an error rather than a reason to fall back: a report written
    elsewhere is a report nobody finds, and the entries made in the real folder
    would silently stop being read.
    """
    wert = str(lade_yaml("lauf.yaml", config_dir).get("berichte_ordner") or "").strip()
    if not wert:
        return BERICHTE_DIR
    pfad = Path(wert).expanduser()
    if not pfad.is_absolute():
        pfad = BERICHTE_DIR.parent / pfad
    if not pfad.is_dir():
        raise BerichtsordnerFehlt(
            f"Der Berichtsordner aus config/lauf.yaml (berichte_ordner) fehlt: {pfad}. "
            "Ist der SharePoint-Ordner auf diesem Rechner mit OneDrive synchronisiert?"
        )
    return pfad


PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
AUFHAENGER_PROMPT_PATH = PROMPTS_DIR / "aufhaenger_v1.md"

# ADR-0012 point 6: score descending, ties broken by category, ANBAHNUNG
# first. The relative order of the other two categories is not specified by
# any ADR; KRISE before ERFOLG mirrors the urgency ranking already set in
# config/scoring.yaml (dringlichkeit.kategorie_grundwert).
# Sheet names in one place. They appear in the workbook, in the save-time
# validation and in aktualisiere_betriebsstatus(); the 09.08.2026 rename broke
# the last of those silently, because a literal "Messung" three files apart
# looks like a coincidence rather than a contract.
BLATT_UEBERSICHT = "Übersicht"
BLATT_KANDIDATEN = "Kandidaten"
BLATT_IN_ARBEIT = "In Arbeit"
BLATT_ARCHIV = "Archiv"
BLATT_AUSSORTIERT = "Aussortiert"
BLATT_UNKLAR = "Unklar"
BLATT_AENDERUNGEN = "Veränderungen"
BLATT_QUELLEN = "Quellen"
BLATT_LEGENDE = "Legende"
BLATT_TECHNIK = "Technik"
BLATTNAMEN = (
    BLATT_UEBERSICHT,
    BLATT_KANDIDATEN,
    BLATT_IN_ARBEIT,
    BLATT_AUSSORTIERT,
    BLATT_UNKLAR,
    BLATT_ARCHIV,
    BLATT_AENDERUNGEN,
    BLATT_QUELLEN,
    BLATT_LEGENDE,
    BLATT_TECHNIK,
)

# Columns of the Quellen sheet (11.08.2026). The customer asked to see where the
# scanner actually looks -- section 7 of his specification lists eight source
# categories, and this sheet is the honest answer to "which of them do you use".
QUELLEN_HEADER = [
    "Quelle",
    "Art",
    "Wie abgerufen",
    "Gelesen",
    "Kandidaten",
    "Warum diese Quelle",
]

# Field labels of the Technik sheet. They live here because TWO places must
# agree on them: the writer below and aktualisiere_betriebsstatus(), which
# reopens the saved file and refreshes these very cells by label. The
# 09.08.2026 rename broke that silently -- the update found no matching label
# and raised, after the workbook had already been written.
TECHNIK_ERGEBNIS = "Ergebnis des Laufs"
TECHNIK_WAS_TUN = "Was ist jetzt zu tun?"
TECHNIK_LAUFZEIT = "Gelaufen von / bis"
TECHNIK_STUFEN = "Die einzelnen Stufen"
TECHNIK_MELDUNGEN = "Meldungen in dieser Datei"
TECHNIK_ZEITRAUM = "Zeitraum der Meldungen"
TECHNIK_OHNE_FIRMA = "Ohne erkanntes Unternehmen"
TECHNIK_BELEGQUOTE = "Mit belegtem Zitat"
TECHNIK_QUELLEN_GESAMT = "Abgefragte Quellen"
TECHNIK_QUELLEN_TREFFER = "Davon mit Treffern"
TECHNIK_QUELLEN_LEER = "Davon ohne Treffer"
TECHNIK_QUELLEN_FEHLER = "Davon nicht erreichbar"
TECHNIK_QUELLEN_NAMEN = "Namentlich betroffen"
TECHNIK_KOSTEN = "Bisher insgesamt (USD)"
TECHNIK_LETZTER_LAUF = "Letzter vollständiger Lauf"

# `partial` and `failed` are states of our pipeline, not words a reader knows.
_LAUFSTATUS_KLARTEXT = {
    "completed": "Vollständig durchgelaufen",
    "partial": "Teilweise – mindestens eine Stufe war unvollständig",
    "failed": "Fehlgeschlagen",
    "running": "Läuft gerade noch",
}


def _datenschutz_zeilen(conn: sqlite3.Connection) -> list[tuple[str, Any, str]]:
    """The retention rules and the evidence that they ran — for the Technik sheet.

    Added 16.08.2026. A deletion rule nobody can see is one nobody notices
    failing, and Art. 5(2) GDPR requires the controller to be able to
    DEMONSTRATE compliance, not merely to comply. The workbook is what the
    controller actually looks at, so the proof belongs here rather than only in
    a database table.

    The oldest remaining record is shown next to the configured period on
    purpose: it is the counter-check. If that date is older than the period
    allows, the rule is not doing what the line above it claims, no matter how
    many rows the deletion log reports.
    """
    f = loeschen.fristen()
    letzter = loeschen.letzter_lauf(conn)
    aeltester = loeschen.aeltester_bestand(conn)

    if letzter["ausgefuehrt_am"]:
        summen = letzter["summen"]
        teile = [f"{anzahl} {art}" for art, anzahl in sorted(summen.items()) if anzahl]
        gelaufen = f"{letzter['ausgefuehrt_am'][:16].replace('T', ' ')} — " + (
            ", ".join(teile) if teile else "nichts war abgelaufen"
        )
    else:
        gelaufen = "noch nie gelaufen"

    artikelfrist = (
        f"{f['artikeltexte']} Tage ab Fund"
        if f["artikeltexte"] > 0
        else "ABGESCHALTET — Artikeltexte werden unbegrenzt gespeichert"
    )

    return [
        (
            "Artikeltexte werden gelöscht nach",
            artikelfrist,
            "Der gespeicherte Volltext jeder Meldung, dazu die wörtlichen Zitate in den "
            "Bewertungen und die Gesprächsaufhänger — sie stammen aus demselben Text und "
            "gehen zusammen. Die Zeile der Meldung bleibt: Ohne sie würde derselbe Artikel "
            "erneut eingesammelt und erneut bezahlt.",
        ),
        (
            "Ansprechpartner werden gelöscht nach",
            f"{f['ansprechpartner']} Tage ab Ermittlung",
            "Das Datum steht bei jedem Namen einzeln in der Datenbank. Wird die Zahl hier "
            "gesenkt, gilt sie für neue Namen — bereits gespeicherte behalten ihr Datum.",
        ),
        (
            "Niemals gelöscht",
            "Widerspruchs-Sperrliste",
            "Wer am Telefon widerspricht, wird als Prüfsumme gespeichert und nie wieder "
            "ermittelt. Diese Liste zu löschen würde jeden Widerspruch nach kurzer Zeit "
            "wirkungslos machen. Zulässig nach Art. 21 Abs. 3 in Verbindung mit "
            "Art. 17 Abs. 3 lit. b DSGVO.",
        ),
        (
            "Zuletzt gelöscht",
            gelaufen,
            "Der Nachweis nach Art. 5 Abs. 2 DSGVO. Auch ein Durchlauf ohne Fund wird "
            "festgehalten — er belegt, dass die Regel angewandt wurde.",
        ),
        (
            "Ältester noch lesbarer Artikeltext",
            aeltester or "keiner mehr vorhanden",
            "Die Gegenprobe: Liegt dieses Datum weiter zurück, als die Frist oben erlaubt, "
            "arbeitet die Löschung nicht wie behauptet.",
        ),
    ]


def _was_tun(run_status: str, run_id: int) -> str:
    """The next step in plain words, tailored to how the run ended.

    Added 16.08.2026. Until then the workbook announced "TEILERGEBNIS" in a red
    banner and left it there: the reader learned that something had gone wrong
    and had no way to find out what to do about it. A warning without a next
    step just makes people anxious.

    The wording deliberately says what is safe to ignore, not only what needs
    action -- most partial runs are a source that did not answer, which fixes
    itself by next week and needs nobody to do anything.
    """
    if run_status == "completed":
        return "Nichts. Der Lauf ist vollständig durchgelaufen."
    if run_status == "partial":
        return (
            "Die Liste ist benutzbar, kann aber Lücken haben. Sehen Sie in der Zeile "
            "„Die einzelnen Stufen“ weiter unten nach, was ausgefallen ist. "
            "Fiel nur eine Quelle aus (Zeile „Davon nicht erreichbar“), ist meist "
            "nichts zu tun — sie wird beim nächsten Lauf erneut versucht. "
            "Wollen Sie die fehlenden Teile sofort nachholen, ohne das bereits "
            "Bezahlte noch einmal zu bezahlen: "
            f"uv run scanner run --resume {run_id}"
        )
    if run_status == "failed":
        return (
            "Dieser Lauf hat kein verwertbares Ergebnis geliefert. Nehmen Sie die "
            "Datei des letzten vollständigen Laufs (Zeile „Letzter vollständiger "
            "Lauf“). Zum Wiederholen ohne doppelte Kosten: "
            f"uv run scanner run --resume {run_id}"
        )
    return "Der Lauf ist noch nicht beendet. Diese Datei ist ein Zwischenstand."


KATEGORIE_RANG = {"ANBAHNUNG": 0, "KRISE": 1, "ERFOLG": 2}

# Every verdict the classify stage can reach that means "a human judged this
# article's content". All of them are ranked (ADR-0023); only 'weiter' (rules
# passed, classify has not run yet), 'ausgeschlossen' and 'zurückgestellt'
# stay off the ranking, because for those there is nothing to rank yet.
_BEWERTETE_ERGEBNISSE = frozenset({"zielsignal", "unsicher", "kein_zielsignal"})

# The machine's verdict in the words a reader uses. The report must never show
# `kein_zielsignal` to a human -- it reads like a system error rather than a
# considered judgement, which is exactly the confusion ADR-0023 removes.
URTEIL_KLARTEXT = {
    "zielsignal": "Passt zum Kriterium",
    "unsicher": "Unklar - bitte selbst ansehen",
    "kein_zielsignal": "Ereignis ohne Menschen-Bezug",
    "ausnahme_freigegeben": "Von Hand freigegeben",
}

# ADR-0025. A `kein_zielsignal` carrying one of the occasions listed under
# `anlass_zaehlt_als_lead` in config/scoring.yaml gets its own label instead of
# the flat "ohne Menschen-Bezug". Both are the same machine verdict -- the
# customer's culture criterion is genuinely not evidenced in either -- but they
# are not the same lead. A leadership change reported without a culture angle is
# an occasion the sales team can act on; a trade-fair announcement is not.
# Collapsing both into one grey line was what made 78 of 82 candidates look
# uniformly worthless in the 10.08.2026 report.
URTEIL_ANLASS_OHNE_BELEG = "Anlass, Kulturbeleg fehlt"


def urteil_klartext(ergebnis: str, anlassart: str | None, scoring_cfg: dict[str, Any]) -> str:
    """The machine verdict in a reader's words, split by occasion type.

    Falls back to the raw verdict for anything the table does not know -- the
    same deliberate choice `berechne_score` makes for an unknown factor: an
    unmapped value must stay visible and odd-looking rather than silently
    borrow a neighbour's meaning.
    """
    if ergebnis == "kein_zielsignal" and anlassart:
        zaehlt = scoring_cfg.get("anlass_zaehlt_als_lead") or []
        if anlassart in zaehlt:
            return URTEIL_ANLASS_OHNE_BELEG
    return URTEIL_KLARTEXT.get(ergebnis, ergebnis)


# Restrained HDS-style report palette. These values affect presentation only;
# the workbook remains formula-free and the database remains authoritative.
FARBE_DUNKELBLAU = "17365D"
FARBE_MITTELBLAU = "4472C4"
FARBE_HELLBLAU = "D9EAF7"
FARBE_ZEBRA = "F3F6FA"
FARBE_NOTIZ = "FFF2CC"
FARBE_SENSIBEL = "FCE4D6"
FARBE_GRUEN = "E2F0D9"
FARBE_ROT = "C00000"
FARBE_WEISS = "FFFFFF"
FARBE_LINIE = "B4C6E7"

TEILERGEBNIS_AUFHAENGER = "Nicht erzeugt – Lauf teilweise"
VERSUCH_FEHLERSTATUS = {"retryable_error", "permanent_error", "quarantined"}

# One width per entry in KANDIDATEN_HEADER, same order. The assertion below
# is deliberate: a mismatch used to shift every column silently.
KANDIDATEN_BREITEN = [
    9,  # Nr.
    8,  # neu
    30,  # Firma
    15,  # Kategorie
    21,  # Anlass
    28,  # Urteil
    11,  # Score
    11,  # Passung
    14,  # Signalstärke
    14,  # Dringlichkeit
    15,  # Kernkriterium
    34,  # Erfüllte Merkmale
    48,  # Begründung
    45,  # Belegzitat
    42,  # Quell-Link
    55,  # Gesprächsaufhänger
    28,  # Ansprechpartner
    24,  # Rolle
    11,  # sensibel
    21,  # Reviewstatus
    21,  # Vertriebsstatus
    32,  # Notiz
]


class ClaudeCaller(Protocol):
    """Minimal boundary needed for cached wording generation and tests."""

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


# User-facing column headers (ADR-0014 point 3) — real umlauts, this is what
# the sales team reads directly in Excel.
KANDIDATEN_HEADER = [
    "Nr.",
    "neu",
    "Firma",
    "Kategorie",
    "Anlass",
    "Urteil",
    "Score",
    "Passung",
    "Signalstärke",
    "Dringlichkeit",
    "Kernkriterium",
    "Erfüllte Merkmale",
    "Begründung",
    "Belegzitat",
    "Quell-Link",
    "Gesprächsaufhänger",
    "Ansprechpartner",
    "Rolle",
    "sensibel",
    "Reviewstatus",
    "Vertriebsstatus",
    "Notiz",
]
assert len(KANDIDATEN_BREITEN) == len(KANDIDATEN_HEADER), (
    "KANDIDATEN_BREITEN und KANDIDATEN_HEADER muessen gleich lang sein"
)

AUSGESCHLOSSEN_HEADER = [
    "Nr.",
    "Firma",
    "Ausschlussgrund im Klartext",
    "Regel",
    "Quell-Link",
    # ADR-0039: "ja" here brings the case back; "Fund-Nr." is the key the
    # next run reads it by, as on the work sheets.
    "Zurückholen",
    "Fund-Nr.",
]
ZURUECKGESTELLT_HEADER = [
    "Nr.",
    "Firma",
    "Kategorie",
    "Warum zurückgestellt",
    "Begründung",
    "Belegzitat",
    "Quell-Link",
]

# The five Armenakis fields as the report shows them: plain German, only the
# ones that are actually present. Until 2026-08-09 the raw machine encoding
# ("[armenakis: diskrepanz=ja, angemessenheit=nein, ...]") was prefixed onto
# the Begründung column and shipped to the customer that way -- unreadable,
# and it buried the one sentence that explains the verdict.
ARMENAKIS_KLARTEXT = {
    "diskrepanz": "Diskrepanz",
    "angemessenheit": "Angemessenheit",
    "zutrauen": "Zutrauen",
    "rueckhalt_der_spitze": "Rückhalt der Spitze",
    "persoenlicher_nutzen": "Persönlicher Nutzen",
}

# Exclusion rule names as stored in assessments.begründung, translated into a
# sentence an operator can act on without reading the source.
AUSSCHLUSS_KLARTEXT = {
    "regel_hauptsitz_nicht_deutschland": "Hauptsitz liegt nicht in Deutschland",
    "regel_private_equity_modellhinweis": "Gehört einem Finanzinvestor (Private Equity)",
    "regel_boersennotiert": "Börsennotiert",
    "regel_boersennotiert_modellhinweis": "Börsennotiert",
    "regel_branche_finanzdienstleistung": "Finanzdienstleistungsbranche",
    "regel_branche_nicht_zielgruppe": "Branche steht auf der Ausschlussliste des Kunden "
    "(Spezifikation V0.2, Abschnitt 8.1)",
    "regel_insolvenz_ohne_sanierungsplan": "Insolvenzverfahren ohne Sanierungsplan",
    "regel_alter": "Meldung ist älter als die zulässige Frist",
    "regel_groessenklasse": "Mitarbeiterzahl ausserhalb der Zielspanne "
    "(historisch, gilt nicht mehr)",
}

_MERKMAL_BLOCK_RE = re.compile(r"\[(anlassart|armenakis|firma):[^\]]*\]\s*")
_ARMENAKIS_BLOCK_RE = re.compile(r"\[armenakis:\s*([^\]]*)\]")


def zerlege_begruendung(roh: str | None) -> tuple[str, str]:
    """Split the stored reason into (plain text, fulfilled criteria).

    The classify stage folds its structured findings into `begruendung` as a
    bracketed prefix, because `assessments` has no columns for them. That is a
    reasonable storage decision and a terrible presentation one: the customer
    sheet showed the encoding verbatim. Here it is split apart -- the criteria
    become their own readable column, the free text stays free text.

    Returns ("", "") for empty input; unrecognised text passes through
    untouched rather than being swallowed.
    """
    if not roh:
        return "", ""
    treffer = _ARMENAKIS_BLOCK_RE.search(roh)
    erfuellt: list[str] = []
    if treffer:
        for paar in treffer.group(1).split(","):
            name, _, wert = paar.partition("=")
            if wert.strip() == "ja":
                erfuellt.append(ARMENAKIS_KLARTEXT.get(name.strip(), name.strip()))
    klartext = _MERKMAL_BLOCK_RE.sub("", roh).strip()
    return klartext, ", ".join(erfuellt)


_BRANCHE_RE = re.compile(r"\[firma:[^\]]*?\bbranche=([a-z_]+)")


def branche_aus_begruendung(roh: str | None) -> str:
    """The industry the classify stage assigned, as the reader's word.

    The value travels in the `[firma: ...]` prefix of `begruendung`, like the
    other company fields. Rows judged before that prefix existed have none and
    get an empty cell: an empty cell is honest, a guessed industry is not.
    """
    treffer = _BRANCHE_RE.search(roh or "")
    if not treffer:
        return ""
    return excel.klartext(treffer.group(1), excel.BRANCHE_KLARTEXT)


def signalstaerke_aus_merkmalen(roh: str | None) -> float | None:
    """How much of the change message the article actually carries, 0 to 1.

    REPLACES the model's own confidence as the score's second component on
    11.08.2026. Two reasons, and the second is the one that matters:

    1. Confidence is a self-assessment. "I am 80 % sure" is not "I am right in
       80 % of cases", and nothing here ever measured the difference. Weighting
       it at 30 % of the ranking rewarded a model's assertiveness.
    2. The customer's section 3.1 asks for "Signalstärke" — how strong the
       signal is — not for how sure the reader felt. The Armenakis checklist
       already measures exactly that, on content: how many of the five parts of
       a change message the text carries. Distribution over the live data runs
       from 0 to 5 with every step occupied, so it separates candidates where
       confidence clustered.

    Returns None when the checklist is missing (rows judged before it existed),
    so the caller can fall back rather than silently score them at zero.
    """
    if not roh:
        return None
    treffer = _ARMENAKIS_BLOCK_RE.search(roh)
    if not treffer:
        return None
    paare = [p for p in treffer.group(1).split(",") if "=" in p]
    if not paare:
        return None
    erfuellt = sum(1 for paar in paare if paar.partition("=")[2].strip() == "ja")
    return erfuellt / len(paare)


def ausschlussgrund_klartext(roh: str | None) -> tuple[str, str]:
    """Return (plain sentence, raw rule name) for an exclusion reason.

    The raw name stays visible in its own column: it is what the operator
    quotes when asking why a specific company was dropped, and it is what the
    configuration files are keyed on.
    """
    if not roh:
        return "", ""
    regel = roh.split(":", 1)[0].strip()
    satz = AUSSCHLUSS_KLARTEXT.get(regel)
    if satz is None:
        # Unknown rule: show the raw text rather than an empty cell. A silent
        # blank would read as "no reason given", which is never true here.
        return roh, regel
    return satz, regel


# One row per finding: which of its append-only assessments is the verdict.
#
# "Highest id wins" was correct while `rules` judged each finding exactly once,
# and became wrong with ADR-0020, where a corrected company sends a finding
# back through the rules. Two cases show why:
#
#   * A finding classified last week, now excluded because `identify` moved it
#     to a listed company. The exclusion is newer AND must win.
#   * A finding classified last week, re-checked and passed again under its
#     corrected company. The 'weiter' row is newer and must NOT win -- 'weiter'
#     is reportable on none of the four sheets, so the finding would silently
#     disappear from the report it belongs in.
#
# The pipeline itself gives the rule: a hard exclusion is final; otherwise the
# content judgement decides; a finding not yet classified keeps its rules row.
_LETZTE_BEWERTUNG_SQL = """
SELECT a.id, a.finding_id, a.ergebnis, a.kategorie, a.konfidenz, a.begruendung,
       a.belegzitat, a.sensibel, a.modell, a.prompt_version, a.bewertet_am,
       a.anlassart, a.firma_name AS assessment_firma_name, a.firma_status,
       f.company_id, f.quelle_url, f.quelle_domain, f.gefunden_am, f.seite_alter,
       COALESCE(ef.event_id, f.event_id) AS event_id,
       c.name AS firma_name,
       (SELECT rd.entscheidung FROM review_decisions rd
        JOIN assessments ra ON ra.id = rd.assessment_id
        WHERE ra.finding_id = a.finding_id
        ORDER BY rd.entschieden_am DESC, rd.id DESC LIMIT 1) AS review_entscheidung,
       (SELECT rd.begruendung FROM review_decisions rd
        JOIN assessments ra ON ra.id = rd.assessment_id
        WHERE ra.finding_id = a.finding_id
        ORDER BY rd.entschieden_am DESC, rd.id DESC LIMIT 1) AS review_begruendung,
       (SELECT so.outcome FROM sales_outcomes so
        JOIN assessments sa ON sa.id = so.assessment_id
        WHERE sa.finding_id = a.finding_id
        ORDER BY so.erfasst_am DESC, so.id DESC LIMIT 1) AS vertriebsstatus,
       -- The reader's own note, carried over from the previous workbook
       -- (ADR-0028). Ordered by id, not by date: two notes written in the same
       -- second are otherwise ordered arbitrarily, and the arbitrary one wins.
       (SELECT rn.notiz FROM report_notizen rn
        WHERE rn.finding_id = a.finding_id
        ORDER BY rn.id DESC LIMIT 1) AS notiz,
       -- The reason behind the decision, as a stored key (ADR-0036).
       (SELECT rg.grund FROM review_gruende rg
        WHERE rg.finding_id = a.finding_id
        ORDER BY rg.id DESC LIMIT 1) AS grund,
       -- Who leads the case and what comes next (ADR-0039).
       (SELECT re.wert FROM report_eingaben re
        WHERE re.finding_id = a.finding_id AND re.feld = 'lead'
        ORDER BY re.id DESC LIMIT 1) AS lead,
       (SELECT re.wert FROM report_eingaben re
        WHERE re.finding_id = a.finding_id AND re.feld = 'naechster_schritt'
        ORDER BY re.id DESC LIMIT 1) AS naechster_schritt
FROM assessments a
JOIN (
    SELECT f.id AS finding_id,
           CASE
               -- A finding the reader released keeps its content verdict even
               -- when a later rules pass excludes it. The rules stage re-judges
               -- the stock, and the age limit turns every finding into an
               -- exclusion sooner or later; without this branch a released
               -- lead left the list in the run after its release (ADR-0031).
               WHEN regel.ergebnis = 'ausgeschlossen'
                    AND inhalt.id IS NOT NULL
                    AND (SELECT rd.entscheidung FROM review_decisions rd
                         JOIN assessments ra ON ra.id = rd.assessment_id
                         WHERE ra.finding_id = f.id
                         ORDER BY rd.entschieden_am DESC, rd.id DESC LIMIT 1) = 'freigegeben'
                    THEN inhalt.id
               WHEN regel.ergebnis = 'ausgeschlossen' THEN regel.id
               WHEN inhalt.id IS NOT NULL THEN inhalt.id
               ELSE regel.id
           END AS letzte_id
    FROM findings f
    LEFT JOIN (
        SELECT a2.id, a2.finding_id, a2.ergebnis FROM assessments a2
        WHERE a2.stufe = 'rules' AND a2.id = (
            SELECT MAX(a3.id) FROM assessments a3
            WHERE a3.finding_id = a2.finding_id AND a3.stufe = 'rules'
        )
    ) regel ON regel.finding_id = f.id
    LEFT JOIN (
        SELECT a4.id, a4.finding_id FROM assessments a4
        WHERE a4.stufe IN ('classify', 'escalate') AND a4.id = (
            SELECT MAX(a5.id) FROM assessments a5
            WHERE a5.finding_id = a4.finding_id AND a5.stufe IN ('classify', 'escalate')
        )
    ) inhalt ON inhalt.finding_id = f.id
) letzte ON letzte.letzte_id = a.id
JOIN findings f ON f.id = a.finding_id
LEFT JOIN event_findings ef ON ef.finding_id = f.id
LEFT JOIN companies c ON c.id = f.company_id
ORDER BY a.id
"""


@dataclass(frozen=True)
class ScoreErgebnis:
    """The five numbers ADR-0012 requires side by side: the total plus the
    components it is built from, so no figure is a black box.

    `kernkriterium` joined them with ADR-0023. It is a multiplier rather than a
    fourth summand, and that is the whole point: a summand could be outvoted by
    a strong company fit, letting a pure cost measure at a perfectly matching
    company outrank a genuine culture initiative. Multiplying guarantees the
    order the specification gives in section 5.2 while losing nothing.
    """

    score: float
    passung: float
    signalstaerke: float
    dringlichkeit: float
    kernkriterium: float = 1.0
    # ADR-0026: second multiplier, for a company that appears repeatedly over
    # time. 1.0 for a single signal, so it is invisible in the common case.
    anhaeufung: float = 1.0
    signale: int = 1


@dataclass(frozen=True)
class Betriebsstatus:
    """Persisted operational facts rendered in the existing Messung sheet."""

    # Run-scoped: these describe the run that rendered the workbook.
    run_status: str
    gestartet_am: str
    beendet_am: str
    stufenstatus: tuple[str, ...]
    hinweis: str
    # Cross-run: these describe the DATA the workbook contains, which spans
    # every run so far. Mixing the two was the defect ADR-0020 repairs -- the
    # sheet looked like a measurement and reported the reporting run's own
    # emptiness instead.
    kosten_gesamt_usd: float
    quellen_zaehler: dict[str, int]
    fehlende_quellen: tuple[str, ...]
    unbekannte_firmen: int
    funde_gesamt: int
    belegquote: str
    zeitraum: str
    letzter_vollstaendiger_lauf: str
    # How many INDIVIDUAL findings failed, as opposed to whole stages failing.
    # Added 12.08.2026: a single finding whose model answer came back malformed
    # used to raise the same red "die Liste kann Lücken haben" banner as a
    # collapsed run. On 12.08. that was literally one article out of 2.900 --
    # 0,03 percent, presented like a total outage. The banner now states the
    # number, so a reader can judge the size instead of guessing it.
    offene_einheiten: int = 0


# Entscheidungen des Lesers, die eine Zeile in der Liste halten (ADR-0031).
# `ausnahme_freigegeben` gehört dazu: Es ist dieselbe Handlung -- ein Mensch
# hat diesen Fall ausdrücklich hereingeholt, hier nur an der Ausschlussregel
# vorbei (ADR-0013). Eine Zeile wieder verschwinden zu lassen, für die jemand
# den Ausschluss überstimmt hat, wäre die unfreundlichste aller Auslegungen.
BEHALTEN_ENTSCHEIDUNGEN = frozenset({"freigegeben", "ausnahme_freigegeben"})

# The three categories a classifier verdict can place a finding in. Anything
# else ("keine", empty) means no transformation was recognised (ADR-0034).
PHASEN = frozenset({"ANBAHNUNG", "ERFOLG", "KRISE"})

# Was in der Spalte „Ansprechpartner“ steht, wenn gesucht wurde und der Artikel
# niemanden nennt. Eine leere Zelle liest sich wie „dort arbeitet niemand“, und
# der frühere Text „auf Anfrage“ wäre seit ADR-0030 schlicht falsch: Gefragt
# wurde für jede Zeile, es gibt nur nichts zu finden.
KEIN_NAME_IM_TEXT = "kein Name im Artikeltext"

# Und wenn die Firmenerkennung (ADR-0020) keinen Eintrag herstellen konnte:
# Dann gibt es niemanden, bei dem gesucht werden könnte -- weder maschinell noch
# auf Zuruf. Gemessen am 13.09.2026: 8 von 74 Zeilen, meist Sammelmeldungen über
# mehrere Unternehmen oder Einrichtungen ohne feste Rechtsform.
KEINE_FIRMA_ZUGEORDNET = "Firma nicht eindeutig zugeordnet"


# Vertriebsstände, mit denen ein Fall abgehakt ist. Die Zeile wandert dann ins
# Blatt „Archiv“ und verlässt den Arbeitsvorrat (ADR-0039).
ARCHIV_STAENDE = frozenset({"gewonnen", "verloren", "abgeschlossen"})


def im_archiv(zeile: KandidatZeile) -> bool:
    """Whether the reader has closed this case."""
    return zeile.vertriebsstatus in ARCHIV_STAENDE


def in_arbeit(zeile: KandidatZeile) -> bool:
    """Whether the reader works on this case and has not closed it yet."""
    return zeile.reviewstatus in BEHALTEN_ENTSCHEIDUNGEN and not im_archiv(zeile)


def behalten(zeile: KandidatZeile) -> bool:
    """Whether a reader's entry keeps this row whatever the filters say.

    A released case, and a closed one: the archive is the trail of what was
    done, and a filter that removed a closed case would erase that trail.
    """
    return zeile.reviewstatus in BEHALTEN_ENTSCHEIDUNGEN or im_archiv(zeile)


def _datum_klartext(zeitpunkt: str | None) -> str:
    """'2026-12-05T10:00:00+00:00' -> '05.12.2026'; anything else unchanged."""
    text = str(zeitpunkt or "")
    try:
        return date.fromisoformat(text[:10]).strftime("%d.%m.%Y")
    except ValueError:
        return text


def _eingaben_verlauf(conn: sqlite3.Connection, finding_id: int) -> str:
    """The reader's own entries for one case, oldest first, one per line.

    Built from the three append-only tables, so it costs no storage of its
    own and cannot disagree with them. A value is listed only where it
    changed: the read-back writes only changes, but the command line does
    not, and a repeated "kontaktiert" says nothing.
    """
    eintraege: list[tuple[str, int, str]] = []
    for zeile in conn.execute(
        """SELECT rd.entschieden_am AS am, rd.id AS id, rd.entscheidung AS wert
           FROM review_decisions rd JOIN assessments a ON a.id = rd.assessment_id
           WHERE a.finding_id = ?""",
        (finding_id,),
    ):
        eintraege.append((str(zeile["am"]), 0, f"Entscheidung: {zeile['wert']}"))
    for zeile in conn.execute(
        """SELECT so.erfasst_am AS am, so.outcome AS wert
           FROM sales_outcomes so JOIN assessments a ON a.id = so.assessment_id
           WHERE a.finding_id = ?""",
        (finding_id,),
    ):
        eintraege.append((str(zeile["am"]), 1, f"Vertrieb: {zeile['wert']}"))
    for zeile in conn.execute(
        """SELECT erfasst_am AS am, wert FROM report_eingaben
           WHERE finding_id = ? AND feld = 'lead'""",
        (finding_id,),
    ):
        eintraege.append((str(zeile["am"]), 2, f"Lead: {zeile['wert'] or '(gelöscht)'}"))
    eintraege.sort(key=lambda e: (e[0], e[1]))

    zeilen: list[str] = []
    letzter_text: dict[int, str] = {}
    for am, art, text in eintraege:
        if letzter_text.get(art) == text:
            continue
        letzter_text[art] = text
        zeilen.append(f"{_datum_klartext(am)} {text}")
    return "\n".join(zeilen)


def firmenschluessel(name: str, fuellwoerter: list[str]) -> str:
    """A company name folded for matching two spellings of the same company.

    Legal forms go first (rules.normalisiere_firmenname), then the filler
    words from config/lauf.yaml. Comparison on the result is exact equality:
    "Fiege Digital" and "Fiege-Gruppe" stay two companies, "Dr. Beckmann
    Group" and "Dr. Beckmann" become one (ADR-0037).
    """
    woerter = normalisiere_firmenname(name).split()
    fuell = {w.casefold() for w in fuellwoerter}
    kern = [w for w in woerter if w not in fuell]
    # A name made only of filler words ("Holding") keeps them, otherwise every
    # such name would collapse into the same empty key.
    return " ".join(kern or woerter)


def _funde_ohne_gegenstand(conn: sqlite3.Connection, finding_ids: list[int]) -> set[int]:
    """Findings the company recognition explicitly judged to have no subject.

    The latest recognition per finding decides; an older "no subject" verdict
    that a later run overturned does not count. The finding itself must also
    carry no company, so a manual assignment always wins.
    """
    if not finding_ids:
        return set()
    platzhalter = ",".join("?" * len(finding_ids))
    zeilen = conn.execute(
        f"""SELECT fc.finding_id
            FROM finding_companies fc
            JOIN findings f ON f.id = fc.finding_id
            WHERE fc.finding_id IN ({platzhalter})
              AND f.company_id IS NULL
              AND fc.id = (SELECT MAX(id) FROM finding_companies
                           WHERE finding_id = fc.finding_id)
              AND fc.quelle = 'ki'
              AND fc.company_id IS NULL
              AND fc.ist_gegenstand = 0""",
        finding_ids,
    ).fetchall()
    return {int(z[0]) for z in zeilen}


def _mit_fundnummer(
    conn: sqlite3.Connection, zeilen: list[tuple[Any, ...]]
) -> list[tuple[Any, ...]]:
    """Append an empty "Zurückholen" cell and the finding id to each excluded row.

    The rows carry the assessment id, which changes with every new judgement;
    the read-back needs the finding id, which does not (ADR-0028).
    """
    ids = [int(z[0]) for z in zeilen if isinstance(z[0], int)]
    fund_von: dict[int, int] = {}
    for start in range(0, len(ids), 500):
        teil = ids[start : start + 500]
        platzhalter = ",".join("?" for _ in teil)
        for zeile in conn.execute(
            f"SELECT id, finding_id FROM assessments WHERE id IN ({platzhalter})",  # noqa: S608
            teil,
        ):
            fund_von[int(zeile[0])] = int(zeile[1])
    return [(*z, "", fund_von.get(z[0], "")) for z in zeilen]


def _entscheidungszaehler(conn: sqlite3.Connection) -> list[tuple[str, int]]:
    """How many cases carry each decision, counting a case once by its latest one."""
    zaehlung = dict.fromkeys(("freigegeben", "abgelehnt", "zurueckgestellt"), 0)
    for zeile in conn.execute(
        """
        SELECT entscheidung FROM (
            SELECT a.finding_id, rd.entscheidung,
                   ROW_NUMBER() OVER (
                       PARTITION BY a.finding_id
                       ORDER BY rd.entschieden_am DESC, rd.id DESC
                   ) AS nr
            FROM review_decisions rd JOIN assessments a ON a.id = rd.assessment_id
        ) WHERE nr = 1
        """
    ):
        wert = "freigegeben" if zeile[0] == "ausnahme_freigegeben" else str(zeile[0])
        if wert in zaehlung:
            zaehlung[wert] += 1
    return [("zurückgestellt" if k == "zurueckgestellt" else k, v) for k, v in zaehlung.items()]


def _abgelehnte_firmen(
    conn: sqlite3.Connection,
    grund_liste: tuple[gruende.Grund, ...],
    fuellwoerter: list[str],
) -> dict[str, tuple[str, int, str]]:
    """Name key -> (reason text, finding id, date) of a company-level rejection.

    Only findings whose CURRENT decision is a rejection and whose CURRENT
    reason is marked `gilt_fuer_firma` in config/ablehnungsgruende.yaml count:
    a rejection later turned into a release, or a reason later corrected,
    lifts the company again.
    """
    firmen_gruende = {g.schluessel for g in grund_liste if g.gilt_fuer_firma}
    if not firmen_gruende:
        return {}
    zeilen = conn.execute(
        """
        SELECT f.id AS finding_id,
               COALESCE(c.name, (SELECT a.firma_name FROM assessments a
                                 WHERE a.finding_id = f.id AND a.firma_name IS NOT NULL
                                 ORDER BY a.id DESC LIMIT 1)) AS firma,
               (SELECT rg.grund FROM review_gruende rg WHERE rg.finding_id = f.id
                ORDER BY rg.id DESC LIMIT 1) AS grund,
               (SELECT rd.entscheidung FROM review_decisions rd
                JOIN assessments ra ON ra.id = rd.assessment_id
                WHERE ra.finding_id = f.id
                ORDER BY rd.entschieden_am DESC, rd.id DESC LIMIT 1) AS entscheidung,
               (SELECT rd.entschieden_am FROM review_decisions rd
                JOIN assessments ra ON ra.id = rd.assessment_id
                WHERE ra.finding_id = f.id
                ORDER BY rd.entschieden_am DESC, rd.id DESC LIMIT 1) AS entschieden_am
        FROM findings f
        LEFT JOIN companies c ON c.id = f.company_id
        WHERE f.id IN (SELECT finding_id FROM review_gruende)
        ORDER BY f.id
        """
    ).fetchall()
    ergebnis: dict[str, tuple[str, int, str]] = {}
    for zeile in zeilen:
        if zeile["entscheidung"] != "abgelehnt" or zeile["grund"] not in firmen_gruende:
            continue
        if not zeile["firma"]:
            continue
        datum = ""
        if zeile["entschieden_am"]:
            try:
                datum = datetime.fromisoformat(str(zeile["entschieden_am"])[:10]).strftime(
                    "%d.%m.%Y"
                )
            except ValueError:
                datum = ""
        ergebnis[firmenschluessel(str(zeile["firma"]), fuellwoerter)] = (
            gruende.als_text(str(zeile["grund"]), grund_liste),
            int(zeile["finding_id"]),
            datum,
        )
    return ergebnis


@dataclass(frozen=True)
class KandidatZeile:
    """One row of the Kandidaten sheet, in exactly the column order of
    KANDIDATEN_HEADER — als_zeile() must stay in lockstep with that list."""

    nummer: int
    neu: str
    firma: str
    kategorie: str
    anlassart: str
    score: float
    passung: float
    signalstaerke: float
    dringlichkeit: float
    kernkriterium: float
    anhaeufung: float
    signale: int
    verlauf_klartext: str
    urteil: str
    begruendung: str
    belegzitat: str
    quelle_url: str
    aufhaenger: str
    ansprechpartner: str
    rolle: str
    sensibel: str
    gruppenschluessel: str
    reviewstatus: str = ""
    vertriebsstatus: str = ""
    notiz: str = ""
    # Der Grund als lesbarer Text aus config/ablehnungsgruende.yaml (ADR-0036),
    # nicht als gespeicherter Schlüssel — die Übernahme liest genau diesen Text
    # aus der Mappe zurück.
    grund: str = ""
    # Ergänzt am 12.08.2026 für die Vertriebsansicht: Platz statt Rechenwert,
    # Datum statt Frische-Prozent, Zahl der tatsaechlich belegten Kriterien.
    rang: int = 0
    erschienen: str = ""
    belegte_kriterien: int = 0
    # Die Zuordnung zur Datenbank für die Übernahme aus der Vorwoche (ADR-0028).
    # Der Fund, nicht die Bewertung: `nummer` oben wechselt bei jeder
    # Neubewertung, `finding_id` bleibt.
    finding_id: int = 0
    # Fertig formatierte Kennzahlen-Zelle (ADR-0029). Der Text entsteht in
    # kennzahlen.als_text(), nicht hier: Wer eine Kandidatenzeile liest, soll
    # dieselbe Zeichenkette sehen wie der Kunde in der Mappe.
    kennzahlen: str = ""
    # Für den Nachschlag der Firmen-Kennzahlen. Die Zahlen hängen an der Firma,
    # nicht am Fund — deshalb reicht die Fund-Nummer hier nicht.
    company_id: int | None = None
    # Arbeitsfelder aus der Mappe (ADR-0039) und die datierte Spur der
    # eigenen Eintragungen, fertig formatiert.
    lead: str = ""
    naechster_schritt: str = ""
    eingaben_verlauf: str = ""
    # Bestehende Beziehung von Leadership Choices zu der Firma (ADR-0040).
    beziehung: str = ""

    def als_zeile(self) -> tuple[Any, ...]:
        """One row in exactly excel.KANDIDATEN_SPALTEN order.

        The order is the reader's, not the developer's: what happened and why
        first, what to do about it second, the arithmetic behind the ranking
        last. Machine keys are translated here rather than in the sheet writer,
        so anything that reads a candidate row gets the same words the customer
        sees.
        """
        # `begruendung` still arrives with the classify stage's bracketed
        # prefix; splitting happens here so every caller gets the same
        # presentation without having to remember the convention.
        begruendung_text, merkmale = zerlege_begruendung(self.begruendung)
        belegte = self.belegte_kriterien
        return (
            self.rang,
            self.firma,
            self.beziehung,
            branche_aus_begruendung(self.begruendung),
            self.kennzahlen or kennzahlen.LEER_HINWEIS,
            excel.klartext(self.kategorie, excel.KATEGORIE_KLARTEXT),
            self.urteil,
            excel.klartext(self.anlassart, excel.ANLASS_KLARTEXT),
            self.erschienen,
            begruendung_text,
            self.aufhaenger,
            self.belegzitat,
            self.quelle_url,
            # An empty cell here reads as "nobody works there", so the cell
            # says why it is empty instead of saying nothing. Seit ADR-0030
            # wird für jede Zeile gesucht; „auf Anfrage“ bleibt deshalb nur für
            # den Fall, dass die Suche abgeschaltet ist -- dann ist es die
            # zutreffende Auskunft und kein Hinweis auf eine leere Quelle.
            self.ansprechpartner or "auf Anfrage",
            self.rolle,
            self.neu,
            self.sensibel,
            excel.klartext(self.reviewstatus or "offen", excel.ENTSCHEIDUNG_KLARTEXT),
            self.grund,
            self.vertriebsstatus,
            self.lead,
            self.naechster_schritt,
            self.notiz,
            self.eingaben_verlauf,
            f"{_in_worten(self.passung, _ZIELGRUPPE_STUFEN)} ({belegte} von 6 belegt)",
            f"{_in_worten(self.signalstaerke, _SIGNAL_STUFEN)} "
            f"({round(self.signalstaerke * 5)} von 5 Merkmalen)",
            merkmale,
            self.verlauf_klartext,
            self.score,
            self.finding_id,
        )


# ------------------------------------------------------------------- scoring


def _prompt_pruefsumme(pfad: Path) -> str:
    """Filename plus the first eight hex digits of the content's SHA-256
    (ADR-0004's pattern, reused here for the aufhaenger prompt)."""
    inhalt = pfad.read_text(encoding="utf-8")
    digest = hashlib.sha256(inhalt.encode("utf-8")).hexdigest()[:8]
    return f"{pfad.stem}@{digest}"


def _alter_tage(seite_alter: str | None, gefunden_am: str | None, heute: date) -> int:
    """Days since the article was PUBLISHED, falling back to when we found it.

    FIXED 11.08.2026. This used to take `gefunden_am` alone — the day the
    scanner fetched the page — and call that the finding's age. Freshness then
    measured our own collection schedule instead of the news. Measured effect on
    the live data: Otto Group (Nr. 3732) appeared 28.07. and was collected 10.08.
    It scored as one day old instead of fourteen, lifting its priority from 0.771
    to 0.830 and putting "Wie frisch? 88,5 %" in a customer-facing sheet for a
    two-week-old article. All three top candidates were affected.

    `scanner/rules.py` has always used `seite_alter` for its age cut-off, so the
    two stages disagreed about what "old" means — one dropped a finding the other
    still called fresh.

    An unparsable or missing date counts as 0 days rather than raising: a format
    outlier must not zero out urgency by crashing the whole report run.
    """
    for wert in (seite_alter, gefunden_am):
        if not wert:
            continue
        try:
            gefunden = date.fromisoformat(str(wert)[:10])
        except ValueError:
            continue
        return max((heute - gefunden).days, 0)
    return 0


_QUELLENART_KLARTEXT = {
    "wirtschaft": "Wirtschaftspresse",
    "regional": "Regionale Wirtschaft",
    "personal": "Personal und HR",
    "verband": "Verband oder Kammer",
    "presseportal": "Presseverteiler",
    "stellenanzeigen": "Stellenanzeigen",
}

_ABRUFWEG_KLARTEXT = {
    "wordpress": "Direkt von der Seite",
    "feed": "Nachrichten-Feed",
    "web_search": "Websuche (abgeschaltet)",
}


def _in_worten(wert: float, stufen: tuple[tuple[float, str], ...]) -> str:
    """Eine Rechenzahl als Wort. Ab 12.08.2026 die Anzeigeform in der Mappe.

    Eine Prozentangabe wie „87,5 %" liest sich wie eine Wahrscheinlichkeit, ist
    hier aber eine Punktzahl aus sechs Einzelbewertungen. Wer sie als Chance
    versteht, zieht den falschen Schluss. Die Zahl bleibt in der Spalte
    „Priorität" und in der Legende nachvollziehbar; an dieser Stelle steht das
    Wort, auf das sich eine Entscheidung stützen lässt.
    """
    for schwelle, wort in stufen:
        if wert >= schwelle:
            return wort
    return stufen[-1][1]


_ZIELGRUPPE_STUFEN = ((0.80, "sehr gut"), (0.65, "gut"), (0.50, "mittel"), (0.0, "schwach"))
_SIGNAL_STUFEN = ((0.80, "stark"), (0.60, "deutlich"), (0.40, "schwach"), (0.0, "kaum"))


def _erschienen_klartext(seite_alter: str | None, alter_tage: int) -> str:
    """Datum plus Alter im Klartext statt einer Prozentzahl für „Frische“."""
    datum = ""
    if seite_alter:
        try:
            datum = datetime.fromisoformat(str(seite_alter)[:10]).strftime("%d.%m.%Y")
        except ValueError:
            datum = ""
    if not datum:
        return "Datum unbekannt"
    if alter_tage <= 0:
        return f"{datum} (heute)"
    if alter_tage == 1:
        return f"{datum} (gestern)"
    return f"{datum} (vor {alter_tage} Tagen)"


def _legenden_wertetabellen(
    scoring_cfg: dict[str, Any], lauf_cfg: dict[str, Any]
) -> list[tuple[str, list[tuple[str, str]]]]:
    """Alle Zahlen, mit denen gerechnet wird — sonst ist die Formel nicht prüfbar."""
    dr = scoring_cfg["dringlichkeit"]
    kk = scoring_cfg["kernkriterium_faktor"]
    fit = scoring_cfg["fit_kriterien"]
    fit_namen = {
        "mitarbeiterzahl": "Mitarbeiterzahl 100 bis 50.000",
        "hauptsitz_deutschland": "Hauptsitz Deutschland",
        "eigentuemerstruktur": "Mittelstand, Konzern, Familienunternehmen",
        "branche": "Margenstarke Branche",
        "hr_funktion": "HR-Funktion mit Mandat",
        "coaching_offenheit": "Offenheit für Coaching",
    }
    kat_namen = {
        "ANBAHNUNG": "Anbahnung — Transformation anstehend",
        "KRISE": "Krise — Transformation gescheitert oder Führungskrise",
        "ERFOLG": "Erfolg — Transformation abgeschlossen",
        "keine": "kein Szenario erkennbar",
    }
    urteil_namen = {
        "zielsignal": "Passt zum Kriterium",
        "kein_zielsignal": "Anlass, Kulturbeleg fehlt / ohne Menschen-Bezug",
        "unsicher": "Unklar",
        "ausnahme_freigegeben": "Von Hand freigegeben",
    }
    fenster = int(lauf_cfg.get("max_alter_tage", 14) or 14)
    return [
        (
            "Die sechs Kriterien der Zielgruppen-Passung (Abschnitt 8.2)",
            [
                (str(fit_namen.get(k) or k), f"Gewicht {float(v['gewicht']) * 100:.0f} %")
                for k, v in fit.items()
            ]
            + [("Fehlt eine Angabe im Artikel", "50 % als neutraler Ersatzwert")],
        ),
        (
            "Dringlichkeit, Teil 1: Grundwert je Phase",
            [(str(kat_namen.get(k) or k), f"{v}") for k, v in dr["kategorie_grundwert"].items()],
        ),
        (
            "Dringlichkeit, Teil 2: Frische",
            [
                ("Am Erscheinungstag", "100 %"),
                (f"Nach {fenster} Tagen", "0 % — gleichmäßig fallend"),
                ("Warum diese Grenze", f"Der Suchlauf deckt {fenster} Tage ab"),
            ],
        ),
        (
            "Dringlichkeit, Teil 3: Art des Anlasses (Rangfolge aus Abschnitt 5.2)",
            [
                (str(excel.klartext(k, excel.ANLASS_KLARTEXT) or k), f"{v}")
                for k, v in dr["anlassart_faktor"].items()
            ],
        ),
        (
            "Menschen-Bezug, der erste Multiplikator",
            [(str(urteil_namen.get(k) or k), f"× {v}") for k, v in kk.items()],
        ),
    ]


def _legenden_beispiel(
    kandidaten: list[KandidatZeile], scoring_cfg: dict[str, Any], lauf_cfg: dict[str, Any]
) -> list[tuple[str, str]]:
    """Der oberste Kandidat, Schritt für Schritt — mit den Zahlen aus diesem Bericht."""
    if not kandidaten:
        return []
    k = kandidaten[0]
    b = scoring_cfg["bestandteile"]
    g_p = float(b["passung"]["gewicht"])
    g_s = float(b["signalstaerke"]["gewicht"])
    g_d = float(b["dringlichkeit"]["gewicht"])
    komma = lambda x, n=3: f"{x:.{n}f}".replace(".", ",")  # noqa: E731
    return [
        ("Kandidat", f"{k.firma} (Nr. {k.nummer})"),
        ("Passt zur Zielgruppe", f"{komma(k.passung)} × {g_p} = {komma(g_p * k.passung)}"),
        (
            "Stärke des Signals",
            f"{komma(k.signalstaerke)} × {g_s} = {komma(g_s * k.signalstaerke)}",
        ),
        ("Dringlichkeit", f"{komma(k.dringlichkeit)} × {g_d} = {komma(g_d * k.dringlichkeit)}"),
        ("Zwischensumme", komma(g_p * k.passung + g_s * k.signalstaerke + g_d * k.dringlichkeit)),
        ("Menschen-Bezug", f"× {komma(k.kernkriterium, 2)}"),
        ("Verlaufs-Bonus", f"× {komma(k.anhaeufung, 2)}"),
        ("Ergibt die Priorität", f"{komma(k.score)}  —  so steht sie im Blatt „Kandidaten“"),
    ]


def _sammle_quellen(conn: sqlite3.Connection, config_dir: Path | None) -> list[tuple[Any, ...]]:
    """One row per configured source, with what it actually delivered.

    Reads config/domains.yaml rather than the database, on purpose: a source
    that delivered nothing must still appear. Showing only sources with hits
    would answer "where did we find something" when the customer asked "where
    do you look" -- and would quietly hide exactly the sources worth removing.

    Sorted by yield, so the sheet doubles as the answer to "which sources carry
    this thing" without anyone having to sort it by hand.
    """
    domains_cfg = lade_yaml("domains.yaml", config_dir)
    # Several entries may share one domain (a site's news feed and its
    # personnel feed). Findings are counted per domain, so one row per
    # domain: two rows would show the same numbers twice and add them up.
    je_domain: dict[str, list[dict[str, Any]]] = {}
    for eintrag in domains_cfg.get("domains", []):
        if not eintrag.get("aktiv", True):
            continue
        domain = str(eintrag.get("domain") or eintrag.get("id") or "")
        je_domain.setdefault(domain, []).append(eintrag)
    zeilen: list[tuple[Any, ...]] = []
    for domain, eintraege in je_domain.items():
        gelesen = conn.execute(
            "SELECT COUNT(*) FROM findings WHERE quelle_domain = ?", (domain,)
        ).fetchone()[0]
        kandidaten = conn.execute(
            """
            SELECT COUNT(DISTINCT f.id) FROM findings f
            JOIN assessments a ON a.finding_id = f.id
            WHERE f.quelle_domain = ? AND a.stufe IN ('classify', 'escalate')
            """,
            (domain,),
        ).fetchone()[0]

        def _verbunden(werte: list[str]) -> str:
            return " / ".join(dict.fromkeys(w for w in werte if w))

        begruendung = _verbunden([str(e.get("begruendung") or "").strip() for e in eintraege])
        art = _verbunden(
            [
                _QUELLENART_KLARTEXT.get(str(e.get("typ")), str(e.get("typ") or ""))
                for e in eintraege
            ]
        )
        abrufweg = _verbunden(
            [
                _ABRUFWEG_KLARTEXT.get(str(e.get("modus")), str(e.get("modus") or ""))
                for e in eintraege
            ]
        )
        zeilen.append(
            (
                domain,
                art,
                abrufweg,
                int(gelesen),
                int(kandidaten),
                begruendung,
            )
        )
    zeilen.sort(key=lambda z: (-int(z[4]), -int(z[3]), str(z[0])))
    return zeilen


def _nachfolge_fenster(
    conn: sqlite3.Connection, company_id: int | None, cfg: dict[str, Any]
) -> tuple[bool, str]:
    """Zweite Personalie im Nachfolge-Fenster? Gibt (ja/nein, Klartext) zurück.

    Der einzige Vorlaufindikator, den dieses System mit den vorhandenen Quellen
    überhaupt sehen kann — die Begründung samt Fundstellen steht in
    config/scoring.yaml unter `nachfolge_fenster`. Kurz: Ein Führungswechsel
    allein sagt nichts; erst der Umbau des Teams danach zeigt, dass wirklich
    etwas passiert.

    Gezählt werden VERSCHIEDENE Artikel, nicht Bewertungen: Ein Fund, den die
    Eskalation ein zweites Mal beurteilt hat, ist keine zweite Personalie.
    """
    if company_id is None or not cfg:
        return False, ""
    arten = cfg.get("personalien_anlassarten") or ["fuehrungswechsel"]
    platzhalter = ",".join("?" for _ in arten)
    zeilen = conn.execute(
        f"""
        SELECT DISTINCT f.id, COALESCE(f.seite_alter, f.gefunden_am) AS datum
        FROM findings f
        JOIN assessments a ON a.finding_id = f.id
        WHERE f.company_id = ?
          AND a.stufe IN ('classify', 'escalate')
          AND a.anlassart IN ({platzhalter})
        ORDER BY datum
        """,
        (company_id, *arten),
    ).fetchall()
    if len(zeilen) < 2:
        return False, ""
    daten: list[datetime] = []
    for z in zeilen:
        try:
            daten.append(datetime.fromisoformat(str(z["datum"])[:10]))
        except (ValueError, TypeError):
            continue
    if len(daten) < 2:
        return False, ""
    abstand_monate = (daten[-1] - daten[0]).days / 30.0
    if abstand_monate > float(cfg.get("fenster_monate", 36)):
        return False, ""
    if abstand_monate < 0.5:
        text = f"{len(daten)} Personalien, dieselbe Meldungswelle"
    else:
        text = f"{len(daten)} Personalien über {abstand_monate:.0f} Monate"
    return True, text


def _verlauf_klartext(signale: int, monate: float) -> str:
    """Die Firmenhistorie als Satz, nicht als zwei Zahlen ohne Zusammenhang.

    Vorher standen "Signale der Firma: 3" und "Verlaufs-Bonus: 1,3" in getrennten
    Spalten, und niemand konnte sehen, dass die zweite aus der ersten UND aus der
    Zeitspanne entsteht. Genau die Spanne ist aber der Punkt: drei Meldungen in
    einer Woche sind Presseecho, drei über vier Monate sind ein Vorgang.
    """
    if signale <= 1:
        return "erste Meldung"
    if monate < 1:
        return f"{signale} Meldungen, alle innerhalb eines Monats"
    return f"{signale} Meldungen über {monate:.0f} Monate"


def _signalhistorie(conn: sqlite3.Connection, company_id: int | None) -> tuple[int, float]:
    """How often this company has surfaced, and over how many months.

    ADR-0026. Reads what the database has been collecting since 2026-08-06 and
    nobody ever read back: every finding carries a company_id, so the count and
    the span are one query away.

    Counts DISTINCT findings, not assessments -- a finding re-judged after a
    prompt change would otherwise inflate the history without a single new
    article existing. Returns (1, 0.0) for an unknown company, which makes the
    bonus exactly 1.0 and therefore invisible.

    FIXED 11.08.2026, same day it was built. The first version counted EVERY
    finding attached to a company, including the ones the triage had thrown out
    as noise. Measured on the live data: Microsoft carried 15 findings, all of
    them noise, none ever judged -- and collected the maximum bonus of 1.5. So
    did OpenAI (10) and Google (7). The first genuine Microsoft candidate would
    have started 50 % ahead of everyone else purely for being written about a
    lot. That is exactly what config/scoring.yaml warns against in the
    `anhaeufung` section: "sonst wäre der Score wieder eine Bekanntheitsmessung
    statt einer Bedarfsmessung". Only findings that reached the content stage
    count now -- accumulation must mean substance, not press volume.
    """
    if company_id is None:
        return 1, 0.0
    zeile = conn.execute(
        """
        SELECT COUNT(*) AS n,
               MIN(COALESCE(f.seite_alter, f.gefunden_am)) AS erstes,
               MAX(COALESCE(f.seite_alter, f.gefunden_am)) AS letztes
        FROM findings f
        WHERE f.company_id = ?
          AND EXISTS (SELECT 1 FROM assessments a
                      WHERE a.finding_id = f.id AND a.stufe IN ('classify', 'escalate'))
        """,
        (company_id,),
    ).fetchone()
    if zeile is None or not zeile["n"]:
        return 1, 0.0
    anzahl = int(zeile["n"])
    spanne = 0.0
    if zeile["erstes"] and zeile["letztes"]:
        try:
            erstes = datetime.fromisoformat(str(zeile["erstes"])[:10])
            letztes = datetime.fromisoformat(str(zeile["letztes"])[:10])
            spanne = max(0.0, (letztes - erstes).days / 30.0)
        except ValueError:
            # A malformed date is a data problem, not a reason to lose the
            # candidate: fall back to "no span", which only forfeits the bonus.
            spanne = 0.0
    return anzahl, spanne


def _fit_werte(
    conn: sqlite3.Connection, company_id: int | None, fit_cfg: dict[str, Any]
) -> dict[str, float]:
    """Newest company_facts value per configured fit criterion, or the
    configured default when `classify` has not established a value for this
    company yet (it is not built at the time this module was written)."""
    werte: dict[str, float] = {}
    for schluessel, cfg in fit_cfg.items():
        standard = float(cfg["standardwert"])
        wert = standard
        if company_id is not None:
            zeile = conn.execute(
                """
                SELECT wert FROM company_facts
                WHERE company_id = ? AND merkmal = ?
                ORDER BY quelle_rang ASC, festgestellt_am DESC, id DESC
                LIMIT 1
                """,
                (company_id, cfg["merkmal"]),
            ).fetchone()
            if zeile is not None:
                try:
                    wert = float(zeile[0])
                except (TypeError, ValueError):
                    wert = standard
        werte[schluessel] = wert
    return werte


def _passung(fit_cfg: dict[str, Any], fit_werte: dict[str, float]) -> float:
    gewichte_summe = sum(float(cfg["gewicht"]) for cfg in fit_cfg.values())
    if gewichte_summe == 0:
        return 0.0
    gewichtet = sum(
        float(fit_cfg[schluessel]["gewicht"]) * wert for schluessel, wert in fit_werte.items()
    )
    return gewichtet / gewichte_summe


def _dringlichkeit(
    dr_cfg: dict[str, Any],
    kategorie: str | None,
    alter_tage: int,
    anlassart: str | None = None,
    max_alter_tage: int = 0,
) -> float:
    """Category base value, decaying linearly to 0 at `verfall_tage` — a
    finding that survives the age filter in scanner/rules.py is by
    construction never older than that limit (config/scoring.yaml) — then
    scaled by how early the occasion type appears in a transformation.

    The occasion factor implements the customer spec's section 5.2 ("Hinweis
    zum Timing"): a job ad is a trailing indicator and must not outrank a
    fresh leadership change of the same age.

    A missing or unlisted occasion falls back to the configured `keine` value
    (0.5), never to 0 — a gap in the data must not erase a candidate. Note
    what that fallback is NOT: it is not neutral. At 0.5 it sits *below*
    `stellenanzeige` (0.6), so an unknown occasion ranks under the weakest
    known one. That is deliberate and cheap to reverse (one number in
    config/scoring.yaml), but it is a judgement, not an absence of one. In
    practice the case is rare: `anlassart` is a required enum in the classify
    schema, so only legacy rows written before it existed can be NULL.
    """
    grundwerte = dr_cfg["kategorie_grundwert"]
    grundwert = float(grundwerte.get(kategorie, 0.0)) if kategorie else 0.0
    # FIXED 11.08.2026. `verfall_tage` was maintained in config/scoring.yaml with
    # a comment claiming it was "bewusst identisch mit lauf.yaml: max_alter_tage".
    # Two files, one number, kept in step by a comment — and they drifted: 60 here
    # against 14 there. Consequence: the decay only ever spanned 0.767 to 1.0, so
    # the oldest admissible finding still scored 77 % freshness instead of 0, and
    # freshness lost roughly three quarters of its range without any error.
    #
    # `verfall_tage` is now an OPTIONAL override. When absent, the collection
    # window from lauf.yaml decides — one number, one place, no drift possible.
    # This is the same failure class as the conversation-starter threshold two
    # days earlier: a setting defined by its distance to another setting.
    verfall_tage = float(dr_cfg.get("verfall_tage") or max_alter_tage or 0)
    abklingfaktor = max(0.0, 1.0 - alter_tage / verfall_tage) if verfall_tage > 0 else 0.0
    faktoren = dr_cfg.get("anlassart_faktor") or {}
    if faktoren:
        standard = float(faktoren.get("keine", 0.5))
        anlass_faktor = float(faktoren.get(anlassart, standard)) if anlassart else standard
    else:
        anlass_faktor = 1.0
    return grundwert * abklingfaktor * anlass_faktor


def _anhaeufung(anh_cfg: dict[str, Any], signale: int, monate_spanne: float) -> float:
    """Bonus factor for a company that keeps showing up over time.

    ADR-0026. The database has collected the history since 2026-08-06 --
    `events` carries first and last signal date, `findings.company_id` ties every
    article to a company -- but nothing ever read it back into the ranking. A
    company with one leadership change and a culture programme three months later
    scored exactly like a company with a single press mention.

    Deliberately a multiplier on the finished score, matching how the
    kernkriterium factor works: accumulation should lift a candidate above its
    equals, never invent urgency where the content shows none. A single signal
    returns exactly 1.0, so nothing changes for the common case.

    `monate_spanne` widens the bonus for signals that are spread out rather than
    clustered: five articles about one announcement in one week is press echo,
    five over four months is a company genuinely in motion. That distinction is
    the whole point -- without it the bonus would reward loud news, not real
    accumulation.
    """
    if signale <= 1:
        return 1.0
    je_signal = float(anh_cfg.get("bonus_je_signal", 0.12))
    obergrenze = float(anh_cfg.get("bonus_obergrenze", 1.5))
    spanne_bonus = float(anh_cfg.get("bonus_je_monat_spanne", 0.08))
    roh = 1.0 + je_signal * (signale - 1) + spanne_bonus * min(monate_spanne, 6.0)
    return min(roh, obergrenze)


def berechne_score(
    scoring_cfg: dict[str, Any],
    *,
    kategorie: str | None,
    konfidenz: float | None,
    alter_tage: int,
    fit_werte: dict[str, float],
    anlassart: str | None = None,
    ergebnis: str | None = None,
    signale_der_firma: int = 1,
    signal_spanne_monate: float = 0.0,
    max_alter_tage: int = 0,
    merkmal_anteil: float | None = None,
    nachfolge_bonus: float = 1.0,
) -> ScoreErgebnis:
    """The fixed formula from config/scoring.yaml. Never a model call
    (ADR-0012) — this function takes no ClaudeAdapter and makes no request."""
    bestandteile = scoring_cfg["bestandteile"]
    passung = _passung(scoring_cfg["fit_kriterien"], fit_werte)
    # Content, not self-assessment (see signalstaerke_aus_merkmalen). `konfidenz`
    # remains the fallback for rows judged before the checklist existed, and it
    # still drives escalation — it is simply no longer part of the ranking.
    signalstaerke = (
        merkmal_anteil
        if merkmal_anteil is not None
        else (float(konfidenz) if konfidenz is not None else 0.5)
    )
    dringlichkeit = _dringlichkeit(
        scoring_cfg["dringlichkeit"], kategorie, alter_tage, anlassart, max_alter_tage
    )

    # ADR-0023. Defaulting to 1.0 for an unknown verdict is deliberate: a value
    # this table does not know must not silently push a candidate down the
    # ranking, because that failure would look exactly like a low-quality
    # finding and nobody would go looking for a configuration gap.
    faktoren = scoring_cfg.get("kernkriterium_faktor", {})
    kernkriterium = float(faktoren.get(ergebnis, 1.0)) if ergebnis else 1.0
    anhaeufung = _anhaeufung(
        scoring_cfg.get("anhaeufung", {}), signale_der_firma, signal_spanne_monate
    )

    score = (
        float(bestandteile["passung"]["gewicht"]) * passung
        + float(bestandteile["signalstaerke"]["gewicht"]) * signalstaerke
        + float(bestandteile["dringlichkeit"]["gewicht"]) * dringlichkeit
    ) * kernkriterium
    # Capped at 1.0 so the column stays a share and the colour scale in the
    # workbook keeps its meaning. Without this an accumulated candidate could
    # print 1.3 and make every other row look broken.
    # Nachfolge-Fenster: zweite Personalie innerhalb von 36 Monaten. Belegt
    # durch Wangrow/Schepker/Barker 2025 und Pan/Wang/Weisbach 2016, Fundstellen
    # in config/scoring.yaml. Der einzige Vorlaufindikator, den freie Quellen
    # hergeben — deshalb wirkt er kräftig.
    score = min(score * anhaeufung * nachfolge_bonus, 1.0)
    return ScoreErgebnis(
        score=round(score, 3),
        passung=round(passung, 3),
        signalstaerke=round(signalstaerke, 3),
        dringlichkeit=round(dringlichkeit, 3),
        kernkriterium=round(kernkriterium, 3),
        anhaeufung=round(anhaeufung, 3),
        signale=signale_der_firma,
    )


def _sortierschluessel(zeile: KandidatZeile) -> tuple[float, int]:
    rang = KATEGORIE_RANG.get(zeile.kategorie, len(KATEGORIE_RANG))
    return (-zeile.score, rang)


# ------------------------------------------------------------------- lookups


def _ist_neu(conn: sqlite3.Connection, company_id: int | None, aktuelle_assessment_id: int) -> bool:
    """Return whether the company has never appeared in a report."""
    del aktuelle_assessment_id  # kept for the stable private helper signature
    if company_id is None:
        return True
    return effektiver_zustand(conn, company_id) == STATUS_NEU


def _legenden_kontakt_abschnitte(
    config_dir: Path | None = None,
) -> list[tuple[str, list[tuple[str, str]]]]:
    """The contact section of the Legende sheet (ADR-0007 addendum).

    Lives on that sheet rather than in a separate document because it is needed
    at the moment somebody picks up the phone: the wording required by Art. 14
    has to be in front of them, not in a PDF that was filed away.
    """
    return [
        (
            "Ansprechpartner — wie Sie an einen Namen kommen",
            [
                (
                    "Wo stehen die Namen?",
                    "Bei den oberen Rängen dieser Liste — dort, wo ein Anruf am ehesten "
                    "lohnt — steht der Ansprechpartner mit Funktion, Belegsatz und "
                    "Quelllink direkt in der Zeile. Sie können also sofort loslegen.",
                ),
                (
                    "Für wen ermittelt?",
                    "Für jede Firma, die in dieser Liste steht — und für keine darüber "
                    "hinaus. Jede gespeicherte Person muss nach Art. 14 DSGVO binnen eines "
                    "Monats informiert werden, auch wenn Sie nie anrufen. Der Wortlaut "
                    "dafür steht weiter unten auf diesem Blatt.",
                ),
                (
                    "Woher sie stammen",
                    "Zuerst aus dem Artikel, der auch den Anlass trägt. Nennt die Meldung "
                    "niemanden, dann von der Website des Unternehmens — von den Seiten, auf "
                    "denen es seine Leitung selbst vorstellt. Kein Impressum, kein LinkedIn, "
                    "kein Bewertungsportal, keine Auskunftei, keine erratenen "
                    "E-Mail-Adressen. Jeder Name wird maschinell gegen den gelesenen Text "
                    "geprüft: Was dort nicht wörtlich steht, erscheint hier nicht.",
                ),
                (
                    "Steht „Firmenwebsite, Stand …“ dabei?",
                    "Dann stammt der Name von der Unternehmensseite, nicht aus der Meldung. "
                    "Er gehört zur Firma, aber nicht unbedingt zu diesem Anlass, und er ist "
                    "so aktuell wie die Website am genannten Tag war.",
                ),
                (
                    "Steht ein Monat hinter dem Namen?",
                    "Dann stammt der Name aus einer anderen Meldung zu derselben Firma, "
                    "nicht aus der Meldung dieser Zeile. Er passt zur Firma, aber nicht "
                    "unbedingt zu diesem Anlass — beim Anruf lohnt die Rückfrage, ob die "
                    "Person dafür die richtige ist.",
                ),
                (
                    "Steht „kein Name im Artikeltext“?",
                    "Dann wurde gesucht und der Artikel nennt niemanden namentlich. Das "
                    "ist bei etwa zwei von drei Meldungen so und kein Fehler — Presse "
                    "berichtet Ereignisse, nicht Zuständigkeiten.",
                ),
                (
                    "Wie lange gespeichert",
                    f"{loeschen.fristen(config_dir)['ansprechpartner']} Tage, danach wird "
                    "der Eintrag automatisch gelöscht. Wenn Sie einen Namen früher gelöscht "
                    "haben wollen, genügt eine kurze Nachricht.",
                ),
                (
                    "Widerspruch",
                    "Widerspricht jemand am Telefon, geben Sie uns Firma und Namen durch. "
                    "Die Person wird sofort gelöscht und nie wieder ermittelt "
                    "(Art. 21 DSGVO verlangt, dass das unverzüglich geschieht).",
                ),
            ],
        ),
        (
            "Beim Anruf sagen (Auskunftspflicht nach Art. 14 DSGVO)",
            [
                (
                    "Textbaustein",
                    "„Bevor wir ins Gespräch gehen, kurz zur Herkunft: Ich habe Ihren Namen "
                    "und Ihre Funktion aus einem öffentlichen Presseartikel über [Anlass "
                    "nennen]. Wir nutzen diese Angabe ausschließlich, um Sie einmal "
                    "geschäftlich anzusprechen. Sie können dem jederzeit widersprechen, dann "
                    "löschen wir die Angabe sofort und melden uns nicht wieder. Auf Wunsch "
                    "nenne ich Ihnen die Quelle und sende Ihnen die Datenschutzhinweise "
                    "schriftlich.“",
                ),
                (
                    "Wichtig",
                    "Diese Pflicht trifft denjenigen, der anruft. Sie ist erfüllt, wenn "
                    "Herkunft, Zweck und Widerspruchsrecht genannt wurden — spätestens bei "
                    "diesem ersten Gespräch.",
                ),
            ],
        ),
    ]


def _mit_herkunft(zeile: sqlite3.Row) -> str:
    """The name, plus where it came from when that is not the article.

    A name from the company's own website is a different kind of statement than
    one from the news item this row is about: it fits the company, not
    necessarily the occasion, and it is as current as the website happens to be.
    Both facts belong in the cell, not in a footnote nobody reads -- whoever
    picks up the phone decides in that second whether to ask for this person.
    """
    name = str(zeile["name"])
    if str(zeile["herkunft"] or "artikel") != "firmenseite":
        return name
    stand = str(zeile["abgerufen_am"] or "")[:10]
    if len(stand) == 10:
        datum = f"{stand[8:10]}.{stand[5:7]}.{stand[:4]}"
        return f"{name} (Firmenwebsite, Stand {datum})"
    return f"{name} (Firmenwebsite)"


def _ansprechpartner(
    conn: sqlite3.Connection, company_id: int | None, finding_id: int | None = None
) -> tuple[str, str]:
    """The contact belonging to THIS finding — never one from another event.

    Queried by finding, never by company: a lookup by company alone attaches the
    CFO named in a July article to a November candidate about a different event,
    together with a source link pointing at the wrong article. A name shown next
    to the wrong story is worse than no name, because the reader has no way to
    notice -- and on the phone they would ask for somebody who has nothing to do
    with the occasion.

    The company-wide fallback existed until 16.08.2026 and did exactly what the
    paragraph above warns against; an external review reproduced it. It is back
    since 13.09.2026 (ADR-0030), but no longer wordless: a name from another
    month carries the month it was named in, so the reader sees the distance
    between the person and the occasion instead of having to guess it.

    Expired contacts are excluded here as well, independently of whether the
    deletion pass has run. A retention period that only holds when a separate
    stage happened to run is not a retention period -- and `scanner report` can
    be called on its own.

    A row with NO deletion date is excluded too, and that is the strict reading
    on purpose. The first version of this filter let `loeschen_ab IS NULL` pass,
    meaning to spare hypothetical legacy rows; the effect was the opposite of a
    retention period, because such a row is never deleted and always shown. With
    a binding retention period, a missing date is a defect, not a licence.

    Two empty strings when nothing is stored — the report stays complete either
    way, and the candidate sheet says why the cell is empty.
    """
    if company_id is None:
        return "", ""
    heute = datetime.now(UTC).date().isoformat()
    zeile = None
    if finding_id is not None:
        zeile = conn.execute(
            """SELECT name, rolle, herkunft, abgerufen_am FROM contacts
               WHERE finding_id = ?
                 AND loeschen_ab IS NOT NULL AND loeschen_ab > ?
               ORDER BY ermittelt_am DESC, id DESC LIMIT 1""",
            (finding_id, heute),
        ).fetchone()
    if zeile is None:
        # Nur Namen aus demselben Abruf-Zeitraum wie der Fund: Der Abruf
        # durchsucht bis zu drei Meldungen je Firma und speichert den Namen bei
        # der, in der er stand -- das ist selten die, die der Bericht anzeigt.
        # Ohne diesen Zweig blieb die Spalte leer, obwohl Namen vorlagen:
        # gemessen am 17.08.2026 mit 53 gespeicherten Namen und 0 in der Datei.
        #
        # Die Einschränkung, die den Befund von Codex verhindert: nur Kontakte,
        # die zu einer Meldung derselben Firma aus DEMSELBEN Erhebungsmonat
        # gehören. Damit kann die im Juli genannte Person nicht mehr neben einem
        # November-Ereignis stehen, während der Normalfall -- mehrere Meldungen
        # zu einem laufenden Vorgang -- weiter funktioniert.
        zeile = conn.execute(
            """SELECT k.name, k.rolle, k.herkunft, k.abgerufen_am FROM contacts k
               JOIN findings f_kontakt ON f_kontakt.id = k.finding_id
               JOIN findings f_anzeige ON f_anzeige.id = ?
               WHERE k.company_id = ?
                 AND k.loeschen_ab IS NOT NULL AND k.loeschen_ab > ?
                 AND SUBSTR(f_kontakt.gefunden_am, 1, 7)
                     = SUBSTR(f_anzeige.gefunden_am, 1, 7)
               ORDER BY k.ermittelt_am DESC, k.id DESC LIMIT 1""",
            (finding_id, company_id, heute),
        ).fetchone()
    if zeile is None:
        # Dritte Stufe, ergänzt am 13.09.2026 mit ADR-0030: irgendein noch
        # gültiger Name derselben Firma, aus einer Meldung eines anderen Monats.
        #
        # Vorher endete die Suche hier, und das war richtig, solange Namen nur
        # auf Abruf und für 30 Tage entstanden. Seit Namen für jede Zeile
        # ermittelt und 180 Tage gehalten werden, ist es falsch: Gemessen an der
        # Datenbank vom 13.09.2026 lagen 72 Namen zu 38 Firmen vor, alle aus
        # Meldungen vom August -- die Mappe zeigte keinen einzigen davon und
        # hätte für dieselben Firmen „kein Name im Artikeltext“ behauptet.
        #
        # Der Einwand, der die Monatsregel begründet hat, bleibt gültig: Eine im
        # Juli genannte Person gehört nicht wortlos neben ein November-Ereignis.
        # Deshalb steht die Herkunft beim Namen, statt ihn wegzulassen -- wer
        # anruft, sieht sofort, dass die Angabe älter ist als der Anlass.
        zeile = conn.execute(
            """SELECT k.name, k.rolle, k.herkunft, k.abgerufen_am,
                      COALESCE(f.seite_alter, f.gefunden_am) AS stand
               FROM contacts k
               LEFT JOIN findings f ON f.id = k.finding_id
               WHERE k.company_id = ?
                 AND k.loeschen_ab IS NOT NULL AND k.loeschen_ab > ?
               ORDER BY k.ermittelt_am DESC, k.id DESC LIMIT 1""",
            (company_id, heute),
        ).fetchone()
        if zeile is not None:
            if str(zeile["herkunft"] or "artikel") == "firmenseite":
                return _mit_herkunft(zeile), str(zeile["rolle"] or "")
            stand = str(zeile["stand"] or "")[:7]
            zusatz = ""
            if len(stand) == 7:
                monat, jahr = stand[5:7], stand[:4]
                zusatz = f" (genannt in einer Meldung vom {monat}/{jahr})"
            return f"{zeile['name']}{zusatz}", str(zeile["rolle"] or "")
    if zeile is None:
        return "", ""
    return _mit_herkunft(zeile), str(zeile["rolle"] or "")


# ------------------------------------------------------------ operating facts


def _tabelle_vorhanden(conn: sqlite3.Connection, name: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
        ).fetchone()
        is not None
    )


def _bereinige_fehlertext(wert: Any, *, max_zeichen: int = 220) -> str:
    """Return a short operator hint without keys, request payloads or line breaks."""
    if wert is None:
        return ""
    text = " ".join(str(wert).split())
    muster = (
        r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]+",
        r"(?i)\b(api[-_ ]?key\s*[:=]\s*)\S+",
        r"\bsk-ant-[A-Za-z0-9_-]+",
    )
    for ausdruck in muster:
        text = re.sub(
            ausdruck,
            lambda match: match.group(1) + "[ENTFERNT]" if match.lastindex else "[ENTFERNT]",
            text,
        )
    if len(text) > max_zeichen:
        return text[: max_zeichen - 1].rstrip() + "…"
    return text


def _versuch_status_fuer_fehler(fehler: Exception) -> str:
    """Use adapter metadata when available; otherwise leave a resume-able error."""
    retryable = getattr(fehler, "retryable", None)
    if isinstance(retryable, bool):
        return "retryable_error" if retryable else "permanent_error"
    status_code = getattr(fehler, "status_code", None)
    if status_code == 429 or isinstance(status_code, int) and status_code >= 500:
        return "retryable_error"
    name = type(fehler).__name__.lower()
    if any(wort in name for wort in ("budget", "konfiguration", "schluessel", "auth")):
        return "permanent_error"
    return "retryable_error"


def _protokolliere_item_versuch(
    conn: sqlite3.Connection,
    *,
    run_id: int,
    assessment_id: int,
    status: str,
    gestartet_am: str,
    fehler: Exception | None = None,
) -> None:
    """Append one report item attempt when schema v6 is present."""
    if not _tabelle_vorhanden(conn, "item_attempts"):
        return
    versuch = conn.execute(
        """SELECT COALESCE(MAX(versuch), 0) + 1
           FROM item_attempts
           WHERE run_id = ? AND stufe = 'report'
                 AND object_type = 'assessment' AND object_id = ?""",
        (run_id, assessment_id),
    ).fetchone()[0]
    fehlermeldung = None
    if fehler is not None:
        fehlermeldung = "Gesprächsaufhänger konnte nicht erzeugt werden."
        status_code = getattr(fehler, "status_code", None)
        if isinstance(status_code, int):
            fehlermeldung += f" HTTP {status_code}."
    fehlerklasse = str(getattr(fehler, "fehlerklasse", type(fehler).__name__)) if fehler else None
    conn.execute(
        """INSERT INTO item_attempts
           (run_id, stufe, object_type, object_id, versuch, status,
            fehlerklasse, fehlermeldung, gestartet_am, beendet_am)
           VALUES (?, 'report', 'assessment', ?, ?, ?, ?, ?, ?, ?)""",
        (
            run_id,
            assessment_id,
            versuch,
            status,
            fehlerklasse,
            fehlermeldung,
            gestartet_am,
            datetime.now(UTC).isoformat(timespec="seconds"),
        ),
    )
    conn.commit()


def _stillgelegte_quellen(config_dir: Path | None) -> set[str]:
    """Source ids the current configuration provably does NOT fetch any more.

    Deliberately a list of the silenced, not a list of the reachable: a source
    with attempt rows but no config entry stays visible. Not knowing whether we
    still call it is not the same as knowing we do not, and a source that drops
    out of the figures unnoticed is the failure mode this report exists to
    prevent. Only two cases are provable from config -- `aktiv: false`, and a
    web_search source while the web search is off.

    Why this exists (12.08.2026): a source is only evidence about today's run if
    today's run still calls it. familienunternehmen.de carried a
    retryable_error from 08.08. and sits on `modus: web_search`, but the web
    search was switched off in config/lauf.yaml on 09.08. Its attempt row was
    therefore frozen at "failed" forever, and every future workbook opened with
    "ACHTUNG: Dieser Lauf war unvollständig" over a run that had no gap at all.
    A stale verdict about a source nobody queries is not a lack in the report.
    """
    try:
        domains_cfg = lade_yaml("domains.yaml", config_dir)
        lauf_cfg = lade_yaml("lauf.yaml", config_dir)
    except (KonfigurationsFehler, OSError, ValueError):
        # Deliberately non-fatal: the health figures describe the run, they are
        # not the run. Without config nothing is suppressed, which is the old
        # behaviour and errs towards showing more, not less.
        return set()

    websuche_aktiv = bool((lauf_cfg.get("websuche") or {}).get("aktiv", False))
    stillgelegt: set[str] = set()
    for eintrag in domains_cfg.get("domains", []):
        abgeschaltet = not eintrag.get("aktiv", True)
        websuche_tot = str(eintrag.get("modus")) == "web_search" and not websuche_aktiv
        if not (abgeschaltet or websuche_tot):
            continue
        source_id = str(eintrag.get("id") or eintrag.get("domain") or "").strip()
        if source_id:
            stillgelegt.add(source_id)
    return stillgelegt


def _offene_einheiten(conn: sqlite3.Connection, run_id: int) -> int:
    """How many single findings this run could not process.

    Counted separately from stage failures because the two mean very different
    things to a reader: a stage that died leaves an unknown gap, while a
    handful of unusable model answers leaves a countable one. Only the newest
    attempt per finding counts -- a finding that failed once and succeeded on
    retry is not open.

    Die Stufe `enrich` bleibt aussen vor (ADR-0030). Sie scheitert an einer
    Meldung, die vollständig bewertet ist und im Blatt steht — es fehlt nur ein
    Name. Würde sie mitgezählt, meldete der Banner „Meldungen konnten nicht
    bewertet werden“ für Zeilen, die der Leser vor sich sieht; gemessen an einem
    Lauf mit zwölf Kandidaten stand dort „13 von 12“.
    """
    if not _tabelle_vorhanden(conn, "item_attempts"):
        return 0
    zeile = conn.execute(
        """SELECT COUNT(*) FROM item_attempts ia
           WHERE ia.run_id = ?
             AND ia.stufe <> 'enrich'
             AND ia.status IN ('permanent_error', 'retryable_error')
             AND ia.id = (SELECT MAX(neu.id) FROM item_attempts neu
                          WHERE neu.object_type = ia.object_type
                            AND neu.object_id = ia.object_id
                            AND neu.stufe = ia.stufe)""",
        (run_id,),
    ).fetchone()
    return int(zeile[0]) if zeile else 0


def _quellenstatus(
    conn: sqlite3.Connection, config_dir: Path | None = None
) -> tuple[dict[str, int], tuple[str, ...], list[str]]:
    """Source health across ALL runs, not just the reporting run (ADR-0020).

    The report's content is cross-run: it shows every finding ever collected,
    scored and ranked. Describing that content with figures scoped to the id of
    the run that merely rendered the workbook produced a sheet of zeros -- a
    report claiming "Quellen erfolgreich: 0" above seven sources' worth of
    findings. The newest attempt per source is the answer to the question the
    sheet actually asks: does this source still work?

    Sources the current configuration provably no longer fetches are left out
    entirely -- see _stillgelegte_quellen for why.
    """
    zaehler = {
        "success": 0,
        "empty": 0,
        "failed": 0,
        "quarantined": 0,
        "not_observed": 0,
    }
    if not _tabelle_vorhanden(conn, "source_attempts"):
        return zaehler, (), []

    stillgelegt = _stillgelegte_quellen(config_dir)

    versuche = conn.execute(
        """SELECT source_id, task_id, status, fehlerklasse
           FROM source_attempts sa
           WHERE id = (
               SELECT MAX(neu.id) FROM source_attempts neu
               WHERE neu.source_id = sa.source_id
                 AND COALESCE(neu.task_id, '') = COALESCE(sa.task_id, '')
           )
           ORDER BY source_id, COALESCE(task_id, '')"""
    ).fetchall()
    prioritaet = {
        "quarantined": 5,
        "permanent_error": 4,
        "retryable_error": 3,
        "running": 2,
        "success": 1,
        "empty": 0,
        "skipped": -1,
    }
    pro_quelle: dict[str, sqlite3.Row] = {}
    for versuch in versuche:
        source_id = str(versuch["source_id"])
        if source_id in stillgelegt:
            continue
        bisher = pro_quelle.get(source_id)
        if bisher is None or prioritaet.get(str(versuch["status"]), 2) > prioritaet.get(
            str(bisher["status"]), 2
        ):
            pro_quelle[source_id] = versuch

    fehlende: list[str] = []
    ursachen: list[str] = []
    for source_id, versuch in pro_quelle.items():
        status = str(versuch["status"])
        if status == "success":
            zaehler["success"] += 1
        elif status == "empty":
            zaehler["empty"] += 1
        elif status == "quarantined":
            zaehler["quarantined"] += 1
            fehlende.append(f"{source_id} (quarantined)")
        elif status in {"retryable_error", "permanent_error"}:
            zaehler["failed"] += 1
            fehlende.append(f"{source_id} ({status})")
        elif status == "skipped" and versuch["fehlerklasse"] == "batch_not_observed":
            zaehler["not_observed"] += 1
        if status in VERSUCH_FEHLERSTATUS:
            grund = _bereinige_fehlertext(versuch["fehlerklasse"] or status)
            ursachen.append(f"{source_id}: {grund}")
    return zaehler, tuple(fehlende), ursachen


def _stufenstatus(conn: sqlite3.Connection, run_id: int) -> tuple[tuple[str, ...], list[str]]:
    if not _tabelle_vorhanden(conn, "stage_attempts"):
        return (), []
    versuche = conn.execute(
        """SELECT stufe, status, fehlerklasse
           FROM stage_attempts sa
           WHERE run_id = ? AND id = (
               SELECT MAX(neu.id) FROM stage_attempts neu
               WHERE neu.run_id = sa.run_id AND neu.stufe = sa.stufe
           )
           ORDER BY CASE stufe
               WHEN 'collect' THEN 1 WHEN 'identify' THEN 2 WHEN 'anhaeufung' THEN 3
               WHEN 'rules' THEN 4 WHEN 'classify' THEN 5 WHEN 'report' THEN 6
               ELSE 99 END, stufe""",
        (run_id,),
    ).fetchall()
    statuszeilen = tuple(f"{zeile['stufe']}: {zeile['status']}" for zeile in versuche)
    ursachen = [
        f"{zeile['stufe']}: " + _bereinige_fehlertext(zeile["fehlerklasse"] or zeile["status"])
        for zeile in versuche
        if zeile["status"] in VERSUCH_FEHLERSTATUS
    ]
    return statuszeilen, ursachen


def _betriebsstatus(
    conn: sqlite3.Connection,
    run_id: int,
    lokale_fehler: Sequence[str],
    config_dir: Path | None = None,
) -> Betriebsstatus:
    run_zeile = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if run_zeile is None:
        raise ValueError(f"Lauf {run_id} ist nicht in der Datenbank vorhanden.")
    run_spalten = set(run_zeile.keys())
    status = (
        str(run_zeile["status"])
        if "status" in run_spalten
        else ("failed" if run_zeile["abbruchgrund"] else "running")
    )
    quellen_zaehler, fehlende_quellen, quellen_ursachen = _quellenstatus(conn, config_dir)
    stufenstatus, stufen_ursachen = _stufenstatus(conn, run_id)
    offene_einheiten = _offene_einheiten(conn, run_id)
    hat_teilfehler = bool(
        run_zeile["abbruchgrund"]
        or lokale_fehler
        or quellen_zaehler["failed"]
        or quellen_zaehler["quarantined"]
        or stufen_ursachen
    )
    if status != "failed":
        status = "partial" if hat_teilfehler else "completed"

    # All cross-run from here: the workbook shows every finding, so its figures
    # must count every finding.
    unbekannte_firmen = int(
        conn.execute("SELECT COUNT(*) FROM findings WHERE company_id IS NULL").fetchone()[0]
    )
    funde_gesamt = int(conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0])
    kosten_gesamt = float(
        conn.execute("SELECT COALESCE(SUM(kosten_usd), 0.0) FROM runs").fetchone()[0]
    )
    beleg = conn.execute(
        """SELECT COUNT(*) AS gesamt,
                  COALESCE(SUM(CASE WHEN belegzitat_geprueft = 1
                                      AND trim(COALESCE(belegzitat, '')) <> ''
                                    THEN 1 ELSE 0 END), 0) AS belegt
           FROM assessments a
           WHERE stufe IN ('classify', 'escalate')
             AND id = (SELECT MAX(neu.id) FROM assessments neu
                       WHERE neu.finding_id = a.finding_id
                         AND neu.stufe IN ('classify', 'escalate'))"""
    ).fetchone()
    belegquote = "nicht messbar (keine inhaltlichen Bewertungen vorhanden)"
    if beleg["gesamt"]:
        quote = 100 * int(beleg["belegt"]) / int(beleg["gesamt"])
        belegquote = f"{beleg['belegt']}/{beleg['gesamt']} ({quote:.1f} %)"

    # Never a zero when the value is simply unknown: a report that shows "0"
    # for something it did not measure is the same lie in a different shape.
    #
    # The span is the PUBLICATION dates of the evaluated articles, not the days
    # on which collection happened. Corrected 12.08.2026: the line used to read
    # MIN/MAX(gefunden_am) and therefore announced "08.08. bis 12.08." for a
    # database holding articles back to 09.06. -- a reader would conclude four
    # days had been searched instead of sixty-four. The collection dates say
    # when the machine ran; the customer asks which period was covered.
    #
    # seite_alter is free text from the source and holds relative strings like
    # "3 weeks ago" alongside real dates, so only ISO-shaped values count.
    spanne = conn.execute(
        """SELECT MIN(SUBSTR(seite_alter, 1, 10)), MAX(SUBSTR(seite_alter, 1, 10))
           FROM findings
           WHERE seite_alter GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]*'"""
    ).fetchone()
    if spanne is None or spanne[0] is None:
        # Fallback: without a single parseable publication date the collection
        # dates are all that is left, and they are labelled as such.
        ersatz = conn.execute(
            "SELECT MIN(gefunden_am), MAX(gefunden_am) FROM findings WHERE gefunden_am IS NOT NULL"
        ).fetchone()
        if ersatz is None or ersatz[0] is None:
            zeitraum = "nicht ermittelbar (keine Funde mit Datum gespeichert)"
        else:
            zeitraum = (
                f"{str(ersatz[0])[:10]} bis {str(ersatz[1])[:10]} (Abrufdatum, "
                "keine Veröffentlichungsdaten gespeichert)"
            )
    else:
        zeitraum = f"{str(spanne[0])[:10]} bis {str(spanne[1])[:10]}"

    letzter_vollstaendiger_lauf = "noch keiner"
    if "status" in run_spalten:
        letzter = conn.execute(
            """SELECT beendet_am FROM runs
               WHERE status = 'completed' AND beendet_am IS NOT NULL
               ORDER BY beendet_am DESC, id DESC LIMIT 1"""
        ).fetchone()
        if letzter is not None:
            letzter_vollstaendiger_lauf = str(letzter[0])

    ursachen = [
        _bereinige_fehlertext(run_zeile["abbruchgrund"]),
        *(_bereinige_fehlertext(fehler) for fehler in lokale_fehler),
        *quellen_ursachen,
        *stufen_ursachen,
    ]
    hinweis = next((ursache for ursache in ursachen if ursache), "")
    if status in {"partial", "failed"} and not hinweis:
        hinweis = "Mindestens ein Verarbeitungsschritt war nicht vollständig."

    return Betriebsstatus(
        run_status=status,
        gestartet_am=str(run_zeile["gestartet_am"] or "unbekannt"),
        beendet_am=str(run_zeile["beendet_am"] or "noch nicht beendet"),
        stufenstatus=stufenstatus,
        hinweis=hinweis,
        kosten_gesamt_usd=kosten_gesamt,
        quellen_zaehler=quellen_zaehler,
        fehlende_quellen=fehlende_quellen,
        unbekannte_firmen=unbekannte_firmen,
        funde_gesamt=funde_gesamt,
        belegquote=belegquote,
        zeitraum=zeitraum,
        letzter_vollstaendiger_lauf=letzter_vollstaendiger_lauf,
        offene_einheiten=offene_einheiten,
    )


# --------------------------------------------------------- conversation starter


def erzeuge_aufhaenger(
    adapter: ClaudeCaller,
    vorlage: Template,
    *,
    firma_name: str,
    kategorie: str | None,
    begruendung: str | None,
    belegzitat: str | None,
    quelle_url: str,
    quelle_domain: str,
    gefunden_am: str | None,
) -> str:
    """One Claude call per candidate, role 'aufhaenger' (ADR-0008). Plain
    text, no forced JSON schema: the prompt already forbids salutation and
    closing by instruction, and there is no second field to validate against
    a schema for.

    The sole call site remains scanner.claude.ClaudeAdapter — CLAUDE.md
    project rule 1, "kein zweiter Aufrufort im ganzen Projekt".
    """
    prompt = vorlage.render(
        firma_name=firma_name,
        kategorie=kategorie or "unbekannt",
        begruendung=begruendung or "",
        belegzitat=belegzitat or "",
        quelle_url=quelle_url,
        quelle_domain=quelle_domain,
        gefunden_am=gefunden_am or "",
    )
    antwort = adapter.call("aufhaenger", prompt)
    for block in getattr(antwort, "content", []):
        if getattr(block, "type", None) == "text":
            return block.text.strip()
    return ""


def _hole_oder_erzeuge_aufhaenger(
    conn: sqlite3.Connection,
    adapter: ClaudeCaller,
    vorlage: Template,
    *,
    assessment_id: int,
    prompt_version: str,
    modell: str,
    run_id: int,
    firma_name: str,
    kategorie: str | None,
    begruendung: str | None,
    belegzitat: str | None,
    quelle_url: str,
    quelle_domain: str,
    gefunden_am: str | None,
) -> str:
    """Reuse generated wording for the same judgement and prompt version."""
    zeile = conn.execute(
        """SELECT text FROM generated_texts
           WHERE assessment_id = ? AND art = 'aufhaenger' AND prompt_version = ?""",
        (assessment_id, prompt_version),
    ).fetchone()
    if zeile is not None:
        return str(zeile["text"])

    text = erzeuge_aufhaenger(
        adapter,
        vorlage,
        firma_name=firma_name,
        kategorie=kategorie,
        begruendung=begruendung,
        belegzitat=belegzitat,
        quelle_url=quelle_url,
        quelle_domain=quelle_domain,
        gefunden_am=gefunden_am,
    )
    conn.execute(
        """INSERT INTO generated_texts
           (assessment_id, art, prompt_version, modell, text, erstellt_am, run_id)
           VALUES (?, 'aufhaenger', ?, ?, ?, ?, ?)""",
        (
            assessment_id,
            prompt_version,
            modell,
            text,
            datetime.now(UTC).isoformat(timespec="seconds"),
            run_id,
        ),
    )
    conn.commit()
    return text


# --------------------------------------------------------------- sheet writers


def _formatiere_kopfzeile(
    ws: Worksheet,
    spaltenzahl: int,
    *,
    spaltenbreiten: Sequence[float],
    tab_farbe: str,
    zeilenhoehe: float = 42,
    kopfzeile: int = 1,
) -> None:
    """Give every output sheet the same readable, formula-free structure."""
    kopf_fuellung = PatternFill("solid", fgColor=FARBE_DUNKELBLAU)
    kopf_linie = Border(bottom=Side(style="medium", color=FARBE_MITTELBLAU))
    for zelle in ws[kopfzeile]:
        zelle.font = Font(name="Aptos", size=10, bold=True, color=FARBE_WEISS)
        zelle.fill = kopf_fuellung
        zelle.border = kopf_linie
        zelle.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[kopfzeile].height = 30

    zebra = PatternFill("solid", fgColor=FARBE_ZEBRA)
    for zeilennummer, zeile in enumerate(ws.iter_rows(min_row=kopfzeile + 1), start=kopfzeile + 1):
        ws.row_dimensions[zeilennummer].height = zeilenhoehe
        for zelle in zeile:
            zelle.font = Font(name="Aptos", size=10, color="1F1F1F")
            zelle.alignment = Alignment(vertical="top", wrap_text=True)
            if zeilennummer % 2 == 0:
                zelle.fill = zebra

    for index, breite in enumerate(spaltenbreiten, start=1):
        ws.column_dimensions[get_column_letter(index)].width = breite

    ws.freeze_panes = f"A{kopfzeile + 1}"
    letzte_spalte = get_column_letter(spaltenzahl)
    ws.auto_filter.ref = f"A{kopfzeile}:{letzte_spalte}{max(ws.max_row, kopfzeile)}"
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 85
    ws.sheet_properties.tabColor = tab_farbe
    ws.print_title_rows = f"{kopfzeile}:{kopfzeile}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)


def _quelle_als_link(zelle: Any) -> None:
    """Turn an already-safe HTTP(S) source value into a clickable link."""
    if isinstance(zelle.value, str) and zelle.value.startswith(("https://", "http://")):
        zelle.hyperlink = zelle.value
        zelle.font = Font(name="Aptos", size=10, color="0563C1", underline="single")


def _excel_sicher(wert: Any) -> Any:
    """Prevent untrusted text from becoming an executable spreadsheet formula."""
    if isinstance(wert, str) and wert.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + wert
    return wert


def _schreibe_warnbanner(ws: Worksheet, text: str, spaltenzahl: int) -> None:
    ws.append([_excel_sicher(text)])
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=spaltenzahl)
    zelle = ws.cell(1, 1)
    zelle.fill = PatternFill("solid", fgColor=FARBE_ROT)
    zelle.font = Font(name="Aptos", size=12, bold=True, color=FARBE_WEISS)
    zelle.alignment = Alignment(vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 34


def _schreibe_kandidaten_blatt(
    ws: Worksheet, kandidaten: list[KandidatZeile], *, teilergebnis: bool
) -> None:
    if teilergebnis:
        _schreibe_warnbanner(
            ws,
            "TEILERGEBNIS – mindestens ein Teil des Laufs war nicht vollständig.",
            len(KANDIDATEN_HEADER),
        )
    ws.append(KANDIDATEN_HEADER)
    for kandidat in kandidaten:
        ws.append(tuple(_excel_sicher(wert) for wert in kandidat.als_zeile()))
    _formatiere_kopfzeile(
        ws,
        len(KANDIDATEN_HEADER),
        spaltenbreiten=KANDIDATEN_BREITEN,
        tab_farbe=FARBE_MITTELBLAU,
        zeilenhoehe=66,
        kopfzeile=2 if teilergebnis else 1,
    )
    score_fuellung = PatternFill("solid", fgColor=FARBE_GRUEN)
    notiz_fuellung = PatternFill("solid", fgColor=FARBE_NOTIZ)
    sensibel_fuellung = PatternFill("solid", fgColor=FARBE_SENSIBEL)
    erste_datenzeile = 3 if teilergebnis else 2
    # Column positions are derived from the header, not hard-coded. Adding
    # "Erfüllte Merkmale" in 2026-08 shifted every later column by one and
    # silently moved the link and highlight formatting onto the wrong cells --
    # the kind of break that looks fine until someone reads the sheet.
    spalte_von = {name: i for i, name in enumerate(KANDIDATEN_HEADER, start=1)}
    zahl_spalten = [spalte_von[n] for n in ("Score", "Passung", "Signalstärke", "Dringlichkeit")]
    for zeile in range(erste_datenzeile, ws.max_row + 1):
        for spalte in zahl_spalten:
            ws.cell(zeile, spalte).number_format = "0.000"
            ws.cell(zeile, spalte).fill = score_fuellung
            ws.cell(zeile, spalte).alignment = Alignment(horizontal="right", vertical="top")
        _quelle_als_link(ws.cell(zeile, spalte_von["Quell-Link"]))
        ws.cell(zeile, spalte_von["Notiz"]).fill = notiz_fuellung
        sensibel_zelle = ws.cell(zeile, spalte_von["sensibel"])
        if sensibel_zelle.value == "ja":
            sensibel_zelle.fill = sensibel_fuellung


# Findings whose content verdict changed between two judgements. `assessments`
# is append-only (CLAUDE.md rule 3), so the history is already there -- it was
# just never surfaced. Added 2026-08-09 on the operator's request: "ich will
# immer sehen ... was sich geändert hat, damit man das immer prüfen kann".
_AENDERUNGEN_SQL = """
WITH urteile AS (
    SELECT a.finding_id, a.id, a.ergebnis, a.kategorie, a.prompt_version, a.bewertet_am,
           a.modell,
           ROW_NUMBER() OVER (PARTITION BY a.finding_id ORDER BY a.id DESC) AS rang
    FROM assessments a
    WHERE a.stufe IN ('classify', 'escalate')
)
SELECT neu.finding_id,
       COALESCE(c.name, '(Firma unbekannt)') AS firma,
       alt.ergebnis AS vorher, alt.kategorie AS vorher_kategorie,
       neu.ergebnis AS nachher, neu.kategorie AS nachher_kategorie,
       neu.bewertet_am, neu.modell,
       CASE WHEN alt.prompt_version <> neu.prompt_version
            THEN 'geänderter Prüfauftrag (' || alt.prompt_version || ' → ' || neu.prompt_version
                 || ')'
            ELSE 'erneute Bewertung mit demselben Prüfauftrag' END AS ursache
FROM urteile neu
JOIN urteile alt ON alt.finding_id = neu.finding_id AND alt.rang = 2
LEFT JOIN findings f ON f.id = neu.finding_id
LEFT JOIN companies c ON c.id = f.company_id
WHERE neu.rang = 1
  AND (alt.ergebnis <> neu.ergebnis
       OR COALESCE(alt.kategorie, '') <> COALESCE(neu.kategorie, ''))
ORDER BY neu.finding_id
"""

AENDERUNGEN_HEADER = [
    "Nr.",
    "Unternehmen",
    "Besser oder schlechter?",
    "Wo steht der Fall jetzt?",
    "Was hat sich geändert?",
    "Warum",
    "Wann",
]

# How far each verdict is from the customer criterion, on one scale. Only the
# ORDER matters here, not the numbers -- they answer the one question the sheet
# could not answer before: is this company now closer to what we are looking
# for, or further away?
_URTEIL_RANG = {
    "zielsignal": 3,
    "unsicher": 2,
    "kein_zielsignal": 1,
    "zurueckgestellt": 0,
}


def _sammle_aenderungen(conn: sqlite3.Connection) -> list[tuple[Any, ...]]:
    """Every finding whose verdict differs from its previous one, in sentences.

    The first version of this sheet put the four raw values in four columns,
    which produced rows reading "kein_zielsignal → kein_zielsignal" whenever
    only the category had moved -- visibly a change, apparently nothing
    changed -- a row that reports a change while showing none reads as a
    defect, and it gives the reader nothing to act on.

    So each row now states what moved, in words, and only the parts that
    actually moved. The prompt checksum that caused it is a fact about our
    build process, not about the customer's lead, and is dropped.
    """
    zeilen: list[tuple[Any, ...]] = []
    for row in conn.execute(_AENDERUNGEN_SQL):
        aenderungen: list[str] = []
        if row["vorher"] != row["nachher"]:
            vorher = excel.klartext(row["vorher"], URTEIL_KLARTEXT) or "noch nicht bewertet"
            nachher = excel.klartext(row["nachher"], URTEIL_KLARTEXT) or "noch nicht bewertet"
            aenderungen.append(f"Bewertung: „{vorher}“ wurde zu „{nachher}“")
        if (row["vorher_kategorie"] or "") != (row["nachher_kategorie"] or ""):
            vorher_k = (
                excel.klartext(row["vorher_kategorie"], excel.KATEGORIE_KLARTEXT)
                or "keine Einordnung"
            )
            nachher_k = (
                excel.klartext(row["nachher_kategorie"], excel.KATEGORIE_KLARTEXT)
                or "keine Einordnung"
            )
            aenderungen.append(f"Art des Signals: „{vorher_k}“ wurde zu „{nachher_k}“")

        ursache = (
            "Der Prüfauftrag an die KI wurde überarbeitet, deshalb wurde der Fall neu bewertet."
            if "geänderter Prüfauftrag" in str(row["ursache"])
            else "Derselbe Fall wurde erneut geprüft und dabei anders eingeschätzt."
        )

        # Die beiden Rangspalten sagen, in welche RICHTUNG sich ein Fall bewegt
        # hat. Ohne sie ist das Blatt eine Liste von Veränderungen, bei der
        # niemand erkennen kann, ob ein Fall dem Kriterium näher gekommen ist
        # oder sich davon entfernt hat — und ohne den vorherigen Stand im Kopf
        # ist genau das die Frage, die man an dieses Blatt stellt.
        vorher_rang = _URTEIL_RANG.get(str(row["vorher"] or ""), 0)
        nachher_rang = _URTEIL_RANG.get(str(row["nachher"] or ""), 0)
        if nachher_rang > vorher_rang:
            richtung = "▲ näher am Kriterium"
        elif nachher_rang < vorher_rang:
            richtung = "▼ weiter weg"
        else:
            # Not "=" -- a cell starting with it is escaped as a formula and
            # reaches the reader as "'= gleich nah".
            richtung = "gleich nah, nur anders eingeordnet"

        aktuell = excel.klartext(row["nachher"], URTEIL_KLARTEXT) or "noch nicht bewertet"
        stand = (
            f"{aktuell}. Der Fall steht damit in der Kandidatenliste unter Nr. {row['finding_id']}."
            if str(row["nachher"]) in _BEWERTETE_ERGEBNISSE
            else f"{aktuell}. Der Fall steht nicht in der Kandidatenliste."
        )

        zeilen.append(
            (
                row["finding_id"],
                row["firma"],
                richtung,
                stand,
                " · ".join(aenderungen),
                ursache,
                (row["bewertet_am"] or "")[:10],
            )
        )
    return zeilen


def _schreibe_legende_blatt(
    ws: Worksheet,
    *,
    heute: date,
    run_id: int,
    anzahl_kandidaten: int,
    anzahl_ausgeschlossen: int,
    anzahl_zurueckgestellt: int,
    teilergebnis: bool,
) -> None:
    """UNUSED — the workbook's Legende sheet is written by excel.schreibe_legende().

    Kept only because its wording is the source the active version was derived
    from. **Editing this function changes nothing in the output.** That cost
    real time on 12.08.2026: the Art. 14 contact section was written here,
    the report was regenerated, and the sheet came out unchanged. Same trap as
    the two column lists (report.KANDIDATEN_HEADER, dead; excel.KANDIDATEN_SPALTEN,
    live). If you are here to change what a reader sees, go to scanner/excel.py.

    Added 2026-08-09 after the operator's verdict on the previous version:
    "kein Legende, keine Ahnung was was heisst". Every other sheet assumes the
    reader knows what "Passung 0,685" means; nothing said so anywhere.
    """
    titel_schrift = Font(size=14, bold=True, color="FFFFFF")
    abschnitt_schrift = Font(size=11, bold=True)

    ws.append(["Wochenbericht Transformationssignale — Legende und Lesehilfe"])
    ws["A1"].font = titel_schrift
    ws["A1"].fill = PatternFill("solid", fgColor=FARBE_DUNKELBLAU)
    ws.row_dimensions[1].height = 26

    ws.append([])
    ws.append(["Bericht vom", heute.isoformat(), "Lauf-Nummer", run_id])
    ws.append(
        [
            "Inhalt",
            f"{anzahl_kandidaten} Kandidaten · {anzahl_ausgeschlossen} ausgeschlossen · "
            f"{anzahl_zurueckgestellt} zurückgestellt",
        ]
    )
    if teilergebnis:
        ws.append(
            [
                "ACHTUNG",
                "Teilergebnis — mindestens ein Teil des Laufs war unvollständig. "
                "Details im Blatt 'Messung' unter Betriebsstatus.",
            ]
        )
        ws.cell(ws.max_row, 1).fill = PatternFill("solid", fgColor=FARBE_SENSIBEL)

    ws.append([])
    ws.append(["Die fünf Inhalts-Blätter"])
    ws.cell(ws.max_row, 1).font = abschnitt_schrift
    for name, zweck in (
        ("Kandidaten", "Fälle, die das inhaltliche Kriterium erfüllt haben. Nach Score sortiert."),
        (
            "Ausgeschlossen",
            "Fälle, die an einer harten Regel gescheitert sind — mit Grund im Klartext. "
            "Sie bleiben sichtbar, damit nachvollziehbar ist, was herausfiel.",
        ),
        (
            "Zurückgestellt",
            "Fälle, bei denen das angegebene Belegzitat nicht im gespeicherten Artikeltext "
            "gefunden wurde. Das ist eine Sicherung gegen erfundene Zitate, kein Urteil.",
        ),
        (
            "Veränderungen",
            "Jeder Fall, dessen Urteil sich gegenüber der vorherigen Bewertung geändert hat "
            "— mit Grund. Urteile werden nie überschrieben, nur ergänzt.",
        ),
        (
            BLATT_QUELLEN,
            "Alle durchsuchten Quellen mit Ertrag — auch die ohne Treffer.",
        ),
        (BLATT_LEGENDE, "Jede Spalte erklärt, und wie die Priorität entsteht."),
        (BLATT_TECHNIK, "Kennzahlen des Laufs: Kosten, Quellen, Modelle, Betriebsstatus."),
    ):
        ws.append([name, zweck])

    ws.append([])
    ws.append(["Die Spalten im Blatt 'Kandidaten'"])
    ws.cell(ws.max_row, 1).font = abschnitt_schrift
    for name, erklaerung in (
        ("Nr.", "Laufende Nummer des Falls. Damit wird er in 'entscheiden' angesprochen."),
        ("neu", "ja = dieses Unternehmen stand noch nie in einem Bericht."),
        ("Kategorie", "ANBAHNUNG (steht bevor) · ERFOLG (abgeschlossen) · KRISE (gescheitert)."),
        ("Anlass", "Das öffentliche Ereignis: Führungswechsel, Fusion, Reorganisation, …"),
        (
            "Score",
            "Gesamtrang zwischen 0 und 1: 40 % Passung, 30 % Signalstärke, 30 % Dringlichkeit. "
            "ACHTUNG: Die Gewichte sind gesetzt, nicht gemessen — siehe Blatt 'Messung'.",
        ),
        (
            "Passung",
            "Wie gut das Unternehmen zur Zielgruppe passt: Größe, Hauptsitz, "
            "Eigentümerstruktur, Branche, HR-Funktion, Coaching-Offenheit. "
            "0,5 bedeutet: dazu ist nichts bekannt.",
        ),
        ("Signalstärke", "Wie sicher sich das Modell bei seinem Urteil war (0 bis 1)."),
        (
            "Dringlichkeit",
            "Aus Kategorie, Alter der Meldung und Art des Anlasses. Frühe Anlässe wie ein "
            "Führungswechsel zählen voll, eine Stellenanzeige als Spätsignal nur zu 60 %.",
        ),
        (
            "Erfüllte Merkmale",
            "Welche der fünf Bestandteile einer Veränderungsbotschaft im Text vorkommen "
            "(Armenakis 1993). NUR Diskrepanz bedeutet: reine Restrukturierung, kein Zielsignal.",
        ),
        ("Begründung", "Die Begründung des Modells in eigenen Worten."),
        (
            "Belegzitat",
            "Wörtlicher Satz aus dem Artikel. Er wurde maschinell im Originaltext "
            "wiedergefunden — sonst stünde der Fall unter 'Zurückgestellt'.",
        ),
        ("Gesprächsaufhänger", "Formulierungsvorschlag. KEINE rechtliche Freigabe für Kontakt."),
        ("sensibel", "ja = besondere Vorsicht, etwa laufendes Insolvenzverfahren bei einer Krise."),
        ("Reviewstatus", "Ihre Entscheidung: freigegeben, abgelehnt, zurückgestellt."),
        ("Notiz", "Freie Spalte für Sie. Wird beim nächsten Lauf nicht überschrieben."),
    ):
        ws.append([name, erklaerung])

    ws.append([])
    ws.append(["Was dieser Bericht NICHT ist"])
    ws.cell(ws.max_row, 1).font = abschnitt_schrift
    for satz in (
        "Keine Rechtsfreigabe für eine Kontaktaufnahme. Für einen B2B-Anruf gilt § 7 Abs. 2 Nr. 1 "
        "UWG; die Einzelfallprüfung bleibt beim Menschen.",
        "Keine vollständige Marktabdeckung. Gesucht wird auf einer geprüften Liste deutscher "
        "Quellen; was dort nicht erscheint, findet dieser Bericht nicht.",
        "Keine geeichte Rangfolge. Die Gewichte sind gesetzt und werden erst nach 30 bis 50 "
        "bewerteten Fällen an echten Ergebnissen ausgerichtet.",
    ):
        ws.append(["", satz])

    ws.column_dimensions["A"].width = 24
    ws.column_dimensions["B"].width = 104
    ws.column_dimensions["C"].width = 16
    ws.column_dimensions["D"].width = 12
    for zeile in ws.iter_rows(min_row=1, max_row=ws.max_row):
        for zelle in zeile:
            if zelle.column == 2:
                zelle.alignment = Alignment(wrap_text=True, vertical="top")
    ws.sheet_properties.tabColor = FARBE_DUNKELBLAU


def _schreibe_einfaches_blatt(
    ws: Worksheet,
    header: list[str],
    zeilen: list[tuple[Any, ...]],
    *,
    spaltenbreiten: Sequence[float],
    tab_farbe: str,
    link_spalte: int | None = None,
) -> None:
    ws.append(header)
    for zeile in zeilen:
        ws.append(tuple(_excel_sicher(wert) for wert in zeile))
    _formatiere_kopfzeile(
        ws,
        len(header),
        spaltenbreiten=spaltenbreiten,
        tab_farbe=tab_farbe,
        zeilenhoehe=54,
    )
    if link_spalte is not None:
        for zeile in range(2, ws.max_row + 1):
            _quelle_als_link(ws.cell(zeile, link_spalte))


def _schreibe_messung_blatt(
    ws: Worksheet,
    *,
    conn: sqlite3.Connection,
    run_id: int,
    scoring_cfg: dict[str, Any],
    modelle_cfg: dict[str, Any],
    aufhaenger_pruefsumme: str,
    bewertungs_modelle: set[str],
    bewertungs_pruefsummen: set[str],
    heute: date,
    betriebsstatus: Betriebsstatus,
) -> None:
    """Everything ADR-0014 point 4 asks for: prompt checksum, model, run
    date, cost, and — because config/scoring.yaml still says
    `geeicht: false` — an explicit statement that the score weights are set,
    not measured (ADR-0012 point 4)."""
    aufhaenger_rolle = modelle_cfg.get("rollen", {}).get("aufhaenger", {})
    aufhaenger_modell = aufhaenger_rolle.get("modell", "unbekannt")

    teilergebnis = betriebsstatus.run_status in {"partial", "failed"}
    warnung = None
    if teilergebnis:
        warnung = "TEILERGEBNIS"
        if betriebsstatus.run_status == "failed":
            warnung += " – LAUF FEHLGESCHLAGEN"
        if betriebsstatus.hinweis:
            warnung += f": {betriebsstatus.hinweis}"

    zaehler = betriebsstatus.quellen_zaehler
    quellen_gesamt = (
        zaehler["success"] + zaehler["empty"] + zaehler["failed"] + zaehler["quarantined"]
    )
    abschnitte: list[tuple[str, list[tuple[str, Any, str]]]] = [
        (
            "1. Dieser Durchlauf",
            [
                ("Datum", heute.isoformat(), "Tag, an dem diese Datei erzeugt wurde."),
                (
                    TECHNIK_ERGEBNIS,
                    _LAUFSTATUS_KLARTEXT.get(betriebsstatus.run_status, betriebsstatus.run_status),
                    "„Vollständig“ heißt: jede Stufe lief durch. „Teilweise“ heißt: "
                    "mindestens eine Quelle oder eine Bewertung fiel aus, die Liste "
                    "kann also Lücken haben.",
                ),
                (
                    TECHNIK_WAS_TUN,
                    _was_tun(betriebsstatus.run_status, run_id),
                    "Ergänzt am 16.08.2026: Bis dahin meldete die Datei zwar, dass "
                    "etwas ausgefallen war, sagte aber nirgends, was daraufhin zu tun "
                    "ist. Eine Warnung ohne nächsten Schritt hilft niemandem.",
                ),
                (
                    TECHNIK_LAUFZEIT,
                    f"{betriebsstatus.gestartet_am[:16]} bis {betriebsstatus.beendet_am[:16]}",
                    "Uhrzeiten in Weltzeit (UTC), also zwei Stunden vor deutscher Sommerzeit.",
                ),
                (
                    TECHNIK_STUFEN,
                    "; ".join(betriebsstatus.stufenstatus)
                    or "für diesen Lauf nicht mitgeschrieben",
                    "Der Scanner arbeitet in Stufen: sammeln, vorsortieren, Firma "
                    "bestimmen, Regeln prüfen, bewerten, berichten. Hier steht, "
                    "welche davon durchlief.",
                ),
                (
                    "Interne Lauf-Nummer",
                    run_id,
                    "Nur zum Nachschlagen in der Datenbank, wenn etwas nachgeprüft werden soll.",
                ),
            ],
        ),
        (
            "2. Was gefunden wurde",
            [
                (
                    TECHNIK_MELDUNGEN,
                    betriebsstatus.funde_gesamt,
                    "Alle jemals gesammelten Meldungen, die diesen Daten zugrunde liegen — "
                    "nicht nur die aus diesem Durchlauf.",
                ),
                (
                    TECHNIK_ZEITRAUM,
                    betriebsstatus.zeitraum,
                    "Älteste und jüngste Meldung in dieser Datei.",
                ),
                (
                    TECHNIK_OHNE_FIRMA,
                    betriebsstatus.unbekannte_firmen,
                    "Meldungen, bei denen unklar blieb, um welche Firma es geht. Sie "
                    "fliegen nicht raus, aber die Ausschlusslisten können bei ihnen "
                    "nicht greifen.",
                ),
                (
                    TECHNIK_BELEGQUOTE,
                    betriebsstatus.belegquote,
                    "Anteil der Bewertungen, deren Belegzitat im gespeicherten "
                    "Artikeltext tatsächlich wiedergefunden wurde. Je höher, desto "
                    "weniger hat die KI frei formuliert.",
                ),
            ],
        ),
        (
            "3. Die Quellen",
            [
                (
                    TECHNIK_QUELLEN_GESAMT,
                    quellen_gesamt,
                    "So viele Nachrichtenseiten hat der Scanner in diesem Lauf angefragt.",
                ),
                (
                    TECHNIK_QUELLEN_TREFFER,
                    zaehler["success"],
                    "Quelle antwortete und lieferte mindestens eine Meldung.",
                ),
                (
                    TECHNIK_QUELLEN_LEER,
                    zaehler["empty"],
                    "Quelle antwortete normal, hatte im Zeitraum aber nichts Passendes. "
                    "Das ist kein Fehler.",
                ),
                (
                    TECHNIK_QUELLEN_FEHLER,
                    zaehler["failed"] + zaehler["quarantined"],
                    "Quelle war nicht erreichbar oder wurde nach wiederholten Ausfällen "
                    "vorübergehend pausiert.",
                ),
                (
                    TECHNIK_QUELLEN_NAMEN,
                    ", ".join(betriebsstatus.fehlende_quellen) or "keine",
                    "Diese Seiten fehlen in dieser Auswertung. Was dort stand, wurde nicht "
                    "gesehen.",
                ),
            ],
        ),
        (
            "4. Was es gekostet hat",
            [
                (
                    TECHNIK_KOSTEN,
                    round(betriebsstatus.kosten_gesamt_usd, 2),
                    "Summe aller KI-Aufrufe für die Daten in dieser Datei, über alle "
                    "Durchläufe hinweg — nicht der Preis dieses einen Laufs.",
                ),
                (
                    TECHNIK_LETZTER_LAUF,
                    betriebsstatus.letzter_vollstaendiger_lauf,
                    "Der jüngste Durchlauf, bei dem keine Stufe ausfiel.",
                ),
            ],
        ),
        (
            "5. Datenschutz — was gelöscht wird und was zuletzt gelöscht wurde",
            _datenschutz_zeilen(conn),
        ),
        (
            "6. Womit bewertet wurde",
            [
                (
                    "KI-Modell für die Bewertung",
                    ", ".join(sorted(bewertungs_modelle)) or "noch keine Bewertung vorhanden",
                    "Welches Sprachmodell die inhaltliche Prüfung gemacht hat.",
                ),
                (
                    "KI-Modell für die Aufhänger",
                    aufhaenger_modell,
                    "Welches Modell die Gesprächsaufhänger formuliert hat.",
                ),
                (
                    "Fassung der Prüfaufträge",
                    ", ".join(sorted(bewertungs_pruefsummen)) or "noch keine vorhanden",
                    "Fingerabdruck der Anweisung an die KI. Ändert sie sich, wird alles "
                    "neu bewertet — so lässt sich später nachvollziehen, welche Fassung "
                    "welches Urteil erzeugt hat.",
                ),
            ],
        ),
        (
            "7. Was noch fehlt — ehrlich benannt",
            [
                (
                    "Ist die Priorität geeicht?",
                    "Nein",
                    "Die Gewichte hinter der Priorität sind gesetzt, nicht aus echten "
                    "Vertriebs-Ergebnissen abgeleitet (Stand "
                    f"{scoring_cfg.get('stand', 'unbekannt')}). Die Reihenfolge ist ein "
                    "begründeter Vorschlag, keine Messung. Nachziehbar, sobald 30 bis 50 "
                    "Fälle rückgemeldet sind.",
                ),
                (
                    "Gibt es eine Trefferquote?",
                    "Nein",
                    "Dafür müsste ein Mensch 30 bis 50 Fälle von Hand beurteilen. Solange "
                    "das fehlt, ist jede Qualitätsaussage eine Vermutung.",
                ),
            ],
        ),
    ]

    excel.schreibe_technik(
        ws,
        einleitung=(
            "Hier steht, wie dieser Bericht zustande kam: was gelaufen ist, welche Quellen "
            "geantwortet haben, was es gekostet hat und was noch nicht belegbar ist. "
            "Für die tägliche Arbeit brauchen Sie dieses Blatt nicht."
        ),
        abschnitte=abschnitte,
        warnung=warnung,
    )


def bericht_dateiname(config_dir: Path | None = None) -> str:
    """The name every workbook starts with, before its date.

    From `bericht_dateiname` in lauf.yaml. The date follows in ISO form so that
    files sort by date in any folder view and the next run finds the newest
    one by the date in its name (uebernahme._juengster_bericht), whatever the
    name in front of it.
    """
    return str(lade_yaml("lauf.yaml", config_dir).get("bericht_dateiname") or "").strip()


def _freier_zielpfad(ziel_dir: Path, heute: date, run_id: int, name: str = "") -> Path:
    """Never replace an existing/possibly edited workbook or an Excel-locked target."""
    if name:
        standard_stem = f"{name} {heute.isoformat()}"
        basis_stem = f"{standard_stem} Lauf {run_id}"
    else:
        standard_stem = heute.isoformat()
        basis_stem = f"{standard_stem}-lauf-{run_id}"
    standard = ziel_dir / f"{standard_stem}.xlsx"
    lockdatei = standard.with_name(f"~${standard.name}")
    if not standard.exists() and not lockdatei.exists():
        return standard

    basis = ziel_dir / f"{basis_stem}.xlsx"
    kandidat = basis
    nummer = 2
    while kandidat.exists() or kandidat.with_name(f"~${kandidat.name}").exists():
        kandidat = ziel_dir / f"{basis.stem}-{nummer}.xlsx"
        nummer += 1
    return kandidat


def _speichere_atomar(
    wb: Workbook, ziel_dir: Path, heute: date, run_id: int, name: str = ""
) -> Path:
    """Save, reopen and validate in the destination directory before publishing."""
    ziel_dir.mkdir(parents=True, exist_ok=True)
    dateihandle, temp_name = tempfile.mkstemp(
        prefix=f".{heute.isoformat()}-lauf-{run_id}-", suffix=".xlsx", dir=ziel_dir
    )
    os.close(dateihandle)
    temp_pfad = Path(temp_name)
    try:
        wb.save(temp_pfad)
        pruefung = load_workbook(temp_pfad, read_only=True, data_only=False)
        try:
            erwartet = list(BLATTNAMEN)
            if pruefung.sheetnames != erwartet:
                raise ValueError(
                    "Berichtsvalidierung fehlgeschlagen: erwartete sechs Blätter fehlen."
                )
        finally:
            pruefung.close()

        pfad = _freier_zielpfad(ziel_dir, heute, run_id, name)
        # os.replace is atomic on one filesystem. _freier_zielpfad ensures it
        # never targets an existing or Excel-locked operator file.
        os.replace(temp_pfad, pfad)
        return pfad
    finally:
        temp_pfad.unlink(missing_ok=True)


def aktualisiere_betriebsstatus(
    pfad: Path, conn: sqlite3.Connection, run_id: int, config_dir: Path | None = None
) -> None:
    """Refresh final run/stage facts after the report attempt itself has completed."""
    status = _betriebsstatus(conn, run_id, (), config_dir)
    zaehler = status.quellen_zaehler
    werte: dict[str, Any] = {
        TECHNIK_ERGEBNIS: _LAUFSTATUS_KLARTEXT.get(status.run_status, status.run_status),
        # Muss hier mit: Der endgültige Status steht erst NACH dem Schreiben der
        # Mappe fest. Ohne diese Zeile bliebe die Handlungsanweisung auf dem
        # Zwischenstand stehen und sagte etwas anderes als das Ergebnis daneben.
        TECHNIK_WAS_TUN: _was_tun(status.run_status, run_id),
        TECHNIK_LAUFZEIT: f"{status.gestartet_am[:16]} bis {status.beendet_am[:16]}",
        # Same fallback text as the initial write: an empty join lands in the
        # cell as a blank, which reads as "no stages ran" rather than "no stage
        # ledger exists" -- two very different statements.
        TECHNIK_STUFEN: ("; ".join(status.stufenstatus) or "für diesen Lauf nicht mitgeschrieben"),
        TECHNIK_MELDUNGEN: status.funde_gesamt,
        TECHNIK_ZEITRAUM: status.zeitraum,
        TECHNIK_OHNE_FIRMA: status.unbekannte_firmen,
        TECHNIK_BELEGQUOTE: status.belegquote,
        TECHNIK_QUELLEN_GESAMT: (
            zaehler["success"] + zaehler["empty"] + zaehler["failed"] + zaehler["quarantined"]
        ),
        TECHNIK_QUELLEN_TREFFER: zaehler["success"],
        TECHNIK_QUELLEN_LEER: zaehler["empty"],
        TECHNIK_QUELLEN_FEHLER: zaehler["failed"] + zaehler["quarantined"],
        TECHNIK_QUELLEN_NAMEN: ", ".join(status.fehlende_quellen) or "keine",
        TECHNIK_KOSTEN: round(status.kosten_gesamt_usd, 2),
        TECHNIK_LETZTER_LAUF: status.letzter_vollstaendiger_lauf,
    }
    wb = load_workbook(pfad)
    ws = wb[BLATT_TECHNIK]
    gefunden: set[str] = set()
    for zeilennummer, zeile in enumerate(ws.iter_rows(), start=1):
        if not zeile or zeile[0].value not in werte:
            continue
        label = str(zeile[0].value)
        ws.cell(zeilennummer, 2, _excel_sicher(werte[label]))
        gefunden.add(label)
    if gefunden != set(werte):
        wb.close()
        fehlend = ", ".join(sorted(set(werte) - gefunden))
        raise ValueError(f"Betriebsstatus konnte nicht aktualisiert werden: {fehlend}")

    dateihandle, temp_name = tempfile.mkstemp(
        prefix=f".{pfad.stem}-final-", suffix=".xlsx", dir=pfad.parent
    )
    os.close(dateihandle)
    temp_pfad = Path(temp_name)
    try:
        wb.save(temp_pfad)
        wb.close()
        pruefung = load_workbook(temp_pfad, read_only=True, data_only=False)
        pruefung.close()
        os.replace(temp_pfad, pfad)
    finally:
        wb.close()
        temp_pfad.unlink(missing_ok=True)


# ----------------------------------------------------------------------- run


def run(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    berichte_dir: Path | None = None,
    config_dir: Path | None = None,
    claude_adapter: ClaudeCaller | None = None,
) -> Path:
    """Write "<bericht_dateiname> JJJJ-MM-TT.xlsx" with the sheets from ADR-0014.

    No sending, no draft, no orchard integration (ADR-0008). `claude_adapter`
    is injectable so this module stays testable without a real API call; in
    production `run()` builds its own, going through the one door in
    scanner/claude.py exactly like every other stage.
    """
    scoring_cfg = lade_yaml("scoring.yaml", config_dir)
    modelle_cfg = lade_yaml("modelle.yaml", config_dir)
    lauf_cfg = lade_yaml("lauf.yaml", config_dir)
    grund_liste = gruende.lade_gruende(config_dir)
    adapter = claude_adapter or ClaudeAdapter(conn, run_id, config_dir=config_dir)
    vorlage = Template(AUFHAENGER_PROMPT_PATH.read_text(encoding="utf-8"))
    aufhaenger_pruefsumme = _prompt_pruefsumme(AUFHAENGER_PROMPT_PATH)

    heute = date.today()
    # Resolved once, here: the folder entries are read from and the folder the
    # new workbook goes to must be the same one.
    ziel_dir = berichte_dir or berichte_ordner(config_dir)

    # BEFORE the query below, not after: what the reader wrote into last week's
    # workbook has to be in the database by the time this report reads from it,
    # otherwise it would appear a week late (ADR-0028). Costs nothing -- one
    # file read and a few SQLite writes, no model call.
    uebernahme = aus_vorherigem_bericht(conn, run_id, berichte_dir=ziel_dir, config_dir=config_dir)
    print(f"[scanner] {uebernahme.als_satz()}")
    for hinweis in uebernahme.hinweise:
        print(f"[scanner] Hinweis zur Übernahme: {hinweis}")

    kandidaten: list[KandidatZeile] = []
    ausgeschlossen: list[tuple[Any, ...]] = []
    zurueckgestellt: list[tuple[Any, ...]] = []
    bewertungs_modelle: set[str] = set()
    bewertungs_pruefsummen: set[str] = set()

    for zeile in conn.execute(_LETZTE_BEWERTUNG_SQL).fetchall():
        firma = zeile["firma_name"] or zeile["assessment_firma_name"] or "Unbekannt"
        review_entscheidung = zeile["review_entscheidung"]
        # The chosen reason (ADR-0036) says more than the stored justification,
        # which for every decision taken in the workbook is the same placeholder.
        review_begruendung = (
            gruende.als_text(zeile["grund"] or "", grund_liste)
            or zeile["review_begruendung"]
            or "ohne Begründung"
        )

        # Collected for EVERY judged finding, not only for target signals.
        # Inside the zielsignal branch this reported "noch keine Bewertung mit
        # Modellangabe vorhanden" on a database holding 33 real judgements --
        # the sheet denied the very work whose results it was printing.
        if zeile["modell"]:
            bewertungs_modelle.add(str(zeile["modell"]))
        # Only prompt files ("classify_v1.md@<hash>"). The rules stage stores a
        # config checksum joined with a company key in the same column; listed
        # here, it filled the cell with hundreds of company names.
        if zeile["prompt_version"] and ".md@" in str(zeile["prompt_version"]):
            bewertungs_pruefsummen.add(str(zeile["prompt_version"]))

        if review_entscheidung == "abgelehnt":
            ausgeschlossen.append(
                (
                    zeile["id"],
                    firma,
                    f"Von Hand abgelehnt: {review_begruendung}",
                    "menschliche Review-Entscheidung",
                    zeile["quelle_url"] or "",
                )
            )
            continue
        if review_entscheidung == "zurueckgestellt":
            zurueckgestellt.append(
                (
                    zeile["id"],
                    firma,
                    zeile["kategorie"] or "",
                    "Von Hand zurückgestellt",
                    review_begruendung or "",
                    zeile["belegzitat"] or "",
                    zeile["quelle_url"] or "",
                )
            )
            continue

        ist_ausnahme = review_entscheidung == "ausnahme_freigegeben"
        # ADR-0023: a ranking, not a gate. Until 09.08.2026 only 'zielsignal'
        # reached this list and everything else vanished from the report --
        # which contradicts section 5.2 of the specification, where structural events
        # without a people dimension "fließen entsprechend niedriger in das
        # Scoring ein". They now rank last instead of disappearing; the
        # kernkriterium multiplier does the demoting, visibly and in one place.
        if zeile["ergebnis"] in _BEWERTETE_ERGEBNISSE or ist_ausnahme:
            alter_tage = _alter_tage(zeile["seite_alter"], zeile["gefunden_am"], heute)
            fit_werte = _fit_werte(conn, zeile["company_id"], scoring_cfg["fit_kriterien"])
            # Wie viele der sechs Kriterien der Artikel wirklich hergab. Ein Wert
            # auf dem Standardwert heißt: nichts gefunden, neutral gewertet.
            belegte = sum(
                1
                for k, v in fit_werte.items()
                if abs(v - float(scoring_cfg["fit_kriterien"][k]["standardwert"])) > 0.001
            )
            signale, spanne = _signalhistorie(conn, zeile["company_id"])
            nachfolge_cfg = scoring_cfg.get("nachfolge_fenster") or {}
            im_fenster, nachfolge_text = _nachfolge_fenster(
                conn, zeile["company_id"], nachfolge_cfg
            )
            ergebnis_score = berechne_score(
                scoring_cfg,
                kategorie=zeile["kategorie"],
                konfidenz=zeile["konfidenz"],
                merkmal_anteil=signalstaerke_aus_merkmalen(zeile["begruendung"]),
                alter_tage=alter_tage,
                fit_werte=fit_werte,
                anlassart=zeile["anlassart"],
                ergebnis=("ausnahme_freigegeben" if ist_ausnahme else str(zeile["ergebnis"] or "")),
                signale_der_firma=signale,
                signal_spanne_monate=spanne,
                # Ohne diese Zeile fällt die Frische auf den 60-Tage-Wert aus
                # scoring.yaml zurück — genau die Doppelpflege, die am
                # 11.08.2026 auseinandergelaufen ist.
                max_alter_tage=int(lauf_cfg.get("max_alter_tage", 0) or 0),
                nachfolge_bonus=(
                    float(nachfolge_cfg.get("bonus_zweite_personalie", 1.0)) if im_fenster else 1.0
                ),
            )
            neu = _ist_neu(conn, zeile["company_id"], zeile["id"])
            ansprechpartner, rolle = _ansprechpartner(conn, zeile["company_id"], zeile["id"])
            kandidaten.append(
                KandidatZeile(
                    nummer=zeile["id"],
                    neu="ja" if neu else "nein",
                    firma=firma,
                    kategorie=zeile["kategorie"] or "",
                    anlassart=zeile["anlassart"] or "unbekannt",
                    score=ergebnis_score.score,
                    passung=ergebnis_score.passung,
                    signalstaerke=ergebnis_score.signalstaerke,
                    dringlichkeit=ergebnis_score.dringlichkeit,
                    kernkriterium=ergebnis_score.kernkriterium,
                    anhaeufung=ergebnis_score.anhaeufung,
                    signale=ergebnis_score.signale,
                    erschienen=_erschienen_klartext(zeile["seite_alter"], alter_tage),
                    belegte_kriterien=belegte,
                    verlauf_klartext=(
                        f"{nachfolge_text} — Nachfolge-Fenster"
                        if im_fenster
                        else _verlauf_klartext(signale, spanne)
                    ),
                    urteil=urteil_klartext(
                        "ausnahme_freigegeben" if ist_ausnahme else str(zeile["ergebnis"] or ""),
                        zeile["anlassart"],
                        scoring_cfg,
                    ),
                    begruendung=zeile["begruendung"] or "",
                    belegzitat=zeile["belegzitat"] or "",
                    quelle_url=zeile["quelle_url"] or "",
                    aufhaenger="",
                    ansprechpartner=ansprechpartner,
                    rolle=rolle,
                    sensibel="ja" if zeile["sensibel"] else "nein",
                    gruppenschluessel=(
                        f"event:{zeile['event_id']}"
                        if zeile["event_id"] is not None
                        else (
                            f"company:{zeile['company_id']}"
                            if zeile["company_id"] is not None
                            else f"finding:{zeile['finding_id']}"
                        )
                    ),
                    reviewstatus=review_entscheidung or "",
                    vertriebsstatus=zeile["vertriebsstatus"] or "",
                    notiz=zeile["notiz"] or "",
                    lead=zeile["lead"] or "",
                    naechster_schritt=zeile["naechster_schritt"] or "",
                    grund=gruende.als_text(zeile["grund"] or "", grund_liste),
                    finding_id=int(zeile["finding_id"]),
                    company_id=(
                        int(zeile["company_id"]) if zeile["company_id"] is not None else None
                    ),
                )
            )
        elif zeile["ergebnis"] == "ausgeschlossen":
            satz, regel = ausschlussgrund_klartext(zeile["begruendung"])
            ausgeschlossen.append((zeile["id"], firma, satz, regel, zeile["quelle_url"] or ""))
        elif zeile["ergebnis"] == "zurueckgestellt":
            klartext, _ = zerlege_begruendung(zeile["begruendung"])
            zurueckgestellt.append(
                (
                    zeile["id"],
                    firma,
                    zeile["kategorie"] or "",
                    "Belegzitat war im gespeicherten Artikeltext nicht auffindbar",
                    klartext,
                    zeile["belegzitat"] or "",
                    zeile["quelle_url"] or "",
                )
            )
        # Only 'weiter' remains unreportable: the rules let the finding
        # through and classify has not judged it yet, so there is no verdict
        # to rank. Since ADR-0023 'kein_zielsignal' IS reported -- ranked last
        # rather than dropped.

    kandidaten.sort(key=_sortierschluessel)

    # ADDED 12.08.2026. ADR-0023 says a judged finding is ranked last rather
    # than dropped -- written when a run judged a few hundred findings. After
    # the first full manual pass over 2,587 findings the list held 2,292 rows
    # that carry neither an occasion nor a culture claim: no event, no name to
    # call, nothing to rank. Ranking them last does not soften that, it buries
    # the four real leads under 2,000 empty lines, which defeats the very
    # purpose ADR-0023 protects. They stay in the database and are counted in
    # the summary sheet; they just do not occupy a row in the work list.
    def _ohne_anlass_und_beleg(k: KandidatZeile) -> bool:
        # `urteil` carries the reader-facing wording, not the raw verdict --
        # comparing against "kein_zielsignal" here silently matches nothing.
        return (
            k.urteil == URTEIL_KLARTEXT["kein_zielsignal"] and (k.anlassart or "keine") == "keine"
        )

    def _faellt_weg(k: KandidatZeile) -> bool:
        return _ohne_anlass_und_beleg(k) and not behalten(k)

    anzahl_ohne_anlass = sum(1 for k in kandidaten if _faellt_weg(k))
    kandidaten = [k for k in kandidaten if not _faellt_weg(k)]

    bericht_cfg = lauf_cfg.get("bericht", {}) or {}
    veraltet_nach_jahren = int(bericht_cfg.get("kennzahl_veraltet_nach_jahren", 0))

    # ADR-0034: only rows the classifier placed in one of the three phases are
    # leads. A row without a phase is moved to the "Aussortiert" sheet with its
    # reason -- visible, but no longer in the work list. A row the reader has
    # released stays regardless (ADR-0031).
    if bool(bericht_cfg.get("nur_mit_phase", False)):
        mit_phase: list[KandidatZeile] = []
        for kandidat in kandidaten:
            if kandidat.kategorie in PHASEN or behalten(kandidat):
                mit_phase.append(kandidat)
                continue
            ausgeschlossen.append(
                (
                    kandidat.nummer,
                    kandidat.firma,
                    "Keine Transformation erkennbar: Die Bewertung ordnet die Meldung "
                    "keinem der drei Szenarien zu (anstehend, abgeschlossen, gescheitert).",
                    "kein Szenario (ADR-0034)",
                    kandidat.quelle_url,
                )
            )
        kandidaten = mit_phase
    # ADR-0037: an occasion type that carries no scenario leaves the list,
    # whatever category the classifier gave it. Measured on 158 decisions:
    # "sonstiges" was rejected 53 times and released once.
    anlass_ohne_szenario = {str(a) for a in bericht_cfg.get("anlass_ohne_szenario") or []}
    if anlass_ohne_szenario:
        mit_anlass: list[KandidatZeile] = []
        for kandidat in kandidaten:
            if kandidat.anlassart not in anlass_ohne_szenario or behalten(kandidat):
                mit_anlass.append(kandidat)
                continue
            ausgeschlossen.append(
                (
                    kandidat.nummer,
                    kandidat.firma,
                    "Kein Transformationsanlass: Die Meldung nennt weder Führungswechsel noch "
                    "Fusion, Umbau, Tarifvereinbarung oder ein Führungsprogramm "
                    f"(„{excel.klartext(kandidat.anlassart, excel.ANLASS_KLARTEXT)}“).",
                    "kein Szenario (ADR-0037)",
                    kandidat.quelle_url,
                )
            )
        kandidaten = mit_anlass

    # ADR-0038: the company recognition found no single company as subject
    # (an industry overview, a sector-wide wage deal). Classify may still put
    # a name in its own field, but there is no one to call. Only an explicit
    # "no subject" verdict counts: a finding whose recognition failed or never
    # ran stays in the list.
    if bool(bericht_cfg.get("ohne_gegenstand_aussortieren", False)):
        ohne_gegenstand = _funde_ohne_gegenstand(conn, [k.finding_id for k in kandidaten])
        mit_gegenstand: list[KandidatZeile] = []
        for kandidat in kandidaten:
            if kandidat.finding_id not in ohne_gegenstand or behalten(kandidat):
                mit_gegenstand.append(kandidat)
                continue
            ausgeschlossen.append(
                (
                    kandidat.nummer,
                    kandidat.firma,
                    "Keine einzelne Firma: Die Meldung behandelt eine Branche oder mehrere "
                    "Unternehmen nebeneinander, nicht ein bestimmtes Unternehmen.",
                    "keine einzelne Firma (ADR-0038)",
                    kandidat.quelle_url,
                )
            )
        kandidaten = mit_gegenstand

    # ADR-0037: a rejection whose reason describes the company -- too small,
    # outside the target group, already a client -- also holds for the next
    # article about it. Matched by name key, not by company id, because the
    # company recognition files "Laurens-Spethmann-Holding" and "Laurens
    # Spethmann Holding AG & Co. KG" as two companies.
    fuellwoerter = [str(w) for w in bericht_cfg.get("firmenname_fuellwoerter") or []]
    abgelehnte_firmen = _abgelehnte_firmen(conn, grund_liste, fuellwoerter)
    nicht_abgelehnt: list[KandidatZeile] = []
    for kandidat in kandidaten:
        frueher = abgelehnte_firmen.get(firmenschluessel(kandidat.firma, fuellwoerter))
        if frueher is None or frueher[1] == kandidat.finding_id or behalten(kandidat):
            nicht_abgelehnt.append(kandidat)
            continue
        grund_text, fund_nr, datum = frueher
        ausgeschlossen.append(
            (
                kandidat.nummer,
                kandidat.firma,
                f"Firma früher abgelehnt: {grund_text} (Fund-Nr. {fund_nr}"
                + (f", am {datum}" if datum else "")
                + "). Wer die Firma trotzdem verfolgen will, gibt diese Meldung frei.",
                "Firma abgelehnt (ADR-0037)",
                kandidat.quelle_url,
            )
        )
    kandidaten = nicht_abgelehnt

    # One company gets one row, even when several sources or several events
    # report it: two reports on the same job cuts at O2, filed as two events,
    # used to fill two rows. The best-ranked row stands for the company; the
    # others go to "Aussortiert" with a pointer to it. Rows without a known
    # company stay independent findings.
    #
    # ADR-0031: a released row is exempt from this rule, otherwise it would
    # vanish in the week a new article about the same company arrives -- and
    # with it the starter, the note and the reason it was released. The
    # company may then stand twice: the new finding and the kept one. Two
    # released rows of the same company are collapsed to the better one.
    eindeutige_kandidaten: list[KandidatZeile] = []
    erste_zeile: dict[str, KandidatZeile] = {}
    behaltene_gruppen: set[str] = set()
    for kandidat in kandidaten:
        if kandidat.company_id is not None and kandidat.firma:
            gruppe = "firma:" + (
                firmenschluessel(kandidat.firma, fuellwoerter) or str(kandidat.company_id)
            )
        else:
            gruppe = kandidat.gruppenschluessel
        vorhanden = erste_zeile.get(gruppe)
        if vorhanden is None or (behalten(kandidat) and gruppe not in behaltene_gruppen):
            erste_zeile.setdefault(gruppe, kandidat)
            if behalten(kandidat):
                behaltene_gruppen.add(gruppe)
            eindeutige_kandidaten.append(kandidat)
            continue
        ausgeschlossen.append(
            (
                kandidat.nummer,
                kandidat.firma,
                # Not "already in the list": the row it points to can still
                # leave later, for instance below the minimum size.
                f"Weitere Meldung zu {vorhanden.firma}, zusammengefasst unter "
                f"Fund-Nr. {vorhanden.finding_id}.",
                "eine Zeile je Firma (ADR-0037)",
                kandidat.quelle_url,
            )
        )
    kandidaten = eindeutige_kandidaten

    mindestgroesse = dict(bericht_cfg.get("mindestgroesse") or {})

    def _zu_klein(k: KandidatZeile) -> str | None:
        if behalten(k):
            return None
        return groesse.unter_mindestgroesse(conn, k.company_id, mindestgroesse)

    def _aussortieren_zu_klein(k: KandidatZeile, grund: str) -> None:
        ausgeschlossen.append((k.nummer, k.firma, grund, "Mindestgröße (ADR-0034)", k.quelle_url))

    # 0 means "no limit" (ADR-0023). The old max(1, ...) silently turned 0 into
    # a one-row report, which is the worst possible reading of "show me
    # everything" -- so the zero case is handled before the clamp.
    max_kandidaten = int(lauf_cfg.get("bericht", {}).get("max_kandidaten", 10) or 0)
    if max_kandidaten > 0:
        # Freigegebene Zeilen zählen nicht gegen die Obergrenze. Eine Grenze
        # soll die Liste kurz halten, nicht die Fälle entfernen, für die sich
        # der Leser bereits entschieden hat.
        kandidaten = kandidaten[:max_kandidaten] + [
            k for k in kandidaten[max_kandidaten:] if behalten(k)
        ]

    aufhaenger_modell = str(modelle_cfg["rollen"]["aufhaenger"]["modell"])
    # REPLACED 10.08.2026 (ADR-0025). This used to be a numeric threshold on
    # `kernkriterium`, chosen to sit between kein_zielsignal (0.25) and
    # unsicher (0.55). ADR-0025 moved kein_zielsignal to 0.6, and the threshold
    # silently inverted: run 27 wrote 78 starters instead of 4 and cost 0.72 USD
    # instead of 0.04. The lesson is not the number but the coupling -- a
    # threshold defined by its distance to another tunable knob breaks the
    # moment that knob moves, and it breaks quietly.
    #
    # The verdict text decides now. It is what a reader sees and what ADR-0025
    # made meaningful: an occasion without a culture claim IS a reason to call,
    # a demoted row is not. A verdict missing from the config list gets no
    # starter -- the safe direction, since the failure is a missing sentence
    # rather than an unbudgeted model call.
    aufhaenger_urteile = set(
        lauf_cfg.get("bericht", {}).get("aufhaenger_fuer_urteile")
        or [
            "Passt zum Kriterium",
            "Von Hand freigegeben",
            "Unklar - bitte selbst ansehen",
            URTEIL_ANLASS_OHNE_BELEG,
        ]
    )
    # Schalter, ergänzt am 12.08.2026 nach einem Ausfall im Betrieb: Das
    # API-Guthaben war leer, und der Bericht liess sich deshalb GAR NICHT mehr
    # erzeugen — obwohl alle Bewertungen, Belege und Kennzahlen längst in der
    # Datenbank lagen und nur noch dargestellt werden mussten. Ein Bericht, der
    # an einer Zusatzleistung scheitert, ist falsch gebaut: Der
    # Gesprächsaufhänger ist Beiwerk, die Kandidatenliste ist der Kern.
    #
    # Steht der Schalter auf false, werden nur bereits erzeugte Aufhänger
    # verwendet; für die übrigen steht ein Hinweis in der Zelle. Kein einziger
    # Modellaufruf, keine Kosten, und die Mappe entsteht immer.
    aufhaenger_erzeugen = bool(lauf_cfg.get("bericht", {}).get("aufhaenger_erzeugen", True))
    # ADR-0029. Getrennt vom Aufhänger-Schalter, weil die beiden verschieden
    # teuer sind: Haiku gegen Sonnet, rund ein Zwanzigstel je Aufruf.
    kennzahlen_ermitteln = bool(lauf_cfg.get("bericht", {}).get("kennzahlen_ermitteln", True))
    kennzahlen_prompt, kennzahlen_pruefsumme = kennzahlen.lade_prompt(PROMPTS_DIR)
    kennzahlen_modell = str(modelle_cfg["rollen"][kennzahlen.ROLLE]["modell"])
    kandidaten_mit_text: list[KandidatZeile] = []
    erstmals_gemeldete_firmen: set[int] = set()
    lokale_aufhaenger_fehler: list[str] = []
    for roh_kandidat in kandidaten:
        # Was die Firma schon weiss, kostet nichts und gilt für jede Zeile —
        # auch für die abgestuften, für die weiter unten kein bezahlter Aufruf
        # mehr erfolgt. Ergänzt wird nur im bezahlten Zweig.
        kandidat = replace(
            roh_kandidat,
            kennzahlen=kennzahlen.zelle(
                conn, roh_kandidat.company_id, veraltet_nach_jahren=veraltet_nach_jahren
            ),
        )
        # ADR-0034: a company already known to be too small leaves the list
        # before anything is paid for it.
        grund = _zu_klein(kandidat)
        if grund:
            _aussortieren_zu_klein(kandidat, grund)
            continue
        # A conversation starter costs a Sonnet call, and for a demoted row it
        # would be money spent on a call nobody makes: "Ereignis ohne
        # Menschen-Bezug" is an observation to keep, not a lead to phone.
        # Skipping them is what makes an uncapped report affordable at all --
        # with 192 candidates the difference is roughly 5 USD per run.
        if aufhaenger_erzeugen is False:
            # Vorhandenen Text weiterverwenden, sonst ehrlich sagen, dass keiner da ist.
            vorhandener = conn.execute(
                """SELECT text FROM generated_texts
                   WHERE assessment_id = ? AND art = 'aufhaenger'
                   ORDER BY id DESC LIMIT 1""",
                (kandidat.nummer,),
            ).fetchone()
            kandidaten_mit_text.append(
                replace(
                    kandidat,
                    aufhaenger=(
                        str(vorhandener["text"])
                        if vorhandener
                        else "Noch kein Gesprächsaufhänger erzeugt."
                    ),
                )
            )
            continue
        if kandidat.urteil not in aufhaenger_urteile:
            kandidaten_mit_text.append(
                replace(
                    kandidat,
                    aufhaenger=(
                        "Kein Aufhänger erzeugt: Diese Meldung ist ein Ereignis ohne "
                        "erkennbaren Bezug zu Führung, Zusammenarbeit oder Belegschaft. "
                        "Sie steht hier als Beobachtung, nicht als Gesprächsanlass."
                    ),
                )
            )
            continue
        # All source values are already present in the candidate except the
        # domain/date. Resolve the one authoritative assessment row by id.
        quelle = conn.execute(
            """SELECT a.begruendung, a.belegzitat, f.company_id, f.quelle_url,
                      f.quelle_domain, f.gefunden_am, f.titel, f.roh_text
               FROM assessments a JOIN findings f ON f.id = a.finding_id
               WHERE a.id = ?""",
            (kandidat.nummer,),
        ).fetchone()
        assert quelle is not None

        gestartet_am = datetime.now(UTC).isoformat(timespec="seconds")
        try:
            # Innerhalb desselben Blocks wie der Aufhänger, obwohl es eine
            # eigene Rolle ist: Ein toter Schlüssel oder ein leeres Guthaben
            # trifft beide, und die Fehlerbehandlung darunter schreibt den
            # Vorgang in `item_attempts`, bevor sie ihn weiterreicht. Ein
            # zweiter, eigener Block würde denselben Nachweis ein zweites Mal
            # bauen — und wäre die erste Stelle, die bei einer Änderung
            # vergessen wird. `ermittle` ruft nur an, wenn der Firma wirklich
            # etwas fehlt, und schreibt Gefundenes sofort fest; ein danach
            # scheiternder Aufhänger kostet also keine bereits ermittelte Zahl.
            if kennzahlen_ermitteln:
                kennzahlen.ermittle(
                    conn,
                    adapter,
                    assessment_id=kandidat.nummer,
                    prompt_version=kennzahlen_pruefsumme,
                    modell=kennzahlen_modell,
                    company_id=kandidat.company_id,
                    firma_name=kandidat.firma,
                    titel=str(quelle["titel"] or ""),
                    roh_text=quelle["roh_text"],
                    quelle_url=quelle["quelle_url"] or "",
                    system_prompt=kennzahlen_prompt,
                    run_id=run_id,
                )
                # Website, dann Wikidata (ADR-0033) -- je nur für das, was der
                # Artikel offen liess, und je Firma höchstens einmal im
                # Halbjahr. Fatale Fehler laufen in die Behandlung darunter.
                kennzahlen.ergaenze(
                    conn,
                    adapter,
                    company_id=kandidat.company_id,
                    firma_name=kandidat.firma,
                    prompt_version=kennzahlen_pruefsumme,
                    system_prompt=kennzahlen_prompt,
                    run_id=run_id,
                )
                kandidat = replace(
                    kandidat,
                    kennzahlen=kennzahlen.zelle(
                        conn, kandidat.company_id, veraltet_nach_jahren=veraltet_nach_jahren
                    ),
                )
                # Second look with the figures just found: a company that
                # turns out too small gets no conversation starter.
                grund = _zu_klein(kandidat)
                if grund:
                    _aussortieren_zu_klein(kandidat, grund)
                    continue

            aufhaenger_text = _hole_oder_erzeuge_aufhaenger(
                conn,
                adapter,
                vorlage,
                assessment_id=kandidat.nummer,
                prompt_version=aufhaenger_pruefsumme,
                modell=aufhaenger_modell,
                run_id=run_id,
                firma_name=kandidat.firma,
                kategorie=kandidat.kategorie,
                begruendung=quelle["begruendung"],
                belegzitat=quelle["belegzitat"],
                quelle_url=quelle["quelle_url"] or "",
                quelle_domain=quelle["quelle_domain"] or "",
                gefunden_am=quelle["gefunden_am"],
            )
            if not aufhaenger_text.strip():
                raise ValueError("Claude lieferte keinen Gesprächsaufhänger.")
        except sqlite3.Error:
            raise
        except (BudgetUeberschritten, ServerToolFortsetzungUeberschritten) as fehler:
            _protokolliere_item_versuch(
                conn,
                run_id=run_id,
                assessment_id=kandidat.nummer,
                status="retryable_error",
                gestartet_am=gestartet_am,
                fehler=fehler,
            )
            raise
        except (KonfigurationsFehler, SchluesselFehlt) as fehler:
            _protokolliere_item_versuch(
                conn,
                run_id=run_id,
                assessment_id=kandidat.nummer,
                status="permanent_error",
                gestartet_am=gestartet_am,
                fehler=fehler,
            )
            raise
        except ClaudeAufrufFehler as fehler:
            _protokolliere_item_versuch(
                conn,
                run_id=run_id,
                assessment_id=kandidat.nummer,
                status=_versuch_status_fuer_fehler(fehler),
                gestartet_am=gestartet_am,
                fehler=fehler,
            )
            if fehler.fehlerklasse in {"auth_fatal", "billing_fatal", "request_permanent"}:
                raise
            lokale_aufhaenger_fehler.append(
                f"Aufhänger Assessment {kandidat.nummer}: {type(fehler).__name__}"
            )
            aufhaenger_text = TEILERGEBNIS_AUFHAENGER
        except Exception as fehler:
            lokale_aufhaenger_fehler.append(
                f"Aufhänger Assessment {kandidat.nummer}: {type(fehler).__name__}"
            )
            _protokolliere_item_versuch(
                conn,
                run_id=run_id,
                assessment_id=kandidat.nummer,
                status=_versuch_status_fuer_fehler(fehler),
                gestartet_am=gestartet_am,
                fehler=fehler,
            )
            aufhaenger_text = TEILERGEBNIS_AUFHAENGER
        else:
            _protokolliere_item_versuch(
                conn,
                run_id=run_id,
                assessment_id=kandidat.nummer,
                status="success",
                gestartet_am=gestartet_am,
            )
        kandidaten_mit_text.append(replace(kandidat, aufhaenger=aufhaenger_text))
        if (
            quelle["company_id"] is not None
            and effektiver_zustand(conn, int(quelle["company_id"])) == STATUS_NEU
        ):
            erstmals_gemeldete_firmen.add(int(quelle["company_id"]))
    kandidaten = kandidaten_mit_text

    # ADR-0030: Ansprechpartner für jede Zeile, die im Blatt landet -- hier und
    # nicht früher. Die Liste steht erst an dieser Stelle fest: sortiert,
    # entdoppelt, gefiltert, begrenzt, um zu kleine Firmen bereinigt. Eine
    # Suche davor würde Namen zu Meldungen speichern, die nie jemand zu sehen
    # bekommt.
    #
    # Der Aufruf kostet Geld, aber nur beim ersten Mal je Firma: `enrich.run`
    # antwortet aus dem Bestand, sobald ein Name gespeichert ist, und die Frist
    # steht seit demselben Beschluss bei 180 Tagen.
    if kandidaten:
        enrich_ergebnis = enrich.fuer_kandidaten(
            conn,
            run_id,
            [(int(k.company_id), k.firma) for k in kandidaten if k.company_id],
            config_dir=config_dir,
            # Dieselbe Tür wie jeder andere Aufruf (Projektregel 1): Der Adapter
            # zählt Kosten und prüft die Obergrenze, und die Rolle entscheidet
            # das Modell — hier also Haiku, nicht das Modell des Aufhängers.
            # `cast`, weil beide Module denselben Adapter über ein eigenes
            # Protokoll beschreiben: hier mit **kwargs, in `classify` mit den
            # Schlüsselwörtern einzeln. Zur Laufzeit ist es dasselbe Objekt.
            claude_adapter=cast("classify.ClaudeCaller", adapter),
        )
        # Ob wirklich gesucht wurde, entscheidet den Text in der leeren Zelle --
        # und zwar je Firma. Ohne diese Unterscheidung behauptet die Mappe eine
        # Suche, die bei abgeschalteter Stufe nie stattgefunden hat oder die an
        # einem fehlenden Schlüssel gescheitert ist.
        # Neu aus der Datenbank lesen statt die Rückgabe zu verwenden:
        # `_ansprechpartner` entscheidet, welcher gespeicherte Name zu DIESER
        # Zeile passt (gleicher Fund, sonst gleicher Erhebungsmonat). Diese
        # Zuordnung gehört an eine Stelle, nicht an zwei.
        mit_namen: list[KandidatZeile] = []
        for kandidat in kandidaten:
            name, rolle = _ansprechpartner(conn, kandidat.company_id, kandidat.nummer)
            if not name:
                if kandidat.company_id is None:
                    name = KEINE_FIRMA_ZUGEORDNET
                elif kandidat.company_id in enrich_ergebnis.gesucht:
                    name = KEIN_NAME_IM_TEXT
            mit_namen.append(replace(kandidat, ansprechpartner=name, rolle=rolle))
        kandidaten = mit_namen

    # ADR-0039: every case stands on exactly one sheet. New cases on
    # "Kandidaten", released ones on "In Arbeit", closed ones in "Archiv".
    # One sheet per case is what keeps the read-back unambiguous: an entry
    # made in two copies of the same row could not be told apart.
    bekannte = beziehungen.lade_beziehungen(config_dir)
    kandidaten = [
        replace(
            k,
            eingaben_verlauf=_eingaben_verlauf(conn, k.finding_id),
            beziehung=beziehungen.beziehung_fuer(
                k.firma, bekannte, lambda name: firmenschluessel(name, fuellwoerter)
            ),
        )
        for k in kandidaten
    ]
    archiv_liste = [k for k in kandidaten if im_archiv(k)]
    in_arbeit_liste = [k for k in kandidaten if in_arbeit(k)]
    kandidaten = [k for k in kandidaten if not im_archiv(k) and not in_arbeit(k)]

    # Der Rang wird erst hier vergeben — nach Sortierung, Dublettenfilterung,
    # Mindestgröße (ADR-0034) und Aufteilung auf die Blätter, damit die Zählung
    # je Blatt keine Lücken hat. Er ist die Zahl, mit der im Gespräch gearbeitet
    # wird: "Rang 3" ist eine Aussage, "0,514" ist ein Rechenwert.
    kandidaten = [replace(k, rang=i) for i, k in enumerate(kandidaten, start=1)]
    in_arbeit_liste = [replace(k, rang=i) for i, k in enumerate(in_arbeit_liste, start=1)]
    archiv_liste = [replace(k, rang=i) for i, k in enumerate(archiv_liste, start=1)]

    if lokale_aufhaenger_fehler and "status" in {
        row[1] for row in conn.execute("PRAGMA table_info(runs)")
    }:
        conn.execute(
            """UPDATE runs
               SET status = CASE WHEN status = 'failed' THEN status ELSE 'partial' END,
                   abbruchgrund = COALESCE(NULLIF(abbruchgrund, ''), ?)
               WHERE id = ?""",
            (
                f"{len(lokale_aufhaenger_fehler)} Gesprächsaufhänger nicht erzeugt.",
                run_id,
            ),
        )
        conn.commit()

    betriebsstatus = _betriebsstatus(conn, run_id, lokale_aufhaenger_fehler, config_dir)

    wb = Workbook()
    wb.properties.creator = "Hoffmann Digital Solutions"
    wb.properties.title = "Transformations-Radar — Wochenbericht"
    wb.properties.subject = "Priorisierte Transformationssignale für Leadership Choices"
    wb.properties.description = (
        "Operative Excel-Ansicht; Datenbank, Quellen und Bewertungen bleiben maßgeblich."
    )
    teilergebnis = betriebsstatus.run_status in {"partial", "failed"}

    # Übersicht first: it is the sheet Excel opens on, and it is the only place
    # a reader who did not build any of this is told what they are looking at.
    ws_uebersicht = wb.active
    assert ws_uebersicht is not None, "a fresh Workbook() always has one active sheet"
    ws_uebersicht.title = BLATT_UEBERSICHT
    excel.schreibe_uebersicht(
        ws_uebersicht,
        heute=heute,
        run_id=run_id,
        zeitraum=betriebsstatus.zeitraum,
        anzahl_kandidaten=len(kandidaten),
        anzahl_ohne_anlass=anzahl_ohne_anlass,
        # ADR-0025: "passend" means the criterion is evidenced -- the green tier
        # alone. It used to be derived from the same numeric threshold as the
        # conversation starters, which conflated two different questions ("is
        # this worth a call?" and "does this meet the customer's criterion?").
        # The middle tier is worth a call precisely because it does not meet it.
        anzahl_passend=sum(
            1
            for k in kandidaten
            if k.urteil in (URTEIL_KLARTEXT["zielsignal"], URTEIL_KLARTEXT["ausnahme_freigegeben"])
        ),
        anzahl_neu=sum(1 for k in kandidaten if k.neu == "ja"),
        anzahl_in_arbeit=len(in_arbeit_liste),
        anzahl_archiv=len(archiv_liste),
        entscheidungszaehler=_entscheidungszaehler(conn),
        anzahl_aussortiert=len(ausgeschlossen),
        anzahl_unklar=len(zurueckgestellt),
        geeicht=bool(scoring_cfg.get("geeicht", False)),
        teilergebnis=teilergebnis,
        # Banner (partial runs only), explanatory line, header, then data.
        erste_datenzeile=4 if teilergebnis else 3,
        offene_einheiten=betriebsstatus.offene_einheiten,
        funde_gesamt=betriebsstatus.funde_gesamt,
    )

    ws_kandidaten = wb.create_sheet(BLATT_KANDIDATEN)
    excel.schreibe_kandidaten(
        ws_kandidaten,
        [kandidat.als_zeile() for kandidat in kandidaten],
        teilergebnis=teilergebnis,
        gruende=gruende.auswahl(grund_liste),
    )

    ws_in_arbeit = wb.create_sheet(BLATT_IN_ARBEIT)
    excel.schreibe_kandidaten(
        ws_in_arbeit,
        [kandidat.als_zeile() for kandidat in in_arbeit_liste],
        teilergebnis=teilergebnis,
        gruende=gruende.auswahl(grund_liste),
        hinweis=(
            "Die Fälle, die Sie freigegeben haben. Tragen Sie „Lead“, „Nächster Schritt“ und "
            "den „Stand im Vertrieb“ ein. Bei gewonnen, verloren oder abgeschlossen wandert "
            "der Fall beim nächsten Lauf ins Blatt „Archiv“."
        ),
        tab_farbe="00B050",
    )

    ws_ausgeschlossen = wb.create_sheet(BLATT_AUSSORTIERT)
    excel.schreibe_liste(
        ws_ausgeschlossen,
        einleitung=(
            f"{len(ausgeschlossen)} von {betriebsstatus.funde_gesamt} gesammelten Meldungen "
            "sind bewusst nicht in der Kandidatenliste — der Grund steht in Klartext dabei. "
            "Nichts wird gelöscht: Wer einen Fall trotzdem verfolgen will, trägt in "
            "„Zurückholen“ „ja“ ein; beim nächsten Lauf steht er im Blatt „In Arbeit“."
        ),
        kopfzeilen=AUSGESCHLOSSEN_HEADER,
        zeilen=_mit_fundnummer(conn, ausgeschlossen),
        breiten=[10, 34, 58, 40, 42, 14, 10],
        tab_farbe="C00000",
        link_spalte=5,
        eingabe_spalten=(6,),
    )

    ws_zurueckgestellt = wb.create_sheet(BLATT_UNKLAR)
    excel.schreibe_liste(
        ws_zurueckgestellt,
        einleitung=(
            f"{len(zurueckgestellt)} von {betriebsstatus.funde_gesamt} gesammelten Meldungen "
            "gehören weder eindeutig dazu noch scheiden sie eindeutig aus — meist, weil der "
            "Beleg im gespeicherten Artikeltext nicht wiederzufinden war. Eine kurze Liste "
            "ist hier ein gutes Zeichen."
        ),
        kopfzeilen=ZURUECKGESTELLT_HEADER,
        zeilen=zurueckgestellt,
        breiten=[10, 32, 16, 46, 55, 48, 42],
        tab_farbe="BF9000",
        link_spalte=7,
    )

    ws_archiv = wb.create_sheet(BLATT_ARCHIV)
    excel.schreibe_kandidaten(
        ws_archiv,
        [kandidat.als_zeile() for kandidat in archiv_liste],
        teilergebnis=teilergebnis,
        gruende=gruende.auswahl(grund_liste),
        hinweis=(
            "Abgeschlossene Fälle: gewonnen, verloren oder ohne Ergebnis abgehakt. Sie bleiben "
            "hier nachlesbar. Wer einen Fall wieder aufnimmt, setzt „Stand im Vertrieb“ "
            "zurück, etwa auf „gespraech“."
        ),
        tab_farbe="808080",
    )

    ws_aenderungen = wb.create_sheet(BLATT_AENDERUNGEN)
    excel.schreibe_liste(
        ws_aenderungen,
        einleitung=(
            "Was sich gegenüber der vorherigen Einschätzung geändert hat. „Näher am "
            "Kriterium“ heißt: Der Fall erfüllt den Anspruch aus Abschnitt 1.1 jetzt eher "
            "als vorher. Steht hier nichts, wurde seit dem letzten Bericht auch nichts "
            "anders bewertet."
        ),
        kopfzeilen=AENDERUNGEN_HEADER,
        zeilen=_sammle_aenderungen(conn),
        breiten=[9, 30, 26, 46, 58, 52, 13],
        tab_farbe="7030A0",
    )

    ws_quellen = wb.create_sheet(BLATT_QUELLEN)
    quellen_zeilen = _sammle_quellen(conn, config_dir)
    excel.schreibe_liste(
        ws_quellen,
        einleitung=(
            f"Alle {len(quellen_zeilen)} Quellen, die für diesen Bericht durchsucht wurden — "
            "vollständig, auch die ohne Ertrag. „Gelesen“ ist die Zahl der abgerufenen "
            "Meldungen, „Kandidaten“ die Zahl davon, die es in die Kandidatenliste geschafft "
            "haben. Eine Quelle mit vielen Meldungen und null Kandidaten ist kein Fehler: "
            "Sie liefert Wirtschaftsnachrichten, nur eben keine mit Bezug zu Führung und "
            "Zusammenarbeit. Ausgewertet werden ausschließlich frei zugängliche Seiten; "
            "kostenpflichtige Datenbanken, Bewertungsportale und berufliche Netzwerke sind "
            "nicht dabei — teils aus Kostengründen, teils weil ihre Nutzungsbedingungen "
            "das maschinelle Auslesen untersagen."
        ),
        kopfzeilen=QUELLEN_HEADER,
        zeilen=quellen_zeilen,
        breiten=[34, 26, 20, 12, 13, 46],
        tab_farbe="2E75B6",
    )

    ws_legende = wb.create_sheet(BLATT_LEGENDE)
    excel.schreibe_legende(
        ws_legende,
        formel_zeilen=[
            (
                "Priorität =",
                "( 40 % Passung + 30 % Signalstärke + 30 % Dringlichkeit ) "
                "× Menschen-Bezug × Verlaufs-Bonus × Nachfolge-Bonus",
            ),
            (
                "Woher die Gewichte",
                "Abschnitt 3.1 der Spezifikation verlangt drei Bestandteile: "
                "Zielgruppen-Fit, Signalstärke, zeitliche Dringlichkeit. Die "
                "Verteilung 40/30/30 ist gesetzt und nicht an Vertriebsergebnissen "
                "geeicht — sobald 30 bis 50 Rückmeldungen vorliegen, lässt sie sich "
                "nachziehen.",
            ),
            (
                "Warum multipliziert",
                "Menschen-Bezug und die beiden Boni multiplizieren, statt als weitere "
                "Summanden aufzutreten. Als Summand könnte eine sehr gute Passung ein "
                "fehlendes Kulturkriterium überstimmen — genau die Reihenfolge, die "
                "Abschnitt 5.2 ausschließt.",
            ),
            (
                "Nachfolge-Bonus",
                "+40 %, wenn dieselbe Firma innerhalb von 36 Monaten eine zweite "
                "Personalie meldet. Grundlage: Wangrow, Schepker und Barker 2025 sowie "
                "Pan, Wang und Weisbach 2016 — ein Führungswechsel allein sagt nichts, "
                "erst der Umbau des Teams danach zeigt echten Wandel.",
            ),
        ],
        wertetabellen=_legenden_wertetabellen(scoring_cfg, lauf_cfg),
        beispiel=_legenden_beispiel(kandidaten, scoring_cfg, lauf_cfg),
        kontakt_abschnitte=_legenden_kontakt_abschnitte(config_dir),
    )

    ws_messung = wb.create_sheet(BLATT_TECHNIK)
    _schreibe_messung_blatt(
        ws_messung,
        conn=conn,
        run_id=run_id,
        scoring_cfg=scoring_cfg,
        modelle_cfg=modelle_cfg,
        aufhaenger_pruefsumme=aufhaenger_pruefsumme,
        bewertungs_modelle=bewertungs_modelle,
        bewertungs_pruefsummen=bewertungs_pruefsummen,
        heute=heute,
        betriebsstatus=betriebsstatus,
    )

    pfad = _speichere_atomar(wb, ziel_dir, heute, run_id, bericht_dateiname(config_dir))
    # Only a successfully written report makes a company "gemeldet". Wording
    # generation can fail halfway through; marking earlier would hide a lead
    # that never actually appeared in an operator-visible file.
    for company_id in sorted(erstmals_gemeldete_firmen):
        if effektiver_zustand(conn, company_id) == STATUS_NEU:
            firma_gemeldet(conn, company_id, run_id)
    return pfad


def _neuen_lauf_anlegen(conn: sqlite3.Connection) -> int:
    from datetime import UTC, datetime

    cursor = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe) VALUES (?, 'report')",
        (datetime.now(UTC).isoformat(timespec="seconds"),),
    )
    conn.commit()
    neue_id = cursor.lastrowid
    assert neue_id is not None, "SQLite garantiert lastrowid nach einem INSERT"
    return neue_id


if __name__ == "__main__":
    from scanner.db import connect, init_schema

    verbindung = connect()
    init_schema(verbindung)
    lauf_id = _neuen_lauf_anlegen(verbindung)
    print(f"[report] Lauf {lauf_id} gestartet.")
    ziel_pfad = run(verbindung, lauf_id)
    print(f"[report] Fertig. Bericht liegt unter {ziel_pfad}.")
    verbindung.close()
