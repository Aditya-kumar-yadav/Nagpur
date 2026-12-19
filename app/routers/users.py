import hashlib
import secrets
import httpx
import jwt
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth_session import (
    clear_auth_cookies,
    require_auth_or_pending,
    require_session_user,
    set_pending_cookie,
    set_session_cookie,
)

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
    s = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), s.encode("utf-8"), 120_000).hex()
    return f"pbkdf2${s}${digest}"


def _verify_password(password: str, stored: str | None) -> bool:
    if not stored or "$" not in stored:
        return False
    if stored.startswith("pbkdf2$"):
        parts = stored.split("$")
        if len(parts) != 3:
            return False
        _, salt, _ = parts
        return secrets.compare_digest(_hash_password(password, salt), stored)
    salt, _ = stored.split("$", 1)
    legacy = f"{salt}${hashlib.sha256(f'{salt}:{password}'.encode('utf-8')).hexdigest()}"
    return secrets.compare_digest(legacy, stored)


@router.post("/api/auth/signup", response_model=UserNodeOut)
async def signup_user(payload: AuthSignupIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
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
    set_session_cookie(response, node.id, request)
    return out


@router.post("/api/auth/login", response_model=UserNodeOut)
async def login_user(payload: AuthLoginIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    email_norm = payload.email.strip().lower()
    node = (await db.execute(select(UserNode).where(UserNode.email == email_norm))).scalar_one_or_none()
    if not node or not _verify_password(payload.password, node.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    out = UserNodeOut.model_validate(node)
    out.outside_cluster_warning = is_outside_cluster(node.lat, node.lng)
    set_session_cookie(response, node.id, request)
    return out


@router.post("/api/auth/pending")
async def mark_pending_auth(request: Request, response: Response):
    set_pending_cookie(response, request)
    return {"ok": True}


@router.post("/api/auth/logout")
async def logout_user(response: Response):
    clear_auth_cookies(response)
    return {"ok": True}


_JWKS_CLIENT: jwt.PyJWKClient | None = None


def _get_jwks_client() -> jwt.PyJWKClient:
    global _JWKS_CLIENT
    if _JWKS_CLIENT is None:
        _JWKS_CLIENT = jwt.PyJWKClient(settings.clerk_jwks_url)
    return _JWKS_CLIENT


@router.post("/api/auth/clerk-session")
async def verify_clerk_session(
    request: Request,
    response: Response,
    authorization: str = Header(default=""),
    db: AsyncSession = Depends(get_db),
):
    """Verify a Clerk session JWT using the instance JWKS endpoint."""
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Clerk Bearer token")
    token = authorization.split(" ", 1)[1].strip()
    try:
        signing_key = _get_jwks_client().get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            leeway=60,
            options={"verify_aud": False},
        )
        clerk_uid = claims.get("sub")
        if not clerk_uid:
            raise HTTPException(status_code=401, detail="Invalid Clerk token subject")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=401, detail=f"Clerk JWT verification failed: {exc}")

    node = (
        await db.execute(select(UserNode).where(UserNode.clerk_user_id == clerk_uid))
    ).scalar_one_or_none()
    user_out = None
    if node:
        user_out = UserNodeOut.model_validate(node)
        user_out.outside_cluster_warning = is_outside_cluster(node.lat, node.lng)
        set_session_cookie(response, node.id, request)
    else:
        set_pending_cookie(response, request)

    return {"verified": True, "clerk_user_id": clerk_uid, "user": user_out}


@router.get("/api/auth/config")
async def get_auth_config():
    return {
        "publishable_key": settings.clerk_publishable_key,
        "frontend_api": settings.clerk_frontend_api_url,
        "jwks_url": settings.clerk_jwks_url,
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
async def list_users(
    _uid: str = Depends(require_session_user),
    db: AsyncSession = Depends(get_db),
):
    rows = (await db.execute(select(UserNode).order_by(UserNode.factory_name.asc()))).scalars().all()
    out: list[UserNodeOut] = []
    for r in rows:
        item = UserNodeOut.model_validate(r)
        item.outside_cluster_warning = is_outside_cluster(r.lat, r.lng)
        out.append(item)
    return out


@router.post("/api/users", response_model=UserNodeOut)
async def create_user(
    payload: NewOwnerIn,
    request: Request,
    response: Response,
    _auth: None = Depends(require_auth_or_pending),
    db: AsyncSession = Depends(get_db),
):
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
    set_session_cookie(response, node.id, request)
    return out


@router.get("/api/users/{user_id}", response_model=UserNodeOut)
async def get_user_by_id(
    user_id: str,
    _uid: str = Depends(require_session_user),
    db: AsyncSession = Depends(get_db),
):
    node = (await db.execute(select(UserNode).where(UserNode.id == user_id))).scalar_one_or_none()
    if not node:
        raise HTTPException(status_code=404, detail="User node not found")
    out = UserNodeOut.model_validate(node)
    out.outside_cluster_warning = is_outside_cluster(node.lat, node.lng)
    return out


@router.put("/api/users/{user_id}", response_model=UserNodeOut)
async def update_user_profile(
    user_id: str,
    payload: NewOwnerIn,
    session_uid: str = Depends(require_session_user),
    db: AsyncSession = Depends(get_db),
):
    if session_uid != user_id:
        raise HTTPException(status_code=403, detail="Cannot edit another factory's profile")
    node = (await db.execute(select(UserNode).where(UserNode.id == user_id))).scalar_one_or_none()
    if not node:
        raise HTTPException(status_code=404, detail="User node not found")

    node.factory_name = payload.factory_name
    node.node_type = payload.node_type
    node.contact_number = payload.contact_number
    node.gst_number = payload.gst_number
    node.address = payload.address or node.address
    node.lat = payload.lat
    node.lng = payload.lng
    node.location_source = payload.location_source
    node.location_verified = payload.location_source in ("gps_pin", "geocoded")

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
    session_uid: str = Depends(require_session_user),
    db: AsyncSession = Depends(get_db),
):
    if session_uid != user_id:
        raise HTTPException(status_code=403, detail="Cannot edit another factory's location")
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


@router.get("/api/geocode/suggest")
async def geocode_suggest(q: str = Query(..., min_length=2)):
    """Return top 5 Indian address/city suggestions from Nominatim."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": q, "countrycodes": "in", "format": "json", "limit": 5},
                headers={"User-Agent": "PartPulse-Nagpur/1.0"},
            )
            if r.status_code == 200:
                return [
                    {
                        "lat": round(float(h["lat"]), 6),
                        "lng": round(float(h["lon"]), 6),
                        "display_name": h.get("display_name", q),
                    }
                    for h in r.json()
                ]
    except Exception:
        pass
    return []


@router.get("/api/geocode/reverse")
async def geocode_reverse(lat: float = Query(...), lng: float = Query(...)):
    """Convert clicked/dragged map coordinates into a readable address."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.get(
                "https://nominatim.openstreetmap.org/reverse",
                params={"lat": lat, "lon": lng, "format": "json"},
                headers={"User-Agent": "PartPulse-Nagpur/1.0"},
            )
            if r.status_code == 200 and r.json().get("display_name"):
                return {"display_name": r.json()["display_name"]}
    except Exception:
        pass
    return {"display_name": f"{lat:.5f}, {lng:.5f} (Pinned in India)"}
