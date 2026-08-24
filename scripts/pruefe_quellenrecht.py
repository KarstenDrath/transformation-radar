"""Check every domain in config/domains.yaml for TODAY's technical/legal usability.

Why this script exists: the source list goes stale silently (see the file
header of config/domains.yaml). A domain that was clean on the day it was
added can add a Cloudflare block, a robots.txt disallow, or a § 44b UrhG
reservation months later without anyone noticing -- the list would keep
looking fine while the underlying access quietly broke.

This is a read-only, reusable audit tool -- not part of the `collect` stage
(CLAUDE.md rule 2: only `collect` fetches source pages during a real run).
It fetches robots.txt, the homepage, and the one endpoint the domain's
configured `modus` would use (feed / WordPress REST / sitemap), nothing
else. It never reads article bodies and stores no article text.

It makes NO legal judgement. It only reports what it observed, with the
literal robots.txt line as evidence where relevant -- the reader decides
what that means for `config/domains.yaml`.

Usage:  uv run python scripts/pruefe_quellenrecht.py
Costs nothing (no model call), takes several minutes (73 domains, at least
one second of politeness pause between requests to the same domain).
"""

from __future__ import annotations

import argparse
import html
import json
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx

from scanner.ausgabe import erzwinge_utf8_ausgabe
from scanner.claude import lade_yaml
from scanner.collect import _ATOM, _feed_datum

PROJEKT = Path(__file__).resolve().parent.parent
BERICHTE_DIR = PROJEKT / "berichte"

# Eigene Kennung für diese Prüfung -- bewusst nicht dieselbe wie die des
# echten Laufs (transformation-scanner/0.1), damit ein Betreiber beide
# Zugriffe im Log auseinanderhalten kann.
SCANNER_UA = "transformation-scanner-pruefung/1.0 (+HDS)"
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)

TIMEOUT_SEKUNDEN = 20.0
PAUSE_SEKUNDEN = 1.0

# Die drei Abrufer, für die die robots.txt getrennt ausgewertet wird. Der
# dritte Eintrag ist bewusst EIN Bucket für zwei Bot-Namen: Anthropics
# eigene Doku führt Claude-User (interaktive Nutzung) und Claude-SearchBot
# (Suchindex) als das Paar, das der Nutzer selbst auslöst, getrennt vom
# reinen Trainings-Sammler ClaudeBot.
ABRUFER_LABELS: tuple[str, ...] = ("*", "ClaudeBot", "Claude-User/Claude-SearchBot")
_ABRUFER_AGENTEN: dict[str, tuple[str, ...]] = {
    "*": ("*",),
    "ClaudeBot": ("ClaudeBot",),
    "Claude-User/Claude-SearchBot": ("Claude-User", "Claude-SearchBot"),
}

# Mindestens diese Begriffe deuten auf einen Nutzungsvorbehalt nach § 44b
# UrhG hin -- Kleinschreibung, weil der Vergleich case-insensitiv läuft.
# Liste aus dem Auftrag, nicht selbst erweitert: eine zusätzliche Wortliste
# wäre eine inhaltliche Wertung, die diesem Skript nicht zusteht.
VORBEHALT_BEGRIFFE: tuple[str, ...] = (
    "44b",
    "text and data mining",
    "text- und data-mining",
    "data mining",
    "automated means",
    "strictly prohibited",
    "reserves the right",
    "nutzungsvorbehalt",
)

# Erweiterung für Rechtstexte (Impressum, AGB, ...) aus dem Auftrag -- der
# Vorbehalt steht dort oft in ausformulierten Sätzen statt in den knappen
# robots.txt-Begriffen, deshalb ein paar zusätzliche Wendungen.
VORBEHALT_BEGRIFFE_RECHTSTEXTE: tuple[str, ...] = VORBEHALT_BEGRIFFE + (
    "text und data mining",
    "automatisierte auswertung",
    "maschinelle auswertung",
)

# Die üblichen Pfade für Impressum/AGB/Datenschutz -- probiert der Reihe
# nach, bis eine Seite mit Status 200 als HTML antwortet.
RECHTSSEITEN_PFADE: tuple[str, ...] = (
    "/impressum",
    "/rechtliches/impressum",
    "/imprint",
    "/nutzungsbedingungen",
    "/agb",
    "/datenschutz",
    "/terms",
)

# Stichwörter, nach denen Links auf der Startseite zusätzlich durchsucht
# werden -- deckt Domains ab, die keinem der Standardpfade folgen.
RECHTSSEITEN_LINK_STICHWOERTER: tuple[str, ...] = (
    "impressum",
    "imprint",
    "nutzungsbedingung",
    "agb",
    "terms",
)

_ROBOTS_DIREKTIVE_MUSTER = re.compile(
    r"^\s*(user-agent|disallow|allow|sitemap|crawl-delay)\s*:", re.IGNORECASE | re.MULTILINE
)
_TAG_MUSTER = re.compile(r"<[^>]+>")
_SCRIPT_STYLE_MUSTER = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_WHITESPACE_MUSTER = re.compile(r"\s+")
_LINK_MUSTER = re.compile(
    r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL
)
_SATZENDE_MUSTER = re.compile(r"[.!?]\s+")


@dataclass
class RobotsGruppe:
    """One User-agent block of a robots.txt file, in parse order."""

    agents: list[str]
    regeln: list[tuple[str, str, str]]  # (directive, value, raw line)


def _robots_gruppen(text: str) -> list[RobotsGruppe]:
    """Parse robots.txt into user-agent groups (de-facto robots.txt grouping).

    Consecutive `User-agent:` lines belong to one group; a group ends as
    soon as a non-User-agent directive has been seen and a new
    `User-agent:` line follows. This mirrors how real crawlers read the
    file, which matters here: the question is not "does this text contain
    the word ClaudeBot" but "would ClaudeBot actually be blocked".
    """
    gruppen: list[RobotsGruppe] = []
    aktuell: RobotsGruppe | None = None
    for zeile in text.splitlines():
        roh = zeile.strip()
        if not roh or roh.startswith("#") or ":" not in roh:
            continue
        schluessel, _, wert = roh.partition(":")
        schluessel = schluessel.strip().lower()
        wert = wert.strip()
        if schluessel == "user-agent":
            if aktuell is None or aktuell.regeln:
                aktuell = RobotsGruppe(agents=[], regeln=[])
                gruppen.append(aktuell)
            aktuell.agents.append(wert)
        elif schluessel in ("disallow", "allow") and aktuell is not None:
            aktuell.regeln.append((schluessel, wert, roh))
    return gruppen


def _passende_gruppe(gruppen: list[RobotsGruppe], agent: str) -> RobotsGruppe | None:
    """The group a real crawler would honour: an exact name match wins over
    the wildcard group; without a specific entry, `*` applies (standard
    robots.txt fallback semantics)."""
    for gruppe in gruppen:
        if any(a.lower() == agent.lower() for a in gruppe.agents):
            return gruppe
    for gruppe in gruppen:
        if "*" in gruppe.agents:
            return gruppe
    return None


def _wurzel_gesperrt(gruppe: RobotsGruppe | None) -> tuple[bool, str | None]:
    """Whether `Disallow: /` blocks the whole site for this group, with the
    literal matching line as evidence."""
    if gruppe is None:
        return False, None
    for richtung, wert, roh in gruppe.regeln:
        if richtung == "disallow" and wert.rstrip() == "/":
            return True, roh
    return False, None


def _bot_sperren(robots_text: str) -> dict[str, dict[str, Any]]:
    """Root-block status for each of the three tracked crawlers."""
    gruppen = _robots_gruppen(robots_text)
    ergebnis: dict[str, dict[str, Any]] = {}
    for label in ABRUFER_LABELS:
        gesperrt = False
        fundzeilen: list[str] = []
        for agent in _ABRUFER_AGENTEN[label]:
            blockiert, zeile = _wurzel_gesperrt(_passende_gruppe(gruppen, agent))
            if blockiert:
                gesperrt = True
                if zeile and zeile not in fundzeilen:
                    fundzeilen.append(zeile)
        ergebnis[label] = {"gesperrt_fuer_wurzel": gesperrt, "fundzeilen": fundzeilen}
    return ergebnis


def _leere_sperren() -> dict[str, dict[str, Any]]:
    """Same shape as `_bot_sperren`, used when robots.txt itself is unreachable
    -- `None` marks "not checkable", distinct from a verified "not blocked"."""
    return {label: {"gesperrt_fuer_wurzel": None, "fundzeilen": []} for label in ABRUFER_LABELS}


def _vorbehalt_zeilen(robots_text: str) -> list[str]:
    """Every robots.txt line (comments included) mentioning a § 44b UrhG
    reservation term, in original wording -- the literal quote is the
    evidence, a boolean flag alone would not be verifiable by a reader."""
    treffer: list[str] = []
    for zeile in robots_text.splitlines():
        klein = zeile.lower()
        if any(begriff in klein for begriff in VORBEHALT_BEGRIFFE):
            roh = zeile.strip()
            if roh and roh not in treffer:
                treffer.append(roh)
    return treffer


def _robots_txt_plausibel(antwort: httpx.Response) -> tuple[bool, str | None]:
    """Whether a 200 response is plausibly a real robots.txt, not a webpage.

    Observed 23.08.2026 at marktundmittelstand.de: /robots.txt without "www"
    silently serves the normal homepage, which also answers with 200 --
    without this check that HTML would be parsed as robots.txt and a random
    "44b" inside an image filename (...733e44b5fe.webp) would be reported as
    a § 44b reservation. A real robots.txt is plain text with directive
    lines (User-agent/Disallow/...), never a webpage.
    """
    content_type = antwort.headers.get("content-type", "").lower()
    text = antwort.text
    if "text/html" in content_type or text.lstrip()[:100].lower().startswith("<"):
        return False, "keine robots.txt, HTML-Antwort"
    if not _ROBOTS_DIREKTIVE_MUSTER.search(text):
        return False, "keine robots.txt, keine erkennbare Direktive im Inhalt"
    return True, None


def _robots_txt(client: httpx.Client, domain: str) -> dict[str, Any]:
    """Fetch robots.txt, trying host and schema variants until a plausible
    robots.txt answers (see `_robots_txt_plausibel`).

    Tries the domain as configured and, if it does not already start with
    "www.", the "www." variant too -- marktundmittelstand.de only has a
    real robots.txt under "www.", the bare domain serves the homepage
    instead. https before http within each host. The first plausible hit
    wins; the checked address is kept in the result either way.
    """
    hosts = (domain,) if domain.startswith("www.") else (domain, f"www.{domain}")
    versuche: list[dict[str, Any]] = []
    for host in hosts:
        for schema in ("https", "http"):
            url = f"{schema}://{host}/robots.txt"
            try:
                antwort = client.get(url, timeout=TIMEOUT_SEKUNDEN)
            except httpx.HTTPError as fehler:
                versuche.append(
                    {"url": url, "http_status": None, "fehler": fehler.__class__.__name__}
                )
                time.sleep(PAUSE_SEKUNDEN)
                continue
            time.sleep(PAUSE_SEKUNDEN)
            if antwort.status_code != 200:
                versuche.append(
                    {"url": url, "http_status": antwort.status_code, "fehler": "HTTP-Status != 200"}
                )
                continue
            plausibel, grund = _robots_txt_plausibel(antwort)
            versuche.append({"url": url, "http_status": antwort.status_code, "fehler": grund})
            if plausibel:
                return {
                    "gefunden": True,
                    "url": url,
                    "http_status": antwort.status_code,
                    "text": antwort.text,
                    "versuche": versuche,
                }
    letzter = versuche[-1] if versuche else {}
    return {
        "gefunden": False,
        "grund": letzter.get("fehler") or "keine robots.txt erreichbar",
        "url": letzter.get("url"),
        "http_status": letzter.get("http_status"),
        "text": "",
        "versuche": versuche,
    }


def _startseite_status(client: httpx.Client, domain: str) -> dict[str, Any]:
    """HTTP status of the homepage with our own identity and with a normal
    browser identity. A 403 on both is a hint at bot protection (Cloudflare
    & co.), not a proof -- the finding is reported, not interpreted."""
    url = f"https://{domain}/"
    ergebnis: dict[str, Any] = {"url": url}
    try:
        antwort = client.get(url, timeout=TIMEOUT_SEKUNDEN)
        ergebnis["status_scanner"] = antwort.status_code
    except httpx.HTTPError as fehler:
        ergebnis["status_scanner"] = None
        ergebnis["fehler_scanner"] = fehler.__class__.__name__
    time.sleep(PAUSE_SEKUNDEN)
    try:
        antwort = client.get(url, timeout=TIMEOUT_SEKUNDEN, headers={"User-Agent": BROWSER_UA})
        ergebnis["status_browser"] = antwort.status_code
    except httpx.HTTPError as fehler:
        ergebnis["status_browser"] = None
        ergebnis["fehler_browser"] = fehler.__class__.__name__
    time.sleep(PAUSE_SEKUNDEN)
    ergebnis["botschutz_vermutet"] = (
        ergebnis.get("status_scanner") == 403 and ergebnis.get("status_browser") == 403
    )
    return ergebnis


def _sitemap_url_aus_robots(robots_text: str) -> str | None:
    for zeile in robots_text.splitlines():
        roh = zeile.strip()
        if roh.lower().startswith("sitemap:"):
            return roh.split(":", 1)[1].strip()
    return None


def _pruefe_feed(client: httpx.Client, eintrag: dict[str, Any]) -> dict[str, Any]:
    feed_url = eintrag.get("feed_url")
    if not feed_url:
        return {"abrufbar": False, "hinweis": "Kein feed_url im Eintrag hinterlegt."}
    try:
        antwort = client.get(feed_url, timeout=TIMEOUT_SEKUNDEN)
    except httpx.HTTPError as fehler:
        return {"abrufbar": False, "http_status": None, "fehler": fehler.__class__.__name__}
    finally:
        time.sleep(PAUSE_SEKUNDEN)
    if antwort.status_code != 200:
        return {"abrufbar": False, "http_status": antwort.status_code}
    try:
        wurzel = ET.fromstring(antwort.text)
    except ET.ParseError:
        return {"abrufbar": True, "http_status": 200, "fehler": "kein gueltiges XML"}
    eintraege = wurzel.findall(".//item") or wurzel.findall(f".//{_ATOM}entry")
    daten: list[datetime] = []
    for element in eintraege:
        for tagname in ("pubDate", f"{_ATOM}updated", f"{_ATOM}published"):
            datum = _feed_datum(element.findtext(tagname))
            if datum is not None:
                daten.append(datum)
                break
    neuestes = max(daten) if daten else None
    return {
        "abrufbar": True,
        "http_status": 200,
        "anzahl_eintraege": len(eintraege),
        "neuestes_datum": neuestes.isoformat() if neuestes else None,
    }


def _pruefe_wordpress(client: httpx.Client, domain: str) -> dict[str, Any]:
    # Gleicher Weg wie der echte Lauf (scanner/collect.py::_sammle_wp): mit
    # "www.", weil genau dieser Host geprüft werden soll.
    url = f"https://www.{domain}/wp-json/wp/v2/posts"
    parameter = {"per_page": 1, "orderby": "date", "order": "desc"}
    try:
        antwort = client.get(url, params=parameter, timeout=TIMEOUT_SEKUNDEN)
    except httpx.HTTPError as fehler:
        return {"abrufbar": False, "http_status": None, "fehler": fehler.__class__.__name__}
    finally:
        time.sleep(PAUSE_SEKUNDEN)
    if antwort.status_code != 200:
        return {"abrufbar": False, "http_status": antwort.status_code}
    try:
        beitraege = antwort.json()
    except json.JSONDecodeError:
        return {"abrufbar": True, "http_status": 200, "fehler": "keine gueltige JSON-Antwort"}
    if not isinstance(beitraege, list) or not beitraege:
        return {"abrufbar": True, "http_status": 200, "anzahl_eintraege": 0, "neuestes_datum": None}
    return {
        "abrufbar": True,
        "http_status": 200,
        "anzahl_eintraege": len(beitraege),
        "neuestes_datum": beitraege[0].get("date"),
    }


def _pruefe_sitemap(
    client: httpx.Client, eintrag: dict[str, Any], domain: str, robots_text: str
) -> dict[str, Any]:
    ziel = (
        eintrag.get("sitemap_url")
        or _sitemap_url_aus_robots(robots_text)
        or f"https://{domain}/sitemap.xml"
    )
    try:
        antwort = client.get(ziel, timeout=TIMEOUT_SEKUNDEN)
    except httpx.HTTPError as fehler:
        return {
            "abrufbar": False,
            "quelle": ziel,
            "http_status": None,
            "fehler": fehler.__class__.__name__,
        }
    finally:
        time.sleep(PAUSE_SEKUNDEN)
    if antwort.status_code != 200:
        return {"abrufbar": False, "quelle": ziel, "http_status": antwort.status_code}
    try:
        baum = ET.fromstring(antwort.text)
    except ET.ParseError:
        return {
            "abrufbar": True,
            "quelle": ziel,
            "http_status": 200,
            "fehler": "kein gueltiges XML",
        }
    raum = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    adressen = baum.findall(f".//{raum}url") or baum.findall(".//url")
    lastmods: list[datetime] = []
    for element in adressen:
        roh = element.findtext(f"{raum}lastmod") or element.findtext("lastmod")
        datum = _feed_datum(roh)
        if datum is not None:
            lastmods.append(datum)
    neuestes = max(lastmods) if lastmods else None
    return {
        "abrufbar": True,
        "quelle": ziel,
        "http_status": 200,
        "anzahl_eintraege": len(adressen),
        "neuestes_datum": neuestes.isoformat() if neuestes else None,
    }


def _html_zu_klartext(html_text: str) -> str:
    """Strip tags and normalise whitespace -- no article extraction, just
    enough to search legal text for reservation wording."""
    ohne_script = _SCRIPT_STYLE_MUSTER.sub(" ", html_text)
    ohne_tags = _TAG_MUSTER.sub(" ", ohne_script)
    entschlackt = html.unescape(ohne_tags)
    return _WHITESPACE_MUSTER.sub(" ", entschlackt).strip()


def _rechtsseiten_links(homepage_html: str, basis_url: str) -> list[str]:
    """Links from the homepage whose href or link text hints at a legal
    page (Impressum, AGB, ...), in document order, deduplicated, at most 3
    -- catches domains that use a URL pattern outside `RECHTSSEITEN_PFADE`.
    """
    treffer: list[str] = []
    for href, linktext in _LINK_MUSTER.findall(homepage_html):
        ziel = href.lower()
        text = _html_zu_klartext(linktext).lower()
        if any(wort in ziel or wort in text for wort in RECHTSSEITEN_LINK_STICHWOERTER):
            url = urljoin(basis_url, href)
            if url not in treffer:
                treffer.append(url)
        if len(treffer) >= 3:
            break
    return treffer


def _kontext_an_satzgrenzen(
    text: str, start: int, ende: int, mindestabstand: int = 200, max_erweiterung: int = 400
) -> str:
    """At least `mindestabstand` characters before and after the match,
    extended to the nearest sentence boundary -- the quote should not start
    or end mid-sentence just because the fixed window cut it there.

    The boundary search itself is capped at `max_erweiterung` extra
    characters: legal pages often have an address block right before the
    reservation clause, and addresses rarely contain a period -- without a
    cap, the search for "the previous sentence end" would walk all the way
    back to the start of the page instead of a nearby, actually relevant
    boundary.
    """
    grenze_davor = max(0, start - mindestabstand)
    grenze_danach = min(len(text), ende + mindestabstand)
    suchstart_davor = max(0, grenze_davor - max_erweiterung)
    vorherige_saetze = list(_SATZENDE_MUSTER.finditer(text[suchstart_davor:grenze_davor]))
    beginn = suchstart_davor + vorherige_saetze[-1].end() if vorherige_saetze else grenze_davor
    suchende_danach = min(len(text), grenze_danach + max_erweiterung)
    naechster_satz = _SATZENDE_MUSTER.search(text[grenze_danach:suchende_danach])
    ende_index = grenze_danach + naechster_satz.end() if naechster_satz else grenze_danach
    return text[beginn:ende_index].strip()


def _vorbehalt_in_text(text: str) -> str | None:
    """First reservation-term hit in a legal page's plain text, with
    full-sentence context -- `None` if none of the terms occur."""
    klein = text.lower()
    fundstellen = [
        (klein.find(begriff), begriff)
        for begriff in VORBEHALT_BEGRIFFE_RECHTSTEXTE
        if begriff in klein
    ]
    if not fundstellen:
        return None
    pos, begriff = min(fundstellen, key=lambda paar: paar[0])
    return _kontext_an_satzgrenzen(text, pos, pos + len(begriff))


def _hole_html(client: httpx.Client, url: str) -> tuple[int | None, str]:
    """GET a page and return (status, html) -- html is empty unless the
    status is 200 and the content-type is HTML. Errors are swallowed: one
    unreachable legal page must never abort the whole domain check."""
    try:
        antwort = client.get(url, timeout=TIMEOUT_SEKUNDEN)
    except httpx.HTTPError:
        return None, ""
    finally:
        time.sleep(PAUSE_SEKUNDEN)
    content_type = antwort.headers.get("content-type", "").lower()
    if antwort.status_code == 200 and "html" in content_type:
        return antwort.status_code, antwort.text
    return antwort.status_code, ""


def _pruefe_rechtstexte(client: httpx.Client, domain: str) -> list[dict[str, str]]:
    """Check the domain's legal pages (Impressum, AGB, ...) for a § 44b
    UrhG reservation stated in plain legal prose -- robots.txt alone misses
    cases like brandeins.de, where the reservation sits only in the
    Impressum, in a sentence, not in a machine-readable robots.txt line.
    """
    basis = f"https://{domain}"

    gefundene_url: str | None = None
    gefundener_text = ""
    for pfad in RECHTSSEITEN_PFADE:
        url = f"{basis}{pfad}"
        status, text = _hole_html(client, url)
        if status == 200 and text:
            gefundene_url = url
            gefundener_text = text
            break

    seiten: list[tuple[str, str]] = []
    if gefundene_url is not None:
        seiten.append((gefundene_url, gefundener_text))

    # Zusätzlich die Startseite nach Rechts-Links absuchen -- deckt
    # abweichende URL-Muster ab, die keinem der Standardpfade entsprechen.
    start_status, start_html = _hole_html(client, f"{basis}/")
    if start_status == 200 and start_html:
        for zusatz_url in _rechtsseiten_links(start_html, f"{basis}/"):
            if zusatz_url in [u for u, _ in seiten]:
                continue
            zusatz_status, zusatz_html = _hole_html(client, zusatz_url)
            if zusatz_status == 200 and zusatz_html:
                seiten.append((zusatz_url, zusatz_html))

    treffer: list[dict[str, str]] = []
    for url, roh_html in seiten:
        fundstelle = _vorbehalt_in_text(_html_zu_klartext(roh_html))
        if fundstelle:
            treffer.append({"url": url, "fundstelle": fundstelle})
    return treffer


def _pruefe_frische(
    client: httpx.Client, eintrag: dict[str, Any], domain: str, robots_text: str
) -> dict[str, Any]:
    modus = eintrag.get("modus")
    if modus == "feed":
        return _pruefe_feed(client, eintrag)
    if modus == "wordpress":
        return _pruefe_wordpress(client, domain)
    if modus == "sitemap":
        return _pruefe_sitemap(client, eintrag, domain, robots_text)
    if modus == "web_search":
        return {"abrufbar": False, "hinweis": "nur ueber Websuche pruefbar"}
    return {"abrufbar": False, "hinweis": f"unbekannter modus '{modus}'"}


def _pruefe_domain(client: httpx.Client, eintrag: dict[str, Any]) -> dict[str, Any]:
    domain = str(eintrag["domain"])
    print(f"[pruefung] {domain} (modus={eintrag.get('modus')}, aktiv={eintrag.get('aktiv')})")

    robots = _robots_txt(client, domain)
    sperren = _bot_sperren(robots["text"]) if robots["gefunden"] else _leere_sperren()
    vorbehalt = _vorbehalt_zeilen(robots["text"]) if robots["gefunden"] else []

    startseite = _startseite_status(client, domain)
    frische = _pruefe_frische(client, eintrag, domain, robots["text"])
    rechtstexte = _pruefe_rechtstexte(client, domain)

    robots_ergebnis: dict[str, Any] = {
        "gefunden": robots.get("gefunden"),
        "url": robots.get("url"),
        "http_status": robots.get("http_status"),
        "versuche": robots.get("versuche"),
    }
    if not robots.get("gefunden"):
        robots_ergebnis["grund"] = robots.get("grund")

    return {
        "id": eintrag.get("id"),
        "domain": domain,
        "aktiv": bool(eintrag.get("aktiv", False)),
        "modus": eintrag.get("modus"),
        "robots_txt": robots_ergebnis,
        "bot_sperren": sperren,
        "vorbehalt_44b_zeilen": vorbehalt,
        "vorbehalt_rechtstexte": rechtstexte,
        "startseite": startseite,
        "frischepruefung": frische,
    }


def _ja_nein(wert: bool | None) -> str:
    if wert is None:
        return "?"
    return "ja" if wert else "nein"


def _frische_text(frische: dict[str, Any]) -> str:
    if frische.get("hinweis"):
        return str(frische["hinweis"])
    if frische.get("abrufbar"):
        anzahl = frische.get("anzahl_eintraege", "?")
        datum = frische.get("neuestes_datum") or "unbekannt"
        return f"{anzahl} Eintr., neuestes {datum}"
    return f"nicht abrufbar (HTTP {frische.get('http_status')})"


def _drucke_tabelle(ergebnisse: list[dict[str, Any]]) -> None:
    kopf = (
        f"{'Domain':<34} {'Aktiv':<6} {'Modus':<10} {'Robots':<7} "
        f"{'*':<5} {'ClaudeBot':<10} {'ClaudeUser/SB':<14} {'§44b robots':<12} "
        f"{'§44b Recht':<11} {'Start S/B':<10} Frische"
    )
    print("\n" + kopf)
    print("-" * len(kopf))
    for eintrag in ergebnisse:
        if "robots_txt" not in eintrag:
            print(f"{eintrag['domain']:<34} FEHLER: {eintrag.get('fehler')}")
            continue
        sperren = eintrag["bot_sperren"]
        stern = sperren["*"]["gesperrt_fuer_wurzel"]
        claudebot = sperren["ClaudeBot"]["gesperrt_fuer_wurzel"]
        claudeuser = sperren["Claude-User/Claude-SearchBot"]["gesperrt_fuer_wurzel"]
        vorbehalt_robots = "ja" if eintrag["vorbehalt_44b_zeilen"] else "nein"
        vorbehalt_recht = "ja" if eintrag["vorbehalt_rechtstexte"] else "nein"
        startseite = eintrag["startseite"]
        start_txt = f"{startseite.get('status_scanner')}/{startseite.get('status_browser')}"
        print(
            f"{eintrag['domain']:<34} {_ja_nein(eintrag['aktiv']):<6} "
            f"{str(eintrag['modus']):<10} {_ja_nein(eintrag['robots_txt']['gefunden']):<7} "
            f"{_ja_nein(stern):<5} {_ja_nein(claudebot):<10} {_ja_nein(claudeuser):<14} "
            f"{vorbehalt_robots:<12} {vorbehalt_recht:<11} {start_txt:<10} "
            f"{_frische_text(eintrag['frischepruefung'])}"
        )


def main() -> int:
    erzwinge_utf8_ausgabe()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()

    domains_cfg = lade_yaml("domains.yaml")
    eintraege = domains_cfg.get("domains", [])
    if not eintraege:
        raise SystemExit("Keine Domains in config/domains.yaml gefunden.")

    print(f"Pruefe {len(eintraege)} Domains (aktive und inaktive) aus config/domains.yaml.\n")

    ergebnisse: list[dict[str, Any]] = []
    with httpx.Client(headers={"User-Agent": SCANNER_UA}, follow_redirects=True) as client:
        for eintrag in eintraege:
            try:
                ergebnisse.append(_pruefe_domain(client, eintrag))
            except Exception as fehler:  # eine Domain darf den ganzen Lauf nie abbrechen
                domain = str(eintrag.get("domain") or eintrag.get("id") or "?")
                print(
                    f"[pruefung] {domain}: unerwarteter Fehler "
                    f"({fehler.__class__.__name__}: {fehler}) -- uebersprungen."
                )
                ergebnisse.append(
                    {
                        "id": eintrag.get("id"),
                        "domain": domain,
                        "aktiv": bool(eintrag.get("aktiv", False)),
                        "modus": eintrag.get("modus"),
                        "fehler": f"{fehler.__class__.__name__}: {fehler}",
                    }
                )

    _drucke_tabelle(ergebnisse)

    BERICHTE_DIR.mkdir(parents=True, exist_ok=True)
    ziel = BERICHTE_DIR / f"quellenrecht-{datetime.now(UTC).date().isoformat()}.json"
    ziel.write_text(
        json.dumps(
            {
                "erstellt_am": datetime.now(UTC).isoformat(timespec="seconds"),
                "anzahl_domains": len(ergebnisse),
                "domains": ergebnisse,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\nGeschrieben: {ziel}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
