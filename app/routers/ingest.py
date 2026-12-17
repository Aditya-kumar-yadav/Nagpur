from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import SparePart, UserNode
from app.schemas import IngestCommitRequest, UserNodeOut
from app.services.extractor import extract_from_file, extract_from_text
from app.services.matcher import fetch_equivalents

router = APIRouter(tags=["ingest"])


@router.get("/api/users", response_model=list[UserNodeOut])
async def list_users(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(UserNode).order_by(UserNode.factory_name.asc()))).scalars().all()
    return list(rows)


@router.post("/api/ingest")
async def ingest_preview(
    raw_text: str = Form(""),
    file: UploadFile | None = File(None),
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
    db: AsyncSession = Depends(get_db),
):
    """Commit human-verified rows to PostgreSQL/SQLite."""
    for item in payload.items:
        norm_code = item.part_code_normalized or "".join(
            ch for ch in item.canonical_sku.upper() if ch.isalnum()
        )
        db.add(
            SparePart(
                user_id=payload.user_id,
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
    return {"ok": True, "committed": len(payload.items)}
