"""Async client for TED Europa API v3 (https://api.ted.europa.eu/v3/notices/search)."""

from datetime import datetime, timedelta, timezone
import hashlib
import logging
import re
from typing import Any, Dict, List, Optional, Sequence
import httpx

from src.ingestion.models import AttachmentMetadata, TenderNotice
from src.ingestion.rate_limiter import LeakyBucketRateLimiter

logger = logging.getLogger(__name__)


def _pick_pol_or_first(value: Any, default: str = "") -> str:
    if isinstance(value, str):
        return value.strip() or default
    if isinstance(value, list) and value:
        return str(value[0]).strip() or default
    if isinstance(value, dict):
        for lang in ("pol", "POL", "eng", "ENG"):
            if lang in value and value[lang]:
                item = value[lang]
                if isinstance(item, list) and item:
                    return str(item[0]).strip() or default
                if isinstance(item, str):
                    return item.strip() or default
        for item in value.values():
            if isinstance(item, list) and item:
                return str(item[0]).strip() or default
            if isinstance(item, str) and item.strip():
                return item.strip()
    return default


def _parse_ted_date(raw: Any, fallback: Optional[datetime] = None) -> datetime:
    if not raw:
        return fallback or datetime.now(timezone.utc)
    if isinstance(raw, list) and raw:
        raw = raw[0]
    text = str(raw).strip()
    # TED returns e.g. "2026-11-20+01:00" or "2026-11-20T12:00:00Z"
    match = re.match(r"^(\d{4}-\d{2}-\d{2})", text)
    if match:
        return datetime.strptime(match.group(1), "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return fallback or datetime.now(timezone.utc)


class TedEuropaClient:
    """Asynchronous client for EU Tenders Electronic Daily (TED) v3 Search API."""

    SEARCH_URL = "https://api.ted.europa.eu/v3/notices/search"

    def __init__(
        self,
        search_url: str = SEARCH_URL,
        rate_limiter: Optional[LeakyBucketRateLimiter] = None,
        timeout: float = 30.0,
    ) -> None:
        self.search_url = search_url
        self.limiter = rate_limiter or LeakyBucketRateLimiter(max_requests=20, period_seconds=60.0)
        self.timeout = timeout
        self.headers = {
            "User-Agent": "GisMarketIntelligence/1.0 (Polish Procurement Research)",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def normalize_notice(self, raw: Dict[str, Any]) -> TenderNotice:
        """Normalizes a TED API v3 notice dict into a TenderNotice."""
        pub_num = str(raw.get("publication-number") or "UNKNOWN").strip()
        ocds_id = f"ted-{pub_num}"
        title = _pick_pol_or_first(raw.get("notice-title"), default=f"TED {pub_num}")
        buyer = _pick_pol_or_first(raw.get("buyer-name"), default="Zamawiający (TED UE)")

        raw_cpv = raw.get("classification-cpv") or []
        cpv_codes = [str(c).strip() for c in raw_cpv if str(c).strip()] if isinstance(raw_cpv, list) else []

        pub_dt = _parse_ted_date(raw.get("publication-date"))
        dead_dt = _parse_ted_date(raw.get("deadline-receipt-request"), fallback=pub_dt + timedelta(days=30))
        if dead_dt < pub_dt:
            dead_dt = pub_dt

        url = f"https://ted.europa.eu/pl/notice/-/detail/{pub_num}"
        md_text = (
            f"# Ogłoszenie TED (UE): {title}\n"
            f"**Numer publikacji:** {pub_num}\n"
            f"**Zamawiający:** {buyer}\n"
            f"**Kody CPV:** {', '.join(cpv_codes)}\n"
            f"**Link:** {url}\n"
        )
        digest = hashlib.sha256(md_text.encode("utf-8")).hexdigest()

        return TenderNotice(
            ocds_id=ocds_id,
            title=title,
            municipality_name=buyer,
            voivodeship="Polska (TED UE)",
            estimated_budget_pln=None,
            cpv_codes=cpv_codes,
            date_published=pub_dt,
            date_deadline=dead_dt,
            status="ACTIVE",
            attachments=[
                AttachmentMetadata(
                    file_name=f"TED_{pub_num}.md",
                    file_type="TED_NOTICE",
                    url=url,
                    sha256_hash=digest,
                    raw_markdown=md_text,
                )
            ],
        )

    async def fetch_polish_notices(
        self,
        cpv_8digit_codes: Sequence[str],
        days_back: int = 30,
        limit: int = 50,
    ) -> List[TenderNotice]:
        """Queries TED API v3 for recent Polish notices matching any of the given 8-digit CPV codes."""
        if not cpv_8digit_codes:
            return []

        await self.limiter.acquire()
        since_str = (datetime.now(timezone.utc) - timedelta(days=days_back)).strftime("%Y%m%d")
        cpv_clause = " OR ".join(f"classification-cpv = {c}" for c in cpv_8digit_codes)
        query = f"buyer-country IN (POL) AND publication-date >= {since_str} AND ({cpv_clause})"

        payload = {
            "query": query,
            "fields": [
                "publication-number",
                "notice-title",
                "buyer-name",
                "publication-date",
                "deadline-receipt-request",
                "classification-cpv",
            ],
            "limit": min(limit, 250),
            "page": 1,
        }

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(self.search_url, json=payload, headers=self.headers)
            response.raise_for_status()
            data = response.json()

        notices = data.get("notices", [])
        return [self.normalize_notice(item) for item in notices[:limit]]
