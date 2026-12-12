"""Copy the database and the relationship list after every run (ADR-0041).

The workbook in the shared folder shows only what is on its sheets. The
decisions with their dates, the reasons, the collected company figures and the
objection block list live in the database alone, and the relationship list is
kept out of Git on purpose. Without a copy elsewhere, a lost machine loses all
of it. The copy goes to a folder the team can reach, so that someone other than
the operator can restore it.

Three properties matter more than convenience:

1. **A consistent snapshot.** The copy is taken with SQLite's backup API, not
   by copying the file: a file copied while a connection holds it can be torn.
2. **No half file in the synced folder.** The copy is written under a
   temporary name and renamed when complete, so the sync client never uploads a
   fragment that looks like a finished backup.
3. **A bounded number of copies.** Every copy holds personal data. Deletion
   periods are enforced in the live database; an old copy would keep what was
   deleted there. Only the newest `sicherung_anzahl` copies are kept, so a
   deleted record survives in a copy for at most that many runs.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from scanner import beziehungen
from scanner.claude import CONFIG_DIR, KonfigurationsFehler, lade_yaml

PROJEKT_DIR = Path(__file__).resolve().parent.parent
DB_PRAEFIX = "scanner-"
BEZIEHUNGEN_PRAEFIX = "beziehungen-"
_STEMPEL_RE = re.compile(r"(\d{4}-\d{2}-\d{2})-lauf(\d+)")


class SicherungsordnerFehlt(RuntimeError):
    """The configured backup location cannot be reached."""


@dataclass(frozen=True)
class Sicherung:
    ordner: Path
    dateien: tuple[Path, ...]
    entfernt: tuple[Path, ...]


def sicherung_ordner(config_dir: Path | None = None) -> Path | None:
    """The configured backup folder, created if only the folder itself is missing.

    Empty `sicherung_ordner` means no backup. A missing parent is an error: it
    means the shared library is not synced on this machine, and a backup
    written to a stray local folder would look done and protect nothing.
    """
    wert = str(lade_yaml("lauf.yaml", config_dir).get("sicherung_ordner") or "").strip()
    if not wert:
        return None
    pfad = Path(wert).expanduser()
    if not pfad.is_absolute():
        pfad = PROJEKT_DIR / pfad
    if not pfad.parent.is_dir():
        raise SicherungsordnerFehlt(
            f"Der Ordner über dem Sicherungsordner fehlt: {pfad.parent}. "
            "Ist der SharePoint-Ordner auf diesem Rechner mit OneDrive synchronisiert?"
        )
    pfad.mkdir(exist_ok=True)
    return pfad


def _anzahl(config_dir: Path | None) -> int:
    wert = lade_yaml("lauf.yaml", config_dir).get("sicherung_anzahl", 4)
    try:
        anzahl = int(wert)
    except (TypeError, ValueError) as fehler:
        raise KonfigurationsFehler(f"sicherung_anzahl ist keine Zahl: {wert!r}") from fehler
    if anzahl < 1:
        raise KonfigurationsFehler("sicherung_anzahl muss mindestens 1 sein.")
    return anzahl


def _sortierschluessel(pfad: Path) -> tuple[str, int]:
    treffer = _STEMPEL_RE.search(pfad.name)
    if not treffer:
        return ("", 0)
    return (treffer.group(1), int(treffer.group(2)))


def _aufraeumen(ordner: Path, praefix: str, behalten: int) -> list[Path]:
    """Delete all but the newest `behalten` copies with this prefix."""
    kopien = sorted(
        (
            p
            for p in ordner.glob(f"{praefix}*")
            if _STEMPEL_RE.search(p.name) and p.is_file() and p.suffix != ".teil"
        ),
        key=_sortierschluessel,
    )
    zu_alt = kopien[:-behalten] if len(kopien) > behalten else []
    for pfad in zu_alt:
        pfad.unlink()
    return zu_alt


def sichern(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    config_dir: Path | None = None,
    heute: date | None = None,
) -> Sicherung | None:
    """Write one copy of the database and of the relationship list.

    Returns None when no backup folder is configured.
    """
    ordner = sicherung_ordner(config_dir)
    if ordner is None:
        return None
    anzahl = _anzahl(config_dir)
    stempel = f"{(heute or date.today()).isoformat()}-lauf{run_id}"

    ziel = ordner / f"{DB_PRAEFIX}{stempel}.db"
    teil = ordner / f"{DB_PRAEFIX}{stempel}.db.teil"
    teil.unlink(missing_ok=True)
    ziel_conn = sqlite3.connect(teil)
    try:
        conn.backup(ziel_conn)
    finally:
        ziel_conn.close()
    teil.replace(ziel)
    dateien = [ziel]

    quelle = (config_dir or CONFIG_DIR) / beziehungen.DATEINAME
    if quelle.exists():
        kopie = ordner / f"{BEZIEHUNGEN_PRAEFIX}{stempel}.yaml"
        shutil.copy2(quelle, kopie)
        dateien.append(kopie)

    entfernt = _aufraeumen(ordner, DB_PRAEFIX, anzahl) + _aufraeumen(
        ordner, BEZIEHUNGEN_PRAEFIX, anzahl
    )
    return Sicherung(ordner=ordner, dateien=tuple(dateien), entfernt=tuple(entfernt))
