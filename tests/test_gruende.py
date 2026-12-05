"""The reason list in config/ablehnungsgruende.yaml (ADR-0036)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scanner import gruende
from scanner.claude import KonfigurationsFehler


def _config(tmp_path: Path, inhalt: str) -> Path:
    (tmp_path / gruende.KONFIG_DATEI).write_text(inhalt, encoding="utf-8")
    return tmp_path


def test_ausgelieferte_liste_passt_ins_excel_auswahlmenue() -> None:
    liste = gruende.lade_gruende()
    assert "sonstiges" in {g.schluessel for g in liste}
    assert len(",".join(gruende.auswahl(liste))) <= gruende.MAX_ZEICHEN_AUSWAHL


def test_zu_lange_liste_wird_beim_laden_abgelehnt(tmp_path: Path) -> None:
    eintraege = "".join(f"  - schluessel: g{i}\n    text: {'x' * 40} {i}\n" for i in range(8))
    with pytest.raises(KonfigurationsFehler, match="250"):
        gruende.lade_gruende(_config(tmp_path, f"gruende:\n{eintraege}"))


def test_komma_im_text_wird_abgelehnt(tmp_path: Path) -> None:
    inhalt = "gruende:\n  - schluessel: a\n    text: klein, alt\n"
    with pytest.raises(KonfigurationsFehler, match="Komma"):
        gruende.lade_gruende(_config(tmp_path, inhalt))


def test_doppelter_schluessel_wird_abgelehnt(tmp_path: Path) -> None:
    inhalt = "gruende:\n  - schluessel: a\n    text: eins\n  - schluessel: a\n    text: zwei\n"
    with pytest.raises(KonfigurationsFehler, match="doppelt"):
        gruende.lade_gruende(_config(tmp_path, inhalt))


def test_stillgelegter_grund_fehlt_im_menue_bleibt_aber_lesbar(tmp_path: Path) -> None:
    inhalt = (
        "gruende:\n"
        "  - schluessel: alt\n    text: alter Grund\n    aktiv: false\n"
        "  - schluessel: neu\n    text: neuer Grund\n"
    )
    liste = gruende.lade_gruende(_config(tmp_path, inhalt))
    assert gruende.auswahl(liste) == ["neuer Grund"]
    assert gruende.als_text("alt", liste) == "alter Grund"
    assert gruende.als_schluessel("alter Grund", liste) == "alt"
