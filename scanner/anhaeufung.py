"""Signal-Anhaeufung: turn single findings into a growing company file.

Implements Abschnitte 1, 2 and 4 of docs/recherche/design-signalanhaeufung.md:

1. **Events** group findings of the same company and Anlassart into one
   occurrence instead of counting three outlets as three candidates.
2. **Firmenwissen** (company_facts) resolves contradictions by source rank,
   not recency -- an older official register entry always beats a newer
   press mention (the Magirus/Mutares case, anlass-mengen.md Grenze 7).
3. **Firmenzustand** (company_status) tracks neu/gemeldet/entschieden/ruhend
   as append-only rows, so a rejected company does not resurface as "new"
   every week.

`run()` prefers the classifier's corrected Anlassart, then the broad Anlassart
recorded on the finding. Older web-search rows fall back to `suchauftrag_id`
and config/suchauftraege.yaml; direct-fetch rows from the stabilised collector
use the explicit `direkt:<art>` namespace.
Rows from older collectors with neither value remain unassigned rather than
being guessed into an event.

Every constant lives in config/anhaeufung.yaml (Projektregel 4), each
marked "begruendet" or "gesetzt".
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from scanner.claude import lade_yaml

# Firmenzustand -- vier Werte, nie mehr (Abschnitt 4).
STATUS_NEU = "neu"
STATUS_GEMELDET = "gemeldet"
STATUS_ENTSCHIEDEN = "entschieden"
STATUS_RUHEND = "ruhend"


def _jetzt_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def lade_config() -> dict[str, Any]:
    return lade_yaml("anhaeufung.yaml")


def _parse_datum(wert: str) -> datetime:
    """Parse an ISO-ish date/datetime string into an aware UTC datetime.

    Mirrors collect.py's _zu_alt tolerance for a trailing 'Z'. Unlike that
    function this one must not swallow a parse failure: a silently-dropped
    signal here would corrupt an event boundary instead of just dropping a
    finding, so callers are expected to fall back to a known-good field
    (gefunden_am) themselves rather than rely on this raising nothing.
    """
    text = wert.rstrip("Z")
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


# --------------------------------------------------------- 1. Ereignisse


def ordne_ereignis_zu(
    conn: sqlite3.Connection,
    company_id: int,
    art: str,
    titel: str,
    signal_datum: str,
    run_id: int,
    ereignis_cfg: dict[str, Any],
) -> tuple[int, bool, bool]:
    """Assign one signal to an event (Abschnitt 1). Returns
    (event_id, war_grenzfall, war_neues_ereignis).

    Considers only the single most recently active event of the same
    company and art (via idx_events_zuordnung) -- a plain rule, not a
    similarity search, matching the design's "eine Regel statt
    Textaehnlichkeit". Three outcomes:

    - Inside the 21-day reassignment window AND inside the 90-day cap:
      attach, extend letztes_signal_am. Clean match.
    - Inside the 21-day window but the 90-day cap would be exceeded: the
      mechanical rule cannot tell whether this is a genuinely new Vorgang
      or an artifact of the cap splitting a long-running one -- that is
      exactly the "Grenzfall" Abschnitt 1 describes. Not merged, not
      guessed: a new event, flagged zusammenfuehrung_offen=1 for the
      review queue ADR-0013 already has.
    - Outside the 21-day window (or no candidate at all): unambiguous new
      event.
    """
    fenster_tage = int(ereignis_cfg["zuordnungsfenster_tage"])
    obergrenze_tage = int(ereignis_cfg["obergrenze_tage"])

    kandidat = conn.execute(
        """SELECT id, erstes_signal_am, letztes_signal_am
               FROM events
               WHERE company_id = ? AND art = ?
               ORDER BY letztes_signal_am DESC
               LIMIT 1""",
        (company_id, art),
    ).fetchone()

    signal_dt = _parse_datum(signal_datum)

    if kandidat is not None:
        letztes = _parse_datum(kandidat["letztes_signal_am"])
        erstes = _parse_datum(kandidat["erstes_signal_am"])
        innerhalb_fenster = signal_dt <= letztes + timedelta(days=fenster_tage)
        innerhalb_obergrenze = signal_dt <= erstes + timedelta(days=obergrenze_tage)

        if innerhalb_fenster and innerhalb_obergrenze:
            neues_letztes = max(letztes, signal_dt)
            conn.execute(
                "UPDATE events SET letztes_signal_am = ? WHERE id = ?",
                (neues_letztes.isoformat(timespec="seconds"), kandidat["id"]),
            )
            conn.commit()
            return int(kandidat["id"]), False, False

        if innerhalb_fenster and not innerhalb_obergrenze:
            neue_id = _neues_ereignis(
                conn, company_id, art, titel, signal_datum, run_id, grenzfall=True
            )
            return neue_id, True, True

    neue_id = _neues_ereignis(conn, company_id, art, titel, signal_datum, run_id, grenzfall=False)
    return neue_id, False, True


def _neues_ereignis(
    conn: sqlite3.Connection,
    company_id: int,
    art: str,
    titel: str,
    signal_datum: str,
    run_id: int,
    *,
    grenzfall: bool,
) -> int:
    del run_id  # events selbst hat kein run_id-Feld (ADR-0003); nur für Symmetrie im Aufruf.
    cursor = conn.execute(
        """INSERT INTO events
               (company_id, titel, art, erstes_signal_am, letztes_signal_am,
                erstellt_am, zusammenfuehrung_offen)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (company_id, titel, art, signal_datum, signal_datum, _jetzt_iso(), int(grenzfall)),
    )
    conn.commit()
    assert cursor.lastrowid is not None, "SQLite garantiert lastrowid nach einem INSERT"
    return cursor.lastrowid


# --------------------------------------------------------- 2. Firmenwissen


def gueltiger_wert(
    conn: sqlite3.Connection, company_id: int, merkmal: str
) -> dict[str, Any] | None:
    """The fact that currently applies for one company/merkmal (Abschnitt 2).

    The best quelle_rang wins on conflict, not the newest row -- a newer
    press mention must never outrank an older official register entry.
    Ties are broken by recency; that is what idx_company_facts_lookup's
    column order (quelle_rang before festgestellt_am) is for. Returns None
    if the company has no fact for this merkmal at all.
    """
    zeile = conn.execute(
        """SELECT wert, quelle_url, quelle_typ, quelle_rang, konfidenz, festgestellt_am
               FROM company_facts
               WHERE company_id = ? AND merkmal = ?
               ORDER BY quelle_rang ASC, festgestellt_am DESC
               LIMIT 1""",
        (company_id, merkmal),
    ).fetchone()
    if zeile is None:
        return None

    cfg = lade_config()
    gueltigkeit_monate = cfg["merkmale_gueltigkeit_monate"].get(merkmal)
    veraltet = False
    if gueltigkeit_monate is not None:
        festgestellt = _parse_datum(zeile["festgestellt_am"])
        # 30 Tage je Monat -- dieselbe grobe Näherung, die das Design für
        # das lineare Score-Abklingen (Abschnitt 5, HubSpot-Vorbild) nutzt.
        alter_tage = (datetime.now(UTC) - festgestellt).days
        veraltet = alter_tage > int(gueltigkeit_monate) * 30

    return {
        "wert": zeile["wert"],
        "quelle_url": zeile["quelle_url"],
        "quelle_typ": zeile["quelle_typ"],
        "quelle_rang": zeile["quelle_rang"],
        "konfidenz": zeile["konfidenz"],
        "festgestellt_am": zeile["festgestellt_am"],
        "veraltet": veraltet,
    }


def schreibe_merkmal(
    conn: sqlite3.Connection,
    company_id: int,
    merkmal: str,
    wert: str,
    quelle_url: str | None,
    quelle_typ: str,
    festgestellt_am: str,
    run_id: int,
    konfidenz: float | None = None,
) -> int:
    """Append one company_facts row with quelle_rang derived from quelle_typ.

    Never overwrites (db.py module docstring, ADR-0003 point 2): a weaker
    source recorded later never erases a stronger one -- it is simply
    outranked by gueltiger_wert() at read time, the history stays intact.
    """
    cfg = lade_config()
    try:
        quelle_rang = int(cfg["quellenrang"][quelle_typ])
    except KeyError as fehler:
        raise ValueError(f"unbekannter quelle_typ: {quelle_typ!r}") from fehler

    cursor = conn.execute(
        """INSERT INTO company_facts
               (company_id, merkmal, wert, quelle_url, quelle_typ, quelle_rang,
                konfidenz, festgestellt_am, run_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            company_id,
            merkmal,
            wert,
            quelle_url,
            quelle_typ,
            quelle_rang,
            konfidenz,
            festgestellt_am,
            run_id,
        ),
    )
    conn.commit()
    assert cursor.lastrowid is not None, "SQLite garantiert lastrowid nach einem INSERT"
    return cursor.lastrowid


# --------------------------------------------------------- 4. Firmenzustand


def aktueller_status(conn: sqlite3.Connection, company_id: int) -> dict[str, Any] | None:
    """The newest company_status row -- the current state is the newest
    row, never an edit (Abschnitt 4). None if the company never had one."""
    zeile = conn.execute(
        """SELECT id, zustand, grund, gueltig_ab, run_id
               FROM company_status
               WHERE company_id = ?
               ORDER BY gueltig_ab DESC, id DESC
               LIMIT 1""",
        (company_id,),
    ).fetchone()
    return dict(zeile) if zeile is not None else None


def effektiver_zustand(conn: sqlite3.Connection, company_id: int) -> str:
    """The state a company is in right now.

    Absence of any company_status row IS the "neu" state (Abschnitt 4:
    "neu -- noch nie in einem Bericht") -- inserting a row just to record
    "neu" would misrepresent gueltig_ab as a real transition when none has
    happened yet.
    """
    status = aktueller_status(conn, company_id)
    return status["zustand"] if status is not None else STATUS_NEU


def _status_setzen(
    conn: sqlite3.Connection,
    company_id: int,
    zustand: str,
    grund: str | None,
    run_id: int | None,
    wenn: str | None = None,
) -> int:
    cursor = conn.execute(
        """INSERT INTO company_status (company_id, zustand, grund, gueltig_ab, run_id)
               VALUES (?, ?, ?, ?, ?)""",
        (company_id, zustand, grund, wenn or _jetzt_iso(), run_id),
    )
    conn.commit()
    assert cursor.lastrowid is not None, "SQLite garantiert lastrowid nach einem INSERT"
    return cursor.lastrowid


def firma_gemeldet(conn: sqlite3.Connection, company_id: int, run_id: int) -> int:
    """neu -> gemeldet: die Firma erscheint in einem erzeugten Bericht."""
    return _status_setzen(conn, company_id, STATUS_GEMELDET, "im Bericht erschienen", run_id)


def firma_entschieden(
    conn: sqlite3.Connection, company_id: int, entscheidung: str, run_id: int | None
) -> list[int]:
    """gemeldet -> entschieden, und bei Ablehnung/Zurueckstellung sofort
    weiter nach ruhend (Abschnitt 4: "sofort mit der Entscheidung").

    `entscheidung` erwartet dieselben Werte wie review_decisions.entscheidung
    (freigegeben | abgelehnt | zurueckgestellt | ausnahme_freigegeben). Der
    `grund`, mit dem "ruhend" gesetzt wird, entspricht bewusst den
    Sperrfrist-Schluesseln in config/anhaeufung.yaml, damit
    pruefe_rueckweg_aus_ruhe() die passende Frist direkt nachschlagen kann.
    """
    ids = [_status_setzen(conn, company_id, STATUS_ENTSCHIEDEN, f"Review: {entscheidung}", run_id)]
    if entscheidung in ("abgelehnt", "zurueckgestellt"):
        ids.append(_status_setzen(conn, company_id, STATUS_RUHEND, entscheidung, run_id))
    return ids


def verfalle_abgelaufene_meldungen(conn: sqlite3.Connection, run_id: int) -> int:
    """gemeldet -> ruhend nach Fristablauf ohne Rueckmeldung (Abschnitt 4).

    Zeitbasierte Kehrwoche ueber ALLE Firmen, nicht nur die dieses Laufs --
    ohne diesen Weg staut sich alles bei "gemeldet" (ADR-0012 rechnet selbst
    damit, dass Rueckmeldungen ausbleiben). Gibt die Anzahl der so
    verfallenen Firmen zurueck.
    """
    cfg = lade_config()
    frist_tage = int(cfg["sperrfrist_tage"]["gemeldet_ohne_entscheidung"])
    grenze = (datetime.now(UTC) - timedelta(days=frist_tage)).isoformat(timespec="seconds")

    # Aktuellster Status je Firma; nur "gemeldet" und aelter als die Frist.
    zeilen = conn.execute(
        """SELECT cs.company_id
               FROM company_status cs
               JOIN (
                   SELECT company_id, MAX(gueltig_ab) AS letzte
                   FROM company_status
                   GROUP BY company_id
               ) neuester
                 ON cs.company_id = neuester.company_id AND cs.gueltig_ab = neuester.letzte
               WHERE cs.zustand = ? AND cs.gueltig_ab < ?""",
        (STATUS_GEMELDET, grenze),
    ).fetchall()

    for zeile in zeilen:
        _status_setzen(
            conn, zeile["company_id"], STATUS_RUHEND, "gemeldet_ohne_entscheidung", run_id
        )
    return len(zeilen)


def pruefe_rueckweg_aus_ruhe(
    conn: sqlite3.Connection, company_id: int, art: str | None, run_id: int
) -> bool:
    """ruhend -> neu nur bei neuer Anlassart oder nach Ablauf der Sperrfrist
    (Abschnitt 4). Muss VOR der Ereigniszuordnung fuer dasselbe Signal
    aufgerufen werden, sonst zaehlt die gerade erst entstehende Art bereits
    als "bekannt". Gibt True zurueck, wenn die Firma reaktiviert wurde.
    """
    status = aktueller_status(conn, company_id)
    if status is None or status["zustand"] != STATUS_RUHEND:
        return False

    bekannte_arten = {
        zeile["art"]
        for zeile in conn.execute(
            "SELECT DISTINCT art FROM events WHERE company_id = ? AND art IS NOT NULL",
            (company_id,),
        ).fetchall()
    }
    if art is not None and art not in bekannte_arten:
        _status_setzen(conn, company_id, STATUS_NEU, f"neue Anlassart: {art}", run_id)
        return True

    cfg = lade_config()
    frist_tage = cfg["sperrfrist_tage"].get(status["grund"])
    if frist_tage is not None:
        seit = _parse_datum(status["gueltig_ab"])
        if (datetime.now(UTC) - seit).days >= int(frist_tage):
            _status_setzen(conn, company_id, STATUS_NEU, "Sperrfrist abgelaufen", run_id)
            return True

    return False


# ------------------------------------------------- stale assignment cleanup

# An event assignment made before `identify` corrected the finding's company
# points at the wrong company's file (ADR-0020). Measured on a copy of the live
# database: after the correction, 6 of the 12 pre-existing assignments were
# stale -- finding 28 carried company "Crespel & Deiters" while its event still
# belonged to BMW AG. Nobody would have noticed, because the assignment loop
# below skips every finding that already has an event_findings row.
#
# That is not a cosmetic defect. The customer's Muss-Anforderung 9-1 is about
# consolidating signals onto ONE company; a finding filed under the wrong
# company's file breaks exactly that, and the report's de-duplication would
# later drop a legitimate candidate that happened to share the stale key.
_VERALTETE_ZUORDNUNGEN_SQL = """
SELECT ef.id AS zuordnung_id, ef.event_id, ef.finding_id
FROM event_findings ef
JOIN findings f ON f.id = ef.finding_id
JOIN events e ON e.id = ef.event_id
WHERE e.company_id IS NOT f.company_id
"""


def loese_veraltete_zuordnungen(conn: sqlite3.Connection) -> int:
    """Detach findings from events that belong to a different company.

    Returns how many assignments were released. The main loop then re-assigns
    them normally, so this function only has to undo, never to decide.

    An event left with no findings is deleted. An event is a derived summary
    OVER findings -- with none left it asserts a company signal for which no
    evidence exists, and `pruefe_rueckweg_aus_ruhe` would keep reading its
    Anlassart as if the company had shown that signal. The evidence trail is
    not touched: which company a finding was assigned to, when and by which
    source stays readable in `finding_companies` (ADR-0020).
    """
    veraltet = conn.execute(_VERALTETE_ZUORDNUNGEN_SQL).fetchall()
    if not veraltet:
        return 0
    for zeile in veraltet:
        conn.execute("DELETE FROM event_findings WHERE id = ?", (zeile["zuordnung_id"],))
        rest = conn.execute(
            "SELECT COUNT(*) FROM event_findings WHERE event_id = ?", (zeile["event_id"],)
        ).fetchone()[0]
        if int(rest) == 0:
            conn.execute("DELETE FROM events WHERE id = ?", (zeile["event_id"],))
    conn.commit()
    return len(veraltet)


# ----------------------------------------------------------------------- run


def raeume_verwaiste_firmen(conn: sqlite3.Connection) -> int:
    """Delete company records nothing refers to any more.

    Where they come from: the pattern matcher in `collect` creates a company
    the moment it sees a name-shaped string, before `identify` has read the
    article. When the model then names the real subject, the finding is
    repointed and the matcher's guess is left behind with nothing attached.

    Three such records were in the live database on 09.08.2026 -- "Die beiden
    Gesellschaften Aluminium Rheinfelden Alloys GmbH", "Nobix Group hat die
    blackpoint GmbH" and a fragment, "Licht- und Sicherheitstechnik mbH".
    Each carries zero findings.

    **None of those three is removed by this function, and that is correct.**
    Each still has one row in `finding_companies` recording that the matcher
    once assigned it and the model later overruled it. That row IS the evidence
    for the correction ADR-0020 exists to make visible; deleting the company it
    names would leave a history entry pointing at nothing. What makes those
    records confusing is not their existence but that the company table does
    not show they are superseded -- fixed in scripts/db_einblick.py, which now
    reports active findings per company.

    So this sweep only catches the genuinely traceless case: no finding, no
    assignment history, no fact, no status, no event. A record nothing points
    at holds no history to lose. In practice that is rare, and it running to
    zero is the expected result, not a sign it is broken.
    """
    cursor = conn.execute(
        """DELETE FROM companies
           WHERE NOT EXISTS (SELECT 1 FROM findings f WHERE f.company_id = companies.id)
             AND NOT EXISTS (
                 SELECT 1 FROM finding_companies fc WHERE fc.company_id = companies.id
             )
             AND NOT EXISTS (
                 SELECT 1 FROM company_facts cf WHERE cf.company_id = companies.id
             )
             AND NOT EXISTS (
                 SELECT 1 FROM company_status cs WHERE cs.company_id = companies.id
             )
             AND NOT EXISTS (SELECT 1 FROM events e WHERE e.company_id = companies.id)
             -- contacts and contact_sperren added 12.08.2026 with the
             -- on-demand contact stage. Both reference companies(id), and
             -- foreign keys are ON for every connection (db.connect), so
             -- without these two clauses this sweep raises a FOREIGN KEY
             -- constraint failure and aborts the whole stage the first time a
             -- company holds a contact but no finding. The block list matters
             -- most: deleting the company row would silently discard somebody's
             -- objection, which is the one deletion this program must never do.
             AND NOT EXISTS (SELECT 1 FROM contacts k WHERE k.company_id = companies.id)
             AND NOT EXISTS (
                 SELECT 1 FROM contact_sperren s WHERE s.company_id = companies.id
             )"""
    )
    entfernt = cursor.rowcount or 0
    if entfernt:
        conn.commit()
        print(f"[anhaeufung] {entfernt} verwaiste Firmenakte(n) ohne jede Meldung entfernt.")
    return entfernt


def run(conn: sqlite3.Connection, run_id: int) -> dict[str, int]:
    """Entry point for one run's Signal-Anhaeufung-Buchhaltung.

    Two jobs over already-collected data, both housekeeping rather than new
    judgement:

    1. Build or extend events for every still-unassigned finding that carries
       a company AND a derivable Anlassart (Abschnitt 1). This deliberately
       includes backlog from an interrupted earlier run.
    2. Age out "gemeldet" companies whose no-response grace period elapsed
       (Abschnitt 4) -- a time-based sweep over every company, not just
       this run's.

    Firmenwissen (schreibe_merkmal/gueltiger_wert) and the neu/gemeldet/
    entschieden transitions (firma_gemeldet/firma_entschieden) are exposed
    as standalone functions for classify.py, report.py and entscheiden.py
    to call once they have an actual fact or an actual decision -- this
    stage, running right after collect, has neither.
    """
    # Undo before assigning: a finding whose company was corrected still hangs
    # on the old company's event, and the assignment loop below would skip it
    # forever because it already has an event_findings row.
    geloeste = loese_veraltete_zuordnungen(conn)
    verwaiste = raeume_verwaiste_firmen(conn)

    cfg = lade_config()
    ereignis_cfg = cfg["ereignis"]
    suchauftraege_cfg = lade_yaml("suchauftraege.yaml")
    signalart_je_auftrag = {
        auftrag["id"]: auftrag["signalart"] for auftrag in suchauftraege_cfg.get("auftraege", [])
    }

    zeilen = conn.execute(
        """SELECT f.id, f.company_id, f.titel, f.suchauftrag_id,
                  COALESCE(
                      (SELECT a.anlassart FROM assessments a
                       WHERE a.finding_id = f.id
                         AND a.stufe = 'classify'
                         AND a.anlassart IS NOT NULL
                       ORDER BY a.id DESC LIMIT 1),
                      f.anlassart
                  ) AS anlassart,
                  f.seite_alter, f.gefunden_am
               FROM findings f
               WHERE f.company_id IS NOT NULL
                 AND f.event_id IS NULL
                 AND NOT EXISTS (
                     SELECT 1 FROM event_findings ef WHERE ef.finding_id = f.id
                 )
               ORDER BY f.id"""
    ).fetchall()

    ergebnis = {
        "geloeste_falschzuordnungen": geloeste,
        "verwaiste_firmen_entfernt": verwaiste,
        "neue_ereignisse": 0,
        "erweiterte_ereignisse": 0,
        "grenzfaelle": 0,
        "ohne_anlassart": 0,
        "reaktiviert_aus_ruhe": 0,
        "abgelaufene_meldungen": 0,
    }

    for zeile in zeilen:
        art = zeile["anlassart"]
        if art is None and zeile["suchauftrag_id"]:
            art = signalart_je_auftrag.get(zeile["suchauftrag_id"])
        if art is None and str(zeile["suchauftrag_id"] or "").startswith("direkt:"):
            art = str(zeile["suchauftrag_id"]).partition(":")[2] or None
        if art is None:
            ergebnis["ohne_anlassart"] += 1
            continue

        signal_datum = zeile["seite_alter"]
        if not signal_datum:
            signal_datum = zeile["gefunden_am"]
        else:
            try:
                _parse_datum(signal_datum)
            except ValueError:
                signal_datum = zeile["gefunden_am"]

        if pruefe_rueckweg_aus_ruhe(conn, zeile["company_id"], art, run_id):
            ergebnis["reaktiviert_aus_ruhe"] += 1

        event_id, war_grenzfall, war_neu = ordne_ereignis_zu(
            conn, zeile["company_id"], art, zeile["titel"], signal_datum, run_id, ereignis_cfg
        )
        conn.execute(
            """INSERT INTO event_findings
                   (event_id, finding_id, zugeordnet_am, run_id)
                   VALUES (?, ?, ?, ?)""",
            (event_id, zeile["id"], _jetzt_iso(), run_id),
        )
        conn.commit()

        ergebnis["neue_ereignisse" if war_neu else "erweiterte_ereignisse"] += 1
        if war_grenzfall:
            ergebnis["grenzfaelle"] += 1

    ergebnis["abgelaufene_meldungen"] = verfalle_abgelaufene_meldungen(conn, run_id)
    return ergebnis
