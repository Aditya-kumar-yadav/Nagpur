import re
from dataclasses import dataclass, field
from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EquivalentPart
from app.schemas import MatchCandidate

SEED_EQUIVALENCE_GROUPS: list[dict] = [
    {
        "group_id": "EQ_BEARING_6205_2RS",
        "category": "Bearing",
        "specs": "25x52x15mm Deep Groove Ball Bearing, Double Seal",
        "items": [
            {"sku": "SKF 6205-2RS", "brand": "SKF", "aliases": "brg 6205 2rs 6205zz ball bearing 25x52x15"},
            {"sku": "FAG 6205-2RSR", "brand": "FAG", "aliases": "fag 6205 2rsr 6205-2rs"},
            {"sku": "NBC 6205-2RS", "brand": "NBC", "aliases": "nbc 6205 2rs"},
            {"sku": "NTN 6205LLU", "brand": "NTN", "aliases": "ntn 6205llu"},
        ],
    },
    {
        "group_id": "EQ_BEARING_6308_2Z",
        "category": "Bearing",
        "specs": "40x90x23mm Deep Groove Ball Bearing, Double Shield",
        "items": [
            {"sku": "SKF 6308-2Z", "brand": "SKF", "aliases": "bearing 6308 zz 6308-2z 40x90x23"},
            {"sku": "FAG 6308-2ZR", "brand": "FAG", "aliases": "fag 6308 2zr"},
            {"sku": "NBC 6308-ZZ", "brand": "NBC", "aliases": "nbc 6308 zz"},
        ],
    },
    {
        "group_id": "EQ_CONTACTOR_32A",
        "category": "Contactor",
        "specs": "3-Pole Power Contactor, 32A AC-3, 240V AC Coil",
        "items": [
            {"sku": "Schneider LC1D32M7", "brand": "Schneider", "aliases": "contactor 32a 240v lc1d32 schneider"},
            {"sku": "Siemens 3RT2027-1AP00", "brand": "Siemens", "aliases": "siemens 3rt2027 32a contactor"},
            {"sku": "L&T MNX-32", "brand": "L&T", "aliases": "l&t mnx32 mnx-32 32a contactor"},
        ],
    },
    {
        "group_id": "EQ_VBELT_B52",
        "category": "V-Belt",
        "specs": "Classical Section B V-Belt, 52 inch (17x11mm)",
        "items": [
            {"sku": "Fenner B52 V-Belt", "brand": "Fenner", "aliases": "v-belt b52 b-52 fenner drive belt"},
            {"sku": "Gates B52 Hi-Power II", "brand": "Gates", "aliases": "gates b52 hi-power"},
            {"sku": "Pix X'set B52", "brand": "Pix", "aliases": "pix b52 xset"},
        ],
    },
    {
        "group_id": "EQ_SENSOR_PROX_M18",
        "category": "Proximity Sensor",
        "specs": "M18 Inductive Proximity Sensor, 24V DC PNP NO",
        "items": [
            {"sku": "Omron E2E-X5ME1", "brand": "Omron", "aliases": "proximity sensor 24v pnp omron e2e-x5me1 m18"},
            {"sku": "Pepperl+Fuchs NBN8-18GM50-E2", "brand": "Pepperl+Fuchs", "aliases": "pepperl fuchs nbn8 18gm50 sensor"},
        ],
    },
]

AUTO_ACCEPT_THRESHOLD = 78.0
REVIEW_MIN_THRESHOLD = 55.0


def normalize_part_code(text: str) -> str:
    """Strip spaces, hyphens, and punctuation for exact B-tree code comparison."""
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def extract_numeric_series(text: str) -> set[str]:
    """Extract 4-digit bearing/model series numbers (e.g., 6205 in 6205LLU or 6308-2Z) for hard gating."""
    return set(re.findall(r"(?<!\d)(\d{4})(?!\d)", text))


def extract_code_tokens(text: str) -> set[str]:
    """Extract alphanumeric industrial model tokens like LC1D32, B52, 6205, E2EX5ME1."""
    upper = text.upper()
    tokens = set(re.findall(r"\b[A-Z]{1,4}\d+[A-Z0-9\-]*\b|\b\d{4}\b", upper))
    return {normalize_part_code(t) for t in tokens if len(normalize_part_code(t)) >= 3}


@dataclass
class MatchResult:
    canonical_sku: str
    part_code_normalized: str
    group_id: str | None
    brand: str
    category: str
    specs: str
    confidence: float
    needs_review: bool
    equivalents: list[str]
    candidates: list[MatchCandidate] = field(default_factory=list)


def normalize_with_rapidfuzz(
    raw_query: str,
    eq_rows: list[EquivalentPart] | None = None,
) -> MatchResult:
    """
    3-Tier Accuracy-First Entity Resolution:
    1. Exact Code Extraction & Hard Numeric Series Gate (never match 6205 -> 6308)
    2. Hybrid Lexical + Spec Scoring via Reciprocal Rank Fusion (RRF)
    3. Strict Thresholding (>= 78 auto-accept, 55-77 needs_review + top-3 candidates)
    """
    cleaned = " ".join(raw_query.strip().lower().split())
    query_series = extract_numeric_series(raw_query)
    query_tokens = extract_code_tokens(raw_query)
    query_norm = normalize_part_code(raw_query)

    candidates_meta: list[dict] = []
    group_skus: dict[str, list[str]] = {}

    if eq_rows:
        for row in eq_rows:
            group_skus.setdefault(row.group_id, []).append(row.canonical_sku)
        for row in eq_rows:
            candidates_meta.append(
                {
                    "sku": row.canonical_sku,
                    "norm": normalize_part_code(row.canonical_sku),
                    "group_id": row.group_id,
                    "brand": row.brand,
                    "category": row.category,
                    "specs": row.specs,
                    "search_str": f"{row.canonical_sku} {row.brand} {row.category} {row.specs} {row.aliases}".lower(),
                    "spec_str": f"{row.category} {row.specs}".lower(),
                    "series": extract_numeric_series(row.canonical_sku),
                }
            )
    else:
        for grp in SEED_EQUIVALENCE_GROUPS:
            group_skus[grp["group_id"]] = [i["sku"] for i in grp["items"]]
            for i in grp["items"]:
                candidates_meta.append(
                    {
                        "sku": i["sku"],
                        "norm": normalize_part_code(i["sku"]),
                        "group_id": grp["group_id"],
                        "brand": i["brand"],
                        "category": grp["category"],
                        "specs": grp["specs"],
                        "search_str": f"{i['sku']} {i['brand']} {grp['category']} {grp['specs']} {i['aliases']}".lower(),
                        "spec_str": f"{grp['category']} {grp['specs']}".lower(),
                        "series": extract_numeric_series(i["sku"]),
                    }
                )

    # Tier 1: Hard Numeric Series Gate
    filtered_meta: list[dict] = []
    for meta in candidates_meta:
        if query_series and meta["series"] and not (query_series & meta["series"]):
            # Hard-reject conflicting 4-digit bearing/model numbers (e.g. 6205 vs 6308)
            continue
        filtered_meta.append(meta)

    if not filtered_meta:
        # Conflicting code found -> do NOT force a false match
        return MatchResult(
            canonical_sku=raw_query.strip().upper()[:100] or "UNMAPPED-PART",
            part_code_normalized=query_norm[:100],
            group_id=None,
            brand="Generic",
            category="Industrial Spare",
            specs="Unmapped part code — please verify manually",
            confidence=0.45,
            needs_review=True,
            equivalents=[],
            candidates=[],
        )

    # Tier 2: Compute Lexical + Spec scores for RRF
    scored: list[tuple[dict, float, float]] = []
    for meta in filtered_meta:
        lex_t = fuzz.token_set_ratio(cleaned, meta["search_str"])
        lex_w = fuzz.WRatio(cleaned, meta["search_str"])
        lex_score = max(lex_t, lex_w)

        # Exact normalized code token boost
        if any(tok in meta["norm"] for tok in query_tokens):
            lex_score = max(lex_score, 92.0)

        spec_score = fuzz.token_set_ratio(cleaned, meta["spec_str"])
        scored.append((meta, lex_score, spec_score))

    # Rank by lexical and spec for RRF
    by_lex = sorted(scored, key=lambda x: x[1], reverse=True)
    by_spec = sorted(scored, key=lambda x: x[2], reverse=True)
    lex_rank = {id(x[0]): idx + 1 for idx, x in enumerate(by_lex)}
    spec_rank = {id(x[0]): idx + 1 for idx, x in enumerate(by_spec)}

    rrf_ranked = sorted(
        scored,
        key=lambda x: (1.0 / (60 + lex_rank[id(x[0])])) + (0.6 / (60 + spec_rank[id(x[0])])),
        reverse=True,
    )

    top_3_candidates = [
        MatchCandidate(
            canonical_sku=m["sku"],
            brand=m["brand"],
            specs=m["specs"],
            score=round(lex / 100.0, 2),
        )
        for m, lex, _ in rrf_ranked[:3]
    ]

    best_meta, best_lex, _ = rrf_ranked[0]

    # Tier 3: Strict Thresholding (>= 78 auto-accept, 55..77 needs_review)
    if best_lex >= AUTO_ACCEPT_THRESHOLD:
        conf = round(min(0.99, best_lex / 100.0), 2)
        eqs = [s for s in group_skus.get(best_meta["group_id"], []) if s != best_meta["sku"]]
        return MatchResult(
            canonical_sku=best_meta["sku"],
            part_code_normalized=best_meta["norm"],
            group_id=best_meta["group_id"],
            brand=best_meta["brand"],
            category=best_meta["category"],
            specs=best_meta["specs"],
            confidence=conf,
            needs_review=conf < 0.80,
            equivalents=eqs,
            candidates=top_3_candidates,
        )

    if best_lex >= REVIEW_MIN_THRESHOLD:
        conf = round(best_lex / 100.0, 2)
        eqs = [s for s in group_skus.get(best_meta["group_id"], []) if s != best_meta["sku"]]
        return MatchResult(
            canonical_sku=best_meta["sku"],
            part_code_normalized=best_meta["norm"],
            group_id=best_meta["group_id"],
            brand=best_meta["brand"],
            category=best_meta["category"],
            specs=best_meta["specs"],
            confidence=conf,
            needs_review=True,
            equivalents=eqs,
            candidates=top_3_candidates,
        )

    return MatchResult(
        canonical_sku=raw_query.strip().upper()[:100] or "UNMAPPED-PART",
        part_code_normalized=query_norm[:100],
        group_id=None,
        brand="Generic",
        category="Industrial Spare",
        specs="Low-confidence match — choose candidate or edit SKU",
        confidence=0.45,
        needs_review=True,
        equivalents=[],
        candidates=top_3_candidates,
    )


async def fetch_equivalents(db: AsyncSession) -> list[EquivalentPart]:
    return list((await db.execute(select(EquivalentPart))).scalars().all())
