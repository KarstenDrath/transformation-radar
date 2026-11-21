from __future__ import annotations

from collections import Counter
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from scanner.claude import ClaudeAdapter, ClaudeAufrufFehler, lade_yaml
from scanner.collect import (
    RohFund,
    _beitraege_zu_funden,
    _extrahiere_websuche_funde,
    _fund_einfuegen,
    _quarantaene_aktiv,
    _sammle_wp,
    _zu_alt,
    entscheide_kandidat,
    erkenne_firmenname,
    sammle_direktabruf,
    sammle_websuche,
)
from scanner.db import connect, init_schema
from scanner.rules import _alter_in_tagen

# Gestern, nicht ein festes Datum: Die Sammelstufe verwirft Artikel, die älter
# als `max_alter_tage` aus config/lauf.yaml sind. Mit einem festen Datum
# kippten diese Tests vierzehn Tage nach ihrem Entstehen lautlos ins Rote.
ARTIKELDATUM = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S")
_GESTERN = datetime.now(UTC) - timedelta(days=1)
_MONATE = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
# Dasselbe Datum in der Schreibweise, in der die Websuche `page_age` liefert.
ARTIKELDATUM_SUCHE = f"{_MONATE[_GESTERN.month - 1]} {_GESTERN.day}, {_GESTERN.year}"


def _beitrag(titel: str, kurztext: str, *, nummer: int) -> dict[str, object]:
    return {
        "title": {"rendered": titel},
        "excerpt": {"rendered": kurztext},
        "content": {"rendered": f"<p>{kurztext} Vollständiger Artikeltext.</p>"},
        "link": f"https://beispiel.test/beitrag-{nummer}",
        "date": ARTIKELDATUM,
    }


def test_direktfilter_liefert_drei_anlaesse_und_verwirft_ratgeber() -> None:
    config = lade_yaml("kandidatenfilter.yaml")
    beitraege = [
        _beitrag(
            "Führungswechsel bei der Beispiel GmbH",
            "Eine neue Geschäftsführerin übernimmt die Leitung.",
            nummer=1,
        ),
        _beitrag(
            "Neuaufstellung der Muster AG",
            "Die Reorganisation betrifft mehrere Geschäftsbereiche.",
            nummer=2,
        ),
        _beitrag(
            "Stellenanzeige: Organisationsentwicklung (m/w/d)",
            "Die Arbeit GmbH sucht Verstärkung.",
            nummer=3,
        ),
        _beitrag(
            "Ratgeber: So gelingt die Reorganisation",
            "Unsere Beratung unterstützt Sie beim Organisationsumbau.",
            nummer=4,
        ),
    ]
    statistik: Counter[str] = Counter()

    funde = _beitraege_zu_funden(beitraege, "beispiel.test", config, statistik)

    # Since ADR-0022 the guide article is kept too -- it is annotated, not
    # rejected. Its Anlassart survives the exclusion indicator on purpose: the
    # triage stage downstream has to see both the event and the advertising
    # phrase to weigh them against each other.
    assert [(fund.anlassart, fund.suchauftrag_id) for fund in funde] == [
        ("fuehrungswechsel", "direkt:fuehrungswechsel"),
        ("reorganisation", "direkt:reorganisation"),
        ("stellenanzeige", "direkt:stellenanzeige"),
        ("reorganisation", "direkt:ohne_anlass"),
    ]
    # The counters keep counting what the old doorman WOULD have done. That is
    # what makes the effect of the switch measurable against the 09.08.2026
    # baseline instead of merely asserted.
    assert statistik["geprueft"] == 4
    assert statistik["verworfen"] == 1
    assert statistik["ausschluss.ratgeber"] == 1
    assert statistik["trotzdem_behalten"] == 1


def test_tuersteher_modus_stellt_das_alte_verhalten_wieder_her() -> None:
    """The rollback path of ADR-0022 works without touching code."""
    config = dict(lade_yaml("kandidatenfilter.yaml"))
    config["modus"] = "tuersteher"
    beitraege = [
        _beitrag("Allgemeine Nachricht", "Ohne Anlassbegriff.", nummer=1),
        _beitrag("Neuaufstellung der Muster AG", "Die Reorganisation läuft.", nummer=2),
    ]
    statistik: Counter[str] = Counter()

    funde = _beitraege_zu_funden(beitraege, "beispiel.test", config, statistik)

    assert [fund.titel for fund in funde] == ["Neuaufstellung der Muster AG"]
    assert statistik["verworfen"] == 1
    assert statistik["trotzdem_behalten"] == 0


def test_unbekannter_modus_wird_gemeldet_statt_geraten() -> None:
    config = dict(lade_yaml("kandidatenfilter.yaml"))
    config["modus"] = "vielleicht"

    with pytest.raises(ValueError, match="modus"):
        _beitraege_zu_funden([_beitrag("Titel", "Text", nummer=1)], "beispiel.test", config)


def test_anbieterindikator_wird_transparent_ausgeschlossen() -> None:
    config = lade_yaml("kandidatenfilter.yaml")

    entscheidung = entscheide_kandidat(
        "Führungskräfteprogramm für den Mittelstand",
        "Unser Coaching bringt Ihre Führung voran – jetzt Erstgespräch buchen.",
        config,
    )

    assert entscheidung.angenommen is False
    assert entscheidung.positive_treffer
    assert any(
        treffer.startswith("ausschluss.anbieter:") for treffer in entscheidung.ausschluss_treffer
    )


def test_mehrere_anlassarten_werden_nicht_geraten() -> None:
    config = lade_yaml("kandidatenfilter.yaml")

    entscheidung = entscheide_kandidat(
        "Nach Fusion beginnt die Neuaufstellung",
        "Der Unternehmenszusammenschluss führt zu einer Reorganisation.",
        config,
    )

    assert entscheidung.angenommen is True
    assert entscheidung.anlassart == "mehrdeutig"
    assert entscheidung.suchauftrag_id == "direkt:mehrdeutig"


def test_unicode_normalisierung_und_wortgrenzen() -> None:
    config = lade_yaml("kandidatenfilter.yaml")

    normaler_treffer = entscheide_kandidat(
        "FÜHRUNGSWECHSEL bei der ÄÖÜ GmbH", "Neue Leitung", config
    )
    teilwort = entscheide_kandidat("Konfusionsforschung", "Neue Studie", config)

    assert normaler_treffer.anlassart == "fuehrungswechsel"
    assert teilwort.angenommen is False


def test_firmenname_enthaelt_keinen_ueberschriftenkontext() -> None:
    assert erkenne_firmenname("Führungswechsel bei der Beispiel GmbH") == "Beispiel GmbH"
    assert erkenne_firmenname("Neuaufstellung der Muster AG") == "Muster AG"
    assert erkenne_firmenname("Bank für Sozialwirtschaft AG baut Führung aus") == (
        "Bank für Sozialwirtschaft AG"
    )


def test_wortliste_sieht_nur_titel_und_kurztext_kostet_aber_keinen_fund_mehr() -> None:
    """The list's blind spot survives; its consequence does not.

    Before ADR-0022 this article was lost, because the word list reads title
    and excerpt only and the event is named in the body. It is now stored with
    `anlassart=None`, which is an honest "the list had no opinion" -- and the
    triage stage, which reads 1500 characters of the body, gets its chance.
    """
    config = lade_yaml("kandidatenfilter.yaml")
    beitrag = _beitrag("Allgemeine Nachricht", "Ohne Anlassbegriff.", nummer=1)
    assert isinstance(beitrag["content"], dict)
    beitrag["content"]["rendered"] = "<p>Im Volltext steht Reorganisation.</p>"

    funde = _beitraege_zu_funden([beitrag], "beispiel.test", config)

    assert len(funde) == 1
    assert funde[0].anlassart is None
    assert funde[0].suchauftrag_id == "direkt:ohne_anlass"
    assert "Reorganisation" in funde[0].roh_text


def test_direktfund_speichert_anlassart_und_suchauftrag(tmp_path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe) VALUES ('2026-08-06T10:00:00+00:00', 'collect')"
    ).lastrowid
    assert run_id is not None
    fund = RohFund(
        titel="Neuaufstellung der Beispiel GmbH",
        quelle_url="https://beispiel.test/neuaufstellung",
        quelle_domain="beispiel.test",
        roh_text="Die Beispiel GmbH beginnt eine Reorganisation.",
        seite_alter="2026-08-05T10:00:00",
        gefunden_am="2026-08-06T10:00:00+00:00",
        suchauftrag_id="direkt:reorganisation",
        anlassart="reorganisation",
    )

    assert _fund_einfuegen(conn, run_id, fund) is True
    zeile = conn.execute(
        "SELECT suchauftrag_id, anlassart FROM findings WHERE quelle_url = ?",
        (fund.quelle_url,),
    ).fetchone()

    assert zeile is not None
    assert dict(zeile) == {
        "suchauftrag_id": "direkt:reorganisation",
        "anlassart": "reorganisation",
    }
    conn.close()


def test_nicht_erreichbare_direktquelle_stoppt_nicht_den_lauf(capsys) -> None:
    class OfflineClient:
        def get(self, *args, **kwargs):
            del args, kwargs
            raise httpx.ConnectError("DNS nicht erreichbar")

    statistik: Counter[str] = Counter()
    funde = _sammle_wp(
        OfflineClient(),
        "nicht-erreichbar.test",
        datetime(2026, 8, 1),
        datetime(2026, 8, 6),
        lade_yaml("kandidatenfilter.yaml"),
        statistik,
    )

    assert funde == []
    assert statistik["abruf_fehler"] == 1
    assert "Domain wird uebersprungen" in capsys.readouterr().out


def test_websuche_uebernimmt_artikelalter_statt_abrufzeit() -> None:
    url = "https://example.com/alter-artikel"
    antwort = SimpleNamespace(
        content=[
            {
                "type": "web_search_tool_result",
                "content": [
                    {
                        "type": "web_search_result",
                        "url": url,
                        "page_age": "April 30, 2025",
                    }
                ],
            },
            {
                "type": "web_fetch_tool_result",
                "content": {
                    "url": url,
                    "retrieved_at": "2026-08-06T12:00:00Z",
                    "content": {
                        "title": "Alter Artikel der Beispiel GmbH",
                        "source": {"data": "Volltext des alten Artikels."},
                    },
                },
            },
        ]
    )

    funde = _extrahiere_websuche_funde(antwort, "test-auftrag")

    assert len(funde) == 1
    assert funde[0].seite_alter == "April 30, 2025"
    assert _zu_alt(funde[0].seite_alter, 60, datetime(2026, 8, 6, tzinfo=UTC)) is True
    assert _alter_in_tagen(funde[0].seite_alter, date(2026, 8, 6)) == 463


def _run_mit_adapter(tmp_path) -> tuple[Any, int, ClaudeAdapter]:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe) VALUES ('2026-08-06T10:00:00+00:00', 'collect')"
    ).lastrowid
    assert run_id is not None
    return conn, int(run_id), ClaudeAdapter(conn, int(run_id))


def _web_domains() -> dict[str, Any]:
    return {
        "version": 2,
        "domains": [
            {
                "id": "manager-magazin",
                "domain": "manager-magazin.de",
                "aktiv": True,
                "modus": "web_search",
            },
            {
                "id": "beispiel",
                "domain": "beispiel.test",
                "aktiv": True,
                "modus": "web_search",
            },
        ],
    }


def _web_antwort(url: str) -> SimpleNamespace:
    return SimpleNamespace(
        content=[
            {
                "type": "web_search_tool_result",
                "content": [
                    {"type": "web_search_result", "url": url, "page_age": ARTIKELDATUM_SUCHE}
                ],
            },
            {
                "type": "web_fetch_tool_result",
                "content": {
                    "url": url,
                    "content": {
                        "title": "Neuaufstellung der Beispiel GmbH",
                        "source": {"data": "Die Beispiel GmbH ordnet ihre Führung neu."},
                    },
                },
            },
        ]
    )


def test_unzugaengliche_domain_wird_einmal_entfernt_und_auftrag_laeuft_weiter(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn, run_id, adapter = _run_mit_adapter(tmp_path)
    calls: list[list[str]] = []

    def fake_call(*args: Any, **kwargs: Any) -> Any:
        del args
        domains = list(kwargs["domains"])
        calls.append(domains)
        if len(calls) == 1:
            raise ClaudeAufrufFehler(
                fehlerklasse="source_domain_inaccessible",
                status_code=400,
                request_id="req-domain",
                retryable=False,
                unzugaengliche_domains=("manager-magazin.de",),
                kurzmeldung="Quelle nicht erreichbar.",
            )
        return _web_antwort("https://beispiel.test/neuaufstellung")

    monkeypatch.setattr(adapter, "call", fake_call)
    result = sammle_websuche(
        conn,
        run_id,
        adapter,
        {"auftraege": [{"id": "wechsel", "aktiv": True, "beschreibung": "x", "max_uses": 1}]},
        _web_domains(),
        60,
    )

    assert calls == [
        ["beispiel.test", "manager-magazin.de"],
        ["beispiel.test"],
    ]
    assert result.neue_funde == 1
    assert result.globaler_fehler is None
    assert conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 1
    attempts = conn.execute("SELECT source_id, status FROM source_attempts ORDER BY id").fetchall()
    assert [tuple(row) for row in attempts] == [
        ("manager-magazin", "quarantined"),
        ("beispiel", "success"),
    ]


def test_aktive_quarantaene_wird_auch_im_aktuellen_lauf_sichtbar(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn, run_id, adapter = _run_mit_adapter(tmp_path)
    conn.execute(
        """INSERT INTO source_attempts
           (run_id, source_id, task_id, connector, versuch, status,
            gestartet_am, beendet_am, fehlerklasse)
           VALUES (?, 'manager-magazin', 'alt', 'web_search', 1, 'quarantined',
                   ?, ?, 'source_domain_inaccessible')""",
        (
            run_id,
            datetime.now(UTC).isoformat(timespec="seconds"),
            datetime.now(UTC).isoformat(timespec="seconds"),
        ),
    )
    conn.commit()
    calls: list[list[str]] = []

    def fake_call(*args: Any, **kwargs: Any) -> Any:
        del args
        calls.append(list(kwargs["domains"]))
        return SimpleNamespace(content=[])

    monkeypatch.setattr(adapter, "call", fake_call)
    result = sammle_websuche(
        conn,
        run_id,
        adapter,
        {"auftraege": [{"id": "wechsel", "aktiv": True, "beschreibung": "x", "max_uses": 1}]},
        _web_domains(),
        60,
    )

    assert calls == [["beispiel.test"]]
    assert result.fehlerhafte_quellen == ("manager-magazin",)
    aktuell = conn.execute(
        """SELECT status, fehlerklasse FROM source_attempts
           WHERE source_id = 'manager-magazin' ORDER BY id DESC LIMIT 1"""
    ).fetchone()
    assert tuple(aktuell) == ("quarantined", "source_quarantine_active")


def test_quarantaene_beobachtung_verlaengert_nicht_die_abkuehlzeit(tmp_path) -> None:
    conn, run_id, _adapter = _run_mit_adapter(tmp_path)
    jetzt = datetime.now(UTC)
    alt = (jetzt - timedelta(hours=169)).isoformat(timespec="seconds")
    conn.execute(
        """INSERT INTO source_attempts
           (run_id, source_id, task_id, connector, versuch, status,
            gestartet_am, beendet_am, fehlerklasse)
           VALUES (?, 'quelle', 'auftrag', 'web_search', 1, 'quarantined',
                   ?, ?, 'source_domain_inaccessible')""",
        (run_id, alt, alt),
    )
    conn.execute(
        """INSERT INTO source_attempts
           (run_id, source_id, task_id, connector, versuch, status,
            gestartet_am, beendet_am, fehlerklasse)
           VALUES (?, 'quelle', 'auftrag', 'web_search', 2, 'quarantined',
                   ?, ?, 'source_quarantine_active')""",
        (
            run_id,
            jetzt.isoformat(timespec="seconds"),
            jetzt.isoformat(timespec="seconds"),
        ),
    )
    conn.commit()

    assert not _quarantaene_aktiv(conn, "quelle", 168, jetzt)


def test_websuche_wiederholt_abgeschlossene_einheiten_beim_resume_nicht(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn, run_id, adapter = _run_mit_adapter(tmp_path)
    calls = 0

    def fake_call(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        del args, kwargs
        calls += 1
        return _web_antwort("https://beispiel.test/neuaufstellung")

    monkeypatch.setattr(adapter, "call", fake_call)
    config = {"auftraege": [{"id": "wechsel", "aktiv": True, "beschreibung": "x", "max_uses": 1}]}
    first = sammle_websuche(conn, run_id, adapter, config, _web_domains(), 60)
    second = sammle_websuche(conn, run_id, adapter, config, _web_domains(), 60)

    assert first.neue_funde == 1
    assert second.neue_funde == 0
    assert calls == 1
    nicht_belegt = conn.execute(
        """SELECT status, fehlerklasse FROM source_attempts
           WHERE source_id = 'manager-magazin' ORDER BY id DESC LIMIT 1"""
    ).fetchone()
    assert tuple(nicht_belegt) == ("skipped", "batch_not_observed")


def test_web_fetch_fehler_ist_retryable_und_wird_beim_resume_neu_versucht(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn, run_id, adapter = _run_mit_adapter(tmp_path)
    calls: list[list[str]] = []

    def fake_call(*args: Any, **kwargs: Any) -> Any:
        del args
        calls.append(list(kwargs["domains"]))
        if len(calls) == 1:
            return SimpleNamespace(
                content=[
                    {
                        "type": "web_search_tool_result",
                        "content": [
                            {
                                "type": "web_search_result",
                                "url": "https://beispiel.test/kaputt",
                                "page_age": ARTIKELDATUM_SUCHE,
                            }
                        ],
                    },
                    {
                        "type": "server_tool_use",
                        "id": "fetch-1",
                        "name": "web_fetch",
                        "input": {"url": "https://beispiel.test/kaputt"},
                    },
                    {
                        "type": "web_fetch_tool_result",
                        "tool_use_id": "fetch-1",
                        "content": {
                            "type": "web_fetch_tool_result_error",
                            "error_code": "url_not_accessible",
                        },
                    },
                ]
            )
        return _web_antwort("https://beispiel.test/neuaufstellung")

    monkeypatch.setattr(adapter, "call", fake_call)
    config = {"auftraege": [{"id": "wechsel", "aktiv": True, "beschreibung": "x", "max_uses": 1}]}
    first = sammle_websuche(conn, run_id, adapter, config, _web_domains(), 60)
    second = sammle_websuche(conn, run_id, adapter, config, _web_domains(), 60)

    assert first.fehlerhafte_quellen == ("beispiel",)
    assert second.neue_funde == 1
    assert calls == [
        ["beispiel.test", "manager-magazin.de"],
        ["beispiel.test"],
    ]
    attempts = conn.execute(
        """SELECT status, fehlerklasse FROM source_attempts
           WHERE source_id = 'beispiel' ORDER BY id"""
    ).fetchall()
    assert [tuple(row) for row in attempts] == [
        ("retryable_error", "web_fetch_failed"),
        ("success", None),
    ]


def test_malformed_wordpress_domain_stoppt_nicht_die_naechste_domain(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn, run_id, _adapter = _run_mit_adapter(tmp_path)

    class FakeResponse:
        status_code = 200

        def __init__(self, domain: str) -> None:
            self.domain = domain
            self.headers = {"x-wp-totalpages": "unknown" if domain == "bad-header.test" else "1"}

        def json(self) -> list[dict[str, object]]:
            if self.domain == "bad-post.test":
                return [{"title": None, "content": None}]
            return [
                _beitrag(
                    "Führungswechsel bei der Beispiel GmbH",
                    "Eine neue Geschäftsführerin übernimmt die Leitung.",
                    nummer=42,
                )
            ]

    class FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            del args, kwargs

        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *args: Any) -> None:
            del args

        def get(self, url: str, **kwargs: Any) -> FakeResponse:
            del kwargs
            domain = next(
                name for name in ("bad-header.test", "bad-post.test", "good.test") if name in url
            )
            return FakeResponse(domain)

    monkeypatch.setattr("scanner.collect.httpx.Client", FakeClient)
    domains = {
        "version": 2,
        "domains": [
            {"id": name, "domain": name, "aktiv": True, "modus": "wordpress"}
            for name in ("bad-header.test", "bad-post.test", "good.test")
        ],
    }

    result = sammle_direktabruf(conn, run_id, domains, 60)

    assert result.neue_funde == 1
    assert result.erfolgreiche_quellen == ("good.test",)
    assert result.fehlerhafte_quellen == ("bad-header.test", "bad-post.test")


def test_direktquellen_sind_isoliert_und_schreiben_je_einen_versuch(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn, run_id, _adapter = _run_mit_adapter(tmp_path)

    class FakeResponse:
        status_code = 200
        headers = {"x-wp-totalpages": "1"}

        def json(self) -> list[dict[str, object]]:
            return [
                _beitrag(
                    "Führungswechsel bei der Beispiel GmbH",
                    "Eine neue Geschäftsführerin übernimmt die Leitung.",
                    nummer=41,
                )
            ]

    class FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            del args, kwargs

        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *args: Any) -> None:
            del args

        def get(self, url: str, **kwargs: Any) -> FakeResponse:
            del kwargs
            if "offline.test" in url:
                raise httpx.ConnectError("DNS nicht erreichbar")
            return FakeResponse()

    monkeypatch.setattr("scanner.collect.httpx.Client", FakeClient)
    result = sammle_direktabruf(
        conn,
        run_id,
        {
            "version": 2,
            "domains": [
                {
                    "id": "offline",
                    "domain": "offline.test",
                    "aktiv": True,
                    "modus": "wordpress",
                },
                {
                    "id": "beispiel-wp",
                    "domain": "beispiel.test",
                    "aktiv": True,
                    "modus": "wordpress",
                },
            ],
        },
        60,
    )

    assert result.neue_funde == 1
    assert result.erfolgreiche_quellen == ("beispiel-wp",)
    assert result.fehlerhafte_quellen == ("offline",)
    attempts = conn.execute(
        "SELECT source_id, status, datensaetze FROM source_attempts ORDER BY id"
    ).fetchall()
    assert [tuple(row) for row in attempts] == [
        ("offline", "retryable_error", 0),
        ("beispiel-wp", "success", 1),
    ]


def test_unbekannter_400_stoppt_weitere_webauftraege_aber_behaelt_direktfund(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn, run_id, adapter = _run_mit_adapter(tmp_path)
    direkt = RohFund(
        titel="Direktfund der Beispiel GmbH",
        quelle_url="https://direkt.test/fund",
        quelle_domain="direkt.test",
        roh_text="Die Beispiel GmbH stellt sich neu auf.",
        seite_alter="2026-08-05T10:00:00",
        gefunden_am="2026-08-06T10:00:00+00:00",
        suchauftrag_id="direkt:reorganisation",
        anlassart="reorganisation",
    )
    assert _fund_einfuegen(conn, run_id, direkt)
    calls = 0

    def fake_call(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        del args, kwargs
        calls += 1
        raise ClaudeAufrufFehler(
            fehlerklasse="request_permanent",
            status_code=400,
            request_id="req-unknown",
            retryable=False,
            kurzmeldung="Anthropic-Aufruf fehlgeschlagen: HTTP 400.",
        )

    monkeypatch.setattr(adapter, "call", fake_call)
    result = sammle_websuche(
        conn,
        run_id,
        adapter,
        {
            "auftraege": [
                {"id": "eins", "aktiv": True, "beschreibung": "x", "max_uses": 1},
                {"id": "zwei", "aktiv": True, "beschreibung": "y", "max_uses": 1},
            ]
        },
        _web_domains(),
        60,
    )

    assert calls == 1
    assert result.neue_funde == 0
    assert result.globaler_fehler is not None
    assert result.globaler_fehler.fehlerklasse == "request_permanent"
    assert conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 1
    statuses = [
        row[0] for row in conn.execute("SELECT status FROM source_attempts ORDER BY id").fetchall()
    ]
    assert statuses == ["permanent_error", "permanent_error", "skipped", "skipped"]


def test_abgeschaltete_websuche_ruft_nichts_auf() -> None:
    """The off switch must cost nothing, not merely find nothing.

    The web search is the one stage that charges in full on every start, so
    "off" has to mean no call at all -- an adapter that gets asked and returns
    empty would still bill 3.90 USD per run.
    """

    class NieAufrufen:
        def call(self, *args: Any, **kwargs: Any) -> Any:
            raise AssertionError("Bei abgeschalteter Websuche darf kein Aufruf erfolgen")

    ergebnis = _sammle_websuche_mit_schalter(NieAufrufen())
    assert ergebnis.neue_funde == 0
    assert ergebnis.erfolgreiche_quellen == ()
    assert ergebnis.globaler_fehler is None


def _sammle_websuche_mit_schalter(adapter: Any) -> Any:
    from scanner.collect import sammle_websuche

    return sammle_websuche(
        None,  # type: ignore[arg-type]
        1,
        adapter,
        {"auftraege": [{"id": "a1", "aktiv": True, "signalart": "fusion", "frage": "x"}]},
        {
            "version": 2,
            "domains": [
                {"id": "d1", "domain": "beispiel.test", "modus": "web_search", "aktiv": True}
            ],
        },
        60,
        aktiv=False,
    )


def test_sitemap_index_wird_eine_ebene_tief_verfolgt(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sitemap index is followed into its parts; stale parts are not read."""
    conn, run_id, _adapter = _run_mit_adapter(tmp_path)
    raum = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
    gestern = ARTIKELDATUM[:10]
    index = f"""<?xml version="1.0"?><sitemapindex {raum}>
      <sitemap><loc>https://www.index.test/teil/1</loc><lastmod>{gestern}</lastmod></sitemap>
      <sitemap><loc>https://www.index.test/teil/2</loc><lastmod>2014-01-01</lastmod></sitemap>
    </sitemapindex>"""
    teil = f"""<?xml version="1.0"?><urlset {raum}>
      <url><loc>https://www.index.test/aktuelles/wechsel</loc>
           <lastmod>{ARTIKELDATUM}</lastmod></url>
      <url><loc>https://www.index.test/archiv/alt</loc><lastmod>2014-01-01</lastmod></url>
    </urlset>"""
    artikel = (
        "<html><head><title>Führungswechsel bei der Beispiel GmbH | Magazin</title></head>"
        "<body><p>Eine neue Geschäftsführerin übernimmt die Leitung der Beispiel GmbH. "
        "Sie will die Zusammenarbeit im Unternehmen neu ausrichten und ein begleitendes "
        "Führungsprogramm starten, um die Belegschaft in den Wandel einzubinden und die "
        "Kultur nachhaltig zu stärken.</p></body></html>"
    )
    abgerufen: list[str] = []

    class FakeResponse:
        def __init__(self, text: str, status: int = 200) -> None:
            self.text = text
            self.status_code = status

    class FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            del args, kwargs

        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *args: Any) -> None:
            del args

        def get(self, url: str, **kwargs: Any) -> FakeResponse:
            del kwargs
            abgerufen.append(url)
            if url.endswith("/sitemap.xml"):
                return FakeResponse(index)
            if "/teil/" in url:
                return FakeResponse(teil)
            if url.endswith("/aktuelles/wechsel"):
                return FakeResponse(artikel)
            return FakeResponse("", 404)

    monkeypatch.setattr("scanner.collect.httpx.Client", FakeClient)
    result = sammle_direktabruf(
        conn,
        run_id,
        {
            "version": 2,
            "domains": [
                {"id": "index.test", "domain": "index.test", "aktiv": True, "modus": "sitemap"}
            ],
        },
        14,
    )

    assert result.erfolgreiche_quellen == ("index.test",)
    assert result.neue_funde == 1
    assert "https://www.index.test/teil/2" not in abgerufen
    assert "https://www.index.test/archiv/alt" not in abgerufen
