"""Website und Wikidata als weitere Quellen für die Spalte „Kennzahlen" (ADR-0033)."""

from __future__ import annotations

import json
import shutil
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx

from scanner import kennzahlen, wikidata
from scanner.claude import CONFIG_DIR, ClaudeAufrufFehler
from scanner.db import connect, init_schema

STARTSEITE = (
    "<html><body><h1>Beispiel GmbH</h1><p>Die Beispiel GmbH ist ein Familienunternehmen "
    "in dritter Generation. Wir beschäftigen über 1.200 Mitarbeitende an 14 Standorten. "
    "Gegründet 1923 in Wiesbaden, sind wir heute Hersteller von Industriefiltern für "
    "Kunden in ganz Europa. Qualität, Verlässlichkeit und Nähe prägen unsere Arbeit seit "
    "vier Generationen.</p></body></html>"
)


class Adapter:
    """Antwortet je Rolle mit vorgegebenem JSON und zählt die Aufrufe."""

    def __init__(self, antworten: dict[str, dict[str, str]]) -> None:
        self.antworten = antworten
        self.aufrufe: list[str] = []

    def call(self, rolle: str, prompt: str, **kwargs: Any) -> Any:
        self.aufrufe.append(rolle)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps(self.antworten[rolle]))]
        )


def _leer() -> dict[str, str]:
    return {feld: "" for m in kennzahlen.MERKMALE for feld in (m, f"{m}_beleg")}


def _antwort(**werte: str) -> dict[str, str]:
    daten = _leer()
    daten.update(werte)
    return daten


def _config(tmp_path: Path, *, wikidata_aktiv: bool = False) -> Path:
    ziel = tmp_path / "config"
    shutil.copytree(CONFIG_DIR, ziel)
    pfad = ziel / "kennzahlen.yaml"
    # Unabhängig von der ausgelieferten Einstellung: Jeder Test sagt selbst,
    # ob Wikidata an ist.
    text = pfad.read_text(encoding="utf-8").replace("\r\n", "\n")
    text = text.replace("wikidata:\n  aktiv: true", "wikidata:\n  aktiv: false")
    if wikidata_aktiv:
        text = text.replace("wikidata:\n  aktiv: false", "wikidata:\n  aktiv: true")
    assert f"wikidata:\n  aktiv: {'true' if wikidata_aktiv else 'false'}" in text
    pfad.write_text(text, encoding="utf-8")
    return ziel


def _firma(conn: Any, *, domain: str | None = "beispiel.test") -> tuple[int, int]:
    run_id = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe) VALUES ('2026-10-06', 'run')"
    ).lastrowid
    company_id = conn.execute(
        """INSERT INTO companies (name, name_normalisiert, domain, erstmals_gesehen)
           VALUES ('Beispiel GmbH', 'beispiel gmbh', ?, '2026-10-06')""",
        (domain,),
    ).lastrowid
    if domain:
        # Rechtsprüfung schon gespeichert und gültig -- so prüft der Test den
        # Kennzahlen-Weg, nicht noch einmal die Prüfung aus ADR-0032.
        conn.execute(
            """INSERT INTO firmenseiten_pruefung
               (domain, lesen_erlaubt, grund, geprueft_am, gueltig_bis)
               VALUES (?, 1, 'robots.txt erlaubt', ?, ?)""",
            (domain, date.today().isoformat(), (date.today() + timedelta(days=30)).isoformat()),
        )
    conn.commit()
    return int(run_id), int(company_id)


def _website(seiten: dict[str, str]) -> tuple[httpx.Client, list[str]]:
    abgerufen: list[str] = []

    def antwort(anfrage: httpx.Request) -> httpx.Response:
        abgerufen.append(anfrage.url.path)
        html = seiten.get(anfrage.url.path)
        if html is None:
            return httpx.Response(404)
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    return httpx.Client(transport=httpx.MockTransport(antwort)), abgerufen


def _von_firmenseite(conn: Any, adapter: Any, ids: tuple[int, int], **kwargs: Any) -> Any:
    run_id, company_id = ids
    return kennzahlen.von_firmenseite(
        conn,
        adapter,
        company_id=company_id,
        firma_name="Beispiel GmbH",
        prompt_version="kennzahlen_v1.md@test",
        system_prompt="prompt",
        run_id=run_id,
        **kwargs,
    )


# ------------------------------------------------------- Wort-Angaben


def test_wortangabe_muss_im_beleg_stehen() -> None:
    text = "Das Wiesbadener Unternehmen ist ein Maschinenbauer mit Sitz in Wiesbaden."
    beleg = "ein Maschinenbauer mit Sitz in Wiesbaden"
    assert kennzahlen.wert_belegt("sitz_ort", "Wiesbaden", beleg, text)
    assert kennzahlen.wert_belegt("branche_angabe", "Maschinenbauer", beleg, text)
    # Umformuliert -- steht so nicht im Beleg.
    assert not kennzahlen.wert_belegt("branche_angabe", "Anlagenbau", beleg, text)
    # Echter Beleg, erfundener Ort daneben.
    assert not kennzahlen.wert_belegt("sitz_ort", "Mainz", beleg, text)


def test_gruendungsjahr_muss_ein_jahr_sein() -> None:
    text = "Gegründet 1923 in Wiesbaden, seit 100 Jahren am Markt."
    assert kennzahlen.wert_belegt("gruendungsjahr", "1923", "Gegründet 1923 in Wiesbaden", text)
    assert not kennzahlen.wert_belegt("gruendungsjahr", "100", "seit 100 Jahren am Markt", text)


# ------------------------------------------------------- Website


def test_website_fuellt_luecken_mit_beleg_und_herkunft(tmp_path: Path) -> None:
    config_dir = _config(tmp_path)
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    ids = _firma(conn)
    client, _ = _website({"/": STARTSEITE})
    adapter = Adapter(
        {
            "kennzahlen": _antwort(
                mitarbeiterzahl="über 1.200",
                mitarbeiterzahl_beleg="Wir beschäftigen über 1.200 Mitarbeitende",
                gruendungsjahr="1923",
                gruendungsjahr_beleg="Gegründet 1923 in Wiesbaden",
                sitz_ort="Wiesbaden",
                sitz_ort_beleg="Gegründet 1923 in Wiesbaden",
                eigentuemer_angabe="Familienunternehmen in dritter Generation",
                eigentuemer_angabe_beleg="ist ein Familienunternehmen in dritter Generation",
                # Steht so nicht auf der Seite -- muss verworfen werden.
                branche_angabe="Filterhersteller",
                branche_angabe_beleg="Filterhersteller aus Wiesbaden",
            )
        }
    )

    gespeichert = _von_firmenseite(conn, adapter, ids, client=client, config_dir=config_dir)

    assert gespeichert == {
        "mitarbeiterzahl": "über 1.200",
        "gruendungsjahr": "1923",
        "sitz_ort": "Wiesbaden",
        "eigentuemer_angabe": "Familienunternehmen in dritter Generation",
    }
    zeilen = conn.execute(
        "SELECT DISTINCT quelle_typ, quelle_url FROM company_facts WHERE company_id = ?",
        (ids[1],),
    ).fetchall()
    assert [tuple(z) for z in zeilen] == [("unternehmen_selbst", "https://beispiel.test/")]
    zelle = kennzahlen.zelle(conn, ids[1])
    assert "Mitarbeitende: über 1.200 (Website)" in zelle
    assert "Filterhersteller" not in zelle


def test_website_wird_nicht_jede_woche_erneut_gefragt(tmp_path: Path) -> None:
    config_dir = _config(tmp_path)
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    ids = _firma(conn)
    client, _ = _website({"/": STARTSEITE})
    adapter = Adapter({"kennzahlen": _leer()})

    for _ in range(3):
        _von_firmenseite(conn, adapter, ids, client=client, config_dir=config_dir)

    assert adapter.aufrufe == ["kennzahlen"]
    assert conn.execute("SELECT COUNT(*) FROM kennzahlen_abfragen").fetchone()[0] == 1


def test_gesperrte_website_wird_nicht_gelesen(tmp_path: Path) -> None:
    config_dir = _config(tmp_path)
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    ids = _firma(conn)
    conn.execute("UPDATE firmenseiten_pruefung SET lesen_erlaubt = 0, grund = 'robots.txt'")
    conn.commit()
    client, abgerufen = _website({"/": STARTSEITE})
    adapter = Adapter({"kennzahlen": _leer()})

    assert _von_firmenseite(conn, adapter, ids, client=client, config_dir=config_dir) == {}
    assert abgerufen == []
    assert adapter.aufrufe == []
    grund = conn.execute("SELECT grund FROM kennzahlen_abfragen").fetchone()[0]
    assert grund.startswith("Website darf nicht gelesen werden")


def test_impressum_bleibt_auch_fuer_kennzahlen_zu(tmp_path: Path) -> None:
    config_dir = _config(tmp_path)
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    ids = _firma(conn)
    startseite = STARTSEITE.replace("</body>", '<a href="/impressum">Unternehmen</a></body>')
    client, abgerufen = _website({"/": startseite, "/impressum": STARTSEITE})

    _von_firmenseite(
        conn, Adapter({"kennzahlen": _leer()}), ids, client=client, config_dir=config_dir
    )

    assert "/impressum" not in abgerufen


def test_voruebergehender_fehler_wird_nicht_vermerkt(tmp_path: Path) -> None:
    config_dir = _config(tmp_path)
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    ids = _firma(conn)
    client, _ = _website({"/": STARTSEITE})

    class Wackelig:
        def call(self, rolle: str, prompt: str, **kwargs: Any) -> Any:
            raise ClaudeAufrufFehler(
                fehlerklasse="timeout",
                status_code=None,
                request_id=None,
                retryable=True,
                kurzmeldung="Zeitüberschreitung.",
            )

    assert _von_firmenseite(conn, Wackelig(), ids, client=client, config_dir=config_dir) == {}
    assert conn.execute("SELECT COUNT(*) FROM kennzahlen_abfragen").fetchone()[0] == 0


# ------------------------------------------------------- Wikidata


def _aussage(wert: Any, jahr: int | None = None, rang: str = "normal") -> dict[str, Any]:
    aussage: dict[str, Any] = {
        "rank": rang,
        "mainsnak": {"snaktype": "value", "datavalue": {"value": wert}},
    }
    if jahr:
        aussage["qualifiers"] = {
            "P585": [{"datavalue": {"value": {"time": f"+{jahr}-00-00T00:00:00Z"}}}]
        }
    return aussage


EINTRAG = {
    "id": "Q1",
    "labels": {"de": {"value": "Beispiel"}},
    "aliases": {"de": [{"value": "Beispiel GmbH"}]},
    "claims": {
        "P17": [_aussage({"id": "Q183"})],
        "P1128": [
            _aussage({"amount": "+1100", "unit": "1"}, 2022),
            _aussage({"amount": "+1250", "unit": "1"}, 2024),
            _aussage({"amount": "+99999", "unit": "1"}, 2025, rang="deprecated"),
        ],
        "P2139": [
            _aussage({"amount": "+748000000", "unit": "http://www.wikidata.org/entity/Q4916"}, 2023)
        ],
        "P571": [_aussage({"time": "+1923-00-00T00:00:00Z"})],
        "P159": [_aussage({"id": "Q2"})],
        "P452": [_aussage({"id": "Q3"})],
    },
}


def _wikidata(eintraege: dict[str, dict[str, Any]]) -> tuple[httpx.Client, list[str]]:
    abgerufen: list[str] = []

    def antwort(anfrage: httpx.Request) -> httpx.Response:
        abgerufen.append(str(anfrage.url))
        qid = anfrage.url.path.rsplit("/", 1)[-1].removesuffix(".json")
        if not anfrage.url.path.startswith("/wiki/Special:EntityData/") or qid not in eintraege:
            return httpx.Response(404)
        return httpx.Response(200, json={"entities": {qid: eintraege[qid]}})

    return httpx.Client(transport=httpx.MockTransport(antwort)), abgerufen


NEBENEINTRAEGE = {
    "Q1": EINTRAG,
    "Q2": {"id": "Q2", "labels": {"de": {"value": "Wiesbaden"}}},
    "Q3": {"id": "Q3", "labels": {"de": {"value": "Filtertechnik"}}},
}


def test_wikidata_werte_werden_mechanisch_gelesen() -> None:
    assert wikidata.beschaeftigte(EINTRAG) == "1.250, Stand 2024"
    assert wikidata.umsatz(EINTRAG) == "748 Mio. Euro, Stand 2023"
    assert wikidata.gruendungsjahr(EINTRAG) == "1923"
    assert wikidata.in_deutschland(EINTRAG)


def test_wikidata_name_muss_vollstaendig_passen() -> None:
    assert wikidata.name_passt(EINTRAG, "Beispiel GmbH")
    assert not wikidata.name_passt(EINTRAG, "Beispiel Logistik GmbH")


def test_wikidata_ist_ohne_freigabe_aus(tmp_path: Path) -> None:
    config_dir = _config(tmp_path)
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id, company_id = _firma(conn, domain=None)
    client, abgerufen = _wikidata(NEBENEINTRAEGE)
    adapter = Adapter({"wikidata": {"qid": "Q1"}})

    assert (
        wikidata.ergaenze(
            conn,
            adapter,
            company_id=company_id,
            firma_name="Beispiel GmbH",
            run_id=run_id,
            client=client,
            config_dir=config_dir,
        )
        == {}
    )
    assert adapter.aufrufe == []
    assert abgerufen == []


def test_wikidata_fuellt_luecken_nach_pruefung(tmp_path: Path) -> None:
    config_dir = _config(tmp_path, wikidata_aktiv=True)
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id, company_id = _firma(conn, domain=None)
    client, abgerufen = _wikidata(NEBENEINTRAEGE)
    adapter = Adapter({"wikidata": {"qid": "Q1"}})

    gespeichert = wikidata.ergaenze(
        conn,
        adapter,
        company_id=company_id,
        firma_name="Beispiel GmbH",
        run_id=run_id,
        client=client,
        config_dir=config_dir,
    )

    assert gespeichert == {
        "mitarbeiterzahl": "1.250, Stand 2024",
        "umsatz": "748 Mio. Euro, Stand 2023",
        "gruendungsjahr": "1923",
        "sitz_ort": "Wiesbaden",
        "branche_angabe": "Filtertechnik",
    }
    # Nur der in der robots.txt erlaubte Pfad, nie die gesperrte Such-API.
    assert all("/wiki/Special:EntityData/" in adresse for adresse in abgerufen)
    assert conn.execute("SELECT wikidata_id FROM companies").fetchone()[0] == "Q1"
    assert "Mitarbeitende: 1.250, Stand 2024 (Wikidata)" in kennzahlen.zelle(conn, company_id)


def test_wikidata_eintrag_ausserhalb_deutschlands_wird_verworfen(tmp_path: Path) -> None:
    config_dir = _config(tmp_path, wikidata_aktiv=True)
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id, company_id = _firma(conn, domain=None)
    oesterreich = {**EINTRAG, "claims": {**EINTRAG["claims"], "P17": [_aussage({"id": "Q40"})]}}
    client, _ = _wikidata({**NEBENEINTRAEGE, "Q1": oesterreich})

    gespeichert = wikidata.ergaenze(
        conn,
        Adapter({"wikidata": {"qid": "Q1"}}),
        company_id=company_id,
        firma_name="Beispiel GmbH",
        run_id=run_id,
        client=client,
        config_dir=config_dir,
    )

    assert gespeichert == {}
    assert conn.execute("SELECT wikidata_id FROM companies").fetchone()[0] is None
    assert conn.execute("SELECT COUNT(*) FROM company_facts").fetchone()[0] == 0
