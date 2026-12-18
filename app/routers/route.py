from fastapi import APIRouter, Depends, Query

from app.auth_session import require_session_user
from app.schemas import RouteResponse
from app.services.routing_service import get_road_route

router = APIRouter(tags=["route"])


@router.get("/api/route", response_model=RouteResponse)
async def compute_route(
    o_lat: float = Query(...),
    o_lng: float = Query(...),
    d_lat: float = Query(...),
    d_lng: float = Query(...),
    _uid: str = Depends(require_session_user),
):
    return await get_road_route(o_lat, o_lng, d_lat, d_lng)
