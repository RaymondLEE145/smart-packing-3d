"""Container recommendation: strict 20GP -> 40GP -> 40HQ rolling logic + Plan B."""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from ..config import settings
from .packing import (
    ContainerAttempt,
    ContainerSpec,
    PackBox,
    PackConfig,
    attempt_container,
    box_fits_any_container,
    build_groups,
    grouping_enabled,
    oversize_message,
    sort_boxes,
    summarize_attempt,
)

ROLLING_ORDER = ["20GP", "40GP", "40HQ"]
LARGE_FIRST_ORDER = ["40HQ", "40GP", "20GP"]
CODE_NAMES = {"20GP": "20尺普柜", "40GP": "40尺普柜", "40HQ": "40尺高柜"}


class RecommendationError(Exception):
    pass


@dataclass
class BoxBuildResult:
    boxes: list[PackBox]
    blocked_lines: list[dict[str, Any]]
    overrides_applied: list[dict[str, Any]]


def _box_sort_key(line: Any) -> int:
    return int(line.id)


def build_boxes(lines: list[Any], overrides: dict[int, int] | None = None) -> BoxBuildResult:
    """Expand confirmed cargo lines into individual cartons.

    Unconfirmed / conflicting / dimension-less lines are excluded and reported in
    ``blocked_lines``. A what-if carton override can substitute for confirmation when
    the line otherwise has complete dimensions.
    """
    from .line_logic import blocking_reasons

    overrides = overrides or {}
    boxes: list[PackBox] = []
    blocked: list[dict[str, Any]] = []
    applied: list[dict[str, Any]] = []
    order = 0
    for line in sorted(lines, key=_box_sort_key):
        reasons = blocking_reasons(line)
        count = int(line.carton_count or 0)
        override = overrides.get(int(line.id))
        if override is not None:
            # A what-if count overrides an unconfirmed/missing count, but not missing dimensions or conflicts.
            hard = [r for r in reasons if r["code"] in {"dimension_missing", "volume_conflict", "weight_conflict"}]
            if override > 0 and not hard:
                count = int(override)
                reasons = []
                applied.append({"cargo_line_id": int(line.id), "original_cartons": int(line.carton_count or 0), "cartons": count})
        if reasons:
            total = override if (override is not None and override > 0) else int(line.carton_count or 0)
            blocked.append({
                "cargo_line_id": int(line.id),
                "supplier_id": line.supplier_id,
                "supplier_name": line.supplier.name if getattr(line, "supplier", None) else "",
                "product_name": line.product_name,
                "item_no": line.item_no,
                "carton_no": line.carton_no,
                "carton_count": total,
                "volume_cbm": line.line_volume_cbm,
                "weight_kg": line.line_weight_kg,
                "reasons": reasons,
                "message": "；".join(r["message"] for r in reasons),
            })
            continue
        if count <= 0:
            continue
        if not (line.length_cm and line.width_cm and line.height_cm):
            blocked.append({
                "cargo_line_id": int(line.id), "supplier_id": line.supplier_id,
                "supplier_name": line.supplier.name if getattr(line, "supplier", None) else "",
                "product_name": line.product_name, "item_no": line.item_no, "carton_no": line.carton_no,
                "carton_count": count, "volume_cbm": line.line_volume_cbm, "weight_kg": line.line_weight_kg,
                "reasons": [{"code": "dimension_missing", "message": "单箱长宽高不完整"}],
                "message": "单箱长宽高不完整",
            })
            continue
        unit_w = float(line.gross_weight_kg or 0.0)
        for i in range(1, count + 1):
            boxes.append(PackBox(
                uid=f"{line.id}:{i}",
                line_id=int(line.id),
                supplier_id=line.supplier_id,
                supplier_name=line.supplier.name if getattr(line, "supplier", None) else f"供应商{line.supplier_id}",
                product_name=line.product_name or "",
                item_no=line.item_no or "",
                carton_no=line.carton_no or "",
                carton_index=i,
                length=float(line.length_cm), width=float(line.width_cm), height=float(line.height_cm),
                weight=unit_w,
                stackable=bool(line.stackable),
                allow_rotate_90=bool(line.allow_rotate_90),
                allow_invert=bool(line.allow_invert),
                unload_port=line.unload_port or "",
                source_order=order,
            ))
            order += 1
    return BoxBuildResult(boxes=boxes, blocked_lines=blocked, overrides_applied=applied)


def normalize_prices(raw: Any) -> dict[str, float]:
    out: dict[str, float] = {}
    if not raw:
        return out
    if isinstance(raw, dict):
        for k, v in raw.items():
            code = str(k).strip().upper()
            if code in ROLLING_ORDER and v is not None:
                try:
                    val = float(v)
                except Exception:
                    continue
                if val > 0:
                    out[code] = val
    return out


def _fmt_cbm(x: float) -> str:
    return f"{x:,.2f} CBM"


def _fmt_kg(x: float) -> str:
    return f"{x:,.0f} kg"


def _container_label(containers: list[dict[str, Any]]) -> str:
    if not containers:
        return "0 个柜"
    counts: dict[str, int] = {}
    for c in containers:
        counts[c["code"]] = counts.get(c["code"], 0) + 1
    return " + ".join(f"{counts[code]}×{code}" for code in ROLLING_ORDER if counts.get(code))


def _lcl_chargeable(volume: float, weight: float, ratio: float) -> tuple[float, str]:
    vol_charge = volume
    wt_charge = weight / ratio if ratio > 0 else 0.0
    if wt_charge > vol_charge:
        basis = f"重量折算 {wt_charge:.2f} CBM > 体积 {volume:.2f} CBM，按重量择大计费"
    else:
        basis = f"体积 {volume:.2f} CBM ≥ 重量折算 {wt_charge:.2f} CBM，按体积计费"
    chargeable = max(vol_charge, wt_charge)
    return max(1.0, round(chargeable, 2)), basis


def _attempt_summary_dict(att: ContainerAttempt, seq: int) -> dict[str, Any]:
    m = summarize_attempt(att)
    spec: ContainerSpec = att.spec
    return {
        "sequence": seq,
        "container_type_id": spec.id,
        "code": spec.code,
        "name": spec.name,
        "container_no": f"C{seq}",
        "inner_length_cm": spec.length,
        "inner_width_cm": spec.width,
        "inner_height_cm": spec.height,
        "nominal_volume_cbm": spec.nominal_volume,
        "effective_volume_cbm": spec.effective_volume,
        "max_payload_kg": spec.max_payload,
        "loaded_volume_cbm": m["loaded_volume_cbm"],
        "loaded_weight_kg": m["loaded_weight_kg"],
        "volume_utilization": m["volume_utilization"],
        "effective_utilization": m["effective_utilization"],
        "weight_utilization": m["weight_utilization"],
        "loaded_carton_count": m["loaded_carton_count"],
        "stack_confirm_count": m["stack_confirm_count"],
        "health": m["health"],
        "health_reasons": m["health_reasons"],
        "cg": m["cg"],
        "strategy_index": att.strategy_index,
        "strategy_label": att.strategy_label,
        "stability": m.get("stability"),
        "notes": m["notes"],
    }


def simulate_strategy(
    strategy_key: str,
    boxes_all: list[PackBox],
    specs_by_code: dict[str, ContainerSpec],
    options: dict[str, Any],
    *,
    lcl_threshold: float,
    lcl_unit_price: float | None,
    prices: dict[str, float],
    lcl_ratio: float = 1000.0,
    heavy_density: float = 500.0,
    weight_close_ratio: float = 0.60,
    max_containers: int = 20,
    weight_close_any_type: bool = True,
) -> dict[str, Any]:
    """Run one deterministic strategy and return a serialisable recommendation result."""
    label = "方案A 小柜优先" if strategy_key == "A" else "方案B 最少箱数/成本优先"
    cfg = PackConfig.from_options(options)
    all_specs = [specs_by_code[c] for c in ROLLING_ORDER if c in specs_by_code]
    for code in ROLLING_ORDER:
        if code not in specs_by_code:
            raise RecommendationError(f"缺少内置箱型 {code}，请检查 ContainerType 基础数据。")

    # cartons that cannot physically fit any container type are excluded before rolling
    fit_boxes: list[PackBox] = []
    unpackable: list[PackBox] = []
    for b in boxes_all:
        if box_fits_any_container(b, all_specs):
            fit_boxes.append(b)
        else:
            unpackable.append(b)

    remaining: list[PackBox] = list(fit_boxes)
    containers: list[dict[str, Any]] = []
    attempts: list[ContainerAttempt] = []
    trace: list[dict[str, Any]] = []
    trace_seq = 0

    def trace_add(action: str, message: str, **extra: Any) -> None:
        nonlocal trace_seq
        trace_seq += 1
        trace.append({"seq": trace_seq, "action": action, "message": message, **extra})

    def remaining_totals() -> tuple[float, float, int]:
        return (
            round(sum(b.volume for b in remaining), 4),
            round(sum(b.weight for b in remaining), 3),
            len(remaining),
        )

    def add_attempt(att: ContainerAttempt, reason: str, locked: bool = False) -> None:
        nonlocal remaining
        if not att.placements:
            return
        placed_ids = {p.box.uid for p in att.placements}
        remaining = [b for b in remaining if b.uid not in placed_ids]
        seq = len(containers) + 1
        info = _attempt_summary_dict(att, seq)
        info["reason"] = reason
        info["locked"] = locked
        containers.append(info)
        attempts.append(att)

    trace_add("start", f"{label}：待装 {len(boxes_all)} 箱，其中 {len(unpackable)} 箱因单箱尺寸/重量超过所有箱型先行列入未装入清单；可参与滚动求解 {len(remaining)} 箱。")

    # Manual what-if locked containers are consumed first (same for A and B).
    locks = options.get("locks") or []
    lock_total = sum(int(l.get("count", 0)) for l in locks)
    if lock_total:
        trace_add("locks", "手动锁定箱型：" + "、".join(f"{int(l.get('count', 0))}×{l.get('code')}" for l in locks if int(l.get("count", 0)) > 0) + "；锁定柜优先装入，剩余货物再按本方案规则滚动。")
    for lock in locks:
        code = str(lock.get("code", "")).upper()
        count = int(lock.get("count", 0) or 0)
        if code not in specs_by_code or count <= 0:
            continue
        for _ in range(count):
            if not remaining:
                trace_add("lock_skip", f"锁定 {code} 未使用：货物已全部装完。")
                break
            rv, rw, rc = remaining_totals()
            # Manual what-if locks are explicit operator overrides: they are always
            # consumed first (even when cargo volume is below the LCL threshold),
            # and the LCL threshold is applied to whatever remains afterwards.
            spec = specs_by_code[code]
            trace_add("lock_try", f"使用锁定柜 {code}（有效容积 {_fmt_cbm(spec.effective_volume)}，载重 {_fmt_kg(spec.max_payload)}）尝试装入当前剩余 {_fmt_cbm(rv)} / {_fmt_kg(rw)}。")
            att = attempt_container(spec, remaining, options, cfg)
            if att.placements:
                add_attempt(att, f"手动锁定 {code}", locked=True)
                nv, nw, nc = remaining_totals()
                trace_add("lock_done", f"锁定 {code} 实际装入 {len(att.placements)} 箱 / {_fmt_cbm(att.loaded_volume)} / {_fmt_kg(att.loaded_weight)}，扣除后剩余 {_fmt_cbm(nv)} / {_fmt_kg(nw)}（{nc} 箱）。", container_no=f"C{len(containers)}")
            else:
                trace_add("lock_fail", f"锁定 {code} 无法装入任何剩余货物（可能受尺寸或载重限制），跳过该锁定柜。")
                break  # further locked containers of same code won't help either
        if not remaining:
            break

    # rolling loop
    guard = 0
    hit_limit = False
    while remaining and guard < max_containers * 3:
        guard += 1
        rv, rw, rc = remaining_totals()
        if rv < lcl_threshold - 1e-9:
            break
        if len(containers) >= max_containers:
            hit_limit = True
            trace_add("max_containers", f"已达到最大模拟柜数 {max_containers}，停止滚动；剩余 {_fmt_cbm(rv)} / {_fmt_kg(rw)}（{rc} 箱）未装入。")
            break
        before_count = len(containers)
        if strategy_key == "A":
            progressed = False
            for code in ROLLING_ORDER:
                spec = specs_by_code[code]
                fits_gate = (rv <= spec.effective_volume + 1e-6 and rw <= spec.max_payload + 1e-6)
                if fits_gate:
                    trace_add("try", f"尝试 {code}：剩余 {_fmt_cbm(rv)} / {_fmt_kg(rw)}（{rc} 箱）≤ 有效容积 {_fmt_cbm(spec.effective_volume)} 且 ≤ 载重 {_fmt_kg(spec.max_payload)}，进行3D试装。")
                    att = attempt_container(spec, remaining, options, cfg)
                    if len(att.placements) == len(remaining):
                        add_attempt(att, "容积/载重门限通过且3D全部装入")
                        trace_add("select", f"选择 1×{code}：3D试装全部装入 {len(att.placements)} 箱 / {_fmt_cbm(att.loaded_volume)} / {_fmt_kg(att.loaded_weight)}。", container_no=f"C{len(containers)}")
                        progressed = True
                        break
                    # volume/weight gate passed but geometry didn't fit all
                    if code == "40HQ":
                        trace_add("partial", f"40HQ 的容积/载重门限通过，但3D约束下仅装入 {len(att.placements)} 箱 / {_fmt_cbm(att.loaded_volume)}，不能装入全部剩余。按规则分配这 1 个 40HQ，扣除实际装入部分后继续从20GP循环。")
                        add_attempt(att, "40HQ容积门限通过但3D未全部装入，按实际装入部分扣除")
                        progressed = bool(att.placements)
                        break
                    trace_add("reject", f"{code} 容积/载重门限通过，但3D试装仅装入 {len(att.placements)}/{len(remaining)} 箱，无法装完全部剩余；升级尝试下一箱型。")
                    continue
                # gate failed
                if code == "40HQ":
                    trace_add("try", f"尝试 {code}：剩余 {_fmt_cbm(rv)} / {_fmt_kg(rw)} 超过 40HQ 的有效容积 {_fmt_cbm(spec.effective_volume)} 或载重 {_fmt_kg(spec.max_payload)}，40HQ 也装不下全部剩余；按规则分配 1 个 40HQ，并按3D实际可装入部分扣除。")
                    att = attempt_container(spec, remaining, options, cfg)
                    if att.placements:
                        add_attempt(att, "40HQ也装不下全部剩余，按实际装入部分扣除")
                        nv, nw, nc = remaining_totals()
                        trace_add("partial", f"1×40HQ 实际装入 {len(att.placements)} 箱 / {_fmt_cbm(att.loaded_volume)} / {_fmt_kg(att.loaded_weight)}；扣除后剩余 {_fmt_cbm(nv)} / {_fmt_kg(nw)}（{nc} 箱），回到循环起点重新从20GP开始尝试。", container_no=f"C{len(containers)}")
                        progressed = True
                    else:
                        trace_add("stop", f"40HQ 也无法再装入任何剩余货物，停止循环；剩余 {_fmt_cbm(rv)} / {_fmt_kg(rw)}（{rc} 箱）列入未装入清单。")
                    break
                trace_add("reject", f"{code} 不满足容积/载重门限：剩余 {_fmt_cbm(rv)} 对比有效容积 {_fmt_cbm(spec.effective_volume)}，剩余 {_fmt_kg(rw)} 对比载重 {_fmt_kg(spec.max_payload)}；尝试下一箱型。")
                continue
            if not progressed and len(containers) == before_count:
                break
        else:
            # Strategy B: fewest containers first, then cost. Prefer a single sufficient container.
            single_candidates: list[tuple[ContainerSpec, ContainerAttempt]] = []
            for code in LARGE_FIRST_ORDER:
                spec = specs_by_code[code]
                if rv <= spec.effective_volume + 1e-6 and rw <= spec.max_payload + 1e-6:
                    att = attempt_container(spec, remaining, options, cfg)
                    if len(att.placements) == len(remaining):
                        single_candidates.append((spec, att))
            if single_candidates:
                if prices:
                    def cost_key(item: tuple[ContainerSpec, ContainerAttempt]):
                        spec, att = item
                        return (prices.get(spec.code, float("inf")), spec.effective_volume)
                    chosen_spec, chosen_att = min(single_candidates, key=cost_key)
                    trace_add("single", f"方案B：比较单柜可装完全部剩余的候选（" + "、".join(f"{s.code}价格={prices.get(s.code, '未填')}" for s, _ in single_candidates) + f"），选择 {chosen_spec.code}。")
                else:
                    chosen_spec, chosen_att = min(single_candidates, key=lambda it: it[0].effective_volume)
                    trace_add("single", f"方案B：以下箱型单柜均可装完全部剩余：{'、'.join(s.code for s, _ in single_candidates)}；按最少箱数（同为1柜）后优先选容积最贴近的 {chosen_spec.code}。")
                add_attempt(chosen_att, "单柜可装完全部剩余，按最少箱数/成本优先选择")
                trace_add("select", f"选择 1×{chosen_spec.code}：3D试装全部装入 {len(chosen_att.placements)} 箱 / {_fmt_cbm(chosen_att.loaded_volume)} / {_fmt_kg(chosen_att.loaded_weight)}。", container_no=f"C{len(containers)}")
                continue
            # no single container holds all remaining: allocate one partial container
            partials: list[tuple[ContainerSpec, ContainerAttempt]] = []
            for code in LARGE_FIRST_ORDER:
                spec = specs_by_code[code]
                att = attempt_container(spec, remaining, options, cfg)
                if att.placements:
                    partials.append((spec, att))
            if not partials:
                trace_add("stop", f"方案B：所有箱型均无法再装入任何剩余货物，停止；剩余 {_fmt_cbm(rv)} / {_fmt_kg(rw)}（{rc} 箱）。")
                break
            all_candidates_priced = bool(prices) and all(prices.get(s.code) for s, _ in partials)
            if all_candidates_priced:
                weighted = [(spec, att, prices.get(spec.code)) for spec, att in partials]
                chosen_spec, chosen_att, chosen_price = min(weighted, key=lambda x: (x[2] / max(x[1].loaded_volume, 1e-6), -x[1].loaded_volume))
                trace_add("partial_choose", f"方案B：无一柜可装完全部剩余，按箱型每CBM单价比较（" + "、".join(f"{s.code}:{prices.get(s.code)}/{max(a.loaded_volume, 1e-6):.2f}CBM" for s, a in partials) + f"），选择 {chosen_spec.code}。")
            else:
                chosen_spec, chosen_att = partials[0]
                missing_prices = [s.code for s, _ in partials if not prices.get(s.code)]
                note = "；部分候选箱型未填包箱价（" + "、".join(missing_prices) + "），不按不完整价格比较" if missing_prices else ""
                trace_add("partial_choose", f"方案B：无一柜可装完全部剩余，按箱数最少优先选最大容积的 {chosen_spec.code} 先装{note}。")
            add_attempt(chosen_att, "方案B按最少箱数/成本优先分配")
            nv, nw, nc = remaining_totals()
            trace_add("partial", f"1×{chosen_spec.code} 实际装入 {len(chosen_att.placements)} 箱 / {_fmt_cbm(chosen_att.loaded_volume)} / {_fmt_kg(chosen_att.loaded_weight)}；扣除后剩余 {_fmt_cbm(nv)} / {_fmt_kg(nw)}（{nc} 箱），继续滚动。", container_no=f"C{len(containers)}")

    # ----- residual analysis -----
    rv, rw, rc = remaining_totals()
    lcl_info: dict[str, Any] | None = None
    unpacked_residual: list[PackBox] = []
    lcl_cartons = 0
    if remaining:
        if rv < lcl_threshold - 1e-9:
            lcl_cartons = rc
            chargeable, basis = _lcl_chargeable(rv, rw, lcl_ratio)
            est_cost = round(chargeable * lcl_unit_price, 2) if lcl_unit_price and lcl_unit_price > 0 else None
            lcl_info = {
                "recommended": True,
                "volume_cbm": round(rv, 4),
                "weight_kg": round(rw, 3),
                "carton_count": rc,
                "carton_uids": [b.uid for b in remaining],
                "density_kg_per_cbm": round(rw / rv, 1) if rv > 0 else None,
                "chargeable_cbm": chargeable,
                "chargeable_basis": basis,
                "lcl_unit_price": lcl_unit_price,
                "estimated_cost": est_cost,
                "message": f"剩余货物 {_fmt_cbm(rv)} / {_fmt_kg(rw)}（{rc} 箱）低于 LCL 阈值 {lcl_threshold:g} CBM，建议剩余货物走 LCL。",
            }
            trace_add("lcl", f"剩余 {_fmt_cbm(rv)} / {_fmt_kg(rw)}（{rc} 箱）低于 LCL 阈值 {lcl_threshold:g} CBM → 输出“建议剩余货物走 LCL”。")
        else:
            unpacked_residual = list(remaining)
            if hit_limit:
                msg = f"达到最大模拟柜数 {max_containers}，仍有 {_fmt_cbm(rv)} / {_fmt_kg(rw)}（{rc} 箱）未装入（不低于 LCL 阈值，需拆分为下一批计划）。"
            else:
                msg = f"剩余 {_fmt_cbm(rv)} / {_fmt_kg(rw)}（{rc} 箱）无法再装入任何箱型（可能受单箱尺寸/重量或箱内排布限制），未装入。"
            trace_add("unplaced", msg)

    # unpackable info grouped by line
    unpackable_groups: dict[int, dict[str, Any]] = {}
    for b in unpackable:
        key = b.line_id
        g = unpackable_groups.setdefault(key, {
            "cargo_line_id": b.line_id, "supplier_id": b.supplier_id, "supplier_name": b.supplier_name,
            "product_name": b.product_name, "item_no": b.item_no, "carton_count": 0,
            "volume_cbm": 0.0, "weight_kg": 0.0, "message": oversize_message(b, all_specs),
            "dimensions_cm": {"length": b.length, "width": b.width, "height": b.height},
        })
        g["carton_count"] += 1
        g["volume_cbm"] += b.volume
        g["weight_kg"] += b.weight
    for g in unpackable_groups.values():
        g["volume_cbm"] = round(g["volume_cbm"], 4)
        g["weight_kg"] = round(g["weight_kg"], 2)

    total_loaded_volume = round(sum(c["loaded_volume_cbm"] for c in containers), 4)
    total_loaded_weight = round(sum(c["loaded_weight_kg"] for c in containers), 3)
    total_loaded_cartons = sum(c["loaded_carton_count"] for c in containers)

    # ----- weight correction branch -----
    weight_branch: dict[str, Any] | None = None
    if lcl_info:
        density = rw / rv if rv > 0 else (float("inf") if rw > 0 else 0.0)
        heavy = density >= heavy_density
        close_types: list[str] = []
        threshold_notes: list[str] = []
        for code in ROLLING_ORDER:
            spec = specs_by_code[code]
            if rw >= weight_close_ratio * spec.max_payload - 1e-6 and rw > 0:
                close_types.append(code)
                threshold_notes.append(f"剩余重量 {_fmt_kg(rw)} 已达 {code} 载重 {_fmt_kg(spec.max_payload)} 的 {rw/spec.max_payload*100:.1f}%（≥{weight_close_ratio*100:.0f}%）")
        if heavy or close_types:
            reasons: list[str] = []
            if heavy:
                reasons.append(f"货物密度 {density:,.1f} kg/CBM ≥ 高密度阈值 {heavy_density:,.0f} kg/CBM")
            reasons.extend(threshold_notes)
            chargeable, basis = _lcl_chargeable(rv, rw, lcl_ratio)
            lcl_est = round(chargeable * lcl_unit_price, 2) if lcl_unit_price and lcl_unit_price > 0 else None
            spec20 = specs_by_code["20GP"]
            fits_volume = rv <= spec20.effective_volume + 1e-6
            fits_weight = rw <= spec20.max_payload + 1e-6
            feasible = fits_volume and fits_weight
            p20 = prices.get("20GP")
            gp_est = round(p20, 2) if p20 else None
            branch_note = (
                "剩余货物虽低于 LCL 阈值，但属于重货或重量接近箱型载重。LCL 通常按体积重择大计费，重货按重量折算后可能比整柜更贵、且不经济；"
                "请同时比较 LCL 估算 与 1×20GP 整柜。"
            )
            if not feasible:
                if not fits_weight:
                    infeasible_note = f"1×20GP 载重 {spec20.max_payload:,.0f} kg 不足（剩余 {rw:,.0f} kg），不能仅用 1×20GP 装完，需 40GP/40HQ 或拆票。"
                else:
                    infeasible_note = f"1×20GP 有效容积 {spec20.effective_volume:.2f} CBM 不足（剩余 {rv:.2f} CBM），需更大箱型或拆票。"
            else:
                infeasible_note = None
            weight_branch = {
                "triggered": True,
                "reasons": reasons,
                "lcl": {
                    "volume_cbm": round(rv, 4), "weight_kg": round(rw, 3),
                    "chargeable_cbm": chargeable, "chargeable_basis": basis,
                    "unit_price": lcl_unit_price, "estimated_cost": lcl_est,
                    "density_kg_per_cbm": round(density, 1) if rv > 0 else None,
                },
                "one_20gp": {
                    "feasible": feasible, "fits_volume": fits_volume, "fits_weight": fits_weight,
                    "effective_volume_cbm": spec20.effective_volume, "max_payload_kg": spec20.max_payload,
                    "price": p20, "estimated_cost": gp_est,
                    "note": infeasible_note or "剩余货物可装入 1×20GP，按包箱价估算。",
                },
                "message": branch_note,
            }
            trace_add("weight_branch", "重量修正分支触发：" + "；".join(reasons) + "。同时给出“LCL 估算”与“1×20GP 整柜”对比。")

    # ----- cost comparison -----
    cost = _build_cost(strategy_key, containers, lcl_info, prices, lcl_unit_price, specs_by_code, lcl_ratio,
                       currency=str(options.get("currency") or "USD")) if (prices or lcl_unit_price) else None

    # remove carton_uids from public lcl info later? keep for pack verification under _lcl_uids
    lcl_public = None
    if lcl_info:
        lcl_public = {k: v for k, v in lcl_info.items() if k != "carton_uids"}
        lcl_public["_carton_uids"] = lcl_info["carton_uids"]

    summary = _build_summary(label, containers, lcl_info, unpackable_groups, unpacked_residual, total_loaded_volume, total_loaded_weight, total_loaded_cartons, lcl_threshold)
    result = {
        "key": strategy_key,
        "label": label,
        "container_count": len(containers),
        "containers": containers,
        "sequence": [{"sequence": c["sequence"], "code": c["code"], "name": c["name"], "locked": c.get("locked", False), "reason": c.get("reason", "")} for c in containers],
        "total_loaded_volume_cbm": total_loaded_volume,
        "total_loaded_weight_kg": total_loaded_weight,
        "loaded_carton_count": total_loaded_cartons,
        "lcl": lcl_public,
        "unpackable": {
            "carton_count": sum(g["carton_count"] for g in unpackable_groups.values()),
            "volume_cbm": round(sum(g["volume_cbm"] for g in unpackable_groups.values()), 4),
            "weight_kg": round(sum(g["weight_kg"] for g in unpackable_groups.values()), 2),
            "items": list(unpackable_groups.values()),
        },
        "residual_unplaced": {
            "carton_count": len(unpacked_residual),
            "volume_cbm": round(sum(b.volume for b in unpacked_residual), 4),
            "weight_kg": round(sum(b.weight for b in unpacked_residual), 2),
            "uids": [b.uid for b in unpacked_residual],
        } if unpacked_residual else None,
        "blocked_lines": [],  # filled by the caller from BoxBuildResult
        "weight_branch": weight_branch,
        "cost": cost,
        "trace": trace,
        "summary": summary,
        "lcl_threshold_cbm": lcl_threshold,
    }
    return result


def _build_cost(
    strategy_key: str, containers: list[dict[str, Any]], lcl_info: dict[str, Any] | None,
    prices: dict[str, float], lcl_unit_price: float | None, specs_by_code: dict[str, ContainerSpec], lcl_ratio: float,
    currency: str = "USD",
) -> dict[str, Any]:
    container_lines: list[dict[str, Any]] = []
    all_priced = True
    unknown: list[str] = []
    for c in containers:
        price = prices.get(c["code"])
        if price is None:
            all_priced = False
            unknown.append(c["code"])
        container_lines.append({"container_no": c["container_no"], "code": c["code"], "price": price, "known": price is not None})
    containers_cost = round(sum(x["price"] for x in container_lines if x["price"] is not None), 2) if all_priced else None
    lcl_cost = None
    if lcl_info and lcl_unit_price and lcl_unit_price > 0:
        lcl_cost = round(lcl_info["chargeable_cbm"] * lcl_unit_price, 2)
    total = None
    if containers_cost is not None and (not lcl_info or lcl_cost is not None):
        total = round(containers_cost + (lcl_cost or 0.0), 2)

    comparison = None
    if lcl_info:
        chargeable = lcl_info["chargeable_cbm"]
        lcl_est = round(chargeable * lcl_unit_price, 2) if lcl_unit_price and lcl_unit_price > 0 else None
        p20 = prices.get("20GP")
        spec20 = specs_by_code["20GP"]
        fits = lcl_info["volume_cbm"] <= spec20.effective_volume + 1e-6 and lcl_info["weight_kg"] <= spec20.max_payload + 1e-6
        cheaper = None
        if lcl_est is not None and p20 is not None and fits:
            if lcl_est < p20:
                cheaper = "LCL"
            elif p20 < lcl_est:
                cheaper = "20GP"
            else:
                cheaper = "same"
        comparison = {
            "lcl_estimate": {
                "chargeable_cbm": chargeable,
                "unit_price": lcl_unit_price,
                "estimated_cost": lcl_est,
                "basis": lcl_info["chargeable_basis"],
                "note": "粗略估算，实际 LCL 还受最低计费、目的港费用、货代报价影响。",
            },
            "one_20gp_estimate": {
                "feasible": fits,
                "price": p20,
                "estimated_cost": round(p20, 2) if p20 is not None else None,
                "note": ("可装下剩余货物" if fits else f"装不下剩余货物：剩余 {lcl_info['volume_cbm']:.2f} CBM / {lcl_info['weight_kg']:,.0f} kg，超过 1×20GP 有效容积 {spec20.effective_volume:.2f} CBM 或载重 {spec20.max_payload:,.0f} kg") if p20 is not None else "未填写 20GP 包箱价，无法对比。",
            },
            "cheaper": cheaper,
            "missing_prices": [x for x in (("LCL" if lcl_est is None else None), ("20GP" if p20 is None else None)) if x],
            "note": "未填写价格时不做金额推断；所有金额均为用户输入单价的粗略估算。" + ("" if fits else " 当前剩余货物装不进 1×20GP，不能直接用 20GP 对比。"),
        }
    return {
        "currency": currency,
        "currency_note": "金额按用户输入单价与所填币种粗略估算，不代表承运人/货代报价。",
        "container_lines": container_lines,
        "containers_cost": containers_cost,
        "lcl_cost": lcl_cost,
        "estimated_total": total,
        "lcl_vs_20gp": comparison,
        "missing_container_prices": sorted(set(unknown)),
    }


def _build_summary(
    label: str, containers: list[dict[str, Any]], lcl_info: dict[str, Any] | None,
    unpackable_groups: dict[int, dict[str, Any]], residual: list[PackBox],
    loaded_vol: float, loaded_wt: float, loaded_cartons: int, threshold: float,
) -> str:
    if not containers and not lcl_info:
        parts = [f"{label}：未能装入任何货物"]
    else:
        parts = [f"{label}：推荐 {_container_label(containers)}，实际装入 {loaded_cartons} 箱 / {loaded_vol:.2f} CBM / {loaded_wt:,.0f} kg"]
    if lcl_info:
        parts.append(lcl_info["message"])
    elif residual:
        parts.append(f"仍有 {len(residual)} 箱未装入（体积不低于 LCL 阈值 {threshold:g} CBM 或受排布约束），请查看未装入清单。")
    else:
        parts.append("全部已确认货物均已装入，无剩余。")
    if unpackable_groups:
        total = sum(g["carton_count"] for g in unpackable_groups.values())
        example = next((g.get("message") for g in unpackable_groups.values() if g.get("message")), "")
        parts.append(f"另有 {total} 箱因单箱尺寸/重量无法装入任何箱型，已列入未装入清单（不静默丢弃）" + (f"，例如：{example}" if example else ""))
    cleaned = [str(p).strip().rstrip("。；; ") for p in parts if str(p).strip()]
    return "；".join(cleaned) + "。"


def make_recommendation(
    boxes_all: list[PackBox],
    container_types: list[Any],
    options: dict[str, Any],
    blocked_lines: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run both Plan A and Plan B and return a combined recommendation payload."""
    specs_by_code: dict[str, ContainerSpec] = {ct.code: ContainerSpec.from_orm(ct) for ct in container_types if getattr(ct, "is_active", True)}
    for code in ROLLING_ORDER:
        if code not in specs_by_code:
            raise RecommendationError(f"缺少箱型 {code} 的基础数据")
    lcl_threshold = float(options["lcl_threshold_cbm"])
    prices = normalize_prices(options.get("container_prices"))
    lcl_unit_price = options.get("lcl_price_per_cbm")
    if lcl_unit_price is not None:
        try:
            lcl_unit_price = float(lcl_unit_price)
        except Exception:
            lcl_unit_price = None
        if lcl_unit_price is not None and lcl_unit_price <= 0:
            lcl_unit_price = None
    locks = options.get("locks") or []
    effective_options = dict(options)
    effective_options["locks"] = locks
    common = dict(
        options=effective_options,
        lcl_threshold=lcl_threshold,
        lcl_unit_price=lcl_unit_price,
        prices=prices,
        lcl_ratio=float(options.get("lcl_weight_ratio_kg_per_cbm") or settings.lcl_weight_ratio_kg_per_cbm),
        heavy_density=float(options.get("heavy_density_kg_per_cbm") or settings.heavy_density_kg_per_cbm),
        weight_close_ratio=float(options.get("weight_close_ratio") or settings.weight_close_ratio),
        max_containers=int(options.get("max_containers") or settings.max_containers_per_plan),
    )
    a = simulate_strategy("A", boxes_all, specs_by_code, **common)
    b = simulate_strategy("B", boxes_all, specs_by_code, **common)
    for res in (a, b):
        res["blocked_lines"] = blocked_lines or []
        res["blocked_carton_count"] = sum(int(x.get("carton_count") or 0) for x in (blocked_lines or []))
        res["blocked_volume_cbm"] = round(sum(float(x.get("volume_cbm") or 0) for x in (blocked_lines or [])), 4)
        res["blocked_weight_kg"] = round(sum(float(x.get("weight_kg") or 0) for x in (blocked_lines or [])), 2)

    def _cost_or_none(res: dict[str, Any]) -> float | None:
        return (res.get("cost") or {}).get("estimated_total")

    comparison = {
        "A": {
            "label": a["label"], "containers": [c["code"] for c in a["containers"]],
            "container_count": a["container_count"], "container_label": _container_label(a["containers"]),
            "lcl_volume_cbm": (a.get("lcl") or {}).get("volume_cbm", 0.0),
            "lcl_weight_kg": (a.get("lcl") or {}).get("weight_kg", 0.0),
            "estimated_total": _cost_or_none(a),
            "loaded_volume_cbm": a["total_loaded_volume_cbm"],
        },
        "B": {
            "label": b["label"], "containers": [c["code"] for c in b["containers"]],
            "container_count": b["container_count"], "container_label": _container_label(b["containers"]),
            "lcl_volume_cbm": (b.get("lcl") or {}).get("volume_cbm", 0.0),
            "lcl_weight_kg": (b.get("lcl") or {}).get("weight_kg", 0.0),
            "estimated_total": _cost_or_none(b),
            "loaded_volume_cbm": b["total_loaded_volume_cbm"],
        },
        "cost_available": bool(prices or lcl_unit_price),
    }
    warnings: list[dict[str, Any]] = []
    if blocked_lines:
        warnings.append({"code": "blocked_lines", "level": "warning", "message": f"有 {len(blocked_lines)} 行货物存在未确认/冲突/尺寸缺失，未进入推荐与3D求解，请先在统一货行中处理。"})
    unpackable = a["unpackable"]
    if unpackable["carton_count"]:
        warnings.append({"code": "unpackable", "level": "error", "message": f"有 {unpackable['carton_count']} 箱单箱尺寸或重量超出所有箱型，未参与装柜，已列入未装入清单。"})
    if a["container_count"] != b["container_count"] or [c["code"] for c in a["containers"]] != [c["code"] for c in b["containers"]]:
        warnings.append({"code": "plan_diff", "level": "info", "message": "方案A与方案B结果不同，请结合 LCL 成本、时效和箱型价格选择后开始装柜。"})
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "strategies": {"A": a, "B": b},
        "comparison": comparison,
        "warnings": warnings,
        "options": effective_options,
        "box_count": len(boxes_all),
        "lcl_threshold_cbm": lcl_threshold,
    }


def strip_internal_plan_data(rec: dict[str, Any]) -> dict[str, Any]:
    """Remove private keys (e.g. _carton_uids) before sending a recommendation to clients."""
    def clean(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: clean(v) for k, v in obj.items() if not str(k).startswith("_")}
        if isinstance(obj, list):
            return [clean(v) for v in obj]
        return obj
    return clean(rec)
