"""Ein ersetztes Regelurteil darf keine Entscheidung verwaist zurücklassen."""

from __future__ import annotations

from pathlib import Path

from scanner import rules
from scanner.db import connect, init_schema


def test_liste_der_verweise_deckt_das_schema(tmp_path: Path) -> None:
    """Jede Tabelle mit Fremdschlüssel auf assessments muss beim Ersetzen mitwandern."""
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    tabellen = [z[0] for z in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    verweisend = {
        tabelle
        for tabelle in tabellen
        for fk in conn.execute(f"PRAGMA foreign_key_list({tabelle})")
        if fk[2] == "assessments" and tabelle != "assessments"
    }
    assert verweisend == set(rules._VERWEISE_AUF_URTEILE)  # pyright: ignore[reportPrivateUsage]
