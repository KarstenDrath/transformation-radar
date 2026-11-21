"""Die Website eines Unternehmens als zweite Quelle für Ansprechpartner (ADR-0032).

Dieses Modul entscheidet nichts über Menschen. Es beantwortet drei technische
Fragen, und jede einzeln nachprüfbar:

1. **Welche Domain gehört zu diesem Unternehmen?** Eine Modellsuche, einmal je
   Firma, danach steht die Antwort in `companies.domain`. Sie wird nicht
   geglaubt, sondern geprüft: Die Startseite muss den Firmennamen tragen, sonst
   wird die Domain verworfen. Ein erfundener Hostname scheitert an dieser Hürde.
2. **Darf sie gelesen werden?** robots.txt für die eigene Kennung, dazu ein
   Nutzungsvorbehalt nach § 44b UrhG in robots.txt und in den Rechtstexten.
   Das Ergebnis wird gespeichert, auch ein Nein — eine Domain, die maschinelles
   Lesen untersagt, darf nicht jede Woche erneut gefragt werden.
3. **Welche Seiten?** Die, auf denen ein Unternehmen seine Leitung aus eigenem
   Antrieb vorstellt. Das Impressum gehört ausdrücklich nicht dazu: Die
   Datenschutzkonferenz wertet Impressumsdaten als unter gesetzlicher Pflicht
   veröffentlicht, nicht als freiwillig bereitgestellt (Orientierungshilfe
   Direktwerbung, Abschnitt 4.2).

Warum der Scanner die Seiten SELBST holt, statt das Modell im Netz suchen zu
lassen: Nur so lässt sich durchsetzen, was oben steht. Ein Modell, das frei
sucht, liest die Seite, die es für passend hält — einschliesslich Impressum,
Bewertungsportal und beruflichem Netzwerk. Die Grenze muss im Code stehen, nicht
in einem Prompt.

Genau benannt, weil es sonst zu gut klingt: Beim Bestimmen der Adresse (Schritt
1) hat das Modell Webzugriff, und was es dabei aufruft, bestimmen wir nicht.
Aus diesem Aufruf kommt aber ausschliesslich ein Hostname zurück — kein Text,
kein Zitat, kein Name. Personenbezogene Daten entstehen erst in Schritt 3, aus
Seiten, die dieses Modul selbst geholt und geprüft hat, und jeder Name muss
wörtlich in genau diesem Text stehen.

Dies ist neben `collect` die einzige Stelle, die Webseiten abruft. Die
Projektregel „nur collect ruft Quellwebseiten ab" ist damit ausdrücklich um
diesen Fall erweitert (ADR-0032) — Firmenseiten sind keine Quellen für Funde,
sie liefern keine Meldung und keinen Anlass, sondern eine Telefonauskunft.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import httpx

from scanner.claude import json_aus_freitext, lade_yaml

# Eigene Kennung, erkennbar und von der des Sammellaufs unterschieden: Ein
# Betreiber, der in seinem Server-Log nachsieht, soll beide Zugriffe
# auseinanderhalten können.
USER_AGENT = "transformation-scanner-kontakt/1.0 (+HDS)"

TIMEOUT_SEKUNDEN = 15.0
ROLLE = "firmenseite"

# Begriffe, die auf einen Nutzungsvorbehalt nach § 44b UrhG hindeuten. Bewusst
# dieselbe Liste wie in scripts/pruefe_quellenrecht.py -- zwei Listen für
# denselben Zweck laufen auseinander, und die Prüfung im Lauf muss dasselbe
# finden wie die Prüfung von Hand.
VORBEHALT_BEGRIFFE: tuple[str, ...] = (
    "44b",
    "text and data mining",
    "text- und data-mining",
    "text und data mining",
    "data mining",
    "nutzungsvorbehalt",
    "automatisierte auswertung",
    "maschinelle auswertung",
)

_TAG_MUSTER = re.compile(r"<[^>]+>")
_SCRIPT_STYLE_MUSTER = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_WHITESPACE_MUSTER = re.compile(r"\s+")
_LINK_MUSTER = re.compile(
    r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL
)
_DOMAIN_MUSTER = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,190}[a-z0-9])?\.[a-z]{2,18}$")

# Wortbestandteile, die keine Firma kennzeichnen. Sie fliegen aus dem Vergleich
# „steht der Firmenname auf dieser Startseite", weil sonst jede beliebige
# deutsche Unternehmensseite auf „GmbH" anspringt.
_UNSPEZIFISCH: frozenset[str] = frozenset(
    {
        "gmbh",
        "mbh",
        "gesellschaft",
        "unternehmensgruppe",
        "gruppe",
        "holding",
        "beschränkter",
        "beschraenkter",
        "haftung",
        "kgaa",
        "verwaltung",
        "deutschland",
    }
)


@dataclass(frozen=True)
class Pruefergebnis:
    """Was die Rechtsprüfung einer Domain ergeben hat."""

    domain: str
    erlaubt: bool
    grund: str
    fundstelle: str = ""
    fundstelle_url: str = ""


@dataclass(frozen=True)
class Seite:
    """Eine gelesene Seite: Adresse und Klartext."""

    url: str
    text: str


def konfiguration(config_dir: Path | None = None) -> dict[str, Any]:
    return lade_yaml("personensuche.yaml", config_dir)


def aktiv(config_dir: Path | None = None) -> bool:
    return bool(konfiguration(config_dir).get("aktiv", False))


class _TextSammler(HTMLParser):
    """Collects the visible text of a page, skipping script, style and template.

    A regular expression was the first attempt and produced garbage on every
    modern site: `<[^>]+>` ends a tag at the first ">" even inside an attribute
    value, and attributes like `data-action="click->menu#open"` or Tailwind's
    `peer-aria-expanded:flex-col` contain plenty. Measured on hengst.com on
    13.09.2026, the extracted "text" consisted largely of class names, and the
    excerpt handed to the model would have been markup with a job title
    somewhere inside it.
    """

    _UEBERSPRINGEN = frozenset({"script", "style", "template", "noscript", "svg"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._teile: list[str] = []
        self._tiefe = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._UEBERSPRINGEN:
            self._tiefe += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in self._UEBERSPRINGEN and self._tiefe:
            self._tiefe -= 1

    def handle_data(self, data: str) -> None:
        if not self._tiefe and data.strip():
            self._teile.append(data)

    def text(self) -> str:
        return _WHITESPACE_MUSTER.sub(" ", " ".join(self._teile)).strip()


def html_zu_text(html_text: str) -> str:
    """Visible text of a page. Falls back to the crude strip if parsing fails."""
    sammler = _TextSammler()
    try:
        sammler.feed(html_text)
        sammler.close()
    except Exception:  # noqa: BLE001 - kaputtes HTML ist der Normalfall, nicht die Ausnahme
        return _WHITESPACE_MUSTER.sub(" ", _TAG_MUSTER.sub(" ", html_text)).strip()
    return sammler.text()


# -------------------------------------------------------------------- Domain


def _domain_sauber(rohwert: str) -> str:
    """Turn whatever the model answered into a bare lowercase hostname, or ''.

    Deliberately strict. A value that is not a plain hostname is not repaired
    but dropped: everything downstream builds URLs from this string, and a
    repaired guess would point the fetcher at an address nobody checked.
    """
    wert = (rohwert or "").strip().lower()
    wert = re.sub(r"^https?://", "", wert)
    wert = wert.split("/")[0].split("?")[0].strip().strip(".")
    if wert.startswith("www."):
        wert = wert[4:]
    return wert if _DOMAIN_MUSTER.match(wert) else ""


def domain_gesperrt(domain: str, config_dir: Path | None = None) -> bool:
    """True for the networks and data brokers that are never read."""
    gesperrt = (konfiguration(config_dir).get("ausgeschlossen") or {}).get("domains") or []
    return any(domain == eintrag or domain.endswith(f".{eintrag}") for eintrag in gesperrt)


def firmenname_auf_seite(text: str, firmenname: str) -> bool:
    """Does this page carry the company's name? The check that makes a model
    answer verifiable instead of trusted.

    Compared on the distinctive words of the name rather than the whole string:
    the legal form and the punctuation differ between the press ("J.G. Weisser
    Söhne GmbH & Co. KG") and the company's own site ("WEISSER").
    """
    klein = text.lower()
    woerter = [
        wort
        for wort in re.split(r"[^0-9a-zäöüß]+", firmenname.lower())
        if len(wort) > 3 and wort not in _UNSPEZIFISCH
    ]
    return any(wort in klein for wort in woerter)


def domain_finden(
    conn: sqlite3.Connection,
    company_id: int,
    firmenname: str,
    adapter: Any,
    *,
    client: httpx.Client | None = None,
    config_dir: Path | None = None,
) -> str:
    """The company's own domain, from the database or, once, from a search.

    Returns "" when nothing verifiable was found. That is a normal outcome and
    not an error: some companies have no website, and a wrong one is worse than
    none -- it would put a stranger's staff next to this company's name.
    """
    zeile = conn.execute("SELECT domain FROM companies WHERE id = ?", (company_id,)).fetchone()
    if zeile is not None and zeile["domain"]:
        return str(zeile["domain"])

    frage = (
        "Wie lautet die Adresse der offiziellen Website des Unternehmens "
        f"{firmenname} mit Sitz in Deutschland?"
    )
    system = (
        "Du nennst die offizielle Website eines Unternehmens. Antworte ausschliesslich mit "
        'JSON in der Form {"domain": "beispiel.de"} — nur der Hostname, ohne https:// und '
        "ohne Pfad. Wenn du die offizielle Seite nicht sicher bestimmen kannst, antworte "
        '{"domain": ""}. Nenne niemals ein berufliches Netzwerk, ein Bewertungsportal, ein '
        "Firmenverzeichnis oder eine Auskunftei."
    )
    # Zwei Suchen, ein Abruf: Der Firmenname plus „offizielle Website" führt in
    # aller Regel mit dem ersten Treffer zum Ziel. Mehr Versuche kosten je Suche
    # Geld und verbessern eine Antwort nicht, die ohnehin gegen die Startseite
    # geprüft wird.
    antwort = adapter.call(
        ROLLE, frage, system=system, mit_websuche=True, max_suchen=2, max_abrufe=1
    )
    daten = json_aus_freitext(antwort)
    domain = _domain_sauber(str(daten.get("domain") or ""))
    if not domain or domain_gesperrt(domain, config_dir):
        return ""

    # Geglaubt wird nichts: Die Startseite muss den Firmennamen tragen.
    eigener_client = client is None
    client = client or httpx.Client(
        headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=TIMEOUT_SEKUNDEN
    )
    try:
        for adresse in (f"https://{domain}/", f"https://www.{domain}/"):
            try:
                seite = client.get(adresse)
            except httpx.HTTPError:
                continue
            if seite.status_code != 200:
                continue
            if firmenname_auf_seite(html_zu_text(seite.text), firmenname):
                conn.execute("UPDATE companies SET domain = ? WHERE id = ?", (domain, company_id))
                conn.commit()
                return domain
    finally:
        if eigener_client:
            client.close()
    return ""


# ------------------------------------------------------------- Rechtsprüfung


def vorbehalt_fundstelle(text: str) -> str:
    """The sentence carrying a § 44b reservation, or "" — evidence, not a flag."""
    klein = text.lower()
    for begriff in VORBEHALT_BEGRIFFE:
        stelle = klein.find(begriff)
        if stelle == -1:
            continue
        anfang = max(0, stelle - 160)
        return text[anfang : stelle + 240].strip()
    return ""


def robots_erlaubt(robots_text: str) -> tuple[bool, str]:
    """Whether our fetcher may read the site at all, per robots.txt.

    Only a root-level `Disallow: /` counts as a refusal. A site that merely
    hides its CMS internals is not refusing to be read, and treating it as if
    it were would rule out nearly every site running a standard CMS -- measured
    on 13.09.2026, six of eight checked domains disallow exactly such paths.
    """
    gruppen: list[tuple[list[str], list[str]]] = []
    agenten: list[str] = []
    regeln: list[str] = []
    letzte_war_agent = False
    for rohzeile in robots_text.splitlines():
        zeile = rohzeile.split("#")[0].strip()
        if not zeile or ":" not in zeile:
            continue
        feld, wert = (teil.strip() for teil in zeile.split(":", 1))
        feld = feld.lower()
        if feld == "user-agent":
            if not letzte_war_agent and agenten:
                gruppen.append((agenten, regeln))
                agenten, regeln = [], []
            agenten.append(wert.lower())
            letzte_war_agent = True
        elif feld == "disallow":
            regeln.append(wert)
            letzte_war_agent = False
    if agenten:
        gruppen.append((agenten, regeln))

    for kennung in ("transformation-scanner-kontakt", "claudebot", "claude-user", "*"):
        for namen, verbote in gruppen:
            if kennung in namen and any(wert.strip() == "/" for wert in verbote):
                return False, f"robots.txt sperrt '{kennung}' für die gesamte Seite"
    return True, ""


def rechtslage_pruefen(
    conn: sqlite3.Connection,
    domain: str,
    *,
    client: httpx.Client | None = None,
    config_dir: Path | None = None,
) -> Pruefergebnis:
    """May this domain be read? Answered from the stored check or freshly.

    The stored answer expires (`pruefung.gueltig_tage`), because a reservation
    can be declared after the fact and a year-old check is not a check.
    """
    cfg = konfiguration(config_dir)
    gueltig_tage = int((cfg.get("pruefung") or {}).get("gueltig_tage", 90))
    heute = datetime.now(UTC).date()

    zeile = conn.execute(
        "SELECT lesen_erlaubt, grund, fundstelle, fundstelle_url, gueltig_bis "
        "FROM firmenseiten_pruefung WHERE domain = ?",
        (domain,),
    ).fetchone()
    if zeile is not None and str(zeile["gueltig_bis"]) > heute.isoformat():
        return Pruefergebnis(
            domain=domain,
            erlaubt=bool(zeile["lesen_erlaubt"]),
            grund=str(zeile["grund"]),
            fundstelle=str(zeile["fundstelle"] or ""),
            fundstelle_url=str(zeile["fundstelle_url"] or ""),
        )

    ergebnis = pruefe_frisch(domain, client=client, config_dir=config_dir)
    conn.execute(
        """INSERT INTO firmenseiten_pruefung
           (domain, lesen_erlaubt, grund, fundstelle, fundstelle_url, geprueft_am, gueltig_bis)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(domain) DO UPDATE SET
               lesen_erlaubt = excluded.lesen_erlaubt,
               grund = excluded.grund,
               fundstelle = excluded.fundstelle,
               fundstelle_url = excluded.fundstelle_url,
               geprueft_am = excluded.geprueft_am,
               gueltig_bis = excluded.gueltig_bis""",
        (
            domain,
            int(ergebnis.erlaubt),
            ergebnis.grund,
            ergebnis.fundstelle,
            ergebnis.fundstelle_url,
            heute.isoformat(),
            (heute + timedelta(days=gueltig_tage)).isoformat(),
        ),
    )
    conn.commit()
    return ergebnis


def pruefe_frisch(
    domain: str, *, client: httpx.Client | None = None, config_dir: Path | None = None
) -> Pruefergebnis:
    """The fetches the check needs: robots.txt, then Impressum or AGB."""
    cfg = konfiguration(config_dir)
    rechtstext_zaehlt = bool(
        (cfg.get("pruefung") or {}).get("vorbehalt_im_rechtstext_beachten", True)
    )
    eigener_client = client is None
    client = client or httpx.Client(
        headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=TIMEOUT_SEKUNDEN
    )
    try:
        robots_text = ""
        for adresse in (f"https://{domain}/robots.txt", f"https://www.{domain}/robots.txt"):
            try:
                antwort = client.get(adresse)
            except httpx.HTTPError:
                continue
            if antwort.status_code == 200 and "user-agent" in antwort.text.lower():
                robots_text = antwort.text
                break

        if robots_text:
            erlaubt, grund = robots_erlaubt(robots_text)
            if not erlaubt:
                return Pruefergebnis(domain, False, grund, fundstelle=grund)
            fundstelle = vorbehalt_fundstelle(robots_text)
            if fundstelle:
                return Pruefergebnis(
                    domain,
                    False,
                    "Nutzungsvorbehalt nach § 44b UrhG in der robots.txt — maschinenlesbar "
                    "erklärt und damit wirksam",
                    fundstelle=fundstelle,
                    fundstelle_url=f"https://{domain}/robots.txt",
                )

        if rechtstext_zaehlt:
            for pfad in ("/impressum", "/imprint", "/de/impressum", "/agb", "/nutzungsbedingungen"):
                adresse = f"https://{domain}{pfad}"
                try:
                    antwort = client.get(adresse)
                except httpx.HTTPError:
                    continue
                if antwort.status_code != 200:
                    continue
                fundstelle = vorbehalt_fundstelle(html_zu_text(antwort.text))
                if fundstelle:
                    return Pruefergebnis(
                        domain,
                        False,
                        "Nutzungsvorbehalt nach § 44b UrhG im Rechtstext. Nach OLG Hamburg "
                        "vom 10.12.2025 (5 U 104/24) wahrscheinlich unwirksam, weil nicht "
                        "maschinenlesbar — wird nach config/personensuche.yaml trotzdem "
                        "beachtet",
                        fundstelle=fundstelle,
                        fundstelle_url=adresse,
                    )
                break
    finally:
        if eigener_client:
            client.close()

    return Pruefergebnis(domain, True, "keine Sperre und kein Nutzungsvorbehalt gefunden")


# -------------------------------------------------------------------- Seiten


def _pfad_ausgeschlossen(url: str, cfg: dict[str, Any]) -> bool:
    teile = (cfg.get("ausgeschlossen") or {}).get("pfad_teile") or []
    klein = url.lower()
    return any(str(teil).lower() in klein for teil in teile)


def _verweise(html_text: str, basis: str, cfg: dict[str, Any]) -> list[str]:
    """Links from the homepage whose text promises people, not paperwork."""
    stichworte = [str(w).lower() for w in ((cfg.get("seiten") or {}).get("link_stichworte") or [])]
    gefunden: list[str] = []
    for ziel, beschriftung in _LINK_MUSTER.findall(html_text):
        text = html_zu_text(beschriftung).lower()
        if not any(wort in text for wort in stichworte):
            continue
        adresse = ziel if ziel.startswith("http") else basis.rstrip("/") + "/" + ziel.lstrip("/")
        if adresse not in gefunden:
            gefunden.append(adresse)
    return gefunden


def seiten_holen(
    domain: str,
    *,
    client: httpx.Client | None = None,
    config_dir: Path | None = None,
    seiten_cfg: dict[str, Any] | None = None,
    mit_startseite: bool = False,
) -> list[Seite]:
    """The pages where a company introduces its own management.

    Never the imprint, never a blocked path, never more than `max_seiten`. The
    limit protects both sides: the company's server from a walk through its
    whole site, and the model call from a wall of text in which a name is
    harder to find than in four focused pages.

    `seiten_cfg` replaces the page list for a different question about the same
    site (ADR-0033: key figures live on other pages than the management). The
    exclusions are never replaced -- the imprint stays closed for every purpose.
    `mit_startseite` adds the homepage itself, where a figure bar ("1.200
    Mitarbeitende an 14 Standorten") is common and a management list is not.
    """
    cfg = konfiguration(config_dir)
    seiten: dict[str, Any] = seiten_cfg if seiten_cfg is not None else (cfg.get("seiten") or {})
    max_seiten = int(seiten.get("max_seiten", 4))
    max_zeichen = int(seiten.get("max_zeichen_seite", 400000))
    basis = f"https://{domain}"

    eigener_client = client is None
    client = client or httpx.Client(
        headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=TIMEOUT_SEKUNDEN
    )
    gefunden: list[Seite] = []
    gesehen: set[str] = set()
    try:
        adressen = [f"{basis}{pfad}" for pfad in (seiten.get("pfade") or [])]
        try:
            start = client.get(f"{basis}/")
            if start.status_code == 200:
                adressen.extend(_verweise(start.text, basis, {**cfg, "seiten": seiten}))
                if mit_startseite:
                    gesehen.add(f"{basis}/")
                    gesehen.add(str(start.url))
                    starttext = html_zu_text(start.text)
                    if len(starttext) >= 200:
                        gefunden.append(Seite(url=str(start.url), text=starttext[:max_zeichen]))
        except httpx.HTTPError:
            pass

        for adresse in adressen:
            if len(gefunden) >= max_seiten:
                break
            if adresse in gesehen or _pfad_ausgeschlossen(adresse, cfg):
                continue
            gesehen.add(adresse)
            try:
                antwort = client.get(adresse)
            except httpx.HTTPError:
                continue
            if antwort.status_code != 200:
                continue
            if "html" not in antwort.headers.get("content-type", ""):
                continue
            # Eine Weiterleitung kann auf einer ausgeschlossenen Seite enden --
            # und zwei verschiedene Pfade können auf derselben landen. Beobachtet
            # am 13.09.2026: Zwei Menüverweise brachten dieselbe Produktseite
            # zweimal in die Liste und hätten sie zweimal bezahlt.
            endziel = str(antwort.url)
            if _pfad_ausgeschlossen(endziel, cfg) or endziel in gesehen:
                continue
            gesehen.add(endziel)
            text = html_zu_text(antwort.text)
            if len(text) < 200:
                continue
            gefunden.append(Seite(url=str(antwort.url), text=text[:max_zeichen]))
    finally:
        if eigener_client:
            client.close()
    return gefunden


def _umschrift_mit_abbildung(text: str) -> tuple[str, list[int]]:
    """Transliterated text plus, for every character of it, its original index.

    The same transliteration `enrich.normalisiere_name` applies, but position
    preserving: without the index list a hit found in the transliterated copy
    would be cut out of the original at an offset that drifts by one character
    per umlaut -- on a German page, by dozens.
    """
    teile: list[str] = []
    abbildung: list[int] = []
    for stelle, zeichen in enumerate(text):
        klein = zeichen.lower()
        ersetzt = {"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}.get(klein)
        if ersetzt is None:
            zerlegt = unicodedata.normalize("NFKD", klein)
            ersetzt = "".join(z for z in zerlegt if not unicodedata.combining(z)) or klein
        teile.append(ersetzt)
        abbildung.extend([stelle] * len(ersetzt))
    return "".join(teile), abbildung


# Ab dieser Länge gilt ein Stichwort als Wortstamm und darf mitten im Wort
# treffen („geschaeftsfuehr" in „Geschäftsführerin"). Kürzere sind Abkürzungen
# und brauchen Wortgrenzen.
#
# Der Grund steht in einer Beobachtung vom 13.09.2026: „coo" traf auf einer
# Produktseite das Wort „Cookie". Die Seite hätte einen Modellaufruf gekostet,
# und auf hengst.com verdrängten solche Falschtreffer genau den Abschnitt, in
# dem tatsächlich eine Person genannt wird.
_ABKUERZUNGSLAENGE = 4


def _fundstellen(text: str, begriff: str) -> list[int]:
    """Every position of `begriff`, with word boundaries for short abbreviations."""
    if len(begriff) > _ABKUERZUNGSLAENGE:
        stellen: list[int] = []
        stelle = text.find(begriff)
        while stelle != -1:
            stellen.append(stelle)
            stelle = text.find(begriff, stelle + len(begriff))
        return stellen
    muster = re.compile(rf"(?<![a-z0-9]){re.escape(begriff)}(?![a-z0-9])")
    return [treffer.start() for treffer in muster.finditer(text)]


def auszug_mit_funktionen(
    text: str, stichworte: list[str], *, max_zeichen: int = 6000, fenster: int = 500
) -> str:
    """The parts of a page that mention a leadership function, with context.

    Written after the first real probe on 13.09.2026. Sending the first 6.000
    characters of a page is the right cut for a news item and the wrong one for
    a website: hengst.com carries 195.565 characters of text and names its
    management at character 193.045, in the footer block. The head of that page
    is a product menu -- it would have cost a model call every week and could
    never have contained an answer.

    An empty result is the useful half of this function: a page without a single
    leadership word gets no model call at all. That also silently removes the
    product pages a navigation link drags in.
    """
    if not stichworte:
        return text[:max_zeichen]
    # Gesucht wird in der umgeschriebenen Fassung (ä -> ae), weil die Stichwörter
    # aus config/leitungsfunktionen.yaml genauso vorliegen. Die Fundstelle muss
    # aber im ORIGINAL zurückgegeben werden -- deshalb die Abbildung: Die
    # Umschrift verschiebt Positionen, jedes „ä" um ein Zeichen.
    klein, abbildung = _umschrift_mit_abbildung(text)
    stellen: list[tuple[int, int]] = []
    for wort in stichworte:
        begriff = wort.lower()
        for start_stelle in _fundstellen(klein, begriff):
            if len(stellen) > 200:
                break
            im_original = abbildung[start_stelle] if start_stelle < len(abbildung) else len(text)
            stellen.append((max(0, im_original - fenster), min(len(text), im_original + fenster)))
    if not stellen:
        return ""

    stellen.sort()
    zusammengefasst: list[tuple[int, int]] = []
    for anfang, ende in stellen:
        if zusammengefasst and anfang <= zusammengefasst[-1][1]:
            zusammengefasst[-1] = (zusammengefasst[-1][0], max(zusammengefasst[-1][1], ende))
        else:
            zusammengefasst.append((anfang, ende))

    teile: list[str] = []
    laenge = 0
    for anfang, ende in zusammengefasst:
        stueck = text[anfang:ende]
        if laenge + len(stueck) > max_zeichen:
            stueck = stueck[: max_zeichen - laenge]
        if not stueck:
            break
        teile.append(stueck)
        laenge += len(stueck)
        if laenge >= max_zeichen:
            break
    return " […] ".join(teile)


def heute_iso() -> str:
    return date.today().isoformat()
