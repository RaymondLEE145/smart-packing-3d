"""Business-data removal with consistent cleanup of stale plans and uploaded files.

These helpers are intentionally explicit about delete order so they work on both SQLite
(foreign keys often off) and PostgreSQL (strict foreign keys).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from ..models import (
    CargoLine,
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


def _unlink(path: str | None) -> None:
    if not path:
        return
    try:
        Path(path).unlink(missing_ok=True)
    except Exception:
        pass


def _delete_plans(db: Session, plan_ids: list[int]) -> dict[str, int]:
    if not plan_ids:
        return {"plans": 0, "plan_containers": 0, "packed_items": 0, "unpacked_items": 0}
    packed = db.execute(delete(PackedItem).where(PackedItem.plan_id.in_(plan_ids))).rowcount or 0
    unpacked = db.execute(delete(UnpackedItem).where(UnpackedItem.plan_id.in_(plan_ids))).rowcount or 0
    containers = db.execute(delete(PlanContainer).where(PlanContainer.plan_id.in_(plan_ids))).rowcount or 0
    plans = db.execute(delete(Plan).where(Plan.id.in_(plan_ids))).rowcount or 0
    return {"plans": plans, "plan_containers": containers, "packed_items": packed, "unpacked_items": unpacked}


def _plan_ids_for_shipment(db: Session, shipment_id: int) -> list[int]:
    return [int(x) for x in db.scalars(select(Plan.id).where(Plan.shipment_id == shipment_id)).all()]


def _delete_plans_for_shipments(db: Session, shipment_ids: list[int]) -> dict[str, int]:
    if not shipment_ids:
        return {"plans": 0, "plan_containers": 0, "packed_items": 0, "unpacked_items": 0}
    plan_ids = [int(x) for x in db.scalars(select(Plan.id).where(Plan.shipment_id.in_(shipment_ids))).all()]
    return _delete_plans(db, plan_ids)


def _delete_plans_for_shipment(db: Session, shipment_id: int) -> dict[str, int]:
    return _delete_plans(db, _plan_ids_for_shipment(db, shipment_id))


def delete_plan(db: Session, plan: Plan) -> dict[str, Any]:
    counts = _delete_plans(db, [int(plan.id)])
    return {"plan_id": plan.id, **counts}


def delete_line(db: Session, line: CargoLine) -> dict[str, Any]:
    """Delete one cargo line. Plans of its shipment are stale and removed so no wrong 3D data remains."""
    plan_counts = _delete_plans_for_shipment(db, line.shipment_id)
    shipment_id = line.shipment_id
    db.execute(delete(CargoLine).where(CargoLine.id == line.id))
    # keep shipment status consistent
    remaining = db.scalar(select(CargoLine.id).where(CargoLine.shipment_id == shipment_id).limit(1))
    shipment = db.get(Shipment, shipment_id)
    if shipment is not None and remaining is None and shipment.status in ("planned", "packed", "ready"):
        shipment.status = "open"
    return {"line_id": line.id, "shipment_id": shipment_id, **plan_counts}


def delete_upload_file(db: Session, upload: UploadFile) -> dict[str, Any]:
    """Delete an uploaded source file plus every line that references it and all plans of the shipment."""
    shipment_id = upload.shipment_id
    file_id = upload.id
    plan_counts = _delete_plans_for_shipment(db, shipment_id)
    lines = list(db.scalars(select(CargoLine).where(CargoLine.shipment_id == shipment_id)).all())
    affected = []
    for line in lines:
        refs = line.source_refs or []
        if line.upload_file_id == file_id or any(int(r.get("file_id") or 0) == int(file_id) for r in refs):
            affected.append(int(line.id))
    deleted_lines = 0
    if affected:
        deleted_lines = db.execute(delete(CargoLine).where(CargoLine.id.in_(affected))).rowcount or 0
    db.execute(delete(Task).where(Task.upload_file_id == file_id))
    db.execute(delete(UploadFile).where(UploadFile.id == file_id))
    _unlink(upload.stored_path)
    remaining_files = db.scalar(select(UploadFile.id).where(UploadFile.shipment_id == shipment_id).limit(1))
    remaining_lines = db.scalar(select(CargoLine.id).where(CargoLine.shipment_id == shipment_id).limit(1))
    deleted_shipment = False
    if remaining_files is None and remaining_lines is None:
        # nothing left in this batch -> remove the empty shell too
        db.execute(delete(Task).where(Task.shipment_id == shipment_id))
        db.execute(delete(Shipment).where(Shipment.id == shipment_id))
        deleted_shipment = True
    else:
        shipment = db.get(Shipment, shipment_id)
        if shipment is not None:
            shipment.status = "ready" if remaining_lines is not None else "open"
    return {
        "file_id": file_id, "shipment_id": shipment_id, "filename": upload.original_filename,
        "lines_deleted": deleted_lines, "shipment_deleted": deleted_shipment, **plan_counts,
    }


def delete_shipment(db: Session, shipment: Shipment) -> dict[str, Any]:
    shipment_id = int(shipment.id)
    files = list(db.scalars(select(UploadFile).where(UploadFile.shipment_id == shipment_id)).all())
    plan_counts = _delete_plans_for_shipment(db, shipment_id)
    db.execute(delete(Task).where(Task.shipment_id == shipment_id))
    deleted_lines = db.execute(delete(CargoLine).where(CargoLine.shipment_id == shipment_id)).rowcount or 0
    deleted_files = db.execute(delete(UploadFile).where(UploadFile.shipment_id == shipment_id)).rowcount or 0
    for f in files:
        _unlink(f.stored_path)
    db.execute(delete(Shipment).where(Shipment.id == shipment_id))
    return {"shipment_id": shipment_id, "name": shipment.name, "lines_deleted": deleted_lines, "files_deleted": deleted_files, **plan_counts}


def delete_supplier(db: Session, supplier: Supplier) -> dict[str, Any]:
    """Delete a supplier, its templates, files, cargo lines and the plans made stale by that removal.

    A batch shared with other suppliers is kept for those other suppliers, but its plans are
    removed because they referenced the deleted supplier's cargo. Empty batches are removed.
    """
    supplier_id = int(supplier.id)
    files = list(db.scalars(select(UploadFile).where(UploadFile.supplier_id == supplier_id)).all())
    file_ids = [int(f.id) for f in files]
    line_shipment_ids = [int(x) for x in db.scalars(select(CargoLine.shipment_id).where(CargoLine.supplier_id == supplier_id).distinct()).all()]
    file_shipment_ids = [int(f.shipment_id) for f in files]
    affected_shipments = sorted(set(line_shipment_ids + file_shipment_ids))
    plan_counts = _delete_plans_for_shipments(db, affected_shipments)
    templates = db.execute(delete(TemplateMapping).where(TemplateMapping.supplier_id == supplier_id)).rowcount or 0
    deleted_lines = db.execute(delete(CargoLine).where(CargoLine.supplier_id == supplier_id)).rowcount or 0
    deleted_files = db.execute(delete(UploadFile).where(UploadFile.supplier_id == supplier_id)).rowcount or 0
    # tasks of deleted files, tasks owned by this supplier, and stale plans tasks of affected batches
    if file_ids:
        db.execute(delete(Task).where(or_(Task.supplier_id == supplier_id, Task.upload_file_id.in_(file_ids))))
    else:
        db.execute(delete(Task).where(Task.supplier_id == supplier_id))
    for f in files:
        _unlink(f.stored_path)
    removed_shipments = 0
    for sid in affected_shipments:
        rem_file = db.scalar(select(UploadFile.id).where(UploadFile.shipment_id == sid).limit(1))
        rem_line = db.scalar(select(CargoLine.id).where(CargoLine.shipment_id == sid).limit(1))
        if rem_file is None and rem_line is None:
            db.execute(delete(Task).where(Task.shipment_id == sid))
            db.execute(delete(Shipment).where(Shipment.id == sid))
            removed_shipments += 1
        else:
            ship = db.get(Shipment, sid)
            if ship is not None:
                ship.status = "ready" if rem_line is not None else "open"
    db.execute(delete(Supplier).where(Supplier.id == supplier_id))
    return {
        "supplier_id": supplier_id, "name": supplier.name, "templates_deleted": templates,
        "files_deleted": deleted_files, "lines_deleted": deleted_lines,
        "empty_shipments_deleted": removed_shipments, **plan_counts,
    }
