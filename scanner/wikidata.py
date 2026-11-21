"""Wikidata as the third source for key figures (ADR-0033). Off by default.

Wikidata publishes its structured data under CC0, and it carries exactly the
figures the article and the website so often lack: employees with a reference
year, revenue with a currency, inception, headquarters, industry.

What this module may fetch is fixed by Wikidata's robots.txt (read 06.10.2026):
`/w/` and `/sparql` are disallowed for every user agent, which closes the search
API and the query service; `/wiki/Special:EntityData/*.` is explicitly allowed.
So the item id is never searched on Wikidata itself. A model with web search
names it -- the same pattern as the domain search in firmenseite.py, and with
the same rule: the answer is not believed but checked. The item must carry the
company's distinctive name words in a label or alias and must name Germany as
its country. Only then is it stored and read.

No model ever produces a value here. Every value is read mechanically from the
item's statements, so the only way a wrong figure reaches the workbook is a
wrong item -- which is what the two checks are for.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from scanner.claude import ClaudeAufrufFehler, json_aus_freitext, lade_yaml

ROLLE = "wikidata"
QUELLE = "wikidata"
ENTITY_URL = "https://www.wikidata.org/wiki/Special:EntityData/{qid}.json"
ITEM_URL = "https://www.wikidata.org/wiki/{qid}"
TIMEOUT_SEKUNDEN = 20.0

DEUTSCHLAND = "Q183"

# Wikidata properties. Fixed by Wikidata, not by us -- they do not change.
P_LAND = "P17"
P_SITZ = "P159"
P_BRANCHE = "P452"
P_GRUENDUNG = "P571"
P_BESCHAEFTIGTE = "P1128"
P_UMSATZ = "P2139"
P_ZEITPUNKT = "P585"

# Currencies we can name. A revenue in any other unit is skipped rather than
# shown with an id nobody can read.
WAEHRUNGEN = {
    "Q4916": "Euro",
    "Q4917": "US-Dollar",
    "Q25344": "Schweizer Franken",
    "Q25224": "Pfund Sterling",
}

_QID_RE = re.compile(r"Q[1-9]\d*")

# Name words that say nothing about which company is meant. Kept short and
# local: the list in firmenseite.py serves a looser check (any word on a whole
# page), this one a stricter one (all words in a label).
_UNSPEZIFISCH = frozenset(
    {
        "gmbh",
        "mbh",
        "kgaa",
        "holding",
        "gruppe",
        "group",
        "deutschland",
        "germany",
        "und",
        "der",
        "die",
        "das",
    }
)


def konfiguration(config_dir: Path | None = None) -> dict[str, Any]:
    return lade_yaml("kennzahlen.yaml", config_dir).get("wikidata") or {}


def aktiv(config_dir: Path | None = None) -> bool:
    return bool(konfiguration(config_dir).get("aktiv", False))


# ------------------------------------------------------------- the item


def _namenswoerter(firmenname: str) -> list[str]:
    return [
        wort
        for wort in re.split(r"[^0-9a-zäöüß]+", firmenname.lower())
        if len(wort) > 2 and wort not in _UNSPEZIFISCH and wort not in {"ag", "kg", "se", "co"}
    ]


def name_passt(eintrag: dict[str, Any], firmenname: str) -> bool:
    """Do ALL distinctive words of the name occur in one label or alias?

    Stricter than the website check on purpose: "Müller" alone would match half
    the German register. The legal form is ignored, because Wikidata labels
    usually leave it off ("Vorwerk", not "Vorwerk SE & Co. KG").
    """
    woerter = _namenswoerter(firmenname)
    if not woerter:
        return False
    namen = [str(v.get("value", "")) for v in (eintrag.get("labels") or {}).values()]
    for liste in (eintrag.get("aliases") or {}).values():
        namen.extend(str(v.get("value", "")) for v in liste)
    return any(all(wort in name.lower() for wort in woerter) for name in namen)


def _aussagen(eintrag: dict[str, Any], eigenschaft: str) -> list[dict[str, Any]]:
    """Statements for one property, best rank first, deprecated ones dropped."""
    alle = [
        a
        for a in (eintrag.get("claims") or {}).get(eigenschaft) or []
        if a.get("rank") != "deprecated" and (a.get("mainsnak") or {}).get("snaktype") == "value"
    ]
    bevorzugt = [a for a in alle if a.get("rank") == "preferred"]
    return bevorzugt or alle


def _wert(aussage: dict[str, Any]) -> Any:
    return ((aussage.get("mainsnak") or {}).get("datavalue") or {}).get("value")


def _jahr(zeitwert: Any) -> int | None:
    if not isinstance(zeitwert, dict):
        return None
    treffer = re.match(r"[+-](\d{1,4})-", str(zeitwert.get("time", "")))
    return int(treffer.group(1)) if treffer else None


def _zeitpunkt(aussage: dict[str, Any]) -> int:
    """Reference year of a statement, 0 when it has none."""
    for qualifier in (aussage.get("qualifiers") or {}).get(P_ZEITPUNKT) or []:
        jahr = _jahr((qualifier.get("datavalue") or {}).get("value"))
        if jahr:
            return jahr
    return 0


def _juengste(eintrag: dict[str, Any], eigenschaft: str) -> dict[str, Any] | None:
    aussagen = _aussagen(eintrag, eigenschaft)
    return max(aussagen, key=_zeitpunkt) if aussagen else None


def _qids(eintrag: dict[str, Any], eigenschaft: str) -> list[str]:
    ergebnis: list[str] = []
    for aussage in _aussagen(eintrag, eigenschaft):
        wert = _wert(aussage)
        if isinstance(wert, dict) and _QID_RE.fullmatch(str(wert.get("id", ""))):
            ergebnis.append(str(wert["id"]))
    return ergebnis


def in_deutschland(eintrag: dict[str, Any]) -> bool:
    return DEUTSCHLAND in _qids(eintrag, P_LAND)


def _deutsche_zahl(zahl: float) -> str:
    return f"{zahl:,.0f}".replace(",", ".")


def _betrag(wert: Any) -> float | None:
    if not isinstance(wert, dict):
        return None
    try:
        return float(str(wert.get("amount", "")))
    except ValueError:
        return None


def _mit_jahr(text: str, aussage: dict[str, Any]) -> str:
    jahr = _zeitpunkt(aussage)
    return f"{text}, Stand {jahr}" if jahr else text


def beschaeftigte(eintrag: dict[str, Any]) -> str:
    aussage = _juengste(eintrag, P_BESCHAEFTIGTE)
    if aussage is None:
        return ""
    betrag = _betrag(_wert(aussage))
    if betrag is None or betrag <= 0:
        return ""
    return _mit_jahr(_deutsche_zahl(betrag), aussage)


def umsatz(eintrag: dict[str, Any]) -> str:
    aussage = _juengste(eintrag, P_UMSATZ)
    if aussage is None:
        return ""
    wert = _wert(aussage)
    betrag = _betrag(wert)
    einheit = str((wert or {}).get("unit", "")).rsplit("/", 1)[-1]
    waehrung = WAEHRUNGEN.get(einheit)
    if betrag is None or betrag <= 0 or waehrung is None:
        return ""
    if betrag >= 1e9:
        text = f"{betrag / 1e9:.2f}".rstrip("0").rstrip(".").replace(".", ",") + " Mrd."
    elif betrag >= 1e6:
        text = f"{betrag / 1e6:.0f} Mio."
    else:
        text = _deutsche_zahl(betrag)
    return _mit_jahr(f"{text} {waehrung}", aussage)


def gruendungsjahr(eintrag: dict[str, Any]) -> str:
    jahre = [_jahr(_wert(a)) for a in _aussagen(eintrag, P_GRUENDUNG)]
    gueltig = [j for j in jahre if j]
    return str(min(gueltig)) if gueltig else ""


def _bezeichnung(eintrag: dict[str, Any]) -> str:
    labels = eintrag.get("labels") or {}
    for sprache in ("de", "en"):
        if sprache in labels:
            return str(labels[sprache].get("value", ""))
    return ""


# ------------------------------------------------------------- fetching


def _client(config_dir: Path | None) -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": str(konfiguration(config_dir).get("user_agent", ""))},
        follow_redirects=True,
        timeout=TIMEOUT_SEKUNDEN,
    )


def eintrag_holen(client: httpx.Client, qid: str) -> dict[str, Any] | None:
    """The item, by the one path robots.txt allows. None on any failure.

    A redirected item (merged into another) comes back under its new id; the
    first entity in the answer is the one asked for either way.
    """
    if not _QID_RE.fullmatch(qid):
        return None
    try:
        antwort = client.get(ENTITY_URL.format(qid=qid))
    except httpx.HTTPError:
        return None
    if antwort.status_code != 200:
        return None
    try:
        entitaeten = antwort.json().get("entities") or {}
    except ValueError:
        return None
    return next(iter(entitaeten.values()), None)


def _bezeichnungen(client: httpx.Client, qids: list[str]) -> list[str]:
    namen: list[str] = []
    for qid in qids:
        eintrag = eintrag_holen(client, qid)
        name = _bezeichnung(eintrag) if eintrag else ""
        if name and name not in namen:
            namen.append(name)
    return namen


def kennung_finden(
    conn: sqlite3.Connection,
    company_id: int,
    firmenname: str,
    adapter: Any,
    client: httpx.Client,
) -> tuple[str, dict[str, Any] | None]:
    """(item id, item) from the database or, once, from a search. ("", None) if none.

    A stored id is fetched again rather than trusted forever: the item may have
    been merged or deleted since.
    """
    zeile = conn.execute("SELECT wikidata_id FROM companies WHERE id = ?", (company_id,)).fetchone()
    if zeile is not None and zeile["wikidata_id"]:
        qid = str(zeile["wikidata_id"])
        return qid, eintrag_holen(client, qid)

    frage = (
        "Wie lautet die Wikidata-Kennung (Q-Nummer) des Unternehmens "
        f"{firmenname} mit Sitz in Deutschland?"
    )
    system = (
        "Du nennst die Wikidata-Kennung eines Unternehmens. Antworte ausschliesslich mit "
        'JSON in der Form {"qid": "Q12345"}. Wenn du den Eintrag nicht sicher bestimmen '
        'kannst oder es keinen gibt, antworte {"qid": ""}. Rate nicht: Ein falscher '
        "Eintrag ist schlimmer als keiner."
    )
    antwort = adapter.call(
        ROLLE, frage, system=system, mit_websuche=True, max_suchen=2, max_abrufe=1
    )
    qid = str(json_aus_freitext(antwort).get("qid") or "").strip().upper()
    if not _QID_RE.fullmatch(qid):
        return "", None
    eintrag = eintrag_holen(client, qid)
    if eintrag is None or not name_passt(eintrag, firmenname) or not in_deutschland(eintrag):
        return "", None
    conn.execute("UPDATE companies SET wikidata_id = ? WHERE id = ?", (qid, company_id))
    conn.commit()
    return qid, eintrag


def angaben(eintrag: dict[str, Any], client: httpx.Client, max_branchen: int) -> dict[str, str]:
    """All values this item yields, keyed by the merkmal names of kennzahlen.py."""
    werte = {
        "mitarbeiterzahl": beschaeftigte(eintrag),
        "umsatz": umsatz(eintrag),
        "gruendungsjahr": gruendungsjahr(eintrag),
    }
    sitz = _bezeichnungen(client, _qids(eintrag, P_SITZ)[:1])
    werte["sitz_ort"] = sitz[0] if sitz else ""
    branchen = _bezeichnungen(client, _qids(eintrag, P_BRANCHE)[:max_branchen])
    werte["branche_angabe"] = ", ".join(branchen)
    return {k: v for k, v in werte.items() if v}


def ergaenze(
    conn: sqlite3.Connection,
    adapter: Any,
    *,
    company_id: int,
    firma_name: str,
    run_id: int,
    client: httpx.Client | None = None,
    config_dir: Path | None = None,
) -> dict[str, str]:
    """Fill the gaps a company still has from its Wikidata item. Returns what was stored.

    Fatal model failures propagate (the caller stops the run); every other
    failure leaves the row as it is and is not recorded, so a later run may try.
    """
    # Imported here: kennzahlen imports this module at load time.
    from scanner import kennzahlen
    from scanner.anhaeufung import schreibe_merkmal

    cfg = konfiguration(config_dir)
    if not cfg.get("aktiv", False):
        return {}
    vorhanden = kennzahlen.vorhandene_werte(conn, company_id)
    if all(vorhanden.values()):
        return {}
    tage = int(cfg.get("wiederholen_nach_tagen", 180))
    if kennzahlen.kuerzlich_gefragt(conn, company_id, QUELLE, tage):
        return {}

    eigener_client = client is None
    client = client or _client(config_dir)
    try:
        try:
            qid, eintrag = kennung_finden(conn, company_id, firma_name, adapter, client)
        except ClaudeAufrufFehler as fehler:
            if kennzahlen.ist_fatal(fehler):
                raise
            return {}
        except ValueError:
            return {}
        if not qid or eintrag is None:
            kennzahlen.merke_abfrage(
                conn,
                company_id,
                QUELLE,
                gespeichert={},
                grund="kein geprüfter Eintrag",
                run_id=run_id,
            )
            return {}

        werte = angaben(eintrag, client, int(cfg.get("max_branchen", 2)))
    finally:
        if eigener_client:
            client.close()

    jetzt = datetime.now(UTC).isoformat(timespec="seconds")
    quelle_url = ITEM_URL.format(qid=qid)
    gespeichert: dict[str, str] = {}
    for merkmal, wert in werte.items():
        if vorhanden.get(merkmal):
            continue
        schreibe_merkmal(
            conn, company_id, merkmal, wert, quelle_url, "nachschlagewerk", jetzt, run_id
        )
        gespeichert[merkmal] = wert
    kennzahlen.merke_abfrage(
        conn,
        company_id,
        QUELLE,
        gespeichert=gespeichert,
        grund="" if gespeichert else "Eintrag ohne fehlende Angaben",
        run_id=run_id,
    )
    return gespeichert


__all__ = [
    "angaben",
    "beschaeftigte",
    "eintrag_holen",
    "ergaenze",
    "gruendungsjahr",
    "in_deutschland",
    "kennung_finden",
    "name_passt",
    "umsatz",
]
