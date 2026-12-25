"""Multi-sheet, operator-friendly Excel export for a packing plan."""
from __future__ import annotations

import math
from collections import defaultdict
from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..models import CargoLine
from .excel_common import (
    BLUE_SOFT, BODY_FONT, BOLD_FONT, BORDER, COPPER, GREEN_FILL, LEFT_CENTER, NAVY, RED_FILL, STONE,
    WRAP_CENTER, WRAP_TOP, YELLOW_FILL, add_notes_sheet, safe_sheet_title, setup_header, style_body, write_table,
)
from .serializers import iso, plan_detail
from .unified import UNIFIED_HEADERS, UNIFIED_WIDTHS, unified_row, _style_main_sheet

HEALTH_CN = {"green": "绿（健康）", "yellow": "黄（需关注）", "red": "红（异常）"}
HEALTH_FILL = {"green": GREEN_FILL, "yellow": YELLOW_FILL, "red": RED_FILL}
SOURCE_CN = {"declared": "箱单标注值", "derived": "推算值", "conflict": "冲突（待选择）", "none": "缺失"}


def _source_backend(line: CargoLine) -> str:
    files = []
    for ref in line.source_refs or []:
        n = ref.get("file_name")
        if n and n not in files:
            files.append(n)
    if not files and getattr(line, "upload_file", None) is not None:
        files.append(line.upload_file.original_filename)
    return "；".join(files)


def _source_position(line: CargoLine) -> str:
    parts = []
    for ref in line.source_refs or []:
        seg = []
        if ref.get("sheet"):
            seg.append(f"{ref['sheet']}!")
        if ref.get("page"):
            seg.append(f"第{ref['page']}页")
        if ref.get("table"):
            seg.append(f"表{ref['table']}")
        if ref.get("row_no") is not None:
            seg.append(f"第{ref['row_no']}行")
        s = "".join(seg)
        if s and s not in parts:
            parts.append(s)
    return "；".join(parts) or (f"第{line.source_row_no}行" if line.source_row_no else "")


def _dim_text(l: float | None, w: float | None, h: float | None) -> str:
    def f(x: float | None) -> str:
        if x is None:
            return "-"
        return f"{x:g}" if abs(x - round(x)) < 1e-6 else f"{x:.2f}"
    return f"{f(l)}×{f(w)}×{f(h)}"


def _pct(x: float | None) -> str:
    return f"{(x or 0) * 100:.1f}%"


def _margin_note(item: dict[str, Any]) -> str:
    if item.get("stack_confirm"):
        return "需确认堆码强度：" + (item.get("stack_note") or "下方箱体不可堆叠或超过层数上限")
    if item.get("stackable"):
        return "可堆叠（已按底部支撑与层数校验）"
    return "本箱不可堆叠（顺序表已限制其上方不压货，若见到需确认标记请核对）"


def _stack_for_export(item: dict[str, Any]) -> str:
    # Items above a non-stackable carton carry the confirm flag. For non-stackable cartons
    # themselves we state the property plainly.
    return _margin_note(item)


def _container_summary_rows(res: dict[str, Any]) -> list[list[Any]]:
    containers = res["containers"]
    unpacked_total = res["summary_stats"]["total_unpacked_cartons"]
    rows: list[list[Any]] = []
    for c in containers:
        cg = c.get("cg") or {}
        cg_ok = "通过" if cg.get("within_limits", True) else "黄色警告"
        reasons = "；".join(c.get("health_reasons") or [])
        rows.append([
            c["code"], 1, c["nominal_volume_cbm"], c["effective_volume_cbm"], c["loaded_volume_cbm"],
            _pct(c["volume_utilization"]), c["loaded_weight_kg"], _pct(c["weight_utilization"]),
            c["loaded_carton_count"], 0, HEALTH_CN.get(c["health"], c["health"]), c["container_no"],
            _pct(c["effective_utilization"]), cg_ok, reasons,
        ])
    if containers:
        total_nominal = sum(c["nominal_volume_cbm"] for c in containers)
        total_eff = sum(c["effective_volume_cbm"] for c in containers)
        total_vol = sum(c["loaded_volume_cbm"] for c in containers)
        total_wt = sum(c["loaded_weight_kg"] for c in containers)
        payload_total = sum(c["max_payload_kg"] for c in containers)
        rows.append([
            "合计 / 未装入", len(containers), round(total_nominal, 2), round(total_eff, 2), round(total_vol, 4),
            _pct(total_vol / total_nominal if total_nominal else 0), round(total_wt, 2),
            _pct(total_wt / payload_total if payload_total else 0), sum(c["loaded_carton_count"] for c in containers),
            unpacked_total, HEALTH_CN.get(res["summary_stats"]["overall_health"], ""), "—", "—", "—",
            "未装入箱数包含 LCL 剩余、尺寸超限、待确认/冲突货行与未装完箱数；详见“未装入或LCL货物清单”。",
        ])
    return rows


def _topview_sheet(wb: Workbook, res: dict[str, Any]) -> None:
    ws = wb.create_sheet("分层俯视图")
    containers = {c["container_no"]: c for c in res["containers"]}
    packed_by_c = defaultdict(list)
    for it in res["packed_items"]:
        packed_by_c[it["container_no"]].append(it)
    bin_size = 50.0
    # columns from the largest container length
    max_len = max((c["inner_length_cm"] for c in res["containers"]), default=1203.0)
    nx = max(1, int(math.ceil(max_len / bin_size - 1e-9)))
    headers = ["集装箱编号", "层号", "本层高度区间(cm)", "距左侧区间(cm)"] + [f"X {int(i*bin_size)}-{int((i+1)*bin_size)}cm" for i in range(nx)]
    widths = [13, 7, 18, 18] + [7.5] * nx
    setup_header(ws, headers, widths)
    r = 2
    for c in res["containers"]:
        items = packed_by_c.get(c["container_no"], [])
        ny = max(1, int(math.ceil(c["inner_width_cm"] / bin_size - 1e-9)))
        layers = sorted({it["layer_no"] for it in items})
        for layer in layers:
            layer_items = [it for it in items if it["layer_no"] == layer]
            z0 = min(it["z_cm"] for it in layer_items)
            z1 = max(it["z_cm"] + it["height_cm"] for it in layer_items)
            for yi in range(ny):
                ws.cell(row=r, column=1, value=c["container_no"] if yi == 0 else "")
                ws.cell(row=r, column=2, value=f"第{layer}层" if yi == 0 else "")
                ws.cell(row=r, column=3, value=f"{z0:g}–{z1:g}" if yi == 0 else "")
                y0, y1 = yi * bin_size, min((yi + 1) * bin_size, c["inner_width_cm"])
                ws.cell(row=r, column=4, value=f"{y0:g}–{y1:g}")
                for xi in range(nx):
                    x0, x1 = xi * bin_size, min((xi + 1) * bin_size, c["inner_length_cm"])
                    if x0 >= c["inner_length_cm"]:
                        val = ""
                    else:
                        hits: list[int] = []
                        for it in sorted(layer_items, key=lambda z: z["step_no"]):
                            ix0, ix1 = it["x_cm"], it["x_cm"] + it["length_cm"]
                            iy0, iy1 = it["y_cm"], it["y_cm"] + it["width_cm"]
                            if min(x1, ix1) - max(x0, ix0) > 1e-6 and min(y1, iy1) - max(y0, iy0) > 1e-6:
                                hits.append(it["step_no"])
                        val = "/".join(str(s) for s in hits) if hits else ""
                    cell = ws.cell(row=r, column=5 + xi, value=val)
                    if val:
                        cell.fill = PatternFill("solid", fgColor=BLUE_SOFT)
                        cell.font = Font(name="微软雅黑", bold=True, color=NAVY, size=9)
                        cell.alignment = WRAP_CENTER
                for cc in range(1, 5 + nx):
                    cell = ws.cell(row=r, column=cc)
                    cell.border = BORDER
                    if cc <= 4:
                        cell.font = BODY_FONT if cc == 4 else BOLD_FONT
                        cell.alignment = LEFT_CENTER
                r += 1
        # spacer row between containers
        if layers:
            r += 1
    if r == 2:
        ws.cell(row=2, column=1, value="尚无装柜结果，请先执行3D装柜。")
        for cc in range(1, 5 + nx):
            ws.cell(row=2, column=cc).border = BORDER
    ws.auto_filter.ref = f"A1:{get_column_letter(4 + nx)}{max(1, r - 1)}"
    ws.freeze_panes = "A2"


def _instructions_summary(res: dict[str, Any], rec: dict[str, Any], doc_label: str) -> list[list[Any]]:
    A = rec["strategies"]["A"]
    B = rec["strategies"]["B"]
    selected = res["selected_strategy"] or "A"
    chosen = rec["strategies"].get(selected, A)
    packed = res["status"] == "packed"
    lcl = res["lcl_summary"] or {}
    stats = res["summary_stats"]
    rows: list[list[Any]] = []
    rows.append(["方案名称", res["name"]])
    rows.append(["所属批次", res["shipment_name"]])
    if packed:
        rows.append(["一句话结论", f"按【方案{selected} {chosen['label']}】执行：实际装柜 {res['packed_label'] or '0 个柜'}，装入 {stats['total_loaded_cartons']} 箱 / {stats['total_loaded_volume_cbm']:.2f} CBM / {stats['total_loaded_weight_kg']:,.0f} kg。" + (lcl.get("message") or "全部货物均已装入。")])
    else:
        rows.append(["一句话结论", f"当前仅完成箱型推荐，尚未执行3D装柜。方案A：{A['summary']} 方案B：{B['summary']}"])
    rows.append(["方案A（小柜优先）推荐结论", A["summary"]])
    rows.append(["方案A 规则", "从全部待装货物开始先试20GP；装不下全部剩余则试40GP，再试40HQ；若40HQ也装不下全部剩余，就分配1个40HQ并扣除实际可装入部分，再回到20GP开始循环；剩余体积低于LCL阈值时建议走LCL。"])
    rows.append(["方案B（最少箱数/成本优先）推荐结论", B["summary"]])
    rows.append(["方案B 规则", "优先用最少的整柜数量装完可装货物；单柜可装完时选成本最低/容积最贴近的箱型，多柜时优先大柜；若填了各箱型包箱价，则按每CBM成本比较选择；剩余低于LCL阈值同样输出走LCL。"])
    rows.append(["方案对比", f"方案A：{rec['comparison']['A']['container_label']}，LCL {rec['comparison']['A']['lcl_volume_cbm']:.2f} CBM；方案B：{rec['comparison']['B']['container_label']}，LCL {rec['comparison']['B']['lcl_volume_cbm']:.2f} CBM。请结合成本、时效和现场装柜条件选择。"])
    if packed:
        rows.append(["实际执行方案", f"方案{selected} {chosen['label']}；实际装柜结果：{res['packed_label'] or '无柜'}，{stats['total_loaded_carton_count'] if 'total_loaded_carton_count' in stats else stats['total_loaded_cartons']} 箱。"])
    else:
        rows.append(["实际执行方案", f"尚未装柜（当前标记为方案{selected}，请执行 POST /api/plans/{res['id']}/pack）"])
    rows.append(["总装入情况", f"装入 {stats['total_loaded_cartons']} 箱；实际装入体积 {stats['total_loaded_volume_cbm']:.4f} CBM；实际装入重量 {stats['total_loaded_weight_kg']:,.2f} kg；总未装入 {stats['total_unpacked_cartons']} 箱。"])
    if lcl.get("recommended"):
        rows.append(["转LCL情况", f"建议剩余货物走 LCL：{lcl.get('volume_cbm', 0):.4f} CBM / {lcl.get('weight_kg', 0):,.2f} kg / {lcl.get('carton_count', 0)} 箱；LCL计费体积 {lcl.get('chargeable_cbm', 0):.2f} CBM（{lcl.get('chargeable_basis', '')}）" + (f"；按单价粗略估算 {lcl.get('estimated_cost'):,.2f}" if lcl.get("estimated_cost") is not None else "；未填 LCL 单价，未估算金额") + "。"])
        wb = lcl.get("weight_branch")
        if wb:
            rows.append(["重量修正分支", wb.get("message", "") + " 触发原因：" + "；".join(wb.get("reasons", [])) + f"。LCL估算：{wb.get('lcl', {}).get('estimated_cost') if wb.get('lcl', {}).get('estimated_cost') is not None else '未填单价'}；1×20GP整柜估算：{wb.get('one_20gp', {}).get('estimated_cost') if wb.get('one_20gp', {}).get('estimated_cost') is not None else '未填包箱价'}；1×20GP是否可装下：{'是' if wb.get('one_20gp', {}).get('feasible') else '否'}。{wb.get('one_20gp', {}).get('note', '')}"])
    else:
        rows.append(["转LCL情况", "无：剩余货物为 0，或仍有未装完货物但体积未低于 LCL 阈值；请查看“未装入或LCL货物清单”。"])
    rows.append(["箱子尺寸/重量合计说明", "每个箱子均按单箱外包装长宽高(cm)独立建模；装柜顺序按从柜尾向柜门、自下而上；默认重货/大箱优先；如启用卸货港顺序或供应商分区，会在顺序表备注和“装柜分区”列说明调整原因。"])
    cost = res.get("cost_summary") or chosen.get("cost")
    if cost:
        rows.append(["成本估算（用户输入单价）", f"整柜估算：{cost.get('containers_cost') if cost.get('containers_cost') is not None else '部分箱型未填价'}；LCL估算：{cost.get('lcl_cost') if cost.get('lcl_cost') is not None else '未填LCL单价或无需LCL'}；合计估算：{cost.get('estimated_total') if cost.get('estimated_total') is not None else '信息不完整，无法合计'}。{cost.get('currency', '')}。所有金额为粗略估算，实际以报价为准。"])
    else:
        rows.append(["成本估算（用户输入单价）", "未填写 LCL 单价/包箱价，本表不做任何金额推断。可在推荐时填写 LCL 每CBM单价和20GP包箱价进行粗略对比。"])
    warns = [w.get("message", "") for w in (res.get("warnings") or []) if w.get("message")]
    rows.append(["健康度与提醒", " | ".join(warns) if warns else "无异常提醒；各柜健康度见“柜型汇总”。" ])
    if res.get("pack_log"):
        rows.append(["自动追加/重算日志", " | ".join(e.get("message", "") for e in res["pack_log"])])
    rows.append(["分层俯视图说明", f"“分层俯视图”按柜和层，把柜尾→柜门方向（X轴）与左侧→右侧方向（Y轴）按{int(50)}cm分格，格内数字为装柜步骤序号；同一格出现多个序号表示该格位置上下或前后有多个箱子，具体坐标以“装载明细”为准。"])
    rows.append(["导出文件说明", "本工作簿由系统后端根据数据库中的装柜方案实时生成；所有Sheet首行冻结并带筛选器。字段“健康度”绿=健康、黄=需关注、红=异常；红色常见原因：空柜、严重欠载、超载、未装入货物。"])
    rows.append(["生成时间", res.get("packed_at") or res.get("updated_at") or res.get("created_at") or ""])
    return rows


def build_plan_workbook(db: Any, plan: Any, lines: list[CargoLine] | None = None) -> tuple[bytes, str]:
    res = plan_detail(db, plan)
    rec = res.get("recommendation") or {}
    if "strategies" not in rec:
        raise ValueError("该方案没有推荐结果")
    if lines is None:
        from sqlalchemy import select
        lines = list(db.scalars(select(CargoLine).where(CargoLine.shipment_id == plan.shipment_id).order_by(CargoLine.supplier_id, CargoLine.id)).all())
    wb = Workbook()

    # 1. 装柜总方案 (plain language)
    ws = wb.active
    ws.title = "装柜总方案"
    write_table(ws, ["项目", "内容 / 说明"], _instructions_summary(res, rec, "plan"))
    style_body(ws, 2, ws.max_row, 2)
    for r in range(2, ws.max_row + 1):
        ws.cell(row=r, column=1).font = BOLD_FONT
        ws.cell(row=r, column=1).fill = PatternFill("solid", fgColor=STONE)
        ws.cell(row=r, column=2).alignment = WRAP_TOP
    ws.column_dimensions["A"].width = 27
    ws.column_dimensions["B"].width = 118

    # 2. 柜型汇总
    ws_sum = wb.create_sheet("柜型汇总")
    sum_headers = ["箱型", "数量", "公称容积(CBM)", "有效容积(CBM)", "实际装入体积(CBM)", "体积利用率", "实际装入重量(kg)",
                   "重量利用率", "装入箱数", "未装入箱数", "健康度", "柜号", "有效容积利用率", "重心校验", "健康度说明"]
    sum_rows = _container_summary_rows(res)
    write_table(ws_sum, sum_headers, sum_rows, [14, 7, 13, 13, 15, 11, 15, 11, 10, 11, 17, 9, 13, 12, 65])
    style_body(ws_sum, 2, max(2, ws_sum.max_row), len(sum_headers))
    for r in range(2, ws_sum.max_row + 1):
        h = str(ws_sum.cell(row=r, column=11).value or "")
        fill_color = GREEN_FILL if h.startswith("绿") else (YELLOW_FILL if h.startswith("黄") else (RED_FILL if h.startswith("红") else STONE))
        ws_sum.cell(row=r, column=11).fill = PatternFill("solid", fgColor=fill_color)
        for c in range(1, len(sum_headers) + 1):
            if c not in (15,):
                ws_sum.cell(row=r, column=c).alignment = WRAP_CENTER

    # 3. 装柜顺序指令（大白话）
    ws_seq = wb.create_sheet("装柜顺序指令（大白话）")
    seq_headers = ["装柜步骤序号", "集装箱编号", "箱号或货号", "供应商", "产品名称", "单箱尺寸cm", "单箱毛重kg",
                   "本步装入数量", "柜内位置距柜尾/距左侧/距底面cm", "旋转方向", "堆码说明", "备注", "箱型", "装柜分区"]
    seq_rows = []
    for it in res["packed_items"]:
        seq_rows.append([
            it["step_no"], f"{it['container_no']}（{containers_code(res, it['container_no'])}）",
            it["carton_no"] or it["item_no"] or "-", it["supplier_name"], it["product_name"],
            _dim_text(it["orig_length_cm"], it["orig_width_cm"], it["orig_height_cm"]), round(float(it["weight_kg"]), 3), 1,
            f"{it['x_cm']:.2f} / {it['y_cm']:.2f} / {it['z_cm']:.2f}", it["rotation_label"], _stack_for_export(it),
            it["notes"] or "", containers_code(res, it["container_no"]), it["zone"] or "-",
        ])
    if not seq_rows:
        seq_rows.append(["", "", "", "", "尚无装柜结果，请先执行3D装柜", "", "", "", "", "", "", "", "", ""])
    write_table(ws_seq, seq_headers, seq_rows, [11, 16, 16, 20, 26, 18, 12, 11, 30, 24, 46, 48, 9, 30])
    style_body(ws_seq, 2, max(2, ws_seq.max_row), len(seq_headers))
    for r in range(2, ws_seq.max_row + 1):
        stack_note = str(ws_seq.cell(row=r, column=11).value or "")
        if stack_note.startswith("需确认"):
            for c in range(1, len(seq_headers) + 1):
                ws_seq.cell(row=r, column=c).fill = PatternFill("solid", fgColor=YELLOW_FILL)
        if r % 2 == 1 and not stack_note.startswith("需确认"):
            for c in range(1, len(seq_headers) + 1):
                ws_seq.cell(row=r, column=c).fill = PatternFill("solid", fgColor="FDFBF6")

    # 4. 分层俯视图
    _topview_sheet(wb, res)

    # 5. 装载明细
    ws_detail = wb.create_sheet("装载明细")
    detail_headers = ["集装箱编号", "箱型", "层号", "装柜步骤序号", "距柜尾(cm)", "距左侧(cm)", "距底面(cm)", "放置后长cm",
                      "放置后宽cm", "放置后高cm", "供应商", "产品名称", "货号", "箱号", "旋转方向", "堆码说明", "装柜分区", "备注"]
    detail_rows = []
    container_code = {c["container_no"]: c["code"] for c in res["containers"]}
    for it in res["packed_items"]:
        detail_rows.append([
            it["container_no"], container_code.get(it["container_no"], ""), it["layer_no"], it["step_no"],
            it["x_cm"], it["y_cm"], it["z_cm"], it["length_cm"], it["width_cm"], it["height_cm"],
            it["supplier_name"], it["product_name"], it["item_no"] or "", it["carton_no"] or "", it["rotation_label"],
            _stack_for_export(it), it["zone"] or "-", it["notes"] or "",
        ])
    if not detail_rows:
        detail_rows.append(["", "", "", "", "", "", "", "", "", "", "", "尚无装柜结果", "", "", "", "", "", ""])
    write_table(ws_detail, detail_headers, detail_rows, [12, 9, 7, 11, 11, 11, 11, 11, 11, 11, 20, 26, 14, 12, 24, 44, 28, 46])
    style_body(ws_detail, 2, max(2, ws_detail.max_row), len(detail_headers))

    # 6. 未装入或LCL货物清单
    ws_un = wb.create_sheet("未装入或LCL货物清单")
    un_headers = ["类别", "供应商", "产品名称", "货号", "箱号", "数量(箱)", "单箱尺寸cm", "单箱毛重kg", "体积CBM", "重量kg", "原因代码", "说明"]
    un_rows = []
    cat_cn = {"lcl": "LCL剩余", "unpacked": "未装入", "unpackable": "尺寸/重量超限未装入", "blocked": "待确认/冲突未进入装柜"}
    for u in res["unpacked_items"]:
        dims = u.get("dimensions_cm") or {}
        un_rows.append([
            cat_cn.get(u["category"], u["category"]), u["supplier_name"], u["product_name"], u["item_no"] or "",
            u["carton_no"] or "", u["quantity"], _dim_text(dims.get("length"), dims.get("width"), dims.get("height")) if dims else "-",
            u.get("weight_kg"), u.get("volume_cbm"), u.get("weight_kg"), u["reason_code"], u["message"],
        ])
    lcl = res.get("lcl_summary") or {}
    if lcl.get("recommended"):
        un_rows.insert(0, ["LCL汇总", "全部剩余供应商", "低于LCL阈值的剩余货物", "", "", lcl.get("carton_count", 0), "-", "-",
                           lcl.get("volume_cbm"), lcl.get("weight_kg"), "lcl_below_threshold", lcl.get("message", "")])
        wb_branch = lcl.get("weight_branch")
        if wb_branch:
            un_rows.insert(1, ["重量修正提示", "—", "LCL vs 1×20GP", "", "", "", "-", "-", "", "", "weight_branch", wb_branch.get("message", "") + " " + "；".join(wb_branch.get("reasons", []))])
    if not un_rows:
        un_rows.append(["无", "", "没有未装入或LCL货物", "", "", 0, "", "", "", "", "", "全部已确认货物均已装入。"])
    write_table(ws_un, un_headers, un_rows, [20, 18, 28, 14, 12, 9, 18, 12, 12, 12, 24, 80])
    style_body(ws_un, 2, max(2, ws_un.max_row), len(un_headers))
    for r in range(2, ws_un.max_row + 1):
        cat = str(ws_un.cell(row=r, column=1).value or "")
        if cat == "LCL汇总" or cat == "重量修正提示":
            for c in range(1, len(un_headers) + 1):
                ws_un.cell(row=r, column=c).fill = PatternFill("solid", fgColor=YELLOW_FILL)
        elif "超限" in cat or "未装入" in cat:
            for c in range(1, len(un_headers) + 1):
                ws_un.cell(row=r, column=c).fill = PatternFill("solid", fgColor=RED_FILL)

    # 7. 箱单识别结果与来源追溯
    ws_trace = wb.create_sheet("箱单识别结果与来源追溯")
    trace_headers = ["行号", "供应商", "产品名称", "货号/型号", "箱号", "每箱件数", "箱数", "箱数确认", "单箱长(cm)", "单箱宽(cm)",
                     "单箱高(cm)", "单箱毛重(kg)", "该行总体积(CBM)", "该行总重量(kg)", "体积采用/来源", "重量采用/来源", "来源供应商",
                     "来源文件", "原始行号/位置", "置信度", "人工修正标记", "低置信度字段", "待确认/警告"]
    trace_rows = []
    for idx, line in enumerate(lines, start=1):
        sname = line.supplier.name if getattr(line, "supplier", None) is not None else f"供应商{line.supplier_id}"
        warns = "；".join(w.get("message", "") for w in (line.warnings or []) if w.get("message"))
        low = "、".join(line.low_confidence_fields or [])
        trace_rows.append([
            idx, sname, line.product_name, line.item_no or "", line.carton_no or "", line.pcs_per_carton, int(line.carton_count or 0),
            ("已确认" if line.carton_count_confirmed else ("推断待确认" if line.carton_count_inferred else "待确认")),
            line.length_cm, line.width_cm, line.height_cm, line.gross_weight_kg, line.line_volume_cbm, line.line_weight_kg,
            f"{SOURCE_CN.get(line.volume_source, line.volume_source)}（采用：{'标注值' if line.volume_basis == 'declared' else ('推算值' if line.volume_basis == 'derived' else '自动/见来源')}）",
            f"{SOURCE_CN.get(line.weight_source, line.weight_source)}（采用：{'标注值' if line.weight_basis == 'declared' else ('推算值' if line.weight_basis == 'derived' else '自动/见来源')}）",
            sname, _source_backend(line), _source_position(line),
            round(float(line.confidence), 3) if line.confidence is not None else None,
            ("是（" + "、".join(fp for fp in (line.manual_fields or []) if fp not in ("volume_basis", "weight_basis")) + "）") if line.manual_corrected else "否",
            low, warns[:2000] or ("；".join(r["message"] for r in __import__("app.services.line_logic", fromlist=["blocking_reasons"]).blocking_reasons(line)) if not line.carton_count_confirmed else ""),
        ])
    if not trace_rows:
        trace_rows.append(["", "", "暂无货行", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", ""])
    write_table(ws_trace, trace_headers, trace_rows, [6, 18, 26, 16, 12, 9, 8, 11, 10, 10, 10, 11, 13, 13, 31, 31, 18, 32, 22, 9, 24, 25, 65])
    style_body(ws_trace, 2, max(2, ws_trace.max_row), len(trace_headers))
    for r in range(2, ws_trace.max_row + 1):
        conf = ws_trace.cell(row=r, column=20).value
        if isinstance(conf, (int, float)) and conf < 0.85:
            for c in range(1, len(trace_headers) + 1):
                ws_trace.cell(row=r, column=c).fill = PatternFill("solid", fgColor="E5E7EB")
        manual = str(ws_trace.cell(row=r, column=21).value or "")
        if manual.startswith("是"):
            ws_trace.cell(row=r, column=21).fill = PatternFill("solid", fgColor=BLUE_SOFT)

    # 8. 统一箱单汇总 (our own format)
    ws_uni = wb.create_sheet("统一箱单汇总")
    uni_rows = []
    for idx, line in enumerate(lines, start=1):
        sname = line.supplier.name if getattr(line, "supplier", None) is not None else f"供应商{line.supplier_id}"
        uni_rows.append(unified_row(line, idx, sname))
    last_uni = write_table(ws_uni, UNIFIED_HEADERS, uni_rows, UNIFIED_WIDTHS)
    _style_main_sheet(ws_uni, last_uni)

    # 9. 推荐推演过程
    ws_trace_rec = wb.create_sheet("推荐推演过程")
    trace_rec_headers = ["方案", "序号", "动作", "说明"]
    trace_rec_rows = []
    for key in ("A", "B"):
        for tr in (rec["strategies"][key].get("trace") or []):
            trace_rec_rows.append([f"方案{key} {rec['strategies'][key]['label']}", tr.get("seq"), tr.get("action"), tr.get("message")])
    if not trace_rec_rows:
        trace_rec_rows.append(["—", "", "无", "无推演记录"])
    write_table(ws_trace_rec, trace_rec_headers, trace_rec_rows, [30, 7, 22, 120])
    style_body(ws_trace_rec, 2, max(2, ws_trace_rec.max_row), len(trace_rec_headers))

    for sh in wb.worksheets:
        sh.sheet_view.showGridLines = False
        if sh.freeze_panes is None:
            sh.freeze_panes = "A2"
        if sh.auto_filter.ref is None:
            sh.auto_filter.ref = f"A1:{get_column_letter(max(1, sh.max_column))}{max(1, sh.max_row)}"
    buf = BytesIO()
    wb.save(buf)
    safe_name = "".join(ch for ch in (res.get("shipment_name") or "装柜方案") if ch not in '\\/:*?"<>|\r\n')[:30]
    filename = f"装柜方案_{safe_name}_plan{res['id']}.xlsx"
    return buf.getvalue(), filename


def containers_code(res: dict[str, Any], container_no: str) -> str:
    for c in res["containers"]:
        if c["container_no"] == container_no:
            return c["code"]
    return ""
