"""Keine erfundene Zahl darf in ein Kundendokument (ADR-0029)."""

from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace
from typing import Any

from scanner import kennzahlen
from scanner.claude import ClaudeAufrufFehler
from scanner.db import connect, init_schema

ARTIKEL = (
    "Die Beispiel GmbH baut um. Das Unternehmen beschäftigt rund 3.300 Mitarbeitende "
    "an 27 Standorten und erzielte zuletzt einen Umsatz von 748 Mio. Euro. "
    "Der Wettbewerber Andere AG kommt auf 12.000 Beschäftigte."
)


class Adapter:
    """Antwortet mit vorgegebenem JSON und zählt die Aufrufe."""

    def __init__(self, antwort: dict[str, str]) -> None:
        self.antwort = antwort
        self.aufrufe = 0

    def call(self, rolle: str, prompt: str, **kwargs: Any) -> Any:
        self.aufrufe += 1
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps(self.antwort))]
        )


def _leer() -> dict[str, str]:
    return {feld: "" for m in kennzahlen.MERKMALE for feld in (m, f"{m}_beleg")}


def _antwort(**werte: str) -> dict[str, str]:
    daten = _leer()
    daten.update(werte)
    return daten


def _firma(conn: Any) -> tuple[int, int, int]:
    """(run_id, company_id, assessment_id) mit einem Fund und Artikeltext."""
    run_id = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe) VALUES ('2026-08-26', 'run')"
    ).lastrowid
    company_id = conn.execute(
        """INSERT INTO companies (name, name_normalisiert, erstmals_gesehen)
           VALUES ('Beispiel GmbH', 'beispiel gmbh', '2026-08-26')"""
    ).lastrowid
    finding_id = conn.execute(
        """INSERT INTO findings
           (company_id, titel, quelle_url, quelle_domain, roh_text, url_hash,
            inhalt_hash, gefunden_am, anlassart, run_id)
           VALUES (?, 'Umbau', 'https://example.com/1', 'example.com', ?, 'u1', 'i1', ?,
                   'reorganisation', ?)""",
        (company_id, ARTIKEL, date.today().isoformat(), run_id),
    ).lastrowid
    assessment_id = conn.execute(
        """INSERT INTO assessments
           (finding_id, stufe, ergebnis, kategorie, konfidenz, begruendung, belegzitat,
            belegzitat_geprueft, modell, prompt_version, anlassart, firma_name,
            firma_status, bewertet_am, run_id)
           VALUES (?, 'classify', 'zielsignal', 'ANBAHNUNG', 0.8, 'B', 'Beleg', 1,
                   'm', 'classify@t', 'reorganisation', 'Beispiel GmbH', 'geklaert',
                   '2026-08-26', ?)""",
        (finding_id, run_id),
    ).lastrowid
    conn.commit()
    return int(run_id), int(company_id), int(assessment_id)


def _ermittle(conn: Any, adapter: Any, ids: tuple[int, int, int]) -> dict[str, str | None]:
    run_id, company_id, assessment_id = ids
    return kennzahlen.ermittle(
        conn,
        adapter,
        assessment_id=assessment_id,
        prompt_version="kennzahlen_v1.md@test",
        modell="test-model",
        company_id=company_id,
        firma_name="Beispiel GmbH",
        titel="Umbau",
        roh_text=ARTIKEL,
        quelle_url="https://example.com/1",
        system_prompt="prompt",
        run_id=run_id,
    )


def test_belegte_zahlen_werden_uebernommen(tmp_path: Any) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    ids = _firma(conn)
    adapter = Adapter(
        _antwort(
            mitarbeiterzahl="rund 3.300",
            mitarbeiterzahl_beleg="beschäftigt rund 3.300 Mitarbeitende",
            umsatz="748 Mio. Euro",
            umsatz_beleg="einen Umsatz von 748 Mio. Euro",
            standorte="27 Standorte",
            standorte_beleg="an 27 Standorten",
        )
    )

    werte = _ermittle(conn, adapter, ids)

    assert werte["mitarbeiterzahl"] == "rund 3.300"
    assert werte["umsatz"] == "748 Mio. Euro"
    assert werte["standorte"] == "27 Standorte"
    assert kennzahlen.als_text(werte) == (
        "Mitarbeitende: rund 3.300\nUmsatz: 748 Mio. Euro\nStandorte: 27 Standorte"
    )
    # Die fertige Zelle nennt je Angabe die Herkunft.
    assert kennzahlen.zelle(conn, ids[1]).startswith("Mitarbeitende: rund 3.300 (Artikel)\n")


def test_zahl_ohne_wortwoertlichen_beleg_wird_verworfen() -> None:
    """Der Beleg muss im Text stehen — umformuliert reicht nicht (ADR-0004)."""
    daten = _antwort(
        mitarbeiterzahl="3.300",
        mitarbeiterzahl_beleg="Das Unternehmen hat etwa dreitausenddreihundert Angestellte",
    )
    assert kennzahlen.pruefe(daten, ARTIKEL) == []


def test_erfundene_zahl_mit_echtem_beleg_wird_verworfen() -> None:
    """Der Beleg ist echt, die Zahl daneben nicht. Genau dieser Fall ist gefährlich."""
    daten = _antwort(
        mitarbeiterzahl="9.900",
        mitarbeiterzahl_beleg="beschäftigt rund 3.300 Mitarbeitende",
    )
    assert kennzahlen.pruefe(daten, ARTIKEL) == []


def test_zahl_ohne_ziffern_wird_verworfen() -> None:
    daten = _antwort(
        mitarbeiterzahl="mehrere hundert",
        mitarbeiterzahl_beleg="Die Beispiel GmbH baut um.",
    )
    assert kennzahlen.pruefe(daten, ARTIKEL) == []


def test_leeres_ergebnis_wird_vermerkt_und_nicht_erneut_bezahlt(tmp_path: Any) -> None:
    """Zwei Drittel der Artikel nennen keine Zahl. Ohne Vermerk zahlt jeder Lauf erneut."""
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    ids = _firma(conn)
    adapter = Adapter(_leer())

    _ermittle(conn, adapter, ids)
    _ermittle(conn, adapter, ids)
    _ermittle(conn, adapter, ids)

    assert adapter.aufrufe == 1
    assert (
        conn.execute("SELECT COUNT(*) FROM generated_texts WHERE art = 'kennzahlen'").fetchone()[0]
        == 1
    )
    assert conn.execute("SELECT COUNT(*) FROM company_facts").fetchone()[0] == 0


def test_bekannte_firma_wird_nicht_erneut_gefragt(tmp_path: Any) -> None:
    """Einmal gefunden, gilt die Zahl für die Firma — auch in späteren Berichten."""
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    ids = _firma(conn)
    adapter = Adapter(
        _antwort(
            mitarbeiterzahl="rund 3.300",
            mitarbeiterzahl_beleg="beschäftigt rund 3.300 Mitarbeitende",
            umsatz="748 Mio. Euro",
            umsatz_beleg="einen Umsatz von 748 Mio. Euro",
            standorte="27 Standorte",
            standorte_beleg="an 27 Standorten",
        )
    )

    _ermittle(conn, adapter, ids)
    werte = _ermittle(conn, adapter, ids)

    assert adapter.aufrufe == 1
    assert werte["mitarbeiterzahl"] == "rund 3.300"


def test_leere_zelle_sagt_warum() -> None:
    assert (
        kennzahlen.als_text(dict.fromkeys(kennzahlen.MERKMALE)) == "keine belegte Angabe gefunden"
    )


def test_fataler_fehler_schlaegt_durch(tmp_path: Any) -> None:
    """Ein toter Schlüssel ist nicht das Problem dieser einen Zeile."""
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    ids = _firma(conn)

    class Fatal:
        def call(self, rolle: str, prompt: str, **kwargs: Any) -> Any:
            raise ClaudeAufrufFehler(
                fehlerklasse="auth_fatal",
                status_code=401,
                request_id=None,
                retryable=False,
                kurzmeldung="Authentifizierung fehlgeschlagen.",
            )

    try:
        _ermittle(conn, Fatal(), ids)
    except ClaudeAufrufFehler as fehler:
        assert fehler.fehlerklasse == "auth_fatal"
    else:
        raise AssertionError("Ein auth_fatal muss durchschlagen, nicht verschluckt werden")


def test_voruebergehender_fehler_haelt_den_bericht_nicht_auf(tmp_path: Any) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    ids = _firma(conn)

    class Wackelig:
        def call(self, rolle: str, prompt: str, **kwargs: Any) -> Any:
            raise ClaudeAufrufFehler(
                fehlerklasse="timeout",
                status_code=None,
                request_id=None,
                retryable=True,
                kurzmeldung="Zeitüberschreitung.",
            )

    werte = _ermittle(conn, Wackelig(), ids)

    assert werte == dict.fromkeys(kennzahlen.MERKMALE)
    # Nichts vermerkt: Der Fund wurde nie beantwortet, der nächste Lauf darf fragen.
    assert conn.execute("SELECT COUNT(*) FROM generated_texts").fetchone()[0] == 0


def test_alte_wikidata_angabe_wird_markiert() -> None:
    werte: dict[str, str | None] = dict.fromkeys(kennzahlen.MERKMALE)
    werte["mitarbeiterzahl"] = "1.700, Stand 2011"
    werte["umsatz"] = "4,2 Mrd. EUR, Stand 2025"
    text = kennzahlen.als_text(werte, veraltet_nach_jahren=3, heute_jahr=2026)
    zeilen = text.split("\n")
    assert zeilen[0].endswith(kennzahlen.VERALTET_HINWEIS)
    assert not zeilen[1].endswith(kennzahlen.VERALTET_HINWEIS)
    # Abgeschaltet: keine Markierung.
    assert kennzahlen.VERALTET_HINWEIS not in kennzahlen.als_text(werte, heute_jahr=2026)
