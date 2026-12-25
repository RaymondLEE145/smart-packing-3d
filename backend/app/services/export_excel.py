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
    # Pure loading-logic stability: no lashing / external fixing is assumed.
    text = _margin_note(item)
    if item.get("layer_no", 1) > 1 and item.get("support_ratio") is not None:
        text += f"；底部支撑率 {float(item.get('support_ratio') or 0) * 100:.0f}%，重心投影在直接支撑面内（纯装柜逻辑，无需外加绑扎）"
    if item.get("boxes_above"):
        text += f"；上方总箱数 {int(item.get('boxes_above') or 0)}（含更高层）"
    return text


def _container_summary_rows(res: dict[str, Any]) -> list[list[Any]]:
    containers = res["containers"]
    unpacked_total = res["summary_stats"]["total_unpacked_cartons"]
    rows: list[list[Any]] = []
    for c in containers:
        cg = c.get("cg") or {}
        cg_ok = "通过" if cg.get("within_limits", True) else "黄色警告"
        reasons = "；".join(c.get("health_reasons") or [])
        st = c.get("stability") or {}
        st_level = {"stable": "稳定", "attention": "需关注", "risk": "有风险"}.get(st.get("level"), "未校验")
        dims_ok = bool(st.get("dimensions_ok")) and bool(st.get("anti_fall_ok"))
        anti_fall = ("通过（越界/重叠/悬空=0）" if dims_ok else "未通过，请检查")
        anti_fall += f"；支撑率最低 {float(st.get('min_support_ratio') or 0) * 100:.0f}%"
        anti_fall += f"；重压轻 {int(st.get('heavy_over_light_count') or 0)} 对"
        rows.append([
            c["code"], 1, c["nominal_volume_cbm"], c["effective_volume_cbm"], c["loaded_volume_cbm"],
            _pct(c["volume_utilization"]), c["loaded_weight_kg"], _pct(c["weight_utilization"]),
            c["loaded_carton_count"], 0, HEALTH_CN.get(c["health"], c["health"]), c["container_no"],
            _pct(c["effective_utilization"]), cg_ok, reasons,
            f"{st_level}（{st.get('score', '—')}/100）", anti_fall,
        ])
    if containers:
        total_nominal = sum(c["nominal_volume_cbm"] for c in containers)
        total_eff = sum(c["effective_volume_cbm"] for c in containers)
        total_vol = sum(c["loaded_volume_cbm"] for c in containers)
        total_wt = sum(c["loaded_weight_kg"] for c in containers)
        payload_total = sum(c["max_payload_kg"] for c in containers)
        all_dims_ok = all(bool((c.get("stability") or {}).get("dimensions_ok")) and bool((c.get("stability") or {}).get("anti_fall_ok")) for c in containers)
        min_support = min([float((c.get("stability") or {}).get("min_support_ratio") or 1.0) for c in containers] or [1.0])
        rows.append([
            "合计 / 未装入", len(containers), round(total_nominal, 2), round(total_eff, 2), round(total_vol, 4),
            _pct(total_vol / total_nominal if total_nominal else 0), round(total_wt, 2),
            _pct(total_wt / payload_total if payload_total else 0), sum(c["loaded_carton_count"] for c in containers),
            unpacked_total, HEALTH_CN.get(res["summary_stats"]["overall_health"], ""), "—", "—", "—",
            "未装入箱数包含 LCL 剩余、尺寸超限、待确认/冲突货行与未装完箱数；详见“未装入或LCL货物清单”。",
            "尺寸/防跌落：" + ("全部通过（纯装柜逻辑，不依赖外加绑扎）" if all_dims_ok else "存在未通过柜，请检查") + f"；最小支撑率 {min_support * 100:.0f}%",
            "所有单箱均按外包装尺寸校验，不超出所选箱型内长/内宽/内高，且箱体之间不重叠。",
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


def _plain_orientation(item: dict[str, Any]) -> tuple[str, str]:
    """(short, detailed) carton orientation in warehouse plain Chinese.

    The short label is deliberately one of 正放 / 横着侧放 / 竖着放 (plus horizontal rotation)
    so a loader can see the essential posture at a glance. The detailed text names which
    original axis points front-back, left-right and up.
    """
    code = str(item.get("rotation_code") or "0")
    l = float(item.get("orig_length_cm") or item.get("length_cm") or 0)
    w = float(item.get("orig_width_cm") or item.get("width_cm") or 0)
    h = float(item.get("orig_height_cm") or item.get("height_cm") or 0)
    dx = float(item.get("length_cm") or 0)
    dy = float(item.get("width_cm") or 0)
    dz = float(item.get("height_cm") or 0)
    dims = f"原箱 {_dim_text(l, w, h)} cm；放好后 {_dim_text(dx, dy, dz)} cm（前后×左右×上下）"
    arrow = "箱面标签、文字和“向上”箭头都朝上。"
    if code == "0":
        short = "正放（不要倒）"
        detail = f"正放：保持原箱上下方向不翻；原长边顺着柜子前后，原宽边顺着柜子左右。{arrow}"
    elif code == "90":
        short = "正放，水平转90°"
        detail = f"正放，只把箱子在原地水平转90°：上下面不翻；原宽边顺着柜子前后，原长边顺着柜子左右。{arrow}"
    elif code == "flip_l":
        short = "横着侧放"
        detail = f"横着侧放（把箱子侧倒）：原箱的“高”横过来沿柜子左右，原“长”仍沿柜子前后，原“宽”朝上/下。不要按原箱正面朝上放。"
    elif code == "flip_hl":
        short = "横着侧放并转90°"
        detail = f"横着侧放并转90°：原箱的“高”沿柜子前后，原“长”横过来沿柜子左右，原“宽”朝上/下。"
    elif code == "flip_w":
        short = "竖着放"
        detail = f"竖着放（把箱子立起来）：原箱的“长”竖直朝上当高度，原“宽”沿柜子前后，原“高”沿柜子左右。"
    elif code == "flip_hw":
        short = "竖着放并转90°"
        detail = f"竖着放并转90°：原箱的“长”竖直朝上当高度，原“高”沿柜子前后，原“宽”沿柜子左右。"
    else:
        short = "按尺寸放"
        detail = "按本行放置后尺寸核对摆放（前后×左右×上下见下）；拿不准先停下来问负责人。"
    caution = ""
    if code in ("flip_l", "flip_hl", "flip_w", "flip_hw"):
        caution = "此方向是按该货物“允许倒置/侧翻”的设置算出来的；若箱面印有“此面向上/不可倒置”箭头，先停下与负责人核对，不要硬翻。"
    elif code in ("0", "90"):
        caution = "若箱面箭头与“正放”不一致，以箱面箭头为准并停下来确认。"
    return short, f"{detail}{caution} {dims}。"


def _plain_position(item: dict[str, Any], container: dict[str, Any]) -> str:
    x = float(item.get("x_cm") or 0)
    y = float(item.get("y_cm") or 0)
    z = float(item.get("z_cm") or 0)
    dx = float(item.get("length_cm") or 0)
    dy = float(item.get("width_cm") or 0)
    length = float(container.get("inner_length_cm") or 0)
    width = float(container.get("inner_width_cm") or 0)
    if x <= 0.6:
        front = "最里面，顶到车头/柜头这一头"
    elif length and x + dx >= length - 0.6:
        front = f"靠柜门这一头，从最里面（车头）往柜门量约 {x:.0f} cm"
    else:
        front = f"从最里面（车头）往柜门量约 {x:.0f} cm"
    if y <= 0.6:
        left = "紧贴左侧板（左右以人站在柜门、面向柜里为准）"
    elif width and y + dy >= width - 0.6:
        left = f"紧贴右侧板（从左侧板量约 {y:.0f} cm）"
    else:
        left = f"离左侧板约 {y:.0f} cm"
    if z <= 0.6:
        high = "直接放柜底（第1层）"
    else:
        high = f"放到第{int(item.get('layer_no') or 2)}层，离柜底约 {z:.0f} cm"
    return f"前后：{front}；左右：{left}；高低：{high}。"


def _support_sentence(item: dict[str, Any], items: list[dict[str, Any]]) -> str:
    z = float(item.get("z_cm") or 0)
    if z <= 0.6:
        return "直接放柜底，不用压在别的箱子上。"
    x = float(item.get("x_cm") or 0)
    y = float(item.get("y_cm") or 0)
    dx = float(item.get("length_cm") or 0)
    dy = float(item.get("width_cm") or 0)
    supports: list[int] = []
    for q in items:
        if q is item or q.get("container_no") != item.get("container_no"):
            continue
        qx = float(q.get("x_cm") or 0)
        qy = float(q.get("y_cm") or 0)
        qdx = float(q.get("length_cm") or 0)
        qdy = float(q.get("width_cm") or 0)
        qz = float(q.get("z_cm") or 0)
        qdz = float(q.get("height_cm") or 0)
        if abs((qz + qdz) - z) > 0.6:
            continue
        ox = min(x + dx, qx + qdx) - max(x, qx)
        oy = min(y + dy, qy + qdy) - max(y, qy)
        if ox > 0.1 and oy > 0.1:
            supports.append(int(q.get("step_no") or 0))
    if supports:
        ratio = float(item.get("support_ratio") or 0) * 100
        return (
            "压在下面第" + "、".join(str(s) for s in sorted(set(supports))) + "步的箱子上"
            + (f"（底部受支撑 {ratio:.0f}%，重心在下面箱子上）" if ratio else "")
            + "；要对准下面箱体放，不能只搭一个边。"
        )
    return "放在下层箱子上（未找到直接支撑记录，请先停下来核对，不要硬放）。"


def _plain_check(item: dict[str, Any]) -> str:
    parts = [
        "四个边都不出柜、不压到旁边箱子",
        "不悬空、不翘边，放好后用手轻压/轻推不晃",
        "箱面箭头和标签按“包装朝向”朝上",
    ]
    above = int(item.get("boxes_above") or 0)
    if above > 0:
        parts.append("这箱上方后面还要继续叠箱（继续按后续步骤往上码），务必放平、垫稳、别压偏")
    else:
        parts.append("这箱上面不再压货")
    return "；".join(parts) + "。"


def _plain_action(item: dict[str, Any], items: list[dict[str, Any]], containers_by_no: dict[str, dict[str, Any]]) -> str:
    step = item.get("step_no")
    ident = item.get("carton_no") or item.get("item_no") or "-"
    container_no = item.get("container_no") or "-"
    container = containers_by_no.get(container_no) or {}
    position = _plain_position(item, container)
    support = _support_sentence(item, items)
    return (
        f"第{step}步：搬 1 箱【{item.get('product_name') or ''}】（箱号/货号 {ident}）进 {container_no} 柜。"
        f"{position}先照“摆法简称”摆正；{support}放好后按“放好后检查”确认，再做下一步。"
    )


def _guide_rows() -> list[list[str]]:
    return [
        ["先看柜号", "每一行都写清了进哪个柜（C1、C2…）。一柜一柜装，先把这个柜的箱子按步骤分好，再去装下一个柜，不要混在一起。"],
        ["从最里面往外装，从下往上装", "X=0 是最里面（车头/柜头端，离柜门最远），X 越大越靠柜门。每个柜都从最里面、柜底第1层开始，一层层往上码；不要先堆高再回头补前面。"],
        ["左右别搞反", "左右以“人站在柜门口、面向柜里”为准：左手边=左侧（距左侧 0cm），右手边=右侧。每行写了离左侧多少厘米，照数字放。"],
        ["先看“摆法简称”", "正放=按原箱子上下方向（箱面箭头/标签朝上）；横着侧放=把箱子侧倒，原来的高度横过来；竖着放=把原来的长边立起来当高度。每一行还写了“原长、宽、高”和“放好后前后×左右×上下”的尺寸，摆完用卷尺核对。"],
        ["箱面箭头优先", "箱面印有“向上 / 此面向上 / 不可倒置”箭头的，永远朝上。本表出现横着侧放/竖着放，是因为这票货在系统里标记了“允许倒置/侧翻”。现场发现箭头和表格冲突，立刻停下问负责人，不要硬翻。"],
        ["防跌落靠摆法，不靠绑带", "本方案不靠绑带、绳索、网、充气袋等外部加固。每个离地箱：底部至少 80% 压在直接下面的箱子上；重心投影必须落在下面箱子的顶面内；上面的箱子不许比下面的支撑箱子重；不可堆叠的箱子上面绝不压货；堆码不能超过系统层数上限。不要用“先放上去，再想办法绑住”的方式装货。"],
        ["怎么放稳", "箱子要对齐放平，不要悬空、不要一边翘、不要超出柜边、不要压到旁边箱；每放一箱，用手压一下、轻推一下，不晃才算放好。放不下就停下，不要硬塞，报告负责人重新排。"],
        ["易碎 / 不可压货", "标“不可堆叠”的箱子上面绝对不能再压箱子；易碎品按表格顺序装，别站在不稳固的箱子上操作。超尺寸或装不下的货物会单独列在“未装入或LCL货物清单”，不要自己往柜里硬塞。"],
        ["步骤号的顺序", "“装柜步骤序号”就是装柜先后，一行只装一箱。先做第1步，做完并检查好再做下一步；“第几层（1=柜底）”只是标记第几层，不是先后顺序。"],
        ["封柜前检查", "① 本柜总箱数与本柜最后一步对得上；② 手电照缝隙，看有没有悬空/翘边的箱子；③ 货物没有顶住柜门、不挡锁杆；④ 用卷尺抽查最外面一箱距离柜门还有多少，确保门能关严；⑤ 全部确认后再关柜门、锁紧锁杆。"],
        ["专业列只看不猜", "“柜内位置距柜尾/距左侧/距底面cm”和“旋转方向”是给复核和系统排柜用的；距柜尾就是离最里面（车头端）的距离 cm，距底面 0cm 就是柜底。“旋转方向”是专业说法，装柜照“摆法简称”“大白话摆放指令”和“包装朝向详细说明”做就行。"],
        ["遇到问题找谁", "任何一箱不确定怎么摆、方向冲突、位置放不下、或发现箱子破损，先停止装柜，拍照/记录步骤号，联系负责人重新确认；不要自行改变顺序、横竖或硬塞。"],
    ]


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
    mode_texts = {
        "balanced": "多策略平衡——层铺稳定（先铺满底层再逐层向上）与紧凑立柱多方案试算，按装入箱数、体积、堆码确认与支撑率综合取优。",
        "layer_first": "层铺稳定优先——从底层开始逐层铺满再向上码放，重货/大箱优先放底层，重心更低、更接近真实装柜；每箱防跌落校验强制生效。",
        "compact": "紧凑立柱优先——货物从柜尾向柜门、靠墙集中向上堆叠，尽量利用不规则剩余空间；每箱防跌落校验仍强制生效。",
    }
    current_mode = str((res.get("options") or {}).get("packing_mode") or "balanced")
    rows.append(["摆放策略（稳定/装载率方案）", "当前装柜采用：" + mode_texts.get(current_mode, mode_texts["balanced"])])
    rows.append(["方案A 规则", "从全部待装货物开始先试20GP；装不下全部剩余则试40GP，再试40HQ；若40HQ也装不下全部剩余，就分配1个40HQ并扣除实际可装入部分，再回到20GP开始循环；剩余体积低于LCL阈值时建议走LCL。"])
    rows.append(["方案B（最少箱数/成本优先）推荐结论", B["summary"]])
    rows.append(["方案B 规则", "优先用最少的整柜数量装完可装货物；单柜可装完时选成本最低/容积最贴近的箱型，多柜时优先大柜；若填了各箱型包箱价，则按每CBM成本比较选择；剩余低于LCL阈值同样输出走LCL。"])
    rows.append(["方案对比", f"方案A：{rec['comparison']['A']['container_label']}，LCL {rec['comparison']['A']['lcl_volume_cbm']:.2f} CBM；方案B：{rec['comparison']['B']['container_label']}，LCL {rec['comparison']['B']['lcl_volume_cbm']:.2f} CBM。请结合成本、时效和现场装柜条件选择。"])
    if packed:
        rows.append(["实际执行方案", f"方案{selected} {chosen['label']}；实际装柜结果：{res['packed_label'] or '无柜'}，{stats['total_loaded_carton_count'] if 'total_loaded_carton_count' in stats else stats['total_loaded_cartons']} 箱。"])
    else:
        rows.append(["实际执行方案", f"尚未装柜（当前标记为方案{selected}，请执行 POST /api/plans/{res['id']}/pack）"])
    rows.append(["给装柜师傅的总口令", "先看柜号和步骤号；每个柜从最里面（车头/柜头）往柜门、从柜底第1层往上装；每一行照“摆法简称 / 包装朝向详细说明”把箱子正放、横着侧放或竖着放；摆在下面的箱子上要对齐、踩实，重心落在下面箱子上；每放一箱检查不悬空、不出柜边、不压旁边；本方案不靠绑带等外力，放不下就停下问负责人。逐箱操作看“装柜顺序指令（大白话）”，通用规则看“装柜大白话总则”。"])
    rows.append(["总装入情况", f"装入 {stats['total_loaded_cartons']} 箱；实际装入体积 {stats['total_loaded_volume_cbm']:.4f} CBM；实际装入重量 {stats['total_loaded_weight_kg']:,.2f} kg；总未装入 {stats['total_unpacked_cartons']} 箱。"])
    if lcl.get("recommended"):
        rows.append(["转LCL情况", f"建议剩余货物走 LCL：{lcl.get('volume_cbm', 0):.4f} CBM / {lcl.get('weight_kg', 0):,.2f} kg / {lcl.get('carton_count', 0)} 箱；LCL计费体积 {lcl.get('chargeable_cbm', 0):.2f} CBM（{lcl.get('chargeable_basis', '')}）" + (f"；按单价粗略估算 {lcl.get('estimated_cost'):,.2f}" if lcl.get("estimated_cost") is not None else "；未填 LCL 单价，未估算金额") + "。"])
        wb = lcl.get("weight_branch")
        if wb:
            rows.append(["重量修正分支", wb.get("message", "") + " 触发原因：" + "；".join(wb.get("reasons", [])) + f"。LCL估算：{wb.get('lcl', {}).get('estimated_cost') if wb.get('lcl', {}).get('estimated_cost') is not None else '未填单价'}；1×20GP整柜估算：{wb.get('one_20gp', {}).get('estimated_cost') if wb.get('one_20gp', {}).get('estimated_cost') is not None else '未填包箱价'}；1×20GP是否可装下：{'是' if wb.get('one_20gp', {}).get('feasible') else '否'}。{wb.get('one_20gp', {}).get('note', '')}"])
    else:
        rows.append(["转LCL情况", "无：剩余货物为 0，或仍有未装完货物但体积未低于 LCL 阈值；请查看“未装入或LCL货物清单”。"])
    # anti-fall / dimension / utilization design in plain language
    sts = [c.get("stability") or {} for c in res.get("containers") or []]
    if sts:
        dims_ok = all(bool(s.get("dimensions_ok")) for s in sts)
        anti_ok = all(bool(s.get("anti_fall_ok")) for s in sts)
        min_sup = min([float(s.get("min_support_ratio") or 1.0) for s in sts] or [1.0])
        heavy_light = sum(int(s.get("heavy_over_light_count") or 0) for s in sts)
        stack_flags = sum(int(s.get("stack_confirm_count") or 0) for s in sts)
        rows.append(["① 尺寸/越界硬校验", ("通过：所有箱体均在对应箱型内长/内宽/内高范围内，且箱体之间无重叠、无越出。" if dims_ok else "存在未通过项，请查看“柜型汇总”健康度说明并重新推荐。") + " 单箱外包装尺寸在放入时逐一校验，放不下的箱子进入未装入清单，绝不强塞或静默丢弃。"])
        sup_req = max([float(s.get("min_support_ratio_required") or 0.0) for s in sts] or [0.80])
        rows.append(["② 防跌落稳定硬校验（纯装柜逻辑）", ("通过：所有离地箱体均满足支撑率下限，重心投影全部落在直接支撑面内；上方箱不重于下方支撑箱；不可堆叠箱不承压；未超堆码层数上限。" if anti_ok else "存在未通过项，请查看柜型汇总。") + f" 最小底部支撑率 {min_sup * 100:.0f}%（要求 ≥{sup_req * 100:.0f}%）；重压轻相邻对 {heavy_light} 处；超出上限/堆码确认标记 {stack_flags} 箱。"])
        rows.append(["③ 不依赖外部加固", "防跌落完全由装柜逻辑保证，不假设使用绑带、绳索、网或充气袋等外部加固；若某箱无法在满足支撑、重心、重不压轻、不可堆叠和层数上限的前提下放入，求解器会直接放弃该位置，换排序/换策略/换更大箱型，仍放不下则进入未装入清单。"])
    rows.append(["箱子尺寸/重量合计说明", "每个箱子均按单箱外包装长宽高(cm)独立建模；装柜顺序按从柜尾（车头端）向柜门、自下而上；默认重货/大箱优先；如启用卸货港顺序或供应商分区，会在顺序表备注和“装柜分区”列说明调整原因。"])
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
                   "重量利用率", "装入箱数", "未装入箱数", "健康度", "柜号", "有效容积利用率", "重心校验", "健康度说明",
                   "防跌落稳定评分", "尺寸/防跌落/支撑校验"]
    sum_rows = _container_summary_rows(res)
    write_table(ws_sum, sum_headers, sum_rows, [14, 7, 13, 13, 15, 11, 15, 11, 10, 11, 17, 9, 13, 12, 65, 20, 58])
    style_body(ws_sum, 2, max(2, ws_sum.max_row), len(sum_headers))
    for r in range(2, ws_sum.max_row + 1):
        h = str(ws_sum.cell(row=r, column=11).value or "")
        fill_color = GREEN_FILL if h.startswith("绿") else (YELLOW_FILL if h.startswith("黄") else (RED_FILL if h.startswith("红") else STONE))
        ws_sum.cell(row=r, column=11).fill = PatternFill("solid", fgColor=fill_color)
        for c in range(1, len(sum_headers) + 1):
            if c not in (15,):
                ws_sum.cell(row=r, column=c).alignment = WRAP_CENTER

    # 3a. 通用大白话口诀与检查（先看规则，再看逐箱步骤）
    ws_guide = wb.create_sheet("装柜大白话总则")
    write_table(ws_guide, ["口诀 / 检查项", "大白话说明（照着做）"], _guide_rows(), [26, 132])
    style_body(ws_guide, 2, max(2, ws_guide.max_row), 2)
    for r in range(2, ws_guide.max_row + 1):
        ws_guide.cell(row=r, column=1).font = BOLD_FONT
        ws_guide.cell(row=r, column=1).fill = PatternFill("solid", fgColor=STONE)
        ws_guide.cell(row=r, column=2).alignment = WRAP_TOP
        ws_guide.row_dimensions[r].height = 44
    ws_guide.freeze_panes = "A2"

    # 3b. 装柜顺序指令（大白话）——逐箱照做版
    ws_seq = wb.create_sheet("装柜顺序指令（大白话）")
    seq_headers = ["装柜步骤序号", "集装箱编号", "箱号或货号", "供应商", "产品名称", "单箱尺寸cm", "单箱毛重kg",
                   "本步装入数量", "柜内位置距柜尾/距左侧/距底面cm", "旋转方向", "堆码说明", "备注", "箱型", "装柜分区",
                   "第几层（1=柜底）", "摆法简称（正放/横放/竖放）", "大白话摆放指令", "包装朝向详细说明（照此核对）",
                   "下方支撑（放在谁上面）", "放好后检查"]
    seq_rows = []
    containers_by_no = {str(c.get("container_no")): c for c in (res.get("containers") or [])}
    packed_items_all = list(res.get("packed_items") or [])
    for it in packed_items_all:
        orientation_short, orientation_detail = _plain_orientation(it)
        seq_rows.append([
            it["step_no"], f"{it['container_no']}（{containers_code(res, it['container_no'])}）",
            it["carton_no"] or it["item_no"] or "-", it["supplier_name"], it["product_name"],
            _dim_text(it["orig_length_cm"], it["orig_width_cm"], it["orig_height_cm"]), round(float(it["weight_kg"]), 3), 1,
            f"{it['x_cm']:.2f} / {it['y_cm']:.2f} / {it['z_cm']:.2f}", it["rotation_label"], _stack_for_export(it),
            it["notes"] or "", containers_code(res, it["container_no"]), it["zone"] or "-",
            int(it.get("layer_no") or 1), orientation_short,
            _plain_action(it, packed_items_all, containers_by_no), orientation_detail,
            _support_sentence(it, packed_items_all), _plain_check(it),
        ])
    if not seq_rows:
        seq_rows.append(["", "", "", "", "尚无装柜结果，请先执行3D装柜", "", "", "", "", "", "", "", "", "", "", "", "", "", "", ""])
    seq_widths = [11, 16, 16, 20, 26, 18, 12, 11, 30, 24, 54, 48, 9, 30, 10, 20, 70, 70, 62, 64]
    write_table(ws_seq, seq_headers, seq_rows, seq_widths)
    style_body(ws_seq, 2, max(2, ws_seq.max_row), len(seq_headers))
    for r in range(2, ws_seq.max_row + 1):
        stack_note = str(ws_seq.cell(row=r, column=11).value or "")
        ws_seq.row_dimensions[r].height = 76
        # Make the plain-language posture + instruction columns stand out for loaders.
        for c in (16, 17, 18, 19, 20):
            ws_seq.cell(row=r, column=c).alignment = WRAP_TOP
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
