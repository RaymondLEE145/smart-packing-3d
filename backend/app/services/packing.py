"""3D container loading engine.

A deterministic extreme-point / corner search with several ordering heuristics:
  * heavy & large first (default)
  * volume descending
  * largest base area descending
  * height descending
  * heavy + tall first
  * stack-friendly order
Every carton is an independent cuboid. Placements always carry x/y/z coordinates from the
container tail (x), left wall (y) and floor (z), an orientation label and a sequence number.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable

EPS = 1e-6

STRATEGY_LABELS = [
    "重货大箱优先（默认）",
    "体积降序",
    "最大底面积优先",
    "高度降序",
    "重货+高度优先",
    "先堆叠友好序",
]


@dataclass
class PackBox:
    uid: str
    line_id: int
    supplier_id: int | None
    supplier_name: str
    product_name: str
    item_no: str
    carton_no: str
    carton_index: int
    length: float
    width: float
    height: float
    weight: float
    stackable: bool = True
    allow_rotate_90: bool = True
    allow_invert: bool = False
    unload_port: str = ""
    source_order: int = 0

    @property
    def volume(self) -> float:
        return self.length * self.width * self.height / 1_000_000.0

    @property
    def footprint(self) -> float:
        return self.length * self.width

    @property
    def max_footprint(self) -> float:
        dims = sorted((self.length, self.width, self.height), reverse=True)
        return dims[0] * dims[1]


@dataclass
class ContainerSpec:
    id: int | None
    code: str
    name: str
    length: float
    width: float
    height: float
    nominal_volume: float
    max_cargo_cbm: float
    max_payload: float
    effective_load_factor: float
    sort_order: int = 0

    @property
    def effective_volume(self) -> float:
        base = min(self.nominal_volume, self.max_cargo_cbm if self.max_cargo_cbm and self.max_cargo_cbm > 0 else self.nominal_volume)
        return round(base * self.effective_load_factor, 4)

    @classmethod
    def from_orm(cls, ct: Any) -> "ContainerSpec":
        return cls(
            id=getattr(ct, "id", None), code=ct.code, name=ct.name,
            length=float(ct.inner_length_cm), width=float(ct.inner_width_cm), height=float(ct.inner_height_cm),
            nominal_volume=float(ct.nominal_volume_cbm), max_cargo_cbm=float(ct.max_cargo_cbm),
            max_payload=float(ct.max_payload_kg), effective_load_factor=float(ct.effective_load_factor),
            sort_order=int(getattr(ct, "sort_order", 0) or 0),
        )


@dataclass
class PackConfig:
    stack_max_layers: int = 8
    min_support_ratio: float = 0.55
    max_attempt_strategies: int = 6

    @classmethod
    def from_options(cls, options: dict[str, Any], defaults: dict[str, Any] | None = None) -> "PackConfig":
        d = defaults or {}
        return cls(
            stack_max_layers=int(options.get("stack_max_layers") or d.get("stack_max_layers") or 8),
            min_support_ratio=float(options.get("min_support_ratio") or d.get("min_support_ratio") or 0.55),
        )


@dataclass
class Placement:
    box: PackBox
    x: float
    y: float
    z: float
    dx: float
    dy: float
    dz: float
    rotation_code: str
    rotation_label: str
    layer_no: int = 1
    stack_confirm: bool = False
    stack_note: str = ""
    notes: str = ""
    zone: str = ""
    local_step_no: int = 0

    @property
    def volume(self) -> float:
        return self.dx * self.dy * self.dz / 1_000_000.0


@dataclass
class ContainerAttempt:
    spec: ContainerSpec
    placements: list[Placement]
    unplaced: list[PackBox]
    strategy_index: int = 0
    strategy_label: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def loaded_volume(self) -> float:
        return round(sum(p.volume for p in self.placements), 4)

    @property
    def loaded_weight(self) -> float:
        return round(sum(p.box.weight for p in self.placements), 3)


# ---------------------------------------------------------------------------
# orientations
# ---------------------------------------------------------------------------
def _orientation_label(dx: float, dy: float, dz: float, l: float, w: float, h: float) -> tuple[str, str]:
    def eq(a: float, b: float) -> bool:
        return abs(a - b) < 1e-6

    if eq(dx, l) and eq(dy, w) and eq(dz, h):
        return "0", "不旋转"
    if eq(dx, w) and eq(dy, l) and eq(dz, h):
        return "90", "水平旋转90°"
    if eq(dx, l) and eq(dy, h) and eq(dz, w):
        return "flip_l", "侧翻90°（原高沿柜宽）"
    if eq(dx, h) and eq(dy, l) and eq(dz, w):
        return "flip_hl", "翻转90°（原高沿柜长）"
    if eq(dx, w) and eq(dy, h) and eq(dz, l):
        return "flip_w", "竖放90°（原长竖立，原高沿柜宽）"
    if eq(dx, h) and eq(dy, w) and eq(dz, l):
        return "flip_hw", "竖放90°（原长竖立，原高沿柜长）"
    return "other", "翻转"


def box_orientations(box: PackBox) -> list[tuple[float, float, float, str, str]]:
    l, w, h = box.length, box.width, box.height
    out: list[tuple[float, float, float, str, str]] = [(l, w, h, "0", "不旋转")]
    if box.allow_rotate_90:
        out.append((w, l, h, "90", "水平旋转90°"))
    if box.allow_invert:
        permutations = [
            (l, h, w), (h, l, w), (w, h, l), (h, w, l),
        ]
        seen = {(round(o[0], 4), round(o[1], 4), round(o[2], 4)) for o in out}
        for dx, dy, dz in permutations:
            key = (round(dx, 4), round(dy, 4), round(dz, 4))
            if key in seen:
                continue
            seen.add(key)
            code, label = _orientation_label(dx, dy, dz, l, w, h)
            out.append((dx, dy, dz, code, label))
    return out


def box_fits_any_container(box: PackBox, specs: Iterable[ContainerSpec]) -> bool:
    for spec in specs:
        if box.weight > spec.max_payload + EPS or box.volume > spec.effective_volume + EPS:
            continue
        for dx, dy, dz, _code, _label in box_orientations(box):
            if dx <= spec.length + EPS and dy <= spec.width + EPS and dz <= spec.height + EPS:
                return True
    return False


def oversize_message(box: PackBox, specs: list[ContainerSpec]) -> str:
    """Explain why a carton cannot fit any container type."""
    all_specs = list(specs)
    if not all_specs:
        return "没有可用的集装箱类型"
    max_w = max(s.width for s in all_specs)
    max_h = max(s.height for s in all_specs)
    max_l = max(s.length for s in all_specs)
    dims = sorted((box.length, box.width, box.height))
    # boxes whose two smallest dimensions cannot fit the largest width/height cross-section
    if dims[1] > max_h + EPS:
        if dims[0] > max_w + EPS:
            return f"单箱尺寸超过内宽{max_w:g}cm/内高{max_h:g}cm无法装入，建议侧装/拆装/特殊柜"
        return f"单箱尺寸超过内宽{max_w:g}cm/内高{max_h:g}cm无法装入，建议侧装/拆装/特殊柜"
    if dims[0] > max_w + EPS:
        return f"单箱尺寸超过内宽{max_w:g}cm无法装入，建议侧装/拆装/特殊柜"
    if dims[2] > max_l + EPS:
        return f"单箱尺寸超过内长{max_l:g}cm无法装入，建议拆装/特殊柜"
    if box.weight > max(s.max_payload for s in all_specs) + EPS:
        return "单箱重量超过所有箱型的最大载重，建议拆装或改用特殊柜"
    if box.volume > max(s.effective_volume for s in all_specs) + EPS:
        return "单箱体积超过所有箱型的有效容积，建议拆装或改用特殊柜"
    return "单箱尺寸或重量无法装入当前任何箱型，建议拆装/特殊柜"


# ---------------------------------------------------------------------------
# sorting and grouping
# ---------------------------------------------------------------------------
def sort_boxes(boxes: list[PackBox], strategy_index: int) -> list[PackBox]:
    s = strategy_index % len(STRATEGY_LABELS)
    if s == 0:  # heavy + big
        key = lambda b: (-b.weight, -b.volume, -b.max_footprint, -b.height, b.source_order)
    elif s == 1:
        key = lambda b: (-b.volume, -b.max_footprint, -b.height, -b.weight, b.source_order)
    elif s == 2:
        key = lambda b: (-b.max_footprint, -b.height, -b.volume, -b.weight, b.source_order)
    elif s == 3:
        key = lambda b: (-b.height, -b.volume, -b.max_footprint, -b.weight, b.source_order)
    elif s == 4:
        key = lambda b: (-b.weight, -b.height, -b.volume, -b.max_footprint, b.source_order)
    else:
        key = lambda b: (0 if b.stackable else 1, -b.weight, -b.volume, -b.max_footprint, b.source_order)
    return sorted(boxes, key=key)


def _supplier_order(boxes: list[PackBox], options: dict[str, Any]) -> list[str]:
    order = [str(s) for s in (options.get("supplier_zone_order") or []) if str(s).strip()]
    present: list[str] = []
    for b in boxes:
        name = b.supplier_name or "未命名供应商"
        if name not in present:
            present.append(name)
    known = [s for s in order if s in present]
    rest = [s for s in present if s not in known]
    return known + rest


def _port_order_for_loading(boxes: list[PackBox], options: dict[str, Any]) -> list[str]:
    """Return port groups in load order from container tail -> door (last unloaded first)."""
    order = [str(p).strip() for p in (options.get("port_order") or []) if str(p).strip()]
    present: list[str] = []
    for b in boxes:
        p = (b.unload_port or "").strip()
        if p and p not in present:
            present.append(p)
    # specified ports that actually exist, in reverse unload order (last unloaded occupies tail)
    specified = [p for p in reversed(order) if p in present]
    rest = [p for p in present if p not in specified]
    result = specified + rest
    if any(not (b.unload_port or "").strip() for b in boxes):
        result.append("")
    return result


def grouping_enabled(options: dict[str, Any]) -> bool:
    return bool(options.get("unload_order") or options.get("supplier_zoning"))


def build_groups(boxes: list[PackBox], options: dict[str, Any]) -> list[tuple[str, str, list[PackBox]]]:
    """Build ordered (key, label, boxes) groups when unloading/supplier zoning is on."""
    if not grouping_enabled(options) or not boxes:
        return []
    ports = _port_order_for_loading(boxes, options) if options.get("unload_order") else [None]
    suppliers = _supplier_order(boxes, options) if options.get("supplier_zoning") else [None]
    out: list[tuple[str, str, list[PackBox]]] = []
    for port in ports:
        for sup in suppliers:
            grp = []
            for b in boxes:
                bp = (b.unload_port or "").strip()
                bs = b.supplier_name or "未命名供应商"
                if port is not None:
                    if port == "":
                        if bp:
                            continue
                    elif bp != port:
                        continue
                if sup is not None and bs != sup:
                    continue
                grp.append(b)
            if not grp:
                continue
            key = f"{port or '未指定卸货港'}|{sup or '*'}"
            label = " / ".join(x for x in [f"{port or '未指定卸货港'}港区", (sup or "")] if x)
            out.append((key, label, grp))
    return out


def grouping_note(options: dict[str, Any], boxes: list[PackBox]) -> str:
    parts: list[str] = []
    if options.get("unload_order"):
        order = [str(p) for p in (options.get("port_order") or []) if str(p).strip()]
        if order:
            parts.append("卸货港顺序：" + " → ".join(order[:8]) + "（先卸港靠柜门，后卸港靠柜尾）")
        else:
            parts.append("卸货港顺序：按识别到的港口分组（未填卸货港的靠柜门）")
    if options.get("supplier_zoning"):
        sups = _supplier_order(boxes, options)
        parts.append("供应商分区：" + " → ".join(sups[:8]) + "（柜尾→柜门）")
    return "；".join(parts)


# ---------------------------------------------------------------------------
# Extreme point search
# ---------------------------------------------------------------------------
def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _point_inside_any(x: float, y: float, z: float, placed: list[Placement]) -> bool:
    """True when the corner point is consumed by a placed carton (including its lower corner).

    A point on a free face/edge remains usable, but the lower corner of an existing carton
    cannot start another carton because it overlaps that carton.
    """
    for p in placed:
        if (p.x - 1e-6 <= x < p.x + p.dx - 1e-6 and
                p.y - 1e-6 <= y < p.y + p.dy - 1e-6 and
                p.z - 1e-6 <= z < p.z + p.dz - 1e-6):
            return True
    return False


def _prune_eps(eps: list[tuple[float, float, float]], spec: ContainerSpec, x_offset: float) -> list[tuple[float, float, float]]:
    uniq: list[tuple[float, float, float]] = []
    seen: set[tuple[float, float, float]] = set()
    for x, y, z in eps:
        if x < x_offset - 1e-6 or x > spec.length + 1e-6 or y < -1e-6 or y > spec.width + 1e-6 or z < -1e-6 or z > spec.height + 1e-6:
            continue
        key = (round(x, 3), round(y, 3), round(z, 3))
        if key not in seen:
            seen.add(key)
            uniq.append((x, y, z))
    # dominated point pruning: p is dominated if another q <= p in all coords and q != p
    uniq.sort(key=lambda p: (p[0], p[1], p[2]))
    kept: list[tuple[float, float, float]] = []
    for p in uniq:
        dominated = False
        for q in kept:
            if q[0] <= p[0] + 1e-6 and q[1] <= p[1] + 1e-6 and q[2] <= p[2] + 1e-6 and q != p:
                dominated = True
                break
        if not dominated:
            kept.append(p)
    return kept


def _support_and_flags(
    placed: list[Placement], x: float, y: float, z: float, dx: float, dy: float, dz: float,
    stackable: bool, cfg: PackConfig,
) -> tuple[bool, int, bool, str]:
    """Check support & stacking rules. Returns (valid, layer, stack_confirm, stack_note)."""
    if z <= 0.01:
        return True, 1, False, ""
    support_area = 0.0
    below: list[Placement] = []
    for p in placed:
        if p.z + p.dz > z + 0.02:
            continue
        ox = _overlap(x, x + dx, p.x, p.x + p.dx)
        oy = _overlap(y, y + dy, p.y, p.y + p.dy)
        if ox <= 1e-6 or oy <= 1e-6:
            continue
        below.append(p)
        if abs(p.z + p.dz - z) <= 0.05:
            support_area += ox * oy
    if support_area < cfg.min_support_ratio * dx * dy - 1e-4:
        return False, 0, False, ""
    layer = (max((p.layer_no for p in below), default=0) or 0) + 1
    confirm = False
    notes: list[str] = []
    if layer > cfg.stack_max_layers:
        confirm = True
        notes.append(f"超过堆码层数上限{cfg.stack_max_layers}层（本箱第{layer}层），需确认堆码强度")
    if any(not p.box.stackable for p in below):
        confirm = True
        notes.append("下方存在不可堆叠箱体，需确认堆码强度")
    return True, layer, confirm, "；".join(notes)


def _pack_slice(
    spec: ContainerSpec, boxes: list[PackBox], x_offset: float, cfg: PackConfig,
    used_vol: float, used_wt: float,
) -> tuple[list[Placement], list[PackBox], float, float, float]:
    """Greedy extreme-point placement of boxes in [x_offset, spec.length]."""
    if x_offset >= spec.length - 1e-6 or not boxes:
        return [], list(boxes), used_vol, used_wt, x_offset
    eps: list[tuple[float, float, float]] = [(x_offset, 0.0, 0.0)]
    placed: list[Placement] = []
    unplaced: list[PackBox] = []
    cur_len = x_offset
    for box in boxes:
        vol = box.volume
        if used_vol + vol > spec.effective_volume + 1e-5 or used_wt + box.weight > spec.max_payload + 1e-5:
            unplaced.append(box)
            continue
        best = None  # (score, Placement)
        for dx, dy, dz, code, label in box_orientations(box):
            if dx > spec.length - x_offset + 1e-6 or dy > spec.width + 1e-6 or dz > spec.height + 1e-6:
                continue
            for (x, y, z) in eps:
                if x + dx > spec.length + 1e-5 or y + dy > spec.width + 1e-5 or z + dz > spec.height + 1e-5:
                    continue
                if x < x_offset - 1e-6:
                    continue
                # collision check
                collision = False
                for p in placed:
                    if (x < p.x + p.dx - 1e-5 and x + dx > p.x + 1e-5 and
                            y < p.y + p.dy - 1e-5 and y + dy > p.y + 1e-5 and
                            z < p.z + p.dz - 1e-5 and z + dz > p.z + 1e-5):
                        collision = True
                        break
                if collision:
                    continue
                valid, layer, confirm, stack_note = _support_and_flags(
                    placed, x, y, z, dx, dy, dz, box.stackable, cfg
                )
                if not valid:
                    continue
                score = (1 if confirm else 0, round(x, 2), round(z, 2), round(y, 2), round(dz, 2), code)
                if best is None or score < best[0]:
                    best = (score, Placement(
                        box=box, x=round(x, 4), y=round(y, 4), z=round(z, 4),
                        dx=dx, dy=dy, dz=dz, rotation_code=code, rotation_label=label,
                        layer_no=layer, stack_confirm=confirm, stack_note=stack_note,
                    ))
        if best is None:
            unplaced.append(box)
            continue
        p = best[1]
        placed.append(p)
        used_vol += vol
        used_wt += box.weight
        cur_len = max(cur_len, p.x + p.dx)
        # Remove extreme points consumed by this new carton (including the point just used).
        eps = [e for e in eps if not _point_inside_any(e[0], e[1], e[2], placed)]
        # Generate new extreme points from this box.
        cand = [
            (p.x + p.dx, p.y, p.z), (p.x, p.y + p.dy, p.z), (p.x, p.y, p.z + p.dz),
            (p.x + p.dx, p.y + p.dy, p.z), (p.x + p.dx, p.y, p.z + p.dz),
            (p.x, p.y + p.dy, p.z + p.dz), (p.x + p.dx, p.y + p.dy, p.z + p.dz),
        ]
        for c in cand:
            if c[0] > spec.length + 1e-6 or c[1] > spec.width + 1e-6 or c[2] > spec.height + 1e-6:
                continue
            if _point_inside_any(c[0], c[1], c[2], placed):
                continue
            eps.append(c)
        if len(eps) > 220:
            eps = _prune_eps(eps, spec, x_offset)
        if not eps:
            # A fully packed tail section leaves no further corner: stop this slice cleanly.
            break
    return placed, unplaced, used_vol, used_wt, cur_len


def _attempt_flat(spec: ContainerSpec, boxes: list[PackBox], options: dict[str, Any], cfg: PackConfig, strategy: int) -> ContainerAttempt:
    ordered = sort_boxes(boxes, strategy)
    placed, unplaced, _uv, _uw, _mx = _pack_slice(spec, ordered, 0.0, cfg, 0.0, 0.0)
    if strategy == 0:
        note = "默认顺序：重货/大箱优先，自柜尾向柜门、自下而上码放"
    elif strategy < len(STRATEGY_LABELS):
        note = f"采用“{STRATEGY_LABELS[strategy]}”策略重排（调整原因：提高装载率或减少堆码确认）"
    else:
        note = "采用多策略启发式重排"
    for p in placed:
        p.notes = note
    return ContainerAttempt(spec, placed, unplaced, strategy, STRATEGY_LABELS[strategy % len(STRATEGY_LABELS)], [note])


def _attempt_grouped(spec: ContainerSpec, boxes: list[PackBox], options: dict[str, Any], cfg: PackConfig, strategy: int) -> ContainerAttempt:
    groups = build_groups(boxes, options)
    cursor = 0.0
    used_vol = 0.0
    used_wt = 0.0
    placements: list[Placement] = []
    unplaced_all: list[PackBox] = []
    summary = grouping_note(options, boxes)
    notes = [summary] if summary else []
    for key, label, grp_boxes in groups:
        ordered = sort_boxes(grp_boxes, strategy)
        placed, unplaced, used_vol, used_wt, new_cursor = _pack_slice(spec, ordered, cursor, cfg, used_vol, used_wt)
        cursor = max(cursor, new_cursor)
        unplaced_all.extend(unplaced)
        zone_note = f"分区约束：{label}（{summary}）；本箱归入 {label}"
        for p in placed:
            p.zone = label
            p.notes = zone_note
        placements.extend(placed)
    return ContainerAttempt(spec, placements, unplaced_all, strategy, STRATEGY_LABELS[strategy % len(STRATEGY_LABELS)], notes)


def attempt_container(spec: ContainerSpec, boxes: list[PackBox], options: dict[str, Any], cfg: PackConfig) -> ContainerAttempt:
    """Best effort of several heuristics for one container."""
    if not boxes:
        return ContainerAttempt(spec, [], [], 0, STRATEGY_LABELS[0], [])
    grouped = grouping_enabled(options)
    best: ContainerAttempt | None = None
    best_key: tuple | None = None
    max_strategies = max(1, min(cfg.max_attempt_strategies, len(STRATEGY_LABELS)))
    for s in range(max_strategies):
        attempt = _attempt_grouped(spec, boxes, options, cfg, s) if grouped else _attempt_flat(spec, boxes, options, cfg, s)
        stack_flags = sum(1 for p in attempt.placements if p.stack_confirm)
        key = (
            len(attempt.placements),
            round(attempt.loaded_volume, 4),
            round(attempt.loaded_weight, 2),
            -stack_flags,
            -s,
        )
        if best_key is None or key > best_key:
            best_key = key
            best = attempt
        # A strategy that places every carton without any stack-strength confirmation
        # is already optimal; no need to run the remaining heuristics.
        if len(attempt.placements) == len(boxes) and stack_flags == 0:
            break
    assert best is not None
    return best


# ---------------------------------------------------------------------------
# metrics, CG, health
# ---------------------------------------------------------------------------
def compute_cg(spec: ContainerSpec, placements: list[Placement]) -> dict[str, Any]:
    total_w = sum(p.box.weight for p in placements)
    if not placements:
        return {
            "x_cm": 0.0, "y_cm": 0.0, "z_cm": 0.0, "total_weight_kg": 0.0,
            "lateral_deviation_pct": 0.0, "longitudinal_position_pct": 0.0, "vertical_position_pct": 0.0,
            "warnings": [], "within_limits": True,
        }
    sw = total_w if total_w > 1e-9 else float(len(placements))
    cx = sum((p.x + p.dx / 2) * (p.box.weight if total_w > 1e-9 else 1.0) for p in placements) / sw
    cy = sum((p.y + p.dy / 2) * (p.box.weight if total_w > 1e-9 else 1.0) for p in placements) / sw
    cz = sum((p.z + p.dz / 2) * (p.box.weight if total_w > 1e-9 else 1.0) for p in placements) / sw
    half_w = spec.width / 2.0
    lateral_pct = abs(cy - half_w) / half_w * 100.0 if half_w else 0.0
    longitudinal_pct = cx / spec.length * 100.0 if spec.length else 0.0
    vertical_pct = cz / spec.height * 100.0 if spec.height else 0.0
    warnings: list[dict[str, Any]] = []
    if lateral_pct > 10.0 + 1e-6:
        warnings.append({
            "code": "cg_lateral", "level": "warning",
            "message": f"整柜重心偏离纵向中心线 {lateral_pct:.1f}%（超过10%），请调整重货左右分布",
        })
    if longitudinal_pct < 40.0 - 1e-6 or longitudinal_pct > 60.0 + 1e-6:
        warnings.append({
            "code": "cg_longitudinal", "level": "warning",
            "message": f"整柜重心纵向位置位于距柜尾 {longitudinal_pct:.1f}% 处（正常范围 40%–60%），请调整前后配重",
        })
    if vertical_pct > 60.0 + 1e-6:
        warnings.append({
            "code": "cg_vertical", "level": "warning",
            "message": f"整柜重心高度位于距底面 {vertical_pct:.1f}% 处（偏高），请确认绑扎与堆码稳定",
        })
    return {
        "x_cm": round(cx, 2), "y_cm": round(cy, 2), "z_cm": round(cz, 2),
        "total_weight_kg": round(total_w, 2),
        "lateral_deviation_pct": round(lateral_pct, 2),
        "longitudinal_position_pct": round(longitudinal_pct, 2),
        "vertical_position_pct": round(vertical_pct, 2),
        "warnings": warnings,
        "within_limits": len(warnings) == 0,
    }


def summarize_attempt(attempt: ContainerAttempt) -> dict[str, Any]:
    spec = attempt.spec
    placed = attempt.placements
    vol = attempt.loaded_volume
    wt = attempt.loaded_weight
    cg = compute_cg(spec, placed)
    vol_util = vol / spec.nominal_volume if spec.nominal_volume else 0.0
    eff_util = vol / spec.effective_volume if spec.effective_volume else 0.0
    wt_util = wt / spec.max_payload if spec.max_payload else 0.0
    stack_confirm_count = sum(1 for p in placed if p.stack_confirm)
    red: list[str] = []
    yellow: list[str] = []
    if vol > spec.effective_volume + 1e-4:
        red.append(f"装入体积 {vol:.3f} CBM 超过有效容积 {spec.effective_volume:.3f} CBM")
    if vol > spec.nominal_volume + 1e-4:
        red.append("装入体积超过公称容积")
    if wt > spec.max_payload + 1e-3:
        red.append(f"装入重量 {wt:.0f}kg 超过最大载重 {spec.max_payload:.0f}kg")
    if not placed:
        red.append("空柜，未装入任何箱体")
    elif vol_util < 0.20 and wt_util < 0.30:
        red.append(f"装载率过低（体积利用率 {vol_util*100:.1f}%，重量利用率 {wt_util*100:.1f}%），请核对箱型或货物数据")
    elif vol_util < 0.35 and wt_util < 0.45:
        yellow.append(f"装载率偏低（体积利用率 {vol_util*100:.1f}%，重量利用率 {wt_util*100:.1f}%）")
    if wt_util > 0.92:
        yellow.append(f"重量利用率 {wt_util*100:.1f}% 接近载重上限，请复核称重")
    if stack_confirm_count:
        yellow.append(f"{stack_confirm_count} 箱需确认堆码强度")
    for w in cg.get("warnings", []):
        yellow.append(w["message"])
    if eff_util > 0.985:
        yellow.append(f"有效容积利用率 {eff_util*100:.1f}%，已接近方案有效容积上限")
    health = "red" if red else ("yellow" if yellow else "green")
    for i, p in enumerate(placed, start=1):
        p.local_step_no = i
    return {
        "spec": spec,
        "loaded_volume_cbm": round(vol, 4),
        "loaded_weight_kg": round(wt, 2),
        "volume_utilization": round(vol_util, 4),
        "effective_utilization": round(eff_util, 4),
        "weight_utilization": round(wt_util, 4),
        "loaded_carton_count": len(placed),
        "stack_confirm_count": stack_confirm_count,
        "cg": cg,
        "health": health,
        "health_reasons": red + yellow,
        "red_reasons": red,
        "yellow_reasons": yellow,
        "notes": attempt.notes,
    }


def pack_targets(specs: list[ContainerSpec], boxes: list[PackBox], options: dict[str, Any], cfg: PackConfig) -> list[ContainerAttempt]:
    remaining = list(boxes)
    attempts: list[ContainerAttempt] = []
    for spec in specs:
        if not remaining:
            break
        att = attempt_container(spec, remaining, options, cfg)
        if not att.placements:
            attempts.append(att)
            continue
        placed_ids = {p.box.uid for p in att.placements}
        remaining = [b for b in remaining if b.uid not in placed_ids]
        attempts.append(att)
    return attempts


def select_containers(specs: list[ContainerSpec], boxes: list[PackBox], options: dict[str, Any], cfg: PackConfig) -> list[PackBox]:
    remaining = list(boxes)
    for spec in specs:
        if not remaining:
            break
        att = attempt_container(spec, remaining, options, cfg)
        placed_ids = {p.box.uid for p in att.placements}
        remaining = [b for b in remaining if b.uid not in placed_ids]
    return remaining
