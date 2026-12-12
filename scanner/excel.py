"""The workbook a non-technical reader understands without being told anything.

Split out of report.py on 09.08.2026 (ADR-0023). report.py gathers and ranks;
this module decides what that looks like. Two reasons for the split: the
gathering file had grown past 1,800 lines with presentation woven through it,
and the presentation now has rules of its own that are worth stating once.

Three rules, in the order they were asked for:

1. **Schön.** One typeface (Arial), one dark blue for structure, colour used
   only where it carries meaning — priority and verdict. Nothing else is
   coloured, because a sheet where everything is highlighted highlights
   nothing.
2. **Interaktiv.** Frozen headers, a filter on every column, a colour scale on
   the priority column, and drop-downs on the two columns a human fills in.
   The overview counts with SUBTOTAL, so filtering the candidate list changes
   the numbers on the front page — the reader sees their own filter working.
3. **Für Laien.** Column headers are questions, not field names. The verdict
   reads "Passt zum Kriterium", never `zielsignal`. The priority is a
   percentage, not 0.643. Every sheet opens with one plain sentence saying
   what it is and what to do with it.

Deliberately no macros and no chart objects: the file is handed to a customer,
and an .xlsx with neither opens without a security prompt anywhere.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.comments import Comment
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.properties import PageSetupProperties
from openpyxl.worksheet.worksheet import Worksheet

SCHRIFT = "Arial"

# One structural colour, two signal colours, three greys. Every additional
# colour would have to earn a meaning, and none of them can.
BLAU_DUNKEL = "1F3864"
BLAU_MITTEL = "2E75B6"
BLAU_HELL = "D9E2F3"
GRUEN = "C6EFCE"
GELB = "FFF2CC"
ROT = "F4CCCC"
GRAU = "F2F2F2"
GRAU_TEXT = "595959"
WEISS = "FFFFFF"
LINK = "0563C1"

_DUENN = Side(style="thin", color="BFBFBF")
RAHMEN = Border(left=_DUENN, right=_DUENN, top=_DUENN, bottom=_DUENN)

# What a reader may write into the two columns that belong to them. A free-text
# field here would make the review history unusable for counting, which is what
# `scanner entscheiden` reads back.
# What the reader picks. Four words, not the five stored decisions: a release
# and an exception release are the same act for the reader -- the read-back
# tells them apart by whether the content judgement ever reached the case.
ENTSCHEIDUNGEN = ["offen", "in Arbeit", "abgelehnt", "zurückgestellt"]
# Stored decision -> the word in the menu. Read back by `uebernahme`.
ENTSCHEIDUNG_KLARTEXT = {
    "freigegeben": "in Arbeit",
    "ausnahme_freigegeben": "in Arbeit",
    "abgelehnt": "abgelehnt",
    "zurueckgestellt": "zurückgestellt",
}
VERTRIEBSSTAENDE = [
    "",
    "kontaktiert",
    "gespraech",
    "opportunity",
    "gewonnen",
    "verloren",
    "abgeschlossen",
]


@dataclass(frozen=True)
class Spalte:
    """One column of the candidate sheet.

    `kopf` is what the reader sees and is deliberately a question or a plain
    noun; `breite` is in Excel character units; `stil` selects the handful of
    special treatments below.
    """

    kopf: str
    breite: int
    stil: str = "text"
    # Was in dieser Spalte steht und wie der Wert zustande kommt. Landet als
    # Notiz am Spaltenkopf UND im Blatt „Legende“ — an einer Stelle gepflegt,
    # damit Kopf und Erklärung nicht auseinanderlaufen können.
    erklaerung: str = ""


# Order matters and is the core of the "for a layperson" requirement: what
# happened and why comes first, what to do about it second, and the arithmetic
# that produced the ranking last. The old sheet led with four score components,
# which is the order a developer thinks in and nobody else.
KANDIDATEN_SPALTEN: tuple[Spalte, ...] = (
    # NEU GEORDNET am 12.08.2026. Das Blatt war für jemanden gebaut, der die
    # Rechnung nachvollziehen will — gebraucht wird es von jemandem, der
    # entscheiden muss, wen er anruft.
    #
    # Vorne steht jetzt, was für diese Entscheidung zählt: Wer, in welcher Phase,
    # was ist passiert, wann, was sage ich. Die Rechengrössen stehen hinten und
    # sagen ihren Wert in Worten statt in Prozent. Eine Prozentzahl für "Frische"
    # ist keine Information, sondern ein Rechenzwischenschritt — das Datum ist
    # dieselbe Aussage, nur lesbar.
    Spalte(
        "Rang",
        7,
        "zahl",
        "Platz in der Liste, nach Priorität sortiert. Rang 1 ist der Fall, der sich am "
        "ehesten lohnt.,",
    ),
    Spalte(
        "Unternehmen",
        30,
        "text",
        "Das Unternehmen, um das es im Artikel geht — nicht jedes, das darin vorkommt. "
        "Ein eigener Arbeitsschritt bestimmt das, bevor irgendeine Ausschlussregel "
        "greift.,",
    ),
    Spalte(
        "Beziehung LC",
        16,
        "text",
        "Ob Leadership Choices mit diesem Unternehmen bereits arbeitet oder im Gespräch ist, "
        "laut der Liste in config/beziehungen.yaml. Leer heißt: nicht auf der Liste. Eine "
        "bestehende Beziehung ist der beste Anlass für einen Anruf — der Kontakt ist schon da.",
    ),
    Spalte(
        "Branche",
        20,
        "text",
        "Das Kerngeschäft des Unternehmens, eingeordnet in eine der 19 Branchen der "
        "Spezifikation. Die Einordnung nimmt das Modell bei der Bewertung aus dem "
        "Artikeltext vor; „nicht erkennbar“ heißt, der Text lässt das Kerngeschäft offen. "
        "Gedacht zum Filtern: Über den Pfeil im Spaltenkopf eine oder mehrere Branchen "
        "wählen, dann stehen nur diese Fälle in der Liste.",
    ),
    # Die Spalte „Behalten“ stand hier bis zum 12.12.2026. Sie zeigte an, dass
    # eine Zeile freigegeben ist. Seit ADR-0039 steht jede freigegebene Zeile im
    # eigenen Blatt „In Arbeit“; das Blatt selbst sagt es, die Spalte wäre doppelt.
    #
    # Hinter Firmenname und Branche und damit eine der ersten Spalten, die beim
    # Blättern nach rechts wegwandern: Die Größe entscheidet mit, ob sich ein
    # Anruf lohnt, gehört also nach vorn — aber `freeze_panes` steht auf C, und
    # eine dritte festgehaltene Spalte nähme zu viel Breite.
    Spalte(
        "Kennzahlen",
        38,
        "lang",
        "Mitarbeitende, Umsatz, Standorte, Sitz, Branche, Gründungsjahr und Eigentümer — "
        "je Angabe eine Zeile, dahinter in Klammern die Herkunft: (Artikel), (Website) "
        "oder (Wikidata). Nie geschätzt und nie aus dem Wissen des Modells ergänzt: Jede "
        "Angabe aus Artikel oder Website muss mit einer wörtlichen Textstelle belegt sein, "
        "und die Zahl oder das Wort selbst muss in dieser Stelle stehen; sonst wird sie "
        "verworfen. Angaben aus Wikidata werden unverändert aus dem dortigen Eintrag "
        "übernommen, nachdem Name und Land Deutschland geprüft sind. "
        "„keine belegte Angabe gefunden“ heißt genau das: Keine der Quellen nennt etwas, "
        "das sich belegen lässt. "
        "Einmal gefundene Angaben bleiben der Firma erhalten und stehen auch in späteren "
        "Berichten, selbst wenn die neue Meldung sie nicht nennt.",
    ),
    Spalte(
        "Transformationsszenario",
        26,
        "phase",
        "Wo das Unternehmen im Veränderungsverlauf steht — die wichtigste Einzelinformation "
        "für die Frage, ob sich ein Anruf jetzt lohnt. "
        "GRÜN „Transformation anstehend“: Der Bedarf entsteht gerade, früher Kontakt hat den "
        "grössten Einfluss (Abschnitt 5.1 der Spezifikation). "
        "GELB „Transformation gescheitert / Krise“: Bedarf ist da, aber die Ansprache "
        "braucht Fingerspitzengefühl. "
        "GRAU „Transformation abgeschlossen“: Der Wandel liegt hinter dem Unternehmen — als "
        "Referenz interessant, für einen Erstkontakt zu spät. "
        "Abgeleitet aus der Zeitform der Belegstelle, nicht aus dem Gesamteindruck.",
    ),
    Spalte(
        "Bewertung",
        26,
        "urteil",
        "Ob der Kulturanspruch der Führung belegt ist. "
        "GRÜN „Passt zum Kriterium“: Anlass und Kulturanspruch sind beide belegt. "
        "BLAU „Anlass, Kulturbeleg fehlt“: Führungswechsel, Fusion oder Umbau sind belegt, "
        "über Führung und Belegschaft sagt die Quelle nichts — lohnt trotzdem den Blick, "
        "weil der Kulturteil oft erst im Gespräch sichtbar wird. "
        "GRAU „Ereignis ohne Menschen-Bezug“: etwas ist passiert, aber ohne erkennbaren "
        "Bezug zur Belegschaft.",
    ),
    Spalte(
        "Was ist passiert?",
        22,
        "text",
        "Der geschäftliche Anlass im Klartext: Führungswechsel, Fusion, Umbau, "
        "Stellenausschreibung, Tarifvereinbarung oder ein direkt angekündigtes Kultur- "
        "und Führungsprogramm.,",
    ),
    Spalte(
        "Erschienen",
        24,
        "text",
        "Wann der Artikel veröffentlicht wurde, und wie lange das her ist. "
        "Ersetzt seit dem 12.08.2026 die Spalte „Wie frisch?“, die dieselbe Information "
        "als Prozentzahl zeigte — ein Rechenzwischenschritt, mit dem im Gespräch niemand "
        "etwas anfangen kann. Wie stark das Alter die Priorität senkt, steht im Blatt "
        "„Legende“.",
    ),
    Spalte(
        "Warum dieser Kandidat?",
        58,
        "lang",
        "Die Begründung der Bewertung in eigenen Worten, mit Bezug auf die fünf "
        "Merkmale einer Veränderungsbotschaft und auf den Ausschluss von Anbieter- "
        "Eigenwerbung.,",
    ),
    Spalte(
        "Gesprächsaufhänger",
        58,
        "lang",
        "Ein Vorschlag für den Einstieg, erzeugt aus dem Artikel. Keine Empfehlung und "
        "keine Rechtsfreigabe — für einen Werbeanruf im Geschäftsverkehr gilt Paragraf "
        "7 Absatz 2 Nummer 1 UWG, die Einzelfallprüfung bleibt bei Ihnen.,",
    ),
    Spalte(
        "Beleg aus dem Artikel",
        46,
        "lang",
        "Ein wörtliches Zitat, das die Einordnung trägt. Es wird maschinell im "
        "gespeicherten Artikeltext gesucht; ist es dort nicht auffindbar, wird der Fall "
        "zurückgestellt statt gezeigt.,",
    ),
    Spalte(
        "Zum Artikel",
        30,
        "link",
        "Verweis auf die Originalquelle. Jede Einordnung lässt sich damit bis zum "
        "Ausgangstext prüfen.,",
    ),
    Spalte(
        "Ansprechpartner",
        24,
        "text",
        "Wird für jede Zeile dieser Liste ermittelt: zuerst aus dem Artikeltext, und wenn "
        "die Meldung niemanden nennt, von der Website des Unternehmens. "
        "Steht hinter dem Namen „Firmenwebsite, Stand …“, stammt er von dort — er gehört "
        "dann zur Firma, aber nicht unbedingt zu diesem Anlass. "
        "Steht hier „kein Name im Artikeltext“, hat auch die Website nichts hergegeben: "
        "keine auffindbare Seite, eine gesperrte Seite oder niemand namentlich genannt. "
        "„Firma nicht eindeutig zugeordnet“ heißt: Die Meldung nennt kein einzelnes "
        "Unternehmen, zu dem gesucht werden könnte — etwa bei einem Bericht über mehrere "
        "Firmen zugleich. "
        "Steht hinter dem Namen „genannt in einer Meldung vom …“, stammt er aus einer "
        "anderen, älteren Meldung zu derselben Firma — er passt dann zur Firma, aber nicht "
        "unbedingt zu diesem Anlass. "
        "Was Sie beim Anruf sagen müssen, steht im Blatt „Legende“.",
    ),
    Spalte(
        "Rolle",
        20,
        "text",
        "Die Funktionsbezeichnung, wörtlich so wie sie im Artikel steht.",
    ),
    Spalte(
        "Neu?",
        8,
        "mitte",
        "„ja“, wenn dieses Unternehmen zum ersten Mal in einem Bericht erscheint.",
    ),
    Spalte(
        "Vorsicht?",
        11,
        "mitte",
        "„ja“ markiert einen Fall, der Fingerspitzengefühl braucht — etwa eine laufende "
        "Insolvenz. Abschnitt 6 der Spezifikation verlangt diese Kennzeichnung für "
        "Krisenfälle.,",
    ),
    Spalte(
        "Ihre Entscheidung",
        20,
        "entscheidung",
        "Ihre Spalte. Auswahlmenü mit offen, in Arbeit, abgelehnt und zurückgestellt. "
        "Beim nächsten Lauf wandert eine Zeile mit „in Arbeit“ ins Blatt „In Arbeit“, "
        "eine abgelehnte ins Blatt „Aussortiert“, eine zurückgestellte ins Blatt „Unklar“. "
        "Einen Fall, den eine harte Regel ausgeschlossen hat, holen Sie im Blatt "
        "„Aussortiert“ über die Spalte „Zurückholen“ zurück.",
    ),
    Spalte(
        "Grund",
        22,
        "entscheidung",
        "Ihre Spalte, vor allem bei „abgelehnt“ und „zurückgestellt“. Auswahlmenü mit "
        "festen Gründen, etwa „zu klein“, „nur Formalie“ oder „bereits Kunde“. Erst feste "
        "Gründe lassen sich zählen: Wenn derselbe Grund immer wieder vorkommt, kann das "
        "Radar solche Fälle künftig selbst aussortieren. Was nicht in die Liste passt, "
        "gehört als „Sonstiges“ hierher und in Worten in „Ihre Notiz“.",
    ),
    Spalte(
        "Stand im Vertrieb",
        19,
        "vertrieb",
        "Ihre Spalte. Kontaktiert, Gespräch, Opportunity, gewonnen, verloren, "
        "abgeschlossen. „Abgeschlossen“ heißt: Der Fall ist abgehakt, ohne Auftrag und "
        "ohne Absage, etwa weil niemand geantwortet hat. Bei „gewonnen“, „verloren“ und "
        "„abgeschlossen“ wandert die Zeile beim nächsten Lauf ins Blatt „Archiv“. Diese "
        "Rückmeldungen sind die Grundlage, um die Gewichte später an echten Ergebnissen "
        "zu eichen.",
    ),
    Spalte(
        "Lead",
        16,
        "notiz",
        "Ihre Spalte, freier Text: Wer bei Leadership Choices den Fall verantwortet.",
    ),
    Spalte(
        "Nächster Schritt",
        30,
        "notiz",
        "Ihre Spalte, freier Text: Was als Nächstes zu tun ist, am besten mit Datum, "
        "etwa „Termin Januar vereinbaren“.",
    ),
    Spalte("Ihre Notiz", 30, "notiz", "Ihre Spalte, freier Text."),
    Spalte(
        "Verlauf",
        34,
        "lang",
        "Was Sie zu diesem Fall bisher eingetragen haben, mit Datum: Entscheidung, Stand im "
        "Vertrieb, Lead. Eine Anzeige, kein Eingabefeld — sie entsteht bei jedem Lauf aus "
        "der Datenbank neu.",
    ),
    # ------------------------------------------------------------------
    # Ab hier die Bewertungsdetails. Sie erklären den Rang und sind für
    # Rückfragen da — nicht für die tägliche Arbeit.
    Spalte(
        "Zielgruppe",
        26,
        "text",
        "Wie gut das Unternehmen zu den sechs Kriterien aus Abschnitt 8.2 passt, als Wort "
        "und mit der Zahl der tatsächlich im Artikel belegten Kriterien. Was der Artikel "
        "nicht hergibt, wird neutral gewertet — bei den meisten Kandidaten betrifft das "
        "die HR-Funktion und die Coaching-Offenheit, weil Presseartikel darüber selten "
        "berichten. Die genaue Gewichtung steht im Blatt „Legende“.",
    ),
    Spalte(
        "Signal",
        24,
        "text",
        "Wie viele der fünf Bestandteile einer Veränderungsbotschaft der Artikel trägt "
        "(Armenakis, Harris und Mossholder 1993): Diskrepanz, Angemessenheit, Zutrauen, "
        "Rückhalt der Spitze, persönlicher Nutzen. Fünf von fünf heisst: Die Führung hat "
        "ihren Anspruch vollständig ausgesprochen.",
    ),
    Spalte(
        "Erfüllte Merkmale", 32, "lang", "Welche der fünf Bestandteile im Einzelnen belegt sind."
    ),
    Spalte(
        "Verlauf der Firma",
        26,
        "text",
        "Wie oft dieses Unternehmen bereits inhaltlich bewertet wurde und über welchen "
        "Zeitraum. Aussortierte Meldungen zählen nicht mit. Steht hier ein Hinweis auf das "
        "Nachfolge-Fenster, hat dieselbe Firma innerhalb von 36 Monaten eine zweite "
        "Personalie gemeldet — nach der Forschung der stärkste Vorbote eines echten "
        "Umbaus.",
    ),
    Spalte(
        "Priorität",
        11,
        "prozent",
        "Der Rechenwert hinter dem Rang, zwischen 0 und 1. Er entsteht aus Zielgruppen-"
        "Passung, Signalstärke und Dringlichkeit, multipliziert mit dem Menschen-Bezug und "
        "zwei Verlaufsfaktoren. Die vollständige Rechnung mit allen Zahlen steht im Blatt "
        "„Legende“, dort auch ein Kandidat komplett nachgerechnet.",
    ),
    # Die Zuordnung zwischen dieser Mappe und der Datenbank (ADR-0028). Ohne sie
    # findet der nächste Lauf nicht wieder, in welche Zeile eine Eintragung
    # gehörte. Sie steht ganz hinten, weil sie für die tägliche Arbeit nichts
    # beiträgt — und sichtbar statt versteckt, weil eine Zuordnung, die niemand
    # nachsehen kann, im Fehlerfall nicht zu klären ist.
    #
    # Es ist die Nummer des FUNDES, nicht die der Bewertung: Der Fund bleibt,
    # die Bewertung entsteht bei jeder Prompt-Änderung neu.
    Spalte(
        "Fund-Nr.",
        10,
        "zahl",
        "Die Nummer, unter der dieser Fund in der Datenbank steht. Sie verbindet Ihre "
        "Eintragungen mit dem nächsten Bericht: Was Sie in „Ihre Entscheidung“, „Grund“, "
        "„Stand im Vertrieb“, „Lead“, „Nächster Schritt“ und „Ihre Notiz“ schreiben, steht "
        "nächste Woche wieder in derselben Zeile — auch wenn der Fall inzwischen in einem "
        "anderen Blatt steht. Sortieren und Filtern schadet nicht — die Nummer wandert mit "
        "ihrer Zeile. "
        "Bitte nicht ändern oder löschen: Ohne sie geht die Eintragung dieser Zeile beim "
        "nächsten Lauf verloren.",
    ),
)

# The last machine words a reader would otherwise meet. `fuehrungswechsel` and
# `ANBAHNUNG` are perfectly good keys inside the database and unacceptable in a
# document handed to a customer -- an unfamiliar all-caps token reads as an
# error message, not as a category.
ANLASS_KLARTEXT = {
    "fuehrungswechsel": "Führungswechsel",
    "fusion": "Fusion / Übernahme",
    "reorganisation": "Umbau / Reorganisation",
    "stellenanzeige": "Stellenausschreibung",
    "tarifvertrag": "Tarif- / Zukunftsvereinbarung",
    "direkt": "Kultur- oder Führungsprogramm",
    "sonstiges": "Sonstiger Anlass",
    "mehrdeutig": "Mehrere Anlässe",
    "unklar": "Anlass unklar",
    "unbekannt": "Anlass unklar",
}

# The nineteen industry values of the classify schema (specification V0.2,
# ADR-0024), named the way a reader filters by them. Short on purpose: the
# column is a filter, and a filter list with sentence-long entries is unusable.
BRANCHE_KLARTEXT = {
    "automotive": "Automotive",
    "maschinenbau_industrie": "Maschinen- und Anlagenbau",
    "chemie_pharma_medizintechnik": "Chemie, Pharma, Medizintechnik",
    "druck_papier": "Druck und Papier",
    "sonstige_produktion": "Sonstige Produktion",
    "energie_versorgung": "Energie und Versorgung",
    "bau_infrastruktur": "Bau und Infrastruktur",
    "handel": "Handel",
    "verkehr_logistik": "Verkehr und Logistik",
    "gastgewerbe": "Gastgewerbe",
    "it_telekommunikation": "IT und Telekommunikation",
    "finanz_versicherung": "Finanzen und Versicherung",
    "professional_services": "Beratung und freie Berufe",
    "arbeitnehmerueberlassung_facility": "Personal- und Facility-Dienste",
    "gesundheit_sozial": "Gesundheit und Soziales",
    "oeffentlich_bildung": "Öffentlich und Bildung",
    "landwirtschaft_rohstoffe": "Landwirtschaft und Rohstoffe",
    "sonstige_dienstleistung": "Sonstige Dienstleistung",
    "unbekannt": "nicht erkennbar",
}

KATEGORIE_KLARTEXT = {
    # "keine" is a literal value in the database, not a missing one -- it means
    # the classification ran and assigned no category. Without this entry it
    # reached the sheet verbatim as: Art des Signals: „keine" wurde zu ...
    "keine": "kein Szenario erkennbar",
    "ANBAHNUNG": "Transformation anstehend",
    "ERFOLG": "Transformation abgeschlossen",
    "KRISE": "Transformation gescheitert / Krise",
}


def klartext(wert: str | None, tabelle: dict[str, str]) -> str:
    """Translate a machine key, and pass anything unknown through unchanged.

    Passing through rather than blanking: an untranslated value is visible and
    fixable, a blanked one is a silent hole in the sheet.
    """
    if not wert:
        return ""
    return tabelle.get(wert, wert)


# Which verdict gets which fill. Keyed on the plain-language text the reader
# sees, so this table and the sheet can never drift apart.
# Das Szenario steuert, WANN man anruft — deshalb eine eigene Skala.
PHASE_FARBE = {
    "Transformation anstehend": GRUEN,
    "Transformation gescheitert / Krise": GELB,
    "Transformation abgeschlossen": GRAU,
    "kein Szenario erkennbar": WEISS,
}

URTEIL_FARBE = {
    "Passt zum Kriterium": GRUEN,
    "Von Hand freigegeben": GRUEN,
    "Unklar - bitte selbst ansehen": GELB,
    # ADR-0025: an occasion without a culture claim is its own tier, not the
    # bottom of the pile. Blue rather than a second shade of grey, so the eye
    # separates "worth a look" from "filed away" at a glance.
    "Anlass, Kulturbeleg fehlt": BLAU_HELL,
    "Ereignis ohne Menschen-Bezug": GRAU,
}


def _als_link(zelle: Any) -> None:
    """Turn a safe HTTP(S) value into a clickable link labelled in German.

    Takes `Any` for the same reason report.py does: openpyxl's type stubs
    return a union that includes MergedCell, whose `value` is read-only, and
    the checker cannot see that this cell is never a merged one.
    """
    if isinstance(zelle.value, str) and zelle.value.startswith(("http://", "https://")):
        zelle.hyperlink = zelle.value
        zelle.value = "Artikel öffnen"
        zelle.font = Font(name=SCHRIFT, size=10, color=LINK, underline="single")


def _sicher(wert: Any) -> Any:
    """Make untrusted text safe to put in a cell — two different dangers.

    Formula injection is the known one. The second was found on 09.08.2026:
    feed titles carrying a literal BEL (0x07), which openpyxl refuses outright
    with IllegalCharacterError. `collect` now strips those at the point of
    entry, but rows written before that fix are still in the database, and a
    report that crashes on old data is no better than one that crashes on new.
    """
    if not isinstance(wert, str):
        return wert
    bereinigt = ILLEGAL_CHARACTERS_RE.sub("", wert)
    if bereinigt.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + bereinigt
    return bereinigt


def _titelzeile(ws: Worksheet, text: str, *, spalten: int, zeile: int = 1) -> None:
    """The one sentence every sheet opens with."""
    ws.cell(zeile, 1, text)
    ws.merge_cells(start_row=zeile, start_column=1, end_row=zeile, end_column=max(2, spalten))
    zelle = ws.cell(zeile, 1)
    zelle.font = Font(name=SCHRIFT, size=11, italic=True, color=GRAU_TEXT)
    zelle.alignment = Alignment(vertical="center", wrap_text=True)
    ws.row_dimensions[zeile].height = 30


def _warnbanner(ws: Worksheet, text: str, spalten: int) -> None:
    ws.cell(1, 1, _sicher(text))
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(2, spalten))
    zelle = ws.cell(1, 1)
    zelle.fill = PatternFill("solid", fgColor="C00000")
    zelle.font = Font(name=SCHRIFT, size=12, bold=True, color=WEISS)
    zelle.alignment = Alignment(vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 34


def _kopfzeile_formatieren(ws: Worksheet, zeile: int, spalten: int) -> None:
    for spalte in range(1, spalten + 1):
        zelle = ws.cell(zeile, spalte)
        zelle.fill = PatternFill("solid", fgColor=BLAU_DUNKEL)
        zelle.font = Font(name=SCHRIFT, size=10, bold=True, color=WEISS)
        zelle.alignment = Alignment(vertical="center", wrap_text=True, horizontal="left")
        zelle.border = RAHMEN
    ws.row_dimensions[zeile].height = 32


def _seiteneinrichtung(ws: Worksheet, *, tab_farbe: str) -> None:
    ws.sheet_properties.tabColor = tab_farbe
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)


# ------------------------------------------------------------------ Übersicht


# Beide Marken für den Kopf der Arbeitsmappe. Ausserhalb des Repos, weil das
# Kundenlogo fremdes Markenzeichen ist und hier nichts zu suchen hat.
# Bereits auf Zielhöhe gerechnete Fassungen. openpyxl schreibt zwar die in
# `add_image` gesetzten Maße in die Datei, Excel zeigt sie aber teils in
# Originalgröße — ein 1024er Logo mitten auf der Titelseite. Vorab verkleinerte
# Dateien vermeiden das Problem, statt es zu umgehen.
# Im Projekt, nicht im Benutzerordner: Ein Pfad unter `Path.home()` existiert
# nur auf dem Rechner, auf dem er entstanden ist. Beim Betreiber zeigte er ins
# Leere -- ohne Fehler, aber ohne Logos, und niemand haette gewusst warum.
# Fehlt der Ordner, bleibt die Mappe schlicht ohne Logo (siehe unten).
_LOGO_VERZEICHNIS = Path(__file__).resolve().parent.parent / "assets" / "logo"
_LOGO_PFADE: tuple[Path, Path] = (
    _LOGO_VERZEICHNIS / "logo-hds-klein.png",
    _LOGO_VERZEICHNIS / "logo-lc-klein.png",
)


def _logos_einsetzen(ws: Worksheet) -> None:
    """Both logos into the top right of the front page, side by side.

    Silent when a file is missing: a workbook without a logo is a cosmetic
    shortfall, a report run that dies over one is a real outage. Excel needs
    raster images -- the vector version used in the PDF cannot go here, so a
    six-times upscaled PNG carries the customer's mark.

    Sizes are set in pixels because openpyxl measures that way; at the anchor
    used here the two marks end up roughly the same visual height.
    """
    try:
        from openpyxl.drawing.image import Image as ExcelBild
    except ImportError:  # pragma: no cover - Pillow fehlt
        return
    hds_pfad, lc_pfad = _LOGO_PFADE
    for pfad, anker, hoehe in ((hds_pfad, "D2", 52), (lc_pfad, "E2", 22)):
        if not pfad.exists():
            continue
        try:
            bild = ExcelBild(str(pfad))
        except Exception:  # pragma: no cover - defektes Bild darf den Lauf nicht kosten
            continue
        verhaeltnis = bild.width / bild.height if bild.height else 1
        bild.height = hoehe
        bild.width = int(hoehe * verhaeltnis)
        ws.add_image(bild, anker)


def schreibe_uebersicht(
    ws: Worksheet,
    *,
    heute: date,
    run_id: int,
    zeitraum: str,
    anzahl_kandidaten: int,
    anzahl_passend: int,
    anzahl_neu: int,
    anzahl_aussortiert: int,
    anzahl_unklar: int,
    anzahl_ohne_anlass: int,
    geeicht: bool,
    teilergebnis: bool,
    erste_datenzeile: int,
    offene_einheiten: int = 0,
    funde_gesamt: int = 0,
    anzahl_in_arbeit: int = 0,
    anzahl_archiv: int = 0,
    entscheidungszaehler: Sequence[tuple[str, int]] = (),
) -> None:
    """The front page: what this is, what to do, and four live numbers.

    The four figures use SUBTOTAL over the candidate sheet rather than the
    Python counts, so they follow the reader's own filter. A static number here
    would contradict the sheet the moment anyone filtered it, and a contradicted
    number destroys trust in every other number on the page.
    """
    _seiteneinrichtung(ws, tab_farbe=BLAU_DUNKEL)
    ws.column_dimensions["A"].width = 4
    for buchstabe, breite in (("B", 30), ("C", 30), ("D", 30), ("E", 30)):
        ws.column_dimensions[buchstabe].width = breite
    ws.sheet_view.showGridLines = False

    _logos_einsetzen(ws)

    ws.cell(2, 2, "Transformations-Radar")
    ws.cell(2, 2).font = Font(name=SCHRIFT, size=22, bold=True, color=BLAU_DUNKEL)
    ws.cell(3, 2, f"Wochenbericht vom {heute.strftime('%d.%m.%Y')}   ·   Lauf {run_id}")
    ws.cell(3, 2).font = Font(name=SCHRIFT, size=11, color=GRAU_TEXT)
    ws.row_dimensions[2].height = 30

    if teilergebnis:
        # State the size of the gap, do not just announce that one exists.
        # Before 12.08.2026 this line always read "Dieser Lauf war
        # unvollständig. Die Liste kann Lücken haben." -- identical wording
        # whether a whole stage had collapsed or a single article out of 2.900
        # had come back with a malformed model answer. The reader cannot act on
        # a warning whose size is hidden, and a banner that cries wolf over
        # 0,03 percent teaches people to ignore it on the day it matters.
        if offene_einheiten and funde_gesamt:
            hinweis = (
                f"Hinweis: {offene_einheiten} von {funde_gesamt:,} Meldungen konnten nicht "
                "bewertet werden und fehlen in der Liste. Alle übrigen sind vollständig "
                "verarbeitet."
            ).replace(",", ".")
        elif offene_einheiten:
            hinweis = (
                f"Hinweis: {offene_einheiten} Meldungen konnten nicht bewertet werden und "
                "fehlen in der Liste."
            )
        else:
            hinweis = "ACHTUNG: Dieser Lauf war unvollständig. Die Liste kann Lücken haben."
        ws.cell(4, 2, hinweis)
        # Amber for a countable gap, red only for an unquantified one.
        farbe = "B8860B" if offene_einheiten else "C00000"
        ws.cell(4, 2).font = Font(name=SCHRIFT, size=11, bold=True, color=farbe)

    # -- Kennzahl-Kacheln
    #
    # Two details that were wrong in the first draft and cost a real workbook,
    # so they are named here rather than left to be rediscovered:
    #
    # 1. The argument separator is a COMMA. Excel *shows* German users a
    #    semicolon, but the stored XML always uses commas, and openpyxl writes
    #    this string verbatim -- a semicolon produces a formula Excel rejects.
    # 2. The first data row is passed in, never assumed. On a partial run a
    #    warning banner shifts every row down by one, and a hard-coded 3
    #    counted the header row itself as a candidate.
    # 3. A range needs the column letter on BOTH ends. `D4:5000` looks
    #    plausible in a diff and is not a range at all -- caught only because
    #    the generated file was read back and the string inspected.
    # 4. The column is looked up by its HEADER, never written as a letter.
    #    Hard-coded letters were used here until 25.08.2026 and had silently
    #    drifted: the sheet was reordered on 12.08.2026, the letters were not,
    #    and three of the four live tiles pointed at columns whose values they
    #    could never match -- "Kriterium belegt" counted "Passt zum Kriterium"
    #    in the column that used to be "Person gesucht?" and therefore always
    #    showed 0. Nothing
    #    failed, because a COUNTIF that matches nothing is a valid formula.
    def bereich(kopf: str) -> str:
        spalte = _spalte(kopf)
        return f"Kandidaten!{spalte}{erste_datenzeile}:{spalte}5000"

    # ADR-0025 splits what used to be one green tile. The old formula counted
    # everything that was NOT "ohne Menschen-Bezug" as "passend zum Kriterium",
    # which was already a stretch (it swept the "unklar" cases in) and would
    # now be plainly wrong: the new middle tier is a lead precisely BECAUSE the
    # criterion is not evidenced. Two tiles state the two numbers separately
    # instead of one tile blurring them.
    kacheln = (
        # Counted over "Rang": it carries a number in every data row, so the
        # count is the row count. A column that can be empty would quietly
        # under-report the size of the list.
        ("Kandidaten in der Liste", f"=SUBTOTAL(103,{bereich('Rang')})", BLAU_HELL),
        (
            "Kriterium belegt",
            f'=COUNTIF({bereich("Bewertung")},"Passt zum Kriterium")'
            f'+COUNTIF({bereich("Bewertung")},"Von Hand freigegeben")',
            GRUEN,
        ),
        (
            "Anlass, Beleg fehlt",
            f'=COUNTIF({bereich("Bewertung")},"Anlass, Kulturbeleg fehlt")',
            BLAU_HELL,
        ),
        ("neu seit dem letzten Bericht", f'=COUNTIF({bereich("Neu?")},"ja")', GELB),
        ("aussortiert und nachlesbar", str(anzahl_aussortiert + anzahl_unklar), GRAU),
        # Findings judged with neither an occasion nor a culture claim are not
        # rows anyone can act on -- there is no event and no one to call. They
        # stay in the database, but they would bury the real leads in the work
        # list, so they are counted here instead of listed there.
        ("geprüft, kein Anlass erkennbar", str(anzahl_ohne_anlass), GRAU),
    )

    def kachelzeile(kopfzeile: int, werte: Sequence[tuple[str, str, str]]) -> None:
        for versatz, (beschriftung, wert, farbe) in enumerate(werte):
            spalte = 2 + versatz
            kopf = ws.cell(kopfzeile, spalte, beschriftung)
            kopf.font = Font(name=SCHRIFT, size=10, color=GRAU_TEXT)
            kopf.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            kopf.fill = PatternFill("solid", fgColor=farbe)
            kopf.border = RAHMEN
            zahl = ws.cell(kopfzeile + 1, spalte, wert if wert.startswith("=") else int(wert))
            zahl.font = Font(name=SCHRIFT, size=28, bold=True, color=BLAU_DUNKEL)
            zahl.alignment = Alignment(horizontal="center", vertical="center")
            zahl.fill = PatternFill("solid", fgColor=farbe)
            zahl.border = RAHMEN
        ws.row_dimensions[kopfzeile].height = 32
        ws.row_dimensions[kopfzeile + 1].height = 46

    kachelzeile(6, kacheln)

    # Nur die erste Kachel zählt über SUBTOTAL und folgt damit dem Filter; die
    # übrigen zählen über COUNTIF und tun es nicht. Der Satz sagt jetzt, was
    # zutrifft, statt es für drei Zahlen zu behaupten.
    ws.cell(8, 2, "Die erste Zahl folgt Ihrem Filter im Blatt „Kandidaten“.")
    ws.cell(8, 2).font = Font(name=SCHRIFT, size=9, italic=True, color=GRAU_TEXT)

    # Second row: the state of the work rather than of this week's search
    # (ADR-0039). How many cases are being worked on, how many are closed,
    # and how the reader has decided so far, counted per case over all runs.
    arbeitsstand: list[tuple[str, str, str]] = [
        ("in Arbeit", str(anzahl_in_arbeit), GRUEN),
        ("im Archiv", str(anzahl_archiv), GRAU),
    ]
    arbeitsstand += [(f"bisher {name}", str(zahl), GRAU) for name, zahl in entscheidungszaehler]
    kachelzeile(10, arbeitsstand)
    ws.cell(12, 2, "Die Entscheidungen zählen jeden Fall einmal, mit seiner letzten Entscheidung.")
    ws.cell(12, 2).font = Font(name=SCHRIFT, size=9, italic=True, color=GRAU_TEXT)

    # -- Was ist das?
    abschnitte: list[tuple[str, list[str]]] = [
        (
            "Was ist das hier?",
            [
                "Diese Datei ist das Ergebnis eines wöchentlichen Suchlaufs durch frei "
                "zugängliche Wirtschafts- und Fachmedien.",
                "Gesucht werden Unternehmen, bei denen gerade etwas passiert, das einen "
                "Bedarf an Führungs- und Organisationsentwicklung auslösen kann: ein "
                "Wechsel an der Spitze, eine Fusion, ein Umbau, eine Kulturinitiative.",
                "Jeder Eintrag ist von einer KI gelesen und begründet worden. Nichts davon "
                "ist eine Empfehlung — es sind Hinweise, über die ein Mensch entscheidet.",
            ],
        ),
        (
            "So arbeiten Sie damit",
            [
                "1. Gehen Sie ins Blatt „Kandidaten“. Es ist nach Priorität sortiert — oben "
                "steht, was am ehesten lohnt.",
                "2. Lesen Sie die Spalte „Warum dieser Kandidat?“ und den „Gesprächsaufhänger“. "
                "Über „Zum Artikel“ kommen Sie zur Originalquelle.",
                "3. Tragen Sie in „Ihre Entscheidung“ ein, wie Sie mit dem Fall umgehen. "
                "Die Spalte hat ein Auswahlmenü.",
                "4. Beim nächsten Lauf wandert jeder Fall an seinen Platz: freigegebene ins "
                "Blatt „In Arbeit“, abgelehnte nach „Aussortiert“. Im Blatt „In Arbeit“ "
                "tragen Sie „Lead“, „Nächster Schritt“ und den „Stand im Vertrieb“ ein.",
                "5. Steht der Vertrieb auf gewonnen, verloren oder abgeschlossen, wandert der "
                "Fall ins „Archiv“. So bleibt „In Arbeit“ kurz.",
                "6. Im Blatt „Aussortiert“ holen Sie einen Fall zurück, indem Sie in der "
                "Spalte „Zurückholen“ „ja“ eintragen.",
            ],
        ),
        (
            "Was die Farben bedeuten",
            [
                "Grün in der Spalte „Bewertung“: Das Unternehmen zeigt erkennbar den Willen, "
                "neben Zahlen auch Führung, Zusammenarbeit und Mitarbeitererleben zu "
                "verbessern. Das ist das gesuchte Signal.",
                "Gelb: Die Bewertung war sich nicht sicher. Hier lohnt Ihr Blick am meisten.",
                "Blau: Es ist nachweislich etwas passiert — ein Wechsel an der Spitze, eine "
                "Fusion, ein Umbau —, aber die Quelle sagt nichts darüber, ob dabei auch "
                "Führung und Zusammenarbeit gemeint sind. Der Anlass ist echt, der Beleg für "
                "unser Kriterium fehlt. Diese Fälle stehen bewusst in der Liste: Oft steht der "
                "Kulturteil einfach nicht in der Meldung, sondern zeigt sich erst im Gespräch.",
                "Grau: Es ist etwas passiert, aber ohne erkennbaren Bezug zu den Menschen im "
                "Unternehmen. Bleibt zur Beobachtung in der Liste, ganz unten.",
                "Die Farbskala in der Spalte „Priorität“ geht von Rot (niedrig) über Gelb bis "
                "Grün (hoch).",
            ],
        ),
        (
            "Was diese Datei NICHT ist",
            [
                "Keine Rechtsfreigabe für einen Anruf. Für einen Werbeanruf im B2B-Bereich "
                "gilt § 7 Absatz 2 Nummer 1 UWG — die Einzelfallprüfung bleibt bei Ihnen.",
                "Keine vollständige Marktübersicht. Es werden nur frei zugängliche Quellen "
                "ausgewertet, keine kostenpflichtigen Datenbanken.",
                "Kein fertiger Abschluss. Die Liste ersetzt keine Vertriebsarbeit, sie spart "
                "die Suche davor.",
            ],
        ),
    ]

    zeile = 14
    for titel, saetze in abschnitte:
        ws.cell(zeile, 2, titel)
        ws.cell(zeile, 2).font = Font(name=SCHRIFT, size=13, bold=True, color=BLAU_MITTEL)
        ws.row_dimensions[zeile].height = 26
        zeile += 1
        for satz in saetze:
            ws.cell(zeile, 2, satz)
            ws.merge_cells(start_row=zeile, start_column=2, end_row=zeile, end_column=5)
            ws.cell(zeile, 2).font = Font(name=SCHRIFT, size=10)
            ws.cell(zeile, 2).alignment = Alignment(vertical="top", wrap_text=True)
            ws.row_dimensions[zeile].height = 30
            zeile += 1
        zeile += 1

    if not geeicht:
        ws.cell(zeile, 2, "Hinweis zur Priorität")
        ws.cell(zeile, 2).font = Font(name=SCHRIFT, size=13, bold=True, color="BF9000")
        zeile += 1
        ws.cell(
            zeile,
            2,
            "Die Priorität ist eine Rechnung aus Zielgruppen-Passung, Sicherheit der "
            "Bewertung, Frische der Meldung und Menschen-Bezug. Die Gewichte dieser vier "
            "Teile sind gesetzt, nicht an echten Vertriebs-Ergebnissen geeicht. Die "
            "Reihenfolge ist deshalb ein Vorschlag, keine Messung. Sobald 30 bis 50 Fälle "
            "rückgemeldet sind, lässt sie sich nachziehen.",
        )
        ws.merge_cells(start_row=zeile, start_column=2, end_row=zeile, end_column=5)
        ws.cell(zeile, 2).font = Font(name=SCHRIFT, size=10)
        ws.cell(zeile, 2).alignment = Alignment(vertical="top", wrap_text=True)
        ws.row_dimensions[zeile].height = 62
        zeile += 2

    ws.cell(zeile, 2, f"Ausgewerteter Zeitraum: {zeitraum}")
    ws.cell(zeile, 2).font = Font(name=SCHRIFT, size=9, color=GRAU_TEXT)
    ws.cell(zeile + 1, 2, "Erstellt von Hoffmann Digital Solutions für Leadership Choices.")
    ws.cell(zeile + 1, 2).font = Font(name=SCHRIFT, size=9, color=GRAU_TEXT)


# ------------------------------------------------------------------ Kandidaten


def schreibe_kandidaten(
    ws: Worksheet,
    zeilen: list[tuple[Any, ...]],
    *,
    teilergebnis: bool,
    gruende: list[str] | None = None,
    hinweis: str | None = None,
    tab_farbe: str = BLAU_MITTEL,
) -> None:
    """A working sheet. Filterable, frozen, colour-scaled, with drop-downs.

    Writes "Kandidaten", "In Arbeit" and "Archiv" alike (ADR-0039): the same
    columns on all three, so an entry can be made wherever the case stands and
    the next run reads it back from any of them.

    `zeilen` must already be in KANDIDATEN_SPALTEN order — this function does
    no reordering, so a caller that gets it wrong produces a visibly wrong
    sheet rather than a subtly wrong one.
    """
    spaltenzahl = len(KANDIDATEN_SPALTEN)
    _seiteneinrichtung(ws, tab_farbe=tab_farbe)

    if teilergebnis:
        _warnbanner(
            ws,
            "TEILERGEBNIS – mindestens ein Teil des Laufs war nicht vollständig. "
            "Es können Kandidaten fehlen. Was jetzt zu tun ist, steht im Blatt "
            "„Technik“ in der Zeile „Was ist jetzt zu tun?“.",
            spaltenzahl,
        )
        hinweiszeile, kopfzeile = 2, 3
    else:
        hinweiszeile, kopfzeile = 1, 2

    _titelzeile(
        ws,
        hinweis
        or "Neue Fälle, sortiert nach Priorität — oben steht, was am ehesten lohnt. Jede "
        "Spalte lässt sich über den Pfeil im Spaltenkopf filtern. Die farbigen Spalten ab "
        "„Ihre Entscheidung“ sind für Sie da.",
        spalten=spaltenzahl,
        zeile=hinweiszeile,
    )

    for index, spalte in enumerate(KANDIDATEN_SPALTEN, start=1):
        zelle = ws.cell(kopfzeile, index, spalte.kopf)
        ws.column_dimensions[get_column_letter(index)].width = spalte.breite
        # Die Erklärung hängt am Spaltenkopf und erscheint beim Überfahren mit
        # der Maus. Sie kostet keine Zeile Platz und ist trotzdem immer da —
        # anders als ein Hinweis am Blattanfang, den man wegscrollt. Dieselben
        # Texte stehen zusätzlich im Blatt „Legende“ zum Nachlesen und Drucken.
        if spalte.erklaerung:
            notiz = Comment(f"{spalte.kopf}\n\n{spalte.erklaerung}", "Transformations-Radar")
            notiz.width = 400
            notiz.height = max(120, 22 * (len(spalte.erklaerung) // 55 + 1))
            zelle.comment = notiz
    _kopfzeile_formatieren(ws, kopfzeile, spaltenzahl)

    for zeile in zeilen:
        ws.append(tuple(_sicher(wert) for wert in zeile))

    erste = kopfzeile + 1
    letzte = ws.max_row
    _formatiere_datenzeilen(ws, erste, letzte)

    # Filter and freeze always cover the header, even on an empty result: an
    # empty sheet that still behaves like a table reads as "nothing found",
    # while one without a header row reads as "something broke".
    ws.auto_filter.ref = f"A{kopfzeile}:{get_column_letter(spaltenzahl)}{max(letzte, kopfzeile)}"
    ws.freeze_panes = f"C{erste}"

    if letzte >= erste:
        _bedingte_formate(ws, erste, letzte)
        _auswahlmenues(ws, erste, letzte, gruende or [])


def _formatiere_datenzeilen(ws: Worksheet, erste: int, letzte: int) -> None:
    stil_von_spalte = {i: s.stil for i, s in enumerate(KANDIDATEN_SPALTEN, start=1)}
    for zeile in range(erste, letzte + 1):
        ws.row_dimensions[zeile].height = 58
        for spalte, stil in stil_von_spalte.items():
            zelle = ws.cell(zeile, spalte)
            zelle.border = RAHMEN
            zelle.font = Font(name=SCHRIFT, size=10)
            if stil == "lang":
                zelle.alignment = Alignment(vertical="top", wrap_text=True)
            elif stil in {"mitte", "zahl"}:
                zelle.alignment = Alignment(vertical="center", horizontal="center")
            elif stil == "prozent":
                zelle.alignment = Alignment(vertical="center", horizontal="center")
                zelle.number_format = "0 %"
            elif stil == "urteil":
                zelle.alignment = Alignment(vertical="center", wrap_text=True)
                zelle.font = Font(name=SCHRIFT, size=10, bold=True)
                farbe = URTEIL_FARBE.get(str(zelle.value or ""))
                if farbe:
                    zelle.fill = PatternFill("solid", fgColor=farbe)
            elif stil == "phase":
                # Eigene Farbgebung, weil die Phase eine ANDERE Frage beantwortet
                # als die Bewertung: nicht "ist der Kulturanspruch belegt", sondern
                # "kommt der Bedarf, läuft er, oder ist er durch". Für die
                # Entscheidung, wen man heute anruft, ist das die wichtigere.
                zelle.alignment = Alignment(vertical="center", wrap_text=True)
                zelle.font = Font(name=SCHRIFT, size=10, bold=True)
                farbe = PHASE_FARBE.get(str(zelle.value or ""))
                if farbe:
                    zelle.fill = PatternFill("solid", fgColor=farbe)
            elif stil == "link":
                zelle.alignment = Alignment(vertical="center", wrap_text=True)
                _als_link(zelle)
            elif stil in {"entscheidung", "vertrieb", "notiz"}:
                zelle.alignment = Alignment(vertical="center", wrap_text=True)
                zelle.fill = PatternFill("solid", fgColor=GELB if stil == "notiz" else BLAU_HELL)
            else:
                zelle.alignment = Alignment(vertical="center", wrap_text=True)


def _bedingte_formate(ws: Worksheet, erste: int, letzte: int) -> None:
    """A colour scale on priority, and a red flag on the sensitive column.

    ColorScaleRule rather than a per-cell fill computed in Python: the scale
    re-evaluates in Excel, so it still reads correctly after the user sorts or
    filters — a baked-in fill would stay attached to the wrong rows.
    """
    prioritaet = _spalte("Priorität")
    ws.conditional_formatting.add(
        f"{prioritaet}{erste}:{prioritaet}{letzte}",
        ColorScaleRule(
            start_type="min",
            start_color="F8696B",
            mid_type="percentile",
            mid_value=50,
            mid_color="FFEB84",
            end_type="max",
            end_color="63BE7B",
        ),
    )
    vorsicht = _spalte("Vorsicht?")
    for zeile in range(erste, letzte + 1):
        zelle = ws[f"{vorsicht}{zeile}"]
        if str(zelle.value).strip().lower() == "ja":
            zelle.fill = PatternFill("solid", fgColor=ROT)
            zelle.font = Font(name=SCHRIFT, size=10, bold=True, color="990000")


def _auswahlmenues(ws: Worksheet, erste: int, letzte: int, gruende: list[str]) -> None:
    """Drop-downs on the columns a human owns.

    `showErrorMessage=False` on purpose: a hard block would stop someone from
    pasting a whole column of decisions, and the CLI (`scanner entscheiden`)
    remains the authoritative path anyway. The list is guidance, not a lock.
    The reasons come from config (ADR-0036) and are handed in by the caller,
    so this module stays free of configuration reads.
    """
    menues: list[tuple[str, list[str]]] = [
        ("Ihre Entscheidung", ENTSCHEIDUNGEN),
        ("Stand im Vertrieb", VERTRIEBSSTAENDE),
    ]
    if gruende:
        menues.append(("Grund", gruende))
    for kopf, werte in menues:
        pruefung = DataValidation(
            type="list",
            formula1='"' + ",".join(w for w in werte if w) + '"',
            allow_blank=True,
            showErrorMessage=False,
        )
        ws.add_data_validation(pruefung)
        spalte = _spalte(kopf)
        pruefung.add(f"{spalte}{erste}:{spalte}{letzte}")


def _spalte(kopf: str) -> str:
    """Column letter by header text — never a hard-coded letter.

    Adding one column used to shift every later one and silently move the
    formatting onto the wrong cells; looking the position up by name makes that
    class of error impossible.
    """
    for index, spalte in enumerate(KANDIDATEN_SPALTEN, start=1):
        if spalte.kopf == kopf:
            return get_column_letter(index)
    raise KeyError(f"Unbekannte Kandidatenspalte: {kopf}")


# ------------------------------------------------------------- weitere Blätter


def schreibe_liste(
    ws: Worksheet,
    *,
    einleitung: str,
    kopfzeilen: list[str],
    zeilen: list[tuple[Any, ...]],
    breiten: list[int],
    tab_farbe: str,
    link_spalte: int | None = None,
    eingabe_spalten: Sequence[int] = (),
) -> None:
    """A plain, filterable list sheet with the same look as the main one.

    `eingabe_spalten` are columns the reader writes into: shaded like the
    reader's columns on the work sheets, with a "ja" drop-down.
    """
    _seiteneinrichtung(ws, tab_farbe=tab_farbe)
    _titelzeile(ws, einleitung, spalten=len(kopfzeilen))
    for index, (kopf, breite) in enumerate(zip(kopfzeilen, breiten, strict=True), start=1):
        ws.cell(2, index, kopf)
        ws.column_dimensions[get_column_letter(index)].width = breite
    _kopfzeile_formatieren(ws, 2, len(kopfzeilen))

    for zeile in zeilen:
        ws.append(tuple(_sicher(wert) for wert in zeile))

    for zeile in range(3, ws.max_row + 1):
        ws.row_dimensions[zeile].height = 44
        for spalte in range(1, len(kopfzeilen) + 1):
            zelle = ws.cell(zeile, spalte)
            zelle.border = RAHMEN
            zelle.font = Font(name=SCHRIFT, size=10)
            zelle.alignment = Alignment(vertical="top", wrap_text=True)
        if link_spalte is not None:
            _als_link(ws.cell(zeile, link_spalte))
        for spalte in eingabe_spalten:
            ws.cell(zeile, spalte).fill = PatternFill("solid", fgColor=BLAU_HELL)
            ws.cell(zeile, spalte).alignment = Alignment(vertical="center", horizontal="center")

    if eingabe_spalten and ws.max_row >= 3:
        pruefung = DataValidation(
            type="list", formula1='"ja"', allow_blank=True, showErrorMessage=False
        )
        ws.add_data_validation(pruefung)
        for spalte in eingabe_spalten:
            buchstabe = get_column_letter(spalte)
            pruefung.add(f"{buchstabe}3:{buchstabe}{ws.max_row}")

    ws.auto_filter.ref = f"A2:{get_column_letter(len(kopfzeilen))}{max(ws.max_row, 2)}"
    ws.freeze_panes = "A3"


__all__ = [
    "ANLASS_KLARTEXT",
    "BRANCHE_KLARTEXT",
    "ENTSCHEIDUNGEN",
    "ENTSCHEIDUNG_KLARTEXT",
    "KATEGORIE_KLARTEXT",
    "KANDIDATEN_SPALTEN",
    "URTEIL_FARBE",
    "VERTRIEBSSTAENDE",
    "klartext",
    "schreibe_kandidaten",
    "schreibe_legende",
    "schreibe_technik",
    "schreibe_liste",
    "schreibe_uebersicht",
]


def schreibe_technik(
    ws: Worksheet,
    *,
    einleitung: str,
    abschnitte: list[tuple[str, list[tuple[str, Any, str]]]],
    warnung: str | None = None,
) -> None:
    """The technical sheet, grouped and explained instead of listed flat.

    The previous version was 24 label/value pairs in one run, mixing run
    facts, source counts, costs, model ids and prompt checksums with no
    separation and no explanation -- unreadable in practice, and therefore
    unread.

    Two changes carry the fix. Headed sections tell a reader which numbers
    belong together, and a third column says in one sentence what each figure
    means -- a number nobody can interpret is decoration, not information.
    """
    _seiteneinrichtung(ws, tab_farbe=BLAU_DUNKEL)
    ws.column_dimensions["A"].width = 42
    ws.column_dimensions["B"].width = 46
    ws.column_dimensions["C"].width = 78
    ws.sheet_view.showGridLines = False

    zeile = 1
    if warnung:
        _warnbanner(ws, warnung, 3)
        zeile = 2

    _titelzeile(ws, einleitung, spalten=3, zeile=zeile)
    zeile += 2

    for titel, eintraege in abschnitte:
        ws.cell(zeile, 1, titel)
        ws.merge_cells(start_row=zeile, start_column=1, end_row=zeile, end_column=3)
        kopf = ws.cell(zeile, 1)
        kopf.font = Font(name=SCHRIFT, size=12, bold=True, color=WEISS)
        kopf.fill = PatternFill("solid", fgColor=BLAU_MITTEL)
        kopf.alignment = Alignment(vertical="center", indent=1)
        ws.row_dimensions[zeile].height = 26
        zeile += 1

        for feld, wert, erklaerung in eintraege:
            ws.cell(zeile, 1, _sicher(feld)).font = Font(name=SCHRIFT, size=10, bold=True)
            ws.cell(zeile, 1).fill = PatternFill("solid", fgColor=BLAU_HELL)
            ws.cell(zeile, 2, _sicher(wert)).font = Font(name=SCHRIFT, size=10)
            ws.cell(zeile, 3, _sicher(erklaerung)).font = Font(
                name=SCHRIFT, size=9, color=GRAU_TEXT
            )
            for spalte in range(1, 4):
                ws.cell(zeile, spalte).alignment = Alignment(vertical="top", wrap_text=True)
                ws.cell(zeile, spalte).border = RAHMEN
            ws.row_dimensions[zeile].height = 34
            zeile += 1
        zeile += 1


def schreibe_legende(
    ws: Worksheet,
    *,
    formel_zeilen: list[tuple[str, str]],
    wertetabellen: list[tuple[str, list[tuple[str, str]]]] | None = None,
    beispiel: list[tuple[str, str]] | None = None,
    kontakt_abschnitte: list[tuple[str, list[tuple[str, str]]]] | None = None,
) -> None:
    """Every column explained on one printable sheet.

    Duplicates the cell comments on purpose. A comment is there when you hover
    over the right cell; this sheet is there when you are sitting in a meeting
    being asked "and what does that number mean". Both come from the same
    `KANDIDATEN_SPALTEN` definitions, so they cannot drift apart.
    """
    _seiteneinrichtung(ws, tab_farbe=GRAU_TEXT)
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 3
    ws.column_dimensions["B"].width = 26
    ws.column_dimensions["C"].width = 104

    ws.cell(2, 2, "Was in welcher Spalte steht")
    ws.cell(2, 2).font = Font(name=SCHRIFT, size=18, bold=True, color=BLAU_DUNKEL)
    ws.cell(
        3,
        2,
        "Dieselben Texte erscheinen auch, wenn Sie im Blatt „Kandidaten“ mit der Maus "
        "über eine Spaltenüberschrift fahren.",
    )
    ws.cell(3, 2).font = Font(name=SCHRIFT, size=10, color=GRAU_TEXT)

    zeile = 5
    ws.cell(zeile, 2, "So entsteht die Priorität")
    ws.cell(zeile, 2).font = Font(name=SCHRIFT, size=12, bold=True, color=BLAU_DUNKEL)
    zeile += 1
    for links, rechts in formel_zeilen:
        ws.cell(zeile, 2, links).font = Font(name=SCHRIFT, size=10, bold=True)
        ws.cell(zeile, 3, rechts).font = Font(name=SCHRIFT, size=10)
        ws.cell(zeile, 3).alignment = Alignment(vertical="top", wrap_text=True)
        ws.row_dimensions[zeile].height = 30
        zeile += 1

    zeile += 1
    ws.cell(zeile, 2, "Die Spalten im Einzelnen")
    ws.cell(zeile, 2).font = Font(name=SCHRIFT, size=12, bold=True, color=BLAU_DUNKEL)
    zeile += 1
    for spalte in KANDIDATEN_SPALTEN:
        if not spalte.erklaerung:
            continue
        kopf = ws.cell(zeile, 2, spalte.kopf)
        kopf.font = Font(name=SCHRIFT, size=10, bold=True, color=BLAU_DUNKEL)
        kopf.alignment = Alignment(vertical="top")
        kopf.fill = PatternFill("solid", fgColor=GRAU)
        text = ws.cell(zeile, 3, _sicher(spalte.erklaerung))
        text.font = Font(name=SCHRIFT, size=10)
        text.alignment = Alignment(vertical="top", wrap_text=True)
        ws.row_dimensions[zeile].height = max(30, 13 * (len(spalte.erklaerung) // 95 + 1))
        zeile += 1

    # Die Wertetabellen: ohne sie ist die Formel oben nicht nachrechenbar.
    # Wer wissen will, warum ein Kandidat 41 Prozent hat und nicht 60, braucht
    # die Zahlen, mit denen gerechnet wurde — nicht die Zusicherung, dass es
    # welche gibt.
    for titel, eintraege in wertetabellen or []:
        zeile += 1
        kopf = ws.cell(zeile, 2, titel)
        kopf.font = Font(name=SCHRIFT, size=12, bold=True, color=BLAU_DUNKEL)
        zeile += 1
        for links, rechts in eintraege:
            ws.cell(zeile, 2, links).font = Font(name=SCHRIFT, size=10)
            ws.cell(zeile, 2).alignment = Alignment(vertical="top", wrap_text=True)
            ws.cell(zeile, 3, _sicher(rechts)).font = Font(name=SCHRIFT, size=10)
            ws.cell(zeile, 3).alignment = Alignment(vertical="top", wrap_text=True)
            ws.row_dimensions[zeile].height = max(18, 13 * (len(str(rechts)) // 95 + 1))
            zeile += 1

    # Der Kontakt-Teil steht bewusst hier und nicht in einem eigenen Dokument:
    # Er wird in dem Moment gebraucht, in dem jemand zum Hörer greift, und der
    # Wortlaut für die Auskunft nach Art. 14 DSGVO muss dann vor Augen sein --
    # nicht in einer PDF, die jemand abgelegt hat.
    for titel, eintraege in kontakt_abschnitte or []:
        zeile += 1
        kopf = ws.cell(zeile, 2, titel)
        kopf.font = Font(name=SCHRIFT, size=12, bold=True, color=BLAU_DUNKEL)
        zeile += 1
        for links, rechts in eintraege:
            ws.cell(zeile, 2, links).font = Font(name=SCHRIFT, size=10, bold=True)
            ws.cell(zeile, 2).alignment = Alignment(vertical="top", wrap_text=True)
            ws.cell(zeile, 3, _sicher(rechts)).font = Font(name=SCHRIFT, size=10)
            ws.cell(zeile, 3).alignment = Alignment(vertical="top", wrap_text=True)
            ws.row_dimensions[zeile].height = max(18, 13 * (len(str(rechts)) // 95 + 1))
            zeile += 1

    if beispiel:
        zeile += 1
        kopf = ws.cell(zeile, 2, "Ein Kandidat komplett nachgerechnet")
        kopf.font = Font(name=SCHRIFT, size=12, bold=True, color=BLAU_DUNKEL)
        zeile += 1
        for links, rechts in beispiel:
            z = ws.cell(zeile, 2, links)
            # Kein führendes Gleichzeichen in Zellen: Excel liest das als Formel,
            # und eine kaputte Formel in einem Kundendokument sieht aus wie ein Defekt.
            z.font = Font(name=SCHRIFT, size=10, bold=links.startswith("Ergibt"))
            z.alignment = Alignment(vertical="top", wrap_text=True)
            w = ws.cell(zeile, 3, _sicher(rechts))
            w.font = Font(name=SCHRIFT, size=10, bold=links.startswith("Ergibt"))
            w.alignment = Alignment(vertical="top", wrap_text=True)
            ws.row_dimensions[zeile].height = max(18, 13 * (len(str(rechts)) // 95 + 1))
            zeile += 1
