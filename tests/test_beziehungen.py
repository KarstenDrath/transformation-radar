"""Existing relationships appear in the workbook (ADR-0040)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scanner import beziehungen
from scanner.claude import KonfigurationsFehler
from scanner.report import firmenschluessel

FUELL = ["gruppe", "group", "holding"]


def _schluessel(name: str) -> str:
    return firmenschluessel(name, FUELL)


def _liste(tmp_path: Path, text: str) -> tuple[beziehungen.Beziehung, ...]:
    (tmp_path / beziehungen.DATEINAME).write_text(text, encoding="utf-8")
    return beziehungen.lade_beziehungen(tmp_path)


def test_ohne_datei_keine_beziehungen(tmp_path: Path) -> None:
    assert beziehungen.lade_beziehungen(tmp_path) == ()
    assert beziehungen.beziehung_fuer("Nordwerk AG", (), _schluessel) == ""


def test_abgleich_ohne_rechtsform_und_ueber_fuehrende_woerter(tmp_path: Path) -> None:
    liste = _liste(
        tmp_path,
        """beziehungen:
  - name: Nordwerk
    auch: [NW]
    beziehung: Bestandskunde
  - name: Talwerk
""",
    )
    assert beziehungen.beziehung_fuer("Nordwerk AG", liste, _schluessel) == "Bestandskunde"
    assert beziehungen.beziehung_fuer("Nordwerk Anlagenbau", liste, _schluessel) == (
        "Bestandskunde"
    )
    assert beziehungen.beziehung_fuer("NW", liste, _schluessel) == "Bestandskunde"
    assert beziehungen.beziehung_fuer("Talwerk AG", liste, _schluessel) == "bestehende Beziehung"
    # Ein Wortanfang ist kein Wort: „Nord Bank“ ist nicht Nordwerk.
    assert beziehungen.beziehung_fuer("Nord Bank", liste, _schluessel) == ""
    assert beziehungen.beziehung_fuer("Talwerkstatt GmbH", liste, _schluessel) == ""


def test_eintrag_ohne_namen_wird_gemeldet(tmp_path: Path) -> None:
    with pytest.raises(KonfigurationsFehler, match="ohne Namen"):
        _liste(tmp_path, "beziehungen:\n  - beziehung: Bestandskunde\n")


def test_vorlage_ist_gueltig() -> None:
    vorlage = Path(__file__).resolve().parent.parent / "config" / "beziehungen.example.yaml"
    text = vorlage.read_text(encoding="utf-8")
    assert "beziehungen:" in text
