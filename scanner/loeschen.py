"""Speicherbegrenzung durchsetzen — Art. 5 Abs. 1 lit. e DSGVO.

Personal data may be kept only as long as the purpose requires. Until
16.08.2026 this system had exactly one deletion rule -- 30 days for retrieved
contacts -- and the article texts those names came from stayed forever. That
made the 30 days decorative: a deleted name could be regenerated from the
stored article at any moment, so nothing had actually been deleted.

Structure follows DIN 66398 (Leitlinie Löschkonzept, in force since
08.04.2016). Two ideas from it carry this module:

1. **One deletion rule per data type**, and a rule is a pair: a retention
   period AND a start date it runs from. A period alone is not a rule -- "180
   days" does not say from when.

2. **Rules are documented separately from their implementation.** The rules
   live in PRIVACY.md with purpose, legal basis and start date; the numbers
   live in config/lauf.yaml; this file is only the mechanism. A rule outlives
   the program that enforces it.

The article text is CLEARED, not the finding row deleted. Deleting the row
would take the deduplication hashes with it -- the same article would be
collected and paid for again on the next run -- and would break the assessment
history that references it. Clearing removes the personal data, which is the
actual goal, and keeps everything that carries no personal reference.

Three things are deleted together because they share one origin and one
purpose: the article text, the verbatim quotes stored with each assessment, and
the generated conversation openers. Removing only the articles would leave the
names sitting in the quotes.

The block list (`contact_sperren`) is never touched. It holds the people who
objected, as a hash. Deleting it would make every objection expire quietly and
those people would be looked up and called again. Permitted under Art. 21(3)
together with Art. 17(3)(b) GDPR -- see the DSK's Orientierungshilfe
Direktwerbung, section 5.1.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from scanner.claude import lade_yaml

STUFE = "loeschen"


def _heute() -> str:
    return datetime.now(UTC).date().isoformat()


def fristen(config_dir: Path | None = None) -> dict[str, int]:
    """The configured retention periods in days. 0 means the rule is switched off."""
    cfg = lade_yaml("lauf.yaml", config_dir).get("aufbewahrung") or {}
    return {
        "artikeltexte": int(cfg.get("artikeltexte_tage_ab_fund", 0) or 0),
        "ansprechpartner": int(cfg.get("ansprechpartner_tage_ab_ermittlung", 0) or 0),
    }


def _protokolliere(
    conn: sqlite3.Connection,
    datenart: str,
    anzahl: int,
    frist_tage: int | None,
    run_id: int | None,
) -> None:
    """Record what was deleted. Also record a zero.

    A run that deleted nothing is evidence too: it shows the rule was applied
    and nothing had expired. Only writing non-zero rows would leave gaps that
    look like the deletion never ran.

    Does NOT commit. The caller commits the deletion and its log entries
    together, so a failure cannot leave data deleted and the record of it
    missing: the counts are gone the moment the UPDATE runs and cannot be
    reconstructed afterwards.
    """
    conn.execute(
        """INSERT INTO loeschlaeufe (ausgefuehrt_am, datenart, anzahl, frist_tage, run_id)
           VALUES (?, ?, ?, ?, ?)""",
        (datetime.now(UTC).isoformat(timespec="seconds"), datenart, anzahl, frist_tage, run_id),
    )


def _stichtag(frist_tage: int) -> str:
    return (datetime.now(UTC).date() - timedelta(days=frist_tage)).isoformat()


def loesche_artikeltexte(
    conn: sqlite3.Connection, frist_tage: int, run_id: int | None = None
) -> dict[str, int]:
    """Clear article texts, their quotes and their openers, once past the period.

    Order matters and is not interchangeable: the derived data is cleared while
    the findings can still be identified by their date. Clearing the findings
    first would leave the quotes without any way to tell which of them belong to
    an expired article.
    """
    if frist_tage <= 0:
        return {"artikeltexte": 0, "belegzitate": 0, "aufhaenger": 0}

    stichtag = _stichtag(frist_tage)

    # Die drei Löschbefehle gehören zusammen und werden gemeinsam bestätigt.
    # Scheitert einer, wird zurückgerollt: Sonst bleibt die Verbindung in einer
    # offenen Transaktion stehen, und eine spätere Stufe schreibt mit ihrem
    # eigenen `commit` eine halbe Löschung fest, die im Protokoll nirgends
    # auftaucht. Der Teilzustand wäre selbstheilend -- `text_geloescht_am`
    # bliebe leer, der nächste Lauf leerte erneut --, aber ein Löschlauf, der
    # sich unbemerkt nur zur Hälfte ausführt, ist als Nachweis wertlos.
    # Die Protokolleinträge gehören in dieselbe Transaktion wie die Löschung.
    # Getrennt bestätigt hinterlässt ein Fehler zwischen beiden einen Zustand,
    # der sich NICHT mehr reparieren lässt: Die Texte sind geleert, die
    # Löschmarke steht, und wie viele Zeilen es waren, lässt sich nachträglich
    # nirgends mehr ermitteln. Anders als der Teilzustand innerhalb der Löschung
    # heilt sich das nicht -- der nächste Lauf findet nichts mehr zu leeren und
    # protokolliert eine Null.
    try:
        ergebnis = _leere_artikelfelder(conn, stichtag)
        for datenart, anzahl in (
            ("artikeltexte", ergebnis["artikeltexte"]),
            ("belegzitate", ergebnis["belegzitate"]),
            ("gespraechsaufhaenger", ergebnis["aufhaenger"]),
        ):
            _protokolliere(conn, datenart, anzahl, frist_tage, run_id)
    except Exception:
        conn.rollback()
        raise
    conn.commit()

    return ergebnis


def _leere_artikelfelder(conn: sqlite3.Connection, stichtag: str) -> dict[str, int]:
    """The three UPDATEs of a deletion pass, without committing.

    Kept separate so the caller can roll all three back as one unit; the order
    is the one described in `loesche_artikeltexte` and must not be changed.
    """
    # Belegzitate und Begründungen der Bewertungen. Sie sind wörtliche Sätze aus
    # dem Artikel und tragen damit dieselben Namen wie er.
    zitate = conn.execute(
        """UPDATE assessments SET belegzitat = '', begruendung = ''
           WHERE finding_id IN (
               SELECT id FROM findings
               WHERE SUBSTR(gefunden_am, 1, 10) < ? AND text_geloescht_am IS NULL)
             AND (TRIM(COALESCE(belegzitat, '')) <> '' OR TRIM(COALESCE(begruendung, '')) <> '')""",
        (stichtag,),
    ).rowcount

    # Gesprächsaufhänger. Sie hängen über assessment_id am Fund.
    aufhaenger = conn.execute(
        """UPDATE generated_texts SET text = ''
           WHERE assessment_id IN (
               SELECT a.id FROM assessments a
               JOIN findings f ON f.id = a.finding_id
               WHERE SUBSTR(f.gefunden_am, 1, 10) < ? AND f.text_geloescht_am IS NULL)
             AND TRIM(COALESCE(text, '')) <> ''""",
        (stichtag,),
    ).rowcount

    # Zuletzt der Volltext selbst. `text_geloescht_am` ist zugleich die Marke,
    # die einen zweiten Durchlauf an denselben Zeilen vorbeigehen lässt.
    texte = conn.execute(
        """UPDATE findings SET roh_text = '', text_geloescht_am = ?
           WHERE SUBSTR(gefunden_am, 1, 10) < ? AND text_geloescht_am IS NULL""",
        (_heute(), stichtag),
    ).rowcount

    return {"artikeltexte": texte, "belegzitate": zitate, "aufhaenger": aufhaenger}


def loesche_abgelaufene_kontakte(conn: sqlite3.Connection, run_id: int | None = None) -> int:
    """Delete contacts whose absolute deletion date has passed.

    The date sits in each row rather than being recomputed from the configured
    period. Otherwise lowering the number would retroactively extend the
    retention of names already stored -- the record would say one thing and the
    configuration another.

    Deletion and log entry are committed together, for the same reason as in
    `loesche_artikeltexte`: once the rows are gone, how many there were cannot
    be recovered from anywhere.
    """
    # Zeilen OHNE Löschdatum werden mitgelöscht. Sie dürften nicht existieren --
    # jeder Schreibweg setzt das Datum --, und genau deshalb ist eine solche
    # Zeile ein Defekt und kein Altbestand mit Bestandsschutz. Sie stehen zu
    # lassen hieße, sie unbegrenzt aufzubewahren.
    #
    # `<=`, nicht `<`: `loeschen_ab` ist der Tag, AB dem gelöscht wird, nicht der
    # letzte Tag der Aufbewahrung. Mit `<` blieb ein am 16.08. gespeicherter
    # Kontakt (loeschen_ab = 15.09.) bis zum 16.09. liegen -- 31 Tage statt der
    # zugesagten 30. Dieselbe Grenze gilt beim Lesen in report._ansprechpartner.
    try:
        anzahl = conn.execute(
            "DELETE FROM contacts WHERE loeschen_ab IS NULL OR loeschen_ab <= ?",
            (_heute(),),
        ).rowcount
        _protokolliere(conn, "ansprechpartner", anzahl or 0, None, run_id)
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return anzahl or 0


def letzter_lauf(conn: sqlite3.Connection) -> dict[str, Any]:
    """What the most recent deletion pass did — for the report's Technik sheet.

    Read by the report so the operator sees the rule working without opening a
    database. A rule nobody can observe is one nobody will notice failing.
    """
    zeile = conn.execute("SELECT MAX(ausgefuehrt_am) FROM loeschlaeufe").fetchone()
    if zeile is None or not zeile[0]:
        return {"ausgefuehrt_am": None, "summen": {}}
    zeitpunkt = str(zeile[0])
    summen = {
        str(art): int(anzahl)
        for art, anzahl in conn.execute(
            "SELECT datenart, anzahl FROM loeschlaeufe WHERE ausgefuehrt_am = ?",
            (zeitpunkt,),
        )
    }
    return {"ausgefuehrt_am": zeitpunkt, "summen": summen}


def aeltester_bestand(conn: sqlite3.Connection) -> str | None:
    """Date of the oldest still-readable article text.

    The honest counter-check to the deletion log: if this date is older than the
    configured period, the rule is not doing what it claims, however many rows
    the log reports.
    """
    zeile = conn.execute(
        """SELECT MIN(SUBSTR(gefunden_am, 1, 10)) FROM findings
           WHERE text_geloescht_am IS NULL AND TRIM(COALESCE(roh_text, '')) <> ''"""
    ).fetchone()
    return str(zeile[0]) if zeile and zeile[0] else None


def run(
    conn: sqlite3.Connection, run_id: int | None = None, config_dir: Path | None = None
) -> dict[str, int]:
    """Apply every deletion rule. Runs at the START of a run, never at the end.

    At the start, because a run that breaks off later must not skip the
    deletion: a retention rule that only executes when everything else went well
    is not a retention rule. It costs nothing -- pure SQL, no model call -- so
    there is no reason to make it conditional.
    """
    f = fristen(config_dir)
    ergebnis = loesche_artikeltexte(conn, f["artikeltexte"], run_id)
    ergebnis["ansprechpartner"] = loesche_abgelaufene_kontakte(conn, run_id)

    gesamt = sum(ergebnis.values())
    if gesamt:
        print(
            f"[loeschen] Aufbewahrungsfristen angewandt: {ergebnis['artikeltexte']} Artikeltexte, "
            f"{ergebnis['belegzitate']} Belegzitate, {ergebnis['aufhaenger']} Aufhänger, "
            f"{ergebnis['ansprechpartner']} Ansprechpartner entfernt."
        )
    else:
        print("[loeschen] Aufbewahrungsfristen geprüft, nichts war abgelaufen.")
    return ergebnis
