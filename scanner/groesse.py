"""Minimum company size for the work list (ADR-0034).

The key figures in `company_facts` are free text, copied as the source wrote
them: "rund 1.700 Mitarbeitende", "2,1 Mrd. € Umsatz", "6.400, Stand 2022".
This module turns the two figures that carry a size into numbers and decides
whether a company falls below the configured floor.

Read this as a one-way filter. A figure that cannot be read with confidence
yields None, and None never excludes anybody: a company leaves the list only on
evidence, never on a missing or unreadable number. That keeps the error on the
cheap side -- one row too many costs the reader a glance, one row too few
costs a lead nobody sees.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping
from typing import Any

from scanner import kennzahlen

# Year qualifiers are dropped before the first number is read, otherwise
# "(2025) 212 Mio." would read as 2025. Only marked years: a bare four-digit
# number ("2000 Mitarbeitende") is a head count, not a date.
_JAHRESANGABE_RE = re.compile(r"(stand\s+\d{4}|\(\s*\d{4}\s*\)|\bin\s+\d{4}\b)", re.IGNORECASE)
# A German-formatted number: thousands with "." or a space, decimals with ",".
_ZAHL_RE = re.compile(r"\d{1,3}(?:[.\s]\d{3})+(?:,\d+)?|\d+(?:,\d+)?")
_MILLIARDEN_RE = re.compile(r"\b(mrd|milliarde|milliarden|bn|billion)\b|\d\s*b\b", re.IGNORECASE)
_MILLIONEN_RE = re.compile(r"\b(mio|million|millionen)\b|\d\s*m\b", re.IGNORECASE)


def _erste_zahl(text: str) -> float | None:
    ohne_jahr = _JAHRESANGABE_RE.sub(" ", text)
    treffer = _ZAHL_RE.search(ohne_jahr)
    if treffer is None:
        return None
    roh = treffer.group(0)
    ganz, _, nachkomma = roh.partition(",")
    ganz = re.sub(r"[.\s]", "", ganz)
    try:
        return float(f"{ganz}.{nachkomma}" if nachkomma else ganz)
    except ValueError:
        return None


def mitarbeitende_aus_text(text: str | None) -> int | None:
    """Head count from a stored figure, or None if it cannot be read."""
    if not text:
        return None
    zahl = _erste_zahl(text)
    return int(zahl) if zahl is not None else None


def umsatz_mio_aus_text(text: str | None) -> float | None:
    """Revenue in millions from a stored figure, or None if it cannot be read.

    The currency is not converted. The floor is meant as an order of
    magnitude, and a dollar figure near the line is as close to it as the
    exchange rate of any given week would make it.
    """
    if not text:
        return None
    zahl = _erste_zahl(text)
    if zahl is None:
        return None
    if _MILLIARDEN_RE.search(text):
        return zahl * 1000
    if _MILLIONEN_RE.search(text):
        return zahl
    # A bare amount without a unit is read as euros only when it is large
    # enough to be one ("330000000"). "330" alone could be anything.
    if zahl >= 1_000_000:
        return zahl / 1_000_000
    return None


def grund_unter_mindestgroesse(
    werte: Mapping[str, str | None], mindestgroesse: Mapping[str, Any]
) -> str | None:
    """Why a company is below the floor, or None if it is not (or unknown).

    One figure below its threshold is enough: a company with 570 people and
    108 million revenue is outside the target group, even though one of the
    two numbers alone would pass.
    """
    grenze_ma = mindestgroesse.get("mitarbeitende")
    grenze_umsatz = mindestgroesse.get("umsatz_mio_eur")

    if grenze_ma:
        anzahl = mitarbeitende_aus_text(werte.get("mitarbeiterzahl"))
        if anzahl is not None and anzahl < int(grenze_ma):
            return (
                f"Zu klein: Mitarbeitende {werte.get('mitarbeiterzahl')}, "
                f"Untergrenze {int(grenze_ma)}"
            )
    if grenze_umsatz:
        umsatz = umsatz_mio_aus_text(werte.get("umsatz"))
        if umsatz is not None and umsatz < float(grenze_umsatz):
            return (
                f"Zu klein: Umsatz {werte.get('umsatz')}, "
                f"Untergrenze {float(grenze_umsatz):g} Mio. €"
            )
    return None


def unter_mindestgroesse(
    conn: sqlite3.Connection, company_id: int | None, mindestgroesse: dict[str, Any]
) -> str | None:
    """Look the company's figures up and apply the floor. No model call."""
    if company_id is None or not mindestgroesse:
        return None
    return grund_unter_mindestgroesse(kennzahlen.vorhandene_werte(conn, company_id), mindestgroesse)
