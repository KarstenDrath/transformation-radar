from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from scanner import sicherung


def _config(tmp_path: Path, ordner: Path | str, anzahl: int = 2) -> Path:
    config = tmp_path / "config"
    config.mkdir()
    (config / "lauf.yaml").write_text(
        f"sicherung_ordner: '{ordner}'\nsicherung_anzahl: {anzahl}\n", encoding="utf-8"
    )
    return config


def _datenbank(tmp_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(tmp_path / "quelle.db")
    conn.execute("CREATE TABLE t (wert TEXT)")
    conn.execute("INSERT INTO t VALUES ('Entscheidung')")
    conn.commit()
    return conn


def test_kopie_ist_lesbar_und_enthaelt_die_liste(tmp_path: Path) -> None:
    ziel = tmp_path / "geteilt" / "Backup"
    ziel.parent.mkdir()
    config = _config(tmp_path, ziel)
    (config / "beziehungen.yaml").write_text("beziehungen: []\n", encoding="utf-8")

    ergebnis = sicherung.sichern(
        _datenbank(tmp_path), 7, config_dir=config, heute=date(2026, 12, 12)
    )

    assert ergebnis is not None
    namen = sorted(p.name for p in ziel.iterdir())
    assert namen == ["beziehungen-2026-12-12-lauf7.yaml", "scanner-2026-12-12-lauf7.db"]
    kopie = sqlite3.connect(ziel / "scanner-2026-12-12-lauf7.db")
    assert kopie.execute("SELECT wert FROM t").fetchone()[0] == "Entscheidung"
    kopie.close()


def test_nur_die_neuesten_kopien_bleiben(tmp_path: Path) -> None:
    ziel = tmp_path / "Backup"
    config = _config(tmp_path, ziel, anzahl=2)
    conn = _datenbank(tmp_path)
    for nummer, tag in ((9, 5), (10, 12), (11, 19)):
        sicherung.sichern(conn, nummer, config_dir=config, heute=date(2026, 12, tag))

    # Ohne Kundenliste im config-Ordner entsteht nur die Datenbankkopie.
    assert sorted(p.name for p in ziel.iterdir()) == [
        "scanner-2026-12-12-lauf10.db",
        "scanner-2026-12-19-lauf11.db",
    ]


def test_leerer_ordner_heisst_keine_sicherung(tmp_path: Path) -> None:
    config = _config(tmp_path, "")
    assert sicherung.sichern(_datenbank(tmp_path), 1, config_dir=config) is None


def test_fehlender_uebergeordneter_ordner_ist_ein_fehler(tmp_path: Path) -> None:
    config = _config(tmp_path, tmp_path / "nicht-synchronisiert" / "Backup")
    with pytest.raises(sicherung.SicherungsordnerFehlt):
        sicherung.sichern(_datenbank(tmp_path), 1, config_dir=config)
