"""Async client for Baza Konkurencyjności (bazakonkurencyjnosci.funduszeeuropejskie.gov.pl)."""

from datetime import datetime, timezone
import hashlib
import logging
import re
from typing import Any, Dict, List, Optional, Sequence
import httpx

from src.ingestion.models import AttachmentMetadata, TenderNotice
from src.ingestion.rate_limiter import LeakyBucketRateLimiter

logger = logging.getLogger(__name__)

_VOIVODESHIP_NORMALIZE = {
    "dolnośląskie": "Dolnośląskie",
    "kujawsko-pomorskie": "Kujawsko-Pomorskie",
    "lubelskie": "Lubelskie",
    "lubuskie": "Lubuskie",
    "łódzkie": "Łódzkie",
    "małopolskie": "Małopolskie",
    "mazowieckie": "Mazowieckie",
    "opolskie": "Opolskie",
    "podkarpackie": "Podkarpackie",
    "podlaskie": "Podlaskie",
    "pomorskie": "Pomorskie",
    "śląskie": "Śląskie",
    "świętokrzyskie": "Świętokrzyskie",
    "warmińsko-mazurskie": "Warmińsko-Mazurskie",
    "wielkopolskie": "Wielkopolskie",
    "zachodniopomorskie": "Zachodniopomorskie",
}


def _parse_bk_datetime(raw: Optional[str], fallback: Optional[datetime] = None) -> datetime:
    if not raw:
        return fallback or datetime.now(timezone.utc)
    text = str(raw).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(text[:19], fmt)
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return fallback or datetime.now(timezone.utc)


def _extract_voivodeship(fulfillment_place: Optional[str]) -> str:
    if not fulfillment_place:
        return "Polska"
    lower = fulfillment_place.lower()
    for key, canonical in _VOIVODESHIP_NORMALIZE.items():
        if key in lower:
            return canonical
    return fulfillment_place.split(",")[-1].strip() or "Polska"


class BazaKonkurencyjnosciClient:
    """Asynchronous client for Baza Konkurencyjności public JSON REST API."""

    BASE_URL = "https://bazakonkurencyjnosci.funduszeeuropejskie.gov.pl/api"

    def __init__(
        self,
        base_url: str = BASE_URL,
        rate_limiter: Optional[LeakyBucketRateLimiter] = None,
        timeout: float = 25.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.limiter = rate_limiter or LeakyBucketRateLimiter(max_requests=25, period_seconds=60.0)
        self.timeout = timeout
        self.headers = {
            "User-Agent": "GisMarketIntelligence/1.0 (Polish Procurement Research)",
            "Accept": "application/json",
        }

    def normalize_advertisement(self, raw: Dict[str, Any]) -> TenderNotice:
        """Converts a Baza Konkurencyjności JSON item into a TenderNotice."""
        ad_id = str(raw.get("id") or "UNKNOWN")
        ocds_id = f"bk-{ad_id}"
        title = str(raw.get("title") or "Ogłoszenie Baza Konkurencyjności").strip()
        municipality = str(raw.get("advertiser_name") or "Zamawiający (BK)").strip()
        voivodeship = _extract_voivodeship(raw.get("fulfillment_place"))

        pub_dt = _parse_bk_datetime(raw.get("publication_date"))
        dead_dt = _parse_bk_datetime(raw.get("submission_deadline"), fallback=pub_dt)
        if dead_dt < pub_dt:
            dead_dt = pub_dt

        content = str(raw.get("content") or "").strip()
        cpv_codes = list(dict.fromkeys(re.findall(r"\b\d{8}-\d\b", f"{title}\n{content}")))

        url = f"https://bazakonkurencyjnosci.funduszeeuropejskie.gov.pl/ogloszenia/{ad_id}"
        md_text = (
            f"# Ogłoszenie Baza Konkurencyjności: {title}\n"
            f"**ID:** {ocds_id}\n"
            f"**Zamawiający:** {municipality}\n"
            f"**Lokalizacja:** {raw.get('fulfillment_place') or voivodeship}\n"
            f"**Link:** {url}\n\n"
            f"## Opis zamówienia\n\n{content}\n"
        )
        digest = hashlib.sha256(md_text.encode("utf-8")).hexdigest()

        return TenderNotice(
            ocds_id=ocds_id,
            title=title,
            municipality_name=municipality,
            voivodeship=voivodeship,
            estimated_budget_pln=None,
            cpv_codes=cpv_codes,
            date_published=pub_dt,
            date_deadline=dead_dt,
            status="ACTIVE",
            attachments=[
                AttachmentMetadata(
                    file_name=f"BK_{ad_id}.md",
                    file_type="BK_NOTICE",
                    url=url,
                    sha256_hash=digest,
                    raw_markdown=md_text,
                )
            ],
        )

    async def search(
        self,
        query: str,
        limit: int = 20,
        status: str = "PUBLISHED",
    ) -> List[TenderNotice]:
        """Searches published announcements in Baza Konkurencyjności by keyword."""
        await self.limiter.acquire()
        params: Dict[str, Any] = {
            "page": 1,
            "limit": limit,
            "sort": "default",
            "status[0]": status,
            "query": query,
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(
                f"{self.base_url}/announcements/search",
                params=params,
                headers=self.headers,
            )
            response.raise_for_status()
            payload = response.json()

        ads = payload.get("data", {}).get("advertisements", [])
        return [self.normalize_advertisement(ad) for ad in ads[:limit]]

    async def fetch_targeted(
        self,
        queries: Sequence[str],
        limit_per_query: int = 10,
    ) -> List[TenderNotice]:
        """Runs multiple keyword searches and deduplicates by announcement ID."""
        seen: set[str] = set()
        results: List[TenderNotice] = []
        for q in queries:
            try:
                batch = await self.search(query=q, limit=limit_per_query)
            except Exception as exc:
                logger.warning("Baza Konkurencyjności search failed for %r: %s", q, exc)
                continue
            for notice in batch:
                if notice.ocds_id not in seen:
                    seen.add(notice.ocds_id)
                    results.append(notice)
        return results
