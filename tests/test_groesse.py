"""Reading the stored size figures (ADR-0034).

The inputs are real values from `company_facts`, copied as the sources wrote
them. A parser tested only on tidy numbers would pass here and fail in the run.
"""

from __future__ import annotations

import pytest

from scanner import groesse


@pytest.mark.parametrize(
    ("text", "erwartet"),
    [
        ("220", 220),
        ("rund 1.700 Mitarbeitende", 1700),
        ("mehr als 13.000", 13000),
        ("6.400, Stand 2022", 6400),
        ("336.990, Stand 2021", 336990),
        ("rund 413 000", 413000),
        ("~ 240", 240),
        ("über 1.000", 1000),
        ("6820 Vollzeitstellen", 6820),
        ("Im Schnitt 440 Berufsträger (FTE)", 440),
        ("2000 Mitarbeitende", 2000),
        ("rund 100 Enthusiast*innen", 100),
        ("", None),
        ("keine Angabe", None),
        (None, None),
    ],
)
def test_mitarbeitende_aus_text(text: str | None, erwartet: int | None) -> None:
    assert groesse.mitarbeitende_aus_text(text) == erwartet


@pytest.mark.parametrize(
    ("text", "erwartet"),
    [
        ("468 Mio. EUR", 468.0),
        ("816 Mio. € Umsatz im Jahr", 816.0),
        ("knapp 212 Millionen Euro (2025)", 212.0),
        ("994 Mio. Euro, Stand 2022", 994.0),
        ("8,2 Milliarden Euro (2025)", 8200.0),
        ("47,08 Mrd. Euro, Stand 2021", 47080.0),
        ("2,1 Mrd. € Umsatz", 2100.0),
        ("USD 273m in 2025", 273.0),
        ("rund 600 Millionen US-Dollar (ARR)", 600.0),
        ("über 400 Millionen Euro", 400.0),
        ("330000000", 330.0),
        ("330", None),
        ("", None),
    ],
)
def test_umsatz_mio_aus_text(text: str, erwartet: float | None) -> None:
    ergebnis = groesse.umsatz_mio_aus_text(text)
    if erwartet is None:
        assert ergebnis is None
    else:
        assert ergebnis == pytest.approx(erwartet)


GRENZE = {"mitarbeitende": 500, "umsatz_mio_eur": 400}


def test_eine_angabe_unter_der_grenze_genuegt() -> None:
    # 570 Mitarbeitende reichen, 108 Mio. Umsatz nicht -- raus.
    grund = groesse.grund_unter_mindestgroesse(
        {"mitarbeiterzahl": "570", "umsatz": "108 Millionen Euro"}, GRENZE
    )
    assert grund is not None and "Umsatz" in grund


def test_ohne_lesbare_zahl_bleibt_die_firma() -> None:
    assert groesse.grund_unter_mindestgroesse({}, GRENZE) is None
    assert groesse.grund_unter_mindestgroesse({"umsatz": "330"}, GRENZE) is None


def test_genau_auf_der_grenze_bleibt_die_firma() -> None:
    werte = {"mitarbeiterzahl": "500", "umsatz": "über 400 Millionen Euro"}
    assert groesse.grund_unter_mindestgroesse(werte, GRENZE) is None


def test_grenze_null_schaltet_ab() -> None:
    werte = {"mitarbeiterzahl": "29"}
    assert groesse.grund_unter_mindestgroesse(werte, {"mitarbeitende": 0}) is None
