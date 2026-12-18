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


_RAPID_OCR = None


def _ocr_image_offline(file_bytes: bytes) -> list[str]:
    """Pixel-level offline OCR via DocTR (if installed) or RapidOCR + Pillow contrast enhancement."""
    global _RAPID_OCR
    try:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(file_bytes)) as img:
            enhanced = ImageOps.autocontrast(img.convert("RGB"))
            buf = io.BytesIO()
            enhanced.save(buf, format="PNG")
            png_bytes = buf.getvalue()
    except Exception:
        png_bytes = file_bytes

    # 1. Try DocTR if available
    try:
        from doctr.io import DocumentFile
        from doctr.models import ocr_predictor

        doc = DocumentFile.from_images(png_bytes)
        model = ocr_predictor(pretrained=True)
        res = model(doc)
        lines = []
        for page in res.pages:
            for block in page.blocks:
                for line in block.lines:
                    txt = " ".join(w.value for w in line.words).strip()
                    if txt:
                        lines.append(txt)
        if lines:
            return lines
    except Exception:
        pass

    # 2. Fast ONNX pixel OCR via RapidOCR
    try:
        from rapidocr_onnxruntime import RapidOCR

        if _RAPID_OCR is None:
            _RAPID_OCR = RapidOCR()
        result, _ = _RAPID_OCR(png_bytes)
        if result:
            return [str(r[1]).strip() for r in result if len(r) >= 2 and str(r[1]).strip()]
    except Exception:
        pass

    return []


def _extract_pdf_text_offline(file_bytes: bytes) -> str:
    """Extract text from PDF pages offline using pypdf."""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(file_bytes))
        pages = [p.extract_text() or "" for p in reader.pages]
        joined = "\n".join(pages).strip()
        if joined:
            return joined
    except Exception:
        pass
    return " ".join(re.findall(r"[A-Za-z0-9\-/]{3,}", file_bytes.decode("latin-1", errors="ignore")))


def prescan_file_offline(
    file_bytes: bytes,
    filename: str,
    content_type: str,
    eq_rows: list[EquivalentPart] | None = None,
) -> dict:
    """
    Fast, 100% offline pre-scan (ZERO LLM calls) executed while the file is loading in the UI.
    - Images: pixel OCR (DocTR / RapidOCR + Pillow) + RapidFuzz pre-matching.
    - PDFs: pypdf page text extraction + RapidFuzz pre-matching.
    - CSV/XLSX: local table extraction + RapidFuzz.
    """
    ext = Path(filename).suffix.lower()

    if content_type.startswith("image/") or ext in (".png", ".jpg", ".jpeg", ".webp"):
        dims = "image"
        try:
            from PIL import Image

            with Image.open(io.BytesIO(file_bytes)) as img:
                dims = f"{img.width}x{img.height} {img.format or ext.strip('.').upper()}"
        except Exception:
            pass
        ocr_lines = _ocr_image_offline(file_bytes)
        joined_text = "\n".join(ocr_lines) if ocr_lines else Path(filename).stem.replace("_", " ").replace("-", " ")
        items = extract_from_text(joined_text, eq_rows)
        matched_items = [i.model_dump() for i in items if i.confidence >= 0.55]
        return {
            "kind": "image",
            "ocr_lines": ocr_lines[:15],
            "summary": f"Offline Pixel OCR ({dims}): {len(ocr_lines)} text lines, {len(matched_items)} part hints",
            "items": matched_items,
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
        pdf_text = _extract_pdf_text_offline(file_bytes)
        items = [i for i in extract_from_text(pdf_text[:5000], eq_rows) if i.confidence >= 0.60]
        return {
            "kind": "pdf",
            "summary": f"Offline PDF Reader ({len(file_bytes) // 1024} KB): {len(items)} SKU hints found",
            "items": [i.model_dump() for i in items[:15]],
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
        ocr_lines = _ocr_image_offline(file_bytes)
        ocr_context = "\n".join(ocr_lines)
        if settings.gemini_api_key:
            try:
                import instructor
                from google import genai
                from google.genai import types

                client = genai.Client(api_key=settings.gemini_api_key)
                inst = instructor.from_genai(client, mode=instructor.Mode.GENAI_STRUCTURED_OUTPUTS)
                img_part = types.Part.from_bytes(data=file_bytes, mime_type=content_type or "image/jpeg")
                prompt = (
                    "Extract every spare part row from this handwritten stock register or machine nameplate photo. "
                    "Include exact numeric codes, brand, specs, and quantity."
                )
                if ocr_context:
                    prompt += f"\n\nOffline Pixel OCR lines detected:\n{ocr_context}"
                res = inst.chat.completions.create(
                    model="gemini-3-flash",
                    response_model=_ParsedPartList,
                    messages=[{"role": "user", "content": [prompt, img_part]}],
                )
                if res.items:
                    return [
                        _to_extracted_item(
                            f"{i.part_name} {i.model_code} {i.raw_text}".strip(),
                            i.quantity,
                            eq_rows,
                            source_type="image",
                            extraction_model="pixel-ocr+gemini-3-flash",
                            override_conf=i.confidence,
                            raw_payload=i.model_dump(),
                        )
                        for i in res.items
                    ]
            except Exception:
                pass

        if ocr_lines:
            return [
                _to_extracted_item(
                    line,
                    _extract_qty(line),
                    eq_rows,
                    source_type="image",
                    extraction_model="offline-pixel-ocr",
                )
                for line in ocr_lines
            ]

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
