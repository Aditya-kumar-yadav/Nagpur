# PartPulse — Single-Folder Deployment

Unified FastAPI + MapLibre GL JS spare-part search & live roadway routing app.

## Run Locally (One Command)
```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Open **http://localhost:8000** (Uploader: **http://localhost:8000/upload/**, API Docs: **http://localhost:8000/docs**).

## Production PostgreSQL 16 + PostGIS + pgvector
```powershell
docker compose up -d
# Set DATABASE_URL=postgresql+asyncpg://partpulse:partpulse_dev_password@localhost:5432/partpulse in .env
```
