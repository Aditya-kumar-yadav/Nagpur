# PartPulse — Hyperlocal Spare-Part Emergency Network & Live Traffic Routing

> **When a factory production line stops, every minute costs thousands of rupees.**  
> Snap a photo of a messy paper register, drop an Excel sheet, or paste a WhatsApp message—**PartPulse** extracts and normalizes spare parts across brands, finds the nearest verified factory or dealer with stock, and animates the fastest live-traffic road route straight to their gate.

**Live Deployment:** [https://nagpur-quxj.onrender.com](https://nagpur-quxj.onrender.com)

---

## Why PartPulse Wins

| Problem in Industrial Clusters (MIDC Hingna / Butibori & Beyond) | How PartPulse Solves It |
| --- | --- |
| **Messy, unstructured inventory** (handwritten registers, WhatsApp forwards, inconsistent Excel sheets) | **3-Stage Offline-First + AI Extraction:** Instant local OCR/table pre-scan (`rapidocr-onnxruntime` / `openpyxl` / `pypdf`) → structured LLM extraction (`instructor` + `gemini-3-flash` / `docling` / `MinerU`) → human-in-the-loop review for `<80%` confidence rows. |
| **Cross-brand part confusion** (`SKF 6205-2RS` vs `FAG 6205-2RSR` vs `brg 6205 2rs`) | **Exact-Code Regex Gate + RapidFuzz + Equivalence Graph:** Prevents false numeric matches (`6205` never matches `6208`) and resolves equivalents automatically via `equivalents.group_id`. |
| **Blind distance vs. real road ETA** | **PostGIS / Haversine + Parallel Live Traffic Routing:** Pre-fetches live road routes (`Mapbox driving-traffic` → `Google Routes` → `OSRM` → `Haversine` fallback) for the top 3 matches and picks the **fastest (`BEST`)** supplier by real ETA. |
| **Unverified locations & open endpoints** | **GPS-Pinned Onboarding + Server-Side Security Gate:** 4-step factory wizard with India map pin & Nominatim geocoding, Clerk Google SSO + PBKDF2 auth, HMAC-signed `HttpOnly` cookies, and `403` ownership enforcement. |

---

## System Architecture

```mermaid
flowchart LR
    U["Factory / Dealer User"] -->|"/login & /profile (Clerk / Email + GPS Pin)"| AUTH["auth_session.py (HMAC HttpOnly Cookie)"]
    U -->|"/upload (Photo / PDF / XLSX / WhatsApp Text)"| PRE["Stage 0: Offline Pre-Scan (RapidOCR / OpenPyXL / PyPDF)"]
    PRE --> EXT["Stage 1: Structured Extraction (Instructor + Gemini-3-Flash / Docling)"]
    EXT --> MAT["Stage 2: Regex Gate + RapidFuzz + Cross-Brand Graph"]
    MAT -->|"Confidence < 0.80 Flagged"| REV["Human-in-the-Loop Review & Commit"]
    REV --> DB[("PostgreSQL + PostGIS / SQLite WAL\nusers | equivalents | spare_parts")]
    U -->|"/ (Search Part)"| GEO["geo_search.py (Equivalence Expansion + KNN)"]
    GEO --> DB
    GEO --> RTE["routing_service.py (Mapbox Traffic / Google / OSRM)"]
    RTE --> MAP["MapLibre GL JS (YOU Pin + Green Matches + Animated Route)"]
```

---

## Key Features Implemented

- **Interactive MapLibre GL JS Command Map (`/`):**
  - Distinct pulsing crimson **`YOU`** marker auto-centered on your registered factory gate.
  - Zero-overlap dynamic factory dots with hover tooltips (`Factory • km • ETA • Traffic`).
  - Searching turns **all matching suppliers emerald green**, computes live ETA & traffic in parallel, highlights the fastest supplier as **`BEST • X min`**, smoothly zooms out to frame `YOU` + nearest 3 matches, and animates the traffic-colored route.
  - Tapping any green supplier flies smoothly into that factory gate (`zoom: 15.2`) as **`FINAL PICK`** with `Call Now` and `Go Maps` actions; tapping empty map space zooms back out to the route overview.
- **3-Stage Messy Stock Ingestion (`/upload`):**
  - Supports **images** (`.png`, `.jpg`, `.webp`), **spreadsheets/docs** (`.xlsx`, `.csv`, `.pdf`), and **WhatsApp/free text**.
  - Runs 100% offline pre-scanning during upload animation, followed by structured extraction and an inline editable review table before committing to the database.
- **4-Step Verified Factory Onboarding (`/profile`):**
  - Collects factory name, role (`factory` | `dealer` | `repair_shop`), `+91` 10-digit WhatsApp contact, GSTIN/MIDC plot, and interactive India map pin with Nominatim autocomplete & reverse geocoding.
- **Production-Grade Security (`app/auth_session.py`, `app/main.py`):**
  - Server-side `302` redirect to `/login` for unauthenticated `/`, `/upload`, and `/profile` requests.
  - `401` enforcement across `/api/users`, `/api/search`, `/api/catalog`, `/api/route`, and `/api/ingest*`.
  - `403` ownership checks on profile updates, location updates, and stock commits.
  - `PBKDF2-HMAC-SHA256` password hashing (120,000 iterations), `RS256` Clerk JWKS verification, HTTPS-aware `HttpOnly` cookies, and strict security response headers.

---

## Project Structure

```text
nagpur/
├── app/
│   ├── main.py                 # FastAPI app, security headers, server-side auth gates, static mount
│   ├── auth_session.py         # HMAC-SHA256 HttpOnly cookie signing & FastAPI auth dependencies
│   ├── config.py               # Environment settings (.env)
│   ├── db.py                   # Async SQLAlchemy (PostgreSQL + PostGIS / SQLite WAL fallback)
│   ├── models.py               # UserNode (users), EquivalentPart (equivalents), SparePart (spare_parts)
│   ├── schemas.py              # Pydantic v2 validation (10-digit phone, non-zero lat/lng, RouteResponse)
│   ├── seed.py                 # Auto-seeding for MIDC Hingna & Butibori factories and SKUs
│   ├── routers/
│   │   ├── users.py            # Auth (Clerk + PBKDF2), user CRUD, Nominatim geocode/suggest/reverse
│   │   ├── ingest.py           # /api/ingest/prescan, /api/ingest, /api/ingest/commit
│   │   ├── search.py           # /api/search, /api/catalog
│   │   └── route.py            # /api/route
│   └── services/
│       ├── extractor.py        # RapidOCR/OpenPyXL/PyPDF pre-scan + Instructor/Gemini/Docling/MinerU
│       ├── matcher.py          # Regex part-code gate + RapidFuzz + cross-brand resolution
│       ├── geo_search.py       # Equivalence group expansion + PostGIS <-> / Haversine ranking
│       └── routing_service.py  # Mapbox driving-traffic -> Google Routes -> OSRM -> Haversine
├── static/
│   ├── index.html              # MapLibre GL JS search, live traffic routing & animated route UI
│   ├── login/index.html        # Clerk Google SSO + Email/Password login & signup
│   ├── profile/index.html      # 4-step factory onboarding & interactive India map pin
│   ├── upload/index.html       # Messy ledger/photo/text importer & <80% confidence review table
│   └── typography.css          # Outfit + Roboto + JetBrains Mono design system
├── docker-compose.yml          # PostgreSQL 16 + PostGIS + pgvector container
├── render.yaml                 # Render Web Service blueprint
├── requirements.txt            # Full dependencies (with Docling)
└── requirements-render.txt     # Lightweight production dependencies for Render
```

---

## Run Locally (One Command)

```powershell
# 1. Create virtual environment & install dependencies
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-render.txt

# 2. Configure .env (copy .env.example and add optional API keys)
copy .env.example .env

# 3. Start unified FastAPI + UI server (auto-seeds SQLite DB on first boot)
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open **[http://127.0.0.1:8000/login](http://127.0.0.1:8000/login)** (API Docs: **[http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)**).

### Optional: Production PostgreSQL 16 + PostGIS + pgvector
```powershell
docker compose up -d
# Set in .env:
# DATABASE_URL=postgresql+asyncpg://partpulse:partpulse_dev_password@localhost:5432/partpulse
```

---

## Deploy on Render

- **Build Command:** `pip install -r requirements-render.txt`
- **Start Command:** `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- **Health Check Path:** `/api/health`
- **Environment Variables:** `PYTHON_VERSION`, `DATABASE_URL`, `GEMINI_API_KEY`, `MAPBOX_ACCESS_TOKEN`, `OSRM_BASE_URL`, `CLERK_SECRET_KEY`, `CLERK_PUBLISHABLE_KEY`, `CLERK_FRONTEND_API_URL`, `CLERK_BACKEND_API_URL`, `CLERK_JWKS_URL`.
