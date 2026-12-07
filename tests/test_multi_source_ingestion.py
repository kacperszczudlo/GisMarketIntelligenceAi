"""Tests for INSPE-PROJEKT targeting profile, relevance scoring, and multi-source tender ingestion."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.cli import create_cli_parser
from src.ingestion.aggregator import MultiSourceIngestor
from src.ingestion.client import EZamowieniaClient
from src.ingestion.models import TenderNotice
from src.ingestion.sources.baza_konkurencyjnosci import BazaKonkurencyjnosciClient
from src.ingestion.sources.platforma_zakupowa import PlatformaZakupowaClient
from src.ingestion.sources.ted_europa import TedEuropaClient
from src.ingestion.targeting import (
    ALL_TARGETED_CPV_CODES,
    INSPE_CPV_GROUPS,
    score_tender_relevance,
)


class TestTargetingAndRelevance:
    def test_cpv_groups_cover_core_inspe_services(self):
        assert "71631480-8" in INSPE_CPV_GROUPS["roads_bridges_inspections"]
        assert "71631450-9" in INSPE_CPV_GROUPS["roads_bridges_inspections"]
        assert "71410000-5" in INSPE_CPV_GROUPS["spatial_planning"]
        assert "72212224-5" in INSPE_CPV_GROUPS["gis_sip_geodesy"]
        assert "71354300-7" in INSPE_CPV_GROUPS["gis_sip_geodesy"]
        assert len(ALL_TARGETED_CPV_CODES) >= 20

    def test_scores_road_inspection_and_ediom_high(self):
        res = score_tender_relevance(
            title="Przegląd okresowy dróg gminnych i obiektów mostowych oraz aktualizacja ewidencji dróg",
            cpv_codes=["71631480-8", "71631450-9"],
        )
        assert res.is_relevant is True
        assert res.score >= 8.0
        assert "Przeglądy Dróg" in res.matched_categories
        assert "Ewidencja Dróg (EDiOM)" in res.matched_categories

    def test_scores_sip_and_pog_high(self):
        res = score_tender_relevance(
            title="Wdrożenie Systemu Informacji Przestrzennej (SIP), portalu mapowego oraz Planu Ogólnego Gminy",
            cpv_codes=["71410000-5", "72212224-5"],
        )
        assert res.is_relevant is True
        assert "GIS / SIP" in res.matched_categories
        assert "Planowanie Przestrzenne (POG)" in res.matched_categories

    def test_filters_out_road_cleaning_and_legal_noise(self):
        cleaning = score_tender_relevance(
            title="Nadzór nad realizacją usługi letniego oczyszczania dróg w granicach miasta",
            cpv_codes=["71631480-8"],
        )
        assert cleaning.is_relevant is False

        legal = score_tender_relevance(
            title="Usługi doradztwa informatyczno-prawnego w zakresie IT dla Urzędu Regulacji Energetyki",
            cpv_codes=["72220000-3", "79111000-5"],
        )
        assert legal.is_relevant is False


class TestBazaKonkurencyjnosciClient:
    def test_normalize_advertisement(self):
        client = BazaKonkurencyjnosciClient()
        notice = client.normalize_advertisement(
            {
                "id": "299247",
                "title": "Budowa systemu zarządzania sieciami wodociągowo-kanalizacyjnymi GIS",
                "content": "Wdrożenie SIP i portalu mapowego. CPV: 72212224-5.",
                "advertiser_name": "MSK sp. z o.o. w Imielinie",
                "publication_date": "2026-11-27",
                "submission_deadline": "2026-12-18 10:00:00",
                "fulfillment_place": "Imielin, śląskie",
            }
        )
        assert notice.ocds_id == "bk-299247"
        assert notice.voivodeship == "Śląskie"
        assert "72212224-5" in notice.cpv_codes
        assert notice.attachments[0].url == "https://bazakonkurencyjnosci.funduszeeuropejskie.gov.pl/ogloszenia/299247"

    def test_normalize_advertisement_with_compact_enrichment(self):
        client = BazaKonkurencyjnosciClient()
        notice = client.normalize_advertisement(
            {
                "id": "299247",
                "title": "Budowa systemu GIS wod-kan",
                "content": "Skrót",
                "advertiser_name": "MSK sp. z o.o.",
                "publication_date": "2026-11-27",
                "submission_deadline": "2026-12-18 10:00:00",
                "fulfillment_place": "Imielin, śląskie",
            },
            compact={
                "orders": [{"estimated_value": 150000.0, "order_items": [{"description": "Pełny opis OPZ z /compact"}]}],
                "contact_persons": [{"forename": "Jan", "surname": "Kowalski", "phone_number": "123", "email": "jan@example.pl"}],
                "terms_of_contract_change": "Zgodnie z umową",
                "attachments": [{"id": 99, "name": "Zapytanie_ofertowe.pdf"}],
            },
        )
        assert notice.estimated_budget_pln == 150000.0
        md = notice.attachments[0].raw_markdown or ""
        assert "Pełny opis OPZ z /compact" in md
        assert "Jan Kowalski" in md
        assert "Zapytanie_ofertowe.pdf" in md


class TestTedEuropaClient:
    def test_normalize_notice_pol_dict(self):
        client = TedEuropaClient()
        notice = client.normalize_notice(
            {
                "publication-number": "123456-2026",
                "notice-title": {"pol": ["Wykonanie ewidencji dróg oraz fotorejestracji pasa drogowego"]},
                "buyer-name": {"pol": ["Zarząd Dróg Wojewódzkich w Krakowie"]},
                "publication-date": "2026-11-20+01:00",
                "classification-cpv": ["71631480", "71355100"],
            }
        )
        assert notice.ocds_id == "ted-123456-2026"
        assert "ewidencji dróg" in notice.title
        assert notice.municipality_name == "Zarząd Dróg Wojewódzkich w Krakowie"
        assert notice.voivodeship == "Polska (TED UE)"
        assert notice.attachments[0].url == "https://ted.europa.eu/pl/notice/-/detail/123456-2026"


class TestPlatformaZakupowaClient:
    def test_normalize_csv_row_includes_required_attribution(self):
        client = PlatformaZakupowaClient()
        notice = client.normalize_row(
            {
                "id_zapytania": "987654",
                "nazwa": "Wykonanie okresowego przeglądu dróg gminnych i obiektów mostowych",
                "firma_wystawiajaca": "Gmina Testowa",
                "link": "https://platformazakupowa.pl/transakcja/987654",
                "data_rozpoczecia": "2026-12-01 08:00:00",
                "data_zakonczenia": "2026-12-15 12:00:00",
                "przedmiot_zapytania": "Kontrola okresowa dróg (71631480-8)",
                "opis_i_specyfikacja": "Książka drogi i fotorejestracja",
                "wymagania_dodatkowe": "Uprawnienia budowlane drogowe",
            }
        )
        assert notice is not None
        assert notice.ocds_id == "pz-987654"
        assert "71631480-8" in notice.cpv_codes
        assert "platformazakupowa.pl" in (notice.attachments[0].raw_markdown or "")


class TestMultiSourceIngestor:
    @pytest.mark.asyncio
    async def test_fetch_all_deduplicates_and_filters_noise(self):
        now = datetime.now(timezone.utc)
        relevant = TenderNotice(
            ocds_id="ocds-1",
            title="Modernizacja EGiB i BDOT500 oraz wdrożenie SIP",
            municipality_name="Gmina A",
            voivodeship="Małopolskie",
            cpv_codes=["71354300-7"],
            date_published=now,
            date_deadline=now,
        )
        noise = TenderNotice(
            ocds_id="ocds-2",
            title="Dostawa paliw i mebli biurowych",
            municipality_name="Gmina B",
            voivodeship="Małopolskie",
            cpv_codes=["72220000-3"],
            date_published=now,
            date_deadline=now,
        )

        ezam = MagicMock(spec=EZamowieniaClient)
        ezam.fetch_notices_multi_cpv = AsyncMock(return_value=[relevant, noise])
        bk = MagicMock(spec=BazaKonkurencyjnosciClient)
        bk.fetch_targeted = AsyncMock(return_value=[relevant])  # duplicate ocds_id
        ted = MagicMock(spec=TedEuropaClient)
        ted.fetch_polish_notices = AsyncMock(return_value=[])
        pz = MagicMock(spec=PlatformaZakupowaClient)
        pz.fetch_latest_hourly = AsyncMock(return_value=[])

        ingestor = MultiSourceIngestor(ezam_client=ezam, bk_client=bk, ted_client=ted, pz_client=pz)
        scored, stats = await ingestor.fetch_all(limit_per_query=5, min_score=2.0)

        assert stats == {"ezamowienia": 2, "bk": 1, "ted": 0, "platformazakupowa": 0}
        assert len(scored) == 1
        assert scored[0].notice.ocds_id == "ocds-1"


def test_cli_ingest_supports_targeted_flags():
    parser = create_cli_parser()
    args = parser.parse_args(["ingest", "--targeted", "--source", "all", "--days", "14", "--min-score", "3.0"])
    assert args.targeted is True
    assert args.source == "all"
    assert args.days == 14
    assert args.min_score == 3.0
