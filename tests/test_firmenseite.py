"""Tests für die Firmenseite als zweite Namensquelle (ADR-0032).

Wie bei `test_enrich.py` sind das keine gewöhnlichen Unit-Tests. Jeder hält eine
Eigenschaft fest, auf der die Rechtsprüfung vom 13.09.2026 aufsetzt: Eine
gesperrte Domain wird nicht gelesen, ein erklärter Nutzungsvorbehalt wird
beachtet, das Impressum wird nie gelesen, und eine Domain wird nur benutzt, wenn
sie nachweislich zu dieser Firma gehört. Fällt einer davon, ist die Stufe nicht
mehr das, was geprüft wurde.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from scanner import firmenseite
from scanner.db import connect, init_schema


def _konfig(tmp_path: Path, *, rechtstext_beachten: bool = True) -> Path:
    """Eine Konfiguration wie die echte, nur klein genug zum Lesen."""
    config_dir = tmp_path / "config"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "personensuche.yaml").write_text(
        "aktiv: true\n"
        "pruefung:\n"
        "  gueltig_tage: 90\n"
        f"  vorbehalt_im_rechtstext_beachten: {'true' if rechtstext_beachten else 'false'}\n"
        "seiten:\n"
        "  pfade:\n"
        "    - /ueber-uns\n"
        "    - /impressum\n"
        "  link_stichworte:\n"
        "    - über uns\n"
        "  max_seiten: 2\n"
        "  max_zeichen: 6000\n"
        "ausgeschlossen:\n"
        "  pfad_teile:\n"
        "    - impressum\n"
        "    - datenschutz\n"
        "  domains:\n"
        "    - linkedin.com\n"
        "    - northdata.de\n",
        encoding="utf-8",
    )
    return config_dir


@pytest.fixture
def conn(tmp_path: Path) -> Any:
    verbindung = connect(tmp_path / "scanner.db")
    init_schema(verbindung)
    return verbindung


def _client(handler: Any) -> httpx.Client:
    """Ein Client, der nicht ins Netz geht, sondern in die Testvorlage."""
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


# --------------------------------------------------------------- robots.txt


def test_a_site_that_forbids_our_fetcher_is_not_read(conn: Any, tmp_path: Path) -> None:
    """`Disallow: /` heisst Nein, und das Nein wird gespeichert.

    Gespeichert wird es, damit die Domain nicht jede Woche erneut gefragt wird,
    ob sie es immer noch so meint.
    """

    def handler(anfrage: httpx.Request) -> httpx.Response:
        if anfrage.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /\n")
        return httpx.Response(404)

    with _client(handler) as client:
        ergebnis = firmenseite.rechtslage_pruefen(
            conn, "beispiel.de", client=client, config_dir=_konfig(tmp_path)
        )

    assert ergebnis.erlaubt is False
    assert "sperrt" in ergebnis.grund
    gespeichert = conn.execute(
        "SELECT lesen_erlaubt, grund FROM firmenseiten_pruefung WHERE domain = 'beispiel.de'"
    ).fetchone()
    assert gespeichert["lesen_erlaubt"] == 0


def test_a_site_that_only_hides_its_cms_is_read(conn: Any, tmp_path: Path) -> None:
    """Sechs von acht geprüften Domains sperren genau solche Pfade.

    Sie als Absage zu lesen, hiesse fast jede Website mit einem üblichen
    Redaktionssystem auszuschliessen — und keine davon verweigert etwas.
    """

    def handler(anfrage: httpx.Request) -> httpx.Response:
        if anfrage.url.path == "/robots.txt":
            return httpx.Response(
                200, text="User-agent: *\nDisallow: /typo3/\nDisallow: /fileadmin/system/\n"
            )
        return httpx.Response(404)

    with _client(handler) as client:
        ergebnis = firmenseite.rechtslage_pruefen(
            conn, "beispiel.de", client=client, config_dir=_konfig(tmp_path)
        )

    assert ergebnis.erlaubt is True


def test_a_reservation_in_robots_txt_stops_the_lookup(conn: Any, tmp_path: Path) -> None:
    """Maschinenlesbar erklärt, also nach § 44b Abs. 3 UrhG wirksam."""

    def handler(anfrage: httpx.Request) -> httpx.Response:
        if anfrage.url.path == "/robots.txt":
            return httpx.Response(
                200,
                text="# Nutzungsvorbehalt nach § 44b UrhG: Text and Data Mining untersagt\n"
                "User-agent: *\nDisallow: /intern/\n",
            )
        return httpx.Response(404)

    with _client(handler) as client:
        ergebnis = firmenseite.rechtslage_pruefen(
            conn, "beispiel.de", client=client, config_dir=_konfig(tmp_path)
        )

    assert ergebnis.erlaubt is False
    assert "44b" in ergebnis.grund
    # Der Wortlaut wird mitgeschrieben: Ein Nein ohne Beleg ist nicht prüfbar.
    assert "44b" in ergebnis.fundstelle


def test_a_reservation_only_in_the_imprint_is_honoured(conn: Any, tmp_path: Path) -> None:
    """Der Grenzfall aus der Prüfung vom 13.09.2026 — eine von acht Firmen.

    Nach OLG Hamburg (5 U 104/24) wahrscheinlich unwirksam, weil nicht
    maschinenlesbar. Wir halten uns trotzdem daran; das ist eine Entscheidung
    des Verantwortlichen und steht als Schalter in der Konfiguration.
    """

    def handler(anfrage: httpx.Request) -> httpx.Response:
        if anfrage.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow:\n")
        if anfrage.url.path == "/impressum":
            return httpx.Response(
                200,
                text="<html><body>Text and data mining: Die Beispiel GmbH behält sich die "
                "Nutzung ihrer Inhalte für kommerzielles Text und Data Mining im Sinne des "
                "§ 44b UrhG vor.</body></html>",
            )
        return httpx.Response(404)

    with _client(handler) as client:
        ergebnis = firmenseite.rechtslage_pruefen(
            conn, "beispiel.de", client=client, config_dir=_konfig(tmp_path)
        )

    assert ergebnis.erlaubt is False
    assert ergebnis.fundstelle_url.endswith("/impressum")


def test_the_switch_can_turn_the_prose_reservation_into_a_non_issue(
    conn: Any, tmp_path: Path
) -> None:
    """Die Gegenprobe zum vorigen Test: Der Schalter wirkt wirklich.

    Ohne diesen Test wäre `vorbehalt_im_rechtstext_beachten` eine Behauptung in
    einer Konfigurationsdatei.
    """

    def handler(anfrage: httpx.Request) -> httpx.Response:
        if anfrage.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow:\n")
        if anfrage.url.path == "/impressum":
            return httpx.Response(200, text="<html>Text und Data Mining untersagt.</html>")
        return httpx.Response(404)

    with _client(handler) as client:
        ergebnis = firmenseite.rechtslage_pruefen(
            conn,
            "beispiel.de",
            client=client,
            config_dir=_konfig(tmp_path, rechtstext_beachten=False),
        )

    assert ergebnis.erlaubt is True


def test_the_stored_check_is_reused_instead_of_asking_again(conn: Any, tmp_path: Path) -> None:
    """Dieselbe Domain wird nicht jede Woche erneut abgefragt."""
    aufrufe: list[str] = []

    def handler(anfrage: httpx.Request) -> httpx.Response:
        aufrufe.append(anfrage.url.path)
        if anfrage.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow:\n")
        return httpx.Response(404)

    config_dir = _konfig(tmp_path)
    with _client(handler) as client:
        firmenseite.rechtslage_pruefen(conn, "beispiel.de", client=client, config_dir=config_dir)
        anzahl_nach_erster = len(aufrufe)
        firmenseite.rechtslage_pruefen(conn, "beispiel.de", client=client, config_dir=config_dir)

    assert len(aufrufe) == anzahl_nach_erster


# ------------------------------------------------------------------- Seiten


def test_the_imprint_is_never_read(tmp_path: Path) -> None:
    """Die Datenschutzkonferenz wertet Impressumsdaten als unter gesetzlicher
    Pflicht veröffentlicht, nicht als freiwillig bereitgestellt
    (Orientierungshilfe Direktwerbung, Abschnitt 4.2).

    Der Pfad steht in der Testkonfiguration ausdrücklich in der Liste der zu
    holenden Seiten — und wird trotzdem nicht geholt. Genau das ist der Punkt:
    Die Sperre liegt im Code, nicht in der Sorgfalt dessen, der die Liste pflegt.
    """
    geholt: list[str] = []

    def handler(anfrage: httpx.Request) -> httpx.Response:
        geholt.append(anfrage.url.path)
        return httpx.Response(200, text="<html>" + ("Inhalt " * 60) + "</html>")

    with _client(handler) as client:
        seiten = firmenseite.seiten_holen(
            "beispiel.de", client=client, config_dir=_konfig(tmp_path)
        )

    assert "/impressum" not in geholt
    assert all("impressum" not in seite.url for seite in seiten)


def test_a_redirect_into_the_imprint_is_dropped(tmp_path: Path) -> None:
    """Der Pfad kann erlaubt aussehen und trotzdem dort landen."""

    def handler(anfrage: httpx.Request) -> httpx.Response:
        if anfrage.url.path == "/ueber-uns":
            return httpx.Response(302, headers={"Location": "https://beispiel.de/impressum"})
        return httpx.Response(200, text="<html>" + ("Inhalt " * 60) + "</html>")

    with _client(handler) as client:
        seiten = firmenseite.seiten_holen(
            "beispiel.de", client=client, config_dir=_konfig(tmp_path)
        )

    assert all("impressum" not in seite.url for seite in seiten)


def test_no_more_pages_than_configured(tmp_path: Path) -> None:
    """Schützt zwei Seiten: den Server der Firma und die Modellkosten."""

    def handler(anfrage: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>" + ("Inhalt " * 60) + "</html>")

    with _client(handler) as client:
        seiten = firmenseite.seiten_holen(
            "beispiel.de", client=client, config_dir=_konfig(tmp_path)
        )

    assert len(seiten) <= 2


# ------------------------------------------------------------------- Domain


def test_a_domain_is_only_used_when_the_homepage_carries_the_company_name(
    conn: Any, tmp_path: Path
) -> None:
    """Eine Modellantwort ist ein Vorschlag, kein Befund.

    Eine falsche Domain wäre schlimmer als keine: Sie stellte die Belegschaft
    eines fremden Unternehmens neben diesen Firmennamen.
    """
    conn.execute(
        """INSERT INTO companies (id, name, name_normalisiert, erstmals_gesehen)
           VALUES (1, 'Beispielwerk GmbH', 'beispielwerk', '2026-01-01')"""
    )
    conn.commit()

    class Adapter:
        def call(self, rolle: str, prompt: str, **kwargs: Any) -> Any:
            from types import SimpleNamespace

            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text='{"domain": "fremdefirma.de"}')],
                model="test",
            )

    def handler(anfrage: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>Willkommen bei der Andere Werke AG</html>")

    with _client(handler) as client:
        domain = firmenseite.domain_finden(
            conn, 1, "Beispielwerk GmbH", Adapter(), client=client, config_dir=_konfig(tmp_path)
        )

    assert domain == ""
    assert conn.execute("SELECT domain FROM companies WHERE id = 1").fetchone()["domain"] is None


def test_a_blocked_network_is_never_accepted_as_a_company_domain(conn: Any, tmp_path: Path) -> None:
    """Auch wenn das Modell sie vorschlägt: LinkedIn und Auskunfteien nie."""
    conn.execute(
        """INSERT INTO companies (id, name, name_normalisiert, erstmals_gesehen)
           VALUES (1, 'Beispielwerk GmbH', 'beispielwerk', '2026-01-01')"""
    )
    conn.commit()

    class Adapter:
        def call(self, rolle: str, prompt: str, **kwargs: Any) -> Any:
            from types import SimpleNamespace

            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text='{"domain": "linkedin.com"}')],
                model="test",
            )

    domain = firmenseite.domain_finden(
        conn, 1, "Beispielwerk GmbH", Adapter(), config_dir=_konfig(tmp_path)
    )
    assert domain == ""


def test_a_known_domain_costs_no_search(conn: Any, tmp_path: Path) -> None:
    """Einmal je Firma, nicht einmal je Lauf."""
    conn.execute(
        """INSERT INTO companies (id, name, name_normalisiert, domain, erstmals_gesehen)
           VALUES (1, 'Beispielwerk GmbH', 'beispielwerk', 'beispielwerk.de', '2026-01-01')"""
    )
    conn.commit()

    class Adapter:
        def call(self, rolle: str, prompt: str, **kwargs: Any) -> Any:
            raise AssertionError("Für eine bekannte Domain darf nicht gesucht werden.")

    assert (
        firmenseite.domain_finden(
            conn, 1, "Beispielwerk GmbH", Adapter(), config_dir=_konfig(tmp_path)
        )
        == "beispielwerk.de"
    )


# -------------------------------------------------------------------- Auszug


def test_the_excerpt_finds_a_name_in_the_page_footer() -> None:
    """Auf Websites steht die Leitung unten, nicht oben.

    Gemessen am 13.09.2026 an hengst.com: 195.565 Zeichen Text, der Name der
    Leitung bei Zeichen 193.045. Ein Schnitt nach den ersten 6.000 Zeichen — die
    richtige Regel für eine Pressemeldung — hätte dort nie etwas gefunden und
    trotzdem jede Woche einen Modellaufruf gekostet.
    """
    text = ("Produktkatalog " * 4000) + "Jens Röttgering Owner and Chairman of the Board"

    auszug = firmenseite.auszug_mit_funktionen(text, ["chairman", "geschaeftsfuehr"])

    assert "Röttgering" in auszug


def test_a_page_without_any_leadership_word_costs_nothing() -> None:
    """Kein Auszug heisst: kein Modellaufruf.

    Das ist die billigste Ersparnis im ganzen Ablauf — und sie hält die
    Produktseiten draussen, die ein Menüverweis mitbringt.
    """
    assert firmenseite.auszug_mit_funktionen("Nur Produkte und Preise.", ["geschaeftsfuehr"]) == ""


def test_a_short_abbreviation_needs_word_boundaries() -> None:
    """„coo" ist eine Funktion, „Cookie" nicht.

    Beobachtet am 13.09.2026 auf einer Produktseite: Der Hinweis auf Cookies
    liess die Seite als Fundstelle gelten und verdrängte auf einer anderen Seite
    genau den Abschnitt, in dem eine Person genannt wird.
    """
    assert firmenseite.auszug_mit_funktionen("Diese Seite nutzt Cookies.", ["coo"]) == ""
    assert firmenseite.auszug_mit_funktionen("Anna Ruf, COO des Werks.", ["coo"]) != ""


def test_the_excerpt_keeps_the_original_spelling() -> None:
    """Gesucht wird umgeschrieben, zurückgegeben wird das Original.

    Ohne die Positionsabbildung verschiebt jedes „ä" den Ausschnitt um ein
    Zeichen — auf einer deutschen Seite um Dutzende, und der Name landet
    ausserhalb des Fensters.
    """
    text = ("Über Umwege für Käufer und Händler. " * 20) + "Jörg Mükke, Geschäftsführer, leitet."

    auszug = firmenseite.auszug_mit_funktionen(text, ["geschaeftsfuehr"], fenster=60)

    assert "Jörg Mükke" in auszug
    assert "Geschäftsführer" in auszug
