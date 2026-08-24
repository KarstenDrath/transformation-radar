"""Tests für die Aufbewahrungsfristen.

Diese Regeln sind der praktische Teil von Art. 5 Abs. 1 lit. e DSGVO: Was zu
lange gespeichert bleibt, ist ein Verstoß, und ein Löschlauf, dessen Umfang
nicht mehr nachweisbar ist, taugt nicht als Nachweis nach Art. 5 Abs. 2. Beides
prüfen die Tests hier — nicht die Mechanik, sondern die Zusage.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from scanner import loeschen
from scanner.db import connect, init_schema


@pytest.fixture
def conn(tmp_path: Path) -> Any:
    verbindung = connect(tmp_path / "scanner.db")
    init_schema(verbindung)
    verbindung.execute("INSERT INTO runs (gestartet_am, stufe) VALUES ('2026-08-16', 'loeschen')")
    company_id = verbindung.execute(
        """INSERT INTO companies (name, name_normalisiert, erstmals_gesehen)
           VALUES ('Testfirma', 'testfirma', '2020-01-01')"""
    ).lastrowid
    finding_id = verbindung.execute(
        """INSERT INTO findings
           (company_id, titel, quelle_url, quelle_domain, roh_text, url_hash,
            inhalt_hash, gefunden_am)
           VALUES (?, 'Anna Müller wird neue CFO', 'https://example.com/a', 'example.com',
                   'Ein langer Artikeltext mit Namen.', 'u1', 'i1', '2020-01-01')""",
        (company_id,),
    ).lastrowid
    verbindung.execute(
        """INSERT INTO assessments
           (finding_id, stufe, ergebnis, kategorie, konfidenz, belegzitat, begruendung, bewertet_am)
           VALUES (?, 'classify', 'zielsignal', 'ANBAHNUNG', 0.9,
                   'Wörtliches Zitat mit Namen.', 'Begründung mit Namen.', '2020-01-02')""",
        (finding_id,),
    )
    verbindung.commit()
    return verbindung


def test_ein_fehler_im_protokoll_macht_die_loeschung_rueckgaengig(conn: Any) -> None:
    """Gelöscht ohne Nachweis ist der einzige Zustand, der sich nicht heilen lässt.

    Der Teilzustand innerhalb der Löschung ist harmlos: `text_geloescht_am`
    bleibt leer, der nächste Lauf leert erneut. Fehlt dagegen der
    Protokolleintrag, während die Texte weg sind, ist die Zahl der betroffenen
    Zeilen für immer verloren — der nächste Lauf findet nichts mehr und schreibt
    eine Null. Deshalb gehören Löschung und Protokoll in eine Transaktion.
    """
    # Ein Auslöser in der Datenbank, der den ZWEITEN Protokolleintrag scheitern
    # lässt — also nach der bereits ausgeführten Löschung.
    conn.execute(
        """CREATE TRIGGER protokoll_bricht_ab BEFORE INSERT ON loeschlaeufe
           WHEN NEW.datenart = 'belegzitate'
           BEGIN SELECT RAISE(ABORT, 'Datentraeger voll'); END"""
    )
    conn.commit()

    with pytest.raises(sqlite3.IntegrityError):
        loeschen.loesche_artikeltexte(conn, 180, 1)

    # Weder gelöscht noch protokolliert: der Lauf ist wiederholbar.
    zeile = conn.execute("SELECT roh_text, text_geloescht_am FROM findings").fetchone()
    assert zeile[0] == "Ein langer Artikeltext mit Namen."
    assert zeile[1] is None
    assert conn.execute("SELECT belegzitat FROM assessments").fetchone()[0] != ""
    assert conn.execute("SELECT COUNT(*) FROM loeschlaeufe").fetchone()[0] == 0


def test_die_loeschung_leert_texte_zitate_und_aufhaenger_gemeinsam(conn: Any) -> None:
    """Nur die Artikel zu leeren, ließe dieselben Namen in den Zitaten stehen."""
    ergebnis = loeschen.loesche_artikeltexte(conn, 180, 1)

    zeile = conn.execute("SELECT roh_text, text_geloescht_am, titel FROM findings").fetchone()
    assert zeile[0] == ""
    assert zeile[1] is not None
    # Der Titel bleibt — begründet in PRIVACY.md, Abschnitt „Warum der Titel
    # erhalten bleibt". Diese Zusicherung steht hier, damit ein späteres
    # stillschweigendes Ändern auffällt.
    assert zeile[2] == "Anna Müller wird neue CFO"
    bewertung = conn.execute("SELECT belegzitat, begruendung FROM assessments").fetchone()
    assert tuple(bewertung) == ("", "")
    assert ergebnis["artikeltexte"] == 1
    protokoll = dict(conn.execute("SELECT datenart, anzahl FROM loeschlaeufe"))
    assert protokoll["artikeltexte"] == 1
    assert protokoll["belegzitate"] == 1


def test_ein_abgelaufener_kontakt_wird_mit_protokoll_geloescht(conn: Any) -> None:
    """Auch hier: Zahl der gelöschten Zeilen ist nach dem DELETE nicht mehr ermittelbar."""
    conn.execute(
        """INSERT INTO contacts
           (company_id, finding_id, name, name_normalisiert, rolle, quelle_url,
            loeschen_ab, ermittelt_am)
           VALUES (1, 1, 'Anna Müller', 'anna mueller', 'CFO', 'https://example.com/a',
                   '2020-02-01', '2020-01-02')"""
    )
    conn.commit()

    anzahl = loeschen.loesche_abgelaufene_kontakte(conn, 1)

    assert anzahl == 1
    assert conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 0
    protokoll = dict(conn.execute("SELECT datenart, anzahl FROM loeschlaeufe"))
    assert protokoll["ansprechpartner"] == 1


def test_ein_kontakt_ohne_loeschdatum_wird_entfernt(conn: Any) -> None:
    """Kein Löschdatum ist ein Defekt, kein Bestandsschutz.

    Die erste Fassung des Lesefilters ließ solche Zeilen ausdrücklich durch, um
    hypothetische Altbestände zu schonen. Die Wirkung war das Gegenteil einer
    Frist: Die Zeile wird nie gelöscht und immer angezeigt. Nachgestellt mit
    einem Kontakt von 2020, der unbegrenzt liegen blieb.
    """
    conn.execute(
        """INSERT INTO contacts
           (company_id, finding_id, name, name_normalisiert, rolle, quelle_url,
            loeschen_ab, ermittelt_am)
           VALUES (1, 1, 'Ohne Datum', 'ohne datum', 'CFO', 'https://example.com/a',
                   NULL, '2020-01-02')"""
    )
    conn.commit()

    assert loeschen.loesche_abgelaufene_kontakte(conn, 1) == 1
    assert conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 0


def test_ein_kontakt_wird_genau_am_loeschtag_entfernt(conn: Any) -> None:
    """`loeschen_ab` ist der Tag, AB dem gelöscht wird — nicht der letzte Tag.

    Mit `<` statt `<=` blieb jeder Name einen Tag zu lang: 31 statt der 30, die
    dem Kunden zugesagt sind.
    """
    from datetime import UTC, datetime, timedelta

    heute = datetime.now(UTC).date()
    for name, tag in (("Heute faellig", heute), ("Morgen faellig", heute + timedelta(days=1))):
        conn.execute(
            """INSERT INTO contacts
               (company_id, finding_id, name, name_normalisiert, rolle, quelle_url,
                loeschen_ab, ermittelt_am)
               VALUES (1, 1, ?, ?, 'CFO', 'https://example.com/a', ?, '2026-08-01')""",
            (name, name.lower(), tag.isoformat()),
        )
    conn.commit()

    assert loeschen.loesche_abgelaufene_kontakte(conn, 1) == 1
    verbleibend = [z[0] for z in conn.execute("SELECT name FROM contacts")]
    assert verbleibend == ["Morgen faellig"]
