"""Multi-format supplier packing-list parsing.

The parser turns heterogeneous spreadsheets / PDFs / images into canonical cargo lines.
It never guesses silently: inferred carton counts, conflicting totals and low confidence
OCR cells are returned with explicit warnings.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from ..config import settings

try:  # PyMuPDF >= 1.24 exposes both names
    import fitz  # type: ignore
except Exception:  # pragma: no cover
    fitz = None  # type: ignore


class ParseError(Exception):
    """A user-readable parsing failure."""


FIELD_LABELS: dict[str, str] = {
    "product_name": "产品名称",
    "item_no": "货号/型号",
    "pcs_per_carton": "每箱件数",
    "carton_count": "箱数",
    "total_pcs": "总件数",
    "dimensions": "单箱尺寸(长×宽×高)",
    "length_cm": "单箱长",
    "width_cm": "单箱宽",
    "height_cm": "单箱高",
    "gross_weight_kg": "单箱毛重",
    "line_volume_cbm": "行总体积",
    "line_weight_kg": "行总重量",
    "stackable": "是否可堆叠",
    "allow_rotate_90": "是否允许水平旋转90°",
    "allow_invert": "是否可倒置",
    "unload_port": "卸货港",
    "carton_no": "箱号",
}

DIM_FIELDS = ("dimensions", "length_cm", "width_cm", "height_cm")
METRIC_FIELDS = {
    "pcs_per_carton",
    "carton_count",
    "total_pcs",
    "dimensions",
    "length_cm",
    "width_cm",
    "height_cm",
    "gross_weight_kg",
    "line_volume_cbm",
    "line_weight_kg",
}

# Raw aliases. Values are checked in order (template aliases are checked before defaults).
DEFAULT_ALIASES: dict[str, list[str]] = {
    "product_name": [
        "产品名称", "品名", "货名", "货物名称", "商品名称", "产品", "货物描述", "货描", "中英文品名",
        "Product Name", "Product Description", "Description of Goods", "Description", "Commodity", "Goods Description",
        "Item Description", "Product", "Goods", "Particulars",
    ],
    "item_no": [
        "货号", "型号", "款号", "产品型号", "产品货号", "货物型号", "编号", "物料号", "SKU", "SKU No", "SKU#", "货号/型号",
        "Item No", "Item Code", "Item #", "Model", "Model No", "Art No", "Product Code", "Product No", "Part No",
        "Style No", "Code",
    ],
    "pcs_per_carton": [
        "每箱件数", "每箱数量", "每箱只数", "装箱数", "装箱量", "每箱装数", "每箱装箱数", "每箱PCS", "单箱数量",
        "PCS/CTN", "PCS/CTN.", "QTY/CTN", "QTY/CTN.", "Pcs per Carton", "Pieces per Carton", "Qty per Carton",
        "Quantity per Carton", "Units per Carton", "Packing Qty", "Packing Quantity", "Pcs/Ctn",
    ],
    "carton_count": [
        "箱数", "总箱数", "箱数合计", "外箱数", "箱量", "箱数CTNS", "总箱",
        "Cartons", "Carton", "CTNS", "CTN", "Ctn Qty", "Carton Qty", "Carton Quantity", "Total Cartons",
        "No. of Cartons", "No of Cartons", "Total CTNS", "Qty/CTN", "PKGS", "Packages", "Package Count",
    ],
    "total_pcs": [
        "总件数", "总数量", "合计数量", "数量合计", "总只数", "总PCS", "数量",
        "Total Pcs", "Total Pieces", "Total Qty", "Total Quantity", "Total Units", "Quantity", "Qty", "Pieces",
    ],
    "dimensions": [
        "单箱尺寸", "外箱尺寸", "箱规", "箱体尺寸", "单箱规格", "产品尺寸", "外包装尺寸", "尺寸", "长宽高",
        "Carton Size", "Carton Dimensions", "Carton Dim", "Dimensions", "Dimension", "Measurement", "Meas.",
        "Size", "L*W*H", "LxWxH", "L×W×H", "LWH", "长*宽*高", "长x宽x高", "长×宽×高",
    ],
    "measure_unit": [
        "单位", "尺寸单位", "长度单位", "计量单位", "包装单位", "规格单位", "尺寸单位说明",
        "Dimension Unit", "Size Unit", "Unit of Measure", "Measurement Unit", "UOM", "U/M",
    ],
    "length_cm": ["单箱长", "箱长", "长度", "长", "Length", "Length (cm)", "L", "L(cm)"],
    "width_cm": ["单箱宽", "箱宽", "宽度", "宽", "Width", "Width (cm)", "W", "W(cm)"],
    "height_cm": ["单箱高", "箱高", "高度", "高", "Height", "Height (cm)", "H", "H(cm)"],
    "gross_weight_kg": [
        "单箱毛重", "每箱毛重", "单箱重量", "每箱重量", "毛重", "单箱重", "毛重KG/箱",
        "Gross Weight", "Gross Weight (kg)", "Gross Wt", "G.W.", "G.W", "GW", "G/W", "Weight", "Unit Weight",
        "Weight/CTN", "KGS/CTN", "Net Weight", "Weight (kg)", "毛重(kg)",
    ],
    "line_volume_cbm": [
        "行总体积", "总体积", "总计体积", "体积合计", "体积", "材积", "总材积", "总体积CBM",
        "Total Volume", "Total CBM", "Volume", "CBM", "Total Measurement", "Total Meas", "Total Cuft",
    ],
    "line_weight_kg": [
        "行总重量", "总重量", "总计重量", "总毛重", "重量合计", "总重", "合计毛重",
        "Total Weight", "Total G.W.", "Total Gross Weight", "Total G.W", "Total GW", "Gross Weight Total",
        "Total KGS", "TOTAL WEIGHT (KG)",
    ],
    "stackable": ["可堆叠", "可堆码", "可叠放", "是否可堆叠", "堆码", "堆叠", "Stackable", "Can Stack"],
    "allow_rotate_90": [
        "允许旋转", "可旋转", "是否可旋转", "允许旋转90度", "允许水平旋转", "允许水平旋转90度", "允许水平旋转90°", "可横放", "旋转",
        "Allow Rotate", "Rotatable", "Can Rotate",
    ],
    "allow_invert": ["可倒置", "是否可倒置", "允许倒置", "可翻转", "Allow Invert", "Can Invert", "Invertible"],
    "unload_port": [
        "卸货港", "目的港", "目的口岸", "卸货口岸", "港口", "Port of Discharge", "Destination", "Destination Port",
        "POD", "Unload Port", "Port",
    ],
    "carton_no": [
        "箱号", "箱号范围", "箱号区间", "箱唛", "唛头", "箱号/唛头", "Carton No", "Carton No.", "CTN No", "CTN No.",
        "Carton Number", "Carton Range", "Marks", "Shipping Marks", "Mark No", "Case No", "箱号CTN NO",
    ],
}

LENGTH_UNITS = {
    "mm": 0.1, "毫米": 0.1,
    "cm": 1.0, "厘米": 1.0, "公分": 1.0,
    "m": 100.0, "米": 100.0, "meter": 100.0, "meters": 100.0,
    "inch": 2.54, "inches": 2.54, "in": 2.54, "英寸": 2.54, '"': 2.54,
    "ft": 30.48, "feet": 30.48, "foot": 30.48, "英尺": 30.48,
}
WEIGHT_UNITS = {
    "kg": 1.0, "kgs": 1.0, "公斤": 1.0, "千克": 1.0,
    "g": 0.001, "gram": 0.001, "grams": 0.001, "克": 0.001,
    "lb": 0.45359237, "lbs": 0.45359237, "pound": 0.45359237, "pounds": 0.45359237, "磅": 0.45359237,
    "t": 1000.0, "ton": 1000.0, "tons": 1000.0, "吨": 1000.0,
}
VOLUME_UNITS = {
    "cbm": 1.0, "m3": 1.0, "m³": 1.0, "立方米": 1.0, "方": 1.0, "cubicmeter": 1.0, "cubicmeters": 1.0,
    "l": 0.001, "liter": 0.001, "liters": 0.001, "升": 0.001,
    "cuft": 0.0283168466, "ft3": 0.0283168466, "cbf": 0.0283168466, "立方英尺": 0.0283168466,
}

UNIT_SUFFIXES = sorted(
    set(list(LENGTH_UNITS) + list(WEIGHT_UNITS) + list(VOLUME_UNITS) + ["pcs", "pc", "ctn", "ctns", "set", "sets", "unit", "units", "%"]),
    key=len, reverse=True,
)


def clean_header(value: Any) -> str:
    if value is None:
        return ""
    s = unicodedata.normalize("NFKC", str(value)).strip().lower()
    s = s.replace("（", "(").replace("）", ")").replace("／", "/").replace("×", "x").replace("✕", "x").replace("＊", "*")
    # keep letters, numbers, CJK and a few separators
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff%]+", "", s)
    return s


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    return unicodedata.normalize("NFKC", str(value)).strip()


def _strip_unit_suffix(norm: str) -> str:
    for u in UNIT_SUFFIXES:
        if norm.endswith(u) and len(norm) > len(u):
            return norm[: -len(u)]
    return norm


def detect_unit_explicit(header: Any, kind: str) -> tuple[float, bool]:
    """Detect a unit declared in text for one kind.

    Returns (factor-to-default-unit, was_a_unit_explicitly_found). A not-found result
    returns (1.0, False) so callers can distinguish "header says cm" from "no unit stated"
    and apply table-level captions / defaults with the right precedence.
    """
    s = unicodedata.normalize("NFKC", str(header or "")).lower()
    table = {"length": LENGTH_UNITS, "weight": WEIGHT_UNITS, "volume": VOLUME_UNITS}.get(kind, {})
    if not table:
        return 1.0, False
    # Find unit tokens as standalone words or inside parentheses / after slash.
    candidates = re.findall(r"[a-z]+|[\u4e00-\u9fff]+|[³\"]", s)
    # "in" is both the inch abbreviation and an extremely common English preposition
    # ("dimensions in mm"). Only accept it as inches when it is written like a unit
    # (after a digit or inside parentheses/brackets), never in prose.
    in_inch_form = bool(re.search(r"(?:\(|\[|\d)\s*in(?:\s*[)\]]|\b)", s))
    for token in sorted(set(candidates), key=len, reverse=True):
        if token == "in" and not in_inch_form:
            continue
        if token in table:
            return table[token], True
    # Chinese suffix without separators e.g. 毫米/厘米
    for token in sorted(table, key=len, reverse=True):
        if token and token in s and any("\u4e00" <= ch <= "\u9fff" for ch in token):
            return table[token], True
    return 1.0, False


def detect_unit(header: Any, kind: str) -> float:
    """Detect a unit declared in a column header; default is cm / kg / CBM."""
    return detect_unit_explicit(header, kind)[0]


def build_alias_index(mappings: Iterable[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Build normalized-alias -> canonical field lookups.

    Supplier template mappings take precedence over built-in aliases.
    """
    default_exact: dict[str, str] = {}
    template_exact: dict[str, tuple[str, int | None, str]] = {}
    mapping_info: list[dict[str, Any]] = []
    for m in mappings or []:
        info = {
            "id": m.get("id"),
            "name": m.get("name") or "供应商模板映射",
            "source": m.get("source") or "auto",
            "aliases": m.get("aliases") or {},
        }
        mapping_info.append(info)
    for m in reversed(mapping_info):  # earlier mappings in the list have priority
        for canon, aliases in (m["aliases"] or {}).items():
            if canon not in DEFAULT_ALIASES:
                continue
            aliases = aliases if isinstance(aliases, list) else [aliases]
            for raw in aliases:
                norm = clean_header(raw)
                if norm:
                    template_exact[norm] = (canon, m["id"], m["name"])
    for canon, aliases in DEFAULT_ALIASES.items():
        for raw in aliases:
            norm = clean_header(raw)
            if norm and norm not in default_exact:
                default_exact[norm] = canon
    return {
        "default": default_exact,
        "template": template_exact,
        "mappings": mapping_info,
    }


def match_header(value: Any, index: dict[str, Any]) -> tuple[str | None, int | None, bool]:
    """Return (canonical_field, template_mapping_id, matched_by_template)."""
    norm = clean_header(value)
    if not norm:
        return None, None, False
    if norm in index["template"]:
        canon, mid, _ = index["template"][norm]
        return canon, mid, True
    if norm in index["default"]:
        return index["default"][norm], None, False
    stripped = _strip_unit_suffix(norm)
    if stripped != norm:
        if stripped in index["template"]:
            canon, mid, _ = index["template"][stripped]
            return canon, mid, True
        if stripped in index["default"]:
            return index["default"][stripped], None, False
    # common bilingual variant e.g. "产品名称ProductName" / "箱数CTNS"
    for table, is_t in ((index["template"], True), (index["default"], False)):
        for alias in sorted(table, key=len, reverse=True):
            if len(alias) < 2 or alias.isdigit():
                continue
            if norm.startswith(alias):
                rest = norm[len(alias):]
                if rest == "" or rest in {_strip_unit_suffix(rest)}:
                    # only accept when the remainder is a pure unit / short qualifier
                    if rest in UNIT_SUFFIXES or rest in {"qty", "no", "value", "total", "cm", "mm", "kg", "cbm", "pcs", "ctns"}:
                        hit = table[alias]
                        if is_t:
                            return hit[0], hit[1], True
                        return hit, None, False
    return None, None, False


def _unit_kind_for_field(field_name: str) -> str | None:
    if field_name in ("length_cm", "width_cm", "height_cm", "dimensions"):
        return "length"
    if field_name in ("gross_weight_kg", "line_weight_kg"):
        return "weight"
    if field_name == "line_volume_cbm":
        return "volume"
    return None


def field_unit(field_name: str, raw_header: Any) -> float:
    kind = _unit_kind_for_field(field_name)
    if not kind:
        return 1.0
    return detect_unit_explicit(raw_header, kind)[0]


def field_unit_explicit(field_name: str, raw_header: Any) -> bool:
    kind = _unit_kind_for_field(field_name)
    if not kind:
        return False
    return detect_unit_explicit(raw_header, kind)[1]


# ---------------------------------------------------------------------------
# Cell value parsers
# ---------------------------------------------------------------------------
def to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        if math.isnan(value):
            return ""
        if value.is_integer():
            return str(int(value))
        return format(value, ".8g")
    return str(value).strip()


def parse_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            if math.isnan(float(value)):
                return None
        except Exception:
            return None
        return float(value)
    s = clean_text(value).replace(",", "").replace("，", "").replace(" ", "")
    if not s:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def _numbers_from_text(text: Any) -> list[float]:
    """Extract decimal numbers, handling thousands commas and decimal commas safely.

    "1,200" -> 1200 (thousands comma) while "1,2" -> 1.2 (decimal comma). Inputs with
    thousands separators like "1,200,500x800" are common in supplier sheets.
    """
    s = unicodedata.normalize("NFKC", str(text or "")).replace("，", ",")
    s = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", s)
    s = s.replace(",", ".")
    return [float(x) for x in re.findall(r"\d+(?:\.\d+)?", s)]


def _first_number_from_text(text: Any) -> float | None:
    nums = _numbers_from_text(text)
    return nums[0] if nums else None


def parse_dimensions_with_unit(value: Any, unit_factor: float = 1.0) -> tuple[tuple[float, float, float] | None, bool]:
    """Parse 长×宽×高 into cm.

    A unit written inside the value wins over the header default. Each dimension segment
    may carry its own unit ("1200mm x 80cm x 0.6m"). Returns (dimensions_cm, unit_found)
    where unit_found means a unit was explicitly present in the value. No guessing of
    mm/m from numeric magnitude is performed; that would silently create wrong cargo.
    """
    s = unicodedata.normalize("NFKC", clean_text(value)).lower()
    if not s:
        return None, False
    s = s.replace("×", "x").replace("✕", "x").replace("＊", "*").replace("，", ",")
    global_factor, global_found = detect_unit_explicit(s, "length")
    segments = [seg.strip() for seg in re.split(r"\s*[x*]\s*", s) if seg.strip()]
    numeric_segments: list[tuple[str, float]] = []
    for seg in segments:
        n = _first_number_from_text(seg)
        if n is not None:
            numeric_segments.append((seg, n))
    if len(numeric_segments) >= 3:
        seg_units: list[tuple[float, bool]] = []
        for seg, _n in numeric_segments[:3]:
            seg_units.append(detect_unit_explicit(seg, "length"))
        distinct = {round(f, 6) for f, found in seg_units if found}
        per_seg_factor = next(iter(distinct)) if len(distinct) == 1 else None
        dims: list[float] = []
        found_any = False
        for i, (_seg, n) in enumerate(numeric_segments[:3]):
            f, found = seg_units[i]
            if found:
                found_any = True
            else:
                if len(distinct) == 1:
                    f = next(iter(distinct))
                elif len(distinct) == 0 and global_found:
                    f = global_factor
                else:
                    f = unit_factor
            dims.append(n * f)
        found_any = found_any or global_found
        l, w, h = dims
        if l <= 0 or w <= 0 or h <= 0:
            return None, found_any
        return (round(l, 3), round(w, 3), round(h, 3)), found_any
    nums = _numbers_from_text(s)
    if len(nums) < 3:
        return None, global_found
    f = global_factor if global_found else unit_factor
    l, w, h = nums[0] * f, nums[1] * f, nums[2] * f
    if l <= 0 or w <= 0 or h <= 0:
        return None, global_found
    return (round(l, 3), round(w, 3), round(h, 3)), global_found


def parse_dimensions(value: Any, unit_factor: float = 1.0) -> tuple[float, float, float] | None:
    return parse_dimensions_with_unit(value, unit_factor)[0]


def parse_measurement(value: Any, kind: str, default_factor: float = 1.0) -> tuple[float | None, bool]:
    """Parse a single number with optional unit suffix; returns (value_in_default_unit, unit_found)."""
    n = parse_number(value)
    if n is None:
        return None, False
    factor, found = detect_unit_explicit(value, kind)
    if found:
        return n * factor, True
    return n * default_factor, False


META_CAPTION_RE = re.compile(
    r"(单位\s*[:：=]|单位\s*$|尺寸单位|长度单位|重量单位|体积单位|计量单位|包装单位|规格单位|"
    r"unit\s*[:：=]|units?\s+of\s+measure|uom\b|"
    r"(?:all\s+)?dimensions?\s+in\b|dimensions?\s+unit|size\s+unit|measurement\s+unit|"
    r"(?:all\s+)?sizes?\s+in\b|weights?\s+in\b|volumes?\s+in\b|单位\s*为)",
    re.IGNORECASE,
)

_UNIT_KIND_RE = {
    "length": re.compile(r"(尺寸|长宽高|单箱长|箱长|长度|长|宽度|宽|高度|高|dimension|size|length|width|height)", re.IGNORECASE),
    "weight": re.compile(r"(重量|毛重|净重|单箱重|weight|gross|net)", re.IGNORECASE),
    "volume": re.compile(r"(体积|容积|方数|材积|volume|cbm|cuft)", re.IGNORECASE),
}


def unit_hints_from_text(text: Any) -> dict[str, float]:
    """Recognise a table/document caption such as '尺寸单位：MM' / 'Unit of Measure: CM'.

    Only explicit unit captions are accepted (not arbitrary product text or data rows).
    Returns factors for the measurement kinds named/implied by the caption.
    """
    s = unicodedata.normalize("NFKC", str(text or "")).strip()
    low = s.lower()
    if not s or not META_CAPTION_RE.search(low):
        return {}
    kinds: set[str] = set()
    for kind, pattern in _UNIT_KIND_RE.items():
        if pattern.search(low):
            kinds.add(kind)
    if not kinds:
        # Generic "单位：mm" / "Unit: CM" - infer the kind from the unit token itself.
        for kind in ("length", "weight", "volume"):
            if detect_unit_explicit(s, kind)[1]:
                kinds.add(kind)
    hints: dict[str, float] = {}
    for kind in kinds:
        factor, found = detect_unit_explicit(s, kind)
        if found:
            hints[kind] = factor
    return hints


def unit_hints_from_row(texts: list[Any]) -> dict[str, float]:
    nonempty = [clean_text(t) for t in texts if clean_text(t)]
    if not nonempty:
        return {}
    return unit_hints_from_text(" | ".join(nonempty))


def _looks_like_meta_identifier(value: Any) -> bool:
    s = clean_text(value)
    if not s:
        return False
    return bool(re.match(
        r"^(?:全部|以上|本表|备注|注|说明|填表|制表|审核|审批|签字|日期|页码|总页数|单位|尺寸单位|长度单位|重量单位|体积单位)?"
        r"(?:[：:]|\s*为|$)|^(?:all\s+(?:dimensions|sizes|weights|volumes)\b|total\b|grand\s+total\b|sub[\s-]*total\b|"
        r"page\s+\d+|notes?\b|remark\b|prepared\s+by\b|checked\s+by\b)",
        s, re.IGNORECASE,
    ))


def _is_unit_only_text(value: Any) -> bool:
    norm = clean_header(value)
    if not norm:
        return False
    return norm in LENGTH_UNITS or norm in WEIGHT_UNITS or norm in VOLUME_UNITS or norm in {
        "unit", "units", "pcs", "pc", "ctn", "ctns", "set", "sets",
    }


def parse_bool(value: Any, default: bool) -> tuple[bool, bool]:
    """Return (value, was_recognized)."""
    if value is None:
        return default, False
    if isinstance(value, bool):
        return value, True
    if isinstance(value, (int, float)):
        if value in (0, 1):
            return bool(value), True
        return default, False
    s = clean_text(value).lower()
    if not s:
        return default, False
    if s in {"是", "可", "可以", "可堆叠", "可堆码", "可叠放", "允许", "y", "yes", "true", "t", "1", "√", "✓", "ok"}:
        return True, True
    if s in {"否", "不可", "不可以", "不可堆叠", "不允许", "n", "no", "false", "f", "0", "×", "x", "禁止", "none"}:
        return False, True
    if any(k in s for k in ("不可", "不能", "禁止", "不允许", "no", "false")):
        return False, True
    if any(k in s for k in ("可", "允许", "yes", "true", "stack")):
        return True, True
    return default, False


@dataclass
class Cell:
    value: str = ""
    confidence: float = 1.0


@dataclass
class HeaderInfo:
    columns: dict[int, str]
    units: dict[int, float]
    raw_headers: dict[int, str]
    matched_by_template: bool
    template_ids: list[int]
    mapped_count: int
    fields_found: set[str]
    # column indices whose header explicitly declares a unit (so a blank/default 1.0 can be told apart)
    unit_explicit: set[int] = field(default_factory=set)


def analyze_header_row(row: list[Cell], index: dict[str, Any]) -> HeaderInfo | None:
    columns: dict[int, str] = {}
    units: dict[int, float] = {}
    explicit_units: set[int] = set()
    raw_headers: dict[int, str] = {}
    template_ids: set[int] = set()
    matched_by_template = False
    fields_found: set[str] = set()
    for i, cell in enumerate(row):
        text = clean_text(cell.value)
        if not text:
            continue
        canon, mid, via_template = match_header(text, index)
        if not canon:
            continue
        if canon in columns.values():
            continue
        columns[i] = canon
        units[i] = field_unit(canon, text)
        if field_unit_explicit(canon, text):
            explicit_units.add(i)
        raw_headers[i] = text
        fields_found.add(canon)
        if via_template:
            matched_by_template = True
            if mid is not None:
                template_ids.add(mid)
    if len(columns) < 2:
        return None
    if not ({"product_name", "item_no"} & fields_found):
        return None
    if not (fields_found & METRIC_FIELDS):
        return None
    return HeaderInfo(columns, units, raw_headers, matched_by_template, sorted(template_ids), len(columns), fields_found, explicit_units)


TOTAL_PATTERNS = re.compile(
    r"^(合计|小计|总计|总合计|总数量|总箱数|汇总|合\s*计|小\s*计|总\s*计|GRAND\s*TOTAL|SUB[\s-]*TOTAL|TOTAL|SUM)",
    re.IGNORECASE,
)


def is_total_row(texts: list[str]) -> bool:
    nonempty = [clean_text(t) for t in texts if clean_text(t)]
    if not nonempty:
        return False
    first = nonempty[0]
    # "Total" alone or "合计：" in one of the first cells usually marks a total line.
    joined = " ".join(nonempty[:3])
    if TOTAL_PATTERNS.search(first):
        return True
    if len(nonempty) == 1 and TOTAL_PATTERNS.search(first):
        return True
    if re.search(r"(合计|小计|总计|汇总|GRAND\s*TOTAL|SUB[\s-]*TOTAL)", joined, re.IGNORECASE) and len(nonempty) <= 5:
        return True
    return False


def _nowarning_codes(warnings: list[dict[str, Any]]) -> list[str]:
    return [w.get("code", "") for w in warnings if w.get("code")]


def _mk_warning(code: str, message: str, field_name: str | None = None, level: str = "warning") -> dict[str, Any]:
    w: dict[str, Any] = {"code": code, "message": message, "level": level}
    if field_name:
        w["field"] = field_name
    return w


def compute_merge_key(item_no: str | None, product_name: str | None, carton_no: str | None) -> str:
    def n(x: Any) -> str:
        return re.sub(r"\s+", "", clean_text(x)).lower()

    base = n(item_no) or n(product_name) or "unknown"
    cn = n(carton_no)
    return f"{base}|{cn}" if cn else base


def _empty_to_none(x: str | None) -> str | None:
    x = clean_text(x)
    return x or None


def parse_data_row(row: list[Cell], header: HeaderInfo, context: dict[str, Any], low_conf: float) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Parse one data row of a table.

    Returns (line, warnings). line is None for rows that should be skipped.
    """
    texts = [to_text(c.value) for c in row]
    warnings: list[dict[str, Any]] = []
    if not any(texts):
        return None, warnings
    if is_total_row(texts):
        return None, warnings
    nonempty_texts = [t for t in texts if clean_text(t)]
    # Unit captions / footer notes / unit-only rows are metadata, never cargo rows.
    if nonempty_texts:
        if _looks_like_meta_identifier(nonempty_texts[0]) and len(nonempty_texts) <= 6:
            return None, warnings
        if all(_is_unit_only_text(t) or re.fullmatch(r"[\d.,\sx×*()/]+", clean_text(t), re.IGNORECASE) for t in nonempty_texts):
            return None, warnings

    get = lambda canon: None  # placeholder (overwritten below)

    def raw(canon: str) -> tuple[str, float]:
        for idx, f in header.columns.items():
            if f == canon and idx < len(row):
                return to_text(row[idx].value), float(row[idx].confidence if row[idx].confidence is not None else 1.0)
        return "", 1.0

    def raw_first(canons: tuple[str, ...]) -> tuple[str, float, str | None]:
        for canon in canons:
            v, c = raw(canon)
            if clean_text(v) != "":
                return v, c, canon
        return "", 1.0, None

    product_name, c_prod = raw("product_name")
    item_no, c_item = raw("item_no")
    pcs_raw, c_pcs = raw("pcs_per_carton")
    cartons_raw, c_cart = raw("carton_count")
    total_raw, c_total = raw("total_pcs")
    dims_raw, c_dims = raw("dimensions")
    len_raw, c_len = raw("length_cm")
    wid_raw, c_wid = raw("width_cm")
    hei_raw, c_hei = raw("height_cm")
    gw_raw, c_gw = raw("gross_weight_kg")
    vol_raw, c_vol = raw("line_volume_cbm")
    wt_raw, c_wt = raw("line_weight_kg")
    carton_no, _ = raw("carton_no")
    unload_port, _ = raw("unload_port")
    stack_raw, _ = raw("stackable")
    rot_raw, _ = raw("allow_rotate_90")
    inv_raw, _ = raw("allow_invert")
    measure_unit_raw, _ = raw("measure_unit")

    product_name = clean_text(product_name)
    item_no = clean_text(item_no) or None
    carton_no = clean_text(carton_no) or None
    unload_port = clean_text(unload_port) or None

    # skip repeated header rows or junk rows with no identifiers at all
    if _looks_like_meta_identifier(product_name) or (not product_name and _looks_like_meta_identifier(item_no)):
        return None, warnings
    if not product_name and not item_no:
        # some templates only have numeric columns; cannot identify the row
        return None, warnings
    if not product_name:
        product_name = item_no or ""
        warnings.append(_mk_warning("missing_product_name", "缺少产品名称，已暂用货号代替，请核对。", "product_name"))

    # ------------------------------------------------------------------
    # Unit resolution (kept separate from content extraction):
    #   precedence: unit inside the value > per-row "单位" column > explicit column header
    #               > table caption (meta.unit_hints) > documented default cm/kg/CBM.
    # A per-row unit column holding "PCS"/"箱" is simply ignored as it is not a measure unit.
    # ------------------------------------------------------------------
    meta_units = context.get("unit_hints") or {}
    row_units: dict[str, float] = {}
    if measure_unit_raw:
        for _kind in ("length", "weight", "volume"):
            _factor, _found = detect_unit_explicit(measure_unit_raw, _kind)
            if _found:
                row_units[_kind] = _factor

    def unit_for(canon: str, kind: str | None = None) -> tuple[float, bool, str]:
        unit_kind = kind or _unit_kind_for_field(canon)
        if not unit_kind:
            return 1.0, False, "n/a"
        for idx, f in header.columns.items():
            if f == canon:
                if unit_kind in row_units:
                    return row_units[unit_kind], True, "row"
                if idx in header.unit_explicit:
                    return header.units.get(idx, 1.0), True, "header"
                if unit_kind in meta_units:
                    return float(meta_units[unit_kind]), True, "table"
                return 1.0, False, "default"
        if unit_kind in row_units:
            return row_units[unit_kind], True, "row"
        if unit_kind in meta_units:
            return float(meta_units[unit_kind]), True, "table"
        return 1.0, False, "default"

    field_conf: dict[str, float] = {}
    present_fields: set[str] = set()

    field_conf["product_name"] = c_prod
    present_fields.add("product_name")
    if item_no:
        field_conf["item_no"] = c_item
        present_fields.add("item_no")

    pcs = parse_number(pcs_raw)
    if pcs_raw and pcs is None:
        warnings.append(_mk_warning("invalid_number", f"每箱件数“{pcs_raw}”无法识别为数字。", "pcs_per_carton"))
    if pcs is not None:
        present_fields.add("pcs_per_carton")
        field_conf["pcs_per_carton"] = c_pcs
        if pcs <= 0:
            warnings.append(_mk_warning("invalid_number", "每箱件数必须大于0。", "pcs_per_carton"))
            pcs = None

    total_pcs = parse_number(total_raw)
    if total_pcs is not None and total_pcs < 0:
        total_pcs = None

    cartons = parse_number(cartons_raw)
    carton_inferred = False
    carton_count_confirmed = True
    if cartons_raw and cartons is None:
        warnings.append(_mk_warning("invalid_number", f"箱数“{cartons_raw}”无法识别为数字。", "carton_count"))
    cartons = int(round(cartons)) if cartons is not None and cartons > 0 else None
    present_fields.add("carton_count")

    # --- dimensions ---
    l_val, w_val, h_val = None, None, None
    dims_from_combined = False
    dims_unit_known = False
    l_factor, l_known, l_src = unit_for("length_cm", "length")
    w_factor, w_known, w_src = unit_for("width_cm", "length")
    h_factor, h_known, h_src = unit_for("height_cm", "length")
    sep_len, sep_len_unit = parse_measurement(len_raw, "length", l_factor) if clean_text(len_raw) else (None, False)
    sep_wid, sep_wid_unit = parse_measurement(wid_raw, "length", w_factor) if clean_text(wid_raw) else (None, False)
    sep_hei, sep_hei_unit = parse_measurement(hei_raw, "length", h_factor) if clean_text(hei_raw) else (None, False)
    separate = [sep_len, sep_wid, sep_hei]
    dims_unit_known = bool(l_known or w_known or h_known or sep_len_unit or sep_wid_unit or sep_hei_unit)
    if all(v is not None and v > 0 for v in separate):
        l_val, w_val, h_val = separate[0], separate[1], separate[2]
        present_fields.update({"length_cm", "width_cm", "height_cm"})
        field_conf.update({"length_cm": c_len, "width_cm": c_wid, "height_cm": c_hei})
    elif dims_raw:
        d_factor, d_known, d_src = unit_for("dimensions", "length")
        parsed, dims_value_unit_found = parse_dimensions_with_unit(dims_raw, d_factor)
        dims_unit_known = bool(d_known or dims_value_unit_found)
        if parsed:
            l_val, w_val, h_val = parsed
            dims_from_combined = True
            present_fields.add("dimensions")
            field_conf["dimensions"] = c_dims
        else:
            warnings.append(_mk_warning("dimension_missing", f"单箱尺寸“{dims_raw}”无法解析为 长×宽×高，已留空待补。", "dimensions"))
    elif any(v is not None for v in separate):
        warnings.append(_mk_warning("dimension_missing", "长/宽/高列不完整，单箱尺寸留空待补。", "dimensions"))

    # --- weights / declared volume / declared weight ---
    gw_factor, gw_known, gw_src = unit_for("gross_weight_kg", "weight")
    gross_w, gw_value_unit = parse_measurement(gw_raw, "weight", gw_factor) if clean_text(gw_raw) else (None, False)
    weight_unit_known = bool(gw_known or gw_value_unit)
    if gw_raw and gross_w is None:
        warnings.append(_mk_warning("invalid_number", f"单箱毛重“{gw_raw}”无法识别为数字。", "gross_weight_kg"))
    if gross_w is not None and gross_w > 0:
        present_fields.add("gross_weight_kg")
        field_conf["gross_weight_kg"] = c_gw
    else:
        gross_w = None

    vol_factor, vol_known, vol_src = unit_for("line_volume_cbm", "volume")
    declared_volume, vol_value_unit = parse_measurement(vol_raw, "volume", vol_factor) if clean_text(vol_raw) else (None, False)
    volume_unit_known = bool(vol_known or vol_value_unit)
    if vol_raw and declared_volume is None:
        warnings.append(_mk_warning("invalid_number", f"行总体积“{vol_raw}”无法识别为数字。", "line_volume_cbm"))
    if declared_volume is not None and declared_volume > 0:
        present_fields.add("line_volume_cbm")
        field_conf["line_volume_cbm"] = c_vol
    else:
        declared_volume = None

    wt_factor, wt_known, wt_src = unit_for("line_weight_kg", "weight")
    declared_weight, wt_value_unit = parse_measurement(wt_raw, "weight", wt_factor) if clean_text(wt_raw) else (None, False)
    weight_unit_known = bool(weight_unit_known or wt_known or wt_value_unit)
    if wt_raw and declared_weight is None:
        warnings.append(_mk_warning("invalid_number", f"行总重量“{wt_raw}”无法识别为数字。", "line_weight_kg"))
    if declared_weight is not None and declared_weight > 0:
        present_fields.add("line_weight_kg")
        field_conf["line_weight_kg"] = c_wt
    else:
        declared_weight = None

    if (l_val and w_val and h_val) and not dims_unit_known:
        warnings.append(_mk_warning(
            "unit_assumed_cm",
            "未在表头、单位列或表格说明中识别到长度单位，已按厘米(cm)处理；如果原单使用 mm 或 m，请补上单位后重新上传，避免体积算错。",
            "dimensions", "warning",
        ))

    # --- carton count inference (only total pieces is not enough to confirm) ---
    if cartons is None:
        if total_pcs and total_pcs > 0 and pcs and pcs > 0:
            cartons = int(math.ceil(total_pcs / pcs - 1e-9))
            carton_inferred = True
            carton_count_confirmed = False
            warnings.append(_mk_warning(
                "carton_inferred",
                f"原单未列箱数，仅有总件数 {total_pcs:g} 与每箱件数 {pcs:g}，已按总件数÷每箱件数推断为 {cartons} 箱，待人工确认。",
                "carton_count",
            ))
        else:
            # fall back to declared volume / unit volume when dimensions are available
            if declared_volume and l_val and w_val and h_val:
                unit_vol = l_val * w_val * h_val / 1_000_000.0
                if unit_vol > 0:
                    cartons = max(1, int(round(declared_volume / unit_vol)))
                    carton_inferred = True
                    carton_count_confirmed = False
                    warnings.append(_mk_warning(
                        "carton_inferred",
                        f"原单未列箱数，已按行总体积÷单箱体积推断为 {cartons} 箱，待人工确认。",
                        "carton_count",
                    ))
            if cartons is None:
                cartons = 0
                carton_count_confirmed = False
                warnings.append(_mk_warning("carton_missing", "未识别到箱数，无法进入3D装柜；请人工补录并确认。", "carton_count"))

    # Junk / footer note row: identifier exists but no numeric cargo facts at all.
    has_any_metric = bool(
        (pcs_raw and parse_number(pcs_raw) is not None)
        or (cartons_raw and parse_number(cartons_raw) is not None)
        or (total_pcs is not None and total_pcs > 0)
        or (dims_raw and parse_dimensions(dims_raw, 1.0) is not None)
        or any(v is not None and v > 0 for v in [parse_number(len_raw), parse_number(wid_raw), parse_number(hei_raw)])
        or (gw_raw and parse_number(gw_raw) is not None)
        or (vol_raw and parse_number(vol_raw) is not None)
        or (wt_raw and parse_number(wt_raw) is not None)
    )
    if not has_any_metric:
        return None, warnings

    # total pieces supplied: help derive pcs/carton if missing
    if pcs is None and total_pcs and total_pcs > 0 and cartons and cartons > 0:
        pcs = total_pcs / cartons
        present_fields.add("pcs_per_carton")
        field_conf["pcs_per_carton"] = 0.78
        warnings.append(_mk_warning("pcs_inferred", f"每箱件数由总件数÷箱数推算为 {pcs:g}，请核对。", "pcs_per_carton", "info"))
    elif total_pcs:
        present_fields.add("total_pcs")
        field_conf["total_pcs"] = c_total

    if cartons and not carton_inferred:
        field_conf["carton_count"] = c_cart
        present_fields.add("carton_count")

    # derive unit gross weight if only total weight and cartons are present
    if gross_w is None and declared_weight and cartons and cartons > 0:
        gross_w = declared_weight / cartons
        present_fields.add("gross_weight_kg")
        field_conf["gross_weight_kg"] = 0.78
        warnings.append(_mk_warning("gross_weight_inferred", "单箱毛重由行总重量÷箱数推算，请核对。", "gross_weight_kg", "info"))

    if l_val and w_val and h_val:
        l_val, w_val, h_val = round(l_val, 3), round(w_val, 3), round(h_val, 3)
        for f in ("length_cm", "width_cm", "height_cm"):
            if not dims_from_combined:
                present_fields.add(f)
            field_conf.setdefault(f, 1.0 if not dims_from_combined else 0.85)

    # derived totals and conflicts
    derived_volume = round((l_val * w_val * h_val) / 1_000_000.0 * cartons, 4) if (l_val and w_val and h_val and cartons) else None
    derived_weight = round(gross_w * cartons, 3) if (gross_w and cartons) else None
    volume_conflict = False
    weight_conflict = False
    volume_source = "none"
    weight_source = "none"
    if declared_volume is not None and derived_volume is not None:
        if abs(declared_volume - derived_volume) > max(0.01, 0.02 * max(derived_volume, 0.0001)):
            volume_conflict = True
            volume_source = "conflict"
            warnings.append(_mk_warning(
                "volume_conflict",
                f"行总体积冲突：箱单标注 {declared_volume:.4f} CBM，按箱数×单箱尺寸推算 {derived_volume:.4f} CBM。请选择采用标注值或推算值。",
                "line_volume_cbm", "error",
            ))
        else:
            volume_source = "declared"
    elif declared_volume is not None:
        volume_source = "declared"
    elif derived_volume is not None:
        volume_source = "derived"
        warnings.append(_mk_warning("volume_derived", f"箱单未标注行总体积，已按箱数×单箱尺寸推算为 {derived_volume:.4f} CBM。", "line_volume_cbm", "info"))

    if declared_weight is not None and derived_weight is not None:
        if abs(declared_weight - derived_weight) > max(0.05, 0.02 * max(derived_weight, 0.0001)):
            weight_conflict = True
            weight_source = "conflict"
            warnings.append(_mk_warning(
                "weight_conflict",
                f"行总重量冲突：箱单标注 {declared_weight:.2f} kg，按箱数×单箱毛重推算 {derived_weight:.2f} kg。请选择采用标注值或推算值。",
                "line_weight_kg", "error",
            ))
        else:
            weight_source = "declared"
    elif declared_weight is not None:
        weight_source = "declared"
    elif derived_weight is not None:
        weight_source = "derived"
        warnings.append(_mk_warning("weight_derived", f"箱单未标注行总重量，已按箱数×单箱毛重推算为 {derived_weight:.2f} kg。", "line_weight_kg", "info"))

    line_volume = declared_volume if volume_source == "declared" else derived_volume
    line_weight = declared_weight if weight_source == "declared" else derived_weight
    if volume_conflict:
        # keep the annotated value visible until the operator explicitly chooses
        line_volume = declared_volume if declared_volume is not None else derived_volume
    if weight_conflict:
        line_weight = declared_weight if declared_weight is not None else derived_weight

    if l_val is None or w_val is None or h_val is None:
        warnings.append(_mk_warning("dimension_missing", "缺少单箱长宽高，确认补齐前无法进入3D装柜。", "dimensions"))
    if line_volume is None:
        warnings.append(_mk_warning("volume_missing", "缺少行总体积且无法推算，请补充箱数或尺寸。", "line_volume_cbm"))

    stackable, _ = parse_bool(stack_raw, True)
    allow_rotate, _ = parse_bool(rot_raw, True)
    allow_invert, _ = parse_bool(inv_raw, False)

    field_conf.setdefault("line_volume_cbm", 0.85 if volume_source == "derived" else 1.0)
    field_conf.setdefault("line_weight_kg", 0.85 if weight_source == "derived" else 1.0)
    if carton_inferred:
        field_conf["carton_count"] = 0.55
    elif cartons == 0:
        field_conf["carton_count"] = 0.3

    low_fields = sorted(
        f for f, conf in field_conf.items()
        if conf < low_conf - 1e-9 and f in present_fields
    )
    # Inferred counts must always be confirmed even if OCR confidence was not measured.
    if carton_inferred and "carton_count" not in low_fields:
        low_fields.append("carton_count")
    # Fields missing on an OCR row shouldn't silently pass: mark missing dimension fields low.
    if l_val is None:
        for f in ("length_cm", "width_cm", "height_cm"):
            if f not in low_fields:
                low_fields.append(f)
    if carton_inferred or not carton_count_confirmed:
        low_fields = sorted(set(low_fields) | {"carton_count"})

    needs_review = bool(
        volume_conflict or weight_conflict or not carton_count_confirmed
        or (l_val is None or w_val is None or h_val is None)
        or (cartons == 0)
        or any(w.get("level") == "error" for w in warnings)
        or len(low_fields) > 0
        or carton_inferred
        or (line_volume is None)
    )

    confidence_values = [field_conf.get(f, 1.0) for f in present_fields if f not in ("dimensions",)]
    if cartons and not present_fields.intersection({"length_cm", "dimensions"}):
        confidence_values.append(0.4)
    confidence = round(min(confidence_values) if confidence_values else 0.5, 3)
    if cartons == 0:
        confidence = min(confidence, 0.4)

    row_no = context.get("row_no")
    source_ref = {
        "file_id": context.get("file_id"),
        "file_name": context.get("file_name"),
        "sheet": context.get("sheet"),
        "page": context.get("page"),
        "table": context.get("table"),
        "row_no": row_no,
        "header_row_no": context.get("header_row_no"),
        "supplier_id": context.get("supplier_id"),
        "supplier_name": context.get("supplier_name"),
    }
    merge_key = compute_merge_key(item_no, product_name, carton_no)

    line: dict[str, Any] = {
        "product_name": product_name,
        "item_no": item_no,
        "carton_no": carton_no,
        "pcs_per_carton": round(pcs, 4) if pcs is not None else None,
        "carton_count": int(cartons or 0),
        "carton_count_confirmed": bool(carton_count_confirmed) if cartons else False,
        "carton_count_inferred": bool(carton_inferred),
        "length_cm": l_val,
        "width_cm": w_val,
        "height_cm": h_val,
        "gross_weight_kg": round(gross_w, 4) if gross_w is not None else None,
        "declared_volume_cbm": round(declared_volume, 4) if declared_volume is not None else None,
        "declared_weight_kg": round(declared_weight, 3) if declared_weight is not None else None,
        "derived_volume_cbm": derived_volume,
        "derived_weight_kg": derived_weight,
        "line_volume_cbm": round(line_volume, 4) if line_volume is not None else None,
        "line_weight_kg": round(line_weight, 3) if line_weight is not None else None,
        "volume_source": volume_source,
        "weight_source": weight_source,
        "volume_basis": "auto",
        "weight_basis": "auto",
        "volume_conflict": volume_conflict,
        "weight_conflict": weight_conflict,
        "confidence": confidence,
        "field_confidence": {k: round(v, 3) for k, v in field_conf.items()},
        "low_confidence_fields": sorted(set(low_fields)),
        "manual_corrected": False,
        "manual_fields": [],
        "needs_review": needs_review,
        "warnings": warnings,
        "stackable": stackable,
        "allow_rotate_90": allow_rotate,
        "allow_invert": allow_invert,
        "unload_port": unload_port,
        "merge_key": merge_key,
        "source_row_no": str(row_no) if row_no is not None else None,
        "source_refs": [source_ref],
        "extra": {
            "total_pcs": total_pcs,
            "dims_from_combined": dims_from_combined,
            "unit_info": {
                "length_unit_known": bool(dims_unit_known),
                "weight_unit_known": bool(weight_unit_known),
                "volume_unit_known": bool(volume_unit_known),
                "row_unit_text": measure_unit_raw or None,
                "table_unit_hints": meta_units or None,
            },
            "raw": {k: v for k, v in {
                "product_name": product_name, "item_no": item_no, "cartons": cartons_raw,
                "pcs_per_carton": pcs_raw, "gross_weight_kg": gw_raw,
                "line_volume_cbm": vol_raw, "line_weight_kg": wt_raw,
                "measure_unit": measure_unit_raw,
            }.items() if v not in (None, "")},
        },
    }
    return line, warnings


# ---------------------------------------------------------------------------
# Generic grid table parsing
# ---------------------------------------------------------------------------
@dataclass
class TableSection:
    header: HeaderInfo
    data_rows: list[tuple[Any, list[Cell]]]
    meta: dict[str, Any]
    header_row_raw: list[str] = field(default_factory=list)


def extract_sections_from_rows(
    rows: list[tuple[Any, list[Cell]]],
    index: dict[str, Any],
    base_meta: dict[str, Any],
) -> list[TableSection]:
    sections: list[TableSection] = []
    i = 0
    n = len(rows)
    # unit captions found before a table (e.g. "尺寸单位：MM") are kept for this sheet and
    # overridden by later captions. They are metadata only and never become data rows.
    pending_unit_hints: dict[str, float] = dict(base_meta.get("unit_hints") or {})
    while i < n:
        row_no, cells = rows[i]
        row_texts = [to_text(c.value) for c in cells]
        if not any(t.strip() for t in row_texts):
            i += 1
            continue
        header = analyze_header_row(cells, index)
        if header is not None:
            meta = dict(base_meta)
            meta["header_row_no"] = row_no
            if pending_unit_hints:
                meta["unit_hints"] = {**pending_unit_hints}
            sec = TableSection(header=header, data_rows=[], meta=meta, header_row_raw=[clean_text(c.value) for c in cells])
            i += 1
            blank_streak = 0
            while i < n:
                rno, rcells = rows[i]
                rtexts = [to_text(c.value) for c in rcells]
                if not any(t.strip() for t in rtexts):
                    blank_streak += 1
                    i += 1
                    if blank_streak >= 2:
                        break
                    continue
                blank_streak = 0
                # repeated header or a new table header ends this section
                if analyze_header_row(rcells, index) is not None:
                    break
                # a caption row inside a table (header then "单位：MM" then data) updates meta;
                # only short caption-like rows are considered, so normal product rows never match.
                nonempty_rcells = [t for t in rtexts if clean_text(t)]
                if 0 < len(nonempty_rcells) <= 4:
                    inner_hints = unit_hints_from_row(rtexts)
                    if inner_hints:
                        sec.meta["unit_hints"] = {**(sec.meta.get("unit_hints") or {}), **inner_hints}
                        pending_unit_hints.update(inner_hints)
                        i += 1
                        continue
                if is_total_row(rtexts):
                    i += 1
                    continue
                sec.data_rows.append((rno, rcells))
                i += 1
            sections.append(sec)
            continue
        nonempty_texts = [t for t in row_texts if clean_text(t)]
        if 0 < len(nonempty_texts) <= 4:
            hints = unit_hints_from_row(row_texts)
            if hints:
                pending_unit_hints.update(hints)
        i += 1
    return sections


def parse_sections(
    sections: list[TableSection],
    supplier_id: int | None,
    supplier_name: str | None,
    file_name: str,
    file_id: int | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    all_lines: list[dict[str, Any]] = []
    warnings: list[str] = []
    for sec in sections:
        if not sec.data_rows:
            warnings.append(f"{sec.meta.get('sheet') or ('第%s页' % sec.meta.get('page') or '')} 第{sec.meta.get('header_row_no')}行检测到表头，但没有数据行。")
            continue
        for row_no, cells in sec.data_rows:
            context = {
                **sec.meta,
                "row_no": row_no,
                "supplier_id": supplier_id,
                "supplier_name": supplier_name,
                "file_id": file_id,
                "file_name": file_name,
            }
            try:
                line, _w = parse_data_row(cells, sec.header, context, settings.ocr_min_confidence)
            except Exception as exc:  # keep the rest of the file parseable
                warnings.append(f"{file_name} 第{row_no}行解析失败：{exc}")
                continue
            if line is not None:
                all_lines.append(line)
    return all_lines, warnings


def _aliases_learned(sections: list[TableSection]) -> dict[str, list[str]]:
    learned: dict[str, list[str]] = {}
    for sec in sections:
        for idx, canon in sec.header.columns.items():
            raw = clean_text(sec.header_row_raw[idx]) if idx < len(sec.header_row_raw) else ""
            if not raw:
                continue
            bucket = learned.setdefault(canon, [])
            if raw not in bucket:
                bucket.append(raw)
    return learned


def _signature_for_section(sec: TableSection) -> str:
    raw = "|".join(clean_text(x) for x in sec.header_row_raw)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------
def _excel_rows_xlsx(path: Path) -> list[tuple[str, list[tuple[Any, list[Cell]]]]]:
    from openpyxl import load_workbook

    wb = load_workbook(filename=str(path), data_only=True, read_only=False)
    sheets: list[tuple[str, list[tuple[Any, list[Cell]]]]] = []
    for ws in wb.worksheets:
        rows: list[tuple[Any, list[Cell]]] = []
        for r_idx, values in enumerate(ws.iter_rows(values_only=True), start=1):
            cells = [Cell(value=to_text(v), confidence=1.0) for v in values]
            # strip trailing empty cells
            while cells and not clean_text(cells[-1].value):
                cells.pop()
            rows.append((r_idx, cells))
        sheets.append((ws.title, rows))
    return sheets


def _excel_rows_xls(path: Path) -> list[tuple[str, list[tuple[Any, list[Cell]]]]]:
    import xlrd

    book = xlrd.open_workbook(str(path))
    sheets: list[tuple[str, list[tuple[Any, list[Cell]]]]] = []
    for sh in book.sheets():
        rows: list[tuple[Any, list[Cell]]] = []
        for r in range(sh.nrows):
            vals = sh.row_values(r)
            cells = [Cell(value=to_text(v), confidence=1.0) for v in vals]
            while cells and not clean_text(cells[-1].value):
                cells.pop()
            rows.append((r + 1, cells))
        sheets.append((sh.name, rows))
    return sheets


def parse_excel(
    path: Path,
    ext: str,
    supplier_id: int | None,
    supplier_name: str | None,
    file_name: str,
    file_id: int | None,
    mappings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    index = build_alias_index(mappings)
    try:
        sheets = _excel_rows_xlsx(path) if ext in (".xlsx", ".xlsm") else _excel_rows_xls(path)
    except Exception as exc:
        raise ParseError(f"Excel 文件无法打开：{exc}") from exc
    all_sections: list[TableSection] = []
    for sheet_name, rows in sheets:
        sections = extract_sections_from_rows(rows, index, {"sheet": sheet_name})
        all_sections.extend(sections)
    lines, warnings = parse_sections(all_sections, supplier_id, supplier_name, file_name, file_id)
    if not lines:
        raise ParseError(
            "未在 Excel 中识别到有效货行。请确认包含表头（如 产品名称/货号、箱数、单箱长宽高）以及至少一行数据；"
            "也可以先保存该供应商的字段别名映射。"
        )
    used = sorted({tid for sec in all_sections for tid in sec.header.template_ids})
    sec_infos = [
        {
            "sheet": s.meta.get("sheet"),
            "header_row_no": s.meta.get("header_row_no"),
            "header_cells": [clean_text(c) for c in s.header_row_raw],
            "columns": {str(k): v for k, v in s.header.columns.items()},
            "matched_by_template": s.header.matched_by_template,
            "template_ids": s.header.template_ids,
            "data_rows": len(s.data_rows),
            "unit_hints": s.meta.get("unit_hints") or {},
            "header_declared_units": {
                str(idx): s.header.units.get(idx, 1.0)
                for idx in sorted(s.header.unit_explicit)
            },
            "format_signature": _signature_for_section(s),
        }
        for s in all_sections
    ]
    return {
        "lines": lines,
        "warnings": warnings,
        "meta": {
            "engine": "openpyxl" if ext in (".xlsx", ".xlsm") else "xlrd",
            "sheets": [name for name, _ in sheets],
            "sections": sec_infos,
            "used_template_ids": used,
            "template_reused": any(s.header.matched_by_template for s in all_sections),
        },
        "learned_aliases": _aliases_learned(all_sections),
        "signatures": sorted({_signature_for_section(s) for s in all_sections}),
        "confidence": round(sum(l["confidence"] for l in lines) / len(lines), 3) if lines else 0.0,
    }


# ---------------------------------------------------------------------------
# OCR
# ---------------------------------------------------------------------------
_ocr_engine = None
_ocr_init_error: str | None = None
_ocr_lock = None


def _get_ocr_engine():
    global _ocr_engine, _ocr_init_error, _ocr_lock
    if _ocr_engine is not None:
        return _ocr_engine
    if _ocr_init_error is not None:
        return None
    try:
        from rapidocr_onnxruntime import RapidOCR

        _ocr_engine = RapidOCR()
        return _ocr_engine
    except Exception as exc:  # pragma: no cover - depends on optional runtime
        _ocr_init_error = str(exc)
        return None


def _ocr_raw(path: Path) -> list[dict[str, Any]]:
    engine = _get_ocr_engine()
    if engine is not None:
        try:
            result, _elapse = engine(str(path))
            items: list[dict[str, Any]] = []
            for entry in result or []:
                try:
                    box, text, score = entry[0], str(entry[1]), float(entry[2])
                except Exception:
                    continue
                xs = [float(p[0]) for p in box]
                ys = [float(p[1]) for p in box]
                items.append({
                    "text": text.strip(), "confidence": max(0.0, min(1.0, score)),
                    "x0": min(xs), "x1": max(xs), "y0": min(ys), "y1": max(ys),
                })
            if items:
                return items
        except Exception as exc:  # pragma: no cover
            global _ocr_init_error
            _ocr_init_error = str(exc)
    # Tesseract fallback
    exe = shutil.which("tesseract")
    if exe:
        try:
            proc = subprocess.run(
                [exe, str(path), "stdout", "-l", "eng+chi_sim", "--psm", "6", "tsv"],
                capture_output=True, text=True, timeout=120,
            )
            items = []
            lines_txt = proc.stdout.splitlines()
            if not lines_txt:
                raise RuntimeError("tesseract 无输出")
            header = lines_txt[0].split("\t")
            idx = {k: i for i, k in enumerate(header)}
            for line in lines_txt[1:]:
                parts = line.split("\t")
                if len(parts) < len(header):
                    continue
                if parts[idx.get("level", 0)] != "5":
                    continue
                text = parts[idx.get("text", 11)].strip()
                if not text:
                    continue
                left = int(float(parts[idx.get("left", 6)]))
                top = int(float(parts[idx.get("top", 7)]))
                width = int(float(parts[idx.get("width", 8)]))
                height = int(float(parts[idx.get("height", 9)]))
                conf = float(parts[idx.get("conf", 10)]) / 100.0
                items.append({
                    "text": text, "confidence": max(0.0, min(1.0, conf)),
                    "x0": left, "x1": left + width, "y0": top, "y1": top + height,
                })
            if items:
                return items
        except Exception as exc:
            raise ParseError(f"OCR 识别失败：{exc}") from exc
    raise ParseError(
        "图片/扫描件需要 OCR 引擎，但 RapidOCR 与 Tesseract 均不可用"
        + (f"（RapidOCR 初始化错误：{_ocr_init_error}）" if _ocr_init_error else "")
        + "。请安装 rapidocr-onnxruntime 或系统 Tesseract 后重试。"
    )


def _ocr_items_to_rows(items: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    if not items:
        return []
    cleaned = []
    for it in items:
        if it["text"].strip():
            cleaned.append({**it, "cy": (it["y0"] + it["y1"]) / 2, "cx": (it["x0"] + it["x1"]) / 2})
    if not cleaned:
        return []
    heights = sorted(max(1.0, it["y1"] - it["y0"]) for it in cleaned)
    med_h = heights[len(heights) // 2]
    tol = max(7.0, med_h * 0.65)
    cleaned.sort(key=lambda it: (it["cy"], it["x0"]))
    rows: list[list[dict[str, Any]]] = []
    row_meta: list[float] = []
    for it in cleaned:
        placed = False
        if rows:
            last_mean = row_meta[-1]
            if abs(it["cy"] - last_mean) <= tol:
                rows[-1].append(it)
                row_meta[-1] = sum(x["cy"] for x in rows[-1]) / len(rows[-1])
                placed = True
        if not placed:
            rows.append([it])
            row_meta.append(it["cy"])
    for r in rows:
        r.sort(key=lambda it: it["x0"])
    return rows


def ocr_image_to_sections(
    image_path: Path,
    index: dict[str, Any],
    base_meta: dict[str, Any] | None = None,
) -> list[TableSection]:
    raw_items = _ocr_raw(image_path)
    rows = _ocr_items_to_rows(raw_items)
    if not rows:
        raise ParseError("OCR 未识别到任何文字，请确认图片清晰度或换用 PDF/Excel 文件。")
    # locate header row
    header_i = None
    header_row_cells: list[Cell] = []
    for i, row in enumerate(rows):
        cells = [Cell(value=it["text"], confidence=it["confidence"]) for it in row]
        hi = analyze_header_row(cells, index)
        if hi is not None:
            # need at least 2 mapped columns to avoid false positives in titles
            if hi.mapped_count >= 2:
                header_i = i
                header_row_cells = cells
                break
    if header_i is None:
        sample = " | ".join(it["text"] for it in rows[min(len(rows) - 1, 3)])
        raise ParseError(
            "图片 OCR 已识别出文字，但未找到可识别的箱单表头。请确认表头包含 产品名称/货号、箱数、长宽高 等字段，"
            "或先为该供应商保存字段别名映射。OCR 片段：" + sample[:160]
        )
    header_info = analyze_header_row(header_row_cells, index)
    assert header_info is not None
    # build column x-centres from the boxes in the header row
    header_boxes = rows[header_i]
    col_defs: list[tuple[str, float, float, float]] = []  # field, x0, x1, center
    used_fields: set[str] = set()
    for idx, canon in header_info.columns.items():
        if idx >= len(header_boxes):
            continue
        if canon in used_fields:
            continue
        used_fields.add(canon)
        b = header_boxes[idx]
        col_defs.append((canon, b["x0"], b["x1"], b["cx"]))
    col_defs.sort(key=lambda x: x[3])
    if len(col_defs) < 2:
        raise ParseError("OCR 表头列数不足，无法重建表格。请提供更清晰的图片。")
    centers = [c[3] for c in col_defs]
    boundaries = []
    for j in range(len(centers) - 1):
        boundaries.append((centers[j] + centers[j + 1]) / 2)
    # Synthetic header cells aligned to the OCR row positions (works for analyze_header_row).
    header_cells_map: dict[int, Cell] = {}
    for idx, canon in enumerate(header_info.columns.values()):
        header_cells_map[idx] = Cell(value=header_row_cells[idx].value, confidence=header_row_cells[idx].confidence)
    # data rows
    data_rows: list[tuple[Any, list[Cell]]] = []
    header_bottom = max(b["y1"] for b in header_boxes)
    full_row_width = len(header_row_cells)
    for r_i in range(header_i + 1, len(rows)):
        row = rows[r_i]
        r_cy = sum(b["cy"] for b in row) / len(row)
        if r_cy <= header_bottom - 2:
            continue
        # stop at a repeated header
        if analyze_header_row([Cell(value=it["text"], confidence=it["confidence"]) for it in row], index):
            continue
        vals: list[list[dict[str, Any]]] = [[] for _ in col_defs]
        for it in row:
            # nearest header centre; reject boxes far outside the table x-range
            if it["cx"] < col_defs[0][1] - 12 or it["cx"] > col_defs[-1][2] + 30:
                # text may spill slightly; allow if nearest is within 1.5 columns
                if not centers or min(abs(it["cx"] - c) for c in centers) > 140:
                    continue
            j = min(range(len(centers)), key=lambda k: abs(centers[k] - it["cx"]))
            vals[j].append(it)
        cells: list[Cell] = []
        any_text = False
        for j, (canon, _x0, _x1, _c) in enumerate(col_defs):
            # map OCR column order to the original column index used by header_info
            orig_idx = None
            for idx, cc in header_info.columns.items():
                # header boxes order matches header cells order
                if idx < len(header_boxes) and header_boxes[idx] is not None:
                    pass
            cells.append(Cell(value="", confidence=1.0))
        # Simpler: build row of cells in the original column positions based on canonical field.
        field_cells: dict[str, Cell] = {}
        for j, (canon, _x0, _x1, _c) in enumerate(col_defs):
            bits = sorted(vals[j], key=lambda it: it["x0"])
            text = " ".join(b["text"] for b in bits).strip()
            conf = min((b["confidence"] for b in bits), default=1.0)
            field_cells[canon] = Cell(value=text, confidence=conf)
        row_cells: list[Cell] = []
        for idx in range(full_row_width):
            canon = header_info.columns.get(idx)
            if canon and canon in field_cells:
                row_cells.append(field_cells[canon])
            else:
                row_cells.append(Cell(value="", confidence=1.0))
        if any(clean_text(c.value) for c in row_cells):
            data_rows.append((r_i + 1, row_cells))
    if not data_rows:
        raise ParseError("OCR 找到表头，但未识别到任何数据行。请检查图片是否完整。")
    meta = dict(base_meta or {})
    meta.setdefault("ocr", True)
    pre_hints: dict[str, float] = {}
    for row in rows[:header_i]:
        pre_hints.update(unit_hints_from_row([it["text"] for it in row]))
    if pre_hints:
        meta["unit_hints"] = {**(meta.get("unit_hints") or {}), **pre_hints}
    return [TableSection(header=header_info, data_rows=data_rows, meta=meta, header_row_raw=[clean_text(c.value) for c in header_row_cells])]


def parse_image(
    path: Path,
    supplier_id: int | None,
    supplier_name: str | None,
    file_name: str,
    file_id: int | None,
    mappings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    index = build_alias_index(mappings)
    sections = ocr_image_to_sections(path, index, {"ocr": True, "source": "image"})
    lines, warnings = parse_sections(sections, supplier_id, supplier_name, file_name, file_id)
    if not lines:
        raise ParseError("图片 OCR 完成，但未能生成有效货行，请检查表头/数据是否清晰或手工修正字段映射。")
    used = sorted({tid for sec in sections for tid in sec.header.template_ids})
    return {
        "lines": lines,
        "warnings": warnings,
        "meta": {
            "engine": "rapidocr/tesseract",
            "ocr_used": True,
            "sections": [{
                "columns": {str(k): v for k, v in sections[0].header.columns.items()},
                "matched_by_template": sections[0].header.matched_by_template,
                "template_ids": sections[0].header.template_ids,
                "data_rows": len(sections[0].data_rows),
                "unit_hints": sections[0].meta.get("unit_hints") or {},
                "header_declared_units": {
                    str(idx): sections[0].header.units.get(idx, 1.0)
                    for idx in sorted(sections[0].header.unit_explicit)
                },
                "format_signature": _signature_for_section(sections[0]),
            }],
            "used_template_ids": used,
            "template_reused": any(s.header.matched_by_template for s in sections),
        },
        "learned_aliases": _aliases_learned(sections),
        "signatures": sorted({_signature_for_section(s) for s in sections}),
        "confidence": round(sum(l["confidence"] for l in lines) / len(lines), 3) if lines else 0.0,
    }


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------
def _find_tables_safe(page: Any) -> list[list[list[Any]]]:
    tables: list[list[list[Any]]] = []
    try:
        finder = page.find_tables()
        for tbl in getattr(finder, "tables", []) or []:
            try:
                data = tbl.extract()
            except Exception:
                continue
            if data:
                tables.append(data)
    except Exception:
        pass
    return tables


def _table_to_rows(table: list[list[Any]]) -> list[tuple[int, list[Cell]]]:
    rows: list[tuple[int, list[Cell]]] = []
    for i, row in enumerate(table, start=1):
        vals = [to_text(v) for v in row]
        cells = [Cell(value=v, confidence=0.99) for v in vals]
        while cells and not clean_text(cells[-1].value):
            cells.pop()
        rows.append((i, cells))
    return rows


def _group_words_into_lines(words: list[Any]) -> list[list[dict[str, Any]]]:
    items = []
    for w in words:
        try:
            x0, y0, x1, y1, text = float(w[0]), float(w[1]), float(w[2]), float(w[3]), str(w[4])
        except Exception:
            continue
        if text.strip():
            items.append({"text": text.strip(), "x0": x0, "x1": x1, "y0": y0, "y1": y1, "cy": (y0 + y1) / 2, "cx": (x0 + x1) / 2})
    items.sort(key=lambda it: (it["cy"], it["x0"]))
    lines: list[list[dict[str, Any]]] = []
    means: list[float] = []
    for it in items:
        if lines and abs(it["cy"] - means[-1]) <= 3.0:
            lines[-1].append(it)
            means[-1] = sum(x["cy"] for x in lines[-1]) / len(lines[-1])
        else:
            lines.append([it])
            means.append(it["cy"])
    for line in lines:
        line.sort(key=lambda it: it["x0"])
    return lines


def _words_to_sections(page: Any, index: dict[str, Any], meta: dict[str, Any]) -> list[TableSection]:
    words = page.get_text("words") or []
    lines = _group_words_into_lines(words)
    if not lines:
        return []

    def make_cells(line: list[dict[str, Any]], gap: float = 5.0) -> list[tuple[dict[str, Any], Cell]]:
        groups: list[list[dict[str, Any]]] = []
        for w in line:
            if groups and (w["x0"] - groups[-1][-1]["x1"]) <= gap:
                groups[-1].append(w)
            else:
                groups.append([w])
        out = []
        for g in groups:
            text = " ".join(x["text"] for x in g)
            out.append(({"x0": g[0]["x0"], "x1": g[-1]["x1"], "cx": sum(x["cx"] for x in g) / len(g)}, Cell(value=text, confidence=0.98)))
        return out

    header_i = None
    header_info: HeaderInfo | None = None
    header_cells: list[Cell] = []
    for i, line in enumerate(lines):
        cells = [c for _, c in make_cells(line)]
        hi = analyze_header_row(cells, index)
        if hi is not None and hi.mapped_count >= 2:
            header_i = i
            header_info = hi
            header_cells = cells
            break
    if header_i is None or header_info is None:
        return []
    # column definitions with header cell x centres (mapped columns only)
    header_group_cells = make_cells(lines[header_i])
    # header_info columns are indexed by the cells built with same grouping
    col_defs: list[tuple[str, float]] = []
    seen: set[str] = set()
    for idx, canon in header_info.columns.items():
        if idx < len(header_group_cells) and canon not in seen:
            seen.add(canon)
            col_defs.append((canon, header_group_cells[idx][0]["cx"]))
    col_defs.sort(key=lambda x: x[1])
    if len(col_defs) < 2:
        return []
    centers = [c[1] for c in col_defs]
    data_rows: list[tuple[int, list[Cell]]] = []
    for li in range(header_i + 1, len(lines)):
        cells = make_cells(lines[li])
        texts = [c.value for _, c in cells]
        if not any(t.strip() for t in texts):
            continue
        if analyze_header_row([c for _, c in cells], index) is not None:
            continue
        field_texts: dict[str, list[tuple[float, str]]] = {}
        for (geom, cell) in cells:
            if geom["cx"] < centers[0] - 30 or geom["cx"] > centers[-1] + 120:
                continue
            j = min(range(len(centers)), key=lambda k: abs(centers[k] - geom["cx"]))
            field_texts.setdefault(col_defs[j][0], []).append((geom["x0"], cell.value))
        if not field_texts:
            continue
        # build row in original header column order; map by field
        by_field = {f: " ".join(t for _, t in sorted(vals)) for f, vals in field_texts.items()}
        row_cells: list[Cell] = []
        for idx in range(len(header_cells)):
            f = header_info.columns.get(idx)
            row_cells.append(Cell(value=by_field.get(f, "") if f else "", confidence=0.98))
        if any(clean_text(c.value) for c in row_cells):
            data_rows.append((li + 1, row_cells))
    if not data_rows:
        return []
    header_row_raw = [clean_text(c.value) for c in header_cells]
    return [TableSection(header=header_info, data_rows=data_rows, meta=dict(meta), header_row_raw=header_row_raw)]


def parse_pdf(
    path: Path,
    supplier_id: int | None,
    supplier_name: str | None,
    file_name: str,
    file_id: int | None,
    mappings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if fitz is None:
        raise ParseError("PDF 解析需要 PyMuPDF，但当前环境未安装。")
    index = build_alias_index(mappings)
    try:
        doc = fitz.open(str(path))
    except Exception as exc:
        raise ParseError(f"PDF 文件无法打开：{exc}") from exc
    all_sections: list[TableSection] = []
    ocr_used = False
    pages_with_lines: set[int] = set()
    page_count = len(doc)
    for page_index in range(page_count):
        page = doc.load_page(page_index)
        page_no = page_index + 1
        text = page.get_text("text") or ""
        page_hints = unit_hints_from_text(text)
        page_sections: list[TableSection] = []
        tables = _find_tables_safe(page)
        for t_idx, table in enumerate(tables, start=1):
            rows = _table_to_rows(table)
            secs = extract_sections_from_rows(rows, index, {"page": page_no, "table": t_idx, "source": "pdf_table"})
            page_sections.extend(secs)
        # parseable rows from tables, but sometimes table extraction returns only header rows
        has_data = any(sec.data_rows for sec in page_sections)
        if not has_data:
            # try positional word grid on text-based pages
            word_secs = _words_to_sections(page, index, {"page": page_no, "source": "pdf_text"})
            if any(sec.data_rows for sec in word_secs):
                page_sections = word_secs
                has_data = True
        if not has_data and (len(text.strip()) < 80 or page.get_images()):
            # scanned page / image-based page: rasterise and OCR
            try:
                pix = page.get_pixmap(matrix=fitz.Matrix(2.0, 2.0), alpha=False)
                tmp_fd, tmp_name = tempfile.mkstemp(suffix=".png")
                try:
                    import os
                    os.close(tmp_fd)
                    pix.save(tmp_name)
                    ocr_secs = ocr_image_to_sections(Path(tmp_name), index, {"page": page_no, "ocr": True, "source": "pdf_ocr"})
                    for s in ocr_secs:
                        s.meta["page"] = page_no
                        s.meta["source"] = "pdf_ocr"
                    page_sections = ocr_secs
                    ocr_used = True
                finally:
                    try:
                        Path(tmp_name).unlink(missing_ok=True)
                    except Exception:
                        pass
            except ParseError:
                if not page_sections:
                    continue
                raise
        for sec in page_sections:
            if page_hints:
                # Table-local captions win; page-level caption is a fallback for tables that lack one.
                sec.meta["unit_hints"] = {**page_hints, **(sec.meta.get("unit_hints") or {})}
            if sec.data_rows:
                pages_with_lines.add(page_no)
                all_sections.append(sec)
    if not all_sections:
        raise ParseError(
            "PDF 中未识别到有效货行。若为扫描件，请确认图片清晰度；若为文本型 PDF，请确认包含可识别的表头"
            "（如 产品名称/货号、箱数、单箱长宽高、毛重）。"
        )
    lines, warnings = parse_sections(all_sections, supplier_id, supplier_name, file_name, file_id)
    if not lines:
        raise ParseError("PDF 已识别到表头，但未生成有效货行，请检查 PDF 内容或字段映射。")
    used = sorted({tid for sec in all_sections for tid in sec.header.template_ids})
    sec_infos = [
        {
            "page": s.meta.get("page"), "table": s.meta.get("table"), "source": s.meta.get("source"),
            "header_row_no": s.meta.get("header_row_no"),
            "columns": {str(k): v for k, v in s.header.columns.items()},
            "matched_by_template": s.header.matched_by_template,
            "template_ids": s.header.template_ids,
            "data_rows": len(s.data_rows),
            "unit_hints": s.meta.get("unit_hints") or {},
            "header_declared_units": {
                str(idx): s.header.units.get(idx, 1.0)
                for idx in sorted(s.header.unit_explicit)
            },
            "format_signature": _signature_for_section(s),
            "raw_headers": [clean_text(c) for c in s.header_row_raw],
        }
        for s in all_sections
    ]
    return {
        "lines": lines,
        "warnings": warnings,
        "meta": {
            "engine": "pymupdf+rapidocr" if ocr_used else "pymupdf",
            "ocr_used": ocr_used,
            "page_count": page_count,
            "sections": sec_infos,
            "used_template_ids": used,
            "template_reused": any(s.header.matched_by_template for s in all_sections),
        },
        "learned_aliases": _aliases_learned(all_sections),
        "signatures": sorted({_signature_for_section(s) for s in all_sections}),
        "confidence": round(sum(l["confidence"] for l in lines) / len(lines), 3) if lines else 0.0,
    }


def parse_document(
    path: Path,
    file_type: str,
    ext: str,
    supplier_id: int | None,
    supplier_name: str | None,
    file_name: str,
    file_id: int | None = None,
    mappings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if file_type == "excel":
        return parse_excel(path, ext, supplier_id, supplier_name, file_name, file_id, mappings)
    if file_type == "pdf":
        return parse_pdf(path, supplier_id, supplier_name, file_name, file_id, mappings)
    if file_type == "image":
        return parse_image(path, supplier_id, supplier_name, file_name, file_id, mappings)
    raise ParseError(f"不支持的文件类型：{file_type}")


def allowed_extensions() -> set[str]:
    return {".xlsx", ".xlsm", ".xls", ".pdf", ".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}


def classify_extension(filename: str) -> tuple[str | None, str]:
    ext = Path(filename).suffix.lower()
    if ext in (".xlsx", ".xlsm", ".xls"):
        return "excel", ext
    if ext == ".pdf":
        return "pdf", ext
    if ext in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"):
        return "image", ext
    return None, ext
