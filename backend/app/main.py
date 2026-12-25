from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import shutil
import time
import uuid
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile as FastUploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware

from .bootstrap import init_db, next_supplier_color, seed_defaults
from .config import PROJECT_DIR, settings
from .database import SessionLocal, get_db
from .models import (
    AppSetting,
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
from .schemas import (
    ContainerTypeUpdate,
    LinePatch,
    PackRequest,
    PlanSelectRequest,
    RecommendRequest,
    SettingsPatch,
    ShipmentCreate,
    ShipmentUpdate,
    SupplierCreate,
    SupplierUpdate,
    TemplateMappingCreate,
    TemplateMappingUpdate,
)
from .services.excel_common import safe_sheet_title
from .services.export_excel import build_plan_workbook
from .services.ingest import _now
from .services.line_logic import recompute_line
from .services.parsing import DEFAULT_ALIASES, ParseError, allowed_extensions, classify_extension, parse_dimensions
from .services.plan_service import (
    DEFAULT_SETTING_VALUES,
    PlanServiceError,
    active_container_types,
    add_audit,
    all_settings,
    pack_plan,
    recommend_plan,
    set_selected_strategy,
    set_setting,
)
from .services.recommendation import RecommendationError
from .services.removal import (
    delete_line as remove_line,
    delete_plan as remove_plan,
    delete_shipment as remove_shipment,
    delete_supplier as remove_supplier,
    delete_upload_file as remove_upload_file,
)
from .services.serializers import (
    audit_dict,
    cargo_line_dict,
    container_type_dict,
    iso,
    plan_detail,
    plan_summary,
    shipment_detail,
    shipment_summary,
    supplier_dict,
    task_dict,
    template_mapping_dict,
    upload_file_dict,
)
from .services.unified import (
    build_blank_supplier_template,
    build_sample_supplier_template,
    build_unified_template,
    build_unified_workbook,
)

logger = logging.getLogger("app.request")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")

APP_DESCRIPTION = """
多供应商箱单智能识别与3D装柜规划系统后端。

**核心链路**：选择供应商 → `POST /api/files/upload` 上传 Excel/PDF/图片（返回 `task_id`，多个文件各有一个任务，`task_ids` 全部返回）→ `GET /api/tasks/{id}/events` SSE 查看解析进度 → 在“统一货行”中人工修正（`PATCH /api/lines/{id}`，解决体积/重量冲突、确认箱数、补录低置信度字段）→ `POST /api/plans/recommend` 获取方案A/方案B → `POST /api/plans/{id}/pack` 执行3D装柜 → `GET /api/plans/{id}/excel` 下载多Sheet Excel。

**统一箱单下载**：`GET /api/shipments/{id}/unified-excel` 把同一批次所有供应商的数据转录成“我的箱单格式”并叠加汇总；`GET /api/templates/unified` 下载空白统一模板；`GET /api/templates/sample` 下载供应商示例箱单。

**关键规则**：未确认箱数、未解决体积/重量冲突或尺寸不完整的货行不会进入3D装柜；单箱尺寸超过所有箱型内宽/内高时不会被静默丢弃，而是进入“未装入清单”并提示侧装/拆装/特殊柜；3D求解按柜尾→柜门、自下而上、重货/大箱优先，支持旋转90°/倒置/堆码/卸货港/供应商分区约束。

**数据存储**：所有上传、解析结果、模板映射、统一货行、推荐、装柜结果、任务状态、审计日志均由后端处理并写入数据库。
"""


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    logger.info("应用启动完成：%s v%s", settings.app_name, settings.app_version)
    yield


app = FastAPI(
    title=settings.app_name,
    description=APP_DESCRIPTION,
    version=settings.app_version,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan,
    contact={"name": "GlobalVertical"},
    openapi_tags=[
        {"name": "系统", "description": "健康检查、运行设置、审计日志"},
        {"name": "供应商", "description": "供应商与字段别名映射（不同供应商严格隔离）"},
        {"name": "箱型基础数据", "description": "20GP/40GP/40HQ 内尺寸、容积、载重、有效装载率"},
        {"name": "批次与统一箱单", "description": "同一批次跨供应商叠加汇总、统一箱单导出"},
        {"name": "文件上传与任务", "description": "多文件混合上传、内容哈希去重、异步任务与SSE进度"},
        {"name": "统一货行", "description": "人工修正、确认箱数、选择标注值/推算值"},
        {"name": "推荐与3D装柜", "description": "循环滚动推荐、方案A/B、what-if、3D装柜与Excel导出"},
        {"name": "模板下载", "description": "供应商示例箱单、我的统一箱单模板"},
    ],
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_list,
    allow_credentials=settings.cors_list != ["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "X-Request-ID", "X-Process-Time"],
)


class RequestLogMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16]
        request.state.request_id = rid
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            duration = (time.perf_counter() - start) * 1000
            logger.exception("REQ %s %s failed rid=%s %.1fms", request.method, request.url.path, rid, duration)
            raise
        duration = (time.perf_counter() - start) * 1000
        if settings.request_log:
            logger.info("REQ %s %s -> %s %.1fms rid=%s ip=%s", request.method, request.url.path, response.status_code, duration, rid, _client_ip(request))
        response.headers["X-Request-ID"] = rid
        response.headers["X-Process-Time"] = f"{duration:.1f}ms"
        return response


app.add_middleware(RequestLogMiddleware)


@app.exception_handler(PlanServiceError)
async def _plan_service_error(request: Request, exc: PlanServiceError):
    return JSONResponse(status_code=422, content={"detail": str(exc), "error_type": "plan_service_error"})


@app.exception_handler(RecommendationError)
async def _recommendation_error(request: Request, exc: RecommendationError):
    return JSONResponse(status_code=422, content={"detail": str(exc), "error_type": "recommendation_error"})


def _client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "")[:64]


def _actor(request: Request) -> str:
    return "web"


def _audit(db: Session, request: Request, action: str, entity_type: str, entity_id: Any = None, detail: dict[str, Any] | None = None) -> None:
    add_audit(db, action, entity_type, entity_id, detail, actor=_actor(request), ip=_client_ip(request), user_agent=request.headers.get("user-agent"))


def _download_headers(filename: str) -> dict[str, str]:
    ascii_fallback = re.sub(r"[^A-Za-z0-9._-]+", "_", filename.encode("ascii", "ignore").decode("ascii")) or "download.xlsx"
    return {"Content-Disposition": f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quote(filename)}"}


def _xlsx_response(data: bytes, filename: str) -> Response:
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers=_download_headers(filename))


def _get_or_404(db: Session, model: Any, ident: int, label: str) -> Any:
    obj = db.get(model, ident)
    if obj is None:
        raise HTTPException(status_code=404, detail=f"{label} {ident} 不存在")
    return obj


# ---------------------------------------------------------------------------
# system
# ---------------------------------------------------------------------------
@app.get("/api/health", tags=["系统"], summary="健康检查")
def health(db: Session = Depends(get_db)):
    db_ok = True
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    redis_ok = False
    try:
        import redis

        client = redis.from_url(settings.redis_url, socket_connect_timeout=0.6, socket_timeout=0.6)
        redis_ok = bool(client.ping())
        client.close()
    except Exception:
        redis_ok = False
    status = "ok" if db_ok else "degraded"
    return {
        "status": status, "app": settings.app_name, "version": settings.app_version,
        "database": "ok" if db_ok else "error", "redis": "ok" if redis_ok else "unavailable",
        "celery_eager": bool(settings.celery_always_eager),
        "time": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/settings", tags=["系统"], summary="读取运行参数（LCL阈值、堆码层数上限等）")
def get_settings_api(db: Session = Depends(get_db)):
    s = all_settings(db)
    s["effective_default_range_note"] = "箱型有效装载率业务默认范围为 0.78–0.85，可在 /api/container-types/{id} 修改"
    return s


@app.patch("/api/settings", tags=["系统"], summary="修改运行参数")
def patch_settings(payload: SettingsPatch, request: Request, db: Session = Depends(get_db)):
    data = payload.model_dump(exclude_unset=True)
    changed: dict[str, Any] = {}
    for key, value in data.items():
        if value is None:
            continue
        set_setting(db, key, value)
        changed[key] = value
    _audit(db, request, "settings.update", "settings", "global", changed)
    db.commit()
    return all_settings(db)


@app.get("/api/audit-logs", tags=["系统"], summary="查询审计日志")
def audit_logs(limit: int = Query(default=100, ge=1, le=500), action: str | None = None, db: Session = Depends(get_db)):
    stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if action:
        stmt = select(AuditLog).where(AuditLog.action == action).order_by(AuditLog.id.desc()).limit(limit)
    return [audit_dict(a) for a in db.scalars(stmt).all()]


# ---------------------------------------------------------------------------
# suppliers / template mappings
# ---------------------------------------------------------------------------
@app.get("/api/suppliers", tags=["供应商"], summary="供应商列表")
def list_suppliers(db: Session = Depends(get_db)):
    rows = list(db.scalars(select(Supplier).order_by(Supplier.id)).all())
    counts = dict(db.execute(select(CargoLine.supplier_id, func.count(CargoLine.id)).group_by(CargoLine.supplier_id)).all())
    file_counts = dict(db.execute(select(UploadFile.supplier_id, func.count(UploadFile.id)).group_by(UploadFile.supplier_id)).all())
    out = []
    for s in rows:
        d = supplier_dict(s)
        d["line_count"] = int(counts.get(s.id, 0))
        d["file_count"] = int(file_counts.get(s.id, 0))
        out.append(d)
    return out


@app.post("/api/suppliers", tags=["供应商"], summary="新建供应商", status_code=201)
def create_supplier(payload: SupplierCreate, request: Request, db: Session = Depends(get_db)):
    name = payload.name.strip()
    existing = db.scalars(select(Supplier).where(func.lower(Supplier.name) == name.lower())).first()
    if existing is not None:
        raise HTTPException(status_code=409, detail=f"供应商“{existing.name}”已存在，请直接选择")
    data = payload.model_dump()
    data["name"] = name
    data["color"] = payload.color or next_supplier_color(db)
    s = Supplier(**data)
    db.add(s)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="供应商名称已存在")
    _audit(db, request, "supplier.create", "supplier", s.id, {"name": s.name})
    db.commit()
    db.refresh(s)
    return supplier_dict(s)


@app.patch("/api/suppliers/{supplier_id}", tags=["供应商"], summary="修改供应商")
def update_supplier(supplier_id: int, payload: SupplierUpdate, request: Request, db: Session = Depends(get_db)):
    s = _get_or_404(db, Supplier, supplier_id, "供应商")
    data = payload.model_dump(exclude_unset=True)
    if "name" in data and data["name"] is not None:
        new_name = data["name"].strip()
        other = db.scalars(select(Supplier).where(func.lower(Supplier.name) == new_name.lower(), Supplier.id != s.id)).first()
        if other is not None:
            raise HTTPException(status_code=409, detail="供应商名称已存在")
        if s.name != new_name:
            # Keep denormalised display snapshots in sync. (CargoLine joins Supplier live, so it
            # has no supplier_name column; packed/unpacked plan snapshots do store one.)
            db.execute(update(PackedItem).where(PackedItem.supplier_id == s.id).values(supplier_name=new_name))
            db.execute(update(UnpackedItem).where(UnpackedItem.supplier_id == s.id).values(supplier_name=new_name))
        s.name = new_name
    for k in ("code", "contact", "color", "notes"):
        if k in data:
            setattr(s, k, data[k])
    _audit(db, request, "supplier.update", "supplier", s.id, data)
    db.commit()
    db.refresh(s)
    return supplier_dict(s)


@app.delete("/api/suppliers/{supplier_id}", tags=["供应商"], summary="删除供应商及其名下文件/货行/模板/关联方案（批次中其他供应商数据保留）")
def delete_supplier_api(supplier_id: int, request: Request, db: Session = Depends(get_db)):
    s = _get_or_404(db, Supplier, supplier_id, "供应商")
    result = remove_supplier(db, s)
    _audit(db, request, "supplier.delete", "supplier", supplier_id, result)
    db.commit()
    return {"ok": True, "deleted": result, "message": "供应商及其名下数据已删除；其他供应商的数据不受影响。"}


@app.get("/api/template-mappings", tags=["供应商"], summary="供应商字段别名映射列表")
def list_template_mappings(supplier_id: int | None = None, db: Session = Depends(get_db)):
    stmt = select(TemplateMapping).order_by(TemplateMapping.supplier_id, TemplateMapping.source.desc(), TemplateMapping.use_count.desc(), TemplateMapping.id.desc())
    if supplier_id is not None:
        stmt = stmt.where(TemplateMapping.supplier_id == supplier_id)
    suppliers = {s.id: s.name for s in db.scalars(select(Supplier)).all()}
    return [template_mapping_dict(m, suppliers.get(m.supplier_id)) for m in db.scalars(stmt).all()]


def _validate_aliases(aliases: dict[str, list[str]]) -> dict[str, list[str]]:
    if not isinstance(aliases, dict):
        raise HTTPException(status_code=422, detail="aliases 必须是 标准字段 → 别名列表 的字典")
    clean: dict[str, list[str]] = {}
    for canon, raws in aliases.items():
        if canon not in DEFAULT_ALIASES:
            raise HTTPException(status_code=422, detail=f"未知标准字段：{canon}。可用字段：{', '.join(DEFAULT_ALIASES.keys())}")
        if isinstance(raws, str):
            raws = [raws]
        if not isinstance(raws, list):
            raise HTTPException(status_code=422, detail=f"字段 {canon} 的别名必须是列表")
        bucket: list[str] = []
        for raw in raws:
            if raw is None:
                continue
            text = str(raw).strip()
            if text and text not in bucket and len(text) <= 120:
                bucket.append(text)
        if bucket:
            clean[canon] = bucket
    if not clean:
        raise HTTPException(status_code=422, detail="至少提供一个字段别名")
    return clean


@app.post("/api/template-mappings", tags=["供应商"], summary="保存/手工补充供应商模板别名映射", status_code=201)
def create_template_mapping(payload: TemplateMappingCreate, request: Request, db: Session = Depends(get_db)):
    s = _get_or_404(db, Supplier, payload.supplier_id, "供应商")
    aliases = _validate_aliases(payload.aliases)
    m = TemplateMapping(supplier_id=s.id, name=payload.name.strip(), format_signature=payload.format_signature, aliases=aliases,
                        source="manual", use_count=0)
    db.add(m)
    db.flush()
    _audit(db, request, "template_mapping.create", "template_mapping", m.id, {"supplier_id": s.id, "fields": list(aliases.keys())})
    db.commit()
    db.refresh(m)
    return template_mapping_dict(m, s.name)


@app.patch("/api/template-mappings/{mapping_id}", tags=["供应商"], summary="修改供应商模板映射（转为手工映射）")
def update_template_mapping(mapping_id: int, payload: TemplateMappingUpdate, request: Request, db: Session = Depends(get_db)):
    m = _get_or_404(db, TemplateMapping, mapping_id, "模板映射")
    data = payload.model_dump(exclude_unset=True)
    if "name" in data and data["name"]:
        m.name = data["name"].strip()
    if "format_signature" in data:
        m.format_signature = data["format_signature"]
    if "aliases" in data and data["aliases"] is not None:
        m.aliases = _validate_aliases(data["aliases"])
    m.source = "manual"
    _audit(db, request, "template_mapping.update", "template_mapping", m.id, {"fields": list((m.aliases or {}).keys())})
    db.commit()
    db.refresh(m)
    s = db.get(Supplier, m.supplier_id)
    return template_mapping_dict(m, s.name if s else None)


@app.delete("/api/template-mappings/{mapping_id}", tags=["供应商"], summary="删除供应商模板映射")
def delete_template_mapping(mapping_id: int, request: Request, db: Session = Depends(get_db)):
    m = _get_or_404(db, TemplateMapping, mapping_id, "模板映射")
    _audit(db, request, "template_mapping.delete", "template_mapping", m.id, {"supplier_id": m.supplier_id, "name": m.name})
    db.delete(m)
    db.commit()
    return {"ok": True, "deleted_id": mapping_id}


# ---------------------------------------------------------------------------
# container types
# ---------------------------------------------------------------------------
@app.get("/api/container-types", tags=["箱型基础数据"], summary="箱型基础数据列表")
def list_container_types(db: Session = Depends(get_db)):
    rows = list(db.scalars(select(ContainerType).order_by(ContainerType.sort_order, ContainerType.id)).all())
    return [container_type_dict(c) for c in rows]


@app.patch("/api/container-types/{container_id}", tags=["箱型基础数据"], summary="修改箱型内尺寸/容积/载重/最大配货方数/有效装载率")
def update_container_type(container_id: int, payload: ContainerTypeUpdate, request: Request, db: Session = Depends(get_db)):
    ct = _get_or_404(db, ContainerType, container_id, "箱型")
    old_factor = ct.effective_load_factor
    data = payload.model_dump(exclude_unset=True)
    for k, v in data.items():
        if v is None and k != "is_active":
            continue
        if k == "effective_load_factor" and abs(float(v) - round(float(v), 2)) > 1e-9:
            raise HTTPException(status_code=422, detail="有效装载率建议保留两位小数（如 0.80）")
        if k == "is_active":
            if v is False:
                # built-in 20GP/40GP/40HQ are required by the recommendation logic
                if ct.code in ("20GP", "40GP", "40HQ"):
                    raise HTTPException(status_code=422, detail=f"{ct.code} 是推荐循环的内置箱型，不能停用")
            ct.is_active = bool(v)
            continue
        if k == "max_cargo_cbm" and v is not None and v <= 0:
            raise HTTPException(status_code=422, detail="最大配货方数必须大于0")
        if k == "nominal_volume_cbm" and v is not None and v <= 0:
            raise HTTPException(status_code=422, detail="公称容积必须大于0")
        setattr(ct, k, float(v) if k not in ("name",) else str(v))
    # keep old single-input convenience API consistent if someone edits nominal volume without max cargo_cbm
    if "nominal_volume_cbm" in data and data.get("nominal_volume_cbm") is not None and "max_cargo_cbm" not in data:
        if abs(ct.max_cargo_cbm - ct.nominal_volume_cbm) < 0.01:
            ct.max_cargo_cbm = ct.nominal_volume_cbm
    _audit(db, request, "container_type.update", "container_type", ct.id, {"code": ct.code, **data, "old_effective_load_factor": old_factor})
    db.commit()
    db.refresh(ct)
    return container_type_dict(ct)


# ---------------------------------------------------------------------------
# tasks
# ---------------------------------------------------------------------------
def _task_or_404(db: Session, task_id: str) -> Task:
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"任务 {task_id} 不存在")
    return task


@app.get("/api/tasks/{task_id}", tags=["文件上传与任务"], summary="查询任务状态/结果/错误详情")
def get_task(task_id: str, db: Session = Depends(get_db)):
    return task_dict(_task_or_404(db, task_id))


@app.get("/api/tasks", tags=["文件上传与任务"], summary="任务列表（可按批次筛选）")
def list_tasks(shipment_id: int | None = None, limit: int = Query(default=30, ge=1, le=200), db: Session = Depends(get_db)):
    stmt = select(Task).order_by(Task.created_at.desc()).limit(limit)
    if shipment_id is not None:
        stmt = select(Task).where(Task.shipment_id == shipment_id).order_by(Task.created_at.desc()).limit(limit)
    return [task_dict(t) for t in db.scalars(stmt).all()]


@app.get("/api/tasks/{task_id}/events", tags=["文件上传与任务"], summary="SSE实时推送任务进度（pending/parsing/normalizing/done/failed）")
async def task_events(task_id: str, request: Request):
    async def gen():
        last_sig: str | None = None
        last_emit = time.monotonic()
        yield "retry: 1500\n\n"
        while True:
            if await request.is_disconnected():
                break
            with SessionLocal() as db:
                task = db.get(Task, task_id)
                if task is None:
                    yield "event: error\ndata: " + json.dumps({"detail": "任务不存在"}, ensure_ascii=False) + "\n\n"
                    break
                payload = task_dict(task)
                status = task.status
            sig = json.dumps({k: payload.get(k) for k in ("status", "progress", "stage", "message", "updated_at", "error")}, ensure_ascii=False, sort_keys=True)
            if sig != last_sig:
                last_sig = sig
                yield "event: progress\ndata: " + json.dumps(payload, ensure_ascii=False) + "\n\n"
                last_emit = time.monotonic()
            if status in ("done", "failed"):
                break
            if time.monotonic() - last_emit > 12:
                yield ": keep-alive\n\n"
                last_emit = time.monotonic()
            await asyncio.sleep(0.35)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache, no-transform", "Connection": "keep-alive", "X-Accel-Buffering": "no",
    })


# ---------------------------------------------------------------------------
# shipments
# ---------------------------------------------------------------------------
@app.get("/api/shipments", tags=["批次与统一箱单"], summary="箱单批次列表")
def list_shipments(limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)):
    rows = list(db.scalars(select(Shipment).order_by(Shipment.updated_at.desc(), Shipment.id.desc()).limit(limit)).all())
    return [shipment_summary(db, s) for s in rows]


@app.post("/api/shipments", tags=["批次与统一箱单"], summary="新建箱单批次", status_code=201)
def create_shipment(payload: ShipmentCreate, request: Request, db: Session = Depends(get_db)):
    s = Shipment(name=(payload.name or f"箱单批次 {datetime.now().strftime('%Y-%m-%d %H:%M')}").strip(), notes=payload.notes)
    db.add(s)
    db.flush()
    _audit(db, request, "shipment.create", "shipment", s.id, {"name": s.name})
    db.commit()
    db.refresh(s)
    return shipment_summary(db, s)


@app.get("/api/shipments/{shipment_id}", tags=["批次与统一箱单"], summary="批次详情（文件、统一货行、供应商汇总、方案列表）")
def get_shipment(shipment_id: int, db: Session = Depends(get_db)):
    s = _get_or_404(db, Shipment, shipment_id, "批次")
    return shipment_detail(db, s)


@app.patch("/api/shipments/{shipment_id}", tags=["批次与统一箱单"], summary="修改批次名称/备注")
def update_shipment(shipment_id: int, payload: ShipmentUpdate, request: Request, db: Session = Depends(get_db)):
    s = _get_or_404(db, Shipment, shipment_id, "批次")
    data = payload.model_dump(exclude_unset=True)
    if "name" in data and data["name"]:
        s.name = data["name"].strip()
    if "notes" in data:
        s.notes = data["notes"]
    _audit(db, request, "shipment.update", "shipment", s.id, data)
    db.commit()
    db.refresh(s)
    return shipment_summary(db, s)


@app.delete("/api/shipments/{shipment_id}", tags=["批次与统一箱单"], summary="删除整个批次（上传文件、货行、方案、任务与磁盘原文件）")
def delete_shipment_api(shipment_id: int, request: Request, db: Session = Depends(get_db)):
    s = _get_or_404(db, Shipment, shipment_id, "批次")
    name = s.name
    result = remove_shipment(db, s)
    _audit(db, request, "shipment.delete", "shipment", shipment_id, result)
    db.commit()
    return {"ok": True, "deleted": result, "message": f"批次“{name}”及其全部文件、货行、方案已删除。"}


@app.get("/api/shipments/{shipment_id}/unified-excel", tags=["批次与统一箱单"], summary="下载“我的统一箱单格式”Excel（按供应商叠加汇总）")
def shipment_unified_excel(shipment_id: int, request: Request, db: Session = Depends(get_db)):
    s = _get_or_404(db, Shipment, shipment_id, "批次")
    lines = list(db.scalars(select(CargoLine).where(CargoLine.shipment_id == shipment_id).order_by(CargoLine.supplier_id, CargoLine.id)).all())
    if not lines:
        raise HTTPException(status_code=422, detail="该批次还没有货行，无法生成统一箱单")
    data = build_unified_workbook(lines, s.name)
    _audit(db, request, "shipment.unified_excel", "shipment", s.id, {"line_count": len(lines)})
    db.commit()
    safe = "".join(ch for ch in s.name if ch not in '\\/:*?"<>|\r\n')[:40] or "箱单批次"
    return _xlsx_response(data, f"统一箱单_{safe}.xlsx")


# ---------------------------------------------------------------------------
# upload
# ---------------------------------------------------------------------------
def _validate_uploaded_file(path: Path, file_type: str, ext: str) -> str | None:
    """Validate actual content (not only extension). Returns an error message or None."""
    try:
        if file_type == "excel" and ext in (".xlsx", ".xlsm"):
            if not zipfile.is_zipfile(path):
                return "文件内容不是有效的 .xlsx 工作簿（ZIP 结构校验失败）"
            from openpyxl import load_workbook

            wb = load_workbook(filename=str(path), read_only=True, data_only=True)
            try:
                if len(wb.sheetnames) == 0:
                    return "Excel 工作簿中没有工作表"
            finally:
                wb.close()
        elif file_type == "excel" and ext == ".xls":
            with open(path, "rb") as fh:
                if fh.read(8) != bytes.fromhex("D0CF11E0A1B11AE1"):
                    return "文件内容不是有效的旧版 .xls 工作簿"
            import xlrd

            book = xlrd.open_workbook(str(path), on_demand=True)
            if book.nsheets == 0:
                return "Excel 工作簿中没有工作表"
        elif file_type == "pdf":
            with open(path, "rb") as fh:
                head = fh.read(1024)
            if b"%PDF-" not in head:
                return "文件内容不是有效的 PDF（缺少 %PDF 文件头）"
            try:
                import fitz

                doc = fitz.open(str(path))
                if doc.page_count <= 0:
                    return "PDF 没有页面"
                doc.close()
            except Exception:
                return "PDF 文件已损坏或无法打开"
        elif file_type == "image":
            from PIL import Image

            with Image.open(path) as im:
                im.verify()
            with Image.open(path) as im:
                if im.width <= 0 or im.height <= 0:
                    return "图片尺寸无效"
    except Exception as exc:  # noqa: BLE001
        return f"文件内容校验失败：{exc}"
    return None


async def _stage_upload(upload: FastUploadFile, ext: str) -> tuple[Path, str, int]:
    limit = int(settings.max_upload_mb) * 1024 * 1024
    temp_path = settings.upload_dir / f".part_{uuid.uuid4().hex}{ext}"
    hasher = hashlib.sha256()
    size = 0
    try:
        with open(temp_path, "wb") as out:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise HTTPException(status_code=413, detail=f"文件“{Path(upload.filename or '').name}”超过单文件上限 {settings.max_upload_mb}MB")
                hasher.update(chunk)
                out.write(chunk)
        if size == 0:
            raise HTTPException(status_code=415, detail=f"文件“{Path(upload.filename or '').name}”为空文件")
        return temp_path, hasher.hexdigest(), size
    except Exception:
        try:
            temp_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise


@app.post("/api/files/upload", tags=["文件上传与任务"], summary="多文件混合上传（Excel/PDF/图片）→ 后端异步解析", status_code=202)
async def upload_files(
    request: Request,
    files: list[FastUploadFile] = File(..., description="可同时上传多个 .xlsx/.xls/.pdf/.png/.jpg 等文件（同一供应商）"),
    supplier_id: int | None = Form(default=None, description="已有供应商ID（与 supplier_name 二选一）"),
    supplier_name: str | None = Form(default=None, description="供应商名称；不存在则自动创建"),
    supplier_color: str | None = Form(default=None),
    shipment_id: int | None = Form(default=None, description="加入已有批次；为空则新建批次"),
    shipment_name: str | None = Form(default=None, description="新批次名称"),
    save_mapping: bool = Form(default=True, description="识别成功后自动保存/复用该供应商字段别名映射"),
    db: Session = Depends(get_db),
):
    if not files:
        raise HTTPException(status_code=400, detail="请至少选择一个文件")
    if len(files) > settings.max_files_per_upload:
        raise HTTPException(status_code=400, detail=f"单次最多上传 {settings.max_files_per_upload} 个文件")
    # resolve supplier / shipment existence first (new entities are created after file validation)
    supplier = None
    if supplier_id is not None:
        supplier = _get_or_404(db, Supplier, supplier_id, "供应商")
    elif supplier_name and supplier_name.strip():
        supplier = db.scalars(select(Supplier).where(func.lower(Supplier.name) == supplier_name.strip().lower())).first()
    else:
        raise HTTPException(status_code=400, detail="请选择已有供应商，或填写供应商名称")
    shipment = None
    if shipment_id is not None:
        shipment = _get_or_404(db, Shipment, shipment_id, "批次")

    allowed = allowed_extensions()
    staged: list[dict[str, Any]] = []
    try:
        for up in files:
            original = Path((up.filename or "").replace("\\", "/")).name.strip()
            if not original:
                raise HTTPException(status_code=400, detail="存在没有文件名的上传项")
            file_type, ext = classify_extension(original)
            if file_type is None or ext not in allowed:
                raise HTTPException(status_code=415, detail=f"不支持的文件类型：{original}。仅支持 Excel(.xlsx/.xls/.xlsm)、PDF、图片(.png/.jpg/.jpeg/.bmp/.tif/.tiff/.webp)")
            temp_path, sha, size = await _stage_upload(up, ext)
            staged.append({"original": original, "file_type": file_type, "ext": ext, "temp": temp_path, "sha": sha, "size": size,
                           "content_type": up.content_type})
        # validate contents; any failure aborts the whole upload cleanly
        for item in staged:
            err = _validate_uploaded_file(item["temp"], item["file_type"], item["ext"])
            if err:
                raise HTTPException(status_code=415, detail=f"{item['original']}：{err}")
        # now create supplier / shipment if needed
        if supplier is None:
            name = (supplier_name or "").strip()
            color = supplier_color if supplier_color and re.fullmatch(r"#[0-9a-fA-F]{6}", supplier_color) else next_supplier_color(db)
            supplier = Supplier(name=name, color=color)
            db.add(supplier)
            db.flush()
        if shipment is None:
            default_name = f"{supplier.name} · {Path(staged[0]['original']).stem} 批次"
            shipment = Shipment(name=(shipment_name or default_name).strip()[:200], status="open")
            db.add(shipment)
            db.flush()

        duplicates: list[dict[str, Any]] = []
        new_items: list[dict[str, Any]] = []
        for item in staged:
            existing = db.scalars(select(UploadFile).where(
                UploadFile.supplier_id == supplier.id, UploadFile.shipment_id == shipment.id, UploadFile.sha256 == item["sha"]
            )).first()
            if existing is not None and existing.parse_status == "failed":
                # a previously failed file may be retried with the same content
                try:
                    Path(existing.stored_path).unlink(missing_ok=True)
                except Exception:
                    pass
                db.delete(existing)
                db.flush()
                existing = None
            if existing is not None:
                duplicates.append({
                    "filename": item["original"], "sha256": item["sha"], "duplicate": True,
                    "upload_file_id": existing.id, "existing_filename": existing.original_filename,
                    "parse_status": existing.parse_status, "task_id": existing.task_id,
                    "message": "同一供应商+批次内已存在相同内容哈希的文件，已跳过重复解析（内容哈希去重）。",
                })
            else:
                new_items.append(item)
        created_files: list[UploadFile] = []
        new_tasks: list[Task] = []
        for item in new_items:
            final_path = settings.upload_dir / f"{uuid.uuid4().hex}{item['ext']}"
            item["temp"].replace(final_path)
            uf = UploadFile(
                supplier_id=supplier.id, shipment_id=shipment.id, original_filename=item["original"],
                stored_path=str(final_path), sha256=item["sha"], file_type=item["file_type"], extension=item["ext"],
                content_type=item["content_type"], size_bytes=item["size"], parse_status="pending",
            )
            db.add(uf)
            db.flush()
            task = Task(id=uuid.uuid4().hex, type="upload", status="pending", progress=0, stage="pending",
                        message=f"已接收 {item['original']}，等待解析…", shipment_id=shipment.id, supplier_id=supplier.id,
                        upload_file_id=uf.id, payload={"filename": item["original"], "sha256": item["sha"]},
                        created_at=_now(), updated_at=_now())
            db.add(task)
            db.flush()
            uf.task_id = task.id
            created_files.append(uf)
            new_tasks.append(task)
        duplicate_task = None
        if not new_tasks:
            duplicate_task = Task(
                id=uuid.uuid4().hex, type="upload", status="done", progress=100, stage="done",
                message="重复文件：内容哈希与已上传文件一致，已按哈希去重跳过解析。",
                shipment_id=shipment.id, supplier_id=supplier.id, payload={"duplicates": duplicates},
                result={"duplicate": True, "duplicates": duplicates, "lines_parsed": 0},
                created_at=_now(), updated_at=_now(), finished_at=_now(),
            )
            db.add(duplicate_task)
            db.flush()
        _audit(db, request, "files.upload", "shipment", shipment.id, {
            "supplier_id": supplier.id, "supplier_name": supplier.name,
            "new_files": [{"filename": uf.original_filename, "sha256": uf.sha256, "size": uf.size_bytes, "upload_file_id": uf.id} for uf in created_files],
            "duplicates": [{"filename": d["filename"], "existing_file_id": d["upload_file_id"]} for d in duplicates],
            "save_mapping": bool(save_mapping),
        })
        db.commit()
        # publish tasks after the transaction is committed so workers can see the records
        task_failures: list[dict[str, Any]] = []
        for uf, task in zip(created_files, new_tasks):
            try:
                from .tasks import process_upload

                process_upload.delay(task.id, uf.id)
            except Exception as exc:  # broker unavailable / serialisation issue
                logger.exception("task dispatch failed: %s", exc)
                t = db.get(Task, task.id)
                f = db.get(UploadFile, uf.id)
                if t is not None:
                    t.status = "failed"; t.stage = "failed"; t.error = f"异步队列派发失败：{exc}"[:2000]
                    t.message = "异步队列派发失败，请确认 Redis 与 worker 已启动"
                    t.finished_at = _now(); t.error_detail = str(exc)[:4000]
                if f is not None:
                    f.parse_status = "failed"; f.error = f"异步队列派发失败：{exc}"[:2000]
                db.commit()
                task_failures.append({"task_id": task.id, "error": str(exc)[:300]})

        result_files: list[dict[str, Any]] = []
        for uf, task in zip(created_files, new_tasks):
            result_files.append({"filename": uf.original_filename, "upload_file_id": uf.id, "task_id": task.id,
                                 "duplicate": False, "sha256": uf.sha256, "size_bytes": uf.size_bytes})
        result_files.extend(duplicates)
        if duplicate_task is not None:
            task_ids = [duplicate_task.id]
            primary_task_id = duplicate_task.id
        else:
            task_ids = [t.id for t in new_tasks]
            primary_task_id = task_ids[0]
        message = "文件已提交后端异步解析，请通过 task_id 查询进度/SSE推送。" if new_tasks else "文件内容哈希重复，已跳过解析。"
        return {
            "task_id": primary_task_id, "task_ids": task_ids, "shipment_id": shipment.id,
            "supplier_id": supplier.id, "supplier_name": supplier.name, "shipment_name": shipment.name,
            "files": result_files, "duplicates": duplicates, "message": message, "task_failures": task_failures,
        }
    except Exception:
        # remove staged temp files not yet moved
        for item in staged:
            try:
                p = item.get("temp")
                if p is not None and Path(p).exists():
                    Path(p).unlink(missing_ok=True)
            except Exception:
                pass
        db.rollback()
        raise


@app.delete("/api/files/{file_id}", tags=["文件上传与任务"], summary="删除上传文件及其识别/合并货行与该批次方案（磁盘文件同步删除）")
def delete_upload_file_api(file_id: int, request: Request, db: Session = Depends(get_db)):
    f = _get_or_404(db, UploadFile, file_id, "上传文件")
    result = remove_upload_file(db, f)
    _audit(db, request, "file.delete", "upload_file", file_id, result)
    db.commit()
    return {"ok": True, "deleted": result, "message": "文件已删除，由它识别/合并的货行及该批次旧方案一并移除；请重新推荐。"}


@app.get("/api/files/{file_id}/download", tags=["文件上传与任务"], summary="下载该上传项的原始文件（追溯用）")
def download_uploaded_file(file_id: int, request: Request, db: Session = Depends(get_db)):
    f = _get_or_404(db, UploadFile, file_id, "上传文件")
    path = Path(f.stored_path)
    if not path.exists() or not path.is_file():
        raise HTTPException(status_code=404, detail="原始文件已不存在（可能已被临时清理）")
    _audit(db, request, "file.download", "upload_file", f.id, {"filename": f.original_filename})
    db.commit()
    headers = _download_headers(f.original_filename)
    return FileResponse(str(path), media_type=f.content_type or "application/octet-stream", headers=headers)


# ---------------------------------------------------------------------------
# cargo lines
# ---------------------------------------------------------------------------
@app.get("/api/lines/{line_id}", tags=["统一货行"], summary="单条货行详情")
def get_line(line_id: int, db: Session = Depends(get_db)):
    line = _get_or_404(db, CargoLine, line_id, "货行")
    sup = db.get(Supplier, line.supplier_id)
    return cargo_line_dict(line, sup.name if sup else None)


@app.delete("/api/lines/{line_id}", tags=["统一货行"], summary="删除单条货行（该批次旧方案同步移除，避免3D/Excel引用已删货物）")
def delete_line_api(line_id: int, request: Request, db: Session = Depends(get_db)):
    line = _get_or_404(db, CargoLine, line_id, "货行")
    result = remove_line(db, line)
    _audit(db, request, "line.delete", "cargo_line", line_id, result)
    db.commit()
    return {"ok": True, "deleted": result, "message": "货行已删除，该批次旧方案同步移除；请重新推荐。"}


@app.patch("/api/lines/{line_id}", tags=["统一货行"], summary="人工修正货行/确认箱数/选择采用标注值或推算值")
def patch_line(line_id: int, payload: LinePatch, request: Request, db: Session = Depends(get_db)):
    line = _get_or_404(db, CargoLine, line_id, "货行")
    data = payload.model_dump(exclude_unset=True)
    if not data:
        raise HTTPException(status_code=400, detail="没有提供需要修改的字段")
    manual_fields: set[str] = set(line.manual_fields or [])
    changed: list[str] = []
    explicit_confirm = "carton_count_confirmed" in data
    for field, value in data.items():
        if field in ("volume_basis", "weight_basis"):
            if value == "declared":
                declared = line.declared_volume_cbm if field == "volume_basis" else line.declared_weight_kg
                if declared is None or declared <= 0:
                    raise HTTPException(status_code=422, detail=f"该货行没有{'行总体积' if field == 'volume_basis' else '行总重量'}的标注值，无法选择采用标注值")
            if value == "derived":
                derived = line.derived_volume_cbm if field == "volume_basis" else line.derived_weight_kg
                if derived is None or derived <= 0:
                    raise HTTPException(status_code=422, detail="按当前箱数/尺寸/毛重无法推算该值，无法选择采用推算值")
            setattr(line, field, value)
            manual_fields.add(field)
            changed.append(field)
        elif field == "carton_count_confirmed":
            if value and int(data.get("carton_count", line.carton_count) or 0) <= 0:
                raise HTTPException(status_code=422, detail="箱数必须大于 0 才能确认")
            line.carton_count_confirmed = bool(value)
            manual_fields.add("carton_count_confirmed")
            changed.append(field)
        elif field == "carton_count":
            if value is None:
                raise HTTPException(status_code=422, detail="箱数不能为空")
            line.carton_count = int(value)
            if not explicit_confirm:
                line.carton_count_confirmed = int(value) > 0
            manual_fields.add("carton_count")
            changed.append(field)
        elif field in ("length_cm", "width_cm", "height_cm", "gross_weight_kg"):
            if value is not None and value < 0:
                raise HTTPException(status_code=422, detail=f"{field} 不能为负数")
            if field in ("length_cm", "width_cm", "height_cm") and value is not None and value <= 0:
                raise HTTPException(status_code=422, detail="单箱长宽高必须大于 0")
            setattr(line, field, float(value) if value is not None else None)
            manual_fields.add(field)
            changed.append(field)
        elif field in ("declared_volume_cbm", "declared_weight_kg"):
            setattr(line, field, float(value) if value is not None else None)
            manual_fields.add(field)
            changed.append(field)
        elif field == "pcs_per_carton":
            setattr(line, field, float(value) if value is not None else None)
            manual_fields.add(field)
            changed.append(field)
        elif field in ("product_name",):
            text = (value or "").strip()
            if not text:
                raise HTTPException(status_code=422, detail="产品名称不能为空")
            line.product_name = text[:400]
            manual_fields.add(field)
            changed.append(field)
        elif field in ("item_no", "carton_no", "unload_port"):
            text = (value or "").strip()
            setattr(line, field, text or None)
            manual_fields.add(field)
            changed.append(field)
        elif field in ("stackable", "allow_rotate_90", "allow_invert"):
            if value is None:
                raise HTTPException(status_code=422, detail=f"{field} 不能为空")
            setattr(line, field, bool(value))
            manual_fields.add(field)
            changed.append(field)
    line.manual_corrected = bool(manual_fields)
    line.manual_fields = sorted(manual_fields)
    recompute_line(line, low_conf=settings.ocr_min_confidence)
    # store a compact note for conflict decisions so the provenance sheet can show it
    extra = dict(line.extra or {})
    resolutions = dict(extra.get("resolutions") or {})
    if "volume_basis" in data:
        resolutions["volume"] = {"basis": data["volume_basis"], "at": _now().isoformat()}
    if "weight_basis" in data:
        resolutions["weight"] = {"basis": data["weight_basis"], "at": _now().isoformat()}
    if resolutions:
        extra["resolutions"] = resolutions
        line.extra = extra
    _audit(db, request, "line.update", "cargo_line", line.id, {
        "changed": changed, "volume_basis": line.volume_basis, "weight_basis": line.weight_basis,
        "carton_count": line.carton_count, "carton_count_confirmed": line.carton_count_confirmed,
        "line_volume_cbm": line.line_volume_cbm, "line_weight_kg": line.line_weight_kg,
    })
    db.commit()
    db.refresh(line)
    sup = db.get(Supplier, line.supplier_id)
    return cargo_line_dict(line, sup.name if sup else None)


# ---------------------------------------------------------------------------
# plans / recommendation / packing / excel
# ---------------------------------------------------------------------------
@app.post("/api/plans/recommend", tags=["推荐与3D装柜"], summary="箱型推荐：循环滚动逻辑 + 方案A/方案B + what-if", status_code=201)
def recommend(payload: RecommendRequest, request: Request, db: Session = Depends(get_db)):
    raw_options = payload.options.model_dump(exclude_none=True)
    # drop None/empty optional price keys but keep booleans
    what_if = payload.what_if.model_dump()
    plan = recommend_plan(db, payload.shipment_id, raw_options, what_if, name=payload.name,
                          selected_strategy=payload.selected_strategy, actor=_actor(request), ip=_client_ip(request),
                          user_agent=request.headers.get("user-agent"))
    return plan_detail(db, plan)


@app.get("/api/plans", tags=["推荐与3D装柜"], summary="方案列表")
def list_plans(shipment_id: int | None = None, db: Session = Depends(get_db)):
    stmt = select(Plan).order_by(Plan.id.desc())
    if shipment_id is not None:
        stmt = select(Plan).where(Plan.shipment_id == shipment_id).order_by(Plan.id.desc())
    return [plan_summary(p) for p in db.scalars(stmt).all()]


@app.get("/api/plans/{plan_id}", tags=["推荐与3D装柜"], summary="方案详情（A/B推荐、实际装柜、3D坐标、未装入清单）")
def get_plan(plan_id: int, db: Session = Depends(get_db)):
    plan = _get_or_404(db, Plan, plan_id, "方案")
    return plan_detail(db, plan)


@app.patch("/api/plans/{plan_id}", tags=["推荐与3D装柜"], summary="选择方案A或方案B")
def select_plan_strategy(plan_id: int, payload: PlanSelectRequest, request: Request, db: Session = Depends(get_db)):
    plan = _get_or_404(db, Plan, plan_id, "方案")
    plan = set_selected_strategy(db, plan, payload.selected_strategy)
    _audit(db, request, "plan.select", "plan", plan.id, {"strategy": plan.selected_strategy})
    db.commit()
    return plan_detail(db, plan)


@app.post("/api/plans/{plan_id}/pack", tags=["推荐与3D装柜"], summary="执行3D装柜（重心/堆码校验、异常自动追加最多5次；同步返回，任务状态存库并可SSE查询）")
def pack(plan_id: int, request: Request, payload: PackRequest | None = None, db: Session = Depends(get_db)):
    import traceback as _traceback

    from .services.ingest import set_task

    plan = _get_or_404(db, Plan, plan_id, "方案")
    strategy = (payload.strategy if payload else None) or plan.selected_strategy or "A"
    if strategy not in ("A", "B"):
        raise HTTPException(status_code=422, detail="strategy 只能是 A 或 B")
    # Persist a Task record for the 3D solve so packing progress/state is queryable and SSE-capable.
    solve_task = Task(
        id=uuid.uuid4().hex, type="pack", status="packing", progress=20, stage="packing",
        message=f"正在执行方案{strategy}的3D装柜求解（极值点多策略、重心/堆码校验、必要时自动追加箱型）…",
        shipment_id=plan.shipment_id, payload={"plan_id": plan.id, "strategy": strategy},
        started_at=_now(), created_at=_now(), updated_at=_now(),
    )
    db.add(solve_task)
    db.commit()
    task_id = solve_task.id
    try:
        plan = pack_plan(db, plan, strategy=strategy, actor=_actor(request), ip=_client_ip(request),
                         user_agent=request.headers.get("user-agent"))
        task = db.get(Task, task_id)
        if task is not None:
            summary = plan_detail(db, plan)["summary_stats"]
            set_task(db, task, status="done", progress=100, stage="done",
                     message=f"3D装柜完成：{summary.get('container_count', 0)} 个柜，装入 {summary.get('total_loaded_cartons', 0)} 箱，未装入 {summary.get('total_unpacked_cartons', 0)} 箱。",
                     result=summary, finished=True)
        plan.pack_task_id = task_id
        db.add(plan)
        db.commit()
        db.refresh(plan)
        return plan_detail(db, plan)
    except PlanServiceError as exc:
        db.rollback()
        task = db.get(Task, task_id)
        if task is not None:
            set_task(db, task, status="failed", stage="failed", message=f"3D装柜失败：{exc}", error=str(exc),
                     error_detail=_traceback.format_exc(), finished=True)
            db.commit()
        raise HTTPException(status_code=422, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        task = db.get(Task, task_id)
        if task is not None:
            set_task(db, task, status="failed", stage="failed", message=f"3D装柜失败：{exc}", error=str(exc),
                     error_detail=_traceback.format_exc(), finished=True)
            db.commit()
        raise HTTPException(status_code=500, detail=f"3D装柜失败：{exc}")


@app.delete("/api/plans/{plan_id}", tags=["推荐与3D装柜"], summary="删除一个方案（推荐/装柜结果、柜型与逐箱数据）")
def delete_plan_api(plan_id: int, request: Request, db: Session = Depends(get_db)):
    plan = _get_or_404(db, Plan, plan_id, "方案")
    shipment_id = plan.shipment_id
    result = remove_plan(db, plan)
    _audit(db, request, "plan.delete", "plan", plan_id, {**result, "shipment_id": shipment_id})
    db.commit()
    return {"ok": True, "deleted": result, "message": "方案已删除。"}


@app.get("/api/plans/{plan_id}/excel", tags=["推荐与3D装柜"], summary="下载装柜方案多Sheet Excel（总方案/顺序指令/分层俯视图/明细/未装入/追溯/统一箱单）")
def plan_excel(plan_id: int, request: Request, db: Session = Depends(get_db)):
    plan = _get_or_404(db, Plan, plan_id, "方案")
    data, filename = build_plan_workbook(db, plan)
    _audit(db, request, "plan.excel", "plan", plan.id, {"filename": filename})
    db.commit()
    return _xlsx_response(data, filename)


# ---------------------------------------------------------------------------
# templates
# ---------------------------------------------------------------------------
@app.get("/api/templates/blank", tags=["模板下载"], summary="下载空白供应商箱单模板（.xlsx，无参考数据）")
def download_blank_supplier_template():
    data = build_blank_supplier_template()
    return _xlsx_response(data, "空白供应商箱单模板.xlsx")


@app.get("/api/templates/sample", tags=["模板下载"], summary="下载示例供应商箱单模板（.xlsx；开发自测用）")
def template_sample():
    data = build_sample_supplier_template()
    return _xlsx_response(data, "示例供应商箱单模板.xlsx")


@app.get("/api/templates/unified", tags=["模板下载"], summary="下载“我的统一箱单格式”空白模板（.xlsx）")
def template_unified():
    data = build_unified_template()
    return _xlsx_response(data, "统一箱单模板_GlobalVertical格式.xlsx")


# ---------------------------------------------------------------------------
# README / fallback landing / frontend
# ---------------------------------------------------------------------------
README_CANDIDATES = [PROJECT_DIR / "README.md", Path.cwd() / "README.md"]


def _read_readme() -> str:
    for p in README_CANDIDATES:
        if p.exists():
            try:
                return p.read_text(encoding="utf-8")
            except Exception:
                continue
    return "# 多供应商箱单智能识别与3D装柜规划系统\n\nREADME.md 尚未生成，请参见 /docs 接口文档。"


@app.get("/readme", include_in_schema=False)
def readme_page():
    import html as html_lib
    content = html_lib.escape(_read_readme())
    return HTMLResponse(
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'><title>README · 箱单智能识别与3D装柜</title>"
        "<style>body{margin:0;background:#FBF7EF;color:#122A44;font-family:'Microsoft YaHei',Arial,sans-serif}"
        "main{max-width:1100px;margin:0 auto;padding:32px 24px 80px}pre{white-space:pre-wrap;word-break:break-word;background:#fff;"
        "border:1px solid #e6dfd0;border-radius:14px;padding:24px;line-height:1.75;font-size:14px;box-shadow:0 10px 30px rgba(18,42,68,.06)}"
        "a{color:#A46B2A}</style></head><body><main><p><a href='/'>← 返回应用</a> · <a href='/docs'>API 文档</a> · "
        "<a href='/api/templates/sample'>示例箱单模板</a> · <a href='/api/templates/unified'>统一箱单模板</a></p>"
        f"<pre>{content}</pre></main></body></html>",
    )


@app.get("/README.md", include_in_schema=False)
def readme_md():
    return PlainTextResponse(_read_readme(), media_type="text/markdown; charset=utf-8")


FALLBACK_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>多供应商箱单智能识别与3D装柜规划系统</title>
<style>body{margin:0;background:#FBF7EF;color:#122A44;font-family:'Microsoft YaHei',Arial,sans-serif}
main{max-width:960px;margin:0 auto;padding:40px 24px 80px}h1{font-size:30px;margin:0 0 8px}
.card{background:#fff;border:1px solid #e5decf;border-radius:16px;padding:24px;margin-top:18px;box-shadow:0 12px 30px rgba(18,42,68,.06)}
input,button{font:inherit;padding:10px 12px;border-radius:9px;border:1px solid #cfc6b4;margin:4px 0}button{background:#122A44;color:#fff;border:0;cursor:pointer;padding:11px 18px}
a{color:#A46B2A}.muted{color:#6f6a5e;font-size:14px}ul{line-height:1.9}</style></head><body><main>
<h1>多供应商箱单智能识别与3D装柜规划系统</h1>
<p class="muted">前端正在构建或未部署时显示此上传入口；完整界面构建后由后端直接托管。</p>
<div class="card"><h2>快速入口</h2><ul>
<li><a href="/docs">接口文档 /docs</a></li>
<li><a href="/readme">README 使用说明</a></li>
<li><a href="/api/templates/sample">下载示例供应商箱单模板</a></li>
<li><a href="/api/templates/unified">下载“我的统一箱单”模板</a></li>
<li>SSE 任务进度：<code>GET /api/tasks/{task_id}/events</code></li>
</ul></div>
<div class="card"><h2>上传入口（简化版，完整版请用前端页面）</h2>
<label>供应商名称 <input id="supplier" placeholder="例如：明辉家具厂"></label><br>
<label>批次名称 <input id="shipment" placeholder="留空自动创建"></label><br>
<label>选择文件（Excel/PDF/图片，可多选） <input id="files" type="file" multiple></label><br>
<button id="btn" onclick="go()">上传并提交后端识别</button>
<pre id="out" style="white-space:pre-wrap;line-height:1.7"></pre></div>
<script>
async function go(){
 const out=document.getElementById('out'); const fs=document.getElementById('files').files; const supplier=document.getElementById('supplier').value.trim();
 if(!fs.length){out.textContent='请选择文件';return} if(!supplier){out.textContent='请填写供应商名称';return}
 out.textContent='正在上传…'; const fd=new FormData(); for(const f of fs) fd.append('files',f);
 fd.append('supplier_name',supplier); const sh=document.getElementById('shipment').value.trim(); if(sh) fd.append('shipment_name',sh);
 try{const r=await fetch('/api/files/upload',{method:'POST',body:fd}); const d=await r.json(); out.textContent=JSON.stringify(d,null,2);
  if(d.shipment_id){ const p=document.createElement('p'); p.innerHTML='<a href="/api/shipments/'+d.shipment_id+'/unified-excel">下载统一箱单</a> · <a href="/api/tasks/'+d.task_id+'">查看任务</a>'; out.after(p);} }
 catch(e){out.textContent='上传失败：'+e}
}
</script></main></body></html>"""


@app.get("/", include_in_schema=False)
def root():
    # Serve the built React entry when available; otherwise show a minimal upload landing page.
    index_file = settings.frontend_path / "index.html"
    if settings.serve_frontend and index_file.exists():
        return FileResponse(str(index_file))
    return HTMLResponse(FALLBACK_HTML)


# static front-end (built React app). Mounted last so /api, /docs, /openapi.json, /readme win.
_frontend = settings.frontend_path
if settings.serve_frontend and _frontend.exists() and (_frontend / "index.html").exists():
    assets_dir = _frontend / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")
    # Serve index + other static files; SPA is single-route state machine, so html=True suffices.
    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith("api/") or full_path.startswith("docs") or full_path.startswith("openapi") or full_path.startswith("redoc") or full_path.startswith("readme") or full_path.startswith("README"):
            raise HTTPException(status_code=404, detail="Not Found")
        target = _frontend / full_path
        if full_path and target.exists() and target.is_file():
            return FileResponse(str(target))
        return FileResponse(str(_frontend / "index.html"))
