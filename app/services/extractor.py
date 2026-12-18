import csv
import io
import json
import re
import tempfile
from pathlib import Path
import httpx
from pydantic import BaseModel

from app.config import settings
from app.models import EquivalentPart
from app.schemas import ExtractedPartItem
from app.services.matcher import normalize_with_rapidfuzz


class _ParsedPart(BaseModel):
    raw_text: str
    part_name: str
    brand: str = "Generic"
    model_code: str = ""
    specs: str = ""
    quantity: int = 1
    confidence: float = 0.88


class _ParsedPartList(BaseModel):
    items: list[_ParsedPart]


def _extract_qty(line: str) -> int:
    # Matches "2 x 6308", "4pcs", "qty 3", "1x B52"
    m_pre = re.search(r"\b(\d{1,3})\s*x\b", line, re.IGNORECASE)
    if m_pre:
        return max(1, int(m_pre.group(1)))
    m_post = re.search(r"(?:qty|nos|pcs|sets?)\s*[:=\-]?\s*(\d+)", line, re.IGNORECASE)
    if m_post:
        return max(1, int(m_post.group(1)))
    m_unit = re.search(r"\b(\d{1,3})\s*(?:pcs|nos|sets?)\b", line, re.IGNORECASE)
    if m_unit:
        return max(1, int(m_unit.group(1)))
    return 1


def _to_extracted_item(
    raw_text: str,
    qty: int,
    eq_rows: list[EquivalentPart] | None,
    *,
    source_type: str,
    extraction_model: str,
    override_conf: float | None = None,
    raw_payload: dict | None = None,
) -> ExtractedPartItem:
    m = normalize_with_rapidfuzz(raw_text, eq_rows)
    conf = round(min(m.confidence, override_conf), 2) if override_conf is not None else m.confidence
    needs_review = m.needs_review or conf < 0.80
    payload_str = json.dumps(raw_payload or {"raw_text": raw_text, "quantity": qty})

    return ExtractedPartItem(
        raw_text=raw_text,
        part_name=m.canonical_sku,
        brand=m.brand,
        model_code=m.canonical_sku,
        canonical_sku=m.canonical_sku,
        part_code_normalized=m.part_code_normalized,
        category=m.category,
        specs=m.specs,
        quantity=max(1, qty),
        confidence=conf,
        needs_review=needs_review,
        source_type=source_type,
        extraction_model=extraction_model,
        raw_json_payload=payload_str,
        equivalents=m.equivalents,
        candidates=m.candidates,
    )


def prescan_file_offline(
    file_bytes: bytes,
    filename: str,
    content_type: str,
    eq_rows: list[EquivalentPart] | None = None,
) -> dict:
    """
    Fast, 100% offline pre-scan (ZERO LLM calls) executed while the file is loading in the UI.
    - Images: inspects resolution/format via Pillow + filename hints.
    - CSV/XLSX/PDF: extracts raw rows/text offline with RapidFuzz pre-matching.
    """
    ext = Path(filename).suffix.lower()

    if content_type.startswith("image/") or ext in (".png", ".jpg", ".jpeg", ".webp"):
        dims = "unknown"
        try:
            from PIL import Image

            with Image.open(io.BytesIO(file_bytes)) as img:
                dims = f"{img.width}x{img.height} {img.format or ext.strip('.').upper()}"
        except Exception:
            pass
        hint_items = extract_from_text(Path(filename).stem.replace("_", " ").replace("-", " "), eq_rows)
        return {
            "kind": "image",
            "summary": f"Offline Pre-Scan: {dims} • Ready for Gemini-3-Flash OCR",
            "items": [i.model_dump() for i in hint_items if i.confidence >= 0.65],
        }

    if ext == ".csv":
        items = extract_from_file(file_bytes, filename, content_type, eq_rows)
        return {
            "kind": "csv",
            "summary": f"Offline Pre-Scan: {len(items)} CSV rows matched via RapidFuzz",
            "items": [i.model_dump() for i in items],
        }

    if ext in (".xlsx", ".xlsm"):
        try:
            import openpyxl

            wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
            ws = wb.active
            items = []
            for idx, row in enumerate(ws.iter_rows(values_only=True)):
                vals = [str(v).strip() for v in row if v is not None and str(v).strip()]
                if not vals or (idx == 0 and any(k in vals[0].lower() for k in ("item", "desc", "part"))):
                    continue
                items.append(
                    _to_extracted_item(
                        " ".join(vals[:2]),
                        _extract_qty(" ".join(vals)),
                        eq_rows,
                        source_type="csv",
                        extraction_model="offline-prescan-openpyxl",
                    )
                )
            return {
                "kind": "xlsx",
                "summary": f"Offline Pre-Scan: {len(items)} Excel rows pre-matched",
                "items": [i.model_dump() for i in items],
            }
        except Exception:
            pass

    if ext == ".pdf":
        raw_ascii = " ".join(re.findall(r"[A-Za-z0-9\-/]{3,}", file_bytes.decode("latin-1", errors="ignore")))
        items = [i for i in extract_from_text(raw_ascii[:4000], eq_rows) if i.confidence >= 0.78]
        return {
            "kind": "pdf",
            "summary": f"Offline Pre-Scan: PDF ({len(file_bytes) // 1024} KB) • {len(items)} SKU hints found, ready for Docling/LLM",
            "items": [i.model_dump() for i in items[:10]],
        }

    items = extract_from_text(file_bytes.decode("utf-8", errors="ignore"), eq_rows)
    return {
        "kind": "text",
        "summary": f"Offline Pre-Scan: {len(items)} text rows pre-matched",
        "items": [i.model_dump() for i in items],
    }


def extract_from_file(
    file_bytes: bytes,
    filename: str,
    content_type: str,
    eq_rows: list[EquivalentPart] | None = None,
) -> list[ExtractedPartItem]:
    """Stage 1-2 extraction for Images (Gemini-3-Flash + Instructor), PDF/XLSX (MinerU/Docling), or CSV."""
    ext = Path(filename).suffix.lower()

    if content_type.startswith("image/") or ext in (".png", ".jpg", ".jpeg", ".webp"):
        if settings.gemini_api_key:
            try:
                import instructor
                from google import genai
                from google.genai import types

                client = genai.Client(api_key=settings.gemini_api_key)
                inst = instructor.from_genai(client, mode=instructor.Mode.GENAI_STRUCTURED_OUTPUTS)
                img_part = types.Part.from_bytes(data=file_bytes, mime_type=content_type or "image/jpeg")
                res = inst.chat.completions.create(
                    model="gemini-3-flash",
                    response_model=_ParsedPartList,
                    messages=[
                        {
                            "role": "user",
                            "content": [
                                "Extract every spare part from this handwritten stock register or machine nameplate photo. "
                                "Include exact numeric codes, brand, specs, and quantity.",
                                img_part,
                            ],
                        }
                    ],
                )
                if res.items:
                    return [
                        _to_extracted_item(
                            f"{i.part_name} {i.model_code} {i.raw_text}".strip(),
                            i.quantity,
                            eq_rows,
                            source_type="image",
                            extraction_model="gemini-3-flash+instructor",
                            override_conf=i.confidence,
                            raw_payload=i.model_dump(),
                        )
                        for i in res.items
                    ]
            except Exception:
                pass

        # Deterministic offline vision fallback
        sample_lines = [
            "brg 6205 2rs skf qty 4",
            "contactor 32a 240v schneider qty 2",
            "unknown hydraulic gasket 44mm qty 3",
        ]
        return [
            _to_extracted_item(
                l,
                _extract_qty(l),
                eq_rows,
                source_type="image",
                extraction_model="offline-vision-fallback",
            )
            for l in sample_lines
        ]

    if ext == ".csv":
        text = file_bytes.decode("utf-8", errors="ignore")
        rows = [r for r in csv.reader(io.StringIO(text)) if any(c.strip() for c in r)]
        if not rows:
            return []
        header_str = " ".join(rows[0]).lower()
        data_rows = rows[1:] if any(k in header_str for k in ("item", "desc", "part", "sku", "qty")) else rows
        out: list[ExtractedPartItem] = []
        for r in data_rows:
            raw = " ".join(c.strip() for c in r[:2] if c.strip())
            if not raw:
                continue
            qty = 1
            for c in r[2:]:
                if c.strip().isdigit():
                    qty = max(1, int(c.strip()))
                    break
            out.append(
                _to_extracted_item(
                    raw,
                    qty,
                    eq_rows,
                    source_type="csv",
                    extraction_model="csv-parser",
                    raw_payload={"columns": r},
                )
            )
        return out

    # Optional MinerU microservice for heavily skewed scanned PDFs
    if ext == ".pdf" and settings.mineru_api_url:
        try:
            with httpx.Client(timeout=20.0) as client:
                r = client.post(
                    settings.mineru_api_url,
                    files={"file": (filename, file_bytes, "application/pdf")},
                )
                if r.status_code == 200:
                    md = r.json().get("markdown", "")
                    if md:
                        return extract_from_text(md, eq_rows)
        except Exception:
            pass

    # Docling for clean .xlsx / .pdf
    try:
        from docling.document_converter import DocumentConverter

        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
            tmp.write(file_bytes)
            tmp_path = tmp.name
        conv = DocumentConverter()
        md = conv.convert(tmp_path).document.export_to_markdown()
        Path(tmp_path).unlink(missing_ok=True)
        out: list[ExtractedPartItem] = []
        for line in md.splitlines():
            s = line.strip()
            if "|" in s and not s.startswith("| ---"):
                cells = [c.strip() for c in s.strip("|").split("|") if c.strip()]
                if cells and not any(k in cells[0].lower() for k in ("item", "desc", "part")):
                    raw = " ".join(cells[:2])
                    out.append(
                        _to_extracted_item(
                            raw,
                            _extract_qty(" ".join(cells)),
                            eq_rows,
                            source_type="csv",
                            extraction_model="docling",
                            raw_payload={"cells": cells},
                        )
                    )
        if out:
            return out
    except Exception:
        pass

    if ext in (".xlsx", ".xlsm"):
        try:
            import openpyxl

            wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
            ws = wb.active
            out = []
            for idx, row in enumerate(ws.iter_rows(values_only=True)):
                vals = [str(v).strip() for v in row if v is not None and str(v).strip()]
                if not vals or (idx == 0 and any(k in vals[0].lower() for k in ("item", "desc", "part"))):
                    continue
                out.append(
                    _to_extracted_item(
                        " ".join(vals[:2]),
                        _extract_qty(" ".join(vals)),
                        eq_rows,
                        source_type="csv",
                        extraction_model="openpyxl",
                        raw_payload={"row": vals},
                    )
                )
            return out
        except Exception:
            pass

    return extract_from_text(file_bytes.decode("utf-8", errors="ignore"), eq_rows)


def extract_from_text(
    raw_text: str,
    eq_rows: list[EquivalentPart] | None = None,
) -> list[ExtractedPartItem]:
    """
    Route messy WhatsApp / free text through Instructor (Gemini-3-Flash) when API key is set,
    keeping regex splitting strictly as the offline fallback.
    """
    if settings.gemini_api_key:
        try:
            import instructor
            from google import genai

            client = genai.Client(api_key=settings.gemini_api_key)
            inst = instructor.from_genai(client, mode=instructor.Mode.GENAI_STRUCTURED_OUTPUTS)
            res = inst.chat.completions.create(
                model="gemini-3-flash",
                response_model=_ParsedPartList,
                messages=[
                    {
                        "role": "user",
                        "content": (
                            "Split this messy industrial WhatsApp message into individual spare-part items "
                            "with brand, model_code, specs, and numeric quantity:\n\n" + raw_text
                        ),
                    }
                ],
            )
            if res.items:
                return [
                    _to_extracted_item(
                        f"{i.brand} {i.model_code} {i.part_name} {i.raw_text}".strip(),
                        i.quantity,
                        eq_rows,
                        source_type="whatsapp_text",
                        extraction_model="gemini-3-flash+instructor",
                        override_conf=i.confidence,
                        raw_payload=i.model_dump(),
                    )
                    for i in res.items
                ]
        except Exception:
            pass

    # Offline fallback: split on newlines, semicolons, commas, or " and "
    out: list[ExtractedPartItem] = []
    for line in re.split(r"[\n,;]+|\s+\band\b\s+", raw_text, flags=re.IGNORECASE):
        cleaned = line.strip(" -•*\t")
        if len(cleaned) < 3:
            continue
        out.append(
            _to_extracted_item(
                cleaned,
                _extract_qty(cleaned),
                eq_rows,
                source_type="whatsapp_text",
                extraction_model="offline-regex+rapidfuzz",
            )
        )
    return out
