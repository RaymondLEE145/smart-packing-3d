"""Unified packing list: our own canonical format, overlay totals, templates, samples."""
from __future__ import annotations

from collections import OrderedDict
from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from ..models import CargoLine
from .excel_common import (
    BLUE_SOFT, BODY_FONT, BOLD_FONT, BORDER, COPPER, GREEN_FILL, HEADER_FILL, HEADER_FONT, LEFT_CENTER,
    NAVY, RED_FILL, STONE, WRAP_TOP, YELLOW_FILL, add_notes_sheet, setup_header, style_body, write_table,
)
from .line_logic import blocking_reasons

UNIFIED_HEADERS = [
    "序号", "供应商", "产品名称", "货号/型号", "每箱件数", "箱数", "单箱长(cm)", "单箱宽(cm)", "单箱高(cm)",
    "单箱毛重(kg)", "行总体积(CBM)", "行总重量(kg)", "卸货港", "是否可堆叠", "允许水平旋转90°", "是否可倒置",
    "箱号", "识别状态", "置信度", "来源文件", "原始行号/位置", "人工修正", "备注",
]
UNIFIED_WIDTHS = [6, 16, 26, 16, 9, 8, 12, 12, 12, 12, 13, 13, 12, 11, 15, 11, 12, 24, 9, 28, 18, 18, 50]

FIELD_CN = {
    "product_name": "产品名称", "item_no": "货号", "pcs_per_carton": "每箱件数", "carton_count": "箱数",
    "length_cm": "长", "width_cm": "宽", "height_cm": "高", "gross_weight_kg": "单箱毛重",
    "line_volume_cbm": "行总体积", "line_weight_kg": "行总重量", "dimensions": "尺寸",
}


def _source_position(line: CargoLine) -> str:
    refs = line.source_refs or []
    parts: list[str] = []
    for ref in refs:
        seg = []
        if ref.get("sheet"):
            seg.append(f"{ref['sheet']}!")
        if ref.get("page"):
            seg.append(f"第{ref['page']}页")
        if ref.get("table"):
            seg.append(f"表{ref['table']}")
        if ref.get("row_no") is not None:
            seg.append(f"第{ref['row_no']}行")
        if seg:
            s = "".join(seg)
            if s not in parts:
                parts.append(s)
    return "；".join(parts) if parts else (f"第{line.source_row_no}行" if line.source_row_no else "")


def source_file_names(line: CargoLine) -> list[str]:
    out: list[str] = []
    for ref in line.source_refs or []:
        n = ref.get("file_name")
        if n and n not in out:
            out.append(n)
    if not out and line.upload_file is not None:
        out.append(line.upload_file.original_filename)
    return out


def line_status_text(line: CargoLine) -> str:
    reasons = blocking_reasons(line)
    if reasons:
        return "待处理：" + "；".join(r["message"] for r in reasons)
    if line.needs_review:
        return "已可装柜，但仍有待核对项"
    return "可装柜"


def unified_row(line: CargoLine, index: int, supplier_name: str, source_file: str | None = None) -> list[Any]:
    refs = line.source_refs or []
    files = source_file_names(line)
    primary_file = source_file or (files[0] if files else "")
    warnings = [w.get("message", "") for w in (line.warnings or []) if w.get("message")]
    notes = "；".join(warnings)[:1800]
    low_fields = [FIELD_CN.get(f, f) for f in (line.low_confidence_fields or [])]
    extra_status = []
    if line.low_confidence_fields:
        extra_status.append("低置信度字段：" + "、".join(low_fields))
    if line.carton_count_inferred and not line.carton_count_confirmed:
        extra_status.append("箱数待确认")
    status = line_status_text(line) + ("；" + "；".join(extra_status) if extra_status else "")
    manual = ""
    if line.manual_corrected:
        fields = [FIELD_CN.get(f, f) for f in (line.manual_fields or []) if f not in ("volume_basis", "weight_basis", "carton_count_confirmed")]
        manual = "是" + ("（" + "、".join(fields) + "）" if fields else "")
    else:
        manual = "否"
    return [
        index, supplier_name, line.product_name or "", line.item_no or "", line.pcs_per_carton, int(line.carton_count or 0),
        line.length_cm, line.width_cm, line.height_cm, line.gross_weight_kg, line.line_volume_cbm, line.line_weight_kg,
        line.unload_port or "", "是" if line.stackable else "否", "是" if line.allow_rotate_90 else "否",
        "是" if line.allow_invert else "否", line.carton_no or "", status,
        round(float(line.confidence), 3) if line.confidence is not None else None,
        "；".join(files), _source_position(line), manual, notes,
    ]


def _summary_rows(lines: list[CargoLine]) -> list[list[Any]]:
    groups: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
    for line in lines:
        sname = line.supplier.name if getattr(line, "supplier", None) is not None else f"供应商{line.supplier_id}"
        g = groups.setdefault(sname, {"line_count": 0, "cartons": 0, "volume": 0.0, "weight": 0.0, "issues": 0})
        g["line_count"] += 1
        g["cartons"] += int(line.carton_count or 0)
        g["volume"] += float(line.line_volume_cbm or 0)
        g["weight"] += float(line.line_weight_kg or 0)
        if line.needs_review:
            g["issues"] += 1
    total_vol = sum(g["volume"] for g in groups.values()) or 1
    rows = []
    for sname, g in groups.items():
        rows.append([sname, g["line_count"], g["cartons"], round(g["volume"], 4), round(g["weight"], 2), f"{g['volume']/total_vol*100:.1f}%", g["issues"]])
    rows.append(["合计", sum(g["line_count"] for g in groups.values()), sum(g["cartons"] for g in groups.values()),
                 round(sum(g["volume"] for g in groups.values()), 4), round(sum(g["weight"] for g in groups.values()), 2), "100.0%",
                 sum(g["issues"] for g in groups.values())])
    return rows


def _style_main_sheet(ws: Any, n_rows: int) -> None:
    for r in range(2, n_rows + 1):
        for c in range(1, len(UNIFIED_HEADERS) + 1):
            cell = ws.cell(row=r, column=c)
            cell.font = BODY_FONT
            cell.border = BORDER
            cell.alignment = WRAP_TOP
        status = str(ws.cell(row=r, column=18).value or "")
        if status.startswith("待处理"):
            fill = PatternFill("solid", fgColor=YELLOW_FILL)
            for c in range(1, len(UNIFIED_HEADERS) + 1):
                ws.cell(row=r, column=c).fill = fill
    for r in range(2, n_rows + 1):
        ws.row_dimensions[r].height = 28


def build_unified_workbook(lines: list[CargoLine], shipment_name: str = "") -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "统一箱单汇总"
    sorted_lines = sorted(lines, key=lambda l: (l.supplier_id, l.id))
    rows = []
    for idx, line in enumerate(sorted_lines, start=1):
        sname = line.supplier.name if getattr(line, "supplier", None) is not None else f"供应商{line.supplier_id}"
        rows.append(unified_row(line, idx, sname))
    last = write_table(ws, UNIFIED_HEADERS, rows, UNIFIED_WIDTHS)
    _style_main_sheet(ws, last)
    # supplier band fills to make the overlay grouping visible
    current_supplier = None
    band_index = 0
    for r in range(2, last + 1):
        sup = ws.cell(row=r, column=2).value
        if sup != current_supplier:
            current_supplier = sup
            band_index += 1
        if band_index % 2 == 0:
            for c in (1, 2):
                cell = ws.cell(row=r, column=c)
                cell.fill = PatternFill("solid", fgColor=BLUE_SOFT)
                cell.font = BOLD_FONT
    # supplier overlay summary
    ws2 = wb.create_sheet("供应商汇总")
    headers2 = ["供应商", "产品行数", "总箱数", "总体积(CBM)", "总重量(kg)", "体积占比", "待处理行数"]
    wb_rows = _summary_rows(sorted_lines)
    last2 = write_table(ws2, headers2, wb_rows, [22, 10, 10, 14, 14, 11, 12])
    style_body(ws2, 2, last2, len(headers2))
    for c in range(1, len(headers2) + 1):
        ws2.cell(row=last2, column=c).font = BOLD_FONT
        ws2.cell(row=last2, column=c).fill = PatternFill("solid", fgColor=STONE)
    # provenance sheet
    ws3 = wb.create_sheet("来源追溯")
    headers3 = ["序号", "供应商", "产品名称", "货号", "来源文件", "原始位置", "置信度", "低置信度字段", "人工修正标记", "箱数确认", "待确认/警告"]
    rows3 = []
    for idx, line in enumerate(sorted_lines, start=1):
        sname = line.supplier.name if getattr(line, "supplier", None) is not None else f"供应商{line.supplier_id}"
        files = "；".join(source_file_names(line))
        ws_warn = "；".join(w.get("message", "") for w in (line.warnings or []) if w.get("message"))
        low = "、".join(FIELD_CN.get(f, f) for f in (line.low_confidence_fields or []))
        rows3.append([
            idx, sname, line.product_name, line.item_no or "", files, _source_position(line),
            round(float(line.confidence), 3) if line.confidence is not None else None, low,
            "是" if line.manual_corrected else "否",
            ("已确认" if line.carton_count_confirmed else ("推断待确认" if line.carton_count_inferred else "待确认")),
            ws_warn[:2000],
        ])
    write_table(ws3, headers3, rows3, [6, 18, 26, 16, 34, 20, 9, 22, 14, 12, 70])
    style_body(ws3, 2, max(2, ws3.max_row), len(headers3))
    # instructions
    ws4 = wb.create_sheet("填写说明")
    add_notes_sheet(ws4, "填写说明", [
        "这是系统“统一箱单汇总”格式：每个供应商的货行按供应商分组保留，并在“供应商汇总”表中叠加汇总箱数、体积和重量。",
        "“统一箱单汇总”首行是字段名，第二行起每行是一条货行；可以在此格式上直接修改后重新上传（系统支持把本格式识别为供应商箱单）。",
        "每箱件数 = 每箱内装的产品件数；箱数 = 该货行的外箱数量。系统会用 箱数 × 单箱长×宽×高 推算行总体积，用 箱数 × 单箱毛重 推算行总重量。",
        "如果行总体积/行总重量与推算值不一致，系统会显式报冲突，必须在货行编辑中选择采用“标注值”或“推算值”。",
        "仅有总件数没有箱数时，系统会尝试用 总件数 ÷ 每箱件数 推断箱数，但箱数会标记为“待确认”，确认前不能进入3D装柜。",
        "低置信度字段（例如图片OCR识别不稳的数字）会用灰底标出，请逐项核对；人工修正后会记录在来源追溯中。",
        "不同供应商的数据严格隔离：同一批次内同一供应商的同品名/货号/箱号且规格一致的行会合并叠加；不同供应商即使品名相同也不会合并。",
        "来源文件、原始行号、置信度和人工修正标记会随统一箱单和装柜Excel一起导出，便于追溯。",
        f"批次：{shipment_name or '当前批次'}；统一箱单由系统后端生成。",
    ])
    ws4.auto_filter.ref = f"A1:B{max(1, ws4.max_row)}"
    for name in ("统一箱单汇总", "供应商汇总", "来源追溯", "填写说明"):
        wb[name].sheet_view.showGridLines = False
    for sh in wb.worksheets:
        if sh.freeze_panes is None:
            sh.freeze_panes = "A2"
        if sh.auto_filter.ref is None:
            sh.auto_filter.ref = f"A1:{sh.cell(row=1, column=max(1, sh.max_column)).coordinate}"
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Blank unified input template ("my packing list format")
# ---------------------------------------------------------------------------
def build_unified_template() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "统一箱单汇总"
    last = write_table(ws, UNIFIED_HEADERS, [], UNIFIED_WIDTHS)
    style_body(ws, 2, max(2, last), len(UNIFIED_HEADERS))
    ws2 = wb.create_sheet("填写说明")
    add_notes_sheet(ws2, "填写说明", [
        "这是 GlobalVertical 统一箱单格式模板，可直接把供应商数据转录到“统一箱单汇总”工作表，也可上传给本系统再次识别。",
        "每行一条货行；同一供应商多文件/多行会在系统内叠加汇总；不同供应商严格隔离。",
        "必填建议：供应商、产品名称（或货号/型号）、每箱件数、箱数、单箱长/宽/高(cm)、单箱毛重(kg)、卸货港。",
        "行总体积(CBM)与行总重量(kg)如不填，系统将按 箱数×单箱尺寸/重量 自动推算；如填写但与推算冲突，必须人工选择采用值。",
        "识别状态、置信度、来源文件、原始行号/位置、人工修正、备注为追溯列，上传时可留空，系统会自动回填。",
        "规格单位统一为厘米(cm)、千克(kg)、立方米(CBM)。如果原始箱单使用毫米、米、英寸、克、磅等，系统会在识别时换算。",
    ])
    for sh in wb.worksheets:
        sh.sheet_view.showGridLines = False
        sh.freeze_panes = "A2"
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Example supplier packing list (deliberately heterogeneous headers)
# ---------------------------------------------------------------------------
SAMPLE_SUPPLIER_HEADERS = [
    "产品名称", "货号", "每箱件数", "箱数", "单箱长(cm)", "单箱宽(cm)", "单箱高(cm)", "单箱毛重(kg)",
    "行总体积(CBM)", "行总重量(kg)", "卸货港", "箱号", "是否可堆叠", "允许水平旋转90°", "是否可倒置", "备注",
]
SAMPLE_SUPPLIER_ROWS = [
    ["折叠餐椅", "CH-100", 2, 30, 100, 60, 50, 24, 9.0, 720, "墨尔本", "1-30", "是", "是", "否", "彩盒+外箱"],
    ["实木餐桌", "TB-200", 1, 12, 150, 90, 25, 38, 4.05, 456, "墨尔本", "31-42", "是", "是", "否", "台面不可倒置"],
    ["布艺沙发", "SF-300", 1, 8, 160, 95, 85, 55, 10.336, 440, "悉尼", "43-50", "是", "否", "否", "不可横放"],
    ["金属置物架", "RK-400", 2, 24, 110, 50, 40, 18, 5.28, 432, "悉尼", "51-74", "是", "是", "否", "拆装发货"],
    ["陶瓷餐具套装", "CW-500", 4, 12, 60, 45, 40, 22, 1.296, 264, "布里斯班", "75-86", "否", "是", "否", "易碎，不可承压"],
    ["户外遮阳伞", "UM-600", 1, 18, 160, 25, 25, 10, 1.8, 180, "布里斯班", "87-104", "是", "是", "是", "可倒置"],
]


def build_blank_supplier_template() -> bytes:
    """Empty supplier template (headers + instructions only; no reference rows/data)."""
    wb = Workbook()
    ws = wb.active
    ws.title = "供应商箱单"
    widths = [22, 10, 9, 8, 11, 11, 11, 12, 13, 13, 10, 10, 10, 15, 10, 20]
    write_table(ws, SAMPLE_SUPPLIER_HEADERS, [], widths)
    style_body(ws, 2, 1, len(SAMPLE_SUPPLIER_HEADERS))
    ws2 = wb.create_sheet("填写说明")
    add_notes_sheet(ws2, "填写说明", [
        "这是空白箱单模板，不包含任何示例业务数据；请从第 2 行开始填写你实际供应商的货物。",
        "常用字段：产品名称或货号、每箱件数、箱数、单箱长/宽/高、单箱毛重；行总体积/行总重量可选。",
        "带单位表头（如 单箱长(mm)、单箱毛重(g)、行总体积(CBM)）都可以识别并在后端统一换算为 cm / kg / CBM。",
        "如果供应商使用别的列名（例如 PCS/CTN、CTNS、G.W.、Carton Size），可直接上传原始文件：第一次识别后系统会为该供应商自动保存字段别名映射，下次优先复用；也可以在前端“模板映射”里手工补充别名。",
        "同一供应商可以继续上传第二份格式不同/列名不同的箱单，只要品名或货号+箱号一致且规格一致，就会合并汇总；不同供应商的数据不会合并。",
        "注意：只有总件数时，系统会按每箱件数推断箱数并标记“待确认”，确认前不能进入 3D；标注总体积/总重量与推算值不一致时，必须人工选择采用标注值或推算值。",
    ])
    for sh in wb.worksheets:
        sh.sheet_view.showGridLines = False
        sh.freeze_panes = "A2"
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_sample_supplier_template() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "供应商箱单（示例）"
    widths = [22, 10, 9, 8, 11, 11, 11, 12, 13, 13, 10, 10, 10, 15, 10, 20]
    write_table(ws, SAMPLE_SUPPLIER_HEADERS, SAMPLE_SUPPLIER_ROWS, widths)
    style_body(ws, 2, ws.max_row, len(SAMPLE_SUPPLIER_HEADERS))
    for r in range(2, ws.max_row + 1):
        ws.row_dimensions[r].height = 22
    ws2 = wb.create_sheet("填写说明")
    add_notes_sheet(ws2, "填写说明", [
        "这是一个“供应商原始箱单”示例模板，故意使用了 产品名称/货号/每箱件数/箱数/单箱长宽高/毛重/总体积/总重量 等常见字段。",
        "带单位表头（如 单箱长(mm)、单箱毛重(g)、行总体积(CBM)）都可以识别并在后端统一换算为 cm / kg / CBM。",
        "如果供应商使用别的列名（例如 PCS/CTN、CTNS、G.W.、Carton Size），可直接上传原始文件：第一次识别后系统会为该供应商自动保存字段别名映射，下次优先复用；也可以在前端“模板映射”里手工补充别名。",
        "示例共 6 行、104 箱、约 31.76 CBM、约 2492 kg，上传后推荐通常为 1×40GP，可继续测试装柜和 Excel 导出。",
        "如需测试扫描件/图片 OCR，请上传清晰的表格图片（表头和数据完整）；低置信度字段会标灰并需要人工确认。",
        "注意：本示例演示“叠加汇总”：同一供应商可以继续上传第二份格式不同/列名不同的箱单，只要品名或货号+箱号一致且规格一致，就会与已有行合并汇总；不同供应商的数据不会合并。",
    ])
    for sh in wb.worksheets:
        sh.sheet_view.showGridLines = False
        sh.freeze_panes = "A2"
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
