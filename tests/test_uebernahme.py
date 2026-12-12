"""Entries typed into one workbook must reappear in the next one (ADR-0028)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from openpyxl import load_workbook

from scanner import report, uebernahme
from scanner.db import connect, init_schema


class FakeAdapter:
    def call(self, rolle: str, prompt: str, **kwargs: Any) -> Any:
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="Gesprächseinstieg")])


def _seed(conn: Any, anzahl: int = 3) -> int:
    """`anzahl` candidates, each with its own company, finding and assessment."""
    run_id = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe) VALUES ('2026-08-25', 'run')"
    ).lastrowid
    for index in range(anzahl):
        company_id = conn.execute(
            """INSERT INTO companies (name, name_normalisiert, erstmals_gesehen)
               VALUES (?, ?, '2026-08-25')""",
            (f"Firma {index} GmbH", f"firma {index}"),
        ).lastrowid
        finding_id = conn.execute(
            """INSERT INTO findings
               (company_id, titel, quelle_url, quelle_domain, roh_text, url_hash,
                inhalt_hash, gefunden_am, anlassart, run_id)
               VALUES (?, ?, ?, 'example.com', 'Beleg im Volltext', ?, ?, ?,
                       'reorganisation', ?)""",
            (
                company_id,
                f"Umbau {index}",
                f"https://example.com/{index}",
                f"url-{index}",
                f"inhalt-{index}",
                date.today().isoformat(),
                run_id,
            ),
        ).lastrowid
        conn.execute(
            """INSERT INTO assessments
               (finding_id, stufe, ergebnis, kategorie, konfidenz, begruendung,
                belegzitat, belegzitat_geprueft, modell, prompt_version,
                anlassart, firma_name, firma_status, bewertet_am, run_id)
               VALUES (?, 'classify', 'zielsignal', 'ANBAHNUNG', ?, 'Begründung',
                       'Beleg im Volltext', 1, 'test-model', 'classify@test',
                       'reorganisation', ?, 'geklaert', '2026-08-25', ?)""",
            (finding_id, 0.50 + index / 100, f"Firma {index} GmbH", run_id),
        )
    conn.commit()
    assert run_id is not None
    return int(run_id)


# The sheets a case can stand on and be written in (ADR-0039).
ARBEITSBLAETTER = ("Kandidaten", "In Arbeit", "Archiv")


def _spalten(ws: Any) -> tuple[int, dict[str, int]]:
    """(header row, {header text: column number}) — never a fixed letter."""
    for zeile in range(1, 6):
        if str(ws.cell(zeile, 1).value or "").strip() == "Rang":
            return zeile, {str(z.value).strip(): z.column for z in ws[zeile] if z.value is not None}
    raise AssertionError("Keine Kopfzeile gefunden")


def _zeilen_nach_firma(pfad: Path) -> dict[str, dict[str, Any]]:
    """{company: {column header: value, "Blatt": sheet}} — as the reader sees it."""
    wb = load_workbook(pfad, data_only=False)
    ergebnis: dict[str, dict[str, Any]] = {}
    for name in ARBEITSBLAETTER:
        ws = wb[name]
        kopfzeile, spalten = _spalten(ws)
        for zeile in range(kopfzeile + 1, ws.max_row + 1):
            firma = str(ws.cell(zeile, spalten["Unternehmen"]).value or "").strip()
            if firma:
                ergebnis[firma] = {kopf: ws.cell(zeile, s).value for kopf, s in spalten.items()}
                ergebnis[firma]["Blatt"] = name
    return ergebnis


def _eintragen(pfad: Path, firma: str, eintraege: dict[str, str]) -> None:
    """Type into the reader's columns of one row, exactly as a human would."""
    wb = load_workbook(pfad)
    for name in ARBEITSBLAETTER:
        ws = wb[name]
        kopfzeile, spalten = _spalten(ws)
        for zeile in range(kopfzeile + 1, ws.max_row + 1):
            if str(ws.cell(zeile, spalten["Unternehmen"]).value or "").strip() == firma:
                for kopf, wert in eintraege.items():
                    ws.cell(zeile, spalten[kopf], wert)
                wb.save(pfad)
                wb.close()
                return
    wb.close()
    raise AssertionError(f"Firma {firma} steht nicht im Blatt")


def test_eintragungen_stehen_im_naechsten_bericht_wieder_da(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    berichte = tmp_path / "berichte"

    erster = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())

    # Die Spalte trägt die Fund-Nummer, nicht den Rang.
    zeilen = _zeilen_nach_firma(erster)
    assert all(isinstance(z["Fund-Nr."], int) for z in zeilen.values())
    assert zeilen["Firma 1 GmbH"]["Ihre Notiz"] in (None, "")

    _eintragen(
        erster,
        "Firma 1 GmbH",
        {
            "Ihre Entscheidung": "in Arbeit",
            "Stand im Vertrieb": "kontaktiert",
            "Ihre Notiz": "Rückruf am Montag vereinbart",
        },
    )

    zweiter = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    assert zweiter != erster

    neu = _zeilen_nach_firma(zweiter)["Firma 1 GmbH"]
    # Das Menüwort „in Arbeit“ wird als gewöhnliche Freigabe gespeichert.
    assert neu["Ihre Entscheidung"] == "in Arbeit"
    assert (
        conn.execute(
            "SELECT entscheidung FROM review_decisions ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
        == "freigegeben"
    )
    assert neu["Stand im Vertrieb"] == "kontaktiert"
    assert neu["Ihre Notiz"] == "Rückruf am Montag vereinbart"

    # Die anderen Zeilen bleiben unberührt — kein Übertrag auf die Nachbarn.
    andere = _zeilen_nach_firma(zweiter)["Firma 0 GmbH"]
    assert andere["Ihre Notiz"] in (None, "")
    assert andere["Ihre Entscheidung"] == "offen"


def test_zuordnung_folgt_dem_fund_nicht_dem_rang(tmp_path: Path) -> None:
    """Der Rang ändert sich jede Woche. Die Notiz darf nicht mitwandern."""
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    berichte = tmp_path / "berichte"

    erster = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    vorher = _zeilen_nach_firma(erster)
    assert vorher["Firma 2 GmbH"]["Rang"] == 1  # höchste Konfidenz, also oben

    _eintragen(erster, "Firma 2 GmbH", {"Ihre Notiz": "gehört zu Firma 2"})

    # Die Rangfolge umdrehen: Firma 0 bekommt jetzt die höchste Konfidenz.
    conn.execute(
        """UPDATE assessments SET konfidenz = 0.99
           WHERE finding_id = (SELECT id FROM findings WHERE titel = 'Umbau 0')"""
    )
    conn.commit()

    zweiter = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    nachher = _zeilen_nach_firma(zweiter)

    assert nachher["Firma 0 GmbH"]["Rang"] == 1
    assert nachher["Firma 0 GmbH"]["Ihre Notiz"] in (None, "")
    assert nachher["Firma 2 GmbH"]["Ihre Notiz"] == "gehört zu Firma 2"


def test_unveraenderte_eintragung_wird_nicht_erneut_geschrieben(tmp_path: Path) -> None:
    """Sonst hinge nach zwanzig Läufen zwanzigmal dieselbe Entscheidung am Fund."""
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    berichte = tmp_path / "berichte"

    erster = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    _eintragen(
        erster,
        "Firma 1 GmbH",
        {"Ihre Entscheidung": "freigegeben", "Ihre Notiz": "eine Notiz"},
    )

    report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())

    assert conn.execute("SELECT COUNT(*) FROM review_decisions").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM report_notizen").fetchone()[0] == 1


def test_ungueltiger_wert_wird_gemeldet_statt_geschrieben(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    berichte = tmp_path / "berichte"

    erster = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    _eintragen(erster, "Firma 1 GmbH", {"Ihre Entscheidung": "vielleicht später"})

    ergebnis = uebernahme.aus_vorherigem_bericht(conn, run_id, berichte_dir=berichte)

    assert ergebnis.entscheidungen == 0
    assert conn.execute("SELECT COUNT(*) FROM review_decisions").fetchone()[0] == 0
    assert any("vielleicht später" in h for h in ergebnis.hinweise)


def test_notiz_laesst_sich_wieder_leeren(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    berichte = tmp_path / "berichte"

    erster = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    _eintragen(erster, "Firma 1 GmbH", {"Ihre Notiz": "war ein Irrtum"})
    zweiter = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    assert _zeilen_nach_firma(zweiter)["Firma 1 GmbH"]["Ihre Notiz"] == "war ein Irrtum"

    _eintragen(zweiter, "Firma 1 GmbH", {"Ihre Notiz": ""})
    dritter = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())

    assert _zeilen_nach_firma(dritter)["Firma 1 GmbH"]["Ihre Notiz"] in (None, "")
    # Die alte Fassung bleibt lesbar — angehängt, nicht überschrieben.
    assert conn.execute("SELECT COUNT(*) FROM report_notizen").fetchone()[0] == 2


def test_alte_mappe_ohne_schluesselspalte_haelt_den_lauf_nicht_auf(tmp_path: Path) -> None:
    """Eine Datei aus einer früheren Fassung wird gemeldet, nicht zum Fehler."""
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    berichte = tmp_path / "berichte"

    erster = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    wb = load_workbook(erster)
    ws = wb["Kandidaten"]
    kopfzeile, spalten = _spalten(ws)
    ws.delete_cols(spalten["Fund-Nr."])
    wb.save(erster)
    wb.close()

    ergebnis = uebernahme.aus_vorherigem_bericht(conn, run_id, berichte_dir=berichte)
    assert ergebnis.entscheidungen == 0
    assert any("ältere" in h for h in ergebnis.hinweise)
    # Die Datei wurde gefunden, war nur nicht auswertbar. Der Satz darf das nicht
    # als „keine neuen Eintragungen“ ausgeben — das läse sich wie ein Erfolg.
    assert ergebnis.datei is not None
    assert "kein früherer Bericht" not in ergebnis.als_satz()
    assert "siehe Hinweis" in ergebnis.als_satz()

    # Und der Bericht entsteht trotzdem.
    zweiter = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    assert zweiter.exists()


def test_ohne_vorherigen_bericht_passiert_nichts(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    _seed(conn)

    ergebnis = uebernahme.aus_vorherigem_bericht(conn, None, berichte_dir=tmp_path / "leer")

    assert ergebnis.datei is None
    assert ergebnis.zeilen == 0
    assert "kein früherer Bericht" in ergebnis.als_satz()


# ------------------------------------------------- Grund-Kategorie (ADR-0036)


def test_grund_wird_uebernommen_und_steht_wieder_in_der_mappe(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    berichte = tmp_path / "berichte"

    erster = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    # Freigegeben, damit die Zeile in der Liste bleibt und der Grund sichtbar ist.
    _eintragen(
        erster, "Firma 1 GmbH", {"Ihre Entscheidung": "freigegeben", "Grund": "bereits Kunde"}
    )
    zweiter = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())

    assert _zeilen_nach_firma(zweiter)["Firma 1 GmbH"]["Grund"] == "bereits Kunde"
    # Gespeichert wird der Schlüssel, nicht der Anzeigetext.
    assert [r[0] for r in conn.execute("SELECT grund FROM review_gruende")] == ["bereits_kunde"]


def test_nachgetragener_grund_zaehlt_die_entscheidung_nicht_doppelt(tmp_path: Path) -> None:
    """Der Kern von ADR-0036: Grund und Entscheidung liegen getrennt."""
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    berichte = tmp_path / "berichte"

    erster = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    _eintragen(erster, "Firma 1 GmbH", {"Ihre Entscheidung": "freigegeben"})
    zweiter = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    _eintragen(zweiter, "Firma 1 GmbH", {"Grund": "Sonstiges"})
    report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())

    assert conn.execute("SELECT COUNT(*) FROM review_decisions").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM review_gruende").fetchone()[0] == 1


def test_grund_ausserhalb_der_liste_wird_gemeldet(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    berichte = tmp_path / "berichte"

    erster = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    _eintragen(erster, "Firma 1 GmbH", {"Grund": "Bauchgefühl"})

    ergebnis = uebernahme.aus_vorherigem_bericht(conn, run_id, berichte_dir=berichte)

    assert ergebnis.gruende == 0
    assert conn.execute("SELECT COUNT(*) FROM review_gruende").fetchone()[0] == 0
    assert any("Bauchgefühl" in h and "Ihre Notiz" in h for h in ergebnis.hinweise)


def test_von_hand_getippter_grund_wird_erkannt(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    berichte = tmp_path / "berichte"

    erster = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    _eintragen(erster, "Firma 1 GmbH", {"Grund": "  Zu Klein "})
    uebernahme.aus_vorherigem_bericht(conn, run_id, berichte_dir=berichte)

    assert [r[0] for r in conn.execute("SELECT grund FROM review_gruende")] == ["zu_klein"]


def test_abgelehnter_fall_zeigt_den_grund_im_blatt_aussortiert(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    berichte = tmp_path / "berichte"

    erster = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    _eintragen(erster, "Firma 1 GmbH", {"Ihre Entscheidung": "abgelehnt", "Grund": "nur Formalie"})
    zweiter = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())

    texte = [
        str(zelle.value)
        for reihe in load_workbook(zweiter)["Aussortiert"].iter_rows()
        for zelle in reihe
        if zelle.value
    ]
    assert any("Von Hand abgelehnt: nur Formalie" in t for t in texte)


# ------------------------------------------- Berichtsordner und neueste Mappe


def test_neueste_mappe_nach_dateidatum_nicht_nach_aenderungszeit(tmp_path: Path) -> None:
    """Wer im geteilten Ordner einen alten Bericht öffnet, macht ihn nicht zum neuesten."""
    import os

    alt = tmp_path / "2026-11-16.xlsx"
    neu = tmp_path / "2026-12-05.xlsx"
    fremd = tmp_path / "LC Transformation Radar.xlsx"
    for datei in (alt, neu, fremd):
        datei.write_bytes(b"")
    os.utime(neu, (1_000_000, 1_000_000))
    os.utime(alt, (2_000_000, 2_000_000))
    os.utime(fremd, (3_000_000, 3_000_000))

    assert uebernahme._juengster_bericht(tmp_path) == neu


def test_umbenannte_kopie_zaehlt_mit_ihrem_datum(tmp_path: Path) -> None:
    import os

    original = tmp_path / "2026-11-16.xlsx"
    kopie = tmp_path / "Radar_2026-11-16.xlsx"
    for datei in (original, kopie):
        datei.write_bytes(b"")
    os.utime(original, (1_000_000, 1_000_000))
    os.utime(kopie, (2_000_000, 2_000_000))

    assert uebernahme._juengster_bericht(tmp_path) == kopie


def test_ordner_ohne_bericht_ist_kein_fehler(tmp_path: Path) -> None:
    (tmp_path / "LC Transformation Radar.xlsx").write_bytes(b"")
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)

    assert uebernahme.aus_vorherigem_bericht(conn, berichte_dir=tmp_path).datei is None


# ------------------------------------------------------ Arbeitsliste (ADR-0039)


def test_freigegebener_fall_wandert_nach_in_arbeit_und_behaelt_lead(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    berichte = tmp_path / "berichte"

    erster = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    assert _zeilen_nach_firma(erster)["Firma 1 GmbH"]["Blatt"] == "Kandidaten"
    _eintragen(erster, "Firma 1 GmbH", {"Ihre Entscheidung": "freigegeben"})

    zweiter = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    zeile = _zeilen_nach_firma(zweiter)["Firma 1 GmbH"]
    assert zeile["Blatt"] == "In Arbeit"
    # Eingetragen im Blatt „In Arbeit“ — gelesen wird jedes Blatt mit Fund-Nr.
    _eintragen(
        zweiter,
        "Firma 1 GmbH",
        {
            "Lead": "Martin",
            "Nächster Schritt": "Termin im Januar",
            "Stand im Vertrieb": "kontaktiert",
        },
    )

    dritter = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    zeile = _zeilen_nach_firma(dritter)["Firma 1 GmbH"]
    assert zeile["Blatt"] == "In Arbeit"
    assert zeile["Lead"] == "Martin"
    assert zeile["Nächster Schritt"] == "Termin im Januar"
    verlauf = str(zeile["Verlauf"])
    assert "Entscheidung: freigegeben" in verlauf
    assert "Vertrieb: kontaktiert" in verlauf
    assert "Lead: Martin" in verlauf

    # Unverändert gelesen, wird nichts doppelt geschrieben.
    report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    assert conn.execute("SELECT COUNT(*) FROM report_eingaben").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM review_decisions").fetchone()[0] == 1


def test_abgeschlossener_fall_steht_im_archiv(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    berichte = tmp_path / "berichte"

    erster = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    _eintragen(
        erster,
        "Firma 2 GmbH",
        {"Ihre Entscheidung": "freigegeben", "Stand im Vertrieb": "abgeschlossen"},
    )
    zweiter = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())

    zeilen = _zeilen_nach_firma(zweiter)
    assert zeilen["Firma 2 GmbH"]["Blatt"] == "Archiv"
    # Jeder Fall steht in genau einem Blatt.
    wb = load_workbook(zweiter, data_only=False)
    fundnummern = [
        z[-1]
        for name in ARBEITSBLAETTER
        for z in wb[name].iter_rows(min_row=3, values_only=True)
        if z[0] is not None
    ]
    assert len(fundnummern) == len(set(fundnummern))


def test_zurueckholen_aus_aussortiert(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    berichte = tmp_path / "berichte"

    erster = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    _eintragen(erster, "Firma 0 GmbH", {"Ihre Entscheidung": "abgelehnt"})
    zweiter = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    assert "Firma 0 GmbH" not in _zeilen_nach_firma(zweiter)

    wb = load_workbook(zweiter)
    ws = wb["Aussortiert"]
    kopf = [str(z.value) for z in ws[2]]
    for zeile in range(3, ws.max_row + 1):
        if ws.cell(zeile, kopf.index("Firma") + 1).value == "Firma 0 GmbH":
            ws.cell(zeile, kopf.index("Zurückholen") + 1, "ja")
    wb.save(zweiter)
    wb.close()

    dritter = report.run(conn, run_id, berichte_dir=berichte, claude_adapter=FakeAdapter())
    assert _zeilen_nach_firma(dritter)["Firma 0 GmbH"]["Blatt"] == "In Arbeit"


def test_beziehung_steht_in_der_mappe(tmp_path: Path, monkeypatch: Any) -> None:
    """ADR-0040: a listed company carries its relationship text."""
    from scanner import beziehungen

    liste = tmp_path / "liste"
    liste.mkdir()
    (liste / beziehungen.DATEINAME).write_text(
        "beziehungen:\n  - name: Firma 1\n    beziehung: Bestandskunde\n", encoding="utf-8"
    )
    monkeypatch.setattr(beziehungen, "CONFIG_DIR", liste)
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)

    pfad = report.run(conn, run_id, berichte_dir=tmp_path / "b", claude_adapter=FakeAdapter())
    zeilen = _zeilen_nach_firma(pfad)
    assert zeilen["Firma 1 GmbH"]["Beziehung LC"] == "Bestandskunde"
    assert zeilen["Firma 0 GmbH"]["Beziehung LC"] in (None, "")
