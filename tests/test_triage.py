"""The admission rule of ADR-0022 — the one place where doubt must admit.

No API call is involved: `durchgelassen()` is pure logic, and it encodes a
deliberate asymmetry — paying for an evaluation that is then discarded costs
fractions of a cent, while dropping a candidate that should have been evaluated
costs a lead nobody ever learns about. A test here is cheap and pins exactly
that rule, which is why it exists despite the project rule that pytest is not
a gate.
"""

from __future__ import annotations

from scanner.triage import ANLASSARTEN, KONFIDENZSTUFEN, ausgabeschema, durchgelassen


def _antwort(relevant: bool, konfidenz: str) -> dict[str, object]:
    return {
        "relevant": relevant,
        "anlassart": "unklar",
        "konfidenz": konfidenz,
        "begruendung": "Testfall.",
    }


def test_relevant_kommt_immer_durch() -> None:
    weiter, grund = durchgelassen(_antwort(True, "niedrig"), None)
    assert weiter is True
    assert "Organisations-Meldung" in grund


def test_sicheres_nein_haelt_auch_gegen_die_stichwortliste() -> None:
    """A confident rejection stands, otherwise the stage would be pointless."""
    weiter, grund = durchgelassen(_antwort(False, "hoch"), "fuehrungswechsel")
    assert weiter is False
    assert "Rauschen" in grund


def test_unsicheres_nein_wird_von_der_stichwortliste_ueberstimmt() -> None:
    """Two weak noes do not add up to a strong one — the core of ADR-0022."""
    weiter, grund = durchgelassen(_antwort(False, "niedrig"), "fusion")
    assert weiter is True
    assert "fusion" in grund
    assert "Im Zweifel durchgelassen" in grund


def test_unsicheres_nein_ohne_stichwort_bleibt_ein_nein() -> None:
    weiter, _ = durchgelassen(_antwort(False, "niedrig"), None)
    assert weiter is False


def test_schema_erzwingt_genau_die_vier_felder() -> None:
    """ADR-0004: the answer format is forced, not hoped for."""
    schema = ausgabeschema()
    assert set(schema["required"]) == {"relevant", "anlassart", "konfidenz", "begruendung"}
    assert schema["additionalProperties"] is False
    assert schema["properties"]["anlassart"]["enum"] == ANLASSARTEN
    assert schema["properties"]["konfidenz"]["enum"] == KONFIDENZSTUFEN
