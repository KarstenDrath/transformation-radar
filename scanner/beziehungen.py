"""Existing relationships of the customer with a company (ADR-0040).

A company the customer already works with is not a reason to drop a finding
but the best reason to call: the contact exists. The list of such companies
lives in `config/beziehungen.yaml`, which Git ignores -- a customer list is
customer data and does not belong in the repository. Without the file the
column stays empty and nothing else changes.

Matching is by company key (legal form and filler words removed, see
`report.firmenschluessel`), exact or as a leading word sequence: "Nordwerk"
matches "Nordwerk AG" and "Nordwerk Anlagenbau", but not "Nord Bank".
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

from scanner.claude import CONFIG_DIR, KonfigurationsFehler

DATEINAME = "beziehungen.yaml"


@dataclass(frozen=True)
class Beziehung:
    namen: tuple[str, ...]
    text: str


def lade_beziehungen(config_dir: Path | None = None) -> tuple[Beziehung, ...]:
    """The configured relationships, or none if the file does not exist."""
    pfad = (config_dir or CONFIG_DIR) / DATEINAME
    if not pfad.exists():
        return ()
    daten = yaml.safe_load(pfad.read_text(encoding="utf-8")) or {}
    if not isinstance(daten, dict):
        raise KonfigurationsFehler(f"Konfigurationsdatei ist kein Objekt: {pfad}")
    ergebnis: list[Beziehung] = []
    for eintrag in daten.get("beziehungen") or []:
        if not isinstance(eintrag, dict):
            raise KonfigurationsFehler(f"Eintrag in {pfad} ist kein Objekt: {eintrag!r}")
        name = str(eintrag.get("name") or "").strip()
        if not name:
            raise KonfigurationsFehler(f"Eintrag ohne Namen in {pfad}: {eintrag!r}")
        auch = [str(n).strip() for n in eintrag.get("auch") or [] if str(n).strip()]
        text = str(eintrag.get("beziehung") or "bestehende Beziehung").strip()
        ergebnis.append(Beziehung(namen=(name, *auch), text=text))
    return tuple(ergebnis)


def beziehung_fuer(
    firma: str,
    beziehungen: tuple[Beziehung, ...],
    schluessel: Callable[[str], str],
) -> str:
    """The relationship text for one company name, or "" if none applies."""
    if not firma or not beziehungen:
        return ""
    firmen_woerter = schluessel(firma).split()
    if not firmen_woerter:
        return ""
    for beziehung in beziehungen:
        for name in beziehung.namen:
            woerter = schluessel(name).split()
            if woerter and firmen_woerter[: len(woerter)] == woerter:
                return beziehung.text
    return ""


__all__ = ["Beziehung", "beziehung_fuer", "lade_beziehungen"]
