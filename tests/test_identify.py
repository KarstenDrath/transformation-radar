"""Guards around the company identification stage (ADR-0020).

Deliberately narrow. Tests are not a gate in this project (CLAUDE.md), so this
file covers only the places where a silent failure has a measured consequence:

* `brauchbarer_name` is what stands between the model and the `companies`
  table. Every path it fails to reject becomes a company row that matches no
  exclusion list and merges with no real company. The slash case is not
  hypothetical -- it happened on finding 8.
* The collection stage must record its own assignment. Without it, a company
  the pattern matcher recognised and the model later cleared vanishes without
  trace, which is exactly what CLAUDE.md rule 3 forbids.
* The re-judgement query in `rules` must not pick up findings whose verdict is
  still current, or every run re-judges everything forever.
"""

from __future__ import annotations

from pathlib import Path

from scanner import collect, identify
from scanner.collect import RohFund
from scanner.db import connect, init_schema
from scanner.rules import _OFFENE_FUNDE_SQL, regelversion


def _antwort(**felder: object) -> dict[str, object]:
    basis: dict[str, object] = {
        "ist_gegenstand": True,
        "firmenname": "Musterbau GmbH",
        "konfidenz": "hoch",
        "begruendung": "steht im Titel",
    }
    basis.update(felder)
    return basis


def test_brauchbarer_name_nimmt_den_normalfall() -> None:
    assert identify.brauchbarer_name(_antwort()) == "Musterbau GmbH"


def test_brauchbarer_name_lehnt_die_vier_nein_faelle_ab() -> None:
    # 1. Das Modell sagt ausdrücklich, es gebe keinen Gegenstand.
    assert identify.brauchbarer_name(_antwort(ist_gegenstand=False)) is None
    # 2. Leerer Name trotz behauptetem Gegenstand.
    assert identify.brauchbarer_name(_antwort(firmenname="   ")) is None
    # 3. Ein ganzer Satz statt eines Namens.
    assert identify.brauchbarer_name(_antwort(firmenname="X" * 200)) is None
    # 4. Zwei Namen in einem Feld -- der Fall aus Fund 8.
    zwei = "Otto Fuchs Dülken GmbH & Co. KG / NMW Niederrheinische Metallwerke GmbH & Co. KG"
    assert identify.brauchbarer_name(_antwort(firmenname=zwei)) is None


def test_zusammengesetzte_rechtsformen_bleiben_erhalten() -> None:
    """Die Schrägstrich-Sperre darf legitime Namen nicht zerstören."""
    for name in (
        "Hermann Vogt Bedachungen GmbH & Co. KG",
        "ELSTEK Gesellschaft für Elektro-, Licht- und Sicherheitstechnik mbH",
        "Bank für Sozialwirtschaft AG",
    ):
        assert identify.brauchbarer_name(_antwort(firmenname=name)) == name


def test_erfassung_schreibt_ihre_zuordnung_in_die_historie(tmp_path: Path) -> None:
    """Die Zuordnung des Muster-Erkenners überlebt eine Korrektur durch die KI."""
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    conn.execute(
        "INSERT INTO runs (id, gestartet_am, stufe)"
        " VALUES (1, '2026-08-08T00:00:00+00:00', 'collect')"
    )
    conn.commit()
    run_id = 1

    fund = RohFund(
        titel="Führungswechsel bei der Musterbau GmbH",
        quelle_url="https://beispiel.test/a",
        quelle_domain="beispiel.test",
        roh_text="Die Musterbau GmbH hat einen neuen Geschäftsführer.",
        seite_alter=None,
        gefunden_am="2026-08-08T00:00:00+00:00",
        suchauftrag_id="test",
        anlassart="fuehrungswechsel",
    )
    assert collect._fund_einfuegen(conn, run_id, fund) is True

    # Die KI räumt die Zuordnung ab: die Meldung handle von keiner Firma.
    identify._schreibe_zuordnung(
        conn,
        finding_id=1,
        company_id=None,
        firmenname=None,
        quelle=identify.QUELLE_KI,
        ist_gegenstand=False,
        konfidenz="hoch",
        begruendung="kein Unternehmen Gegenstand",
        prompt_version="identify_v1.md@test",
        run_id=run_id,
    )
    conn.commit()

    assert conn.execute("SELECT company_id FROM findings WHERE id = 1").fetchone()[0] is None
    verlauf = [
        (zeile["quelle"], zeile["firmenname"])
        for zeile in conn.execute(
            "SELECT quelle, firmenname FROM finding_companies WHERE finding_id = 1 ORDER BY id"
        )
    ]
    assert verlauf == [("regex", "Musterbau GmbH"), ("ki", None)]


def test_zweite_erfassung_desselben_funds_erzeugt_keine_dublette(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    conn.execute(
        "INSERT INTO runs (id, gestartet_am, stufe)"
        " VALUES (1, '2026-08-08T00:00:00+00:00', 'collect')"
    )
    conn.commit()
    run_id = 1
    fund = RohFund(
        titel="Nachfolge bei der Beispiel AG",
        quelle_url="https://beispiel.test/b",
        quelle_domain="beispiel.test",
        roh_text="Die Beispiel AG regelt ihre Nachfolge.",
        seite_alter=None,
        gefunden_am="2026-08-08T00:00:00+00:00",
        suchauftrag_id="test",
        anlassart="nachfolge",
    )
    collect._fund_einfuegen(conn, run_id, fund)
    collect._fund_einfuegen(conn, run_id, fund)
    assert conn.execute("SELECT COUNT(*) FROM finding_companies").fetchone()[0] == 1


def test_regeln_bewerten_erst_neu_wenn_sich_die_firma_geaendert_hat(tmp_path: Path) -> None:
    """Sonst wäre jeder Fund in jedem Lauf dauerhaft offen."""
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    conn.executescript(
        """
        INSERT INTO runs (id, gestartet_am, stufe)
            VALUES (1, '2026-08-08T00:00:00+00:00', 'rules');
        INSERT INTO companies (id, name, name_normalisiert, erstmals_gesehen)
            VALUES (1, 'Alt GmbH', 'alt', '2026-08-08'), (2, 'Neu GmbH', 'neu', '2026-08-08');
        INSERT INTO findings (id, company_id, titel, quelle_url, quelle_domain, roh_text,
                              url_hash, inhalt_hash, gefunden_am, run_id)
            VALUES (1, 1, 't', 'u', 'd', 'r', 'h1', 'i1', '2026-08-08', 1);
        """
    )
    # executescript kennt keine Parameter, die Pruefsumme kommt deshalb separat.
    # Sie traegt seit dem 12.08.2026 die Firma im Schluessel — sonst kollidiert
    # eine Neuzuordnung mit dem eindeutigen Index (siehe scanner/rules.py).
    version = regelversion(None)
    conn.execute(
        """INSERT INTO assessments (finding_id, stufe, ergebnis, konfidenz, begruendung,
                                    firma_name, prompt_version, bewertet_am, run_id)
           VALUES (1, 'rules', 'weiter', 1.0, 'geprueft', 'Alt GmbH', ?, '2026-08-08', 1)""",
        (f"{version}@alt gmbh",),
    )
    assert conn.execute(_OFFENE_FUNDE_SQL, (version,)).fetchall() == []

    conn.execute("UPDATE findings SET company_id = 2 WHERE id = 1")
    conn.commit()
    offen = conn.execute(_OFFENE_FUNDE_SQL, (version,)).fetchall()
    assert [zeile["finding_id"] for zeile in offen] == [1]
