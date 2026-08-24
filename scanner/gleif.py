"""GLEIF Golden Copy connector for collect.py's `gleif` mode (config/domains.yaml).

GLEIF (Global Legal Entity Identifier Foundation) runs the worldwide LEI
(Legal Entity Identifier) register. Its Golden Copy data is CC0-licensed --
"The data available through the Access Service are provided under the CC0
licence" and "The Access Service ... is provided for free"
(https://www.gleif.org/en/meta/lei-data-terms-of-use, checked 23.08.2026).
Machine and commercial use need no permission, unlike the press sources in
config/domains.yaml.

This is a register, not an article archive: it only ever yields an OCCASION
(Anlass), never a culture claim (Kulturbeleg). It feeds the trigger detection
and the accumulation mechanism (ADR-0026), it does not replace a media
source -- see CLAUDE.md's core criterion.

The CSV format is used, not JSON: same content, roughly 40 percent smaller
download, and readable row by row with the standard library instead of
holding a ~500 MB tree of nested dicts in memory for a ~30 MB weekly file.

Field reference, verified against the real LastWeek delta on 23.08.2026
(140942 records total, 3931 with a German LegalAddress):

  Country filter (task requirement: LegalAddress OR HeadquartersAddress)
    Entity.LegalAddress.Country
    Entity.HeadquartersAddress.Country

  Umfirmierung (rename)
    Entity.OtherEntityNames.OtherEntityName.<n>.type == "PREVIOUS_LEGAL_NAME"
    Entity.OtherEntityNames.OtherEntityName.<n>        -- the previous name
    Entity.LegalName                                    -- the current name
    Example observed: LEI 21380088APJ5U1EKYH38, "Panasonic Automotive Systems
    Europe GmbH" -> "Panasonic Industry Europe GmbH", no LegalEntityEvents at
    all (an older record) -- the date falls back to Registration.LastUpdateDate.

  Fusion/Uebernahme (merger or acquisition)
    Entity.EntityStatus == "INACTIVE"
    Entity.SuccessorEntity.1.SuccessorLEI or .SuccessorEntityName populated
    (observed both shapes separately: LEI 391200CXY8LQ8ZBWCO98 carries only
    a SuccessorLEI, LEI 391200CZDKFR55FU1Z02 only a SuccessorEntityName)

  Aufloesung/Liquidation (dissolution, no successor)
    Entity.EntityStatus == "INACTIVE", no SuccessorEntity fields populated.
    The task's assumed field, Entity.EntityExpirationReason, exists in the
    schema but was EMPTY on all 5118 INACTIVE rows in the entire delta on
    23.08.2026 -- GLEIF is not currently populating it. It is still checked
    as a fallback (DISSOLVED/LIQUIDATED) in case that changes. The signal
    that IS populated is one of the entity's LegalEntityEvents carrying
    LegalEntityEventType DISSOLUTION, LIQUIDATION, BANKRUPTCY or INSOLVENCY
    (observed: LEI 3912001O6ZVZRC4UVJ93, DISSOLUTION, effective 2026-07-27).
    Entity.LegalEntityEvents.LegalEntityEvent.<n>.LegalEntityEventType
    Entity.LegalEntityEvents.LegalEntityEvent.<n>.LegalEntityEventEffectiveDate

  Rechtsformwechsel (change of legal form)
    Entity.LegalEntityEvents.LegalEntityEvent.<n>.LegalEntityEventType
        == "CHANGE_LEGAL_FORM"
    GLEIF carries no separate "previous legal form" field -- the old form
    lives inside the same OtherEntityName marked PREVIOUS_LEGAL_NAME, because
    a German legal name embeds its Rechtsform as a suffix (observed: LEI
    3912004PTO8K5J4KFH84, "Langhammer Holding UG (haftungsbeschraenkt)" ->
    "Langhammer Beteiligungs GmbH", group_type CHANGE_LEGAL_FORM_AND_NAME).
    Entity.LegalForm.EntityLegalFormCode -- current form, coded (e.g. "2HBR")

Design decisions this file makes on its own, each grounded in what the real
delta actually contains rather than guessed:

  - A row yields AT MOST ONE finding, by priority INACTIVE-with-successor >
    INACTIVE-dissolution > CHANGE_LEGAL_FORM > plain rename. Two findings
    from the same row would share the same quelle_url (the GLEIF record page
    has no per-event anchor) and collide on findings.url_hash -- the second
    would be silently dropped by INSERT OR IGNORE, not stored as a second row.
  - anlassart is mapped onto the project's fixed enum (config/kandidatenfilter.yaml,
    scanner/triage.py and scanner/classify.py ANLASSARTEN) rather than inventing
    a new value: fusion -> "fusion" (exact fit). Umfirmierung and
    Rechtsformwechsel -> "reorganisation" (closest existing bucket -- both are
    structural changes to the legal entity, and "reorganisation" already
    covers Neuaufstellung/Restrukturierung in the wordlist). Aufloesung/
    Liquidation -> "sonstiges": none of the named categories describe the end
    of a legal entity, and "sonstiges" is the project's own documented catch-all
    for a real event of an unlisted kind.
"""

from __future__ import annotations

import csv
import io
import zipfile
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from scanner.collect import RohFund

# Task requirement: never download a delta larger than this, abort instead.
MAX_DOWNLOAD_BYTES = 150 * 1024 * 1024

_AUFLOESUNGSGRUND_TEXT = {
    "DISSOLUTION": "Auflösung",
    "LIQUIDATION": "Liquidation",
    "BANKRUPTCY": "Insolvenz (Konkurs)",
    "INSOLVENCY": "Insolvenz",
}
_EXPIRATION_REASON_TEXT = {
    "DISSOLVED": "Auflösung",
    "LIQUIDATED": "Liquidation",
}
# Real GLEIF rows carry a much larger field-size budget than csv's 128 KiB
# default -- the row itself is wide (five possible LegalEntityEvents, five
# possible OtherEntityNames), not any single field, but this stays a cheap
# guard against a pathological row aborting the whole delta.
_CSV_FELDGROESSE = 10_000_000


@dataclass(frozen=True)
class _Ereignis:
    """One classified GLEIF change event, ready to become a RohFund."""

    art: str
    anlassart: str
    titel: str
    roh_text: str
    datum_iso: str | None


def _ist_deutschland(zeile: dict[str, str]) -> bool:
    """Task filter: German LegalAddress OR HeadquartersAddress."""
    legal = (zeile.get("Entity.LegalAddress.Country") or "").strip().upper()
    hq = (zeile.get("Entity.HeadquartersAddress.Country") or "").strip().upper()
    return legal == "DE" or hq == "DE"


def _legal_entity_events(zeile: dict[str, str]) -> list[tuple[str, str | None]]:
    """Up to five (event_type, effective_date) pairs the CDF 3.1 CSV carries."""
    ereignisse: list[tuple[str, str | None]] = []
    for i in range(1, 6):
        art = zeile.get(f"Entity.LegalEntityEvents.LegalEntityEvent.{i}.LegalEntityEventType")
        if not art:
            continue
        datum = zeile.get(
            f"Entity.LegalEntityEvents.LegalEntityEvent.{i}.LegalEntityEventEffectiveDate"
        )
        ereignisse.append((art.strip(), (datum or "").strip() or None))
    return ereignisse


def _vorheriger_name(zeile: dict[str, str]) -> str | None:
    for i in range(1, 6):
        typ = zeile.get(f"Entity.OtherEntityNames.OtherEntityName.{i}.type")
        if typ and typ.strip().upper() == "PREVIOUS_LEGAL_NAME":
            name = (zeile.get(f"Entity.OtherEntityNames.OtherEntityName.{i}") or "").strip()
            if name:
                return name
    return None


def _datum_menschenlesbar(iso: str | None) -> str:
    if not iso:
        return "unbekanntem Datum"
    try:
        datum = datetime.fromisoformat(iso.rstrip("Z"))
    except ValueError:
        return iso
    return datum.strftime("%d.%m.%Y")


def _klassifiziere_ereignis(zeile: dict[str, str]) -> _Ereignis | None:
    """Turn one CSV row into at most one classified event. See module docstring."""
    legalname = (zeile.get("Entity.LegalName") or "").strip()
    lei = (zeile.get("LEI") or "").strip()
    if not legalname or not lei:
        return None
    ort = (
        zeile.get("Entity.LegalAddress.City") or zeile.get("Entity.HeadquartersAddress.City") or ""
    ).strip()
    rechtsform_code = (zeile.get("Entity.LegalForm.EntityLegalFormCode") or "").strip()
    status = (zeile.get("Entity.EntityStatus") or "").strip().upper()
    registrierungsdatum = (zeile.get("Registration.LastUpdateDate") or "").strip() or None
    events = _legal_entity_events(zeile)
    event_arten = {art for art, _ in events}

    def _datum_fuer(arten: set[str]) -> str | None:
        for art, datum in events:
            if art in arten and datum:
                return datum
        return registrierungsdatum

    kopf = (
        f"Amtlicher Registerdatensatz (GLEIF LEI-Register): {legalname} (LEI {lei}), "
        f"Sitz {ort or 'unbekannt'}, Deutschland, Rechtsform-Code {rechtsform_code or 'unbekannt'}."
    )

    # Priority 1: an inactive entity with a recorded successor is a merger or
    # acquisition, regardless of which specific event type is attached.
    nachfolger_lei = (zeile.get("Entity.SuccessorEntity.1.SuccessorLEI") or "").strip() or None
    nachfolger_name = (
        zeile.get("Entity.SuccessorEntity.1.SuccessorEntityName") or ""
    ).strip() or None
    if status == "INACTIVE" and (nachfolger_lei or nachfolger_name):
        datum = _datum_fuer({"MERGERS_AND_ACQUISITIONS", "ABSORPTION", "DEMERGER", "SPINOFF"})
        nachfolger_bezeichnung = nachfolger_name or f"Rechtsträger LEI {nachfolger_lei}"
        titel = (
            f"{legalname} wurde zum {_datum_menschenlesbar(datum)} mit der "
            f"{nachfolger_bezeichnung} verschmolzen"
        )
        roh_text = (
            f"{kopf} Ereignis: Fusion/Übernahme. Der Rechtsträger ist laut Register erloschen "
            f"(EntityStatus INACTIVE). Nachfolger laut Register: {nachfolger_bezeichnung}"
            + (f" (LEI {nachfolger_lei})" if nachfolger_lei and nachfolger_name else "")
            + f". Datum laut Registereintrag: {_datum_menschenlesbar(datum)}."
        )
        return _Ereignis("fusion", "fusion", titel, roh_text, datum)

    # Priority 2: an inactive entity without a successor but with a
    # dissolution-type event, or (fallback, per the task's assumed field)
    # an explicit DISSOLVED/LIQUIDATED expiration reason.
    if status == "INACTIVE":
        aufloesungs_arten = event_arten & set(_AUFLOESUNGSGRUND_TEXT)
        if aufloesungs_arten:
            art = sorted(aufloesungs_arten)[0]
            grund_text = _AUFLOESUNGSGRUND_TEXT[art]
            datum = _datum_fuer({art})
            titel = f"{legalname} wurde zum {_datum_menschenlesbar(datum)} aufgelöst ({grund_text})"
            roh_text = (
                f"{kopf} Ereignis: {grund_text}. Der Rechtsträger ist laut Register erloschen "
                f"(EntityStatus INACTIVE), kein Nachfolger eingetragen. "
                f"Datum laut Registereintrag: {_datum_menschenlesbar(datum)}."
            )
            return _Ereignis("aufloesung", "sonstiges", titel, roh_text, datum)
        grund_feld = (zeile.get("Entity.EntityExpirationReason") or "").strip().upper()
        if grund_feld in _EXPIRATION_REASON_TEXT:
            grund_text = _EXPIRATION_REASON_TEXT[grund_feld]
            titel = (
                f"{legalname} wurde zum {_datum_menschenlesbar(registrierungsdatum)} "
                f"aufgelöst ({grund_text})"
            )
            roh_text = (
                f"{kopf} Ereignis: {grund_text}. Der Rechtsträger ist laut Register erloschen "
                f"(EntityStatus INACTIVE), kein Nachfolger eingetragen. "
                f"Datum laut Registereintrag: {_datum_menschenlesbar(registrierungsdatum)}."
            )
            return _Ereignis("aufloesung", "sonstiges", titel, roh_text, registrierungsdatum)
        # INACTIVE without a successor and without a recognisable cause: no
        # finding rather than a guess (mirrors ADR-0016's lookup-not-judgement).

    # Priority 3: a legal-form change, using the previous name that carries
    # the old Rechtsform as its suffix -- kept mutually exclusive with the
    # plain rename below so one row never produces two findings.
    vorheriger_name = _vorheriger_name(zeile)
    if "CHANGE_LEGAL_FORM" in event_arten and vorheriger_name:
        datum = _datum_fuer({"CHANGE_LEGAL_FORM"})
        titel = (
            f"{legalname} hat zum {_datum_menschenlesbar(datum)} die Rechtsform gewechselt "
            f"(vorher: {vorheriger_name})"
        )
        roh_text = (
            f"{kopf} Ereignis: Rechtsformwechsel. Bisheriger Name/Rechtsform laut Register: "
            f"{vorheriger_name}. Datum laut Registereintrag: {_datum_menschenlesbar(datum)}."
        )
        return _Ereignis("rechtsformwechsel", "reorganisation", titel, roh_text, datum)

    # Priority 4: plain rename, legal form unchanged.
    if vorheriger_name:
        datum = _datum_fuer({"CHANGE_LEGAL_NAME", "CHANGE_OTHER_NAMES"})
        titel = (
            f"{vorheriger_name} firmiert seit dem {_datum_menschenlesbar(datum)} als {legalname}"
        )
        roh_text = (
            f"{kopf} Ereignis: Umfirmierung. Bisheriger Name laut Register: {vorheriger_name}. "
            f"Datum laut Registereintrag: {_datum_menschenlesbar(datum)}."
        )
        return _Ereignis("umfirmierung", "reorganisation", titel, roh_text, datum)

    return None


def _zeile_zu_fund(
    zeile: dict[str, str], jetzt_iso: str, statistik: Counter[str]
) -> RohFund | None:
    """One CSV row -> at most one RohFund. The seam the tests exercise directly."""
    if not _ist_deutschland(zeile):
        return None
    statistik["de"] += 1
    ereignis = _klassifiziere_ereignis(zeile)
    if ereignis is None:
        statistik["ohne_ereignis"] += 1
        return None
    statistik[f"ereignis:{ereignis.art}"] += 1
    lei = (zeile.get("LEI") or "").strip()
    return RohFund(
        titel=ereignis.titel,
        quelle_url=f"https://search.gleif.org/#/record/{lei}",
        quelle_domain="gleif.org",
        roh_text=ereignis.roh_text,
        seite_alter=ereignis.datum_iso,
        gefunden_am=jetzt_iso,
        suchauftrag_id=f"gleif:{ereignis.art}",
        anlassart=ereignis.anlassart,
    )


def sammle_gleif(
    client: httpx.Client,
    domain: str,
    publish_url: str,
    statistik: Counter[str],
) -> list[RohFund]:
    """Fetch this week's LEI-register delta and turn German events into findings.

    Isolated per source like the other three connectors (ADR-0018): any
    failure here logs, marks the statistic and returns an empty list rather
    than raising past this function.
    """
    if not publish_url:
        statistik["permanent_error"] += 1
        print(
            f"[collect] {domain}: Modus 'gleif' ohne feed_url (Publish-Index-URL) "
            "-- Domain wird uebersprungen."
        )
        return []
    try:
        antwort = client.get(publish_url, timeout=30.0, follow_redirects=True)
    except httpx.HTTPError as fehler:
        statistik["abruf_fehler"] += 1
        statistik["retryable_error"] += 1
        print(
            f"[collect] {domain}: Publish-Index nicht erreichbar "
            f"({fehler.__class__.__name__}) -- Domain wird uebersprungen."
        )
        return []
    if antwort.status_code != 200:
        statistik["http_status"] = int(antwort.status_code)
        if antwort.status_code == 429 or antwort.status_code >= 500:
            statistik["retryable_error"] += 1
        else:
            statistik["permanent_error"] += 1
        print(
            f"[collect] {domain}: Publish-Index antwortet mit {antwort.status_code} statt 200 "
            "-- Domain wird uebersprungen, nicht geraten."
        )
        return []

    try:
        index = antwort.json()
        datei = index["data"][0]["lei2"]["delta_files"]["LastWeek"]["csv"]
        groesse = int(datei["size"])
        download_url = str(datei["url"])
    except (KeyError, IndexError, TypeError, ValueError):
        statistik["permanent_error"] += 1
        print(
            f"[collect] {domain}: Publish-Index hat ein unbekanntes Antwortschema "
            "-- Domain wird uebersprungen, nicht geraten."
        )
        return []

    if groesse > MAX_DOWNLOAD_BYTES:
        statistik["datei_zu_gross"] += 1
        print(
            f"[collect] {domain}: LastWeek-Delta ist {groesse / 1_048_576:.1f} MB, "
            "groesser als der 150-MB-Deckel -- wird nicht geladen."
        )
        return []

    try:
        zip_antwort = client.get(download_url, timeout=120.0, follow_redirects=True)
    except httpx.HTTPError as fehler:
        statistik["abruf_fehler"] += 1
        statistik["retryable_error"] += 1
        print(
            f"[collect] {domain}: LastWeek-Delta nicht erreichbar "
            f"({fehler.__class__.__name__}) -- Domain wird uebersprungen."
        )
        return []
    if zip_antwort.status_code != 200:
        statistik["http_status"] = int(zip_antwort.status_code)
        if zip_antwort.status_code == 429 or zip_antwort.status_code >= 500:
            statistik["retryable_error"] += 1
        else:
            statistik["permanent_error"] += 1
        print(
            f"[collect] {domain}: LastWeek-Delta antwortet mit {zip_antwort.status_code} statt 200 "
            "-- Domain wird uebersprungen, nicht geraten."
        )
        return []

    jetzt_iso = datetime.now(UTC).isoformat(timespec="seconds")
    funde: list[RohFund] = []
    try:
        with zipfile.ZipFile(io.BytesIO(zip_antwort.content)) as archiv:
            namen = archiv.namelist()
            if not namen:
                raise ValueError("ZIP-Archiv der GLEIF-Delta ist leer")
            with archiv.open(namen[0]) as roh_datei:
                text_datei = io.TextIOWrapper(roh_datei, encoding="utf-8", newline="")
                csv.field_size_limit(_CSV_FELDGROESSE)
                for zeile in csv.DictReader(text_datei):
                    statistik["geprueft"] += 1
                    fund = _zeile_zu_fund(zeile, jetzt_iso, statistik)
                    if fund is not None:
                        funde.append(fund)
    except (zipfile.BadZipFile, ValueError, UnicodeDecodeError, csv.Error) as fehler:
        statistik["permanent_error"] += 1
        print(
            f"[collect] {domain}: LastWeek-Delta liess sich nicht lesen "
            f"({fehler.__class__.__name__}) -- Domain wird uebersprungen, nicht geraten."
        )
        return []
    return funde
