"""Ingestion package for Polish and EU procurement portals."""

from src.ingestion.aggregator import MultiSourceIngestor, ScoredTender, VALID_SOURCES
from src.ingestion.client import EZamowieniaClient
from src.ingestion.downloader import AttachmentDownloader
from src.ingestion.models import AttachmentMetadata, CPVClassification, TenderNotice
from src.ingestion.rate_limiter import LeakyBucketRateLimiter
from src.ingestion.targeting import (
    ALL_TARGETED_CPV_8DIGIT,
    ALL_TARGETED_CPV_CODES,
    INSPE_CPV_GROUPS,
    TARGETED_SEARCH_QUERIES,
    RelevanceResult,
    score_tender_relevance,
)

__all__ = [
    "ALL_TARGETED_CPV_8DIGIT",
    "ALL_TARGETED_CPV_CODES",
    "AttachmentDownloader",
    "AttachmentMetadata",
    "CPVClassification",
    "EZamowieniaClient",
    "INSPE_CPV_GROUPS",
    "LeakyBucketRateLimiter",
    "MultiSourceIngestor",
    "RelevanceResult",
    "ScoredTender",
    "TARGETED_SEARCH_QUERIES",
    "TenderNotice",
    "VALID_SOURCES",
    "score_tender_relevance",
]
