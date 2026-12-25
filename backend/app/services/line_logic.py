from __future__ import annotations

import math
from typing import Any

from ..models import CargoLine

VOLUME_TOL_ABS = 0.01
VOLUME_TOL_REL = 0.02
WEIGHT_TOL_ABS = 0.05
WEIGHT_TOL_REL = 0.02

DIM_FIELDS_LOW = ("length_cm", "width_cm", "height_cm")
DIM_FIELDS = ("length_cm", "width_cm", "height_cm", "dimensions")
TOTAL_FIELDS = ("line_volume_cbm", "line_weight_kg")


def _round(x: float | None, nd: int) -> float | None:
    return round(float(x), nd) if x is not None else None


def _active_warning_codes(warnings: list[dict[str, Any]] | None) -> set[str]:
    return {str(w.get("code")) for w in warnings or []}


def _mk(code: str, message: str, field_name: str | None = None, level: str = "warning") -> dict[str, Any]:
    d = {"code": code, "message": message, "level": level}
    if field_name:
        d["field"] = field_name
    return d


def remove_warnings(line: CargoLine, codes: set[str]) -> list[dict[str, Any]]:
    return [w for w in (line.warnings or []) if w.get("code") not in codes]


def recompute_line(line: CargoLine, low_conf: float = 0.85) -> None:
    """Recompute derived totals, conflicts, low-confidence marks and review state."""
    cartons = int(line.carton_count or 0)
    l, w, h = line.length_cm, line.width_cm, line.height_cm
    unit_vol = None
    if l and w and h and l > 0 and w > 0 and h > 0:
        unit_vol = l * w * h / 1_000_000.0
    derived_volume = round(unit_vol * cartons, 4) if unit_vol and cartons > 0 else (0.0 if unit_vol else None)
    derived_weight = round(float(line.gross_weight_kg) * cartons, 3) if (line.gross_weight_kg is not None and line.gross_weight_kg > 0 and cartons > 0) else (0.0 if line.gross_weight_kg else None)
    line.derived_volume_cbm = derived_volume
    line.derived_weight_kg = derived_weight

    dv = line.declared_volume_cbm if line.declared_volume_cbm and line.declared_volume_cbm > 0 else None
    dw = line.declared_weight_kg if line.declared_weight_kg and line.declared_weight_kg > 0 else None

    # volume
    if line.volume_basis == "declared":
        if dv is None:
            line.volume_basis = "auto"
        else:
            line.volume_source = "declared"
            line.volume_conflict = False
            line.line_volume_cbm = round(dv, 4)
    elif line.volume_basis == "derived":
        if derived_volume is None:
            line.volume_basis = "auto"
        else:
            line.volume_source = "derived"
            line.volume_conflict = False
            line.line_volume_cbm = derived_volume
    if line.volume_basis == "auto":
        if dv is not None and derived_volume is not None:
            if abs(dv - derived_volume) > max(VOLUME_TOL_ABS, VOLUME_TOL_REL * max(derived_volume, 1e-6)):
                line.volume_conflict = True
                line.volume_source = "conflict"
                line.line_volume_cbm = round(dv, 4)
            else:
                line.volume_conflict = False
                line.volume_source = "declared"
                line.line_volume_cbm = round(dv, 4)
        elif dv is not None:
            line.volume_conflict = False
            line.volume_source = "declared"
            line.line_volume_cbm = round(dv, 4)
        elif derived_volume is not None:
            line.volume_conflict = False
            line.volume_source = "derived"
            line.line_volume_cbm = derived_volume
        else:
            line.volume_conflict = False
            line.volume_source = "none"
            line.line_volume_cbm = None

    # weight
    if line.weight_basis == "declared":
        if dw is None:
            line.weight_basis = "auto"
        else:
            line.weight_source = "declared"
            line.weight_conflict = False
            line.line_weight_kg = round(dw, 3)
    elif line.weight_basis == "derived":
        if derived_weight is None:
            line.weight_basis = "auto"
        else:
            line.weight_source = "derived"
            line.weight_conflict = False
            line.line_weight_kg = derived_weight
    if line.weight_basis == "auto":
        if dw is not None and derived_weight is not None:
            if abs(dw - derived_weight) > max(WEIGHT_TOL_ABS, WEIGHT_TOL_REL * max(derived_weight, 1e-6)):
                line.weight_conflict = True
                line.weight_source = "conflict"
                line.line_weight_kg = round(dw, 3)
            else:
                line.weight_conflict = False
                line.weight_source = "declared"
                line.line_weight_kg = round(dw, 3)
        elif dw is not None:
            line.weight_conflict = False
            line.weight_source = "declared"
            line.line_weight_kg = round(dw, 3)
        elif derived_weight is not None:
            line.weight_conflict = False
            line.weight_source = "derived"
            line.line_weight_kg = derived_weight
        else:
            line.weight_conflict = False
            line.weight_source = "none"
            line.line_weight_kg = None

    # warnings (remove generated ones, re-add according to current state)
    generated_codes = {
        "volume_conflict", "weight_conflict", "volume_missing", "weight_missing",
        "dimension_missing", "volume_derived", "weight_derived", "carton_missing",
        "carton_unconfirmed", "carton_count_inferred_unconfirmed",
    }
    warnings = remove_warnings(line, generated_codes)
    if line.volume_conflict:
        warnings.append(_mk(
            "volume_conflict",
            f"行总体积冲突：箱单标注 {dv:.4f} CBM，按箱数×单箱尺寸推算 {derived_volume:.4f} CBM。请选择采用标注值或推算值。",
            "line_volume_cbm", "error",
        ))
    elif line.volume_source == "derived":
        warnings.append(_mk("volume_derived", f"箱单未标注行总体积，已按箱数×单箱尺寸推算为 {derived_volume:.4f} CBM。", "line_volume_cbm", "info"))
    if line.volume_source == "none":
        warnings.append(_mk("volume_missing", "缺少行总体积且无法推算，请补齐尺寸或箱数。", "line_volume_cbm"))
    if line.weight_conflict:
        warnings.append(_mk(
            "weight_conflict",
            f"行总重量冲突：箱单标注 {dw:.2f} kg，按箱数×单箱毛重推算 {derived_weight:.2f} kg。请选择采用标注值或推算值。",
            "line_weight_kg", "error",
        ))
    elif line.weight_source == "derived":
        warnings.append(_mk("weight_derived", f"箱单未标注行总重量，已按箱数×单箱毛重推算为 {derived_weight:.2f} kg。", "line_weight_kg", "info"))
    if line.weight_source == "none":
        warnings.append(_mk("weight_missing", "缺少单箱毛重或行总重量，重量统计可能不完整。", "line_weight_kg"))
    if not (l and w and h and l > 0 and w > 0 and h > 0):
        warnings.append(_mk("dimension_missing", "缺少单箱长宽高，确认补齐前无法进入3D装柜。", "dimensions"))
    if cartons <= 0:
        warnings.append(_mk("carton_missing", "箱数必须大于0，补齐并确认前无法进入3D装柜。", "carton_count"))
    elif not line.carton_count_confirmed:
        warnings.append(_mk(
            "carton_unconfirmed",
            ("箱数由总件数/箱数关系推断，待人工确认；" if line.carton_count_inferred else "箱数尚未确认；") + "确认前不进入3D装柜。",
            "carton_count", "warning",
        ))
    line.warnings = warnings

    # low-confidence fields
    low = list(line.low_confidence_fields or [])
    if line.carton_count_confirmed and cartons > 0:
        low = [f for f in low if f != "carton_count"]
    else:
        if "carton_count" not in low:
            low.append("carton_count")
    if l and w and h and l > 0 and w > 0 and h > 0:
        low = [f for f in low if f not in ("length_cm", "width_cm", "height_cm", "dimensions")]
    else:
        for f in ("length_cm", "width_cm", "height_cm"):
            if f not in low:
                low.append(f)
    # fields that were manually corrected are no longer low confidence
    for f in (line.manual_fields or []):
        low = [x for x in low if x != f]
    line.low_confidence_fields = sorted(set(low))

    # confidence summary
    fc = dict(line.field_confidence or {})
    for f in (line.manual_fields or []):
        fc[f] = 1.0
    if line.carton_count_confirmed and cartons > 0:
        fc["carton_count"] = max(0.95, fc.get("carton_count", 0.95))
    line.field_confidence = {k: round(float(v), 3) for k, v in fc.items() if isinstance(v, (int, float))}
    vals = [v for v in line.field_confidence.values() if v is not None]
    if vals:
        line.confidence = round(min(vals), 3)

    line.needs_review = bool(
        line.volume_conflict or line.weight_conflict
        or not line.carton_count_confirmed or cartons <= 0
        or not (l and w and h and l > 0 and w > 0 and h > 0)
        or line.line_volume_cbm is None
        or len(line.low_confidence_fields) > 0
    )


def blocking_reasons(line: CargoLine) -> list[dict[str, str]]:
    """Reasons this line cannot enter 3D packing yet."""
    reasons: list[dict[str, str]] = []
    if int(line.carton_count or 0) <= 0:
        reasons.append({"code": "carton_missing", "message": "箱数缺失或为0，请补录并确认"})
    elif not line.carton_count_confirmed:
        msg = "箱数由总件数推断，待人工确认" if line.carton_count_inferred else "箱数尚未人工确认"
        reasons.append({"code": "carton_unconfirmed", "message": msg})
    if line.volume_conflict:
        reasons.append({"code": "volume_conflict", "message": "行总体积标注值与推算值冲突，尚未选择采用值"})
    if line.weight_conflict:
        reasons.append({"code": "weight_conflict", "message": "行总重量标注值与推算值冲突，尚未选择采用值"})
    l, w, h = line.length_cm, line.width_cm, line.height_cm
    if not (l and w and h and l > 0 and w > 0 and h > 0):
        reasons.append({"code": "dimension_missing", "message": "单箱长宽高缺失或不完整"})
    return reasons


def line_totals_ok(line: CargoLine) -> bool:
    return not blocking_reasons(line)


def fmt_num(value: float | None, digits: int = 2, empty: str = "") -> str:
    if value is None:
        return empty
    return f"{value:,.{digits}f}"
