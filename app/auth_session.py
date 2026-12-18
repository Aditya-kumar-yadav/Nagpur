import base64
import hashlib
import hmac
import json
import secrets
import time
from fastapi import HTTPException, Request, Response

from app.config import settings

SESSION_COOKIE = "pp_session"
PENDING_COOKIE = "pp_pending"
_EPHEMERAL_FALLBACK = secrets.token_hex(32)


def _secret_bytes() -> bytes:
    raw = (settings.clerk_secret_key or _EPHEMERAL_FALLBACK).strip()
    return hashlib.sha256(f"partpulse-session-v1:{raw}".encode("utf-8")).digest()


def _is_https(request: Request | None) -> bool:
    if not request:
        return False
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").lower()
    return proto == "https"


def _sign(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_secret_bytes(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def _verify(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    try:
        b64, sig = token.split(".", 1)
        expected = hmac.new(_secret_bytes(), b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        padded = b64 + "=" * (-len(b64) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        if data.get("exp", 0) < time.time():
            return None
        return data
    except Exception:
        return None


def set_session_cookie(response: Response, user_id: str, request: Request | None = None) -> None:
    token = _sign({"uid": user_id, "exp": int(time.time()) + 7 * 24 * 3600})
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        httponly=True,
        secure=_is_https(request),
        samesite="lax",
        path="/",
        max_age=7 * 24 * 3600,
    )
    response.delete_cookie(PENDING_COOKIE, path="/")


def set_pending_cookie(response: Response, request: Request | None = None) -> None:
    token = _sign({"pending": True, "exp": int(time.time()) + 1800})
    response.set_cookie(
        key=PENDING_COOKIE,
        value=token,
        httponly=True,
        secure=_is_https(request),
        samesite="lax",
        path="/",
        max_age=1800,
    )


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(PENDING_COOKIE, path="/")


def get_session_user_id(request: Request) -> str | None:
    data = _verify(request.cookies.get(SESSION_COOKIE))
    if not data:
        return None
    uid = data.get("uid")
    return str(uid) if uid else None


def has_pending_auth(request: Request) -> bool:
    data = _verify(request.cookies.get(PENDING_COOKIE))
    return bool(data and data.get("pending"))


def require_session_user(request: Request) -> str:
    uid = get_session_user_id(request)
    if not uid:
        raise HTTPException(status_code=401, detail="Authentication required")
    return uid


def require_auth_or_pending(request: Request) -> None:
    if not (get_session_user_id(request) or has_pending_auth(request)):
        raise HTTPException(status_code=401, detail="Authentication required")
