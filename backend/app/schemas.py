from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class SupplierCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160, description="供应商名称（同一批次内严格隔离的依据）")
    code: str | None = Field(default=None, max_length=64)
    contact: str | None = Field(default=None, max_length=200)
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    notes: str | None = None

    @field_validator("name")
    @classmethod
    def _name_strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("供应商名称不能为空")
        return v


class SupplierUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    code: str | None = Field(default=None, max_length=64)
    contact: str | None = Field(default=None, max_length=200)
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    notes: str | None = None


class ShipmentCreate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    notes: str | None = None


class ShipmentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    notes: str | None = None


class ContainerTypeUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    inner_length_cm: float | None = Field(default=None, gt=50, le=3000, description="内长 cm")
    inner_width_cm: float | None = Field(default=None, gt=30, le=600, description="内宽 cm")
    inner_height_cm: float | None = Field(default=None, gt=30, le=600, description="内高 cm")
    nominal_volume_cbm: float | None = Field(default=None, gt=1, le=500, description="公称容积 CBM")
    max_cargo_cbm: float | None = Field(default=None, gt=1, le=500, description="最大配货方数 CBM；有效容积 = min(公称容积, 最大配货方数) × 有效装载率")
    max_payload_kg: float | None = Field(default=None, gt=100, le=200000, description="最大载重 kg")
    effective_load_factor: float | None = Field(default=None, ge=0.5, le=1.0, description="有效装载率，业务默认 0.78–0.85")
    is_active: bool | None = None


class LinePatch(BaseModel):
    product_name: str | None = None
    item_no: str | None = None
    carton_no: str | None = None
    pcs_per_carton: float | None = Field(default=None, ge=0)
    carton_count: int | None = Field(default=None, ge=0)
    carton_count_confirmed: bool | None = None
    length_cm: float | None = Field(default=None, gt=0)
    width_cm: float | None = Field(default=None, gt=0)
    height_cm: float | None = Field(default=None, gt=0)
    gross_weight_kg: float | None = Field(default=None, ge=0)
    declared_volume_cbm: float | None = Field(default=None, ge=0)
    declared_weight_kg: float | None = Field(default=None, ge=0)
    volume_basis: Literal["auto", "declared", "derived"] | None = None
    weight_basis: Literal["auto", "declared", "derived"] | None = None
    stackable: bool | None = None
    allow_rotate_90: bool | None = None
    allow_invert: bool | None = None
    unload_port: str | None = None


class LockContainer(BaseModel):
    code: Literal["20GP", "40GP", "40HQ"]
    count: int = Field(default=1, ge=0, le=50)


class CartonOverride(BaseModel):
    cargo_line_id: int
    cartons: int = Field(ge=1, le=100000)


class WhatIf(BaseModel):
    locked_containers: list[LockContainer] = Field(default_factory=list)
    carton_overrides: list[CartonOverride] = Field(default_factory=list)


class RecommendOptions(BaseModel):
    lcl_threshold_cbm: float | None = Field(default=None, gt=0, le=500, description="LCL 阈值（CBM），默认取系统设置 20")
    stack_max_layers: int | None = Field(default=None, ge=2, le=50, description="堆码层数上限，默认 8")
    min_support_ratio: float | None = Field(default=None, gt=0, le=1, description="箱子底部最小支撑面积比例（纯装柜逻辑防跌落；默认 0.80，且箱体重心投影必须在支撑面内、重不压轻、不可堆叠箱不承压、不超层数上限）")
    packing_mode: Literal["balanced", "layer_first", "compact"] = Field(
        default="balanced",
        description="装柜摆放策略：balanced=层铺稳定与紧凑立柱多策略取优；layer_first=先铺满底层再逐层向上（更稳更真实）；compact=靠柜尾集中向上堆叠",
    )
    lcl_price_per_cbm: float | None = Field(default=None, ge=0, description="LCL 每 CBM 单价（用户输入，可选）")
    container20_price: float | None = Field(default=None, ge=0, description="20GP 包箱价（用户输入，可选）")
    container40_price: float | None = Field(default=None, ge=0)
    container40hq_price: float | None = Field(default=None, ge=0)
    container_prices: dict[str, float] | None = Field(default=None, description="箱型包箱价，如 {'20GP': 1800, '40GP': 2800, '40HQ': 3200}")
    currency: str | None = "USD"
    unload_order: bool = Field(default=False, description="启用卸货港顺序约束")
    port_order: list[str] = Field(default_factory=list, description="卸货顺序：先卸港 → 后卸港；后卸港货物靠柜尾")
    supplier_zoning: bool = Field(default=False, description="启用供应商分区约束")
    supplier_zone_order: list[str] = Field(default_factory=list, description="供应商分区顺序：柜尾 → 柜门")
    lcl_weight_ratio_kg_per_cbm: float | None = Field(default=None, gt=0, description="LCL 体积重折算：1 CBM 折多少 kg，默认 1000")
    heavy_density_kg_per_cbm: float | None = Field(default=None, gt=0, description="高密度阈值，默认 500 kg/CBM")
    weight_close_ratio: float | None = Field(default=None, gt=0, le=1, description="剩余重量接近载重的判定比例，默认 0.6")
    max_containers: int | None = Field(default=None, ge=1, le=100, description="单次推荐最多模拟柜数，默认 20")
    max_cartons: int | None = Field(default=None, ge=1, le=10000, description="单次求解最大箱数，默认 1500")


class RecommendRequest(BaseModel):
    shipment_id: int
    name: str | None = Field(default=None, max_length=200)
    selected_strategy: Literal["A", "B"] = "A"
    options: RecommendOptions = Field(default_factory=RecommendOptions)
    what_if: WhatIf = Field(default_factory=WhatIf)


class PackRequest(BaseModel):
    strategy: Literal["A", "B"] | None = None


class PlanSelectRequest(BaseModel):
    selected_strategy: Literal["A", "B"]


class TemplateMappingCreate(BaseModel):
    supplier_id: int
    name: str = Field(default="手工映射", min_length=1, max_length=160)
    format_signature: str | None = None
    aliases: dict[str, list[str]] = Field(default_factory=dict, description="标准字段 → 供应商表头别名列表")


class TemplateMappingUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    format_signature: str | None = None
    aliases: dict[str, list[str]] | None = None


class SettingsPatch(BaseModel):
    lcl_threshold_cbm: float | None = Field(default=None, gt=0, le=500)
    stack_max_layers: int | None = Field(default=None, ge=2, le=50)
    min_support_ratio: float | None = Field(default=None, gt=0, le=1, description="离地箱底部最小支撑率，硬下限（纯装柜逻辑防跌落）")
    lcl_weight_ratio_kg_per_cbm: float | None = Field(default=None, gt=0, le=5000)
    heavy_density_kg_per_cbm: float | None = Field(default=None, gt=0, le=5000)
    weight_close_ratio: float | None = Field(default=None, gt=0, le=1)
    max_containers_per_plan: int | None = Field(default=None, ge=1, le=100)


class ManualAdjustPreview(BaseModel):
    """Reserved for API documentation; not used by endpoints."""
    note: str = "见 PATCH /api/lines/{id}"
