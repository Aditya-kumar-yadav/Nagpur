from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.auth_session import get_session_user_id, has_pending_auth
from app.config import settings
from app.db import AsyncSessionLocal, Base, engine, init_extensions_and_indexes
from app.routers import ingest, route, search, users
from app.seed import seed_if_empty


@asynccontextmanager
async def lifespan(_app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await init_extensions_and_indexes()
    async with AsyncSessionLocal() as db:
        await seed_if_empty(db)
    yield


app = FastAPI(
    title="PartPulse Next — PostGIS + Live Traffic Spare Network",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(self)"
    return response

app.include_router(users.router)
app.include_router(ingest.router)
app.include_router(search.router)
app.include_router(route.router)


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "engine": "postgis" if settings.is_postgres else "sqlite-fallback",
    }


STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
NO_CACHE_HEADERS = {"Cache-Control": "no-store, no-cache, must-revalidate"}


def _serve_html(rel_path: str) -> FileResponse:
    return FileResponse(str(STATIC_DIR / rel_path), media_type="text/html", headers=NO_CACHE_HEADERS)


@app.get("/login")
@app.get("/login/")
@app.get("/login/index.html")
async def login_page(request: Request):
    if get_session_user_id(request):
        return RedirectResponse(url="/", status_code=302)
    return _serve_html("login/index.html")


@app.get("/")
@app.get("/index.html")
async def home_page(request: Request):
    if not get_session_user_id(request):
        return RedirectResponse(url="/login", status_code=302)
    return _serve_html("index.html")


@app.get("/upload")
@app.get("/upload/")
@app.get("/upload/index.html")
async def upload_page(request: Request):
    if not get_session_user_id(request):
        return RedirectResponse(url="/login", status_code=302)
    return _serve_html("upload/index.html")


@app.get("/profile")
@app.get("/profile/")
@app.get("/profile/index.html")
async def profile_page(request: Request):
    if not (get_session_user_id(request) or has_pending_auth(request)):
        return RedirectResponse(url="/login", status_code=302)
    return _serve_html("profile/index.html")


if STATIC_DIR.exists():
    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
