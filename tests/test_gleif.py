from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from scanner.gleif import _ist_deutschland, _klassifiziere_ereignis, _zeile_zu_fund

# Relative, not fixed -- see tests/test_classify.py's note on why a hard-coded
# date silently expires once it falls outside config/lauf.yaml's max_alter_tage.
_VOR_DREI_TAGEN = (date.today() - timedelta(days=3)).isoformat() + "T00:00:00+02:00"
_LETZTES_UPDATE = (date.today() - timedelta(days=1)).isoformat() + "T10:00:00.000+02:00"


def _basiszeile(**overrides: str) -> dict[str, str]:
    """A minimal ACTIVE German CDF 3.1 row, as csv.DictReader would hand it back."""
    zeile: dict[str, str] = {
        "LEI": "391200TESTLEI0000001",
        "Entity.LegalName": "Beispiel GmbH",
        "Entity.LegalAddress.Country": "DE",
        "Entity.HeadquartersAddress.Country": "DE",
        "Entity.LegalAddress.City": "Musterstadt",
        "Entity.LegalForm.EntityLegalFormCode": "2HBR",
        "Entity.EntityStatus": "ACTIVE",
        "Registration.LastUpdateDate": _LETZTES_UPDATE,
    }
    zeile.update(overrides)
    return zeile


def test_umfirmierung_wird_erkannt() -> None:
    zeile = _basiszeile(
        **{
            "Entity.LegalName": "Muster Industrie SE",
            "Entity.OtherEntityNames.OtherEntityName.1": "Musterwerke GmbH",
            "Entity.OtherEntityNames.OtherEntityName.1.type": "PREVIOUS_LEGAL_NAME",
            "Entity.LegalEntityEvents.LegalEntityEvent.1.LegalEntityEventType": "CHANGE_LEGAL_NAME",
            "Entity.LegalEntityEvents.LegalEntityEvent.1.LegalEntityEventEffectiveDate": (
                _VOR_DREI_TAGEN
            ),
        }
    )
    ereignis = _klassifiziere_ereignis(zeile)
    assert ereignis is not None
    assert ereignis.art == "umfirmierung"
    assert ereignis.anlassart == "reorganisation"
    assert "Musterwerke GmbH firmiert seit dem" in ereignis.titel
    assert "als Muster Industrie SE" in ereignis.titel
    assert "Umfirmierung" in ereignis.roh_text
    assert "Amtlicher Registerdatensatz" in ereignis.roh_text


def test_fusion_mit_nachfolger_wird_erkannt() -> None:
    zeile = _basiszeile(
        **{
            "Entity.LegalName": "Beispiel AG",
            "Entity.EntityStatus": "INACTIVE",
            "Entity.SuccessorEntity.1.SuccessorLEI": "391200TESTLEI0000002",
            "Entity.SuccessorEntity.1.SuccessorEntityName": "Nachfolger GmbH",
            "Entity.LegalEntityEvents.LegalEntityEvent.1.LegalEntityEventType": (
                "MERGERS_AND_ACQUISITIONS"
            ),
            "Entity.LegalEntityEvents.LegalEntityEvent.1.LegalEntityEventEffectiveDate": (
                _VOR_DREI_TAGEN
            ),
        }
    )
    ereignis = _klassifiziere_ereignis(zeile)
    assert ereignis is not None
    assert ereignis.art == "fusion"
    assert ereignis.anlassart == "fusion"
    assert ereignis.titel == (
        f"Beispiel AG wurde zum {_VOR_DREI_TAGEN[8:10]}.{_VOR_DREI_TAGEN[5:7]}."
        f"{_VOR_DREI_TAGEN[0:4]} mit der Nachfolger GmbH verschmolzen"
    )
    assert "Nachfolger GmbH" in ereignis.roh_text
    assert "391200TESTLEI0000002" in ereignis.roh_text


def test_aufloesung_ohne_nachfolger_wird_erkannt() -> None:
    zeile = _basiszeile(
        **{
            "Entity.LegalName": "Alte Werkstatt eG",
            "Entity.EntityStatus": "INACTIVE",
            "Entity.LegalEntityEvents.LegalEntityEvent.1.LegalEntityEventType": "DISSOLUTION",
            "Entity.LegalEntityEvents.LegalEntityEvent.1.LegalEntityEventEffectiveDate": (
                _VOR_DREI_TAGEN
            ),
        }
    )
    ereignis = _klassifiziere_ereignis(zeile)
    assert ereignis is not None
    assert ereignis.art == "aufloesung"
    # Auflösung/Liquidation passt zu keiner benannten Anlassart -- dokumentierte
    # Abweichung, siehe Modulkopf von scanner/gleif.py.
    assert ereignis.anlassart == "sonstiges"
    assert "aufgelöst (Auflösung)" in ereignis.titel
    assert "kein Nachfolger eingetragen" in ereignis.roh_text


def test_rechtsformwechsel_wird_erkannt() -> None:
    zeile = _basiszeile(
        **{
            "Entity.LegalName": "Langhammer Beteiligungs GmbH",
            "Entity.OtherEntityNames.OtherEntityName.1": (
                "Langhammer Holding UG (haftungsbeschränkt)"
            ),
            "Entity.OtherEntityNames.OtherEntityName.1.type": "PREVIOUS_LEGAL_NAME",
            "Entity.LegalEntityEvents.LegalEntityEvent.1.LegalEntityEventType": (
                "CHANGE_LEGAL_FORM"
            ),
            "Entity.LegalEntityEvents.LegalEntityEvent.1.LegalEntityEventEffectiveDate": (
                _VOR_DREI_TAGEN
            ),
            "Entity.LegalEntityEvents.LegalEntityEvent.2.LegalEntityEventType": (
                "CHANGE_LEGAL_NAME"
            ),
            "Entity.LegalEntityEvents.LegalEntityEvent.2.LegalEntityEventEffectiveDate": (
                _VOR_DREI_TAGEN
            ),
        }
    )
    ereignis = _klassifiziere_ereignis(zeile)
    assert ereignis is not None
    # Muss vor der reinen Umfirmierung gewinnen, obwohl beide Ereignistypen
    # vorliegen -- siehe Priorität 3 vor 4 im Modulkopf.
    assert ereignis.art == "rechtsformwechsel"
    assert ereignis.anlassart == "reorganisation"
    assert "Langhammer Holding UG (haftungsbeschränkt)" in ereignis.titel
    assert "Rechtsformwechsel" in ereignis.roh_text


def test_gegenbeispiel_aktive_firma_ohne_ereignis_wird_nicht_erkannt() -> None:
    """Eine aktive Firma ohne PREVIOUS_LEGAL_NAME und ohne Events ist kein Fund."""
    zeile = _basiszeile()
    assert _klassifiziere_ereignis(zeile) is None


def test_gegenbeispiel_inaktive_firma_ohne_grund_und_ohne_nachfolger() -> None:
    """INACTIVE ohne erkennbaren Aufloesungsgrund und ohne Nachfolger: kein Fund,
    nicht geraten (mirrors ADR-0016's lookup-not-judgement)."""
    zeile = _basiszeile(
        **{
            "Entity.EntityStatus": "INACTIVE",
            "Entity.LegalEntityEvents.LegalEntityEvent.1.LegalEntityEventType": (
                "CHANGE_HQ_ADDRESS"
            ),
        }
    )
    assert _klassifiziere_ereignis(zeile) is None


def test_nicht_de_eintrag_wird_herausgefiltert() -> None:
    zeile = _basiszeile(
        **{
            "Entity.LegalAddress.Country": "FR",
            "Entity.HeadquartersAddress.Country": "FR",
            "Entity.OtherEntityNames.OtherEntityName.1": "Ancien Nom SARL",
            "Entity.OtherEntityNames.OtherEntityName.1.type": "PREVIOUS_LEGAL_NAME",
        }
    )
    assert _ist_deutschland(zeile) is False
    jetzt_iso = "2026-08-23T10:00:00+00:00"
    statistik: Counter[str] = Counter()
    assert _zeile_zu_fund(zeile, jetzt_iso, statistik) is None
    assert statistik["de"] == 0


def test_zeile_zu_fund_liefert_vollstaendigen_rohfund() -> None:
    zeile = _basiszeile(
        **{
            "LEI": "391200TESTLEI0000009",
            "Entity.LegalName": "Muster Industrie SE",
            "Entity.OtherEntityNames.OtherEntityName.1": "Musterwerke GmbH",
            "Entity.OtherEntityNames.OtherEntityName.1.type": "PREVIOUS_LEGAL_NAME",
        }
    )
    jetzt_iso = "2026-08-23T10:00:00+00:00"
    statistik: Counter[str] = Counter()
    fund = _zeile_zu_fund(zeile, jetzt_iso, statistik)
    assert fund is not None
    assert fund.quelle_url == "https://search.gleif.org/#/record/391200TESTLEI0000009"
    assert fund.quelle_domain == "gleif.org"
    assert fund.suchauftrag_id == "gleif:umfirmierung"
    assert fund.gefunden_am == jetzt_iso
    assert statistik["de"] == 1
    assert statistik["ereignis:umfirmierung"] == 1
