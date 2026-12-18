from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth_session import require_session_user
from app.db import get_db
from app.models import SparePart, UserNode
from app.routers.users import sync_postgres_point
from app.schemas import IngestCommitRequest
from app.services.extractor import extract_from_file, extract_from_text, prescan_file_offline
from app.services.matcher import fetch_equivalents

router = APIRouter(tags=["ingest"])


@router.post("/api/ingest/prescan")
async def ingest_prescan(
    file: UploadFile = File(...),
    _uid: str = Depends(require_session_user),
    db: AsyncSession = Depends(get_db),
):
    """Fast 100% offline pre-scan (zero LLM) while the UI progress bar is loading."""
    eq_rows = await fetch_equivalents(db)
    content = await file.read()
    return prescan_file_offline(
        content,
        file.filename or "upload.bin",
        (file.content_type or "").lower(),
        eq_rows,
    )


@router.post("/api/ingest")
async def ingest_preview(
    raw_text: str = Form(""),
    file: UploadFile | None = File(None),
    _uid: str = Depends(require_session_user),
    db: AsyncSession = Depends(get_db),
):
    """Stage 1-2 Extraction: returns structured rows with confidence & needs_review (<0.80)."""
    eq_rows = await fetch_equivalents(db)
    if file is not None:
        content = await file.read()
        items = extract_from_file(
            content,
            file.filename or "upload.csv",
            (file.content_type or "").lower(),
            eq_rows,
        )
    elif raw_text.strip():
        items = extract_from_text(raw_text, eq_rows)
    else:
        items = []

    return {
        "total": len(items),
        "needs_review_count": sum(1 for i in items if i.needs_review),
        "items": [i.model_dump() for i in items],
    }


@router.post("/api/ingest/commit")
async def commit_ingested_parts(
    payload: IngestCommitRequest,
    session_uid: str = Depends(require_session_user),
    db: AsyncSession = Depends(get_db),
):
    """Commit human-verified rows to PostgreSQL/SQLite, optionally creating new_owner atomically."""
    target_user_id = payload.user_id or session_uid
    if payload.new_owner is None and target_user_id != session_uid:
        raise HTTPException(status_code=403, detail="Cannot commit stock to another factory account")

    if payload.new_owner is not None:
        o = payload.new_owner
        node = UserNode(
            factory_name=o.factory_name,
            node_type=o.node_type,
            contact_number=o.contact_number,
            address=o.address or "Nagpur Industrial Area",
            lat=o.lat,
            lng=o.lng,
            location_source=o.location_source,
            location_verified=o.location_source in ("gps_pin", "geocoded"),
        )
        db.add(node)
        await db.flush()
        await sync_postgres_point(db, node.id, node.lat, node.lng)
        target_user_id = node.id
    else:
        existing = (
            await db.execute(select(UserNode).where(UserNode.id == target_user_id))
        ).scalar_one_or_none()
        if not existing:
            raise HTTPException(status_code=404, detail="Selected owner node not found")

    for item in payload.items:
        norm_code = item.part_code_normalized or "".join(
            ch for ch in item.canonical_sku.upper() if ch.isalnum()
        )
        db.add(
            SparePart(
                user_id=target_user_id,
                raw_text=item.raw_text,
                canonical_sku=item.canonical_sku,
                part_code_normalized=norm_code,
                brand=item.brand,
                category=item.category,
                specs=item.specs,
                quantity=item.quantity,
                confidence=item.confidence,
                source_type=item.source_type,
                extraction_model=item.extraction_model,
                raw_json_payload=item.raw_json_payload,
            )
        )
    await db.commit()
    return {"ok": True, "user_id": target_user_id, "committed": len(payload.items)}
