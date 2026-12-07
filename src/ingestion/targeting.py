"""Targeted CPV codes, search keywords, and relevance scoring for INSPE-PROJEKT Sp. z o.o."""

from dataclasses import dataclass, field
import re
from typing import Dict, List, Optional, Sequence, Tuple


# Targeted CPV codes grouped by INSPE-PROJEKT's service lines (https://inspe-projekt.pl/)
INSPE_CPV_GROUPS: Dict[str, List[str]] = {
    "gis_sip_geodesy": [
        "71354000-4",  # Usługi sporządzania map
        "71354100-5",  # Usługi odwzorowania cyfrowego / digitalizacji map
        "71354300-7",  # Usługi badań katastralnych (EGiB, BDOT500, GESUT)
        "71355000-1",  # Usługi pomiarowe
        "71355100-2",  # Usługi fotogrametryczne (fotorejestracja, ortofotomapy)
        "72212224-5",  # Usługi opracowania oprogramowania GIS / SIP
        "38221000-0",  # Geograficzne systemy informacyjne (GIS)
        "48321000-4",  # Oprogramowanie CAD / GIS
    ],
    "roads_bridges_inspections": [
        "71631480-8",  # Usługi kontroli dróg (przeglądy okresowe dróg)
        "71631450-9",  # Usługi kontroli mostów (przeglądy obiektów mostowych)
        "71631400-4",  # Usługi nadzoru technicznego konstrukcji inżynierskich
        "71631000-0",  # Usługi kontroli technicznej
        "72313000-2",  # Usługi przechwytywania danych (mobilna rejestracja obrazu)
    ],
    "spatial_planning": [
        "71410000-5",  # Usługi planowania przestrzennego (POG, MPZP, Rejestr Urbanistyczny)
    ],
    "egov_cyber_data": [
        "72220000-3",  # Usługi doradcze w zakresie systemów i doradztwo techniczne
        "72310000-1",  # Usługi przetwarzania danych
        "72320000-4",  # Usługi zarządzania bazami danych
        "72212000-4",  # Usługi opracowywania oprogramowania aplikacyjnego (e-usługi)
        "72212732-9",  # Oprogramowanie do zabezpieczania danych (Cyberbezpieczny Samorząd)
        "72262000-9",  # Usługi rozwijania oprogramowania systemowego
        "72600000-6",  # Usługi wsparcia informatycznego i doradztwa
    ],
    "municipal_modules": [
        "50232100-1",  # Usługi konserwacji / ewidencji oświetlenia ulicznego
        "98371111-5",  # Usługi utrzymania / zarządzania cmentarzami
        "92522000-6",  # Usługi ochrony obiektów i budynków historycznych (zabytki)
    ],
}

# Flat deduplicated list of all targeted CPV codes
ALL_TARGETED_CPV_CODES: List[str] = list(
    dict.fromkeys(code for codes in INSPE_CPV_GROUPS.values() for code in codes)
)

# CPV codes without check digit (8-digit prefixes) for TED Europa API v3
ALL_TARGETED_CPV_8DIGIT: List[str] = [code.split("-")[0] for code in ALL_TARGETED_CPV_CODES]

# Search keywords for text-based portals (Baza Konkurencyjności, Platforma Zakupowa)
TARGETED_SEARCH_QUERIES: List[str] = [
    "GIS",
    "system informacji przestrzennej",
    "geoportal",
    "ewidencja dróg",
    "przegląd dróg",
    "przegląd obiektów mostowych",
    "fotorejestracja",
    "plan ogólny",
    "MPZP",
    "BDOT500",
    "EGiB",
    "GESUT",
    "EMUiA",
    "oświetlenie uliczne",
    "cmentarz",
    "sieć wodociągowa",
    "cyberbezpieczny samorząd",
]

# Weighted positive keyword rules: (regex_pattern, category, weight)
POSITIVE_KEYWORD_RULES: List[Tuple[str, str, float]] = [
    # Core GIS / SIP / PZGiK
    (r"\bsip\b|system\w*\s+informacji\s+przestrzennej", "GIS / SIP", 4.0),
    (r"\bgis\b|geoportal\w*|portal\w*\s+mapow\w*", "GIS / SIP", 3.5),
    (r"\bbdot500\b|\bgesut\b|\begib\b|\bemuia\b|\bprg\b", "Bazy PZGiK", 4.0),
    (r"mapa\s+zasadnicz|katastr\w*|numeracj\w*\s+adresow|gml\s*2021|wms|wfs", "Geodezja i Kartografia", 3.0),
    # Road & Bridge Inspections / EDiOM / Mobile Mapping
    (r"ewidencj\w*\s+dróg|książk\w*\s+drogi|ediom", "Ewidencja Dróg (EDiOM)", 4.5),
    (r"przegląd\w*\s+(okresow\w*\s+)?dróg|kontrol\w*\s+(okresow\w*\s+)?dróg", "Przeglądy Dróg", 4.5),
    (r"obiekt\w*\s+mostow\w*|przegląd\w*\s+most\w*|kontrol\w*\s+most\w*", "Obiekty Mostowe", 4.0),
    (r"fotorejestracj\w*|pas\w*\s+drogow\w*|organizacji\s+ruchu|oznakowani\w*\s+(pionow|poziom)", "Fotorejestracja i Pas Drogowy", 3.5),
    (r"fotogrametr\w*|ortofotomap\w*|skaning\w*\s+laserow\w*|cyfrow\w*\s+bliźniak", "Fotogrametria / Mobile Mapping", 3.5),
    # Spatial Planning
    (r"plan\w*\s+ogóln\w*\s+gmin|rejestr\w*\s+urbanistyczn", "Planowanie Przestrzenne (POG)", 4.0),
    (r"\bmpzp\b|miejscow\w*\s+plan\w*\s+zagospodarowania|suikzp|wektoryzacj\w*|wypis\w*\s+i\s+wyrys", "Planowanie Przestrzenne (MPZP)", 3.5),
    # Sectoral IPmap Modules
    (r"ewidencj\w*\s+oświetleni|zarządzani\w*\s+oświetleni|oświetleni\w*\s+uliczn", "Oświetlenie Uliczne", 2.5),
    (r"księg\w*\s+grobów|inwentaryzacj\w*\s+cmentarz|zarządzani\w*\s+cmentarz", "Cmentarze", 3.5),
    (r"gminn\w*\s+ewidencj\w*\s+zabytk|kart\w*\s+zabytk", "Zabytki", 3.5),
    (r"mieni\w*\s+(gminn|komunaln)|stan\w*\s+mienia\s+komunalnego", "Mienie Gminne", 3.0),
    (r"sieci\w*\s+wodociągow|wodociągowo-kanalizacyjn|modelowani\w*\s+hydrauliczn", "Sieci Wod-Kan", 2.5),
    # E-services & Cyberbezpieczny Samorząd
    (r"e-usług\w*|login\.gov\.pl|epuap", "E-usługi JST", 2.0),
    (r"cyberbezpieczn\w*\s+samorząd|cyfrowa\s+gmina|active\s+directory", "Cyberbezpieczeństwo / IT JST", 2.5),
]

# Negative / noise keyword rules: (regex_pattern, penalty)
NEGATIVE_KEYWORD_RULES: List[Tuple[str, float]] = [
    (r"letniego\s+oczyszczania|zimowego\s+utrzymania|odśnieżani\w*|posypow\w*", 5.0),
    (r"koszeni\w*\s+traw|utrzymani\w*\s+zieleni|wycink\w*\s+drzew", 4.0),
    (r"odbioru\s+i\s+zagospodarowania\s+odpadów|wywóz\s+odpadów", 5.0),
    (r"doradztw\w*\s+prawn|obsług\w*\s+prawn|ubezpieczeni\w*|udzielenie\s+kredytu", 4.0),
    (r"dostaw\w*\s+paliw|energii\s+elektrycznej|gazu\s+ziemnego|catering|mebl\w*", 5.0),
    (r"ochrony\s+osób\s+i\s+mienia|sprzątani\w*\s+budynk", 4.5),
    (r"roboty\s+budowlane\s+polegające\s+na\s+(budowie|remoncie|przebudowie)\s+(drogi|ulicy|chodnika)", 3.0),
]

# High-specificity CPV codes that strongly indicate relevance even with short titles
HIGH_PRECISION_CPV = {
    "71354000-4",
    "71354100-5",
    "71354300-7",
    "71355100-2",
    "71631480-8",
    "71631450-9",
    "71410000-5",
    "72212224-5",
    "38221000-0",
}


@dataclass
class RelevanceResult:
    """Result of scoring a tender against INSPE-PROJEKT's service profile."""

    score: float
    matched_categories: List[str] = field(default_factory=list)
    matched_keywords: List[str] = field(default_factory=list)
    penalties: List[str] = field(default_factory=list)
    is_relevant: bool = False


def score_tender_relevance(
    title: str,
    description: str = "",
    cpv_codes: Optional[Sequence[str]] = None,
    min_score: float = 2.0,
) -> RelevanceResult:
    """Scores a tender notice for relevance to INSPE-PROJEKT Sp. z o.o.

    Combines domain keyword matching, CPV precision bonus, and noise penalties
    to filter out unrelated tenders (e.g. road cleaning, legal consulting).
    """
    text = f"{title or ''}\n{description or ''}".lower()
    score = 0.0
    categories: List[str] = []
    keywords: List[str] = []
    penalties: List[str] = []

    for pattern, category, weight in POSITIVE_KEYWORD_RULES:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            score += weight
            if category not in categories:
                categories.append(category)
            keywords.append(match.group(0))

    if cpv_codes:
        normalized = {c.strip() for c in cpv_codes if c and c.strip()}
        matched_high = normalized.intersection(HIGH_PRECISION_CPV)
        if matched_high:
            score += 2.0 * min(len(matched_high), 2)
            if "CPV Dopasowanie" not in categories:
                categories.append("CPV Dopasowanie")

    for pattern, penalty in NEGATIVE_KEYWORD_RULES:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            score -= penalty
            penalties.append(match.group(0))

    is_relevant = score >= min_score
    return RelevanceResult(
        score=round(score, 2),
        matched_categories=categories,
        matched_keywords=keywords,
        penalties=penalties,
        is_relevant=is_relevant,
    )
