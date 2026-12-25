"""Recommendation / packing orchestration and persistence."""
from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import (
    AppSetting,
    AuditLog,
    CargoLine,
    ContainerType,
    PackedItem,
    Plan,
    PlanContainer,
    Shipment,
    UnpackedItem,
    UploadFile,
)
from .line_logic import blocking_reasons
from .packing import (
    ContainerSpec,
    PackBox,
    PackConfig,
    attempt_container,
    box_fits_any_container,
    oversize_message,
    pack_targets,
    summarize_attempt,
)
from .recommendation import (
    LARGE_FIRST_ORDER,
    ROLLING_ORDER,
    RecommendationError,
    _build_cost,
    _container_label,
    _fmt_cbm,
    _fmt_kg,
    _lcl_chargeable,
    build_boxes,
    make_recommendation,
    normalize_prices,
)


class PlanServiceError(Exception):
    pass


DEFAULT_SETTING_VALUES = {
    "lcl_threshold_cbm": settings.lcl_threshold_cbm,
    "stack_max_layers": settings.stack_max_layers,
    "min_support_ratio": settings.min_support_ratio,
    "lcl_weight_ratio_kg_per_cbm": settings.lcl_weight_ratio_kg_per_cbm,
    "heavy_density_kg_per_cbm": settings.heavy_density_kg_per_cbm,
    "weight_close_ratio": settings.weight_close_ratio,
    "max_containers_per_plan": settings.max_containers_per_plan,
}


def get_setting(db: Session, key: str, default: Any = None) -> Any:
    row = db.get(AppSetting, key)
    if row is not None and row.value is not None:
        return row.value
    return DEFAULT_SETTING_VALUES.get(key, default)


def all_settings(db: Session) -> dict[str, Any]:
    out = dict(DEFAULT_SETTING_VALUES)
    for row in db.scalars(select(AppSetting)).all():
        if row.key in out and row.value is not None:
            out[row.key] = row.value
    return out


def set_setting(db: Session, key: str, value: Any) -> None:
    row = db.get(AppSetting, key)
    if row is None:
        row = AppSetting(key=key, value=value)
        db.add(row)
    else:
        row.value = value


def add_audit(db: Session, action: str, entity_type: str = "", entity_id: Any = None, detail: dict[str, Any] | None = None,
              actor: str = "web", ip: str | None = None, user_agent: str | None = None) -> None:
    try:
        db.add(AuditLog(action=action, entity_type=entity_type, entity_id=str(entity_id) if entity_id is not None else None,
                        actor=actor, detail=detail, ip=ip, user_agent=(user_agent or "")[:300] or None))
    except Exception:
        pass


def active_container_types(db: Session) -> list[ContainerType]:
    types = list(db.scalars(select(ContainerType).order_by(ContainerType.sort_order, ContainerType.id)).all())
    by_code = {t.code: t for t in types if t.is_active}
    ordered: list[ContainerType] = []
    for code in ROLLING_ORDER:
        if code in by_code:
            ordered.append(by_code[code])
    for t in types:
        if t.is_active and t not in ordered:
            ordered.append(t)
    return ordered


def normalize_options(db: Session, raw: dict[str, Any] | None, what_if: dict[str, Any] | None = None) -> dict[str, Any]:
    raw = dict(raw or {})
    what_if = what_if or {}
    defaults = all_settings(db)
    opts: dict[str, Any] = {
        "lcl_threshold_cbm": float(raw.get("lcl_threshold_cbm") if raw.get("lcl_threshold_cbm") is not None else defaults["lcl_threshold_cbm"]),
        "stack_max_layers": int(raw.get("stack_max_layers") if raw.get("stack_max_layers") is not None else defaults["stack_max_layers"]),
        "min_support_ratio": float(raw.get("min_support_ratio") if raw.get("min_support_ratio") is not None else defaults["min_support_ratio"]),
        "packing_mode": str(raw.get("packing_mode") or "balanced"),
        "lcl_weight_ratio_kg_per_cbm": float(raw.get("lcl_weight_ratio_kg_per_cbm") or defaults["lcl_weight_ratio_kg_per_cbm"]),
        "heavy_density_kg_per_cbm": float(raw.get("heavy_density_kg_per_cbm") or defaults["heavy_density_kg_per_cbm"]),
        "weight_close_ratio": float(raw.get("weight_close_ratio") or defaults["weight_close_ratio"]),
        "max_containers": int(raw.get("max_containers") or defaults["max_containers_per_plan"]),
        "max_cartons": int(raw.get("max_cartons") or settings.bbox_default_limit),
        "unload_order": bool(raw.get("unload_order", False)),
        "supplier_zoning": bool(raw.get("supplier_zoning", False)),
        "port_order": [str(x).strip() for x in (raw.get("port_order") or []) if str(x).strip()],
        "supplier_zone_order": [str(x).strip() for x in (raw.get("supplier_zone_order") or []) if str(x).strip()],
        "lcl_price_per_cbm": None,
        "container_prices": {},
        "currency": "USD",
    }
    if opts["lcl_threshold_cbm"] <= 0:
        raise PlanServiceError("LCL 阈值必须大于 0 CBM")
    if not (2 <= opts["stack_max_layers"] <= 50):
        raise PlanServiceError("堆码层数上限必须在 2–50 层之间")
    if not (0.0 < opts["min_support_ratio"] <= 1.0):
        raise PlanServiceError("底部支撑面积比例必须在 0–1 之间")
    if not (1 <= opts["max_cartons"] <= 10000):
        raise PlanServiceError("单次求解最大箱数 max_cartons 必须在 1–10000 之间")
    if opts["packing_mode"] not in ("balanced", "layer_first", "compact"):
        raise PlanServiceError("packing_mode 只能是 balanced / layer_first / compact")
    price_raw = raw.get("lcl_price_per_cbm")
    if price_raw is not None and str(price_raw).strip() != "":
        try:
            p = float(price_raw)
            if p > 0:
                opts["lcl_price_per_cbm"] = p
        except Exception:
            raise PlanServiceError("LCL 每 CBM 单价必须是数字")
    prices: dict[str, float] = {}
    for src_key, code in (("container20_price", "20GP"), ("container40_price", "40GP"), ("container40hq_price", "40HQ")):
        if raw.get(src_key) is not None and str(raw.get(src_key)).strip() != "":
            try:
                v = float(raw.get(src_key))
            except Exception:
                raise PlanServiceError(f"{src_key} 必须是数字")
            if v > 0:
                prices[code] = v
    if isinstance(raw.get("container_prices"), dict):
        for k, v in raw["container_prices"].items():
            code = str(k).upper()
            if code in ROLLING_ORDER and v is not None and str(v).strip() != "":
                try:
                    fv = float(v)
                except Exception:
                    raise PlanServiceError(f"箱型 {code} 的包箱价必须是数字")
                if fv > 0:
                    prices[code] = fv
    opts["container_prices"] = prices
    if raw.get("currency"):
        opts["currency"] = str(raw["currency"])[:10]
    # what-if overrides
    locks: "OrderedDict[str, int]" = OrderedDict()
    for lock in what_if.get("locked_containers") or []:
        code = str(lock.get("code", "")).upper()
        if code not in ROLLING_ORDER:
            raise PlanServiceError(f"不支持的锁定箱型：{code}")
        try:
            count = int(lock.get("count", 0))
        except Exception:
            raise PlanServiceError("锁定数量必须是整数")
        if count < 0:
            raise PlanServiceError("锁定数量不能为负数")
        if count > 0:
            locks[code] = locks.get(code, 0) + count
    if sum(locks.values()) > opts["max_containers"]:
        raise PlanServiceError(f"锁定柜数超过最大模拟柜数 {opts['max_containers']}")
    opts["locks"] = [{"code": c, "count": n} for c, n in locks.items()]
    overrides: dict[str, int] = {}
    for ov in what_if.get("carton_overrides") or []:
        try:
            lid = int(ov.get("cargo_line_id"))
            cnt = int(ov.get("cartons"))
        except Exception:
            raise PlanServiceError("what-if 箱数覆盖参数不合法")
        if cnt <= 0:
            raise PlanServiceError("what-if 箱数必须大于 0")
        overrides[str(lid)] = cnt
    # Also allow overrides embedded directly in raw options (used when packing later)
    if isinstance(raw.get("carton_overrides"), dict):
        for lid, cnt in raw["carton_overrides"].items():
            try:
                if int(cnt) > 0:
                    overrides[str(int(lid))] = int(cnt)
            except Exception:
                continue
    opts["carton_overrides"] = overrides
    opts["locks_present"] = bool(opts["locks"])
    opts["what_if"] = {"locked_containers": opts["locks"], "carton_overrides": [{"cargo_line_id": int(k), "cartons": v} for k, v in overrides.items()]}
    return opts


def _load_shipment_lines(db: Session, shipment_id: int) -> tuple[Shipment, list[CargoLine]]:
    shipment = db.get(Shipment, shipment_id)
    if shipment is None:
        raise PlanServiceError(f"批次 {shipment_id} 不存在")
    lines = list(db.scalars(select(CargoLine).where(CargoLine.shipment_id == shipment_id).order_by(CargoLine.supplier_id, CargoLine.id)).all())
    return shipment, lines


def recommend_plan(
    db: Session, shipment_id: int, raw_options: dict[str, Any] | None = None,
    what_if: dict[str, Any] | None = None, name: str | None = None, selected_strategy: str | None = None,
    actor: str = "web", ip: str | None = None, user_agent: str | None = None,
) -> Plan:
    shipment, lines = _load_shipment_lines(db, shipment_id)
    if not lines:
        raise PlanServiceError("该批次还没有货行，请先上传并识别供应商箱单")
    opts = normalize_options(db, raw_options, what_if)
    overrides = {int(k): int(v) for k, v in (opts.get("carton_overrides") or {}).items()}
    build = build_boxes(lines, overrides)
    if not build.boxes:
        detail = "；".join(b["message"] for b in build.blocked_lines[:3])
        raise PlanServiceError("没有可进入3D装柜的货行：请先确认箱数、解决体积/重量冲突并补齐单箱长宽高。" + (f"（{detail}）" if detail else ""))
    max_cartons = int(opts.get("max_cartons") or settings.bbox_default_limit)
    if len(build.boxes) > max_cartons:
        raise PlanServiceError(f"总箱数 {len(build.boxes)} 超过单次求解上限 {max_cartons} 箱，请拆分批次或调高 BOX_LIMIT。")
    types = active_container_types(db)
    rec = make_recommendation(build.boxes, types, opts, blocked_lines=build.blocked_lines)
    rec["overrides_applied"] = build.overrides_applied
    strategy = (selected_strategy or "A").upper()
    if strategy not in ("A", "B"):
        strategy = "A"
    # Plan options must be JSON-serialisable for later pack runs.
    plan_options = {
        "lcl_threshold_cbm": opts["lcl_threshold_cbm"],
        "stack_max_layers": opts["stack_max_layers"],
        "min_support_ratio": opts["min_support_ratio"],
        "packing_mode": opts["packing_mode"],
        "lcl_weight_ratio_kg_per_cbm": opts["lcl_weight_ratio_kg_per_cbm"],
        "heavy_density_kg_per_cbm": opts["heavy_density_kg_per_cbm"],
        "weight_close_ratio": opts["weight_close_ratio"],
        "max_containers": opts["max_containers"],
        "max_cartons": max_cartons,
        "unload_order": opts["unload_order"],
        "supplier_zoning": opts["supplier_zoning"],
        "port_order": opts["port_order"],
        "supplier_zone_order": opts["supplier_zone_order"],
        "lcl_price_per_cbm": opts["lcl_price_per_cbm"],
        "container_prices": opts["container_prices"],
        "currency": opts["currency"],
        "locks": opts["locks"],
        "carton_overrides": opts["carton_overrides"],
        "what_if": opts["what_if"],
        "overrides_applied": build.overrides_applied,
        "box_count": len(build.boxes),
    }
    plan = Plan(
        shipment_id=shipment_id,
        name=name or f"{shipment.name} · 装柜方案",
        status="recommended",
        lcl_threshold_cbm=opts["lcl_threshold_cbm"],
        options=plan_options,
        recommendation=rec,
        selected_strategy=strategy,
        warnings=rec["warnings"],
    )
    db.add(plan)
    db.flush()
    add_audit(db, "plan.recommend", "plan", plan.id, {
        "shipment_id": shipment_id, "strategy_a": rec["comparison"]["A"], "strategy_b": rec["comparison"]["B"],
        "options": {k: plan_options[k] for k in ("lcl_threshold_cbm", "lcl_price_per_cbm", "container_prices", "locks", "unload_order", "supplier_zoning")},
    }, actor=actor, ip=ip, user_agent=user_agent)
    shipment.status = "planned"
    db.commit()
    db.refresh(plan)
    return plan


def _specs_for_codes(db: Session, codes: list[str]) -> dict[str, ContainerSpec]:
    types = {t.code: t for t in active_container_types(db)}
    out: dict[str, ContainerSpec] = {}
    for code in set(codes):
        if code not in types:
            raise PlanServiceError(f"箱型 {code} 不存在或已停用")
        out[code] = ContainerSpec.from_orm(types[code])
    return out


def _choose_append_type(boxes: list[PackBox], specs: dict[str, ContainerSpec]) -> str:
    vol = sum(b.volume for b in boxes)
    wt = sum(b.weight for b in boxes)
    for code in ROLLING_ORDER:
        spec = specs.get(code)
        if spec and vol <= spec.effective_volume + 1e-6 and wt <= spec.max_payload + 1e-6:
            return code
    return "40HQ"


def _group_boxes_for_unpacked(boxes: list[PackBox], category: str, reason_code: str, message: str) -> list[dict[str, Any]]:
    groups: dict[tuple[int, str], dict[str, Any]] = {}
    for b in boxes:
        key = (b.line_id, message if category in ("unpackable", "blocked") else reason_code)
        g = groups.get(key)
        if g is None:
            g = {
                "cargo_line_id": b.line_id, "supplier_id": b.supplier_id, "supplier_name": b.supplier_name,
                "product_name": b.product_name, "item_no": b.item_no, "carton_no": b.carton_no,
                "category": category, "reason_code": reason_code, "quantity": 0,
                "message": message, "dimensions_cm": {"length": b.length, "width": b.width, "height": b.height},
                "weight_kg": 0.0, "volume_cbm": 0.0,
                "can_fit_any": category not in ("unpackable",), "is_oversize": category == "unpackable",
            }
            groups[key] = g
        g["quantity"] += 1
        g["weight_kg"] += b.weight
        g["volume_cbm"] += b.volume
    out = []
    for g in groups.values():
        g["weight_kg"] = round(g["weight_kg"], 2)
        g["volume_cbm"] = round(g["volume_cbm"], 4)
        out.append(g)
    return out


def _pack_log_entry(iteration: int, action: str, **extra: Any) -> dict[str, Any]:
    return {"iteration": iteration, "action": action, **extra}


def pack_plan(
    db: Session, plan: Plan, strategy: str | None = None,
    actor: str = "web", ip: str | None = None, user_agent: str | None = None,
) -> Plan:
    strategy = (strategy or plan.selected_strategy or "A").upper()
    if strategy not in ("A", "B"):
        raise PlanServiceError("strategy 只能是 A 或 B")
    rec = plan.recommendation or {}
    strategies = rec.get("strategies") or {}
    if strategy not in strategies:
        raise PlanServiceError("该方案缺少推荐结果，请重新推荐")
    st = strategies[strategy]
    shipment, lines = _load_shipment_lines(db, plan.shipment_id)
    opts = dict(plan.options or {})
    overrides = {int(k): int(v) for k, v in (opts.get("carton_overrides") or {}).items()}
    build = build_boxes(lines, overrides)
    if not build.boxes:
        raise PlanServiceError("没有可装柜的货行，请先确认箱单数据并重新推荐")
    boxes = list(build.boxes)
    cfg = PackConfig.from_options(opts)
    target_codes = [c["code"] for c in (st.get("sequence") or st.get("containers") or [])]
    all_types = active_container_types(db)
    specs_all = {t.code: ContainerSpec.from_orm(t) for t in all_types}
    specs = {code: specs_all[code] for code in target_codes if code in specs_all}
    # unpackable cartons never fit any container - excluded from auto-append consideration
    spec_list_all = [specs_all[c] for c in ROLLING_ORDER if c in specs_all]
    unpackable_boxes = [b for b in boxes if not box_fits_any_container(b, spec_list_all)]
    over_limit_boxes = [b for b in boxes if b not in unpackable_boxes]  # placeholder, refined below
    fit_boxes = [b for b in boxes if box_fits_any_container(b, spec_list_all)]
    target_spec_list: list[ContainerSpec] = []
    for code in target_codes:
        if code not in specs_all:
            raise PlanServiceError(f"推荐中的箱型 {code} 当前不存在或已停用，请重新推荐")
        target_spec_list.append(specs_all[code])

    lcl_designated: set[str] = set((st.get("lcl") or {}).get("_carton_uids") or [])
    pack_log: list[dict[str, Any]] = []
    attempts: list[Any] = []
    remaining: list[PackBox] = []

    def solve(spec_list: list[ContainerSpec]):
        nonlocal remaining
        atts = pack_targets(spec_list, fit_boxes, opts, cfg)
        placed_ids = {p.box.uid for a in atts for p in a.placements}
        rem = [b for b in fit_boxes if b.uid not in placed_ids]
        return atts, rem

    attempts, remaining = solve(target_spec_list)
    pack_log.append(_pack_log_entry(0, "initial_solve", message=f"按方案{strategy}的 {len(target_spec_list)} 个目标柜型求解。", residual_carton_count=len(remaining), residual_volume_cbm=round(sum(b.volume for b in remaining), 4)))
    final_specs = list(target_spec_list)
    auto_appended: list[str] = []
    for iteration in range(1, 6):
        if not remaining:
            break
        unexpected = [b for b in remaining if b.uid not in lcl_designated]
        if not unexpected:
            break
        # ignore cartons that cannot fit any type (they stay in unpacked list)
        unexpected_fit = [b for b in unexpected if b.uid in {x.uid for x in fit_boxes}]
        if not unexpected_fit:
            break
        # Business rule: a residual below the LCL threshold goes to LCL, never force an extra container.
        rem_vol_all = sum(b.volume for b in remaining)
        if rem_vol_all < float(plan.lcl_threshold_cbm) - 1e-9:
            pack_log.append(_pack_log_entry(iteration, "lcl_threshold_stop", message=f"剩余 {rem_vol_all:.4f} CBM 低于 LCL 阈值 {plan.lcl_threshold_cbm:g} CBM，按规则转 LCL，不再自动追加整柜。"))
            break
        rv = sum(b.volume for b in unexpected_fit)
        rw = sum(b.weight for b in unexpected_fit)
        # abnormal utilization triggers re-solve: high fill (>99.5%) or severe underfill (<25%) in any target container
        high_util = any(
            (summarize_attempt(a)["effective_utilization"] > 0.995 or summarize_attempt(a)["weight_utilization"] > 0.995)
            for a in attempts if a.placements
        )
        reason = "仍有未装入且不属于LCL/尺寸超限的货物" + ("；且存在有效容积/载重利用率接近100%的柜" if high_util else "")
        append_code = _choose_append_type(unexpected_fit, specs_all)
        final_specs.append(specs_all[append_code])
        auto_appended.append(append_code)
        attempts_new, remaining_new = solve(final_specs)
        before = (len(remaining), round(sum(b.volume for b in remaining), 4))
        after = (len(remaining_new), round(sum(b.volume for b in remaining_new), 4))
        pack_log.append(_pack_log_entry(
            iteration, "auto_append_and_resolve",
            message=f"第{iteration}次自动追加 1×{append_code} 并重新求解：{reason}。未装入 {before[0]} 箱/{before[1]}CBM → {after[0]} 箱/{after[1]}CBM。",
            appended_code=append_code, reason=reason,
            residual_before_carton_count=before[0], residual_before_volume_cbm=before[1],
            residual_after_carton_count=after[0], residual_after_volume_cbm=after[1],
        ))
        attempts, remaining = attempts_new, remaining_new
        if not remaining:
            break
        # stop if the last append could not place anything at all
        last = attempts[-1] if attempts else None
        if last is None or not last.placements:
            pack_log.append(_pack_log_entry(iteration, "auto_append_stalled", message=f"追加的 {append_code} 未能装入任何剩余货物，停止自动追加。"))
            break

    # If recommendation reached its max-container limit, auto appended containers may be needed beyond 5 iterations:
    # residual that is still >= threshold remains explicitly unpacked.
    attempts = [a for a in attempts if a.placements]
    final_specs_with_data = [a.spec for a in attempts]

    # ----- persist containers / items -----
    for old in list(plan.containers):
        db.delete(old)
    for old in list(plan.packed_items):
        db.delete(old)
    for old in list(plan.unpacked_items):
        db.delete(old)
    db.flush()
    db.expire(plan, ["containers", "packed_items", "unpacked_items"])

    total_box_count = len(boxes)
    placed_ids_all: set[str] = set()
    global_step = 0
    # map appended codes by container index for notes
    appended_note_for_index: dict[int, str] = {}
    if auto_appended:
        # containers after original targets get simple notes
        start_idx = len(target_spec_list)
        for j, code in enumerate(auto_appended):
            appended_note_for_index[start_idx + j] = f"自动追加箱型（重新求解）：{code}"
    for seq, att in enumerate(attempts, start=1):
        summ = summarize_attempt(att)
        spec = att.spec
        notes = list(summ["notes"] or [])
        if auto_appended:
            notes.append(f"本次装柜在第{len(target_spec_list)}个目标柜之后自动追加 {len(auto_appended)} 个柜并重新求解（详见自动求解日志）。")
        pc = PlanContainer(
            plan_id=plan.id,
            container_type_id=spec.id,
            sequence=seq,
            container_no=f"C{seq}",
            container_code=spec.code,
            container_name=spec.name,
            inner_length_cm=spec.length, inner_width_cm=spec.width, inner_height_cm=spec.height,
            nominal_volume_cbm=spec.nominal_volume, effective_volume_cbm=spec.effective_volume,
            max_payload_kg=spec.max_payload,
            loaded_volume_cbm=summ["loaded_volume_cbm"], loaded_weight_kg=summ["loaded_weight_kg"],
            volume_utilization=summ["volume_utilization"], effective_utilization=summ["effective_utilization"],
            weight_utilization=summ["weight_utilization"],
            loaded_carton_count=summ["loaded_carton_count"], unpacked_count=0,
            health=summ["health"], health_reasons=summ["health_reasons"], cg=summ["cg"],
            stability=summ.get("stability"),
            stack_confirm_count=summ["stack_confirm_count"], notes=notes,
        )
        db.add(pc)
        db.flush()
        for p in att.placements:
            global_step += 1
            placed_ids_all.add(p.box.uid)
            stability_bits: list[str] = []
            if p.layer_no > 1:
                stability_bits.append(f"底部支撑率 {p.support_ratio * 100:.0f}%，重心投影在支撑面内（纯装柜逻辑）")
            if p.boxes_above:
                stability_bits.append(f"上方总箱数 {p.boxes_above}（含更高层）")
            if p.stack_confirm and p.stack_note:
                stability_bits.append(p.stack_note)
            db.add(PackedItem(
                plan_id=plan.id, plan_container_id=pc.id, cargo_line_id=p.box.line_id,
                supplier_id=p.box.supplier_id, container_no=f"C{seq}", step_no=global_step,
                local_step_no=p.local_step_no, layer_no=p.layer_no,
                carton_uid=p.box.uid, carton_index=p.box.carton_index,
                x_cm=round(p.x, 2), y_cm=round(p.y, 2), z_cm=round(p.z, 2),
                length_cm=round(p.dx, 2), width_cm=round(p.dy, 2), height_cm=round(p.dz, 2),
                orig_length_cm=p.box.length, orig_width_cm=p.box.width, orig_height_cm=p.box.height,
                rotation_code=p.rotation_code, rotation_label=p.rotation_label,
                weight_kg=round(p.box.weight, 3), stackable=p.box.stackable,
                stack_confirm=p.stack_confirm, stack_note=p.stack_note or None,
                support_ratio=round(float(p.support_ratio), 4), support_centered=bool(p.support_centered),
                boxes_above=int(p.boxes_above or 0),
                stability_note="；".join(stability_bits) or None,
                notes=p.notes or None,
                product_name=p.box.product_name, item_no=p.box.item_no or None,
                carton_no=p.box.carton_no or None, supplier_name=p.box.supplier_name,
                unload_port=p.box.unload_port or None, zone=p.zone or None,
            ))

    # ----- classify every unloaded box / blocked line -----
    unpacked_groups: list[dict[str, Any]] = []
    unpackable_ids = {b.uid for b in unpackable_boxes}
    placed_or_pending = [b for b in boxes if b.uid not in placed_ids_all]
    residual_fit = [b for b in remaining if b.uid not in unpackable_ids]
    # any fit box not in remaining yet not placed? should not happen, but keep safe
    accounted = {b.uid for b in residual_fit} | unpackable_ids | placed_ids_all
    leftover_ghosts = [b for b in boxes if b.uid not in accounted]

    # unpackable boxes by actual message
    unpackable_groups_boxes: dict[tuple[int, str], list[PackBox]] = {}
    for b in unpackable_boxes:
        key = (b.line_id, oversize_message(b, spec_list_all))
        unpackable_groups_boxes.setdefault(key, []).append(b)
    for (lid, msg), blist in unpackable_groups_boxes.items():
        b0 = blist[0]
        unpacked_groups.append({
            "cargo_line_id": b0.line_id, "supplier_id": b0.supplier_id, "supplier_name": b0.supplier_name,
            "product_name": b0.product_name, "item_no": b0.item_no, "carton_no": b0.carton_no,
            "category": "unpackable", "reason_code": "oversize", "quantity": len(blist),
            "message": msg, "dimensions_cm": {"length": b0.length, "width": b0.width, "height": b0.height},
            "weight_kg": round(sum(b.weight for b in blist), 2), "volume_cbm": round(sum(b.volume for b in blist), 4),
            "can_fit_any": False, "is_oversize": True,
        })

    lcl_summary: dict[str, Any] | None = None
    residual_boxes_for_lcl: list[PackBox] = []
    residual_unplaced_boxes: list[PackBox] = []
    if residual_fit:
        rv = sum(b.volume for b in residual_fit)
        rw = sum(b.weight for b in residual_fit)
        threshold = float(plan.lcl_threshold_cbm)
        # LCL when below threshold, or when the recommendation explicitly designated them LCL and current data is unchanged
        if rv < threshold - 1e-9 or (lcl_designated and all(b.uid in lcl_designated for b in residual_fit) and rv < threshold + 1e-9):
            residual_boxes_for_lcl = residual_fit
        else:
            residual_unplaced_boxes = residual_fit
    residual_boxes_for_lcl += leftover_ghosts  # should be empty, but never lose cartons
    if residual_boxes_for_lcl:
        rv = sum(b.volume for b in residual_boxes_for_lcl)
        rw = sum(b.weight for b in residual_boxes_for_lcl)
        lcl_ratio = float(opts.get("lcl_weight_ratio_kg_per_cbm") or settings.lcl_weight_ratio_kg_per_cbm)
        lcl_price = opts.get("lcl_price_per_cbm")
        chargeable, basis = _lcl_chargeable(rv, rw, lcl_ratio)
        density = round(rw / rv, 1) if rv > 0 else None
        lcl_summary = {
            "recommended": True,
            "volume_cbm": round(rv, 4), "weight_kg": round(rw, 3), "carton_count": len(residual_boxes_for_lcl),
            "density_kg_per_cbm": density, "chargeable_cbm": chargeable, "chargeable_basis": basis,
            "lcl_unit_price": lcl_price,
            "estimated_cost": round(chargeable * lcl_price, 2) if lcl_price else None,
            "threshold_cbm": float(plan.lcl_threshold_cbm),
            "message": f"剩余 {rv:.4f} CBM / {rw:,.2f} kg（{len(residual_boxes_for_lcl)} 箱）低于 LCL 阈值 {plan.lcl_threshold_cbm:g} CBM，建议剩余货物走 LCL。",
            "weight_branch": st.get("weight_branch"),
        }
        # group by line
        unit_lcl = "剩余货物低于 LCL 阈值，建议走 LCL（不计入已装柜）"
        for g in _group_boxes_for_unpacked(residual_boxes_for_lcl, "lcl", "lcl_below_threshold", unit_lcl):
            g["message"] = lcl_summary["message"]
            unpacked_groups.append(g)
    if residual_unplaced_boxes:
        msg = f"未装入：共 {len(residual_unplaced_boxes)} 箱 / {sum(b.volume for b in residual_unplaced_boxes):.4f} CBM / {sum(b.weight for b in residual_unplaced_boxes):,.2f} kg（自动追加5次后仍未装完或超出单次模拟柜数），请查看备注并重新推荐或拆票。"
        for g in _group_boxes_for_unpacked(residual_unplaced_boxes, "unpacked", "not_fitted", msg):
            unpacked_groups.append(g)
    # blocked lines (unconfirmed / conflicts / missing dims) are persisted so the Excel export never hides them
    for bl in build.blocked_lines:
        unpacked_groups.append({
            "cargo_line_id": bl.get("cargo_line_id"), "supplier_id": bl.get("supplier_id"),
            "supplier_name": bl.get("supplier_name", ""), "product_name": bl.get("product_name", ""),
            "item_no": bl.get("item_no"), "carton_no": bl.get("carton_no"),
            "category": "blocked", "reason_code": (bl.get("reasons") or [{}])[0].get("code", "blocked"),
            "quantity": max(1, int(bl.get("carton_count") or 0)),
            "message": "未进入3D装柜：" + (bl.get("message") or "货行存在待确认/冲突问题"),
            "dimensions_cm": None, "weight_kg": bl.get("weight_kg"), "volume_cbm": bl.get("volume_cbm"),
            "can_fit_any": False, "is_oversize": False,
        })
    for g in unpacked_groups:
        db.add(UnpackedItem(
            plan_id=plan.id, cargo_line_id=g.get("cargo_line_id"), supplier_id=g.get("supplier_id"),
            category=g.get("category", "unpacked"), reason_code=g.get("reason_code", "unplaced"),
            quantity=int(g.get("quantity") or 1), message=g.get("message") or "",
            supplier_name=g.get("supplier_name") or "", product_name=g.get("product_name") or "",
            item_no=g.get("item_no"), carton_no=g.get("carton_no"),
            dimensions_cm=g.get("dimensions_cm"), weight_kg=g.get("weight_kg"), volume_cbm=g.get("volume_cbm"),
            can_fit_any=bool(g.get("can_fit_any")), is_oversize=bool(g.get("is_oversize")),
        ))

    # ----- finalize plan fields -----
    db.flush()
    new_containers = list(db.scalars(select(PlanContainer).where(PlanContainer.plan_id == plan.id).order_by(PlanContainer.sequence)).all())
    containers_payload = []
    for pc in new_containers:
        containers_payload.append({
            "sequence": pc.sequence, "container_no": pc.container_no, "code": pc.container_code,
            "loaded_volume_cbm": pc.loaded_volume_cbm, "loaded_weight_kg": pc.loaded_weight_kg, "health": pc.health,
        })
    prices = normalize_prices(opts.get("container_prices"))
    lcl_price = opts.get("lcl_price_per_cbm")
    types_by_code = specs_all
    cost_summary = _build_cost(
        strategy, containers_payload, ({"volume_cbm": lcl_summary["volume_cbm"], "weight_kg": lcl_summary["weight_kg"], "chargeable_cbm": lcl_summary["chargeable_cbm"], "chargeable_basis": lcl_summary["chargeable_basis"]} if lcl_summary else None),
        prices, lcl_price, types_by_code, float(opts.get("lcl_weight_ratio_kg_per_cbm") or settings.lcl_weight_ratio_kg_per_cbm),
        currency=str(opts.get("currency") or "USD"),
    ) if (prices or lcl_price) else None
    # recompute weight branch/cost on final residual via lcl_summary (recommendation branch already includes it)
    warnings: list[dict[str, Any]] = list(rec.get("warnings") or [])
    # refresh blocked warning count; hidden no more
    for pc in new_containers:
        if pc.health != "green":
            warnings.append({"code": f"container_{pc.container_no}_{pc.health}", "level": "warning" if pc.health == "yellow" else "error",
                             "message": f"{pc.container_no}（{pc.container_code}）健康度 {pc.health.upper()}：" + "；".join(pc.health_reasons or [])})
    if lcl_summary and lcl_summary.get("weight_branch"):
        warnings.append({"code": "weight_branch", "level": "warning", "message": lcl_summary["weight_branch"]["message"]})
    if auto_appended:
        warnings.append({"code": "auto_append", "level": "warning", "message": f"装柜求解过程中自动追加了 {len(auto_appended)} 个柜（{'、'.join(auto_appended)}）并重新求解，详情见 pack_log。"})
    if any(g.get("category") == "blocked" for g in unpacked_groups):
        warnings.append({"code": "blocked_at_pack", "level": "warning", "message": "存在未确认/冲突的货行，未进入3D装柜，已列入“未装入或LCL货物清单”。"})

    plan.status = "packed"
    plan.selected_strategy = strategy
    plan.lcl_summary = lcl_summary or {"recommended": False, "volume_cbm": 0.0, "weight_kg": 0.0, "carton_count": 0, "message": "全部已确认货物均已装入，无LCL剩余。"}
    plan.pack_log = pack_log
    plan.warnings = warnings
    plan.cost_summary = cost_summary
    plan.packed_at = datetime.now(timezone.utc)
    shipment.status = "packed"
    add_audit(db, "plan.pack", "plan", plan.id, {
        "shipment_id": plan.shipment_id, "strategy": strategy,
        "container_count": len(attempts), "auto_appended": auto_appended,
        "pack_log": pack_log,
        "lcl": {k: v for k, v in (plan.lcl_summary or {}).items() if k in ("recommended", "volume_cbm", "weight_kg", "carton_count")},
    }, actor=actor, ip=ip, user_agent=user_agent)
    db.commit()
    db.refresh(plan)
    return plan


def set_selected_strategy(db: Session, plan: Plan, strategy: str) -> Plan:
    strategy = strategy.upper()
    if strategy not in ("A", "B"):
        raise PlanServiceError("只能选择 A 或 B 方案")
    if strategy not in (plan.recommendation or {}).get("strategies", {}):
        raise PlanServiceError("推荐结果中不存在该方案")
    plan.selected_strategy = strategy
    db.add(plan)
    add_audit(db, "plan.select_strategy", "plan", plan.id, {"strategy": strategy})
    db.commit()
    db.refresh(plan)
    return plan
