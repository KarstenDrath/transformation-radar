"""SQLite access and schema.

One file holds the entire state of the system (ADR-0003). Two rules govern
the schema and neither is negotiable:

1. `findings` is append-only. A raw finding is never modified, never deleted.
   Corrections are new rows in `assessments`, never overwrites.
2. What we learn about a company accumulates in `company_facts` with source
   and date. The `companies` row carries identity only, so a later, better
   figure never erases the earlier one.

Field names follow the schema fixed in ADR-0003 (German) even though code and
comments are English; renaming them now would invalidate every ADR and the
plan file for no functional gain.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

# Bump when the schema changes in a way that needs a migration step.
#
# 10 adds `report_notizen` (ADR-0028). A whole new table needs no migration
# function: the CREATE ... IF NOT EXISTS in SCHEMA above creates it on an
# existing database too, and the version bump below records that it happened.
# 13 adds `review_gruende` (ADR-0036) the same way.
# 14 adds `report_eingaben` (ADR-0039) the same way.
SCHEMA_VERSION = 14

# Never hard-code an absolute path (HDS rule). The database lives beside the
# package, in data/, which .gitignore excludes.
DB_PATH = Path(__file__).resolve().parent.parent / "data" / "scanner.db"


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    """Open the database with the settings every caller needs.

    WAL lets a reader (a report run, a manual query) work while a scan writes.
    Foreign keys are off by default in SQLite and must be enabled per
    connection, otherwise a broken reference fails silently instead of loudly.
    """
    path = db_path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


SCHEMA = """
-- Company identity only. Anything we learn about a company that could change
-- or be corrected lives in company_facts, so no fact is ever overwritten.
CREATE TABLE IF NOT EXISTS companies (
    id                  INTEGER PRIMARY KEY,
    name                TEXT NOT NULL,
    name_normalisiert   TEXT NOT NULL UNIQUE,
    domain              TEXT,
    -- Wikidata item id ("Q123"), verified against the item itself (ADR-0033).
    -- Identity like the domain: found once, never searched again.
    wikidata_id         TEXT,
    erstmals_gesehen    TEXT NOT NULL
);

-- Append-only company knowledge. One row per (attribute, value, source).
-- The current view is NOT simply the newest row: the best source rank wins
-- on conflict, the newest row only breaks a tie (design-signalanhaeufung.md
-- Abschnitt 2 -- a later press mention must never outrank an older official
-- register entry). quelle_rang encodes that ranking so the lookup index can
-- sort by it directly instead of every reader re-deriving it from quelle_typ.
CREATE TABLE IF NOT EXISTS company_facts (
    id                  INTEGER PRIMARY KEY,
    company_id          INTEGER NOT NULL REFERENCES companies(id),
    merkmal             TEXT NOT NULL,
    wert                TEXT NOT NULL,
    quelle_url          TEXT,
    quelle_typ          TEXT NOT NULL,
    quelle_rang         INTEGER NOT NULL,
    konfidenz           REAL,
    festgestellt_am     TEXT NOT NULL,
    run_id              INTEGER REFERENCES runs(id)
);
-- A recognised real-world occurrence ("CEO change, May 2026"), grouping the
-- findings that report it. Required by the customer's data model, section 10:
-- "Aggregation mehrerer Signale zu einem fachlichen Ereignis". Without it,
-- three outlets reporting one event look like three candidates.
CREATE TABLE IF NOT EXISTS events (
    id                  INTEGER PRIMARY KEY,
    company_id          INTEGER NOT NULL REFERENCES companies(id),
    titel               TEXT NOT NULL,
    art                 TEXT,
    erstes_signal_am    TEXT NOT NULL,
    letztes_signal_am   TEXT NOT NULL,
    erstellt_am         TEXT NOT NULL,
    -- Set when the same-company/same-art/window match is itself ambiguous
    -- (design-signalanhaeufung.md Abschnitt 1, "der Grenzfall"): a genuinely
    -- different Vorgang can look identical to the matching rule. Never
    -- guessed away -- flagged for the review queue ADR-0013 already has.
    zusammenfuehrung_offen INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_events_company ON events(company_id);
-- The Ereigniszuordnung runs once per finding; this is that lookup's index.
CREATE INDEX IF NOT EXISTS idx_events_zuordnung
    ON events(company_id, art, letztes_signal_am DESC);

-- APPEND-ONLY. Never update, never delete (ADR-0003).
-- roh_text is the full article text from web_fetch, not the search snippet:
-- the search result carries only url/title/page_age plus encrypted content we
-- cannot read, and the belegzitat check needs real text to search in.
CREATE TABLE IF NOT EXISTS findings (
    id                  INTEGER PRIMARY KEY,
    company_id          INTEGER REFERENCES companies(id),
    event_id            INTEGER REFERENCES events(id),
    titel               TEXT NOT NULL,
    quelle_url          TEXT NOT NULL,
    quelle_domain       TEXT NOT NULL,
    roh_text            TEXT NOT NULL,
    -- Wann der Volltext wegen Fristablauf geleert wurde (Art. 5 Abs. 1 lit. e).
    -- NULL heisst: noch vorhanden. Ohne diese Marke waeren "hatte nie Text" und
    -- "Text am 12. Maerz geloescht" nicht unterscheidbar -- und der zweite Fall
    -- ist der, den man einer Aufsichtsbehoerde zeigen muss.
    text_geloescht_am   TEXT,
    seite_alter         TEXT,
    url_hash            TEXT NOT NULL,
    inhalt_hash         TEXT NOT NULL,
    gefunden_am         TEXT NOT NULL,
    suchauftrag_id      TEXT,
    -- Broad, mechanically determined business trigger. The classifier may
    -- confirm or correct it in assessments.anlassart; keeping both preserves
    -- what collection knew at ingestion time.
    anlassart           TEXT,
    run_id              INTEGER REFERENCES runs(id)
);
-- The database enforces de-duplication, not the application code: a faulty
-- run then still cannot insert a duplicate. url_hash catches the same page,
-- inhalt_hash the same story republished under a different URL.
CREATE UNIQUE INDEX IF NOT EXISTS idx_findings_url_hash ON findings(url_hash);
CREATE UNIQUE INDEX IF NOT EXISTS idx_findings_inhalt_hash ON findings(inhalt_hash);
CREATE INDEX IF NOT EXISTS idx_findings_company ON findings(company_id);

-- Append-only association between an immutable finding and the fachliche
-- occurrence it belongs to. `findings.event_id` remains readable for old
-- databases, but new assignments live here so collection rows are never
-- rewritten after ingestion.
CREATE TABLE IF NOT EXISTS event_findings (
    id                  INTEGER PRIMARY KEY,
    event_id            INTEGER NOT NULL REFERENCES events(id),
    finding_id          INTEGER NOT NULL REFERENCES findings(id),
    zugeordnet_am       TEXT NOT NULL,
    run_id              INTEGER REFERENCES runs(id),
    UNIQUE(finding_id)
);
CREATE INDEX IF NOT EXISTS idx_event_findings_event ON event_findings(event_id);

-- Append-only history of every company assignment a finding ever received
-- (ADR-0020). `findings.company_id` stays the single pointer every other query
-- joins on, but it is now a CACHE of the best assignment, not the record of how
-- it was reached. Without this table, correcting the pattern matcher's mistake
-- on finding 28 (Crespel & Deiters filed under BMW AG) would have destroyed the
-- evidence that the mistake happened -- and CLAUDE.md rule 3 forbids exactly
-- that kind of silent rewrite.
--
-- company_id is nullable here on purpose: "the model looked and found no
-- company" is a real, useful answer that company_facts cannot express, because
-- company_facts.company_id is NOT NULL and therefore needs a company to exist
-- before it can say anything at all.
CREATE TABLE IF NOT EXISTS finding_companies (
    id                  INTEGER PRIMARY KEY,
    finding_id          INTEGER NOT NULL REFERENCES findings(id),
    company_id          INTEGER REFERENCES companies(id),
    -- The raw name as recognised, before normalisation. Kept even when
    -- company_id is NULL so a rejected candidate stays inspectable.
    firmenname          TEXT,
    quelle              TEXT NOT NULL CHECK(quelle IN ('ki', 'regex')),
    ist_gegenstand      INTEGER NOT NULL DEFAULT 1,
    konfidenz           TEXT,
    begruendung         TEXT,
    -- NULL for the mechanical matcher, which has no prompt to checksum. The
    -- two partial indexes below rely on that NULL to tell the sources apart.
    prompt_version      TEXT,
    erkannt_am          TEXT NOT NULL,
    run_id              INTEGER REFERENCES runs(id)
);
-- Two partial indexes rather than one UNIQUE(finding_id, prompt_version,
-- quelle): SQLite treats NULLs as distinct in a unique index, so the regex row
-- (prompt_version IS NULL) would not be de-duplicated at all. Same pattern as
-- idx_assessments_prompt_version.
CREATE UNIQUE INDEX IF NOT EXISTS idx_finding_companies_ki
    ON finding_companies(finding_id, prompt_version)
    WHERE prompt_version IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_finding_companies_regex
    ON finding_companies(finding_id)
    WHERE prompt_version IS NULL;

-- Every judgement, including rejections. assessments.id is the number the
-- customer sees in the report and quotes back in feedback.
CREATE TABLE IF NOT EXISTS assessments (
    id                  INTEGER PRIMARY KEY,
    finding_id          INTEGER NOT NULL REFERENCES findings(id),
    stufe               TEXT NOT NULL,
    ergebnis            TEXT NOT NULL,
    kategorie           TEXT,
    konfidenz           REAL,
    begruendung         TEXT,
    belegzitat          TEXT,
    belegzitat_geprueft INTEGER NOT NULL DEFAULT 0,
    sensibel            INTEGER NOT NULL DEFAULT 0,
    modell              TEXT,
    prompt_version      TEXT,
    anlassart           TEXT,
    firma_name          TEXT,
    firma_status        TEXT,
    bewertet_am         TEXT NOT NULL,
    run_id              INTEGER REFERENCES runs(id)
);
CREATE INDEX IF NOT EXISTS idx_assessments_finding ON assessments(finding_id);
CREATE INDEX IF NOT EXISTS idx_assessments_stufe ON assessments(stufe, ergebnis);
CREATE UNIQUE INDEX IF NOT EXISTS idx_assessments_prompt_version
    ON assessments(finding_id, stufe, prompt_version)
    WHERE prompt_version IS NOT NULL;

-- Human decisions. A correction is a new row, never an edit, so the trail of
-- who decided what and when stays readable (ADR-0013).
CREATE TABLE IF NOT EXISTS review_decisions (
    id                  INTEGER PRIMARY KEY,
    assessment_id       INTEGER NOT NULL REFERENCES assessments(id),
    entscheidung        TEXT NOT NULL,
    begruendung         TEXT,
    entschieden_von     TEXT NOT NULL,
    entschieden_am      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_review_assessment ON review_decisions(assessment_id);

-- The commercial learning loop. Reviews answer whether a classification was
-- accepted; sales_outcomes records what happened afterwards. Keeping those
-- concepts separate prevents a good model judgement from being labelled
-- "wrong" merely because a sales conversation did not convert.
CREATE TABLE IF NOT EXISTS sales_outcomes (
    id                  INTEGER PRIMARY KEY,
    assessment_id       INTEGER NOT NULL REFERENCES assessments(id),
    company_id          INTEGER REFERENCES companies(id),
    outcome             TEXT NOT NULL,
    notiz               TEXT,
    erfasst_von         TEXT NOT NULL,
    erfasst_am          TEXT NOT NULL,
    run_id              INTEGER REFERENCES runs(id)
);
CREATE INDEX IF NOT EXISTS idx_sales_outcomes_assessment
    ON sales_outcomes(assessment_id, erfasst_am DESC);
CREATE INDEX IF NOT EXISTS idx_sales_outcomes_company
    ON sales_outcomes(company_id, erfasst_am DESC);

-- The reader's free-text note from the workbook column "Ihre Notiz" (ADR-0028).
--
-- Keyed on finding_id, not assessment_id, and that is the whole point: a
-- finding is immutable, an assessment is replaced whenever the prompt changes.
-- Keyed on the assessment, every note would have been lost by the re-run that
-- ADR-0027 triggered -- exactly when the accumulated notes are worth most.
--
-- Append-only like every other human record here. The current note is the
-- newest row for a finding; earlier ones stay readable, so an accidental
-- overwrite in Excel does not destroy what was written last week.
CREATE TABLE IF NOT EXISTS report_notizen (
    id                  INTEGER PRIMARY KEY,
    finding_id          INTEGER NOT NULL REFERENCES findings(id),
    notiz               TEXT NOT NULL,
    erfasst_von         TEXT NOT NULL,
    erfasst_am          TEXT NOT NULL,
    run_id              INTEGER REFERENCES runs(id)
);
CREATE INDEX IF NOT EXISTS idx_report_notizen_finding
    ON report_notizen(finding_id, id DESC);

-- The reason behind a decision, as a key from config/ablehnungsgruende.yaml
-- (ADR-0036). Its own table rather than a column on review_decisions: a reason
-- picked or corrected after the decision would otherwise have to be recorded as a
-- second decision, and that double-counts the calibration data (ADR-0012).
-- Keyed on the finding and append-only for the same reasons as report_notizen;
-- an empty `grund` means "cleared".
CREATE TABLE IF NOT EXISTS review_gruende (
    id                  INTEGER PRIMARY KEY,
    finding_id          INTEGER NOT NULL REFERENCES findings(id),
    grund               TEXT NOT NULL,
    erfasst_von         TEXT NOT NULL,
    erfasst_am          TEXT NOT NULL,
    run_id              INTEGER REFERENCES runs(id)
);
CREATE INDEX IF NOT EXISTS idx_review_gruende_finding
    ON review_gruende(finding_id, id DESC);

-- Free-text working fields from the workbook that steer the follow-up of a
-- case: who leads it ("lead") and what comes next ("naechster_schritt"),
-- ADR-0039. One table with a `feld` column rather than one table per field:
-- neither field is counted or calibrated against, so they need no shape of
-- their own, and a further working column needs no further table. Keyed on
-- the finding and append-only like report_notizen; an empty `wert` means
-- "cleared".
CREATE TABLE IF NOT EXISTS report_eingaben (
    id                  INTEGER PRIMARY KEY,
    finding_id          INTEGER NOT NULL REFERENCES findings(id),
    feld                TEXT NOT NULL,
    wert                TEXT NOT NULL,
    erfasst_von         TEXT NOT NULL,
    erfasst_am          TEXT NOT NULL,
    run_id              INTEGER REFERENCES runs(id)
);
CREATE INDEX IF NOT EXISTS idx_report_eingaben_finding
    ON report_eingaben(finding_id, feld, id DESC);

-- Generated wording is cached separately from the judgement. Re-exporting a
-- report must not spend money again, and changing the wording prompt must not
-- mutate the historical assessment it was based on.
CREATE TABLE IF NOT EXISTS generated_texts (
    id                  INTEGER PRIMARY KEY,
    assessment_id       INTEGER NOT NULL REFERENCES assessments(id),
    art                 TEXT NOT NULL,
    prompt_version      TEXT NOT NULL,
    modell              TEXT NOT NULL,
    text                TEXT NOT NULL,
    erstellt_am         TEXT NOT NULL,
    run_id              INTEGER REFERENCES runs(id),
    UNIQUE(assessment_id, art, prompt_version)
);
CREATE INDEX IF NOT EXISTS idx_generated_texts_lookup
    ON generated_texts(assessment_id, art, prompt_version);

-- Separate table so personal data can be deleted without destroying the
-- company's signal history (ADR-0007, PRIVACY.md).
-- Personal data, and the only table in this database that holds it on purpose.
-- Written exclusively by `scanner ansprechpartner` (never by `scanner run`), so
-- a row exists only for a person somebody actually intends to call. Every row
-- carries its own absolute deletion date (ADR-0007 addendum, PRIVACY.md).
-- Das Ergebnis der Rechtsprüfung je Firmendomain (ADR-0032).
--
-- Gespeichert, weil sie sonst bei jedem Lauf für jede Firma neu liefe: drei
-- bis fünf HTTP-Abrufe je Domain, die sich Woche für Woche wiederholen und an
-- deren Ergebnis sich selten etwas ändert. Gespeichert wird auch ein NEIN --
-- gerade das: Eine Domain, die maschinelles Lesen untersagt, darf nicht bei
-- jedem Lauf erneut gefragt werden, ob sie es immer noch tut.
--
-- `gueltig_bis` erzwingt die Wiedervorlage. Ein Nutzungsvorbehalt kann
-- nachträglich erklärt werden, und eine Prüfung von vor einem Jahr ist keine.
CREATE TABLE IF NOT EXISTS firmenseiten_pruefung (
    id               INTEGER PRIMARY KEY,
    domain           TEXT NOT NULL UNIQUE,
    lesen_erlaubt    INTEGER NOT NULL,
    grund            TEXT NOT NULL,
    -- Der Wortlaut der Fundstelle, wenn es eine gibt. Ohne ihn ist ein Nein
    -- nicht überprüfbar und niemand kann beurteilen, ob es noch stimmt.
    fundstelle       TEXT,
    fundstelle_url   TEXT,
    geprueft_am      TEXT NOT NULL,
    gueltig_bis      TEXT NOT NULL
);

-- When a company was last looked up for key figures outside the article
-- (ADR-0033): on its website or in Wikidata. The ledger exists for the same
-- reason as the 'kennzahlen' rows in generated_texts -- most lookups leave
-- something missing, and without a record every run would pay for the same
-- lookup again. Recorded per company, not per finding, because the website
-- and the Wikidata item belong to the company. Appended, never updated: the
-- newest row per (company, quelle) decides when to ask again.
CREATE TABLE IF NOT EXISTS kennzahlen_abfragen (
    id               INTEGER PRIMARY KEY,
    company_id       INTEGER NOT NULL REFERENCES companies(id),
    quelle           TEXT NOT NULL,
    prompt_version   TEXT,
    -- JSON object of what was stored, '{}' for nothing. Why it stayed empty
    -- goes into `grund` (no domain, reading not allowed, no figures on page).
    ergebnis         TEXT NOT NULL,
    grund            TEXT,
    abgefragt_am     TEXT NOT NULL,
    run_id           INTEGER REFERENCES runs(id)
);
CREATE INDEX IF NOT EXISTS idx_kennzahlen_abfragen_firma
    ON kennzahlen_abfragen(company_id, quelle, abgefragt_am DESC);

CREATE TABLE IF NOT EXISTS contacts (
    id                  INTEGER PRIMARY KEY,
    company_id          INTEGER NOT NULL REFERENCES companies(id),
    -- Which article the name came from. Without it the report can only show
    -- "the newest contact of this company", which attaches a July CFO to a
    -- November candidate together with a link to the wrong article.
    finding_id          INTEGER REFERENCES findings(id),
    name                TEXT NOT NULL,
    name_normalisiert   TEXT,
    rolle               TEXT,
    quelle_url          TEXT NOT NULL,
    -- The sentence the name was read from, checked verbatim against the stored
    -- article text. An unverifiable name is a hallucinated name.
    belegzitat          TEXT,
    belegzitat_geprueft INTEGER NOT NULL DEFAULT 0,
    modell              TEXT,
    prompt_version      TEXT,
    -- Absolute date, not a duration: a stored duration would silently extend
    -- itself every time the retention rule is edited.
    loeschen_ab         TEXT,
    run_id              INTEGER,
    -- Woher der Name stammt: 'artikel' aus dem gespeicherten Meldungstext,
    -- 'firmenseite' von der Website des Unternehmens (ADR-0032). Die beiden
    -- sind unterschiedlich verlässlich und unterschiedlich alt; wer anruft,
    -- muss das sehen können.
    herkunft            TEXT NOT NULL DEFAULT 'artikel',
    -- Tag des Abrufs bei 'firmenseite'. Bei 'artikel' bleibt das Feld leer:
    -- Dort ist das Alter das der Meldung, und das steht am Fund.
    abgerufen_am        TEXT,
    ermittelt_am        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_contacts_company ON contacts(company_id);
-- The indexes on finding_id and loeschen_ab are NOT here: on an existing
-- database this script runs BEFORE the v7->v8 migration adds those columns,
-- and indexing a column that does not exist yet aborts the whole script. They
-- live in _erstelle_aktuelle_indizes(), which runs after the migrations.

-- Objections under Art. 21 GDPR. Lives in the database and NOT in config/,
-- because config/ is versioned in git and a name hash committed there would be
-- permanent in the repository history -- the exact opposite of honouring an
-- objection. Only hashes are stored: enough to recognise a name, not enough to
-- reconstruct a list of who objected.
--
-- Scoped per company on purpose. A global block on "Michael Müller" would
-- silence every Michael Müller in Germany, which is neither what the person
-- asked for nor something we may decide on their behalf.
CREATE TABLE IF NOT EXISTS contact_sperren (
    id                  INTEGER PRIMARY KEY,
    company_id          INTEGER NOT NULL REFERENCES companies(id),
    name_hash           TEXT NOT NULL,
    rohname_hash        TEXT,
    grund               TEXT,
    erfasst_am          TEXT NOT NULL,
    UNIQUE (company_id, name_hash)
);
CREATE INDEX IF NOT EXISTS idx_contact_sperren_company ON contact_sperren(company_id);

-- Nachweis der Löschungen (Art. 5 Abs. 2 DSGVO, Rechenschaftspflicht).
--
-- Eine Löschregel, die niemand belegen kann, ist im Prüfungsfall keine. Diese
-- Tabelle hält je Durchgang und Datenart fest, wie viel entfernt wurde und nach
-- welcher Frist. Sie wird selbst NIE gelöscht: Sie enthält keine Personendaten,
-- sondern ausschließlich Zahlen -- und sie ist der Beleg dafür, dass die
-- Personendaten verschwunden sind.
--
-- Die Frist wird mitgeschrieben, nicht nur die Zahl. Wird sie später geändert,
-- bleibt nachvollziehbar, unter welcher Regel ein früherer Lauf gearbeitet hat;
-- sonst behauptet die Konfiguration von heute etwas über die Vergangenheit.
CREATE TABLE IF NOT EXISTS loeschlaeufe (
    id                  INTEGER PRIMARY KEY,
    ausgefuehrt_am      TEXT NOT NULL,
    datenart            TEXT NOT NULL,
    anzahl              INTEGER NOT NULL,
    frist_tage          INTEGER,
    run_id              INTEGER REFERENCES runs(id)
);
CREATE INDEX IF NOT EXISTS idx_loeschlaeufe_zeit ON loeschlaeufe(ausgefuehrt_am);

-- One row per run, written even when the run fails. Without it a crashed run
-- is indistinguishable from a run that found nothing.
CREATE TABLE IF NOT EXISTS runs (
    id                  INTEGER PRIMARY KEY,
    gestartet_am        TEXT NOT NULL,
    beendet_am          TEXT,
    stufe               TEXT NOT NULL,
    gefunden            INTEGER NOT NULL DEFAULT 0,
    klassifiziert       INTEGER NOT NULL DEFAULT 0,
    durchgekommen       INTEGER NOT NULL DEFAULT 0,
    suchen              INTEGER NOT NULL DEFAULT 0,
    kosten_usd          REAL NOT NULL DEFAULT 0.0,
    abbruchgrund        TEXT,
    status              TEXT NOT NULL DEFAULT 'running'
                        CHECK(status IN ('running', 'completed', 'partial', 'failed'))
);

-- Operational ledger. These rows are append-only attempts, not mutable
-- summaries: a retry receives the next versuch number and therefore leaves
-- the reason for the earlier failure auditable. The pipeline owns redaction;
-- the length check is a final guard against accidentally persisting prompts,
-- full documents or provider responses here.
CREATE TABLE IF NOT EXISTS stage_attempts (
    id                  INTEGER PRIMARY KEY,
    run_id              INTEGER NOT NULL REFERENCES runs(id),
    stufe               TEXT NOT NULL,
    versuch             INTEGER NOT NULL CHECK(versuch >= 1),
    status              TEXT NOT NULL CHECK(status IN (
                            'running', 'success', 'empty', 'retryable_error',
                            'permanent_error', 'quarantined', 'skipped'
                        )),
    gestartet_am        TEXT NOT NULL,
    beendet_am          TEXT,
    items_in            INTEGER NOT NULL DEFAULT 0 CHECK(items_in >= 0),
    items_out           INTEGER NOT NULL DEFAULT 0 CHECK(items_out >= 0),
    fehlerklasse        TEXT,
    fehlermeldung       TEXT CHECK(fehlermeldung IS NULL OR length(fehlermeldung) <= 500),
    UNIQUE(run_id, stufe, versuch)
);
CREATE INDEX IF NOT EXISTS idx_stage_attempts_run_stufe
    ON stage_attempts(run_id, stufe);

CREATE TABLE IF NOT EXISTS source_attempts (
    id                  INTEGER PRIMARY KEY,
    run_id              INTEGER NOT NULL REFERENCES runs(id),
    source_id           TEXT NOT NULL,
    task_id             TEXT,
    connector           TEXT NOT NULL,
    versuch             INTEGER NOT NULL CHECK(versuch >= 1),
    status              TEXT NOT NULL CHECK(status IN (
                            'running', 'success', 'empty', 'retryable_error',
                            'permanent_error', 'quarantined', 'skipped'
                        )),
    gestartet_am        TEXT NOT NULL,
    beendet_am          TEXT,
    datensaetze         INTEGER NOT NULL DEFAULT 0 CHECK(datensaetze >= 0),
    http_status         INTEGER CHECK(http_status IS NULL OR http_status BETWEEN 100 AND 599),
    fehlerklasse        TEXT,
    request_id          TEXT,
    fehlermeldung       TEXT CHECK(fehlermeldung IS NULL OR length(fehlermeldung) <= 500)
);
CREATE INDEX IF NOT EXISTS idx_source_attempts_source_beendet
    ON source_attempts(source_id, beendet_am DESC);

-- One isolated classification/report attempt for one stored object. This is
-- what lets a resumed run skip successful items without treating a single
-- malformed article or model answer as a failure of the whole stage.
CREATE TABLE IF NOT EXISTS item_attempts (
    id                  INTEGER PRIMARY KEY,
    run_id              INTEGER NOT NULL REFERENCES runs(id),
    stufe               TEXT NOT NULL,
    object_type         TEXT NOT NULL,
    object_id           INTEGER NOT NULL,
    versuch             INTEGER NOT NULL CHECK(versuch >= 1),
    status              TEXT NOT NULL CHECK(status IN (
                            'running', 'success', 'empty', 'retryable_error',
                            'permanent_error', 'quarantined', 'skipped'
                        )),
    fehlerklasse        TEXT,
    fehlermeldung       TEXT CHECK(fehlermeldung IS NULL OR length(fehlermeldung) <= 500),
    gestartet_am        TEXT NOT NULL,
    beendet_am          TEXT,
    UNIQUE(run_id, stufe, object_type, object_id, versuch)
);
CREATE INDEX IF NOT EXISTS idx_item_attempts_object
    ON item_attempts(run_id, stufe, object_type, object_id);

-- One row per state change, never an edit -- the current state is the
-- newest row (design-signalanhaeufung.md Abschnitt 4). Deliberately not a
-- field on companies: that would be overwritten and breaks the module
-- docstring's rule above ("companies row carries identity only").
-- zustand: neu | gemeldet | entschieden | ruhend. No gueltig_bis: the
-- open end is derived at read time, the same choice already made for
-- company_facts.
CREATE TABLE IF NOT EXISTS company_status (
    id                  INTEGER PRIMARY KEY,
    company_id          INTEGER NOT NULL REFERENCES companies(id),
    zustand             TEXT NOT NULL,
    grund               TEXT,
    gueltig_ab          TEXT NOT NULL,
    run_id              INTEGER REFERENCES runs(id)
);
CREATE INDEX IF NOT EXISTS idx_company_status_aktuell
    ON company_status(company_id, gueltig_ab DESC);

-- Hand-labelled cases, each pointing at a real finding of ours rather than an
-- invented example (ADR-0006). This is what makes improvement measurable.
CREATE TABLE IF NOT EXISTS evals (
    id                  INTEGER PRIMARY KEY,
    finding_id          INTEGER NOT NULL REFERENCES findings(id),
    label_kategorie     TEXT,
    label_ergebnis      TEXT NOT NULL,
    gelabelt_von        TEXT NOT NULL,
    gelabelt_am         TEXT NOT NULL,
    notiz               TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_evals_finding ON evals(finding_id);

CREATE TABLE IF NOT EXISTS schema_version (
    version             INTEGER NOT NULL
);
"""


def _spalten(conn: sqlite3.Connection, tabelle: str) -> set[str]:
    """Column names of a table, via PRAGMA table_info.

    Needed because CREATE TABLE IF NOT EXISTS only ever adds a whole new
    table -- on a database that already has `tabelle` in an older shape, it
    silently does nothing, and a query against a column that migration was
    supposed to add would fail with no clue why. This is how the migration
    below checks what still needs doing before touching anything.
    """
    return {row[1] for row in conn.execute(f"PRAGMA table_info({tabelle})")}


def _migriere_v1_zu_v2(conn: sqlite3.Connection) -> None:
    """The one migration this project has so far: version 1 to 2.

    Deliberately not a framework (project instruction: no migration
    library) -- a database is either still on version 1, in which case
    every step below runs once, or it already has these columns, in which
    case each step is skipped on its own. Both ALTER TABLE statements need
    an explicit DEFAULT: SQLite refuses to add a NOT NULL column to a
    non-empty table without one.
    """
    if "quelle_rang" not in _spalten(conn, "company_facts"):
        # Default 4 (modell_ableitung, the weakest rank) only covers the
        # instant of the ALTER TABLE itself; the UPDATE right after replaces
        # it with the rank the row's own quelle_typ actually earns, so no
        # historical fact is silently downgraded to the weakest source.
        conn.execute("ALTER TABLE company_facts ADD COLUMN quelle_rang INTEGER NOT NULL DEFAULT 4")
        conn.execute(
            """UPDATE company_facts SET quelle_rang = CASE quelle_typ
                   WHEN 'amtlich' THEN 1
                   WHEN 'unternehmen_selbst' THEN 2
                   WHEN 'presse' THEN 3
                   WHEN 'modell_ableitung' THEN 4
                   ELSE 4
               END"""
        )
        # The old index sorted "newest wins"; rebuilding it is what makes
        # the "best rank wins" read in anhaeufung.gueltiger_wert() correct
        # instead of merely possible.
        conn.execute("DROP INDEX IF EXISTS idx_company_facts_lookup")
        conn.execute(
            """CREATE INDEX idx_company_facts_lookup
                   ON company_facts(company_id, merkmal, quelle_rang, festgestellt_am DESC)"""
        )

    if "zusammenfuehrung_offen" not in _spalten(conn, "events"):
        conn.execute(
            "ALTER TABLE events ADD COLUMN zusammenfuehrung_offen INTEGER NOT NULL DEFAULT 0"
        )


def _migriere_v2_zu_v3(conn: sqlite3.Connection) -> None:
    """Add trigger, replay and sales-learning fields without rewriting data."""
    if "anlassart" not in _spalten(conn, "findings"):
        conn.execute("ALTER TABLE findings ADD COLUMN anlassart TEXT")

    assessment_spalten = _spalten(conn, "assessments")
    for name in ("anlassart", "firma_name", "firma_status"):
        if name not in assessment_spalten:
            conn.execute(f"ALTER TABLE assessments ADD COLUMN {name} TEXT")

    # Old classify rows already carry prompt_version. A partial unique index
    # leaves deterministic rule rows (prompt_version NULL) append-compatible.
    conn.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_assessments_prompt_version
               ON assessments(finding_id, stufe, prompt_version)
               WHERE prompt_version IS NOT NULL"""
    )


def _migriere_v3_zu_v4(conn: sqlite3.Connection) -> None:
    """Move future event assignments out of append-only findings.

    Existing `findings.event_id` values stay untouched and readable. Copying
    them is safe and additive; the compatibility fallback in readers also
    covers a database whose legacy reference is NULL.
    """
    conn.execute(
        """CREATE TABLE IF NOT EXISTS event_findings (
               id INTEGER PRIMARY KEY,
               event_id INTEGER NOT NULL REFERENCES events(id),
               finding_id INTEGER NOT NULL REFERENCES findings(id),
               zugeordnet_am TEXT NOT NULL,
               run_id INTEGER REFERENCES runs(id),
               UNIQUE(finding_id)
           )"""
    )


def _migriere_v4_zu_v5(conn: sqlite3.Connection) -> None:
    """Add resumable run state and append-only stage/source attempts.

    A completed historical run with an error but any persisted result is
    partial, not failed. An unfinished historical row remains running because
    the database alone cannot prove whether its process is still alive.
    """
    if "status" not in _spalten(conn, "runs"):
        conn.execute(
            """ALTER TABLE runs ADD COLUMN status TEXT NOT NULL DEFAULT 'running'
               CHECK(status IN ('running', 'completed', 'partial', 'failed'))"""
        )

    conn.execute(
        """UPDATE runs
           SET status = CASE
               WHEN beendet_am IS NULL THEN 'running'
               WHEN abbruchgrund IS NULL OR trim(abbruchgrund) = '' THEN 'completed'
               WHEN gefunden > 0 OR klassifiziert > 0 OR durchgekommen > 0 OR suchen > 0
                   THEN 'partial'
               ELSE 'failed'
           END
           WHERE status = 'running' AND beendet_am IS NOT NULL"""
    )

    conn.execute(
        """CREATE TABLE IF NOT EXISTS stage_attempts (
               id INTEGER PRIMARY KEY,
               run_id INTEGER NOT NULL REFERENCES runs(id),
               stufe TEXT NOT NULL,
               versuch INTEGER NOT NULL CHECK(versuch >= 1),
               status TEXT NOT NULL CHECK(status IN (
                   'running', 'success', 'empty', 'retryable_error',
                   'permanent_error', 'quarantined', 'skipped'
               )),
               gestartet_am TEXT NOT NULL,
               beendet_am TEXT,
               items_in INTEGER NOT NULL DEFAULT 0 CHECK(items_in >= 0),
               items_out INTEGER NOT NULL DEFAULT 0 CHECK(items_out >= 0),
               fehlerklasse TEXT,
               fehlermeldung TEXT
                   CHECK(fehlermeldung IS NULL OR length(fehlermeldung) <= 500),
               UNIQUE(run_id, stufe, versuch)
           )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS source_attempts (
               id INTEGER PRIMARY KEY,
               run_id INTEGER NOT NULL REFERENCES runs(id),
               source_id TEXT NOT NULL,
               task_id TEXT,
               connector TEXT NOT NULL,
               versuch INTEGER NOT NULL CHECK(versuch >= 1),
               status TEXT NOT NULL CHECK(status IN (
                   'running', 'success', 'empty', 'retryable_error',
                   'permanent_error', 'quarantined', 'skipped'
               )),
               gestartet_am TEXT NOT NULL,
               beendet_am TEXT,
               datensaetze INTEGER NOT NULL DEFAULT 0 CHECK(datensaetze >= 0),
               http_status INTEGER
                   CHECK(http_status IS NULL OR http_status BETWEEN 100 AND 599),
               fehlerklasse TEXT,
               request_id TEXT,
               fehlermeldung TEXT
                   CHECK(fehlermeldung IS NULL OR length(fehlermeldung) <= 500)
           )"""
    )


def _migriere_v5_zu_v6(conn: sqlite3.Connection) -> None:
    """Add item-level attempts for isolated classification and reporting."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS item_attempts (
               id INTEGER PRIMARY KEY,
               run_id INTEGER NOT NULL REFERENCES runs(id),
               stufe TEXT NOT NULL,
               object_type TEXT NOT NULL,
               object_id INTEGER NOT NULL,
               versuch INTEGER NOT NULL CHECK(versuch >= 1),
               status TEXT NOT NULL CHECK(status IN (
                   'running', 'success', 'empty', 'retryable_error',
                   'permanent_error', 'quarantined', 'skipped'
               )),
               fehlerklasse TEXT,
               fehlermeldung TEXT
                   CHECK(fehlermeldung IS NULL OR length(fehlermeldung) <= 500),
               gestartet_am TEXT NOT NULL,
               beendet_am TEXT,
               UNIQUE(run_id, stufe, object_type, object_id, versuch)
           )"""
    )
    conn.execute(
        """INSERT OR IGNORE INTO event_findings
               (event_id, finding_id, zugeordnet_am, run_id)
           SELECT event_id, id, gefunden_am, run_id
           FROM findings
           WHERE event_id IS NOT NULL"""
    )


def _migriere_v6_zu_v7(conn: sqlite3.Connection) -> None:
    """Backfill the existing pattern-matcher assignments as history (ADR-0020).

    CREATE TABLE IF NOT EXISTS in SCHEMA already made the table; what this adds
    is the past. Every finding that currently carries a company_id got it from
    scanner.collect.erkenne_firmenname, so each one becomes a quelle='regex'
    row. Without this backfill the first identify run would look like the
    company assignments had always been the model's -- and the whole point of
    the table is to be able to show what the matcher decided BEFORE the model
    corrected it.

    Findings with company_id IS NULL get no row: "the matcher found nothing"
    and "nobody has looked yet" are different states, and inventing a row for
    the first would make identify's own work look already done.
    """
    conn.execute(
        """INSERT OR IGNORE INTO finding_companies
               (finding_id, company_id, firmenname, quelle, ist_gegenstand,
                konfidenz, begruendung, prompt_version, erkannt_am, run_id)
           SELECT f.id, f.company_id, c.name, 'regex', 1, NULL,
                  'Rückwirkend eingetragen bei der Umstellung auf Schema 7: '
                  || 'Zuordnung stammt aus dem Muster-Erkenner der Erfassung.',
                  NULL, f.gefunden_am, f.run_id
           FROM findings f
           JOIN companies c ON c.id = f.company_id
           WHERE f.company_id IS NOT NULL"""
    )


def _migriere_v7_zu_v8(conn: sqlite3.Connection) -> None:
    """Give `contacts` the fields the on-demand lookup needs (ADR-0007 addendum).

    CREATE TABLE IF NOT EXISTS in SCHEMA does nothing to a table that already
    exists, so every new column has to be added explicitly here. `contact_sperren`
    is a whole new table and therefore already handled by SCHEMA.

    Existing rows keep loeschen_ab = NULL rather than being backdated to an
    expired date. There are none in practice (the stage never ran), but were
    there any, silently deleting them on the next call would destroy data the
    deletion rule never covered while it did not exist.
    """
    vorhandene = {zeile[1] for zeile in conn.execute("PRAGMA table_info(contacts)")}
    neue_spalten = (
        ("finding_id", "INTEGER REFERENCES findings(id)"),
        ("name_normalisiert", "TEXT"),
        ("belegzitat", "TEXT"),
        ("belegzitat_geprueft", "INTEGER NOT NULL DEFAULT 0"),
        ("modell", "TEXT"),
        ("prompt_version", "TEXT"),
        ("loeschen_ab", "TEXT"),
        ("run_id", "INTEGER"),
    )
    for name, typ in neue_spalten:
        if name not in vorhandene:
            conn.execute(f"ALTER TABLE contacts ADD COLUMN {name} {typ}")


def _migriere_v8_zu_v9(conn: sqlite3.Connection) -> None:
    """Mark on each finding when its article text was cleared (Art. 5(1)(e)).

    `loeschlaeufe` is a whole new table and therefore already covered by SCHEMA;
    only the column has to be added here, because CREATE TABLE IF NOT EXISTS
    leaves an existing table untouched.

    Why a marker and not simply an empty text: without it, "no text" and "text
    deleted on 12 March" look identical, and the second is what has to be shown
    to a supervisory authority. It also separates the two cases operationally --
    a finding that never carried text is a collection problem, one whose text
    expired is the deletion rule working as designed.

    Existing rows stay NULL rather than being backdated. None of them has been
    through a deletion run, and claiming otherwise would put a false statement
    into the very records that exist to prove what happened.
    """
    vorhandene = {zeile[1] for zeile in conn.execute("PRAGMA table_info(findings)")}
    if "text_geloescht_am" not in vorhandene:
        conn.execute("ALTER TABLE findings ADD COLUMN text_geloescht_am TEXT")


def _migriere_v10_zu_v11(conn: sqlite3.Connection) -> None:
    """Record where a contact came from (ADR-0032).

    `firmenseiten_pruefung` is a whole new table and therefore already covered
    by SCHEMA; only the two columns have to be added here.

    Existing rows default to 'artikel', and that is a statement of fact rather
    than a convenience: every name stored before 13.09.2026 was read from an
    article text, because no other source existed.
    """
    vorhandene = {zeile[1] for zeile in conn.execute("PRAGMA table_info(contacts)")}
    if "herkunft" not in vorhandene:
        conn.execute("ALTER TABLE contacts ADD COLUMN herkunft TEXT NOT NULL DEFAULT 'artikel'")
    if "abgerufen_am" not in vorhandene:
        conn.execute("ALTER TABLE contacts ADD COLUMN abgerufen_am TEXT")


def _migriere_v11_zu_v12(conn: sqlite3.Connection) -> None:
    """Key figures from website and Wikidata (ADR-0033).

    `kennzahlen_abfragen` is a whole new table and therefore already covered by
    SCHEMA; only the identity column on companies has to be added here.
    """
    if "wikidata_id" not in _spalten(conn, "companies"):
        conn.execute("ALTER TABLE companies ADD COLUMN wikidata_id TEXT")


def _erstelle_aktuelle_indizes(conn: sqlite3.Connection) -> None:
    """Create indexes whose columns may not exist until after a migration."""
    conn.execute("CREATE INDEX IF NOT EXISTS idx_contacts_finding ON contacts(finding_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_contacts_loeschen ON contacts(loeschen_ab)")
    conn.execute(
        """CREATE INDEX IF NOT EXISTS idx_company_facts_lookup
               ON company_facts(company_id, merkmal, quelle_rang, festgestellt_am DESC)"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_event_findings_event ON event_findings(event_id)")
    conn.execute(
        """CREATE INDEX IF NOT EXISTS idx_stage_attempts_run_stufe
               ON stage_attempts(run_id, stufe)"""
    )
    conn.execute(
        """CREATE INDEX IF NOT EXISTS idx_source_attempts_source_beendet
               ON source_attempts(source_id, beendet_am DESC)"""
    )
    conn.execute(
        """CREATE INDEX IF NOT EXISTS idx_item_attempts_object
               ON item_attempts(run_id, stufe, object_type, object_id)"""
    )
    conn.execute(
        """CREATE INDEX IF NOT EXISTS idx_finding_companies_finding
               ON finding_companies(finding_id, id DESC)"""
    )


def init_schema(conn: sqlite3.Connection) -> None:
    """Create every table and index, then migrate an older database forward.

    Safe to call on an existing database at any past supported version:
    CREATE ... IF NOT EXISTS adds whole tables, and the explicit migrations
    add columns to tables that already existed. Migrations run sequentially;
    a v1 database therefore receives every change through v6.
    """
    # Reject a database from newer code before CREATE IF NOT EXISTS can make
    # even additive changes to it. Forward compatibility must be read-only.
    hat_versionstabelle = conn.execute(
        """SELECT 1 FROM sqlite_master
           WHERE type = 'table' AND name = 'schema_version'"""
    ).fetchone()
    if hat_versionstabelle is not None:
        vorhandene_zeile = conn.execute("SELECT version FROM schema_version").fetchone()
        if vorhandene_zeile is not None and vorhandene_zeile[0] > SCHEMA_VERSION:
            raise RuntimeError(
                f"Datenbank-Schema {vorhandene_zeile[0]} ist neuer als der Code "
                f"({SCHEMA_VERSION}). Bitte neueren Code verwenden."
            )

    conn.executescript(SCHEMA)
    row = conn.execute("SELECT version FROM schema_version").fetchone()
    if row is None:
        conn.execute("INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,))
        gespeicherte_version = SCHEMA_VERSION
    else:
        gespeicherte_version = row[0]

    if gespeicherte_version < SCHEMA_VERSION:
        if gespeicherte_version < 2:
            _migriere_v1_zu_v2(conn)
        if gespeicherte_version < 3:
            _migriere_v2_zu_v3(conn)
        if gespeicherte_version < 4:
            _migriere_v3_zu_v4(conn)
        if gespeicherte_version < 5:
            _migriere_v4_zu_v5(conn)
        if gespeicherte_version < 6:
            _migriere_v5_zu_v6(conn)
        if gespeicherte_version < 7:
            _migriere_v6_zu_v7(conn)
        if gespeicherte_version < 8:
            _migriere_v7_zu_v8(conn)
        if gespeicherte_version < 9:
            _migriere_v8_zu_v9(conn)
        if gespeicherte_version < 11:
            _migriere_v10_zu_v11(conn)
        if gespeicherte_version < 12:
            _migriere_v11_zu_v12(conn)
        conn.execute("UPDATE schema_version SET version = ?", (SCHEMA_VERSION,))
    _erstelle_aktuelle_indizes(conn)
    conn.commit()


def table_names(conn: sqlite3.Connection) -> list[str]:
    """Sorted list of tables — used by the acceptance check for step 1."""
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    )
    return sorted(r[0] for r in rows)
