import time
import httpx

from app.config import settings
from app.schemas import RouteResponse, TrafficSegment
from app.services.geo_search import haversine_km

# 300s TTL in-memory route cache: route:{oLat}:{oLng}:{dLat}:{dLng}
_ROUTE_CACHE: dict[str, tuple[float, RouteResponse]] = {}
CACHE_TTL_SECONDS = 300.0
_HTTP_CLIENT: httpx.AsyncClient | None = None


def _get_http_client() -> httpx.AsyncClient:
    """Reuse a persistent HTTP client with connection pooling for faster routing calls."""
    global _HTTP_CLIENT
    if _HTTP_CLIENT is None or _HTTP_CLIENT.is_closed:
        _HTTP_CLIENT = httpx.AsyncClient(
            timeout=5.0,
            limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
        )
    return _HTTP_CLIENT


def _split_traffic_segments(coords: list[list[float]], congestion_list: list[str] | None = None) -> list[TrafficSegment]:
    """Build color-coded roadway segments (green=clear, amber=moderate, red=heavy)."""
    if len(coords) < 2:
        return []

    color_map = {
        "low": ("clear", "#10B981"),
        "clear": ("clear", "#10B981"),
        "moderate": ("moderate", "#F59E0B"),
        "heavy": ("heavy", "#EF4444"),
        "severe": ("heavy", "#EF4444"),
    }

    if congestion_list and len(congestion_list) == len(coords) - 1:
        segments: list[TrafficSegment] = []
        for idx, cong in enumerate(congestion_list):
            label, hex_c = color_map.get(cong, ("clear", "#10B981"))
            pair = [coords[idx], coords[idx + 1]]
            if segments and segments[-1].congestion == label:
                segments[-1].coordinates.append(coords[idx + 1])
            else:
                segments.append(TrafficSegment(congestion=label, color=hex_c, coordinates=pair))
        return segments

    # Chunk OSRM polyline into 3 realistic MIDC corridor segments when live traffic API key isn't set
    n = len(coords)
    if n <= 3:
        return [TrafficSegment(congestion="clear", color="#10B981", coordinates=coords)]
    c1 = max(1, n // 3)
    c2 = max(c1 + 1, (2 * n) // 3)
    return [
        TrafficSegment(congestion="clear", color="#10B981", coordinates=coords[: c1 + 1]),
        TrafficSegment(congestion="moderate", color="#F59E0B", coordinates=coords[c1 : c2 + 1]),
        TrafficSegment(congestion="clear", color="#10B981", coordinates=coords[c2:]),
    ]


async def get_road_route(o_lat: float, o_lng: float, d_lat: float, d_lng: float) -> RouteResponse:
    """
    Hybrid Routing Service:
    1. Mapbox Directions (driving-traffic) if MAPBOX_ACCESS_TOKEN is set
    2. Public/Self-hosted OSRM (router.project-osrm.org)
    3. Haversine straight-line fallback
    """
    cache_key = f"route:{o_lat:.4f}:{o_lng:.4f}:{d_lat:.4f}:{d_lng:.4f}"
    now = time.time()
    cached = _ROUTE_CACHE.get(cache_key)
    if cached and (now - cached[0]) < CACHE_TTL_SECONDS:
        return cached[1]

    # 1. Mapbox Directions (driving-traffic)
    if settings.mapbox_access_token:
        try:
            url = (
                f"https://api.mapbox.com/directions/v5/mapbox/driving-traffic/"
                f"{o_lng},{o_lat};{d_lng},{d_lat}"
            )
            params = {
                "geometries": "geojson",
                "overview": "full",
                "annotations": "congestion",
                "access_token": settings.mapbox_access_token,
            }
            client = _get_http_client()
            r = await client.get(url, params=params)
            if r.status_code == 200:
                data = r.json()
                route = data["routes"][0]
                coords = route["geometry"]["coordinates"]
                cong = route.get("legs", [{}])[0].get("annotation", {}).get("congestion", [])
                resp = RouteResponse(
                    provider="mapbox",
                    distance_km=round(route["distance"] / 1000.0, 2),
                    duration_minutes=round(route["duration"] / 60.0, 1),
                    traffic_summary="Live Mapbox Traffic",
                    geometry=route["geometry"],
                    segments=_split_traffic_segments(coords, cong),
                )
                _ROUTE_CACHE[cache_key] = (now, resp)
                return resp
        except Exception:
            pass

    # 2. OSRM Real-World Roadway Geometry
    try:
        url = f"{settings.osrm_base_url.rstrip('/')}/route/v1/driving/{o_lng},{o_lat};{d_lng},{d_lat}"
        params = {"overview": "full", "geometries": "geojson"}
        client = _get_http_client()
        r = await client.get(url, params=params)
        if r.status_code == 200:
            data = r.json()
            if data.get("routes"):
                route = data["routes"][0]
                coords = route["geometry"]["coordinates"]
                resp = RouteResponse(
                    provider="osrm",
                    distance_km=round(route["distance"] / 1000.0, 2),
                    duration_minutes=round(route["duration"] / 60.0, 1),
                    traffic_summary="OSRM Roadway + MIDC Corridor Estimate",
                    geometry=route["geometry"],
                    segments=_split_traffic_segments(coords),
                )
                _ROUTE_CACHE[cache_key] = (now, resp)
                return resp
    except Exception:
        pass

    # 3. Haversine Resilient Fallback
    dist = haversine_km(o_lat, o_lng, d_lat, d_lng)
    road_est = round(dist * 1.28, 2)
    eta_min = round(max(4.0, (road_est / 26.0) * 60.0), 1)
    coords = [[o_lng, o_lat], [d_lng, d_lat]]
    resp = RouteResponse(
        provider="haversine",
        distance_km=road_est,
        duration_minutes=eta_min,
        traffic_summary="Offline Haversine Fallback",
        geometry={"type": "LineString", "coordinates": coords},
        segments=_split_traffic_segments(coords),
    )
    _ROUTE_CACHE[cache_key] = (now, resp)
    return resp
