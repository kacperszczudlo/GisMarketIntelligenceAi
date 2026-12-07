"""Async client for platformazakupowa.pl official hourly CSV export (/transakcje-ON-eksport.csv)."""

import csv
from datetime import datetime, timezone
import hashlib
import io
import logging
import re
from typing import Dict, List, Optional
import httpx

from src.ingestion.models import AttachmentMetadata, TenderNotice
from src.ingestion.rate_limiter import LeakyBucketRateLimiter

logger = logging.getLogger(__name__)


def _parse_pz_date(raw: Optional[str], fallback: Optional[datetime] = None) -> datetime:
    if not raw:
        return fallback or datetime.now(timezone.utc)
    text = str(raw).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d-%m-%Y %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return fallback or datetime.now(timezone.utc)


class PlatformaZakupowaClient:
    """Fetches public tenders from platformazakupowa.pl's official hourly CSV feed."""

    CSV_URL = "https://platformazakupowa.pl/transakcje-ON-eksport.csv"

    def __init__(
        self,
        csv_url: str = CSV_URL,
        rate_limiter: Optional[LeakyBucketRateLimiter] = None,
        timeout: float = 30.0,
    ) -> None:
        self.csv_url = csv_url
        self.limiter = rate_limiter or LeakyBucketRateLimiter(max_requests=10, period_seconds=60.0)
        self.timeout = timeout
        self.headers = {
            "User-Agent": "GisMarketIntelligence/1.0 (Official CSV Feed Reader)",
            "Accept": "text/csv, */*",
        }

    def normalize_row(self, row: Dict[str, str]) -> Optional[TenderNotice]:
        """Normalizes a CSV row from transakcje-ON-eksport.csv into a TenderNotice."""
        req_id = (row.get("id_zapytania") or "").strip()
        title = (row.get("nazwa") or "").strip()
        if not title and not req_id:
            return None

        ocds_id = f"pz-{req_id}" if req_id else f"pz-{hashlib.md5(title.encode('utf-8')).hexdigest()[:12]}"
        buyer = (row.get("firma_wystawiajaca") or "Zamawiający (platformazakupowa.pl)").strip()
        link = (row.get("link") or "https://platformazakupowa.pl").strip()
        subject = (row.get("przedmiot_zapytania") or "").strip()
        spec = (row.get("opis_i_specyfikacja") or "").strip()
        extra = (row.get("wymagania_dodatkowe") or "").strip()

        pub_dt = _parse_pz_date(row.get("data_rozpoczecia"))
        dead_dt = _parse_pz_date(row.get("data_zakonczenia"), fallback=pub_dt)
        if dead_dt < pub_dt:
            dead_dt = pub_dt

        cpv_codes = list(dict.fromkeys(re.findall(r"\b\d{8}-\d\b", f"{title}\n{subject}\n{spec}")))

        # Attribution required by https://platformazakupowa.pl/strona/api
        md_text = (
            f"# Postępowanie z platformazakupowa.pl: {title}\n"
            f"**Źródło:** platformazakupowa.pl (składanie ofert odbywa się za pośrednictwem platformazakupowa.pl)\n"
            f"**ID:** {ocds_id}\n"
            f"**Zamawiający:** {buyer}\n"
            f"**Link:** {link}\n\n"
            f"## Przedmiot zapytania\n\n{subject}\n\n"
            f"## Opis i specyfikacja\n\n{spec}\n\n"
            f"## Wymagania dodatkowe\n\n{extra}\n"
        )
        digest = hashlib.sha256(md_text.encode("utf-8")).hexdigest()

        return TenderNotice(
            ocds_id=ocds_id,
            title=title or f"Zapytanie {req_id}",
            municipality_name=buyer,
            voivodeship="Polska (platformazakupowa.pl)",
            estimated_budget_pln=None,
            cpv_codes=cpv_codes,
            date_published=pub_dt,
            date_deadline=dead_dt,
            status="ACTIVE",
            attachments=[
                AttachmentMetadata(
                    file_name=f"PZ_{req_id or 'notice'}.md",
                    file_type="PZ_NOTICE",
                    url=link,
                    sha256_hash=digest,
                    raw_markdown=md_text,
                )
            ],
        )

    async def fetch_latest_hourly(self) -> List[TenderNotice]:
        """Downloads and parses the latest hourly CSV export from platformazakupowa.pl."""
        await self.limiter.acquire()
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(self.csv_url, headers=self.headers)
            response.raise_for_status()
            text = response.text.strip()

        if not text:
            return []

        reader = csv.DictReader(io.StringIO(text))
        notices: List[TenderNotice] = []
        for row in reader:
            notice = self.normalize_row(row)
            if notice is not None:
                notices.append(notice)
        return notices
