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


def _konfig(tmp_path: Path, *, tage: int = 30, aktiv: bool = True) -> Path:
    """A config directory with the run settings under test.

    The list of leadership job titles is copied from the real configuration
    rather than invented here: it decides which titles count, and a test that
    carried its own copy would keep passing after the real list changed.
    """
    config_dir = tmp_path / "config"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "lauf.yaml").write_text(
        f"enrich:\n  aktiv: {'true' if aktiv else 'false'}\n"
        f"aufbewahrung:\n  artikeltexte_tage_ab_fund: 180\n"
        f"  ansprechpartner_tage_ab_ermittlung: {tage}\n",
        encoding="utf-8",
    )
    echte = Path(__file__).resolve().parent.parent / "config" / "leitungsfunktionen.yaml"
    (config_dir / "leitungsfunktionen.yaml").write_text(
        echte.read_text(encoding="utf-8"), encoding="utf-8"
    )
    return config_dir


def _arbeitsmappe(pfad: Path, firma: str = "Fritz Winter Eisengießerei") -> None:
    """A minimal workbook in the shape `report` produces."""
    from openpyxl import Workbook

    wb = Workbook()
    ws: Any = wb.active
    ws.title = "Kandidaten"
    # Zeile 1 ist die Überschrift, Zeile 2 die Kopfzeile — genau die
    # Verschiebung, wegen der `aus_excel` den Kopf über den Text "Rang" sucht
    # statt über eine feste Zeilennummer.
    ws.append(["Titel der Auswertung"])
    ws.append(["Rang", "Unternehmen", "Person gesucht?", "Ansprechpartner", "Rolle"])
    ws.append([1, firma, "ja", "auf Anfrage", "Alte Rolle"])
    wb.save(pfad)
    wb.close()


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


def test_a_workbook_edited_during_the_lookup_is_not_overwritten(conn: Any, tmp_path: Path) -> None:
    """The reader's own notes exist in that file and nowhere else.

    The lock-file check runs once, before the model calls, and those take long
    enough for somebody to open the workbook, type a note, save and close --
    after which the lock file is gone again. Writing then costs work that has no
    second copy anywhere.
    """
    from openpyxl import load_workbook

    _seed(conn)
    ziel = tmp_path / "bericht.xlsx"
    _arbeitsmappe(ziel)

    class SchreibenderAdapter(FakeAdapter):
        """Simulates the reader editing and saving while the lookup runs."""

        def call(self, rolle: str, prompt: str, **kwargs: Any) -> Any:
            wb = load_workbook(ziel)
            wb["Kandidaten"].cell(3, 6, "Notiz, die es nur hier gibt")
            wb.save(ziel)
            wb.close()
            return super().call(rolle, prompt, **kwargs)

    adapter = SchreibenderAdapter(
        [
            {
                "name": "Klaus J. Rudolph",
                "funktion_woertlich": "Geschäftsführer",
                "belegzitat": "Klaus J. Rudolph übernimmt zum 1. Oktober die Position des "
                "Geschäftsführers",
            }
        ]
    )

    with pytest.raises(enrich.ExcelNichtLesbar, match="geändert"):
        enrich.aus_excel(conn, 1, ziel, config_dir=_konfig(tmp_path), claude_adapter=adapter)

    # The note survives, and the name is in the database rather than lost.
    wb = load_workbook(ziel)
    assert wb["Kandidaten"].cell(3, 6).value == "Notiz, die es nur hier gibt"
    wb.close()
    assert conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 1


def test_merged_cells_stop_the_lookup_before_it_costs_anything(conn: Any, tmp_path: Path) -> None:
    """A cell that cannot be written to must be found before the money is spent.

    In a merged range only the top-left cell is writable; `ws.cell(row, col,
    value)` raises on the others just as `.value =` does, because it assigns
    internally too. Left unchecked, that error lands after the model calls, so
    the operator pays, sees a crash, and pays again on the second attempt.
    """
    from openpyxl import load_workbook

    _seed(conn)
    ziel = tmp_path / "bericht.xlsx"
    _arbeitsmappe(ziel)
    wb = load_workbook(ziel)
    wb["Kandidaten"].merge_cells("D3:E3")
    wb.save(ziel)
    wb.close()

    adapter = FakeAdapter([])

    with pytest.raises(enrich.ExcelNichtLesbar, match="verbunden"):
        enrich.aus_excel(conn, 1, ziel, config_dir=_konfig(tmp_path), claude_adapter=adapter)

    assert adapter.calls == []
    assert conn.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 0


def test_a_switched_off_stage_does_not_claim_a_search_happened(conn: Any, tmp_path: Path) -> None:
    """ "No name found" and "never looked" are different statements about a company.

    Reported as "kein Name gefunden", the row asserts a search that never ran,
    and nobody would think to start it again.
    """
    from openpyxl import load_workbook

    _seed(conn)
    ziel = tmp_path / "bericht.xlsx"
    _arbeitsmappe(ziel)
    adapter = FakeAdapter([])

    enrich.aus_excel(
        conn, 1, ziel, config_dir=_konfig(tmp_path, aktiv=False), claude_adapter=adapter
    )

    ws = load_workbook(ziel)["Kandidaten"]
    assert ws.cell(3, 3).value == "Suche abgeschaltet"
    assert adapter.calls == []


def test_a_lookup_without_names_clears_the_stale_role(conn: Any, tmp_path: Path) -> None:
    """A role belongs to a name and must not outlive it.

    Leaving "Alte Rolle" next to "im Artikel nicht genannt" makes the row
    contradict itself, and the surviving job title reads as if it applied to
    whoever is named next.
    """
    from openpyxl import load_workbook

    _seed(conn)
    ziel = tmp_path / "bericht.xlsx"
    _arbeitsmappe(ziel)
    adapter = FakeAdapter([])

    enrich.aus_excel(conn, 1, ziel, config_dir=_konfig(tmp_path), claude_adapter=adapter)

    ws = load_workbook(ziel)["Kandidaten"]
    assert ws.cell(3, 3).value == "kein Name gefunden"
    assert ws.cell(3, 4).value == "im Artikel nicht genannt"
    # An emptied cell reads back as None, not as an empty string: openpyxl
    # writes no value element at all for it.
    assert not ws.cell(3, 5).value


def test_a_workbook_edited_in_the_last_moment_is_not_overwritten(conn: Any, tmp_path: Path) -> None:
    """Das Zeitfenster unmittelbar vor dem Ersetzen zählt auch.

    Die erste Fassung prüfte den Dateizustand, schrieb danach die temporäre
    Datei, las sie zur Kontrolle wieder ein und ersetzte erst dann das Original.
    Auf einer großen Arbeitsmappe sind das Sekunden — und wer genau darin
    speicherte, verlor seine Arbeit trotzdem. Nachgestellt am 16.08.2026.
    """
    from openpyxl import load_workbook

    _seed(conn)
    ziel = tmp_path / "bericht.xlsx"
    _arbeitsmappe(ziel)

    original = enrich._pruefe_unveraendert
    aufrufe: list[int] = []

    def pruefung_mit_zwischenspeicherung(pfad: Path, zustand: tuple[int, int]) -> None:
        """Schreibt fremd genau EINMAL — zwischen der frühen und der späten Prüfung."""
        aufrufe.append(1)
        original(pfad, zustand)
        if len(aufrufe) == 1:
            wb = load_workbook(pfad)
            wb["Kandidaten"].cell(3, 6, "Nutzerarbeit im letzten Zeitfenster")
            wb.save(pfad)
            wb.close()

    enrich._pruefe_unveraendert = pruefung_mit_zwischenspeicherung
    try:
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
        with pytest.raises(enrich.ExcelNichtLesbar, match="geändert"):
            enrich.aus_excel(conn, 1, ziel, config_dir=_konfig(tmp_path), claude_adapter=adapter)
    finally:
        enrich._pruefe_unveraendert = original

    # Die späte Prüfung hat gegriffen, die fremde Eingabe steht noch da.
    assert len(aufrufe) == 2
    ws = load_workbook(ziel)["Kandidaten"]
    assert ws.cell(3, 6).value == "Nutzerarbeit im letzten Zeitfenster"


def test_a_ticked_row_without_a_company_loses_its_stale_name(conn: Any, tmp_path: Path) -> None:
    """Ein Name ohne Firma ist eine falsche Aussage über einen Menschen.

    Wird der Firmenname aus einer früher angereicherten Zeile gelöscht und das
    „ja“ bleibt stehen, wurde die Zeile bisher stillschweigend übergangen — und
    der zuvor ermittelte Ansprechpartner blieb daneben stehen, ohne noch zu
    irgendeiner Firma zu gehören.
    """
    from openpyxl import load_workbook

    _seed(conn)
    ziel = tmp_path / "bericht.xlsx"
    _arbeitsmappe(ziel, firma="")
    wb = load_workbook(ziel)
    wb["Kandidaten"].cell(3, 4, "Alter Name")
    wb.save(ziel)
    wb.close()
    adapter = FakeAdapter([])

    ergebnis = enrich.aus_excel(conn, 1, ziel, config_dir=_konfig(tmp_path), claude_adapter=adapter)

    assert ergebnis["ohne_firma"] == 1
    assert adapter.calls == []
    ws = load_workbook(ziel)["Kandidaten"]
    assert ws.cell(3, 3).value == "Firma fehlt in dieser Zeile"
    assert not ws.cell(3, 4).value
    assert not ws.cell(3, 5).value


def test_a_locked_workbook_gets_a_sentence_not_a_windows_error(conn: Any, tmp_path: Path) -> None:
    """Auf Windows sperrt Excel die geöffnete Datei — das darf kein Absturz sein.

    Gemessen am 23.08.2026 auf einem echten Windows-Rechner: `os.replace` auf
    eine geöffnete Datei antwortet dort mit `PermissionError: [WinError 5]
    Access is denied`, während dieselbe Zeile auf macOS und Linux durchgeht.
    Auf einem Mac allein war der Fehler deshalb nicht zu sehen.

    Die vorhandene Sperrdatei-Prüfung greift zu früh: Zwischen ihr und dem
    Ersetzen liegen die Modellaufrufe, also Minuten. Wer die Datei in dieser
    Zeit öffnet, kommt genau hier an.

    Der Test stellt die Sperre nach, statt Windows abzuwarten: Was zählt, ist
    die Meldung, und die muss auf jedem System dieselbe sein.
    """
    from openpyxl import load_workbook

    _seed(conn)
    ziel = tmp_path / "bericht.xlsx"
    _arbeitsmappe(ziel)
    vorher = ziel.read_bytes()

    echtes_replace = enrich.os.replace

    def gesperrt(quelle: Any, zielpfad: Any) -> None:
        raise PermissionError(5, "Access is denied", str(zielpfad))

    enrich.os.replace = gesperrt
    try:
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
        with pytest.raises(enrich.ExcelNichtLesbar) as fehler:
            enrich.aus_excel(conn, 1, ziel, config_dir=_konfig(tmp_path), claude_adapter=adapter)
    finally:
        enrich.os.replace = echtes_replace

    meldung = str(fehler.value)
    # Der Anwender muss lesen können, WAS los ist und WAS er tun soll.
    assert "geöffnet" in meldung
    assert "schließen" in meldung
    # Und er muss wissen, dass die bezahlte Arbeit nicht verloren ist.
    assert "Datenbank" in meldung
    # Kein englischer Systemtext, der niemandem hilft.
    assert "WinError" not in meldung and "Access is denied" not in meldung

    # Die Datei des Anwenders ist unangetastet, und es liegt kein Rest herum.
    assert ziel.read_bytes() == vorher
    assert not list(tmp_path.glob(".bericht-*.xlsx"))
    load_workbook(ziel).close()
