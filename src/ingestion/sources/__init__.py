"""Multi-portal tender ingestion clients for Polish and EU procurement sources."""

from src.ingestion.sources.baza_konkurencyjnosci import BazaKonkurencyjnosciClient
from src.ingestion.sources.platforma_zakupowa import PlatformaZakupowaClient
from src.ingestion.sources.ted_europa import TedEuropaClient

__all__ = [
    "BazaKonkurencyjnosciClient",
    "PlatformaZakupowaClient",
    "TedEuropaClient",
]
