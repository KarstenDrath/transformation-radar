"""Tests for the on-demand contact stage.

These are not ordinary unit tests. Each one pins a property that PRIVACY.md and
the ADR-0007 addendum rely on legally: no name without evidence in the source
text, no judgement about a person by the model, an objection that actually
stops processing, and a retention period that runs on its own. If one of these
breaks, the stage stops being lawful, not merely buggy.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from scanner import enrich
from scanner.db import connect, init_schema

ARTIKELTEXT = (
    "Die Fritz Winter Eisengießerei stellt sich neu auf. "
    "Klaus J. Rudolph übernimmt zum 1. Oktober die Position des Geschäftsführers "
    "und Chief Financial Officer (CFO). "
    "Für die Pressestelle äußerte sich Martina Sommer, Pressesprecherin des Unternehmens."
)


class FakeAdapter:
    """Returns a fixed model answer; records what it was asked."""

    def __init__(self, personen: list[dict[str, str]]) -> None:
        self.personen = personen
        self.calls: list[tuple[str, str]] = []

    def call(self, rolle: str, prompt: str, **kwargs: Any) -> Any:
        self.calls.append((rolle, prompt))
        return SimpleNamespace(
            content=[
                SimpleNamespace(
                    type="text",
                    text='{"personen": ' + str(self.personen).replace("'", '"') + "}",  # noqa: S608 - test fixture, not SQL
                )
            ],
            model="test-model",
        )


def _seed(conn: Any) -> tuple[int, int]:
    """One company with one finding whose raw text is ARTIKELTEXT.

    Also creates runs 1 and 2: item_attempts references runs(id), and foreign
    keys are ON for every connection, so a test that skips the run row fails
    inside the attempt bookkeeping rather than in what it means to test.
    """
    for _ in range(2):
        conn.execute("INSERT INTO runs (gestartet_am, stufe) VALUES ('2026-08-12', 'enrich')")
    company_id = conn.execute(
        """INSERT INTO companies (name, name_normalisiert, erstmals_gesehen)
           VALUES ('Fritz Winter Eisengießerei', 'fritz winter', '2026-08-01')"""
    ).lastrowid
    finding_id = conn.execute(
        """INSERT INTO findings
           (company_id, titel, quelle_url, quelle_domain, roh_text, url_hash,
            inhalt_hash, gefunden_am, seite_alter)
           VALUES (?, 'Neuer CFO', 'https://example.com/cfo', 'example.com', ?,
                   'u1', 'i1', '2026-08-10', '2026-08-09')""",
        (company_id, ARTIKELTEXT),
    ).lastrowid
    conn.commit()
    return int(company_id), int(finding_id)


@pytest.fixture
def conn(tmp_path: Path) -> Any:
    verbindung = connect(tmp_path / "scanner.db")
    init_schema(verbindung)
    return verbindung


def test_a_name_absent_from_the_article_is_discarded(conn: Any, tmp_path: Path) -> None:
    """An invented person is worse than no person.

    The model is asked to quote verbatim; if the name it returns cannot be
    found in the stored text, it made the person up. Storing that would put a
    stranger's name in front of a caller with a source link that does not
    support it.
    """
    _seed(conn)
    adapter = FakeAdapter(
        [
            {
                "name": "Erfundene Person",
                "funktion_woertlich": "Geschäftsführer",
                "belegzitat": "Erfundene Person übernimmt die Geschäftsführung.",
            }
        ]
    )

    ergebnis = enrich.run(conn, 1, "Fritz Winter", claude_adapter=adapter)

    assert ergebnis["personen"] == []
    assert ergebnis["verworfen_beleg"] == 1
    assert conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 0


def test_press_officer_is_excluded_even_though_the_title_contains_a_match(conn: Any) -> None:
    """Exclusion beats inclusion.

    "Pressesprecherin und Leiterin der Kommunikation" contains a leadership
    stem, but a press officer is quoted in every article and decides nothing.
    The fixed list in config/leitungsfunktionen.yaml settles this, never the
    model -- a model ruling on whether a person matters is an assessment of
    that person.
    """
    treffer, ausschluss = enrich.lade_leitungsfunktionen()

    assert enrich.ist_leitungsfunktion("Geschäftsführer und CFO", treffer, ausschluss)
    assert enrich.ist_leitungsfunktion("Personalleiterin", treffer, ausschluss)
    assert not enrich.ist_leitungsfunktion(
        "Pressesprecherin und Leiterin der Kommunikation", treffer, ausschluss
    )
    assert not enrich.ist_leitungsfunktion("Betriebsratsvorsitzender", treffer, ausschluss)
    assert not enrich.ist_leitungsfunktion("Sachbearbeiter", treffer, ausschluss)


def test_an_objection_stops_the_lookup_and_deletes_what_was_stored(conn: Any) -> None:
    """Art. 21(3) requires processing to stop, not merely to stop repeating."""
    company_id, finding_id = _seed(conn)
    conn.execute(
        """INSERT INTO contacts
           (company_id, finding_id, name, name_normalisiert, rolle, quelle_url, ermittelt_am)
           VALUES (?, ?, 'Klaus J. Rudolph', 'klaus j. rudolph', 'Geschäftsführer',
                   'https://example.com/cfo', '2026-08-12')""",
        (company_id, finding_id),
    )
    conn.commit()

    enrich.sperre_setzen(conn, company_id, "Klaus J. Rudolph", "Widerspruch am Telefon")

    assert conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 0
    assert enrich.ist_gesperrt(conn, company_id, "Klaus J. Rudolph")

    adapter = FakeAdapter(
        [
            {
                "name": "Klaus J. Rudolph",
                "funktion_woertlich": "Geschäftsführer und Chief Financial Officer (CFO)",
                "belegzitat": "Klaus J. Rudolph übernimmt zum 1. Oktober die Position "
                "des Geschäftsführers und Chief Financial Officer (CFO).",
            }
        ]
    )
    ergebnis = enrich.run(conn, 2, "Fritz Winter", claude_adapter=adapter)

    assert ergebnis["personen"] == []
    assert ergebnis["gesperrt"] == 1
    assert conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 0


def test_the_block_list_stores_no_readable_name(conn: Any) -> None:
    """Honouring an objection must not itself create a register of objectors."""
    company_id, _ = _seed(conn)

    enrich.sperre_setzen(conn, company_id, "Klaus J. Rudolph")

    zeile = conn.execute("SELECT * FROM contact_sperren").fetchone()
    gespeichert = " ".join(str(wert) for wert in tuple(zeile))
    assert "Rudolph" not in gespeichert
    assert "Klaus" not in gespeichert


def test_an_objection_survives_spelling_variants(conn: Any) -> None:
    """Somebody who objected should not have to guess our spelling."""
    company_id, _ = _seed(conn)

    enrich.sperre_setzen(conn, company_id, "Jürgen Müller")

    assert enrich.ist_gesperrt(conn, company_id, "juergen mueller")
    assert enrich.ist_gesperrt(conn, company_id, "  JÜRGEN   MÜLLER ")


def test_an_objection_is_scoped_to_one_company(conn: Any) -> None:
    """A global block would silence every namesake in the country."""
    company_id, _ = _seed(conn)
    andere = conn.execute(
        """INSERT INTO companies (name, name_normalisiert, erstmals_gesehen)
           VALUES ('Andere GmbH', 'andere', '2026-08-01')"""
    ).lastrowid
    conn.commit()

    enrich.sperre_setzen(conn, company_id, "Michael Müller")

    assert enrich.ist_gesperrt(conn, company_id, "Michael Müller")
    assert not enrich.ist_gesperrt(conn, int(andere), "Michael Müller")


def test_expired_contacts_are_deleted_on_every_lookup(conn: Any) -> None:
    """A retention rule that only runs when somebody remembers is not a rule."""
    company_id, finding_id = _seed(conn)
    for name, frist in (("Alt Person", "2026-01-01"), ("Frisch Person", "2099-01-01")):
        conn.execute(
            """INSERT INTO contacts
               (company_id, finding_id, name, name_normalisiert, rolle, quelle_url,
                loeschen_ab, ermittelt_am)
               VALUES (?, ?, ?, ?, 'Geschäftsführer', 'https://example.com/cfo', ?,
                       '2026-08-12')""",
            (company_id, finding_id, name, enrich.normalisiere_name(name), frist),
        )
    conn.commit()

    geloescht = enrich.loesche_abgelaufene(conn, 1)

    assert geloescht == 1
    verbleibend = [z[0] for z in conn.execute("SELECT name FROM contacts")]
    assert verbleibend == ["Frisch Person"]
    # Seit dem 16.08.2026 führt dieser Weg über `loeschen` und hinterlässt
    # deshalb einen Nachweis. Vorher löschte er still an der Protokollierung
    # vorbei — dieselben Zeilen, aber kein Beleg, dass es geschehen ist.
    protokoll = dict(conn.execute("SELECT datenart, anzahl FROM loeschlaeufe"))
    assert protokoll["ansprechpartner"] == 1


def test_the_stage_does_nothing_while_switched_off(conn: Any, tmp_path: Path) -> None:
    """The kill switch has to work without touching anything else."""
    _seed(conn)
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "lauf.yaml").write_text("enrich:\n  aktiv: false\n", encoding="utf-8")
    adapter = FakeAdapter([])

    ergebnis = enrich.run(conn, 1, "Fritz Winter", config_dir=config_dir, claude_adapter=adapter)

    assert ergebnis == {"uebersprungen": 1}
    assert adapter.calls == []
    assert conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 0


def test_a_second_lookup_reuses_the_stored_answer(conn: Any) -> None:
    """Asking again costs money and would store the same person twice.

    Observed on 12.08.2026: a second lookup wrote a duplicate row for Klaus J.
    Rudolph. Duplicated personal data is the one kind of duplicate that is not
    merely untidy.
    """
    _seed(conn)
    person = {
        "name": "Klaus J. Rudolph",
        "funktion_woertlich": "Geschäftsführers und Chief Financial Officer (CFO)",
        "belegzitat": "Klaus J. Rudolph übernimmt zum 1. Oktober die Position "
        "des Geschäftsführers und Chief Financial Officer (CFO).",
    }
    adapter = FakeAdapter([person])

    erste = enrich.run(conn, 1, "Fritz Winter", claude_adapter=adapter)
    zweite = enrich.run(conn, 2, "Fritz Winter", claude_adapter=adapter)

    assert len(erste["personen"]) == 1
    assert zweite.get("aus_dem_bestand") is True
    assert len(adapter.calls) == 1, "der zweite Abruf darf das Modell nicht erneut fragen"
    assert conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 1


def test_every_stored_contact_carries_evidence_and_a_deletion_date(conn: Any) -> None:
    """Two fields that are not optional: where it came from, when it goes."""
    _seed(conn)
    adapter = FakeAdapter(
        [
            {
                "name": "Klaus J. Rudolph",
                "funktion_woertlich": "Geschäftsführers und Chief Financial Officer (CFO)",
                "belegzitat": "Klaus J. Rudolph übernimmt zum 1. Oktober die Position "
                "des Geschäftsführers und Chief Financial Officer (CFO).",
            }
        ]
    )

    enrich.run(conn, 1, "Fritz Winter", claude_adapter=adapter)

    zeile = conn.execute(
        """SELECT belegzitat, belegzitat_geprueft, loeschen_ab, finding_id, quelle_url
           FROM contacts"""
    ).fetchone()
    assert zeile["belegzitat_geprueft"] == 1
    assert zeile["belegzitat"]
    assert zeile["loeschen_ab"] > "2026-08-12"
    assert zeile["finding_id"] is not None
    assert zeile["quelle_url"] == "https://example.com/cfo"


def test_an_unknown_company_fails_loudly(conn: Any) -> None:
    """Silently searching the wrong company would be worse than an error."""
    _seed(conn)

    with pytest.raises(enrich.KeineFirmeGefunden):
        enrich.firma_finden(conn, "Gibt Es Nicht AG")


def test_the_batch_lookup_is_capped(conn: Any) -> None:
    """`--top N` is clamped so a mistyped number cannot walk the whole database.

    REWRITTEN 16.08.2026. The cap used to be 25 and was meant as a limit on how
    many names may exist at once. That limit was removed by decision of the
    controller: what bounds the stock now is the 30-day retention period, not a
    count. The clamp remains, but only as protection against `--top 5000`.
    """
    company_id, finding_id = _seed(conn)
    for i in range(40):
        weitere = conn.execute(
            """INSERT INTO companies (name, name_normalisiert, erstmals_gesehen)
               VALUES (?, ?, '2026-08-01')""",
            (f"Firma {i} GmbH", f"firma {i}"),
        ).lastrowid
        fund = conn.execute(
            """INSERT INTO findings
               (company_id, titel, quelle_url, quelle_domain, roh_text, url_hash,
                inhalt_hash, gefunden_am, seite_alter)
               VALUES (?, 'Wechsel', 'https://example.com/x', 'example.com', 'Text',
                       ?, ?, '2026-08-10', '2026-08-09')""",
            (weitere, f"batch-url-{i}", f"batch-inhalt-{i}"),
        ).lastrowid
        conn.execute(
            """INSERT INTO assessments
               (finding_id, stufe, ergebnis, kategorie, konfidenz, anlassart, bewertet_am)
               VALUES (?, 'classify', 'kein_zielsignal', 'ANBAHNUNG', 0.8,
                       'fuehrungswechsel', '2026-08-14')""",
            (fund,),
        )
    conn.commit()

    # 40 anrufbare Kandidaten liegen vor. Eine Anfrage darüber liefert alle
    # vorhandenen -- und nie mehr als MAX_SAMMELABRUF.
    assert len(enrich.anrufbare_kandidaten(conn, 1000)) == 40
    assert len(enrich.anrufbare_kandidaten(conn, 100_000)) <= enrich.MAX_SAMMELABRUF
    assert len(enrich.anrufbare_kandidaten(conn, 5)) == 5
    # Zero or a negative number must not mean "everything".
    assert len(enrich.anrufbare_kandidaten(conn, 0)) == 1


def test_observation_only_findings_get_no_contact_lookup(conn: Any) -> None:
    """A background observation is not call material, so no name is created for it.

    The narrower selection is what keeps the on-demand principle honest: a
    personal record exists only where somebody actually intends to phone.
    """
    company_id, finding_id = _seed(conn)
    conn.execute(
        """INSERT INTO assessments
           (finding_id, stufe, ergebnis, kategorie, konfidenz, anlassart, bewertet_am)
           VALUES (?, 'classify', 'kein_zielsignal', 'keine', 0.9, 'sonstiges', '2026-08-14')""",
        (finding_id,),
    )
    conn.commit()

    assert enrich.anrufbare_kandidaten(conn, 10) == []


# --------------------------------------------------------------------------
# Retention period and workbook write-back.
#
# Added 16.08.2026 after an external review found five properties that the
# documents promise and no test held down. Four of the five had in fact drifted:
# the stored period was 7 days while every customer-facing document said 30, the
# configuration value that looked like it governed the period was read by
# nobody, a merged cell crashed the write-back after the model calls were paid
# for, and a row could claim a search that never ran.


def _konfig(tmp_path: Path, *, tage: int = 30, aktiv: bool = True, im_lauf: bool = True) -> Path:
    """A config directory with the run settings under test.

    The list of leadership job titles is copied from the real configuration
    rather than invented here: it decides which titles count, and a test that
    carried its own copy would keep passing after the real list changed.
    """
    config_dir = tmp_path / "config"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "lauf.yaml").write_text(
        f"enrich:\n  aktiv: {'true' if aktiv else 'false'}\n"
        f"  im_lauf: {'true' if im_lauf else 'false'}\n"
        f"aufbewahrung:\n  artikeltexte_tage_ab_fund: 180\n"
        f"  ansprechpartner_tage_ab_ermittlung: {tage}\n",
        encoding="utf-8",
    )
    echte = Path(__file__).resolve().parent.parent / "config" / "leitungsfunktionen.yaml"
    (config_dir / "leitungsfunktionen.yaml").write_text(
        echte.read_text(encoding="utf-8"), encoding="utf-8"
    )
    return config_dir


def test_the_retention_period_comes_from_the_configuration(conn: Any, tmp_path: Path) -> None:
    """One number for one legal period, and it has to be the one that acts.

    Until 16.08.2026 there were two: a constant in this module that decided what
    was written into each row, and a configuration key that looked like it
    governed the period and was read by nobody. They said 7 and 7 by
    coincidence, while PRIVACY.md and the handover both promised 30. Anyone
    correcting the documents by editing the configuration would have changed
    nothing at all.
    """
    from datetime import UTC, date, datetime, timedelta

    _seed(conn)
    adapter = FakeAdapter(
        [
            {
                "name": "Klaus J. Rudolph",
                "funktion_woertlich": "Geschäftsführer",
                "belegzitat": "Klaus J. Rudolph übernimmt zum 1. Oktober die Position des "
                "Geschäftsführers",
            }
        ]
    )

    enrich.run(
        conn, 1, "Fritz Winter", config_dir=_konfig(tmp_path, tage=12), claude_adapter=adapter
    )

    gespeichert = conn.execute("SELECT loeschen_ab FROM contacts").fetchone()[0]
    erwartet = (datetime.now(UTC) + timedelta(days=12)).date().isoformat()
    assert gespeichert == erwartet
    # And the date is absolute: raising the number later must not extend it.
    assert date.fromisoformat(gespeichert) > date.today()


def test_a_missing_retention_period_refuses_to_store_a_name(tmp_path: Path) -> None:
    """Zero is not a reading this function may pick on its own.

    For article texts zero means "rule switched off". Applying that reading to
    personal data would keep names forever; the opposite reading would delete
    them the same day. Both are decisions for the controller, so the lookup
    stops instead.
    """
    with pytest.raises(ValueError, match="ansprechpartner_tage_ab_ermittlung"):
        enrich.aufbewahrung_tage(_konfig(tmp_path, tage=0))


# --------------------------------------------------------------------------
# Der Durchlauf über die Kandidatenliste (ADR-0030).
#
# Seit dem 13.09.2026 ist die Stufe Teil des Laufs. Was die Menge der
# Personendaten begrenzt, ist damit nicht mehr ein Häkchen des Lesers, sondern
# die Kandidatenliste — und genau das halten diese Tests fest.


def test_the_candidate_pass_stores_a_name_for_every_company(conn: Any, tmp_path: Path) -> None:
    """Jede Zeile des Blatts, und nichts darüber hinaus."""
    company_id, _ = _seed(conn)
    adapter = FakeAdapter(
        [
            {
                "name": "Klaus J. Rudolph",
                "funktion_woertlich": "Geschäftsführer",
                "belegzitat": "Klaus J. Rudolph übernimmt zum 1. Oktober die Position des "
                "Geschäftsführers",
            }
        ]
    )

    ergebnis = enrich.fuer_kandidaten(
        conn,
        1,
        [(company_id, "Fritz Winter Eisengießerei")],
        config_dir=_konfig(tmp_path),
        claude_adapter=adapter,
    )

    assert (ergebnis.namen, ergebnis.ohne_namen, ergebnis.fehler) == (1, 0, 0)
    assert ergebnis.gesucht == {company_id}
    assert conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 1


def test_one_company_on_two_rows_is_asked_once(conn: Any, tmp_path: Path) -> None:
    """Seit ADR-0031 kann dieselbe Firma zweimal im Blatt stehen.

    Zweimal zu fragen kostete Geld für eine Antwort, die schon vorliegt — und
    legte dieselbe Person ein zweites Mal ab. Das war der Befund vom 12.08.2026,
    der `_bereits_bekannt` ausgelöst hat; er darf über den neuen Weg nicht
    zurückkommen.
    """
    company_id, _ = _seed(conn)
    adapter = FakeAdapter(
        [
            {
                "name": "Klaus J. Rudolph",
                "funktion_woertlich": "Geschäftsführer",
                "belegzitat": "Klaus J. Rudolph übernimmt zum 1. Oktober die Position des "
                "Geschäftsführers",
            }
        ]
    )

    ergebnis = enrich.fuer_kandidaten(
        conn,
        1,
        [(company_id, "Fritz Winter Eisengießerei"), (company_id, "Fritz Winter Eisengießerei")],
        config_dir=_konfig(tmp_path),
        claude_adapter=adapter,
    )

    assert ergebnis.gesucht == {company_id}
    assert conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 1


def test_the_candidate_pass_does_nothing_while_switched_off(conn: Any, tmp_path: Path) -> None:
    """`im_lauf: false` stellt den Zustand vor ADR-0030 wieder her.

    Der Rückgabewert muss das sagen, nicht nur die leere Datenbank: Der Bericht
    entscheidet daran, ob in einer leeren Zelle „kein Name im Artikeltext“ oder
    „auf Anfrage“ steht. Ohne die Unterscheidung behauptet die Mappe eine Suche,
    die nie stattgefunden hat.
    """
    company_id, _ = _seed(conn)
    adapter = FakeAdapter([])

    ergebnis = enrich.fuer_kandidaten(
        conn,
        1,
        [(company_id, "Fritz Winter Eisengießerei")],
        config_dir=_konfig(tmp_path, im_lauf=False),
        claude_adapter=adapter,
    )

    assert ergebnis.uebersprungen is True
    assert adapter.calls == []
    assert conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 0


def test_one_company_failing_does_not_stop_the_others(conn: Any, tmp_path: Path) -> None:
    """ADR-0018: Der Bericht der Woche wiegt mehr als ein einzelner Name."""
    company_id, _ = _seed(conn)
    adapter = FakeAdapter(
        [
            {
                "name": "Klaus J. Rudolph",
                "funktion_woertlich": "Geschäftsführer",
                "belegzitat": "Klaus J. Rudolph übernimmt zum 1. Oktober die Position des "
                "Geschäftsführers",
            }
        ]
    )

    ergebnis = enrich.fuer_kandidaten(
        conn,
        1,
        [(-1, "Firma, die es nicht gibt"), (company_id, "Fritz Winter Eisengießerei")],
        config_dir=_konfig(tmp_path),
        claude_adapter=adapter,
    )

    assert ergebnis.fehler == 1
    assert ergebnis.namen == 1
    # Und die gescheiterte Firma gilt nicht als durchsucht: In ihrer Zelle darf
    # nicht stehen, der Artikel nenne niemanden.
    assert ergebnis.gesucht == {company_id}


# --------------------------------------------------------------------------
# Die Firmenseite als zweite Quelle (ADR-0032).


def _seiten_konfig(tmp_path: Path, *, aktiv: bool = True) -> Path:
    """Erweitert die Testkonfiguration um die Personensuche."""
    config_dir = _konfig(tmp_path)
    yaml_zeilen = [
        f"aktiv: {'true' if aktiv else 'false'}",
        "pruefung:",
        "  gueltig_tage: 90",
        "  vorbehalt_im_rechtstext_beachten: true",
        "seiten:",
        "  pfade:",
        "    - /ueber-uns",
        "  link_stichworte: []",
        "  max_seiten: 2",
        "  max_zeichen: 6000",
        "ausgeschlossen:",
        "  pfad_teile:",
        "    - impressum",
        "  domains:",
        "    - linkedin.com",
    ]
    (config_dir / "personensuche.yaml").write_text(
        chr(10).join(yaml_zeilen) + chr(10), encoding="utf-8"
    )
    return config_dir


SEITENTEXT = (
    "Die Beispielwerk GmbH stellt sich vor. Unsere Geschäftsführung: "
    "Renate Habicht, Geschäftsführerin, leitet das Unternehmen seit 2019. "
    "Kontakt über die Zentrale."
)


def test_a_name_from_the_company_website_is_stored_with_its_origin(
    conn: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """Der Name gehört der Firma, nicht der Meldung — und die Zeile sagt das.

    Ohne die Herkunft stünde in der Mappe ein Name, der aussieht, als hätte ihn
    die Meldung genannt. Er ist aber so aktuell wie die Website und passt zur
    Firma, nicht unbedingt zum Anlass.
    """
    company_id, _ = _seed(conn)
    conn.execute("UPDATE companies SET domain = 'beispielwerk.de' WHERE id = ?", (company_id,))
    conn.execute("UPDATE findings SET roh_text = 'Eine Meldung ohne Namen.'")
    conn.commit()

    monkeypatch.setattr(
        enrich.firmenseite,
        "rechtslage_pruefen",
        lambda *a, **k: enrich.firmenseite.Pruefergebnis("beispielwerk.de", True, "geprüft"),
    )
    monkeypatch.setattr(
        enrich.firmenseite,
        "seiten_holen",
        lambda *a, **k: [enrich.firmenseite.Seite("https://beispielwerk.de/ueber-uns", SEITENTEXT)],
    )
    adapter = FakeAdapter(
        [
            {
                "name": "Renate Habicht",
                "funktion_woertlich": "Geschäftsführerin",
                "belegzitat": "Renate Habicht, Geschäftsführerin, leitet das Unternehmen",
            }
        ]
    )

    ergebnis = enrich.run(
        conn,
        1,
        "Fritz Winter",
        config_dir=_seiten_konfig(tmp_path),
        claude_adapter=adapter,
    )

    assert [p["name"] for p in ergebnis["personen"]] == ["Renate Habicht"]
    zeile = conn.execute(
        "SELECT herkunft, abgerufen_am, finding_id, quelle_url FROM contacts"
    ).fetchone()
    assert zeile["herkunft"] == "firmenseite"
    assert zeile["abgerufen_am"]
    # Kein Fund: Der Name hängt an der Firma, nicht an einer Meldung.
    assert zeile["finding_id"] is None
    assert zeile["quelle_url"] == "https://beispielwerk.de/ueber-uns"


def test_a_name_not_verbatim_on_the_page_is_discarded(
    conn: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """Dieselbe Hürde wie beim Artikeltext, nur gegen die gelesene Seite.

    Ein Name, den die Seite nicht enthält, ist erfunden — und eine erfundene
    Person ist schlimmer als keine.
    """
    company_id, _ = _seed(conn)
    conn.execute("UPDATE companies SET domain = 'beispielwerk.de' WHERE id = ?", (company_id,))
    conn.execute("UPDATE findings SET roh_text = 'Eine Meldung ohne Namen.'")
    conn.commit()

    monkeypatch.setattr(
        enrich.firmenseite,
        "rechtslage_pruefen",
        lambda *a, **k: enrich.firmenseite.Pruefergebnis("beispielwerk.de", True, "geprüft"),
    )
    monkeypatch.setattr(
        enrich.firmenseite,
        "seiten_holen",
        lambda *a, **k: [enrich.firmenseite.Seite("https://beispielwerk.de/ueber-uns", SEITENTEXT)],
    )
    adapter = FakeAdapter(
        [
            {
                "name": "Erfundene Person",
                "funktion_woertlich": "Geschäftsführer",
                "belegzitat": "Erfundene Person, Geschäftsführer",
            }
        ]
    )

    ergebnis = enrich.run(
        conn, 1, "Fritz Winter", config_dir=_seiten_konfig(tmp_path), claude_adapter=adapter
    )

    assert ergebnis["personen"] == []
    assert conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 0


def test_the_website_is_only_asked_when_the_article_named_nobody(
    conn: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """Die Reihenfolge ist der Punkt, nicht die Menge.

    Wer im Artikel steht, gehört zum Anlass; wer auf der Website steht, gehört
    zur Firma. Das Erste ist die bessere Auskunft — und das Zweite kostet einen
    zusätzlichen Aufruf, der dann nicht nötig ist.
    """
    company_id, _ = _seed(conn)
    conn.execute("UPDATE companies SET domain = 'beispielwerk.de' WHERE id = ?", (company_id,))
    conn.commit()

    gefragt: list[str] = []
    monkeypatch.setattr(
        enrich.firmenseite,
        "seiten_holen",
        lambda *a, **k: gefragt.append("seite") or [],  # type: ignore[func-returns-value]
    )
    adapter = FakeAdapter(
        [
            {
                "name": "Klaus J. Rudolph",
                "funktion_woertlich": "Geschäftsführer",
                "belegzitat": "Klaus J. Rudolph übernimmt zum 1. Oktober die Position des "
                "Geschäftsführers",
            }
        ]
    )

    ergebnis = enrich.run(
        conn, 1, "Fritz Winter", config_dir=_seiten_konfig(tmp_path), claude_adapter=adapter
    )

    assert [p["name"] for p in ergebnis["personen"]] == ["Klaus J. Rudolph"]
    assert gefragt == []


def test_the_website_source_can_be_switched_off(
    conn: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    """`aktiv: false` in config/personensuche.yaml stellt den Stand vor ADR-0032 her."""
    company_id, _ = _seed(conn)
    conn.execute("UPDATE companies SET domain = 'beispielwerk.de' WHERE id = ?", (company_id,))
    conn.execute("UPDATE findings SET roh_text = 'Eine Meldung ohne Namen.'")
    conn.commit()

    monkeypatch.setattr(
        enrich.firmenseite,
        "seiten_holen",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("darf nicht gelesen werden")),
    )

    ergebnis = enrich.run(
        conn,
        1,
        "Fritz Winter",
        config_dir=_seiten_konfig(tmp_path, aktiv=False),
        claude_adapter=FakeAdapter([]),
    )

    assert ergebnis["personen"] == []
