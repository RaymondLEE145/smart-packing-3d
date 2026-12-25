from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Supplier(Base):
    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(160), unique=True, nullable=False, index=True)
    code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    contact: Mapped[str | None] = mapped_column(String(200), nullable=True)
    color: Mapped[str] = mapped_column(String(16), default="#A46B2A", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    files: Mapped[list["UploadFile"]] = relationship(back_populates="supplier")
    mappings: Mapped[list["TemplateMapping"]] = relationship(back_populates="supplier", cascade="all, delete-orphan")
    lines: Mapped[list["CargoLine"]] = relationship(back_populates="supplier")


class Shipment(Base):
    __tablename__ = "shipments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, default="未命名箱单批次")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="open", index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    files: Mapped[list["UploadFile"]] = relationship(back_populates="shipment", cascade="all, delete-orphan")
    lines: Mapped[list["CargoLine"]] = relationship(back_populates="shipment", cascade="all, delete-orphan")
    plans: Mapped[list["Plan"]] = relationship(back_populates="shipment", cascade="all, delete-orphan")


class UploadFile(Base):
    __tablename__ = "upload_files"
    __table_args__ = (
        UniqueConstraint("supplier_id", "shipment_id", "sha256", name="uq_upload_supplier_shipment_sha"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), nullable=False, index=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"), nullable=False, index=True)
    original_filename: Mapped[str] = mapped_column(String(400), nullable=False)
    stored_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    file_type: Mapped[str] = mapped_column(String(16), nullable=False)  # excel / pdf / image
    extension: Mapped[str] = mapped_column(String(16), nullable=False)
    content_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    parse_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    task_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    parse_meta: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    parsed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    supplier: Mapped["Supplier"] = relationship(back_populates="files")
    shipment: Mapped["Shipment"] = relationship(back_populates="files")


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    type: Mapped[str] = mapped_column(String(32), nullable=False, default="upload")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stage: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    shipment_id: Mapped[int | None] = mapped_column(ForeignKey("shipments.id"), nullable=True, index=True)
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id"), nullable=True)
    upload_file_id: Mapped[int | None] = mapped_column(ForeignKey("upload_files.id"), nullable=True)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class CargoLine(Base):
    __tablename__ = "cargo_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"), nullable=False, index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), nullable=False, index=True)
    upload_file_id: Mapped[int | None] = mapped_column(ForeignKey("upload_files.id"), nullable=True, index=True)
    source_row_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_refs: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)

    product_name: Mapped[str] = mapped_column(String(400), nullable=False, default="")
    item_no: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    carton_no: Mapped[str | None] = mapped_column(String(160), nullable=True)
    pcs_per_carton: Mapped[float | None] = mapped_column(Float, nullable=True)
    carton_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    carton_count_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    carton_count_inferred: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    length_cm: Mapped[float | None] = mapped_column(Float, nullable=True)
    width_cm: Mapped[float | None] = mapped_column(Float, nullable=True)
    height_cm: Mapped[float | None] = mapped_column(Float, nullable=True)
    gross_weight_kg: Mapped[float | None] = mapped_column(Float, nullable=True)

    declared_volume_cbm: Mapped[float | None] = mapped_column(Float, nullable=True)
    declared_weight_kg: Mapped[float | None] = mapped_column(Float, nullable=True)
    derived_volume_cbm: Mapped[float | None] = mapped_column(Float, nullable=True)
    derived_weight_kg: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_source: Mapped[str] = mapped_column(String(20), nullable=False, default="none")
    weight_source: Mapped[str] = mapped_column(String(20), nullable=False, default="none")
    volume_basis: Mapped[str] = mapped_column(String(20), nullable=False, default="auto")
    weight_basis: Mapped[str] = mapped_column(String(20), nullable=False, default="auto")
    volume_conflict: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    weight_conflict: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    line_volume_cbm: Mapped[float | None] = mapped_column(Float, nullable=True)
    line_weight_kg: Mapped[float | None] = mapped_column(Float, nullable=True)

    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    field_confidence: Mapped[dict[str, float] | None] = mapped_column(JSON, nullable=True)
    low_confidence_fields: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    manual_corrected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    manual_fields: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    warnings: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)

    stackable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    allow_rotate_90: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    allow_invert: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    unload_port: Mapped[str | None] = mapped_column(String(160), nullable=True)

    merge_key: Mapped[str | None] = mapped_column(String(500), nullable=True, index=True)
    extra: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    supplier: Mapped["Supplier"] = relationship(back_populates="lines")
    shipment: Mapped["Shipment"] = relationship(back_populates="lines")
    upload_file: Mapped["UploadFile | None"] = relationship()


class ContainerType(Base):
    __tablename__ = "container_types"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    inner_length_cm: Mapped[float] = mapped_column(Float, nullable=False)
    inner_width_cm: Mapped[float] = mapped_column(Float, nullable=False)
    inner_height_cm: Mapped[float] = mapped_column(Float, nullable=False)
    nominal_volume_cbm: Mapped[float] = mapped_column(Float, nullable=False)
    max_cargo_cbm: Mapped[float] = mapped_column(Float, nullable=False)  # 最大配货方数（CBM）
    max_payload_kg: Mapped[float] = mapped_column(Float, nullable=False)
    effective_load_factor: Mapped[float] = mapped_column(Float, nullable=False, default=0.80)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    @property
    def effective_volume_cbm(self) -> float:
        base = min(self.nominal_volume_cbm, self.max_cargo_cbm if self.max_cargo_cbm and self.max_cargo_cbm > 0 else self.nominal_volume_cbm)
        return round(base * self.effective_load_factor, 4)

    @property
    def volume_cap_cbm(self) -> float:
        return self.effective_volume_cbm


class TemplateMapping(Base):
    __tablename__ = "template_mappings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False, default="默认模板映射")
    format_signature: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    aliases: Mapped[dict[str, list[str]]] = mapped_column(JSON, nullable=False, default=dict)
    header_examples: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="auto")
    use_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    supplier: Mapped["Supplier"] = relationship(back_populates="mappings")


class Plan(Base):
    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, default="3D装柜方案")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="recommended", index=True)
    lcl_threshold_cbm: Mapped[float] = mapped_column(Float, nullable=False, default=20.0)
    options: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    recommendation: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    selected_strategy: Mapped[str | None] = mapped_column(String(8), nullable=True)
    lcl_summary: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    warnings: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    pack_log: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    cost_summary: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    pack_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
    packed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    shipment: Mapped["Shipment"] = relationship(back_populates="plans")
    containers: Mapped[list["PlanContainer"]] = relationship(back_populates="plan", cascade="all, delete-orphan", order_by="PlanContainer.sequence")
    packed_items: Mapped[list["PackedItem"]] = relationship(back_populates="plan", cascade="all, delete-orphan")
    unpacked_items: Mapped[list["UnpackedItem"]] = relationship(back_populates="plan", cascade="all, delete-orphan")


class PlanContainer(Base):
    __tablename__ = "plan_containers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id", ondelete="CASCADE"), nullable=False, index=True)
    container_type_id: Mapped[int | None] = mapped_column(ForeignKey("container_types.id"), nullable=True)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    container_no: Mapped[str] = mapped_column(String(32), nullable=False, default="C1")
    container_code: Mapped[str] = mapped_column(String(32), nullable=False)
    container_name: Mapped[str] = mapped_column(String(100), nullable=False)
    inner_length_cm: Mapped[float] = mapped_column(Float, nullable=False)
    inner_width_cm: Mapped[float] = mapped_column(Float, nullable=False)
    inner_height_cm: Mapped[float] = mapped_column(Float, nullable=False)
    nominal_volume_cbm: Mapped[float] = mapped_column(Float, nullable=False)
    effective_volume_cbm: Mapped[float] = mapped_column(Float, nullable=False)
    max_payload_kg: Mapped[float] = mapped_column(Float, nullable=False)
    loaded_volume_cbm: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    loaded_weight_kg: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    volume_utilization: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    effective_utilization: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    weight_utilization: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    loaded_carton_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unpacked_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    health: Mapped[str] = mapped_column(String(16), nullable=False, default="green")
    health_reasons: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    cg: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    stability: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    stack_confirm_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    notes: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    plan: Mapped["Plan"] = relationship(back_populates="containers")
    packed_items: Mapped[list["PackedItem"]] = relationship(back_populates="container", cascade="all, delete-orphan")


class PackedItem(Base):
    __tablename__ = "packed_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_container_id: Mapped[int] = mapped_column(ForeignKey("plan_containers.id", ondelete="CASCADE"), nullable=False, index=True)
    cargo_line_id: Mapped[int | None] = mapped_column(ForeignKey("cargo_lines.id", ondelete="SET NULL"), nullable=True)
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True)
    container_no: Mapped[str] = mapped_column(String(32), nullable=False)
    step_no: Mapped[int] = mapped_column(Integer, nullable=False)
    local_step_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    layer_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    carton_uid: Mapped[str] = mapped_column(String(120), nullable=False)
    carton_index: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    x_cm: Mapped[float] = mapped_column(Float, nullable=False)
    y_cm: Mapped[float] = mapped_column(Float, nullable=False)
    z_cm: Mapped[float] = mapped_column(Float, nullable=False)
    length_cm: Mapped[float] = mapped_column(Float, nullable=False)  # placed size along X
    width_cm: Mapped[float] = mapped_column(Float, nullable=False)   # placed size along Y
    height_cm: Mapped[float] = mapped_column(Float, nullable=False)  # placed size along Z
    orig_length_cm: Mapped[float] = mapped_column(Float, nullable=False)
    orig_width_cm: Mapped[float] = mapped_column(Float, nullable=False)
    orig_height_cm: Mapped[float] = mapped_column(Float, nullable=False)
    rotation_code: Mapped[str] = mapped_column(String(32), nullable=False, default="0")
    rotation_label: Mapped[str] = mapped_column(String(64), nullable=False, default="不旋转")
    weight_kg: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    stackable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    stack_confirm: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    stack_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    support_ratio: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)  # 底部受支撑面积 / 底面积
    support_centered: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)  # 箱体重心投影是否在支撑面内
    boxes_above: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # 压在其上方（XY投影重叠）的箱数
    stability_note: Mapped[str | None] = mapped_column(String(300), nullable=True)  # 纯装柜逻辑稳定说明（不依赖外加绑扎）
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    product_name: Mapped[str] = mapped_column(String(400), nullable=False, default="")
    item_no: Mapped[str | None] = mapped_column(String(200), nullable=True)
    carton_no: Mapped[str | None] = mapped_column(String(160), nullable=True)
    supplier_name: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    unload_port: Mapped[str | None] = mapped_column(String(160), nullable=True)
    zone: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    plan: Mapped["Plan"] = relationship(back_populates="packed_items")
    container: Mapped["PlanContainer"] = relationship(back_populates="packed_items")
    cargo_line: Mapped["CargoLine | None"] = relationship()


class UnpackedItem(Base):
    __tablename__ = "unpacked_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id", ondelete="CASCADE"), nullable=False, index=True)
    cargo_line_id: Mapped[int | None] = mapped_column(ForeignKey("cargo_lines.id", ondelete="SET NULL"), nullable=True)
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True)
    category: Mapped[str] = mapped_column(String(24), nullable=False, default="unpacked")  # unpacked / lcl / blocked / unpackable
    reason_code: Mapped[str] = mapped_column(String(64), nullable=False, default="unplaced")
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    supplier_name: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    product_name: Mapped[str] = mapped_column(String(400), nullable=False, default="")
    item_no: Mapped[str | None] = mapped_column(String(200), nullable=True)
    carton_no: Mapped[str | None] = mapped_column(String(160), nullable=True)
    dimensions_cm: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    weight_kg: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_cbm: Mapped[float | None] = mapped_column(Float, nullable=True)
    can_fit_any: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_oversize: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    plan: Mapped["Plan"] = relationship(back_populates="unpacked_items")
    cargo_line: Mapped["CargoLine | None"] = relationship()


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    entity_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor: Mapped[str] = mapped_column(String(100), nullable=False, default="system")
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
