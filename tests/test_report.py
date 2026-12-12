from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from openpyxl import load_workbook

from scanner import kennzahlen, report
from scanner.anhaeufung import schreibe_merkmal
from scanner.claude import ClaudeAufrufFehler
from scanner.db import connect, init_schema


class FakeAdapter:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def call(self, rolle: str, prompt: str, **kwargs: Any) -> Any:
        self.calls.append((rolle, prompt, kwargs))
        if rolle == "kennzahlen":
            # Diese Rolle bekommt ein erzwungenes JSON-Schema, die Antwort ist
            # also immer JSON — auch dann, wenn nichts gefunden wurde. Gäbe die
            # Attrappe hier Fliesstext zurück, würde sie einen Fall nachstellen,
            # den es in Betrieb nicht gibt, und der Test bewiese nichts.
            leer = json.dumps(
                {
                    feld: ""
                    for merkmal in kennzahlen.MERKMALE
                    for feld in (merkmal, f"{merkmal}_beleg")
                }
            )
            return SimpleNamespace(content=[SimpleNamespace(type="text", text=leer)])
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text="Konkreter Gesprächseinstieg")]
        )


def _seed(conn: Any) -> int:
    run_id = conn.execute(
        "INSERT INTO runs (gestartet_am, stufe) VALUES ('2026-08-06', 'run')"
    ).lastrowid
    for index in range(12):
        company_name = "=1+1" if index == 11 else f"Firma {index} GmbH"
        company_id = conn.execute(
            """INSERT INTO companies (name, name_normalisiert, erstmals_gesehen)
               VALUES (?, ?, '2026-08-06')""",
            (company_name, f"firma {index}"),
        ).lastrowid
        finding_id = conn.execute(
            """INSERT INTO findings
               (company_id, titel, quelle_url, quelle_domain, roh_text, url_hash,
                inhalt_hash, gefunden_am, anlassart, run_id)
               VALUES (?, ?, ?, 'example.com',
                       'Beleg im Volltext; NICHT-EXPORTIERTER-QUELLVOLLTEXT', ?, ?, ?,
                       'reorganisation', ?)""",
            (
                company_id,
                f"Umbau {index}",
                f"https://example.com/{index}",
                f"url-{index}",
                f"inhalt-{index}",
                date.today().isoformat(),
                run_id,
            ),
        ).lastrowid
        conn.execute(
            """INSERT INTO assessments
               (finding_id, stufe, ergebnis, kategorie, konfidenz, begruendung,
                belegzitat, belegzitat_geprueft, modell, prompt_version,
                anlassart, firma_name, firma_status, bewertet_am, run_id)
               VALUES (?, 'classify', 'zielsignal', 'ANBAHNUNG', ?, 'Begründung',
                       'Beleg im Volltext', 1, 'test-model', 'classify@test',
                       'reorganisation', ?, 'geklaert', '2026-08-06', ?)""",
            (finding_id, 0.50 + index / 100, company_name, run_id),
        )
    conn.commit()
    assert run_id is not None
    return int(run_id)


def _messwerte(path: Path) -> dict[str, Any]:
    """Label/value pairs from the Technik sheet.

    Since ADR-0023 the sheet is grouped under headings instead of being one
    flat Feld/Wert table, so there is no header row to anchor on: every row
    that carries a label in column A and a value in column B is a fact.
    """
    sheet = load_workbook(path, data_only=False)["Technik"]
    werte: dict[str, Any] = {}
    for zeile in range(1, sheet.max_row + 1):
        label = sheet.cell(zeile, 1).value
        wert = sheet.cell(zeile, 2).value
        if isinstance(label, str) and label.strip() and wert is not None:
            werte[label] = wert
    return werte


def test_report_is_formula_free_and_reexport_uses_cached_text(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    conn.execute(
        "UPDATE runs SET status = 'completed', beendet_am = '2026-08-06T12:00:00' WHERE id = ?",
        (run_id,),
    )
    conn.commit()
    adapter = FakeAdapter()
    output_dir = tmp_path / "berichte"

    first = report.run(conn, run_id, berichte_dir=output_dir, claude_adapter=adapter)
    report.run(conn, run_id, berichte_dir=output_dir, claude_adapter=adapter)

    assert first.exists()
    # Nach Rolle getrennt gezählt: Seit ADR-0029 ruft derselbe Lauf auch die
    # Kennzahlen-Rolle auf. Eine Gesamtzahl würde die Aussage dieses Tests --
    # ein Aufhänger je Kandidat, der zweite Lauf nimmt den Zwischenspeicher --
    # bei jeder weiteren Rolle erneut verwässern.
    aufhaenger_aufrufe = [aufruf for aufruf in adapter.calls if aufruf[0] == "aufhaenger"]
    kennzahlen_aufrufe = [aufruf for aufruf in adapter.calls if aufruf[0] == "kennzahlen"]
    assert len(aufhaenger_aufrufe) == 12
    # Auch die Kennzahlen fragen jeden Artikel nur einmal. Der FakeAdapter
    # findet in diesen Testartikeln nichts — und genau dieser leere Ausgang muss
    # vermerkt werden, sonst zahlt jeder Folgelauf ihn erneut. Zwei Drittel der
    # echten Artikel nennen keine Zahl, das ist also der Normalfall.
    assert len(kennzahlen_aufrufe) == 12
    assert (
        conn.execute("SELECT COUNT(*) FROM generated_texts WHERE art = 'aufhaenger'").fetchone()[0]
        == 12
    )
    workbook = load_workbook(first, data_only=False)
    assert workbook.sheetnames == [
        "Übersicht",
        "Kandidaten",
        "In Arbeit",
        "Aussortiert",
        "Unklar",
        "Archiv",
        "Veränderungen",
        "Quellen",
        "Legende",
        "Technik",
    ]
    kandidaten = workbook["Kandidaten"]
    assert "TEILERGEBNIS" not in str(kandidaten["A1"].value)
    assert _messwerte(first)["Ergebnis des Laufs"] == "Vollständig durchgelaufen"
    # 12 candidates plus one header row. There is no top-N cut any more
    # (ADR-0023): the ranking decides what a reader looks at first, not a
    # truncation that hides the rest.
    assert kandidaten.max_row == 14
    # --- Die drei Anforderungen an die Mappe, je als Beobachtung geprüft.
    # Kopfzeile steht in Zeile 2, weil darüber ein Erklärsatz sitzt.
    headers = [cell.value for cell in kandidaten[2]]

    # (1) Für Laien: Spaltenköpfe sind Fragen und Klartext, keine Feldnamen.
    # Neu geordnet am 12.08.2026: Das Blatt gehört dem Vertrieb, nicht der
    # Rechnung. Vorne steht, was für den Anruf zählt.
    # Die ersten zwei Spalten bleiben beim Blättern nach rechts stehen
    # (`freeze_panes` auf C). Bis zum 12.12.2026 stand an dritter Stelle
    # „Behalten“; seit ADR-0039 sagt das Blatt „In Arbeit“, was die Spalte
    # sagte. „Branche“ und „Kennzahlen“ sind die ersten Spalten, die beim
    # Blättern wegwandern: Branche und Größe entscheiden mit, wen man anruft.
    assert headers[:9] == [
        "Rang",
        "Unternehmen",
        "Beziehung LC",
        "Branche",
        "Kennzahlen",
        "Transformationsszenario",
        "Bewertung",
        "Was ist passiert?",
        "Erschienen",
    ]
    assert "Behalten" not in headers
    assert "Ihre Entscheidung" in headers
    assert "Ihre Notiz" in headers
    assert headers[-1] == "Fund-Nr."
    # Kein einziges Maschinenwort darf den Kunden erreichen.
    alle_texte = " ".join(
        str(cell.value) for row in kandidaten.iter_rows() for cell in row if cell.value is not None
    )
    for maschinenwort in ("zielsignal", "kein_zielsignal", "fuehrungswechsel", "ANBAHNUNG"):
        assert maschinenwort not in alle_texte

    # (2) Interaktiv: Filter über alle Spalten, fixierte Kopfzeile,
    # Auswahlmenü auf der Entscheidungsspalte, klickbarer Quell-Link.
    assert str(kandidaten.auto_filter.ref).startswith("A2:")
    assert kandidaten.freeze_panes == "C3"
    # Auswahlmenüs nur auf den Spalten, in die der Leser selbst schreibt und die
    # feste Werte haben: Entscheidung, Grund (ADR-0036), Stand im Vertrieb.
    assert len(kandidaten.data_validations.dataValidation) == 3
    quell_zelle = kandidaten.cell(row=3, column=headers.index("Zum Artikel") + 1)
    assert quell_zelle.value == "Artikel öffnen"
    assert quell_zelle.hyperlink is not None
    assert str(quell_zelle.hyperlink.target).startswith("https://example.com/")

    # (3) Schön und lesbar: Priorität als Prozent mit Farbskala, Urteil farbig
    # hinterlegt, durchgehend eine Schrift.
    prioritaet = kandidaten.cell(row=3, column=headers.index("Priorität") + 1)
    assert prioritaet.number_format == "0 %"
    assert len(kandidaten.conditional_formatting) >= 1
    bewertung = kandidaten.cell(row=3, column=headers.index("Bewertung") + 1)
    assert bewertung.fill.fgColor.rgb in {"00C6EFCE", "00FFF2CC", "00F2F2F2"}
    assert prioritaet.font.name == "Arial"
    notiz_zelle = kandidaten.cell(row=3, column=headers.index("Ihre Notiz") + 1)
    assert notiz_zelle.fill.fgColor.rgb == "00FFF2CC"

    # Sicherheit bleibt: eingeschleuster Formeltext wird als Text gespeichert.
    firmen_zelle = kandidaten.cell(row=3, column=headers.index("Unternehmen") + 1)
    assert firmen_zelle.value == "'=1+1"
    assert firmen_zelle.data_type == "s"

    # Die Maschinen-Kodierung aus `begruendung` bleibt in ihrer eigenen Spalte.
    begruendung_zelle = kandidaten.cell(row=3, column=headers.index("Warum dieser Kandidat?") + 1)
    assert "[armenakis:" not in str(begruendung_zelle.value)
    assert "Erfüllte Merkmale" in headers
    assert workbook.properties.title == "Transformations-Radar — Wochenbericht"

    # Die Übersicht rechnet mit SUBTOTAL, damit ihre Zahlen dem Filter folgen.
    uebersicht = workbook["Übersicht"]
    uebersicht_formeln = [
        str(cell.value)
        for row in uebersicht.iter_rows()
        for cell in row
        if isinstance(cell.value, str) and cell.value.startswith("=")
    ]
    assert any("SUBTOTAL" in formel for formel in uebersicht_formeln)

    # Formeln stehen ausschließlich auf der Übersicht -- nirgends in Kundendaten.
    assert all(
        not (isinstance(cell.value, str) and cell.value.startswith("="))
        for worksheet in workbook.worksheets
        if worksheet.title != "Übersicht"
        for row in worksheet.iter_rows()
        for cell in row
    )
    assert conn.execute("SELECT COUNT(*) FROM company_status").fetchone()[0] == 12


def test_one_failed_starter_yields_visible_partial_report_and_continues(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)

    class FailingAdapter(FakeAdapter):
        """Der erste Gesprächsaufhänger scheitert, alle weiteren gelingen.

        Auf die ROLLE bezogen, nicht auf die Aufrufnummer: Seit ADR-0030 läuft
        vor den Aufhängern die Namenssuche über dieselbe Tür, und ein Test, der
        „der erste Aufruf“ sagt, prüfte danach den Ausfall einer anderen Stufe.
        """

        def call(self, rolle: str, prompt: str, **kwargs: Any) -> Any:
            self.calls.append((rolle, prompt, kwargs))
            if rolle == "aufhaenger" and sum(1 for c in self.calls if c[0] == "aufhaenger") == 1:
                raise RuntimeError("simulierter Ausfall mit sk-ant-geheim")
            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text="Zweiter Kandidat funktioniert")]
            )

    path = report.run(
        conn,
        run_id,
        berichte_dir=tmp_path / "berichte",
        claude_adapter=FailingAdapter(),
    )

    workbook = load_workbook(path, data_only=False)
    assert workbook.sheetnames == [
        "Übersicht",
        "Kandidaten",
        "In Arbeit",
        "Aussortiert",
        "Unklar",
        "Archiv",
        "Veränderungen",
        "Quellen",
        "Legende",
        "Technik",
    ]
    kandidaten = workbook["Kandidaten"]
    assert "TEILERGEBNIS" in str(kandidaten["A1"].value)
    headers = [cell.value for cell in kandidaten[3]]
    aufhaenger_spalte = headers.index("Gesprächsaufhänger") + 1
    aufhaenger = [
        kandidaten.cell(zeile, aufhaenger_spalte).value
        for zeile in range(4, kandidaten.max_row + 1)
    ]
    assert aufhaenger.count(report.TEILERGEBNIS_AUFHAENGER) == 1
    assert aufhaenger.count("Zweiter Kandidat funktioniert") == 11
    assert _messwerte(path)["Ergebnis des Laufs"].startswith("Teilweise")
    assert (
        conn.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()[0] == "partial"
    )
    assert conn.execute("SELECT COUNT(*) FROM generated_texts").fetchone()[0] == 11
    assert conn.execute("SELECT COUNT(*) FROM company_status").fetchone()[0] == 12
    # Nur die Aufhänger-Versuche. Die Namenssuche schreibt seit ADR-0030 eigene
    # Zeilen in dieselbe Tabelle; sie gehören zu einer anderen Frage und zählen
    # weder in den Teilstatus noch hier.
    attempt_status = dict(
        conn.execute(
            "SELECT status, COUNT(*) FROM item_attempts WHERE stufe = 'report' "
            "GROUP BY status ORDER BY status"
        )
    )
    assert attempt_status == {"retryable_error": 1, "success": 11}
    fehlertext = conn.execute(
        "SELECT fehlermeldung FROM item_attempts WHERE status = 'retryable_error'"
    ).fetchone()[0]
    assert fehlertext == "Gesprächsaufhänger konnte nicht erzeugt werden."
    workbook_text = " ".join(
        str(cell.value or "")
        for worksheet in workbook.worksheets
        for row in worksheet.iter_rows()
        for cell in row
    )
    assert "sk-ant-geheim" not in workbook_text
    assert "NICHT-EXPORTIERTER-QUELLVOLLTEXT" not in workbook_text
    # Keine Formel in irgendeinem Datenblatt. Die Übersicht ist ausgenommen,
    # weil ihre SUBTOTAL-Zähler aus unserem eigenen Code stammen und nie aus
    # einer Quelle -- die Aussage "eingeschleuster Text wird nie ausgeführt"
    # bleibt damit unverändert scharf für alles, was von außen kommt.
    assert all(
        cell.data_type != "f"
        for worksheet in workbook.worksheets
        if worksheet.title != "Übersicht"
        for row in worksheet.iter_rows()
        for cell in row
    )


def test_globaler_auth_fehler_stoppt_weitere_aufhaenger(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)

    class AuthFailAdapter(FakeAdapter):
        def call(self, rolle: str, prompt: str, **kwargs: Any) -> Any:
            self.calls.append((rolle, prompt, kwargs))
            raise ClaudeAufrufFehler(
                fehlerklasse="auth_fatal",
                status_code=401,
                request_id="req-auth",
                retryable=False,
                kurzmeldung="Authentifizierung fehlgeschlagen.",
            )

    adapter = AuthFailAdapter()
    with pytest.raises(ClaudeAufrufFehler):
        report.run(
            conn,
            run_id,
            berichte_dir=tmp_path / "berichte",
            claude_adapter=adapter,
        )

    # Ein einziger Aufruf: Die Kennzahlen kommen vor der Namenssuche, weil erst
    # sie zeigen, ob eine Firma unter der Mindestgröße liegt (ADR-0034). Die
    # Kennzahlen-Stufe reicht den Fehler weiter und beendet den Lauf, bevor die
    # Namenssuche überhaupt beginnt. Zwölf Kandidaten ergeben trotzdem nicht
    # zwölf Aufrufe.
    rollen = [rolle for rolle, _, _ in adapter.calls]
    assert rollen == ["kennzahlen"]
    assert not list((tmp_path / "berichte").glob("*.xlsx"))
    fehlversuche = conn.execute(
        "SELECT DISTINCT status, fehlerklasse FROM item_attempts"
    ).fetchall()
    assert [tuple(zeile) for zeile in fehlversuche] == [("permanent_error", "auth_fatal")]


def test_nur_faelle_mit_phase_und_ausreichender_groesse_in_der_liste(tmp_path: Path) -> None:
    """ADR-0034: no phase or too small -> sheet "Aussortiert", with the reason."""
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)

    def firma_id(name: str) -> int:
        return int(conn.execute("SELECT id FROM companies WHERE name = ?", (name,)).fetchone()[0])

    def bewertung_id(name: str) -> int:
        return int(
            conn.execute("SELECT id FROM assessments WHERE firma_name = ?", (name,)).fetchone()[0]
        )

    # Keine Phase erkannt.
    conn.execute("UPDATE assessments SET kategorie = 'keine' WHERE firma_name = 'Firma 0 GmbH'")
    # Keine Phase, aber vom Leser freigegeben: bleibt (ADR-0031).
    conn.execute("UPDATE assessments SET kategorie = 'keine' WHERE firma_name = 'Firma 1 GmbH'")
    conn.execute(
        """INSERT INTO review_decisions
           (assessment_id, entscheidung, begruendung, entschieden_von, entschieden_am)
           VALUES (?, 'freigegeben', 'trotzdem', 'Test', '2026-08-06')""",
        (bewertung_id("Firma 1 GmbH"),),
    )
    # Belegt zu klein.
    schreibe_merkmal(
        conn,
        firma_id("Firma 2 GmbH"),
        "mitarbeiterzahl",
        "rund 220",
        "https://example.com/2",
        "presse",
        "2026-08-06",
        run_id,
    )
    # Belegt gross genug.
    schreibe_merkmal(
        conn,
        firma_id("Firma 3 GmbH"),
        "umsatz",
        "2,1 Mrd. € Umsatz",
        "https://example.com/3",
        "presse",
        "2026-08-06",
        run_id,
    )
    conn.commit()

    adapter = FakeAdapter()
    pfad = report.run(conn, run_id, berichte_dir=tmp_path / "berichte", claude_adapter=adapter)
    mappe = load_workbook(pfad, data_only=False)

    blatt = mappe["Kandidaten"]
    kopfzeile = next(z for z in range(1, 6) if blatt.cell(z, 1).value == "Rang")
    kopf = [zelle.value for zelle in blatt[kopfzeile]]
    zeilen = [
        z for z in blatt.iter_rows(min_row=kopfzeile + 1, values_only=True) if z[0] is not None
    ]
    firmen = {str(z[kopf.index("Unternehmen")]) for z in zeilen}
    # Freigegeben steht seit ADR-0039 im Blatt „In Arbeit“, nicht in der Liste.
    in_arbeit = {
        str(z[kopf.index("Unternehmen")])
        for z in mappe["In Arbeit"].iter_rows(min_row=kopfzeile + 1, values_only=True)
        if z[0] is not None
    }
    assert "Firma 0 GmbH" not in firmen | in_arbeit
    assert "Firma 1 GmbH" in in_arbeit
    assert "Firma 1 GmbH" not in firmen
    assert "Firma 2 GmbH" not in firmen
    assert "Firma 3 GmbH" in firmen
    # Die Ränge haben keine Lücke, obwohl Zeilen entfernt wurden.
    assert [z[0] for z in zeilen] == list(range(1, len(zeilen) + 1))

    aussortiert = " ".join(
        str(zelle or "") for z in mappe["Aussortiert"].iter_rows(values_only=True) for zelle in z
    )
    assert "Firma 0 GmbH" in aussortiert and "kein Szenario (ADR-0034)" in aussortiert
    assert "Firma 2 GmbH" in aussortiert and "Zu klein: Mitarbeitende rund 220" in aussortiert

    # Für die zu kleine Firma wird weder ein Aufhänger noch ein Name gesucht.
    for rolle, prompt, _ in adapter.calls:
        if rolle in {"aufhaenger", "enrich"}:
            assert "Firma 2 GmbH" not in prompt


def test_finalisierung_aktualisiert_reportstatus_und_laufende(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    attempt_id = conn.execute(
        """INSERT INTO stage_attempts
           (run_id, stufe, versuch, status, gestartet_am)
           VALUES (?, 'report', 1, 'running', '2026-08-06T10:00:00')""",
        (run_id,),
    ).lastrowid
    conn.commit()
    path = report.run(
        conn,
        run_id,
        berichte_dir=tmp_path / "berichte",
        claude_adapter=FakeAdapter(),
    )
    conn.execute(
        """UPDATE stage_attempts SET status = 'success', beendet_am = '2026-08-06T10:01:00'
           WHERE id = ?""",
        (attempt_id,),
    )
    conn.execute(
        """UPDATE runs SET status = 'completed', beendet_am = '2026-08-06T10:01:00'
           WHERE id = ?""",
        (run_id,),
    )
    conn.commit()

    report.aktualisiere_betriebsstatus(path, conn, run_id)

    werte = _messwerte(path)
    assert werte["Ergebnis des Laufs"] == "Vollständig durchgelaufen"
    assert werte["Gelaufen von / bis"].endswith("bis 2026-08-06T10:01")
    assert werte["Die einzelnen Stufen"] == "report: success"


def test_geheilter_report_item_fehler_erzeugt_keinen_alten_teilbanner(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    assessment_id = conn.execute(
        "SELECT id FROM assessments ORDER BY konfidenz DESC LIMIT 1"
    ).fetchone()[0]
    conn.execute(
        "UPDATE runs SET status = 'partial', abbruchgrund = NULL WHERE id = ?",
        (run_id,),
    )
    conn.execute(
        """INSERT INTO item_attempts
           (run_id, stufe, object_type, object_id, versuch, status,
            fehlerklasse, gestartet_am, beendet_am)
           VALUES (?, 'report', 'assessment', ?, 1, 'retryable_error',
                   'provider_transient_exhausted', '2026-08-06', '2026-08-06')""",
        (run_id, assessment_id),
    )
    conn.commit()

    path = report.run(
        conn,
        run_id,
        berichte_dir=tmp_path / "berichte",
        claude_adapter=FakeAdapter(),
    )

    workbook = load_workbook(path, data_only=False)
    assert "TEILERGEBNIS" not in str(workbook["Kandidaten"]["A1"].value)
    assert "TEILERGEBNIS" not in str(workbook["Technik"]["A1"].value)
    assert _messwerte(path)["Ergebnis des Laufs"] == "Vollständig durchgelaufen"


def test_review_decisions_change_report_membership(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    rejected_id = conn.execute(
        "SELECT id FROM assessments ORDER BY konfidenz DESC LIMIT 1"
    ).fetchone()[0]
    conn.execute(
        """INSERT INTO review_decisions
           (assessment_id, entscheidung, begruendung, entschieden_von, entschieden_am)
           VALUES (?, 'abgelehnt', 'Nicht passend', 'Test', '2026-08-06')""",
        (rejected_id,),
    )
    conn.commit()

    path = report.run(
        conn,
        run_id,
        berichte_dir=tmp_path / "reject",
        claude_adapter=FakeAdapter(),
    )
    workbook = load_workbook(path, data_only=False)
    kandidaten_ids = {cell.value for cell in workbook["Kandidaten"]["A"][2:]}
    ausgeschlossen_ids = {cell.value for cell in workbook["Aussortiert"]["A"][2:]}
    assert rejected_id not in kandidaten_ids
    assert rejected_id in ausgeschlossen_ids

    exception_conn = connect(tmp_path / "exception.db")
    init_schema(exception_conn)
    exception_run_id = _seed(exception_conn)
    exception_id = exception_conn.execute("SELECT MIN(id) FROM assessments").fetchone()[0]
    exception_conn.execute("UPDATE assessments SET ergebnis = 'kein_zielsignal'")
    exception_conn.execute(
        "UPDATE assessments SET ergebnis = 'ausgeschlossen' WHERE id = ?", (exception_id,)
    )
    exception_conn.execute(
        """INSERT INTO review_decisions
           (assessment_id, entscheidung, begruendung, entschieden_von, entschieden_am)
           VALUES (?, 'ausnahme_freigegeben', 'Bewusste Ausnahme', 'Test', '2026-08-06')""",
        (exception_id,),
    )
    exception_conn.commit()

    exception_path = report.run(
        exception_conn,
        exception_run_id,
        berichte_dir=tmp_path / "exception",
        claude_adapter=FakeAdapter(),
    )
    exception_book = load_workbook(exception_path, data_only=False)
    # ADR-0039: the released case stands alone on "In Arbeit"; the demoted
    # rest stays on "Kandidaten". Read in that order, the release must lead.
    exception_sheet = exception_book["In Arbeit"]
    exception_headers = [cell.value for cell in exception_sheet[2]]
    rows = list(exception_sheet.iter_rows(min_row=3, values_only=True))
    assert len(rows) == 1
    rows += list(exception_book["Kandidaten"].iter_rows(min_row=3, values_only=True))
    # Since ADR-0023 the other findings are no longer dropped for carrying
    # 'kein_zielsignal' -- they rank last. The manual release must therefore
    # lead the list rather than be alone on it, which is the stronger claim:
    # it proves the multiplier actually orders the sheet.
    assert len(rows) > 1
    assert (
        rows[0][exception_headers.index("Fund-Nr.")]
        == exception_conn.execute(
            "SELECT finding_id FROM assessments WHERE id = ?", (exception_id,)
        ).fetchone()[0]
    )
    # Im Menü heißt die Ausnahme-Freigabe wie jede Freigabe „in Arbeit“.
    assert rows[0][exception_headers.index("Ihre Entscheidung")] == "in Arbeit"
    assert rows[0][exception_headers.index("Bewertung")] == "Von Hand freigegeben"

    # Every other row is a demoted one, and demoted means strictly lower.
    score_spalte = exception_headers.index("Priorität")
    faktor_spalte = exception_headers.index("Bewertung")
    bester_score = float(rows[0][score_spalte])  # type: ignore[arg-type]
    for zeile in rows[1:]:
        # Seit dem 12.08.2026 zeigt die Mappe den Menschen-Bezug nicht mehr als
        # eigene Prozentspalte — er steckt in der Bewertung. Geprüft wird
        # deshalb das Wort, nicht die Zahl dahinter.
        assert zeile[faktor_spalte] in (
            "Anlass, Kulturbeleg fehlt",
            "Ereignis ohne Menschen-Bezug",
        )
        assert float(zeile[score_spalte]) < bester_score  # type: ignore[arg-type]


def test_same_event_gets_only_one_ranked_candidate(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    existing = conn.execute(
        "SELECT id, finding_id FROM assessments ORDER BY konfidenz DESC LIMIT 1"
    ).fetchone()
    company_id = conn.execute(
        "SELECT company_id FROM findings WHERE id = ?", (existing["finding_id"],)
    ).fetchone()[0]
    duplicate_finding_id = conn.execute(
        """INSERT INTO findings
           (company_id, titel, quelle_url, quelle_domain, roh_text, url_hash,
            inhalt_hash, gefunden_am, anlassart, run_id)
           VALUES (?, 'Derselbe Umbau in einer zweiten Quelle',
                   'https://example.com/doppelt', 'example.com', 'Beleg im Volltext',
                   'url-doppelt', 'inhalt-doppelt', ?, 'reorganisation', ?)""",
        (company_id, date.today().isoformat(), run_id),
    ).lastrowid
    duplicate_assessment_id = conn.execute(
        """INSERT INTO assessments
           (finding_id, stufe, ergebnis, kategorie, konfidenz, begruendung,
            belegzitat, belegzitat_geprueft, modell, prompt_version,
            anlassart, firma_name, firma_status, bewertet_am, run_id)
           VALUES (?, 'classify', 'zielsignal', 'ANBAHNUNG', 0.99, 'Begründung',
                   'Beleg im Volltext', 1, 'test-model', 'classify@duplicate',
                   'reorganisation', 'Firma 11 GmbH', 'geklaert', '2026-08-06', ?)""",
        (duplicate_finding_id, run_id),
    ).lastrowid
    event_id = conn.execute(
        """INSERT INTO events
           (company_id, titel, art, erstes_signal_am, letztes_signal_am, erstellt_am)
           VALUES (?, 'Ein Vorgang, zwei Quellen', 'reorganisation',
                   '2026-08-06', '2026-08-06', '2026-08-06')""",
        (company_id,),
    ).lastrowid
    for finding_id in (existing["finding_id"], duplicate_finding_id):
        conn.execute(
            """INSERT INTO event_findings
               (event_id, finding_id, zugeordnet_am, run_id)
               VALUES (?, ?, '2026-08-06', ?)""",
            (event_id, finding_id, run_id),
        )
    conn.commit()

    path = report.run(
        conn,
        run_id,
        berichte_dir=tmp_path / "dedupe",
        claude_adapter=FakeAdapter(),
    )
    sheet = load_workbook(path, data_only=False)["Kandidaten"]
    ids = {cell.value for cell in sheet["A"][1:]}

    assert len(ids & {existing["id"], duplicate_assessment_id}) == 1


def test_review_decision_survives_a_later_model_replay(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    old = conn.execute("SELECT * FROM assessments ORDER BY id DESC LIMIT 1").fetchone()
    conn.execute(
        """INSERT INTO review_decisions
           (assessment_id, entscheidung, begruendung, entschieden_von, entschieden_am)
           VALUES (?, 'abgelehnt', 'Urteil von Hand', 'Test', '2026-08-06')""",
        (old["id"],),
    )
    columns = [
        "finding_id",
        "stufe",
        "ergebnis",
        "kategorie",
        "konfidenz",
        "begruendung",
        "belegzitat",
        "belegzitat_geprueft",
        "sensibel",
        "modell",
        "prompt_version",
        "anlassart",
        "firma_name",
        "firma_status",
        "bewertet_am",
        "run_id",
    ]
    replay_sql = (
        f"INSERT INTO assessments ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})"
    )
    conn.execute(
        replay_sql,
        tuple(
            old[column] if column != "prompt_version" else "classify@replay" for column in columns
        ),
    )
    conn.commit()

    path = report.run(
        conn,
        run_id,
        berichte_dir=tmp_path / "replay",
        claude_adapter=FakeAdapter(),
    )
    workbook = load_workbook(path, data_only=False)
    excluded_reasons = {cell.value for cell in workbook["Aussortiert"]["C"][2:]}

    assert "Von Hand abgelehnt: Urteil von Hand" in excluded_reasons


@pytest.mark.parametrize("run_status", ["partial", "failed"])
def test_measurement_shows_aggregated_source_stage_status_without_secrets(
    tmp_path: Path, run_status: str
) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    conn.execute(
        """UPDATE runs SET status = ?, beendet_am = '2026-08-06T12:00:00',
                   kosten_usd = 0.321 WHERE id = ?""",
        (run_status, run_id),
    )
    # Deliberately names that appear in NO config/domains.yaml entry. The
    # unreachable row used to be "manager-magazin.de", a real configured
    # web_search source -- which made this test depend on production config:
    # once the web search was switched off (12.08.2026), the report rightly
    # stopped counting that source and the assertion below broke for a reason
    # that has nothing to do with what this test is about.
    source_rows = (
        ("quelle-erfolg", "wordpress", "success", None),
        ("quelle-leer", "wordpress", "empty", None),
        (
            "quelle-unerreichbar",
            "web_search",
            "quarantined",
            "Domain unzugänglich; api_key=sk-ant-darf-nicht-exportiert-werden",
        ),
    )
    for source_id, connector, status, fehlermeldung in source_rows:
        conn.execute(
            """INSERT INTO source_attempts
               (run_id, source_id, connector, versuch, status, gestartet_am,
                beendet_am, fehlermeldung)
               VALUES (?, ?, ?, 1, ?, '2026-08-06T10:00:00',
                       '2026-08-06T10:01:00', ?)""",
            (run_id, source_id, connector, status, fehlermeldung),
        )
    conn.execute(
        """INSERT INTO stage_attempts
           (run_id, stufe, versuch, status, gestartet_am, beendet_am, items_in, items_out)
           VALUES (?, 'collect', 1, 'success', '2026-08-06T10:00:00',
                   '2026-08-06T10:01:00', 3, 2)""",
        (run_id,),
    )
    conn.execute(
        """INSERT INTO stage_attempts
           (run_id, stufe, versuch, status, gestartet_am, beendet_am,
            items_in, items_out, fehlerklasse, fehlermeldung)
           VALUES (?, 'classify', 1, 'retryable_error', '2026-08-06T10:01:00',
                   '2026-08-06T10:02:00', 12, 11, 'ProviderError',
                   'Ein Artikel konnte nicht bewertet werden')""",
        (run_id,),
    )
    conn.commit()

    path = report.run(
        conn,
        run_id,
        berichte_dir=tmp_path / "berichte",
        claude_adapter=FakeAdapter(),
    )
    workbook = load_workbook(path, data_only=False)
    messung = workbook["Technik"]
    werte = _messwerte(path)

    assert "TEILERGEBNIS" in str(messung["A1"].value)
    # Der Status steht als Klartext im Blatt, nicht als Programm-Kennung:
    # `partial` und `failed` sind Zustände unserer Verarbeitung, keine Wörter,
    # die ein Leser kennt (ADR-0023).
    assert werte["Ergebnis des Laufs"] == report._LAUFSTATUS_KLARTEXT[run_status]
    assert werte["Davon mit Treffern"] == 1
    assert werte["Davon ohne Treffer"] == 1
    # Fehlgeschlagen und quarantänisiert sind für einen Leser dasselbe:
    # die Quelle war nicht erreichbar. Sie stehen deshalb in einer Zeile.
    assert werte["Davon nicht erreichbar"] == 1
    assert werte["Abgefragte Quellen"] == 3
    assert "quelle-unerreichbar (quarantined)" in werte["Namentlich betroffen"]
    assert werte["Die einzelnen Stufen"] == "collect: success; classify: retryable_error"
    assert werte["Bisher insgesamt (USD)"] == 0.32
    workbook_text = " ".join(
        str(cell.value or "")
        for worksheet in workbook.worksheets
        for row in worksheet.iter_rows()
        for cell in row
    )
    assert "sk-ant-darf-nicht-exportiert-werden" not in workbook_text
    assert "NICHT-EXPORTIERTER-QUELLVOLLTEXT" not in workbook_text


def test_existing_report_is_not_overwritten_and_new_file_is_valid(tmp_path: Path) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    output_dir = tmp_path / "berichte"
    output_dir.mkdir()
    name = report.bericht_dateiname()
    assert name == "LC Transformation Radar"
    existing = output_dir / f"{name} {date.today().isoformat()}.xlsx"
    existing.write_bytes(b"vom Menschen bearbeitete Datei")

    path = report.run(conn, run_id, berichte_dir=output_dir, claude_adapter=FakeAdapter())

    assert path != existing
    assert path.name == f"{name} {date.today().isoformat()} Lauf {run_id}.xlsx"
    assert existing.read_bytes() == b"vom Menschen bearbeitete Datei"
    assert load_workbook(path, read_only=True).sheetnames == [
        "Übersicht",
        "Kandidaten",
        "In Arbeit",
        "Aussortiert",
        "Unklar",
        "Archiv",
        "Veränderungen",
        "Quellen",
        "Legende",
        "Technik",
    ]
    assert not list(output_dir.glob(f".{date.today().isoformat()}-lauf-{run_id}-*.xlsx"))


def test_validation_failure_publishes_no_workbook_or_company_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    output_dir = tmp_path / "berichte"

    def kaputtes_laden(*args: Any, **kwargs: Any) -> Any:
        raise ValueError("simulierter Validierungsfehler")

    monkeypatch.setattr(report, "load_workbook", kaputtes_laden)
    with pytest.raises(ValueError, match="Validierungsfehler"):
        report.run(conn, run_id, berichte_dir=output_dir, claude_adapter=FakeAdapter())

    assert not list(output_dir.glob("*.xlsx"))
    assert conn.execute("SELECT COUNT(*) FROM company_status").fetchone()[0] == 0


def test_uebersicht_formeln_sind_syntaktisch_gueltig(tmp_path: Path) -> None:
    """The overview's live counters must be formulas Excel actually accepts.

    Written after three separate defects shipped in one draft: a semicolon
    separator (Excel stores commas), a hard-coded first data row (a partial
    run shifts everything down by one), and a range missing its second column
    letter -- `D4:5000` instead of `D4:D5000`, which reads as valid in a diff
    and is not a range at all. None of them raise; they produce a workbook
    whose front page silently shows nothing.
    """
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    pfad = report.run(conn, run_id, berichte_dir=tmp_path / "out", claude_adapter=FakeAdapter())
    workbook = load_workbook(pfad, data_only=False)
    kandidaten = workbook["Kandidaten"]
    kopfzeile = 3 if "TEILERGEBNIS" in str(kandidaten["A1"].value) else 2
    erste_datenzeile = kopfzeile + 1

    formeln = [
        str(cell.value)
        for row in workbook["Übersicht"].iter_rows()
        for cell in row
        if isinstance(cell.value, str) and cell.value.startswith("=")
    ]
    assert len(formeln) == 4

    bereich = re.compile(r"Kandidaten!([A-Z]+)(\d+):([A-Z]+)(\d+)")
    for formel in formeln:
        assert ";" not in formel, f"Excel speichert Kommas, nicht Semikolons: {formel}"
        treffer = bereich.findall(formel)
        assert treffer, f"Kein auswertbarer Bereich in {formel}"
        for spalte_von, zeile_von, spalte_bis, zeile_bis in treffer:
            assert spalte_von == spalte_bis, f"Spaltenbuchstabe fehlt am Ende: {formel}"
            assert int(zeile_von) == erste_datenzeile, (
                f"Bereich beginnt auf Zeile {zeile_von}, Daten beginnen auf "
                f"{erste_datenzeile}: {formel}"
            )
            assert int(zeile_bis) > int(zeile_von)


def test_silenced_web_search_source_does_not_mark_the_report_incomplete(tmp_path: Path) -> None:
    """A source the config no longer fetches must not brand the workbook lückenhaft.

    Real incident (12.08.2026): familienunternehmen.de failed once on 08.08.
    and sits on `modus: web_search`. The web search was switched off on
    09.08., so the source was never retried -- and its frozen error opened
    every later workbook with "ACHTUNG: Dieser Lauf war unvollständig", over
    runs that had no gap at all. The customer reads that line first.
    """
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    conn.execute(
        """UPDATE runs SET status = 'completed', beendet_am = '2026-08-12T12:00:00'
           WHERE id = ?""",
        (run_id,),
    )
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "lauf.yaml").write_text("websuche:\n  aktiv: false\n", encoding="utf-8")
    (config_dir / "domains.yaml").write_text(
        "domains:\n"
        "  - id: stillgelegte-quelle\n"
        "    domain: stillgelegte-quelle\n"
        "    aktiv: true\n"
        "    modus: web_search\n"
        "  - id: lebende-quelle\n"
        "    domain: lebende-quelle\n"
        "    aktiv: true\n"
        "    modus: wordpress\n",
        encoding="utf-8",
    )
    for source_id, connector, status in (
        ("lebende-quelle", "wordpress", "success"),
        ("stillgelegte-quelle", "web_search", "retryable_error"),
    ):
        conn.execute(
            """INSERT INTO source_attempts
               (run_id, source_id, connector, versuch, status, gestartet_am, beendet_am)
               VALUES (?, ?, ?, 1, ?, '2026-08-08T10:00:00', '2026-08-08T10:01:00')""",
            (run_id, source_id, connector, status),
        )
    conn.commit()

    status = report._betriebsstatus(conn, run_id, (), config_dir)

    assert status.quellen_zaehler["failed"] == 0
    assert status.quellen_zaehler["success"] == 1
    assert status.run_status == "completed"
    assert not any("stillgelegte-quelle" in eintrag for eintrag in status.fehlende_quellen)


def test_unknown_source_still_counts_as_a_gap(tmp_path: Path) -> None:
    """Not knowing whether we still fetch a source is not knowing that we do not.

    The suppression above must stay narrow: only sources the config PROVES are
    silenced drop out. A failing source with no config entry at all -- a typo
    in an id, an entry deleted while attempts remain -- has to stay visible,
    otherwise the report hides exactly the outage it exists to surface.
    """
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    conn.execute(
        """UPDATE runs SET status = 'completed', beendet_am = '2026-08-12T12:00:00'
           WHERE id = ?""",
        (run_id,),
    )
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "lauf.yaml").write_text("websuche:\n  aktiv: false\n", encoding="utf-8")
    (config_dir / "domains.yaml").write_text("domains: []\n", encoding="utf-8")
    conn.execute(
        """INSERT INTO source_attempts
           (run_id, source_id, connector, versuch, status, gestartet_am, beendet_am)
           VALUES (?, 'nirgends-konfiguriert', 'wordpress', 1, 'permanent_error',
                   '2026-08-12T10:00:00', '2026-08-12T10:01:00')""",
        (run_id,),
    )
    conn.commit()

    status = report._betriebsstatus(conn, run_id, (), config_dir)

    assert status.quellen_zaehler["failed"] == 1
    assert status.run_status == "partial"
    assert any("nirgends-konfiguriert" in eintrag for eintrag in status.fehlende_quellen)


def test_single_failed_finding_reports_a_number_not_an_alarm(tmp_path: Path) -> None:
    """One unusable model answer must not read like a collapsed run.

    On 12.08.2026 exactly one article out of 2.900 came back malformed, and the
    workbook opened with "ACHTUNG: Dieser Lauf war unvollständig. Die Liste kann
    Lücken haben." -- the same red banner a total outage would produce. A
    warning whose size is hidden cannot be acted on, and one that cries wolf
    over 0,03 percent gets ignored on the day it matters.
    """
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    conn.execute(
        """UPDATE runs SET status = 'partial', beendet_am = '2026-08-12T12:00:00' WHERE id = ?""",
        (run_id,),
    )
    conn.execute(
        """INSERT INTO stage_attempts
           (run_id, stufe, versuch, status, gestartet_am, beendet_am, items_in, items_out,
            fehlerklasse, fehlermeldung)
           VALUES (?, 'classify', 1, 'permanent_error', '2026-08-12T10:00:00',
                   '2026-08-12T10:30:00', 12, 11, 'item_units_incomplete',
                   'Mindestens eine Einzeleinheit ist offen.')""",
        (run_id,),
    )
    conn.execute(
        """INSERT INTO item_attempts
           (run_id, stufe, object_type, object_id, versuch, status, fehlerklasse,
            gestartet_am, beendet_am)
           VALUES (?, 'classify', 'finding', 999, 1, 'permanent_error',
                   'model_output_invalid', '2026-08-12T10:20:00', '2026-08-12T10:21:00')""",
        (run_id,),
    )
    conn.commit()

    status = report._betriebsstatus(conn, run_id, ())
    assert status.offene_einheiten == 1

    path = report.run(
        conn, run_id, berichte_dir=tmp_path / "berichte", claude_adapter=FakeAdapter()
    )
    banner = str(load_workbook(path)["Übersicht"].cell(4, 2).value)

    assert "1 von" in banner
    assert "nicht bewertet werden" in banner
    # The unquantified alarm must be gone -- that is the whole point.
    assert "Die Liste kann Lücken haben" not in banner


def test_a_retried_finding_is_not_counted_as_open(tmp_path: Path) -> None:
    """Failing once and succeeding on retry leaves nothing open.

    Finding 2830 failed three times on 12.08.2026 and went through on the
    fourth attempt. Counting every failed attempt rather than the newest one
    per finding would have reported three gaps where there were none.
    """
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    for versuch, status_wert in ((1, "permanent_error"), (2, "success")):
        conn.execute(
            """INSERT INTO item_attempts
               (run_id, stufe, object_type, object_id, versuch, status,
                gestartet_am, beendet_am)
               VALUES (?, 'classify', 'finding', 2830, ?, ?,
                       '2026-08-12T10:00:00', '2026-08-12T10:01:00')""",
            (run_id, versuch, status_wert),
        )
    conn.commit()

    assert report._offene_einheiten(conn, run_id) == 0


def _kontakt_umfeld(conn: Any) -> tuple[int, int, int]:
    """Eine Firma, zwei Meldungen: (company_id, fund_a, fund_b)."""
    company_id = conn.execute(
        """INSERT INTO companies (name, name_normalisiert, erstmals_gesehen)
           VALUES ('Testfirma', 'testfirma', '2026-01-01')"""
    ).lastrowid
    funde = []
    for nr, (titel, datum) in enumerate(
        (("Wechsel im Juli", "2026-07-01"), ("Umbau im November", "2026-11-01")), start=1
    ):
        funde.append(
            conn.execute(
                """INSERT INTO findings
                   (company_id, titel, quelle_url, quelle_domain, roh_text, url_hash,
                    inhalt_hash, gefunden_am)
                   VALUES (?, ?, 'https://example.com/x', 'example.com', 'Text', ?, ?, ?)""",
                (company_id, titel, f"u{nr}", f"i{nr}", datum),
            ).lastrowid
        )
    conn.commit()
    return int(company_id), int(funde[0]), int(funde[1])


def _lege_kontakt(
    conn: Any, company_id: int, finding_id: int, name: str, frist: str | None
) -> None:
    conn.execute(
        """INSERT INTO contacts
           (company_id, finding_id, name, name_normalisiert, rolle, quelle_url,
            loeschen_ab, ermittelt_am)
           VALUES (?, ?, ?, ?, 'Geschäftsführer', 'https://example.com/x', ?, '2026-07-02')""",
        (company_id, finding_id, name, name.lower(), frist),
    )
    conn.commit()


def test_ein_kontakt_aus_meldung_a_nennt_bei_meldung_b_seine_herkunft(tmp_path: Path) -> None:
    """Ein Name neben einem anderen Anlass muss seine Herkunft mitbringen.

    Bis zum 16.08.2026 fiel die Funktion wortlos auf „irgendein Kontakt dieser
    Firma" zurück: Der im Juli genannte CFO stand neben einem November-Kandidaten
    zu einem anderen Ereignis, mit einem Quellenlink, der das nicht stützt. Am
    Telefon wurde nach jemandem gefragt, der damit nichts zu tun hatte.

    Seit ADR-0030 wird für jede Zeile gesucht und ein Name 180 Tage gehalten.
    Ihn dann zu verschweigen, weil die Meldung aus einem anderen Monat stammt,
    wäre die zweite Hälfte desselben Fehlers — die Mappe behauptete „kein Name
    im Artikeltext“, obwohl einer vorliegt. Also: zeigen, aber mit Datum.
    """
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    company_id, fund_a, fund_b = _kontakt_umfeld(conn)
    _lege_kontakt(conn, company_id, fund_a, "Juli Person", "2099-01-01")

    # Bei der eigenen Meldung steht der Name ohne Zusatz.
    assert report._ansprechpartner(conn, company_id, fund_a)[0] == "Juli Person"
    # Bei der anderen steht er mit dem Monat, in dem er genannt wurde.
    name, rolle = report._ansprechpartner(conn, company_id, fund_b)
    assert name == "Juli Person (genannt in einer Meldung vom 07/2026)"
    assert rolle == "Geschäftsführer"


def test_ein_abgelaufener_kontakt_wird_nicht_ausgegeben(tmp_path: Path) -> None:
    """Die Frist muss auch gelten, wenn kein Löschlauf lief.

    `scanner report` lässt sich einzeln aufrufen und räumt dabei nicht auf. Eine
    Frist, die nur greift, wenn zufällig eine andere Stufe lief, ist keine.
    """
    from datetime import UTC, datetime

    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    company_id, fund_a, _ = _kontakt_umfeld(conn)
    heute = datetime.now(UTC).date().isoformat()
    _lege_kontakt(conn, company_id, fund_a, "Abgelaufen Person", heute)

    # Am Löschtag selbst ist der Name bereits nicht mehr auszugeben.
    assert report._ansprechpartner(conn, company_id, fund_a) == ("", "")


def test_ein_kontakt_ohne_loeschdatum_wird_nicht_ausgegeben(tmp_path: Path) -> None:
    """Fehlt das Datum, ist die Zeile defekt — und wird nicht angezeigt."""
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    company_id, fund_a, _ = _kontakt_umfeld(conn)
    _lege_kontakt(conn, company_id, fund_a, "Ohne Datum", None)

    assert report._ansprechpartner(conn, company_id, fund_a) == ("", "")


def test_an_approved_row_survives_a_newer_finding_of_the_same_company(tmp_path: Path) -> None:
    """ADR-0031: Freigegeben heisst, die Zeile bleibt — auch neben dem Nachfolger.

    Bis zum 13.09.2026 gewann bei zwei Meldungen zu einem Vorgang die stärkere,
    und die andere verschwand. Hatte der Leser die schwächere freigegeben und
    mit einer Notiz versehen, war beides in der Woche weg, in der eine neue
    Meldung zur selben Firma eintraf — ohne Hinweis, dass es sie je gab.
    """
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    zeile = conn.execute(
        "SELECT id, finding_id FROM assessments ORDER BY konfidenz ASC LIMIT 1"
    ).fetchone()
    alt_assessment, alt_finding = int(zeile["id"]), int(zeile["finding_id"])
    company_id = conn.execute(
        "SELECT company_id FROM findings WHERE id = ?", (alt_finding,)
    ).fetchone()[0]
    firma = conn.execute("SELECT name FROM companies WHERE id = ?", (company_id,)).fetchone()[0]
    # Die neue, stärkere Meldung zur selben Firma.
    neues_finding = conn.execute(
        """INSERT INTO findings
           (company_id, titel, quelle_url, quelle_domain, roh_text, url_hash,
            inhalt_hash, gefunden_am, anlassart, run_id)
           VALUES (?, 'Neue Meldung zur selben Firma', 'https://example.com/neu',
                   'example.com', 'Beleg im Volltext', 'url-neu', 'inhalt-neu', ?,
                   'reorganisation', ?)""",
        (company_id, date.today().isoformat(), run_id),
    ).lastrowid
    assert neues_finding is not None
    conn.execute(
        """INSERT INTO assessments
           (finding_id, stufe, ergebnis, kategorie, konfidenz, begruendung,
            belegzitat, belegzitat_geprueft, modell, prompt_version,
            anlassart, firma_name, firma_status, bewertet_am, run_id)
           VALUES (?, 'classify', 'zielsignal', 'ANBAHNUNG', 0.99, 'Begründung',
                   'Beleg im Volltext', 1, 'test-model', 'classify@neu',
                   'reorganisation', ?, 'geklaert', '2026-08-06', ?)""",
        (neues_finding, firma, run_id),
    )
    conn.execute(
        """INSERT INTO review_decisions
           (assessment_id, entscheidung, begruendung, entschieden_von, entschieden_am)
           VALUES (?, 'freigegeben', 'Lohnt einen Anruf', 'Test', '2026-08-06')""",
        (alt_assessment,),
    )
    conn.commit()

    pfad = report.run(
        conn, run_id, berichte_dir=tmp_path / "behalten", claude_adapter=FakeAdapter()
    )

    mappe = load_workbook(pfad, data_only=False)

    def fundnummern(blattname: str) -> set[int]:
        blatt = mappe[blattname]
        kopf = [zelle.value for zelle in blatt[2]]
        spalte_firma = kopf.index("Unternehmen") + 1
        spalte_nummer = kopf.index("Fund-Nr.") + 1
        return {
            int(str(blatt.cell(z, spalte_nummer).value or 0))
            for z in range(3, blatt.max_row + 1)
            if str(blatt.cell(z, spalte_firma).value or "") == firma
        }

    # Beide Meldungen der Firma stehen in der Mappe, nicht nur die stärkere:
    # die freigegebene im Blatt „In Arbeit“ (ADR-0039), die neue in der Liste.
    assert fundnummern("In Arbeit") == {alt_finding}
    assert fundnummern("Kandidaten") == {neues_finding}


def test_berichtsordner_aus_der_config(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    ziel = tmp_path / "geteilt"
    ziel.mkdir()
    lauf = config_dir / "lauf.yaml"

    lauf.write_text(f"berichte_ordner: '{ziel.as_posix()}'\n", encoding="utf-8")
    assert report.berichte_ordner(config_dir) == ziel

    lauf.write_text("berichte_ordner: ''\n", encoding="utf-8")
    assert report.berichte_ordner(config_dir) == report.BERICHTE_DIR

    lauf.write_text(f"berichte_ordner: '{(tmp_path / 'fehlt').as_posix()}'\n", encoding="utf-8")
    with pytest.raises(report.BerichtsordnerFehlt, match="synchronisiert"):
        report.berichte_ordner(config_dir)


def _liste_und_aussortiert(pfad: Path) -> tuple[list[dict[str, Any]], str]:
    """Rows of all three work sheets (ADR-0039), and the "Aussortiert" text."""
    mappe = load_workbook(pfad, data_only=False)
    zeilen: list[dict[str, Any]] = []
    for name in ("Kandidaten", "In Arbeit", "Archiv"):
        blatt = mappe[name]
        kopfzeile = next(z for z in range(1, 6) if blatt.cell(z, 1).value == "Rang")
        kopf = [str(zelle.value) for zelle in blatt[kopfzeile]]
        zeilen += [
            dict(zip(kopf, z, strict=False))
            for z in blatt.iter_rows(min_row=kopfzeile + 1, values_only=True)
            if z[0] is not None
        ]
    aussortiert = " ".join(
        str(zelle or "") for z in mappe["Aussortiert"].iter_rows(values_only=True) for zelle in z
    )
    return zeilen, aussortiert


def _bewertung_id(conn: Any, name: str) -> int:
    return int(
        conn.execute(
            "SELECT id FROM assessments WHERE firma_name = ? AND stufe = 'classify'", (name,)
        ).fetchone()[0]
    )


def _finding_id(conn: Any, name: str) -> int:
    return int(
        conn.execute(
            "SELECT finding_id FROM assessments WHERE firma_name = ? AND stufe = 'classify'",
            (name,),
        ).fetchone()[0]
    )


def _entscheide(conn: Any, name: str, entscheidung: str, grund: str | None = None) -> None:
    conn.execute(
        """INSERT INTO review_decisions
           (assessment_id, entscheidung, begruendung, entschieden_von, entschieden_am)
           VALUES (?, ?, 'Test', 'Test', '2026-08-06')""",
        (_bewertung_id(conn, name), entscheidung),
    )
    if grund is not None:
        conn.execute(
            """INSERT INTO review_gruende (finding_id, grund, erfasst_von, erfasst_am)
               VALUES (?, ?, 'Test', '2026-08-06')""",
            (_finding_id(conn, name), grund),
        )


def test_firmenschluessel_ignoriert_rechtsform_und_fuellwoerter() -> None:
    fuell = ["gruppe", "group", "holding", "familienunternehmens", "co"]
    assert report.firmenschluessel("Dr. Beckmann Group", fuell) == report.firmenschluessel(
        "Dr. Beckmann", fuell
    )
    assert report.firmenschluessel(
        "Laurens Spethmann Holding AG & Co. KG", fuell
    ) == report.firmenschluessel("Laurens-Spethmann-Holding", fuell)
    assert report.firmenschluessel("Fiege Digital", fuell) != report.firmenschluessel(
        "Fiege-Gruppe", fuell
    )
    # Ein Name nur aus Füllwörtern behält sie, statt leer zu werden.
    assert report.firmenschluessel("Holding", fuell) == "holding"


def test_freigabe_ueberlebt_spaeteren_regelausschluss(tmp_path: Path) -> None:
    """ADR-0031: a later rules pass (age limit) must not drop a released row."""
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    _entscheide(conn, "Firma 4 GmbH", "freigegeben")
    for name in ("Firma 4 GmbH", "Firma 5 GmbH"):
        conn.execute(
            """INSERT INTO assessments
               (finding_id, stufe, ergebnis, begruendung, firma_name, bewertet_am, run_id)
               VALUES (?, 'rules', 'ausgeschlossen',
                       'regel_alter_ueberschritten: Meldung ist 27 Tage alt, Grenze sind 14',
                       ?, '2026-08-07', ?)""",
            (_finding_id(conn, name), name, run_id),
        )
    conn.commit()

    pfad = report.run(conn, run_id, berichte_dir=tmp_path / "b", claude_adapter=FakeAdapter())
    zeilen, aussortiert = _liste_und_aussortiert(pfad)
    firmen = {z["Unternehmen"] for z in zeilen}
    assert "Firma 4 GmbH" in firmen
    assert "Firma 5 GmbH" not in firmen
    assert "Firma 5 GmbH" in aussortiert


def test_ablehnung_mit_firmengrund_gilt_fuer_naechste_meldung(tmp_path: Path) -> None:
    """ADR-0037: "zu klein" holds for the company, "kein Anlass" only for the article."""
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    # Zweite Meldung zu Firma 2 (zu klein) und Firma 3 (kein Anlass), unter
    # einer anderen Schreibweise des Namens.
    for name, neuer_name in (("Firma 2 GmbH", "Firma 2 Gruppe"), ("Firma 3 GmbH", "Firma 3")):
        company_id = conn.execute(
            "INSERT INTO companies (name, name_normalisiert, erstmals_gesehen) "
            "VALUES (?, ?, '2026-08-06')",
            (neuer_name, f"{neuer_name.lower()} zweitname"),
        ).lastrowid
        finding_id = conn.execute(
            """INSERT INTO findings (company_id, titel, quelle_url, quelle_domain, roh_text,
                   url_hash, inhalt_hash, gefunden_am, anlassart, run_id)
               VALUES (?, 'Neu', ?, 'example.com', 'Beleg im Volltext', ?, ?, ?,
                       'reorganisation', ?)""",
            (
                company_id,
                f"https://example.com/neu/{name}",
                f"neu-{name}",
                f"neu-inhalt-{name}",
                date.today().isoformat(),
                run_id,
            ),
        ).lastrowid
        conn.execute(
            """INSERT INTO assessments
               (finding_id, stufe, ergebnis, kategorie, konfidenz, begruendung, belegzitat,
                belegzitat_geprueft, modell, prompt_version, anlassart, firma_name,
                firma_status, bewertet_am, run_id)
               VALUES (?, 'classify', 'zielsignal', 'ANBAHNUNG', 0.9, 'Begründung',
                       'Beleg im Volltext', 1, 'test-model', 'classify@test',
                       'reorganisation', ?, 'geklaert', '2026-08-06', ?)""",
            (finding_id, neuer_name, run_id),
        )
    _entscheide(conn, "Firma 2 GmbH", "abgelehnt", "zu_klein")
    _entscheide(conn, "Firma 3 GmbH", "abgelehnt", "kein_anlass")
    conn.commit()

    pfad = report.run(conn, run_id, berichte_dir=tmp_path / "b", claude_adapter=FakeAdapter())
    zeilen, aussortiert = _liste_und_aussortiert(pfad)
    firmen = {z["Unternehmen"] for z in zeilen}
    assert "Firma 2 Gruppe" not in firmen
    assert "Firma früher abgelehnt: zu klein" in aussortiert
    assert "Firma 3" in firmen


def test_eine_zeile_je_firma_und_kein_szenario_bei_sonstigem_anlass(tmp_path: Path) -> None:
    """ADR-0037: one row per company; occasion "sonstiges" goes to "Aussortiert"."""
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    # Zwei Firmen, die in Wahrheit eine sind: Firma 7 heisst jetzt wie Firma 6,
    # mit Zusatz „Holding“. Die besser bewertete Zeile bleibt.
    conn.execute("UPDATE companies SET name = 'Firma 6 Holding GmbH' WHERE name = 'Firma 7 GmbH'")
    conn.execute("UPDATE assessments SET anlassart = 'sonstiges' WHERE firma_name = 'Firma 8 GmbH'")
    # Freigegeben bleibt auch bei sonstigem Anlass (ADR-0031).
    conn.execute("UPDATE assessments SET anlassart = 'sonstiges' WHERE firma_name = 'Firma 9 GmbH'")
    _entscheide(conn, "Firma 9 GmbH", "freigegeben")
    conn.commit()

    pfad = report.run(conn, run_id, berichte_dir=tmp_path / "b", claude_adapter=FakeAdapter())
    zeilen, aussortiert = _liste_und_aussortiert(pfad)
    firmen = [z["Unternehmen"] for z in zeilen]
    assert firmen.count("Firma 6 Holding GmbH") + firmen.count("Firma 6 GmbH") == 1
    assert "eine Zeile je Firma (ADR-0037)" in aussortiert
    assert "Firma 8 GmbH" not in firmen
    assert "kein Szenario (ADR-0037)" in aussortiert
    assert "Firma 9 GmbH" in firmen
    assert {z["Transformationsszenario"] for z in zeilen} <= {
        "Transformation anstehend",
        "Transformation abgeschlossen",
        "Transformation gescheitert / Krise",
        "kein Szenario erkennbar",
    }


def _ohne_gegenstand(conn: Any, firma_name: str, run_id: int) -> None:
    """Mark the finding behind firma_name as "no single company" (identify verdict)."""
    (finding_id,) = conn.execute(
        "SELECT finding_id FROM assessments WHERE firma_name = ? AND stufe = 'classify'",
        (firma_name,),
    ).fetchone()
    conn.execute("UPDATE findings SET company_id = NULL WHERE id = ?", (finding_id,))
    conn.execute(
        """INSERT INTO finding_companies
           (finding_id, company_id, firmenname, quelle, ist_gegenstand, konfidenz,
            begruendung, prompt_version, erkannt_am, run_id)
           VALUES (?, NULL, NULL, 'ki', 0, 'hoch', 'Branchenmeldung', 'identify@test',
                   '2026-12-05T00:00:00+00:00', ?)""",
        (finding_id, run_id),
    )


def test_meldung_ohne_einzelne_firma_steht_unter_aussortiert(tmp_path: Path) -> None:
    """ADR-0038: an explicit "no subject company" verdict leaves the list."""
    conn = connect(tmp_path / "scanner.db")
    init_schema(conn)
    run_id = _seed(conn)
    _ohne_gegenstand(conn, "Firma 8 GmbH", run_id)
    # Freigegeben bleibt auch ohne einzelne Firma (ADR-0031).
    _ohne_gegenstand(conn, "Firma 9 GmbH", run_id)
    _entscheide(conn, "Firma 9 GmbH", "freigegeben")
    conn.commit()

    pfad = report.run(conn, run_id, berichte_dir=tmp_path / "b", claude_adapter=FakeAdapter())
    zeilen, aussortiert = _liste_und_aussortiert(pfad)
    firmen = [z["Unternehmen"] for z in zeilen]
    assert "Firma 8 GmbH" not in firmen
    assert "keine einzelne Firma (ADR-0038)" in aussortiert
    assert "Firma 9 GmbH" in firmen


def test_branche_kommt_lesbar_aus_dem_firmenblock() -> None:
    roh = (
        "[armenakis: dringlichkeit=ja, angemessenheit=nein] "
        "[firma: hauptsitz_de=ja; groessenklasse=gross; eigentuemer=familie; "
        "insolvenz=nein; branche=maschinenbau_industrie; hr_funktion=unbekannt; "
        "coaching_offenheit=kein_hinweis] Neuer Vorstand kündigt Kulturprogramm an."
    )
    assert report.branche_aus_begruendung(roh) == "Maschinen- und Anlagenbau"
    assert report.branche_aus_begruendung(roh.replace("maschinenbau_industrie", "unbekannt")) == (
        "nicht erkennbar"
    )
    # Ältere Bewertungen ohne Firmenblock bekommen eine leere Zelle, keine geratene Branche.
    assert report.branche_aus_begruendung("Nur Freitext ohne Merkmale.") == ""
    assert report.branche_aus_begruendung(None) == ""
