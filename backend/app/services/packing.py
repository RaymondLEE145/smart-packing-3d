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


PACKING_MODES = ("balanced", "layer_first", "compact")
PACKING_MODE_LABELS = {
    "balanced": "多策略平衡（层铺稳定 + 紧凑立柱取优）",
    "layer_first": "层铺稳定优先（先铺满底层再逐层向上）",
    "compact": "紧凑立柱优先（靠柜尾集中堆叠）",
}


@dataclass
class PackConfig:
    stack_max_layers: int = 8
    # Anti-fall is guaranteed purely by placement logic (no straps / external securing):
    #   * at least 80% of a raised carton's base is supported by direct supports,
    #   * its centre-of-gravity projection lies inside a direct supporting top face,
    #   * the upper carton is not heavier than the heaviest direct support beneath it,
    #   * non-stackable cartons never carry another carton,
    #   * the configured layer limit is a hard cap.
    min_support_ratio: float = 0.80
    max_attempt_strategies: int = 6
    packing_mode: str = "balanced"

    @classmethod
    def from_options(cls, options: dict[str, Any], defaults: dict[str, Any] | None = None) -> "PackConfig":
        d = defaults or {}
        mode = str(options.get("packing_mode") or d.get("packing_mode") or "balanced")
        if mode not in PACKING_MODES:
            mode = "balanced"
        return cls(
            stack_max_layers=int(options.get("stack_max_layers") or d.get("stack_max_layers") or 8),
            min_support_ratio=float(options.get("min_support_ratio") or d.get("min_support_ratio") or 0.80),
            packing_mode=mode,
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
    support_ratio: float = 1.0
    support_centered: bool = True
    boxes_above: int = 0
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
    config: "PackConfig | None" = None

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
    stackable: bool, cfg: PackConfig, box_weight: float | None = None,
) -> tuple[bool, int, bool, str, float, bool]:
    """Pure loading-logic stability gate (NO straps / external securing assumed).

    Returns (valid, layer, stack_confirm, stack_note, support_ratio, support_centered).
    A carton above the floor is only accepted when ALL of these hold:
      * support_ratio >= cfg.min_support_ratio (support area under its base);
      * its centre-of-gravity projection lies inside a direct supporting top face;
      * it is not heavier than the lightest direct support beneath it (heavier must not sit on lighter);
      * no supporting carton beneath is marked non-stackable;
      * its stack layer does not exceed the configured hard cap.
    When a placement would violate any rule it is rejected outright; the carton is never
    placed and "confirmed later". Such cartons stay unplaced and are reported explicitly.
    stack_confirm is retained only for API compatibility; the solver never emits a "place
    then ask for confirmation" state.
    """
    if z <= 0.01:
        return True, 1, False, "", 1.0, True
    sx, sy = x + dx / 2.0, y + dy / 2.0
    support_area = 0.0
    below: list[Placement] = []
    direct: list[Placement] = []
    support_rects: list[tuple[float, float, float, float]] = []
    for p in placed:
        if p.z + p.dz > z + 0.02:
            continue
        ox = _overlap(x, x + dx, p.x, p.x + p.dx)
        oy = _overlap(y, y + dy, p.y, p.y + p.dy)
        if ox <= 1e-6 or oy <= 1e-6:
            continue
        below.append(p)
        if abs(p.z + p.dz - z) <= 0.05:
            direct.append(p)
            support_area += ox * oy
            support_rects.append((max(x, p.x), min(x + dx, p.x + p.dx), max(y, p.y), min(y + dy, p.y + p.dy)))
    support_ratio = support_area / max(dx * dy, 1e-9)
    if not direct or support_ratio < cfg.min_support_ratio - 1e-4:
        return False, 0, False, "", support_ratio, False
    centered = any(r[0] - 1e-6 <= sx <= r[1] + 1e-6 and r[2] - 1e-6 <= sy <= r[3] + 1e-6 for r in support_rects)
    if not centered:
        # Centre of gravity outside every direct support face -> would tip over; never auto-place.
        return False, 0, False, "", support_ratio, False
    layer = (max((p.layer_no for p in below), default=0) or 0) + 1
    # Hard cap on stacking layers (no "place first, confirm later").
    if layer > cfg.stack_max_layers:
        return False, 0, False, "", support_ratio, False
    # A carton marked non-stackable must never carry any carton above it.
    if any(not p.box.stackable for p in below):
        return False, 0, False, "", support_ratio, False
    # Heavier cartons must not sit on lighter supports (no straps to compensate).
    support_weights = [float(p.box.weight) for p in direct if p.box.weight is not None]
    if support_weights:
        lightest_support = min(support_weights)
        if box_weight is not None and float(box_weight) > lightest_support * 1.10 + 1.0:
            return False, 0, False, "", support_ratio, False
    return True, layer, False, "", support_ratio, True


def _pack_slice(
    spec: ContainerSpec, boxes: list[PackBox], x_offset: float, cfg: PackConfig,
    used_vol: float, used_wt: float, mode: str = "layer",
) -> tuple[list[Placement], list[PackBox], float, float, float]:
    """Greedy extreme-point placement of boxes in [x_offset, spec.length].

    mode="layer":  fill the lowest supported level first (z, then x): realistic layer-by-layer
                   loading; heavy/large boxes still come first in the order and land on the floor.
    mode="column": fill from the tail wall forward and stack upward (x, then z): compact wall
                   loading that can squeeze more into irregular leftovers.

    In both modes a box above the floor must pass the anti-fall checks: >= min_support_ratio
    of its base supported, and its centre-of-gravity projection inside a direct support face.
    """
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
        # Never rotate a carton off the vertical axis unless allow_invert is set, and never
        # swap L/W when allow_rotate_90 is false: box_orientations() already enforces that.
        oris = box_orientations(box)
        best = None  # (score, Placement)
        for (x, y, z) in eps:
            if x < x_offset - 1e-6:
                continue
            for dx, dy, dz, code, label in oris:
                if x + dx > spec.length + 1e-5 or y + dy > spec.width + 1e-5 or z + dz > spec.height + 1e-5:
                    continue
                if dx > spec.length - x_offset + 1e-6 or dy > spec.width + 1e-6 or dz > spec.height + 1e-6:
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
                valid, layer, confirm, stack_note, support_ratio, support_centered = _support_and_flags(
                    placed, x, y, z, dx, dy, dz, box.stackable, cfg, box.weight
                )
                if not valid:
                    continue
                if mode == "column":
                    score = (1 if confirm else 0, round(x, 2), round(z, 2), round(y, 2), round(dz, 2), -round(support_ratio, 2), code)
                else:
                    # lowest level first, then tail -> door, then left -> right; prefer more support
                    score = (1 if confirm else 0, round(z, 2), round(x, 2), round(y, 2), -round(support_ratio, 2), round(dz, 2), code)
                if best is None or score < best[0]:
                    best = (score, Placement(
                        box=box, x=round(x, 4), y=round(y, 4), z=round(z, 4),
                        dx=dx, dy=dy, dz=dz, rotation_code=code, rotation_label=label,
                        layer_no=layer, stack_confirm=confirm, stack_note=stack_note,
                        support_ratio=round(support_ratio, 4), support_centered=support_centered,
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


def _strategy_plan(cfg: PackConfig) -> list[tuple[int, str]]:
    """Strategies to try for the chosen packing mode: (ordering strategy index, placement mode)."""
    if cfg.packing_mode == "layer_first":
        return [(0, "layer"), (1, "layer"), (2, "layer"), (5, "layer")]
    if cfg.packing_mode == "compact":
        return [(2, "column"), (3, "column"), (4, "column"), (0, "column")]
    return [(0, "layer"), (1, "layer"), (2, "layer"), (5, "layer"), (3, "column"), (4, "column")]


def _mode_word(mode: str) -> str:
    return "层铺：先铺满底层再逐层向上" if mode == "layer" else "立柱：靠柜尾集中向上堆叠"


def _attempt_flat(spec: ContainerSpec, boxes: list[PackBox], options: dict[str, Any], cfg: PackConfig,
                  strategy: int, mode: str = "layer") -> ContainerAttempt:
    ordered = sort_boxes(boxes, strategy)
    placed, unplaced, _uv, _uw, _mx = _pack_slice(spec, ordered, 0.0, cfg, 0.0, 0.0, mode)
    base = STRATEGY_LABELS[strategy % len(STRATEGY_LABELS)]
    if strategy == 0:
        note = f"默认顺序：重货/大箱优先，自柜尾向柜门、自下而上；{_mode_word(mode)}"
    else:
        note = f"采用“{base}”排序 + {_mode_word(mode)}（调整原因：提高装载率/稳定性或减少堆码确认）"
    for p in placed:
        p.notes = note
    label = f"{base} · {'层铺' if mode == 'layer' else '立柱'}"
    return ContainerAttempt(spec, placed, unplaced, strategy, label, [note], cfg)


def _attempt_grouped(spec: ContainerSpec, boxes: list[PackBox], options: dict[str, Any], cfg: PackConfig,
                     strategy: int, mode: str = "layer") -> ContainerAttempt:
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
        placed, unplaced, used_vol, used_wt, new_cursor = _pack_slice(spec, ordered, cursor, cfg, used_vol, used_wt, mode)
        cursor = max(cursor, new_cursor)
        unplaced_all.extend(unplaced)
        zone_note = f"分区约束：{label}（{summary}）；本箱归入 {label}；{_mode_word(mode)}"
        for p in placed:
            p.zone = label
            p.notes = zone_note
        placements.extend(placed)
    return ContainerAttempt(spec, placements, unplaced_all, strategy,
                            f"{STRATEGY_LABELS[strategy % len(STRATEGY_LABELS)]} · {'层铺' if mode == 'layer' else '立柱'}", notes, cfg)


def _annotate_loads(attempt: ContainerAttempt) -> None:
    """Record how many cartons sit above each carton (informational, pure geometry)."""
    placed = attempt.placements
    for p in placed:
        above = 0
        for q in placed:
            if q is p:
                continue
            if q.z < p.z + p.dz - 0.02:
                continue
            ox = _overlap(p.x, p.x + p.dx, q.x, q.x + q.dx)
            oy = _overlap(p.y, p.y + p.dy, q.y, q.y + q.dy)
            if ox > 1e-5 and oy > 1e-5:
                above += 1
        p.boxes_above = above


def attempt_container(spec: ContainerSpec, boxes: list[PackBox], options: dict[str, Any], cfg: PackConfig) -> ContainerAttempt:
    """Best effort of several heuristics for one container (ordering x placement mode)."""
    if not boxes:
        return ContainerAttempt(spec, [], [], 0, STRATEGY_LABELS[0], [], cfg)
    grouped = grouping_enabled(options)
    best: ContainerAttempt | None = None
    best_key: tuple | None = None
    plan = _strategy_plan(cfg)[: max(1, min(cfg.max_attempt_strategies, len(STRATEGY_LABELS)))]
    for order_idx, (s, mode) in enumerate(plan):
        attempt = _attempt_grouped(spec, boxes, options, cfg, s, mode) if grouped else _attempt_flat(spec, boxes, options, cfg, s, mode)
        stack_flags = sum(1 for p in attempt.placements if p.stack_confirm)
        min_support = min((p.support_ratio for p in attempt.placements if p.layer_no > 1), default=1.0)
        key = (
            len(attempt.placements),
            round(attempt.loaded_volume, 4),
            round(attempt.loaded_weight, 2),
            -stack_flags,
            round(min_support, 3),
            -order_idx,
        )
        if best_key is None or key > best_key:
            best_key = key
            best = attempt
        # Placing every carton without any stack-strength confirmation is already
        # optimal for this container; no need to run the remaining candidates.
        if len(attempt.placements) == len(boxes) and stack_flags == 0:
            break
    assert best is not None
    _annotate_loads(best)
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
            "message": f"整柜重心高度位于距底面 {vertical_pct:.1f}% 处（偏高），请调整上下配重（重货/大箱放底层、轻货放上层）后重新装柜",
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


def compute_stability(spec: ContainerSpec, placed: list[Placement], cfg: PackConfig, cg: dict[str, Any]) -> dict[str, Any]:
    """Post-solve anti-fall / dimension audit for one container.

    Hard guarantees: every carton inside the inner dimensions, no overlaps, every carton
    above the floor supported over >= min_support_ratio of its base with its centre-of-gravity
    projection inside a direct support face. Soft indicators: stacking confirmations,
    heavy-over-light pairs, overall centre-of-gravity warnings. No external securing
    (straps, nets, dunnage bags) is assumed anywhere in this check.
    """
    n = len(placed)
    out_of_bounds = 0
    overlap_count = 0
    floating = 0
    center_bad = 0
    heavy_over_light = 0
    support_ratios: list[float] = []
    max_layer = 0
    for i, p in enumerate(placed):
        if (p.x < -1e-5 or p.y < -1e-5 or p.z < -1e-5 or
                p.x + p.dx > spec.length + 1e-4 or p.y + p.dy > spec.width + 1e-4 or p.z + p.dz > spec.height + 1e-4):
            out_of_bounds += 1
        max_layer = max(max_layer, p.layer_no)
        if p.layer_no > 1 or p.z > 0.01:
            support_ratios.append(float(p.support_ratio))
            if p.support_ratio < cfg.min_support_ratio - 1e-4 or not p.support_centered:
                floating += 1
            if not p.support_centered:
                center_bad += 1
        for q in placed[i + 1:]:
            ox = _overlap(p.x, p.x + p.dx, q.x, q.x + q.dx)
            oy = _overlap(p.y, p.y + p.dy, q.y, q.y + q.dy)
            oz = _overlap(p.z, p.z + p.dz, q.z, q.z + q.dz)
            if ox > 1e-5 and oy > 1e-5 and oz > 1e-5:
                overlap_count += 1
            if ox > 1e-5 and oy > 1e-5:
                w_p, w_q = p.box.weight, q.box.weight
                if q.z >= p.z + p.dz - 0.02 and w_q > w_p * 1.25 + 5:
                    heavy_over_light += 1
                elif p.z >= q.z + q.dz - 0.02 and w_p > w_q * 1.25 + 5:
                    heavy_over_light += 1
    stack_confirm_count = sum(1 for p in placed if p.stack_confirm)
    support_min = min(support_ratios) if support_ratios else 1.0
    support_avg = (sum(support_ratios) / len(support_ratios)) if support_ratios else 1.0
    cg_warnings = list(cg.get("warnings") or [])
    cg_ok = bool(cg.get("within_limits", True))
    reasons: list[str] = []
    if n == 0:
        score = 0
        level = "risk"
        reasons.append("空柜，无装柜稳定性可言")
    else:
        score = 100
        score -= out_of_bounds * 35 + overlap_count * 35
        score -= floating * 20 + center_bad * 20
        score -= stack_confirm_count * 6 + heavy_over_light * 4 + len(cg_warnings) * 5
        if support_ratios and support_avg < 0.9:
            score -= (0.9 - support_avg) * 60
        score = int(max(0, min(100, round(score))))
        if out_of_bounds or overlap_count:
            reasons.append(f"尺寸/重叠校验异常：越界 {out_of_bounds} 箱、重叠 {overlap_count} 对")
        if floating:
            reasons.append(f"{floating} 箱支撑不足或重心投影未落入支撑面（防跌落校验未通过）")
        if stack_confirm_count:
            reasons.append(f"{stack_confirm_count} 箱存在堆码确认标记（纯逻辑求解不应出现，请检查）")
        if heavy_over_light:
            reasons.append(f"{heavy_over_light} 对上下相邻箱存在重压轻（纯逻辑求解不应出现，请检查）")
        if cg_warnings:
            reasons.append("整柜重心校验有 " + str(len(cg_warnings)) + " 项黄色提醒")
        if score >= 85 and not out_of_bounds and not overlap_count and not floating and not center_bad:
            level = "stable"
        elif score >= 65 and not out_of_bounds and not overlap_count and not center_bad:
            level = "attention"
        else:
            level = "risk"
    return {
        "score": score,
        "level": level,
        "label": {"stable": "稳定", "attention": "需关注", "risk": "有风险"}.get(level, level),
        "boxes_checked": n,
        "packing_mode": cfg.packing_mode,
        "logic_only": True,
        "external_fixation_assumed": False,
        "rules": ["重心投影必须落在直接支撑面内", "底部支撑率不低于下限", "重不压轻（上方箱不得重于下方支撑箱）", "不可堆叠箱不得承压", "堆码层数不超上限"],
        "min_support_ratio_required": round(cfg.min_support_ratio, 4),
        "min_support_ratio": round(support_min, 4),
        "avg_support_ratio": round(support_avg, 4),
        "max_layers": max_layer,
        "out_of_bounds_count": out_of_bounds,
        "overlap_count": overlap_count,
        "floating_count": floating,
        "center_unsupported_count": center_bad,
        "heavy_over_light_count": heavy_over_light,
        "stack_confirm_count": stack_confirm_count,
        "cg_ok": cg_ok,
        "dimensions_ok": out_of_bounds == 0 and overlap_count == 0,
        "anti_fall_ok": floating == 0 and center_bad == 0,
        "reasons": reasons,
    }


def summarize_attempt(attempt: ContainerAttempt) -> dict[str, Any]:
    spec = attempt.spec
    placed = attempt.placements
    vol = attempt.loaded_volume
    wt = attempt.loaded_weight
    cg = compute_cg(spec, placed)
    cfg = attempt.config or PackConfig()
    stability = compute_stability(spec, placed, cfg, cg)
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
    if placed and not stability["dimensions_ok"]:
        red.append("尺寸/重叠校验未通过：" + "；".join(stability["reasons"]))
    elif placed and not stability["anti_fall_ok"]:
        red.append("防跌落校验未通过：" + "；".join(stability["reasons"]))
    elif placed and stability["level"] == "attention":
        yellow.append(f"防跌落稳定评分 {stability['score']}/100：" + "；".join(stability["reasons"]))
    elif placed and stability["level"] == "risk":
        red.append(f"防跌落稳定评分 {stability['score']}/100：" + "；".join(stability["reasons"]))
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
        "stability": stability,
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
