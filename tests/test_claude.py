from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from scanner.claude import (
    BudgetUeberschritten,
    ClaudeAdapter,
    ClaudeAufrufFehler,
    KonfigurationsFehler,
    Kosten,
)
from scanner.db import init_schema


def _config_schreiben(config_dir: Path) -> None:
    config_dir.mkdir()
    (config_dir / "modelle.yaml").write_text(
        yaml.safe_dump(
            {
                "websuche_usd_je_suche": 0.01,
                "werkzeuge": {"websuche": "test_search", "abruf": "test_fetch"},
                "rollen": {
                    "classify": {
                        "modell": "test-model",
                        "max_tokens": 777,
                        "preis_eingabe": 3.0,
                        "preis_ausgabe": 15.0,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    (config_dir / "lauf.yaml").write_text(
        yaml.safe_dump(
            {
                "max_kosten_usd": 2.0,
                "max_suchen_je_aufruf": 3,
                "max_abrufe_je_aufruf": 8,
                "max_token_je_seite": 12000,
                "max_pause_turn_fortsetzungen": 2,
                "suchstandort": {
                    "land": "DE",
                    "region": "Hessen",
                    "zeitzone": "Europe/Berlin",
                },
                "keychain": {"account": "test", "service": "test"},
            }
        ),
        encoding="utf-8",
    )


def _lauf(conn: sqlite3.Connection, kosten_usd: float) -> int:
    cursor = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe, kosten_usd) VALUES ('jetzt', 'test', ?)",
        (kosten_usd,),
    )
    conn.commit()
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def test_call_bricht_bei_zu_kleiner_reserve_vor_client_ab(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = tmp_path / "config"
    _config_schreiben(config_dir)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    init_schema(conn)
    run_id = _lauf(conn, 1.99)
    adapter = ClaudeAdapter(conn, run_id, config_dir)

    reserve = Kosten(0.02, 0.0, 0.0, 0.0, 0.0)
    monkeypatch.setattr(adapter, "schaetze_kostenreserve", lambda *args, **kwargs: reserve)
    client_beruehrt = False

    def verbotener_client() -> Any:
        nonlocal client_beruehrt
        client_beruehrt = True
        raise AssertionError("Client darf bei zu kleiner Reserve nicht erzeugt werden")

    monkeypatch.setattr(adapter, "_hole_client", verbotener_client)

    with pytest.raises(BudgetUeberschritten, match="vor Schluesselzugriff"):
        adapter.call("classify", "Ein Test", max_tokens=100)

    assert client_beruehrt is False
    row = conn.execute("SELECT abbruchgrund FROM runs WHERE id = ?", (run_id,)).fetchone()
    assert row is not None
    assert "0.0200 USD" in row[0]


def test_kostenreserve_enthaelt_output_und_werkzeuggrenzen(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    _config_schreiben(config_dir)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    init_schema(conn)
    adapter = ClaudeAdapter(conn, _lauf(conn, 0.0), config_dir)
    rolle = adapter.modelle["rollen"]["classify"]
    anfrage = {"messages": [{"role": "user", "content": "kurz"}]}

    reserve = adapter.schaetze_kostenreserve(
        rolle,
        anfrage,
        mit_websuche=True,
        max_tokens=1000,
    )

    assert reserve.eingabe_usd > (3 + 8) * 12000 / 1_000_000 * 3.0
    assert reserve.ausgabe_usd == pytest.approx(0.015)
    assert reserve.websuche_usd == pytest.approx(0.03)


def test_call_uses_role_output_limit_when_no_override_is_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = tmp_path / "config"
    _config_schreiben(config_dir)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    init_schema(conn)
    adapter = ClaudeAdapter(conn, _lauf(conn, 0.0), config_dir)
    sent: dict[str, Any] = {}

    class FakeMessages:
        def create(self, **kwargs: Any) -> Any:
            sent.update(kwargs)
            return type("Antwort", (), {"usage": None})()

    fake_client = type("Client", (), {"messages": FakeMessages()})()
    monkeypatch.setattr(adapter, "_hole_client", lambda: fake_client)

    adapter.call("classify", "Ein Test")

    assert sent["max_tokens"] == 777


def test_call_rejects_missing_role_output_limit_before_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = tmp_path / "config"
    _config_schreiben(config_dir)
    modelle_path = config_dir / "modelle.yaml"
    modelle = yaml.safe_load(modelle_path.read_text(encoding="utf-8"))
    del modelle["rollen"]["classify"]["max_tokens"]
    modelle_path.write_text(yaml.safe_dump(modelle), encoding="utf-8")
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    init_schema(conn)
    adapter = ClaudeAdapter(conn, _lauf(conn, 0.0), config_dir)
    monkeypatch.setattr(
        adapter,
        "_hole_client",
        lambda: (_ for _ in ()).throw(AssertionError("Client darf nicht berührt werden")),
    )

    with pytest.raises(KonfigurationsFehler, match="max_tokens"):
        adapter.call("classify", "Ein Test")


def test_pause_turn_is_cost_guarded_continued_and_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = tmp_path / "config"
    _config_schreiben(config_dir)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    init_schema(conn)
    adapter = ClaudeAdapter(conn, _lauf(conn, 0.0), config_dir)
    calls: list[dict[str, Any]] = []
    tool_block = SimpleNamespace(type="web_search_tool_result", content=[])
    responses = iter(
        [
            SimpleNamespace(content=[tool_block], usage=None, stop_reason="pause_turn"),
            SimpleNamespace(
                content=[SimpleNamespace(type="text", text="fertig")],
                usage=None,
                stop_reason="end_turn",
            ),
        ]
    )

    class FakeMessages:
        def create(self, **kwargs: Any) -> Any:
            calls.append(kwargs)
            return next(responses)

    monkeypatch.setattr(adapter, "_hole_client", lambda: SimpleNamespace(messages=FakeMessages()))

    antwort = adapter.call("classify", "Ein Test", mit_websuche=True, max_suchen=2, max_abrufe=1)

    assert len(calls) == 2
    assert calls[0]["tools"][0]["max_uses"] == 2
    assert calls[1]["messages"][1] == {"role": "assistant", "content": [tool_block]}
    assert [block.type for block in antwort.content] == ["web_search_tool_result", "text"]


def _api_status_error(status: int, message: str, error_type: str = "invalid_request_error"):
    import anthropic
    import httpx

    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(
        status,
        request=request,
        headers={"request-id": "req_safe_test"},
    )
    return anthropic.APIStatusError(
        message,
        response=response,
        body={"error": {"type": error_type, "message": message}},
    )


def test_domainfehler_uebernimmt_nur_domain_aus_request_allowlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = tmp_path / "config"
    _config_schreiben(config_dir)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    init_schema(conn)
    adapter = ClaudeAdapter(conn, _lauf(conn, 0.0), config_dir)
    fake_key = "sk-ant-api03-NICHT-AUSGEBEN"
    fake_prompt = "PROMPT-DARF-NICHT-AUSGEGEBEN-WERDEN"
    fehler = _api_status_error(
        400,
        "The following domains are not accessible to our user agent: "
        "['manager-magazin.de', 'nicht-im-request.test']. "
        f"{fake_key} {fake_prompt}",
    )

    class FakeMessages:
        def create(self, **kwargs: Any) -> Any:
            del kwargs
            raise fehler

    monkeypatch.setattr(adapter, "_hole_client", lambda: SimpleNamespace(messages=FakeMessages()))

    with pytest.raises(ClaudeAufrufFehler) as exc_info:
        adapter.call(
            "classify",
            fake_prompt,
            mit_websuche=True,
            domains=["manager-magazin.de", "example.com"],
        )

    result = exc_info.value
    assert result.fehlerklasse == "source_domain_inaccessible"
    assert result.unzugaengliche_domains == ("manager-magazin.de",)
    assert result.status_code == 400
    assert result.request_id == "req_safe_test"
    assert fake_key not in str(result)
    assert fake_prompt not in str(result)


@pytest.mark.parametrize(
    ("status", "expected_class", "retryable"),
    [
        (400, "request_permanent", False),
        (401, "auth_fatal", False),
        (402, "billing_fatal", False),
        (429, "provider_transient_exhausted", True),
        (500, "provider_transient_exhausted", True),
        (529, "provider_transient_exhausted", True),
    ],
)
def test_api_status_wird_stabil_und_sicher_typisiert(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    expected_class: str,
    retryable: bool,
) -> None:
    config_dir = tmp_path / "config"
    _config_schreiben(config_dir)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    init_schema(conn)
    adapter = ClaudeAdapter(conn, _lauf(conn, 0.0), config_dir)
    secret = "sk-secret-in-provider-message"
    fehler = _api_status_error(status, secret)

    class FakeMessages:
        def create(self, **kwargs: Any) -> Any:
            del kwargs
            raise fehler

    monkeypatch.setattr(adapter, "_hole_client", lambda: SimpleNamespace(messages=FakeMessages()))

    with pytest.raises(ClaudeAufrufFehler) as exc_info:
        adapter.call("classify", "prompt-secret")

    result = exc_info.value
    assert result.fehlerklasse == expected_class
    assert result.retryable is retryable
    assert secret not in str(result)
    assert "prompt-secret" not in str(result)


def test_verbindungsfehler_nach_sdk_retries_wird_typisiert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import anthropic
    import httpx

    config_dir = tmp_path / "config"
    _config_schreiben(config_dir)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    init_schema(conn)
    adapter = ClaudeAdapter(conn, _lauf(conn, 0.0), config_dir)
    fehler = anthropic.APIConnectionError(
        message="geheim",
        request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"),
    )

    class FakeMessages:
        def create(self, **kwargs: Any) -> Any:
            del kwargs
            raise fehler

    monkeypatch.setattr(adapter, "_hole_client", lambda: SimpleNamespace(messages=FakeMessages()))

    with pytest.raises(ClaudeAufrufFehler) as exc_info:
        adapter.call("classify", "prompt-secret")

    assert exc_info.value.fehlerklasse == "provider_transient_exhausted"
    assert exc_info.value.status_code is None
    assert exc_info.value.retryable is True
    assert "geheim" not in str(exc_info.value)


def test_client_verwendet_konfigurierte_sdk_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import anthropic

    config_dir = tmp_path / "config"
    _config_schreiben(config_dir)
    lauf_path = config_dir / "lauf.yaml"
    lauf = yaml.safe_load(lauf_path.read_text(encoding="utf-8"))
    lauf["anbieter_max_retries"] = 4
    lauf["anbieter_timeout_sekunden"] = 120
    lauf_path.write_text(yaml.safe_dump(lauf), encoding="utf-8")
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    init_schema(conn)
    adapter = ClaudeAdapter(conn, _lauf(conn, 0.0), config_dir)
    erhalten: dict[str, Any] = {}
    fake_client = SimpleNamespace()

    def fake_anthropic(**kwargs: Any) -> Any:
        erhalten.update(kwargs)
        return fake_client

    monkeypatch.setattr("scanner.claude.api_schluessel", lambda cfg: "test-key")
    monkeypatch.setattr(anthropic, "Anthropic", fake_anthropic)

    assert adapter._hole_client() is fake_client  # noqa: SLF001
    assert erhalten == {"api_key": "test-key", "max_retries": 4, "timeout": 120.0}


def test_system_prompt_is_sent_as_a_cacheable_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The unchanging system prompt must be marked for caching, not re-sent raw.

    Measured on run 90 (14.08.2026): the classify system prompt is 5.308 tokens
    and was re-sent in full on each of 299 calls -- 1,59 million tokens and
    4,76 USD for text that never changed. A cache read costs ~0,1x the input
    price, so the same run costs roughly a tenth of that.

    Anthropic renders `system` before `messages`, so the stable prompt is
    exactly the prefix an entry covers and the per-call article text cannot
    invalidate it.
    """
    config_dir = tmp_path / "config"
    _config_schreiben(config_dir)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    init_schema(conn)
    adapter = ClaudeAdapter(conn, _lauf(conn, 0.0), config_dir)
    sent: dict[str, Any] = {}

    class FakeMessages:
        def create(self, **kwargs: Any) -> Any:
            sent.update(kwargs)
            return type("Antwort", (), {"usage": None})()

    fake_client = type("Client", (), {"messages": FakeMessages()})()
    monkeypatch.setattr(adapter, "_hole_client", lambda: fake_client)

    adapter.call("classify", "Der wechselnde Artikeltext", system="Der feste Auftragstext")

    assert sent["system"] == [
        {
            "type": "text",
            "text": "Der feste Auftragstext",
            "cache_control": {"type": "ephemeral"},
        }
    ]
    # The volatile part stays in messages, after the cached prefix -- otherwise
    # every call would write a new entry instead of reading the old one.
    assert sent["messages"] == [{"role": "user", "content": "Der wechselnde Artikeltext"}]


def test_a_call_without_a_system_prompt_sends_no_system_field(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not every stage has a system prompt; an empty one must not become a block."""
    config_dir = tmp_path / "config"
    _config_schreiben(config_dir)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    init_schema(conn)
    adapter = ClaudeAdapter(conn, _lauf(conn, 0.0), config_dir)
    sent: dict[str, Any] = {}

    class FakeMessages:
        def create(self, **kwargs: Any) -> Any:
            sent.update(kwargs)
            return type("Antwort", (), {"usage": None})()

    fake_client = type("Client", (), {"messages": FakeMessages()})()
    monkeypatch.setattr(adapter, "_hole_client", lambda: fake_client)

    adapter.call("classify", "Nur ein Nutzer-Prompt")

    assert "system" not in sent
