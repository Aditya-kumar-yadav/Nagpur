from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth_session import require_session_user
from app.db import get_db
from app.models import SparePart, UserNode
from app.schemas import SearchResponse, SearchResultItem
from app.services.geo_search import haversine_km, search_nearest_parts

router = APIRouter(tags=["search"])


@router.get("/api/catalog", response_model=list[SearchResultItem])
async def browse_catalog(
    lat: float = Query(21.1161),
    lng: float = Query(78.9836),
    category: str = Query(""),
    node_type: str = Query(""),
    min_verified: bool = Query(False),
    _uid: str = Depends(require_session_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(SparePart, UserNode)
        .join(UserNode, SparePart.user_id == UserNode.id)
        .where(SparePart.quantity > 0)
    )
    if category:
        stmt = stmt.where(SparePart.category.ilike(f"%{category}%"))
    if node_type:
        stmt = stmt.where(UserNode.node_type == node_type)
    if min_verified:
        stmt = stmt.where(UserNode.location_verified.is_(True))

    rows = (await db.execute(stmt)).all()
    items = [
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
            is_exact_match=True,
            straight_km=haversine_km(lat, lng, u.lat, u.lng),
            created_at=sp.created_at,
        )
        for sp, u in rows
    ]
    items.sort(key=lambda x: x.straight_km)
    return items


@router.get("/api/search", response_model=SearchResponse)
async def search_parts(
    q: str = Query(..., min_length=1),
    lat: float = Query(21.1161),
    lng: float = Query(78.9836),
    limit: int = Query(15, ge=1, le=50),
    min_verified: bool = Query(False),
    _uid: str = Depends(require_session_user),
    db: AsyncSession = Depends(get_db),
):
    return await search_nearest_parts(db, q, lat, lng, limit, min_verified)
