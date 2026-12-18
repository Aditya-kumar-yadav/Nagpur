import hashlib
import secrets
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.models import UserNode
from app.schemas import AuthLoginIn, AuthSignupIn, GeocodeResultOut, NewOwnerIn, UserLocationUpdateIn, UserNodeOut
from app.services.geo_search import haversine_km

router = APIRouter(tags=["users"])

# Cluster centers: MIDC Hingna & MIDC Butibori
CLUSTER_CENTERS = [
    (21.1161, 78.9836),
    (20.9234, 78.9438),
]

_GEOCODE_CACHE: dict[str, GeocodeResultOut] = {}


def is_outside_cluster(lat: float, lng: float) -> bool:
    return min(haversine_km(lat, lng, c_lat, c_lng) for c_lat, c_lng in CLUSTER_CENTERS) > 50.0


async def sync_postgres_point(db: AsyncSession, user_id: str, lat: float, lng: float) -> None:
    if settings.is_postgres:
        await db.execute(
            text(
                "UPDATE users SET location = ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography "
                "WHERE id = :uid"
            ),
            {"lng": lng, "lat": lat, "uid": user_id},
        )


def _hash_password(password: str, salt: str | None = None) -> str:
    s = salt or secrets.token_hex(8)
    digest = hashlib.sha256(f"{s}:{password}".encode("utf-8")).hexdigest()
    return f"{s}${digest}"


def _verify_password(password: str, stored: str | None) -> bool:
    if not stored or "$" not in stored:
        return False
    salt, _ = stored.split("$", 1)
    return secrets.compare_digest(_hash_password(password, salt), stored)


@router.post("/api/auth/signup", response_model=UserNodeOut)
async def signup_user(payload: AuthSignupIn, db: AsyncSession = Depends(get_db)):
    email_norm = payload.email.strip().lower()
    existing = (await db.execute(select(UserNode).where(UserNode.email == email_norm))).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=400, detail="An account with this email already exists")

    node = UserNode(
        email=email_norm,
        password_hash=_hash_password(payload.password),
        factory_name=payload.factory_name,
        node_type=payload.node_type,
        contact_number=payload.contact_number,
        gst_number=payload.gst_number,
        address=payload.address or "Nagpur MIDC",
        lat=payload.lat,
        lng=payload.lng,
        location_source=payload.location_source,
        location_verified=payload.location_source in ("gps_pin", "geocoded"),
    )
    db.add(node)
    await db.flush()
    await sync_postgres_point(db, node.id, node.lat, node.lng)
    await db.commit()
    await db.refresh(node)

    out = UserNodeOut.model_validate(node)
    out.outside_cluster_warning = is_outside_cluster(node.lat, node.lng)
    return out


@router.post("/api/auth/login", response_model=UserNodeOut)
async def login_user(payload: AuthLoginIn, db: AsyncSession = Depends(get_db)):
    email_norm = payload.email.strip().lower()
    node = (await db.execute(select(UserNode).where(UserNode.email == email_norm))).scalar_one_or_none()
    if not node or not _verify_password(payload.password, node.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    out = UserNodeOut.model_validate(node)
    out.outside_cluster_warning = is_outside_cluster(node.lat, node.lng)
    return out


@router.get("/api/auth/config")
async def get_auth_config():
    return {
        "publishable_key": settings.clerk_publishable_key,
        "frontend_api": "https://proud-snapper-1772.clerk.accounts.dev",
    }


@router.get("/api/users/by-clerk/{clerk_user_id}", response_model=UserNodeOut | None)
async def get_user_by_clerk(clerk_user_id: str, db: AsyncSession = Depends(get_db)):
    node = (
        await db.execute(select(UserNode).where(UserNode.clerk_user_id == clerk_user_id))
    ).scalar_one_or_none()
    if not node:
        return None
    out = UserNodeOut.model_validate(node)
    out.outside_cluster_warning = is_outside_cluster(node.lat, node.lng)
    return out


@router.get("/api/users", response_model=list[UserNodeOut])
async def list_users(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(UserNode).order_by(UserNode.factory_name.asc()))).scalars().all()
    out: list[UserNodeOut] = []
    for r in rows:
        item = UserNodeOut.model_validate(r)
        item.outside_cluster_warning = is_outside_cluster(r.lat, r.lng)
        out.append(item)
    return out


@router.post("/api/users", response_model=UserNodeOut)
async def create_user(payload: NewOwnerIn, db: AsyncSession = Depends(get_db)):
    verified = payload.location_source in ("gps_pin", "geocoded")
    node = UserNode(
        clerk_user_id=payload.clerk_user_id,
        factory_name=payload.factory_name,
        node_type=payload.node_type,
        contact_number=payload.contact_number,
        gst_number=payload.gst_number,
        address=payload.address or "Nagpur Industrial Area",
        lat=payload.lat,
        lng=payload.lng,
        location_source=payload.location_source,
        location_verified=verified,
    )
    db.add(node)
    await db.flush()
    await sync_postgres_point(db, node.id, node.lat, node.lng)
    await db.commit()
    await db.refresh(node)

    out = UserNodeOut.model_validate(node)
    out.outside_cluster_warning = is_outside_cluster(node.lat, node.lng)
    return out


@router.patch("/api/users/{user_id}/location", response_model=UserNodeOut)
async def update_user_location(
    user_id: str,
    payload: UserLocationUpdateIn,
    db: AsyncSession = Depends(get_db),
):
    node = (await db.execute(select(UserNode).where(UserNode.id == user_id))).scalar_one_or_none()
    if not node:
        raise HTTPException(status_code=404, detail="User node not found")

    node.lat = payload.lat
    node.lng = payload.lng
    if payload.address is not None:
        node.address = payload.address
    node.location_source = payload.location_source
    node.location_verified = payload.location_source in ("gps_pin", "geocoded")

    await sync_postgres_point(db, node.id, node.lat, node.lng)
    await db.commit()
    await db.refresh(node)

    out = UserNodeOut.model_validate(node)
    out.outside_cluster_warning = is_outside_cluster(node.lat, node.lng)
    return out


@router.get("/api/geocode", response_model=GeocodeResultOut)
async def geocode_address(q: str = Query(..., min_length=2)):
    key = " ".join(q.strip().lower().split())
    if key in _GEOCODE_CACHE:
        return _GEOCODE_CACHE[key]

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": q, "format": "json", "limit": 1},
                headers={"User-Agent": "PartPulse-Nagpur/1.0"},
            )
            if r.status_code == 200 and r.json():
                hit = r.json()[0]
                res = GeocodeResultOut(
                    lat=round(float(hit["lat"]), 6),
                    lng=round(float(hit["lon"]), 6),
                    display_name=hit.get("display_name", q),
                    provider="nominatim",
                )
                _GEOCODE_CACHE[key] = res
                return res
    except Exception:
        pass

    # Graceful offline fallback to Nagpur MIDC Hingna / Butibori
    if "butibori" in key:
        return GeocodeResultOut(
            lat=20.9234,
            lng=78.9438,
            display_name="MIDC Butibori Industrial Area, Nagpur (Offline Fallback)",
            provider="cluster-fallback",
        )
    return GeocodeResultOut(
        lat=21.1161,
        lng=78.9836,
        display_name="MIDC Hingna Industrial Estate, Nagpur (Offline Fallback)",
        provider="cluster-fallback",
    )
