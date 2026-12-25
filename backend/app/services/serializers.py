from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    AuditLog,
    CargoLine,
    ContainerType,
    PackedItem,
    Plan,
    PlanContainer,
    Shipment,
    Supplier,
    Task,
    TemplateMapping,
    UnpackedItem,
    UploadFile,
)
from .line_logic import blocking_reasons
from .recommendation import strip_internal_plan_data


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    # SQLite returns naive datetimes; all timestamps are stored in UTC. Always emit an
    # explicit offset so browsers never interpret them as local time.
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def supplier_dict(s: Supplier) -> dict[str, Any]:
    return {
        "id": s.id, "name": s.name, "code": s.code, "contact": s.contact, "color": s.color,
        "notes": s.notes, "created_at": iso(s.created_at), "updated_at": iso(s.updated_at),
    }


def container_type_dict(ct: ContainerType) -> dict[str, Any]:
    return {
        "id": ct.id, "code": ct.code, "name": ct.name,
        "inner_length_cm": ct.inner_length_cm, "inner_width_cm": ct.inner_width_cm, "inner_height_cm": ct.inner_height_cm,
        "nominal_volume_cbm": ct.nominal_volume_cbm, "max_cargo_cbm": ct.max_cargo_cbm,
        "max_payload_kg": ct.max_payload_kg, "effective_load_factor": ct.effective_load_factor,
        "effective_volume_cbm": ct.effective_volume_cbm, "sort_order": ct.sort_order, "is_active": ct.is_active,
        "updated_at": iso(ct.updated_at),
        "formula_note": "有效容积 = min(公称容积, 最大配货方数) × 有效装载率",
    }


def template_mapping_dict(m: TemplateMapping, supplier_name: str | None = None) -> dict[str, Any]:
    return {
        "id": m.id, "supplier_id": m.supplier_id, "supplier_name": supplier_name,
        "name": m.name, "format_signature": m.format_signature, "aliases": m.aliases or {},
        "header_examples": m.header_examples or [], "source": m.source, "use_count": m.use_count,
        "last_used_at": iso(m.last_used_at), "created_at": iso(m.created_at), "updated_at": iso(m.updated_at),
    }


def task_dict(t: Task) -> dict[str, Any]:
    return {
        "id": t.id, "type": t.type, "status": t.status, "progress": t.progress, "stage": t.stage,
        "message": t.message, "shipment_id": t.shipment_id, "supplier_id": t.supplier_id,
        "upload_file_id": t.upload_file_id, "result": t.result, "error": t.error, "error_detail": t.error_detail,
        "attempts": t.attempts, "created_at": iso(t.created_at), "started_at": iso(t.started_at),
        "finished_at": iso(t.finished_at), "updated_at": iso(t.updated_at),
    }


def upload_file_dict(f: UploadFile, supplier_name: str | None = None) -> dict[str, Any]:
    meta = f.parse_meta or {}
    return {
        "id": f.id, "supplier_id": f.supplier_id, "supplier_name": supplier_name,
        "shipment_id": f.shipment_id, "original_filename": f.original_filename, "sha256": f.sha256,
        "file_type": f.file_type, "extension": f.extension, "content_type": f.content_type,
        "size_bytes": f.size_bytes, "parse_status": f.parse_status, "confidence": f.confidence,
        "task_id": f.task_id, "parse_meta": {
            k: v for k, v in meta.items() if k not in ("raw",)
        }, "error": f.error, "created_at": iso(f.created_at), "parsed_at": iso(f.parsed_at),
        "duplicate": bool(meta.get("duplicate")),
    }


def cargo_line_dict(line: CargoLine, supplier_name: str | None = None) -> dict[str, Any]:
    refs = line.source_refs or []
    files: list[str] = []
    for ref in refs:
        name = ref.get("file_name")
        if name and name not in files:
            files.append(name)
    primary_file = files[0] if files else None
    low = list(line.low_confidence_fields or [])
    warnings = line.warnings or []
    blocking = blocking_reasons(line)
    from .unified import FIELD_CN
    low_labels = [FIELD_CN.get(f, f) for f in low]
    return {
        "id": line.id, "shipment_id": line.shipment_id, "supplier_id": line.supplier_id,
        "supplier_name": supplier_name, "upload_file_id": line.upload_file_id,
        "source_file": primary_file, "source_files": files, "source_row_no": line.source_row_no,
        "source_refs": refs, "product_name": line.product_name, "item_no": line.item_no, "carton_no": line.carton_no,
        "pcs_per_carton": line.pcs_per_carton, "carton_count": line.carton_count,
        "carton_count_confirmed": bool(line.carton_count_confirmed), "carton_count_inferred": bool(line.carton_count_inferred),
        "length_cm": line.length_cm, "width_cm": line.width_cm, "height_cm": line.height_cm,
        "gross_weight_kg": line.gross_weight_kg,
        "declared_volume_cbm": line.declared_volume_cbm, "declared_weight_kg": line.declared_weight_kg,
        "derived_volume_cbm": line.derived_volume_cbm, "derived_weight_kg": line.derived_weight_kg,
        "line_volume_cbm": line.line_volume_cbm, "line_weight_kg": line.line_weight_kg,
        "volume_source": line.volume_source, "weight_source": line.weight_source,
        "volume_basis": line.volume_basis, "weight_basis": line.weight_basis,
        "volume_conflict": bool(line.volume_conflict), "weight_conflict": bool(line.weight_conflict),
        "confidence": line.confidence, "field_confidence": line.field_confidence or {},
        "low_confidence_fields": low, "low_confidence_labels": low_labels,
        "manual_corrected": bool(line.manual_corrected), "manual_fields": line.manual_fields or [],
        "needs_review": bool(line.needs_review), "warnings": warnings,
        "stackable": bool(line.stackable), "allow_rotate_90": bool(line.allow_rotate_90),
        "allow_invert": bool(line.allow_invert), "unload_port": line.unload_port,
        "merge_key": line.merge_key, "extra": line.extra or {},
        "blocking_reasons": blocking, "packable": len(blocking) == 0,
        "created_at": iso(line.created_at), "updated_at": iso(line.updated_at),
    }


def supplier_totals(db: Session, shipment_id: int) -> list[dict[str, Any]]:
    rows = db.execute(
        select(
            Supplier.id, Supplier.name, Supplier.color,
            func.count(CargoLine.id), func.coalesce(func.sum(CargoLine.carton_count), 0),
            func.coalesce(func.sum(CargoLine.line_volume_cbm), 0.0), func.coalesce(func.sum(CargoLine.line_weight_kg), 0.0),
        ).join(CargoLine, CargoLine.supplier_id == Supplier.id)
        .where(CargoLine.shipment_id == shipment_id)
        .group_by(Supplier.id, Supplier.name, Supplier.color).order_by(Supplier.id)
    ).all()
    out = []
    for sid, name, color, n, cartons, vol, wt in rows:
        out.append({"supplier_id": sid, "supplier_name": name, "color": color, "line_count": int(n),
                    "carton_count": int(cartons), "volume_cbm": round(float(vol or 0), 4), "weight_kg": round(float(wt or 0), 2)})
    return out


def shipment_summary(db: Session, s: Shipment) -> dict[str, Any]:
    lines = list(db.scalars(select(CargoLine).where(CargoLine.shipment_id == s.id)).all())
    files = list(db.scalars(select(UploadFile).where(UploadFile.shipment_id == s.id)).all())
    plans = list(db.scalars(select(Plan).where(Plan.shipment_id == s.id).order_by(Plan.id.desc())).all())
    suppliers = supplier_totals(db, s.id)
    return {
        "id": s.id, "name": s.name, "status": s.status, "notes": s.notes,
        "created_at": iso(s.created_at), "updated_at": iso(s.updated_at),
        "file_count": len(files), "line_count": len(lines), "supplier_count": len(suppliers),
        "total_cartons": sum(int(l.carton_count or 0) for l in lines),
        "total_volume_cbm": round(sum(float(l.line_volume_cbm or 0) for l in lines), 4),
        "total_weight_kg": round(sum(float(l.line_weight_kg or 0) for l in lines), 2),
        "issue_count": sum(1 for l in lines if l.needs_review),
        "blocked_count": sum(1 for l in lines if blocking_reasons(l)),
        "plan_count": len(plans),
        "latest_plan_id": plans[0].id if plans else None,
        "latest_plan_status": plans[0].status if plans else None,
        "suppliers": suppliers,
    }


def shipment_detail(db: Session, s: Shipment) -> dict[str, Any]:
    lines = list(db.scalars(select(CargoLine).where(CargoLine.shipment_id == s.id).order_by(CargoLine.supplier_id, CargoLine.id)).all())
    suppliers = {sup.id: sup for sup in db.scalars(select(Supplier)).all()}
    files = list(db.scalars(select(UploadFile).where(UploadFile.shipment_id == s.id).order_by(UploadFile.id)).all())
    plans = list(db.scalars(select(Plan).where(Plan.shipment_id == s.id).order_by(Plan.id.desc())).all())
    base = shipment_summary(db, s)
    base["files"] = [upload_file_dict(f, suppliers[f.supplier_id].name if f.supplier_id in suppliers else None) for f in files]
    base["lines"] = [cargo_line_dict(l, suppliers[l.supplier_id].name if l.supplier_id in suppliers else None) for l in lines]
    base["plans"] = [plan_summary(p) for p in plans]
    return base


def plan_summary(p: Plan) -> dict[str, Any]:
    return {
        "id": p.id, "shipment_id": p.shipment_id, "name": p.name, "status": p.status,
        "selected_strategy": p.selected_strategy, "lcl_threshold_cbm": p.lcl_threshold_cbm,
        "lcl_summary": p.lcl_summary, "created_at": iso(p.created_at), "packed_at": iso(p.packed_at),
    }


def _packed_item_dict(i: PackedItem) -> dict[str, Any]:
    return {
        "id": i.id, "step_no": i.step_no, "local_step_no": i.local_step_no, "container_no": i.container_no,
        "layer_no": i.layer_no, "cargo_line_id": i.cargo_line_id, "supplier_id": i.supplier_id,
        "supplier_name": i.supplier_name, "carton_uid": i.carton_uid, "carton_index": i.carton_index,
        "x_cm": i.x_cm, "y_cm": i.y_cm, "z_cm": i.z_cm,
        "length_cm": i.length_cm, "width_cm": i.width_cm, "height_cm": i.height_cm,
        "orig_length_cm": i.orig_length_cm, "orig_width_cm": i.orig_width_cm, "orig_height_cm": i.orig_height_cm,
        "rotation_code": i.rotation_code, "rotation_label": i.rotation_label, "weight_kg": i.weight_kg,
        "stackable": bool(i.stackable), "stack_confirm": bool(i.stack_confirm), "stack_note": i.stack_note,
        "support_ratio": round(float(i.support_ratio if i.support_ratio is not None else 1.0), 4),
        "support_centered": bool(i.support_centered if i.support_centered is not None else True),
        "boxes_above": int(i.boxes_above or 0),
        "stability_note": i.stability_note,
        "notes": i.notes, "product_name": i.product_name, "item_no": i.item_no, "carton_no": i.carton_no,
        "unload_port": i.unload_port, "zone": i.zone,
    }


def plan_container_dict(pc: PlanContainer) -> dict[str, Any]:
    return {
        "id": pc.id, "sequence": pc.sequence, "container_no": pc.container_no, "code": pc.container_code,
        "name": pc.container_name, "container_type_id": pc.container_type_id,
        "inner_length_cm": pc.inner_length_cm, "inner_width_cm": pc.inner_width_cm, "inner_height_cm": pc.inner_height_cm,
        "nominal_volume_cbm": pc.nominal_volume_cbm, "effective_volume_cbm": pc.effective_volume_cbm,
        "max_payload_kg": pc.max_payload_kg, "loaded_volume_cbm": pc.loaded_volume_cbm,
        "loaded_weight_kg": pc.loaded_weight_kg, "volume_utilization": pc.volume_utilization,
        "effective_utilization": pc.effective_utilization, "weight_utilization": pc.weight_utilization,
        "loaded_carton_count": pc.loaded_carton_count, "unpacked_count": pc.unpacked_count,
        "health": pc.health, "health_reasons": pc.health_reasons or [], "cg": pc.cg or {},
        "stability": pc.stability or {},
        "stack_confirm_count": pc.stack_confirm_count, "notes": pc.notes or [],
        "quantity": 1,
    }


def unpacked_item_dict(u: UnpackedItem) -> dict[str, Any]:
    return {
        "id": u.id, "cargo_line_id": u.cargo_line_id, "supplier_id": u.supplier_id, "supplier_name": u.supplier_name,
        "product_name": u.product_name, "item_no": u.item_no, "carton_no": u.carton_no,
        "category": u.category, "reason_code": u.reason_code, "quantity": u.quantity, "message": u.message,
        "dimensions_cm": u.dimensions_cm, "weight_kg": u.weight_kg, "volume_cbm": u.volume_cbm,
        "can_fit_any": bool(u.can_fit_any), "is_oversize": bool(u.is_oversize),
    }


def plan_detail(db: Session, plan: Plan, include_internal: bool = False) -> dict[str, Any]:
    shipment = db.get(Shipment, plan.shipment_id)
    containers = list(db.scalars(select(PlanContainer).where(PlanContainer.plan_id == plan.id).order_by(PlanContainer.sequence)).all())
    packed = list(db.scalars(select(PackedItem).where(PackedItem.plan_id == plan.id).order_by(PackedItem.step_no)).all())
    unpacked = list(db.scalars(select(UnpackedItem).where(UnpackedItem.plan_id == plan.id).order_by(UnpackedItem.category, UnpackedItem.id)).all())
    containers_data = []
    for pc in containers:
        d = plan_container_dict(pc)
        items = [p for p in packed if p.container_no == pc.container_no]
        d["packed_count"] = len(items)
        d["layer_count"] = max((p.layer_no for p in items), default=0)
        d["planned_sequence"] = pc.sequence
        containers_data.append(d)
    lcl = plan.lcl_summary or {}
    total_unpacked_cartons = sum(u.quantity for u in unpacked if u.category in ("lcl", "unpacked", "unpackable", "blocked"))
    d: dict[str, Any] = {
        "id": plan.id, "shipment_id": plan.shipment_id, "shipment_name": shipment.name if shipment else "",
        "name": plan.name, "status": plan.status, "selected_strategy": plan.selected_strategy,
        "lcl_threshold_cbm": plan.lcl_threshold_cbm, "options": plan.options or {},
        "recommendation": (plan.recommendation if include_internal else strip_internal_plan_data(plan.recommendation or {})),
        "selected": (plan.recommendation or {}).get("strategies", {}).get(plan.selected_strategy or "") if plan.recommendation else None,
        "containers": containers_data, "packed_items": [_packed_item_dict(p) for p in packed],
        "unpacked_items": [unpacked_item_dict(u) for u in unpacked],
        "lcl_summary": lcl, "pack_log": plan.pack_log or [], "warnings": plan.warnings or [],
        "cost_summary": plan.cost_summary, "pack_task_id": plan.pack_task_id,
        "created_at": iso(plan.created_at), "updated_at": iso(plan.updated_at),
        "packed_at": iso(plan.packed_at),
        "summary_stats": {
            "container_count": len(containers),
            "container_type_counts": _count_codes([c.container_code for c in containers]),
            "total_loaded_volume_cbm": round(sum(c.loaded_volume_cbm for c in containers), 4),
            "total_loaded_weight_kg": round(sum(c.loaded_weight_kg for c in containers), 2),
            "total_loaded_cartons": sum(c.loaded_carton_count for c in containers),
            "total_unpacked_cartons": total_unpacked_cartons,
            "lcl_volume_cbm": float(lcl.get("volume_cbm") or 0),
            "lcl_weight_kg": float(lcl.get("weight_kg") or 0),
            "overall_health": _overall_health(containers),
        },
        "excel_url": f"/api/plans/{plan.id}/excel",
        "packed_label": None,
    }
    d["packed_label"] = _container_label_from_codes([c.container_code for c in containers])
    if include_internal:
        d["_internal"] = True
    return d


def _count_codes(codes: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for c in codes:
        out[c] = out.get(c, 0) + 1
    return out


def _container_label_from_codes(codes: list[str]) -> str:
    if not codes:
        return ""
    counts = _count_codes(codes)
    return " + ".join(f"{counts[c]}×{c}" for c in ("20GP", "40GP", "40HQ") if counts.get(c))


def _overall_health(containers: list[PlanContainer]) -> str:
    if any(c.health == "red" for c in containers):
        return "red"
    if any(c.health == "yellow" for c in containers):
        return "yellow"
    return "green" if containers else "red"


def audit_dict(a: AuditLog) -> dict[str, Any]:
    return {
        "id": a.id, "action": a.action, "entity_type": a.entity_type, "entity_id": a.entity_id,
        "actor": a.actor, "detail": a.detail, "ip": a.ip, "user_agent": a.user_agent, "created_at": iso(a.created_at),
    }
