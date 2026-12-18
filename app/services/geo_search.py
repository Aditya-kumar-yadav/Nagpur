import math
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import EquivalentPart, SparePart, UserNode
from app.schemas import SearchResponse, SearchResultItem
from app.services.matcher import fetch_equivalents, normalize_with_rapidfuzz


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a)), 2)


async def search_nearest_parts(
    db: AsyncSession,
    query: str,
    searcher_lat: float,
    searcher_lng: float,
    limit: int = 15,
    min_verified: bool = False,
) -> SearchResponse:
    """
    Nearest-neighbor search:
    - On PostgreSQL + PostGIS: executes ST_Distance + <-> KNN spatial index query.
    - On SQLite fallback: executes Haversine KNN ordering in-process.
    """
    eq_rows = await fetch_equivalents(db)
    matched = normalize_with_rapidfuzz(query, eq_rows)
    target_skus = [matched.canonical_sku, *matched.equivalents]

    if settings.is_postgres:
        sql = text(
            """
            SELECT u.id AS user_id, u.factory_name, u.node_type, u.contact_number,
                   u.address, u.lat, u.lng, u.location_source, u.location_verified,
                   sp.canonical_sku, sp.brand,
                   sp.category, sp.specs, sp.quantity, sp.created_at,
                   ST_Distance(
                       u.location,
                       ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography
                   ) / 1000.0 AS straight_km
            FROM spare_parts sp
            JOIN users u ON u.id = sp.user_id
            WHERE sp.quantity > 0
              AND sp.canonical_sku = ANY(:skus)
              AND (:min_ver = FALSE OR u.location_verified = TRUE)
            ORDER BY u.location <-> ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography
            LIMIT :lim;
            """
        )
        rows = (
            await db.execute(
                sql,
                {
                    "lng": searcher_lng,
                    "lat": searcher_lat,
                    "skus": target_skus,
                    "min_ver": min_verified,
                    "lim": limit,
                },
            )
        ).mappings().all()

        results = [
            SearchResultItem(
                user_id=r["user_id"],
                factory_name=r["factory_name"],
                node_type=r["node_type"],
                contact_number=r["contact_number"],
                address=r["address"],
                lat=r["lat"],
                lng=r["lng"],
                location_source=r["location_source"],
                location_verified=bool(r["location_verified"]),
                canonical_sku=r["canonical_sku"],
                brand=r["brand"],
                category=r["category"],
                specs=r["specs"],
                quantity=r["quantity"],
                is_exact_match=(r["canonical_sku"] == matched.canonical_sku),
                straight_km=round(float(r["straight_km"]), 2),
                created_at=r["created_at"],
            )
            for r in rows
        ]
        return SearchResponse(
            query=query,
            resolved_sku=matched.canonical_sku,
            group_id=matched.group_id,
            equivalents=matched.equivalents,
            results=results,
        )

    # SQLite fallback with identical output shape
    stmt = (
        select(SparePart, UserNode)
        .join(UserNode, SparePart.user_id == UserNode.id)
        .where(SparePart.quantity > 0, SparePart.canonical_sku.in_(target_skus))
    )
    if min_verified:
        stmt = stmt.where(UserNode.location_verified.is_(True))
    rows = (await db.execute(stmt)).all()
    results = []
    for sp, u in rows:
        dist = haversine_km(searcher_lat, searcher_lng, u.lat, u.lng)
        results.append(
            SearchResultItem(
                user_id=u.id,
                factory_name=u.factory_name,
                node_type=u.node_type,
                contact_number=u.contact_number,
                address=u.address,
                lat=u.lat,
                lng=u.lng,
                location_source=u.location_source,
                location_verified=u.location_verified,
                canonical_sku=sp.canonical_sku,
                brand=sp.brand,
                category=sp.category,
                specs=sp.specs,
                quantity=sp.quantity,
                is_exact_match=(sp.canonical_sku == matched.canonical_sku),
                straight_km=dist,
                created_at=sp.created_at,
            )
        )
    results.sort(key=lambda r: r.straight_km)
    return SearchResponse(
        query=query,
        resolved_sku=matched.canonical_sku,
        group_id=matched.group_id,
        equivalents=matched.equivalents,
        results=results[:limit],
    )
