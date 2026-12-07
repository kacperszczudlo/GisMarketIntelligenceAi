"""Multi-source tender aggregation, relevance filtering, and persistence for INSPE-PROJEKT."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from typing import Dict, List, Optional, Sequence, Tuple

from src.ingestion.client import EZamowieniaClient
from src.ingestion.models import TenderNotice
from src.ingestion.sources.baza_konkurencyjnosci import BazaKonkurencyjnosciClient
from src.ingestion.sources.platforma_zakupowa import PlatformaZakupowaClient
from src.ingestion.sources.ted_europa import TedEuropaClient
from src.ingestion.targeting import (
    ALL_TARGETED_CPV_8DIGIT,
    ALL_TARGETED_CPV_CODES,
    TARGETED_SEARCH_QUERIES,
    RelevanceResult,
    score_tender_relevance,
)

logger = logging.getLogger(__name__)

VALID_SOURCES = ("ezamowienia", "bk", "ted", "platformazakupowa")


@dataclass
class ScoredTender:
    """TenderNotice paired with its source tag and INSPE-PROJEKT relevance score."""

    source: str
    notice: TenderNotice
    relevance: RelevanceResult


class MultiSourceIngestor:
    """Fetches, deduplicates, and filters tenders across Polish & EU procurement portals."""

    def __init__(
        self,
        ezam_client: Optional[EZamowieniaClient] = None,
        bk_client: Optional[BazaKonkurencyjnosciClient] = None,
        ted_client: Optional[TedEuropaClient] = None,
        pz_client: Optional[PlatformaZakupowaClient] = None,
    ) -> None:
        self.ezam_client = ezam_client or EZamowieniaClient()
        self.bk_client = bk_client or BazaKonkurencyjnosciClient()
        self.ted_client = ted_client or TedEuropaClient()
        self.pz_client = pz_client or PlatformaZakupowaClient()

    @staticmethod
    def _notice_body(notice: TenderNotice) -> str:
        return "\n".join(att.raw_markdown or "" for att in notice.attachments)

    async def fetch_all(
        self,
        sources: Sequence[str] = VALID_SOURCES,
        days_back: int = 30,
        limit_per_query: int = 10,
        min_score: float = 2.0,
        cpv_codes: Optional[Sequence[str]] = None,
        search_queries: Optional[Sequence[str]] = None,
    ) -> Tuple[List[ScoredTender], Dict[str, int]]:
        """Fetches tenders from selected sources and filters by INSPE-PROJEKT relevance.

        Returns:
            Tuple of (sorted list of relevant ScoredTender, raw counts per source).
        """
        raw_pairs: List[Tuple[str, TenderNotice]] = []
        stats: Dict[str, int] = {}
        cpvs = list(cpv_codes or ALL_TARGETED_CPV_CODES)
        queries = list(search_queries or TARGETED_SEARCH_QUERIES)
        date_from = (datetime.now(timezone.utc) - timedelta(days=days_back)).strftime("%Y-%m-%dT00:00:00")

        if "ezamowienia" in sources:
            try:
                ez_notices = await self.ezam_client.fetch_notices_multi_cpv(
                    cpv_codes=cpvs,
                    limit_per_cpv=limit_per_query,
                    date_from=date_from,
                )
                stats["ezamowienia"] = len(ez_notices)
                raw_pairs.extend(("ezamowienia", n) for n in ez_notices)
            except Exception as exc:
                logger.warning("e-Zamowienia multi-source fetch failed: %s", exc)
                stats["ezamowienia"] = 0

        if "bk" in sources:
            try:
                bk_notices = await self.bk_client.fetch_targeted(
                    queries=queries,
                    limit_per_query=limit_per_query,
                )
                stats["bk"] = len(bk_notices)
                raw_pairs.extend(("bk", n) for n in bk_notices)
            except Exception as exc:
                logger.warning("Baza Konkurencyjnosci fetch failed: %s", exc)
                stats["bk"] = 0

        if "ted" in sources:
            try:
                ted_cpvs = [c.split("-")[0] for c in cpvs] if cpv_codes else ALL_TARGETED_CPV_8DIGIT
                ted_notices = await self.ted_client.fetch_polish_notices(
                    cpv_8digit_codes=ted_cpvs,
                    days_back=days_back,
                    limit=max(limit_per_query * 3, 30),
                )
                stats["ted"] = len(ted_notices)
                raw_pairs.extend(("ted", n) for n in ted_notices)
            except Exception as exc:
                logger.warning("TED Europa fetch failed: %s", exc)
                stats["ted"] = 0

        if "platformazakupowa" in sources:
            try:
                pz_notices = await self.pz_client.fetch_latest_hourly()
                stats["platformazakupowa"] = len(pz_notices)
                raw_pairs.extend(("platformazakupowa", n) for n in pz_notices)
            except Exception as exc:
                logger.warning("platformazakupowa.pl fetch failed: %s", exc)
                stats["platformazakupowa"] = 0

        seen_ids: set[str] = set()
        scored: List[ScoredTender] = []
        for source, notice in raw_pairs:
            if notice.ocds_id in seen_ids:
                continue
            seen_ids.add(notice.ocds_id)

            rel = score_tender_relevance(
                title=notice.title,
                description=self._notice_body(notice),
                cpv_codes=notice.cpv_codes,
                min_score=min_score,
            )
            if rel.is_relevant:
                scored.append(ScoredTender(source=source, notice=notice, relevance=rel))

        scored.sort(key=lambda item: item.relevance.score, reverse=True)
        return scored, stats

    def save_all(self, scored_tenders: Sequence[ScoredTender]) -> int:
        """Persists relevant TenderNotices into PostgreSQL via EZamowieniaClient.save_notice_to_db."""
        saved = 0
        for item in scored_tenders:
            self.ezam_client.save_notice_to_db(item.notice)
            saved += 1
        return saved
