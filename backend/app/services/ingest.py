"""Upload ingestion pipeline: parse -> normalise -> merge -> traceable CargoLine rows."""
from __future__ import annotations

import json
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import SessionLocal
from ..models import AuditLog, CargoLine, Supplier, Task, TemplateMapping, UploadFile
from .line_logic import recompute_line
from .parsing import ParseError, parse_document


def _now() -> datetime:
    return datetime.now(timezone.utc)


def set_task(db: Session, task: Task, *, status: str | None = None, progress: int | None = None,
             stage: str | None = None, message: str | None = None, error: str | None = None,
             error_detail: str | None = None, result: dict[str, Any] | None = None,
             finished: bool = False) -> None:
    if status is not None:
        task.status = status
    if progress is not None:
        task.progress = max(0, min(100, int(progress)))
    if stage is not None:
        task.stage = stage
    if message is not None:
        task.message = message
    if error is not None:
        task.error = error
    if error_detail is not None:
        task.error_detail = error_detail[-20000:]
    if result is not None:
        task.result = result
    now = _now()
    if task.started_at is None and status in ("parsing", "packing", "normalizing"):
        task.started_at = now
    if finished:
        task.finished_at = now
    db.add(task)


def _mapping_dicts(db: Session, supplier_id: int) -> list[dict[str, Any]]:
    rows = list(db.scalars(
        select(TemplateMapping)
        .where(TemplateMapping.supplier_id == supplier_id)
        .order_by(TemplateMapping.source.desc(), TemplateMapping.use_count.desc(), TemplateMapping.updated_at.desc(), TemplateMapping.id.desc())
    ).all())
    return [{"id": r.id, "name": r.name, "source": r.source, "aliases": r.aliases or {}, "format_signature": r.format_signature} for r in rows]


def _upsert_template_mapping(db: Session, supplier_id: int, parsed: dict[str, Any]) -> dict[str, Any] | None:
    learned = parsed.get("learned_aliases") or {}
    if not learned:
        return None
    signatures = parsed.get("signatures") or []
    sig = signatures[0] if signatures else None
    used_ids = parsed.get("meta", {}).get("used_template_ids") or []
    now = _now()
    # A reused mapping's use_count is stamped by the caller (needs commit), do it here too.
    for mid in used_ids:
        m = db.get(TemplateMapping, mid)
        if m is not None:
            m.use_count = int(m.use_count or 0) + 1
            m.last_used_at = now
            db.add(m)
    existing = None
    if sig:
        existing = db.scalars(
            select(TemplateMapping).where(TemplateMapping.supplier_id == supplier_id, TemplateMapping.format_signature == sig)
        ).first()
    if existing is not None:
        if existing.source == "auto":
            merged = dict(existing.aliases or {})
            for canon, raws in learned.items():
                bucket = merged.setdefault(canon, [])
                for raw in raws:
                    if raw not in bucket:
                        bucket.append(raw)
            existing.aliases = merged
            existing.last_used_at = now
            if not existing.header_examples:
                existing.header_examples = [h for raws in learned.values() for h in raws][:30]
            db.add(existing)
        return {"id": existing.id, "name": existing.name, "reused": True, "signature": sig}
    # ensure mapping name unique-ish per supplier
    existing_count = len(db.scalars(select(TemplateMapping).where(TemplateMapping.supplier_id == supplier_id)).all())
    mapping = TemplateMapping(
        supplier_id=supplier_id,
        name=f"自动模板 {existing_count + 1}" + (f"（{sig[:6]}）" if sig else ""),
        format_signature=sig,
        aliases=learned,
        header_examples=[h for raws in learned.values() for h in raws][:30],
        source="auto",
        use_count=0,
        last_used_at=now,
    )
    db.add(mapping)
    db.flush()
    return {"id": mapping.id, "name": mapping.name, "reused": False, "signature": sig}


def _parse_merge_key(existing: CargoLine, parsed: dict[str, Any]) -> bool:
    """Only merge lines with matching carton specs and flags; otherwise keep them separate."""
    if existing.manual_corrected:
        return False
    if existing.merge_key != parsed.get("merge_key"):
        return False
    for attr, field in (("length_cm", "length_cm"), ("width_cm", "width_cm"), ("height_cm", "height_cm")):
        a, b = getattr(existing, attr), parsed.get(field)
        if a is None or b is None:
            return False
        if abs(float(a) - float(b)) > max(0.5, 0.02 * max(float(a), float(b))):
            return False
    a_w, b_w = existing.gross_weight_kg, parsed.get("gross_weight_kg")
    if a_w is not None and b_w is not None and abs(float(a_w) - float(b_w)) > max(0.05, 0.02 * max(float(a_w), float(b_w))):
        return False
    for flag in ("stackable", "allow_rotate_90", "allow_invert"):
        if bool(getattr(existing, flag)) != bool(parsed.get(flag)):
            return False
    return True


def _merge_line(existing: CargoLine, parsed: dict[str, Any]) -> None:
    refs = list(existing.source_refs or [])
    refs.extend(parsed.get("source_refs") or [])
    existing.source_refs = refs
    existing.carton_count = int(existing.carton_count or 0) + int(parsed.get("carton_count") or 0)
    existing.carton_count_confirmed = bool(existing.carton_count_confirmed and parsed.get("carton_count_confirmed"))
    existing.carton_count_inferred = bool(existing.carton_count_inferred or parsed.get("carton_count_inferred"))
    # Annotated totals are summed; derived totals are recomputed by recompute_line().
    for attr in ("declared_volume_cbm", "declared_weight_kg"):
        a = getattr(existing, attr)
        b = parsed.get(attr)
        if a is not None or b is not None:
            setattr(existing, attr, round(float(a or 0.0) + float(b or 0.0), 4))
    # unit values / confidence facts
    if existing.gross_weight_kg is None and parsed.get("gross_weight_kg") is not None:
        existing.gross_weight_kg = parsed.get("gross_weight_kg")
    if existing.pcs_per_carton is None and parsed.get("pcs_per_carton") is not None:
        existing.pcs_per_carton = parsed.get("pcs_per_carton")
    # merge confidence metadata (keep the lowest confidence; keep all low-confidence fields)
    fc = dict(existing.field_confidence or {})
    for k, v in (parsed.get("field_confidence") or {}).items():
        fc[k] = min(float(v), float(fc.get(k, 1.0)))
    existing.field_confidence = fc
    existing.low_confidence_fields = sorted(set(existing.low_confidence_fields or []) | set(parsed.get("low_confidence_fields") or []))
    warnings = list(existing.warnings or [])
    known = {w.get("code") for w in warnings}
    for w in parsed.get("warnings") or []:
        if w.get("code") not in known:
            warnings.append(w)
    if "merged_sources" not in known:
        warnings.append({
            "code": "merged_sources", "level": "info",
            "message": "已与同一供应商其他文件中同品名/货号/箱号且规格一致的货行叠加汇总（箱数、标注体积/重量相加，来源行号保留）。",
        })
    existing.warnings = warnings
    extra = dict(existing.extra or {})
    merged = list(extra.get("merged_from") or [])
    merged.append({"upload_file_id": parsed.get("_upload_file_id"), "file_name": parsed.get("_file_name"), "row_no": parsed.get("source_row_no")})
    extra["merged_from"] = merged
    existing.extra = extra
    recompute_line(existing, low_conf=settings.ocr_min_confidence)


def _create_line(supplier_id: int, shipment_id: int, upload: UploadFile, parsed: dict[str, Any], line: dict[str, Any]) -> CargoLine:
    row = CargoLine(
        shipment_id=shipment_id, supplier_id=supplier_id, upload_file_id=upload.id,
        source_row_no=parsed.get("source_row_no"), source_refs=parsed.get("source_refs"),
        product_name=parsed.get("product_name") or "",
        item_no=parsed.get("item_no"), carton_no=parsed.get("carton_no"),
        pcs_per_carton=parsed.get("pcs_per_carton"), carton_count=int(parsed.get("carton_count") or 0),
        carton_count_confirmed=bool(parsed.get("carton_count_confirmed")),
        carton_count_inferred=bool(parsed.get("carton_count_inferred")),
        length_cm=parsed.get("length_cm"), width_cm=parsed.get("width_cm"), height_cm=parsed.get("height_cm"),
        gross_weight_kg=parsed.get("gross_weight_kg"),
        declared_volume_cbm=parsed.get("declared_volume_cbm"), declared_weight_kg=parsed.get("declared_weight_kg"),
        derived_volume_cbm=parsed.get("derived_volume_cbm"), derived_weight_kg=parsed.get("derived_weight_kg"),
        volume_source=parsed.get("volume_source") or "none", weight_source=parsed.get("weight_source") or "none",
        volume_basis=parsed.get("volume_basis") or "auto", weight_basis=parsed.get("weight_basis") or "auto",
        volume_conflict=bool(parsed.get("volume_conflict")), weight_conflict=bool(parsed.get("weight_conflict")),
        line_volume_cbm=parsed.get("line_volume_cbm"), line_weight_kg=parsed.get("line_weight_kg"),
        confidence=parsed.get("confidence"), field_confidence=parsed.get("field_confidence"),
        low_confidence_fields=parsed.get("low_confidence_fields") or [],
        manual_corrected=False, manual_fields=[],
        needs_review=bool(parsed.get("needs_review")), warnings=parsed.get("warnings") or [],
        stackable=bool(parsed.get("stackable")), allow_rotate_90=bool(parsed.get("allow_rotate_90")),
        allow_invert=bool(parsed.get("allow_invert")), unload_port=parsed.get("unload_port"),
        merge_key=parsed.get("merge_key"), extra=parsed.get("extra") or {},
    )
    recompute_line(row, low_conf=settings.ocr_min_confidence)
    return row


def ingest_upload_file(db: Session, upload_file_id: int, task_id: str | None = None) -> dict[str, Any]:
    """Process one uploaded file. Raises on failure (caller handles retries / failed status)."""
    upload = db.get(UploadFile, upload_file_id)
    if upload is None:
        raise ParseError(f"上传文件记录 {upload_file_id} 不存在")
    supplier = db.get(Supplier, upload.supplier_id)
    if supplier is None:
        raise ParseError("上传文件关联的供应商不存在")
    task = db.get(Task, task_id) if task_id else None
    started = time.time()
    if upload.parse_status == "done" and task is None:
        return {"skipped": True, "lines_parsed": 0}

    upload.parse_status = "parsing"
    upload.error = None
    if task is not None:
        task.attempts = int(task.attempts or 0) + 1
        set_task(db, task, status="parsing", progress=18, stage="parsing", message=f"正在解析 {upload.original_filename}（{supplier.name}）…")
    db.commit()

    mappings = _mapping_dicts(db, upload.supplier_id)
    path = Path(upload.stored_path)
    if not path.exists():
        raise ParseError(f"文件已不存在（可能被临时清理）：{upload.original_filename}")
    parsed = parse_document(
        path=path, file_type=upload.file_type, ext=upload.extension,
        supplier_id=supplier.id, supplier_name=supplier.name, file_name=upload.original_filename,
        file_id=upload.id, mappings=mappings,
    )

    # normalising stage persisted before line writes
    upload.parse_status = "normalizing"
    if task is not None:
        set_task(db, task, status="normalizing", progress=68, stage="normalizing",
                 message=f"正在统一字段并合并 {len(parsed['lines'])} 行货行（供应商：{supplier.name}）…")
    db.commit()

    # existing lines for this supplier / shipment; supplier isolation enforced by query
    existing_lines = list(db.scalars(
        select(CargoLine).where(CargoLine.shipment_id == upload.shipment_id, CargoLine.supplier_id == upload.supplier_id)
        .order_by(CargoLine.id)
    ).all())
    merge_index = {(l.merge_key, l.upload_file_id): l for l in existing_lines if l.merge_key}
    # any existing line (from another upload) can be merged, as long as key matches and mergeable
    by_key: dict[str, list[CargoLine]] = {}
    for l in existing_lines:
        if l.merge_key:
            by_key.setdefault(l.merge_key, []).append(l)

    created = 0
    merged_count = 0
    warnings_count = 0
    seen_in_this_file: set[str] = set()
    for idx, parsed_line in enumerate(parsed["lines"]):
        parsed_line = dict(parsed_line)
        parsed_line["_upload_file_id"] = upload.id
        parsed_line["_file_name"] = upload.original_filename
        if parsed_line.get("source_refs"):
            for ref in parsed_line["source_refs"]:
                ref["file_id"] = upload.id
                ref["file_name"] = upload.original_filename
                ref["supplier_id"] = supplier.id
                ref["supplier_name"] = supplier.name
        if parsed_line.get("needs_review"):
            pass
        key = parsed_line.get("merge_key") or ""
        target = None
        if key:
            for cand in by_key.get(key, []):
                if cand.upload_file_id == upload.id:
                    continue
                if _parse_merge_key(cand, parsed_line):
                    target = cand
                    break
        if target is not None:
            _merge_line(target, parsed_line)
            merged_count += 1
            db.add(target)
        else:
            new_line = _create_line(supplier.id, upload.shipment_id, upload, parsed_line, parsed_line)
            db.add(new_line)
            db.flush()
            if key:
                by_key.setdefault(key, []).append(new_line)
            created += 1

    template_info = _upsert_template_mapping(db, supplier.id, parsed)
    meta = dict(parsed.get("meta") or {})
    meta.update({
        "supplier_id": supplier.id,
        "supplier_name": supplier.name,
        "file_type": upload.file_type,
        "lines_parsed": len(parsed["lines"]),
        "lines_created": created,
        "lines_merged": merged_count,
        "warnings": parsed.get("warnings") or [],
        "template": template_info,
        "template_reused": bool(meta.get("template_reused")),
        "duration_ms": int((time.time() - started) * 1000),
        "parsed_at": _now().isoformat(),
    })
    upload.parse_meta = meta
    upload.confidence = parsed.get("confidence")
    upload.parse_status = "done"
    upload.parsed_at = _now()
    upload.error = None
    if task is not None:
        result = {
            "upload_file_id": upload.id, "filename": upload.original_filename,
            "supplier_id": supplier.id, "supplier_name": supplier.name,
            "lines_parsed": len(parsed["lines"]), "lines_created": created, "lines_merged": merged_count,
            "confidence": upload.confidence, "ocr_used": bool(meta.get("ocr_used")),
            "template_reused": bool(meta.get("template_reused")),
            "template": template_info,
            "duration_ms": meta["duration_ms"], "warnings": parsed.get("warnings") or [],
        }
        set_task(db, task, status="done", progress=100, stage="done",
                 message=f"解析完成：{upload.original_filename} → {len(parsed['lines'])} 行，新建 {created} 行，合并 {merged_count} 行。",
                 result=result, finished=True)
    shipment = upload.shipment
    if shipment is not None:
        shipment.status = "ready"
    db.add(AuditLog(action="file.parsed", entity_type="upload_file", entity_id=str(upload.id), actor="worker",
                    detail={"supplier_id": supplier.id, "filename": upload.original_filename, "lines": len(parsed["lines"]),
                            "created": created, "merged": merged_count, "template_reused": bool(meta.get("template_reused")),
                            "duration_ms": meta["duration_ms"]}))
    db.commit()
    return {"lines_parsed": len(parsed["lines"]), "created": created, "merged": merged_count, "meta": meta}


def mark_task_failed(db: Session, task_id: str | None, upload_file_id: int | None, exc: Exception) -> None:
    tb = traceback.format_exc()
    msg = str(exc) or exc.__class__.__name__
    if task_id:
        task = db.get(Task, task_id)
        if task is not None:
            set_task(db, task, status="failed", stage="failed", message=f"解析失败：{msg}", error=msg, error_detail=tb, finished=True)
    if upload_file_id:
        upload = db.get(UploadFile, upload_file_id)
        if upload is not None:
            upload.parse_status = "failed"
            upload.error = msg[:4000]
            upload.parse_meta = {**(upload.parse_meta or {}), "error": msg, "error_at": _now().isoformat()}
            db.add(AuditLog(action="file.parse_failed", entity_type="upload_file", entity_id=str(upload.id), actor="worker",
                            detail={"error": msg[:1000]}))
    db.commit()


def run_upload_job(task_id: str, upload_file_id: int) -> dict[str, Any]:
    """Single attempt used by the Celery task (eager or worker)."""
    db = SessionLocal()
    try:
        out = ingest_upload_file(db, upload_file_id, task_id)
        return out
    finally:
        db.close()
