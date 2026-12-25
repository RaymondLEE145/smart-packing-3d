from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook

from conftest import create_supplier, upload, wait_task


def _workbook(sheets: list[tuple[str, list[list]]]) -> bytes:
    wb = Workbook()
    first = True
    for title, rows in sheets:
        ws = wb.active if first else wb.create_sheet()
        first = False
        ws.title = title
        for row in rows:
            ws.append(row)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _line_warning_codes(line: dict) -> set[str]:
    return {w.get("code") for w in (line.get("warnings") or [])}


def test_dimension_parser_and_unit_hints_cover_mm_m_cm():
    from app.services.parsing import (
        detect_unit_explicit, parse_dimensions, parse_dimensions_with_unit, unit_hints_from_text,
    )

    # value-level units, per-dimension units, thousands commas and decimal commas
    assert parse_dimensions("1,200 x 800 x 600 mm") == (120.0, 80.0, 60.0)
    assert parse_dimensions("1200mm x 80cm x 0.6m") == (120.0, 80.0, 60.0)
    assert parse_dimensions("1.2m * 0.8m * 0.6m") == (120.0, 80.0, 60.0)
    assert parse_dimensions("1,2 x 0,8 x 0,6 m") == (120.0, 80.0, 60.0)
    assert parse_dimensions("1200*800*600", unit_factor=0.1) == (120.0, 80.0, 60.0)
    assert parse_dimensions_with_unit("1200*800*600", 1.0) == ((1200.0, 800.0, 600.0), False)
    assert parse_dimensions_with_unit("1.2 x 0.8 x 0.6", 100.0) == ((120.0, 80.0, 60.0), False)
    assert parse_dimensions_with_unit("1200 x 800 x 600 mm", 1.0) == ((120.0, 80.0, 60.0), True)

    # header-explicit detection distinguishes "header says cm" from "no unit stated"
    assert detect_unit_explicit("单箱长（MM）", "length") == (0.1, True)
    assert detect_unit_explicit("单箱长（m）", "length") == (100.0, True)
    assert detect_unit_explicit("单箱长(CM)", "length") == (1.0, True)
    assert detect_unit_explicit("单箱长（厘米）", "length") == (1.0, True)
    assert detect_unit_explicit("单箱长", "length") == (1.0, False)
    assert detect_unit_explicit("Length(in)", "length") == (2.54, True)
    assert detect_unit_explicit("All dimensions in mm", "length") == (0.1, True)

    # table/document unit captions are metadata, recognised separately from cargo rows
    assert unit_hints_from_text("尺寸单位：MM") == {"length": 0.1}
    assert unit_hints_from_text("尺寸单位：厘米") == {"length": 1.0}
    assert unit_hints_from_text("Unit of Measure: CM") == {"length": 1.0}
    assert unit_hints_from_text("All dimensions in m") == {"length": 100.0}
    assert unit_hints_from_text("毛重单位：kg；体积单位：L") == {"weight": 1.0, "volume": 0.001}
    assert unit_hints_from_text("备注：以上尺寸单位为毫米") == {"length": 0.1}
    assert unit_hints_from_text("包装单位：PCS") == {}
    assert unit_hints_from_text("这是一行普通产品描述 1200mm") == {}


def test_caption_unit_converts_to_cm_and_junk_rows_are_ignored(client):
    headers = ["产品名称", "货号", "每箱件数", "箱数", "单箱长", "单箱宽", "单箱高", "单箱毛重(kg)",
               "行总体积(CBM)", "行总重量(kg)"]
    wb = _workbook([
        ("装箱单", [
            ["某某供应商 装箱单"],
            ["尺寸单位：mm"],                      # unit caption (metadata, not cargo)
            ["行总体积单位：CBM"],
            headers,
            ["折叠桌", "T-1", 1, 2, 1200, 800, 600, 24, 1.152, 48],
            ["备注：以上尺寸单位为毫米"],            # footer note in the middle
            headers,                             # repeated header must be ignored
            ["塑料椅", "T-2", 1, 1, 1000, 500, 400, 10, 0.2, 10],
            ["合计", "", "", 3, "", "", "", "", 1.352, 58],
            ["制表：张三    日期：2025-01-01"],
            ["单位：MM"],
        ]),
        ("填写说明", [
            ["填写说明"],
            ["尺寸单位：mm 表示毫米；不要填在货物数据行里。"],
            ["产品名称 货号 箱数 1200 800 600"],
        ]),
    ])
    sup = create_supplier(client, "多单位供应商-表头说明")
    up = upload(client, sup["id"], "单位说明.xlsx", wb, shipment_name="表头单位批次")
    assert wait_task(client, up["task_id"])["status"] == "done"
    sh = client.get(f"/api/shipments/{up['shipment_id']}").json()
    assert sh["line_count"] == 2
    a, b = sorted(sh["lines"], key=lambda x: x["item_no"])
    # mm -> cm, then total volume derives from converted cm
    assert (a["length_cm"], a["width_cm"], a["height_cm"]) == (120.0, 80.0, 60.0)
    assert a["derived_volume_cbm"] == 1.152 and a["line_volume_cbm"] == 1.152
    assert b["length_cm"] == 100.0 and b["width_cm"] == 50.0 and b["height_cm"] == 40.0
    assert b["derived_volume_cbm"] == 0.2 and b["line_volume_cbm"] == 0.2
    assert a["volume_source"] == "declared" and a["volume_conflict"] is False
    assert "unit_assumed_cm" not in _line_warning_codes(a)
    # caption/footer/repeated-header/instruction rows never become cargo lines
    names = {l["product_name"] for l in sh["lines"]}
    assert names == {"折叠桌", "塑料椅"}
    assert {l["carton_count"] for l in sh["lines"]} == {1, 2}
    assert abs(sh["total_volume_cbm"] - 1.352) < 1e-6
    # metadata surfaces what units were detected (traceability of unit recognition)
    meta = sh["files"][0].get("parse_meta") or {}
    assert meta.get("engine") == "openpyxl"


def test_per_row_unit_column_mm_m_cm_and_value_suffixes(client):
    headers = ["产品名称", "货号", "每箱件数", "箱数", "单箱长", "单箱宽", "单箱高", "单箱毛重(kg)",
               "行总体积(CBM)", "行总重量(kg)", "单位"]
    wb = _workbook([
        ("箱单", [
            headers,
            ["圆桌", "T-1", 1, 1, 1200, 800, 600, 24, 0.576, 24, "MM"],
            ["椅子", "T-2", 1, 2, 1.0, 0.6, 0.9, 12, 1.08, 24, "m"],
            ["小柜", "T-3", 1, 3, 120, 80, 60, 15, 1.728, 45, "cm"],
        ]),
    ])
    sup = create_supplier(client, "多单位供应商-单位列")
    up = upload(client, sup["id"], "每行单位不同.xlsx", wb, shipment_name="每行单位批次")
    assert wait_task(client, up["task_id"])["status"] == "done"
    sh = client.get(f"/api/shipments/{up['shipment_id']}").json()
    assert sh["line_count"] == 3
    lines = {l["item_no"]: l for l in sh["lines"]}
    # unit column wins per row: mm, m, cm
    assert (lines["T-1"]["length_cm"], lines["T-1"]["width_cm"], lines["T-1"]["height_cm"]) == (120.0, 80.0, 60.0)
    assert (lines["T-2"]["length_cm"], lines["T-2"]["width_cm"], lines["T-2"]["height_cm"]) == (100.0, 60.0, 90.0)
    assert (lines["T-3"]["length_cm"], lines["T-3"]["width_cm"], lines["T-3"]["height_cm"]) == (120.0, 80.0, 60.0)
    assert lines["T-2"]["derived_volume_cbm"] == 1.08 and lines["T-2"]["line_volume_cbm"] == 1.08
    assert lines["T-3"]["derived_volume_cbm"] == 1.728 and lines["T-3"]["line_volume_cbm"] == 1.728
    assert all("unit_assumed_cm" not in _line_warning_codes(l) for l in sh["lines"])
    assert abs(sh["total_volume_cbm"] - (0.576 + 1.08 + 1.728)) < 1e-6

    # header units + value-level units (mm, m, cm; volume in L; weight in g/kg)
    h2 = ["产品名称", "货号", "箱数", "单箱长(mm)", "单箱宽(mm)", "单箱高(mm)", "单箱毛重(kg)",
          "行总体积(L)", "行总重量(kg)"]
    wb2 = _workbook([
        ("箱单", [
            h2,
            ["箱体一", "B-1", 2, 1200, 800, 600, 24, 1152, 48],
            ["箱体二", "B-2", 1, "1.2m", "80cm", "600mm", "24000g", "576L", "24kg"],
        ]),
    ])
    up2 = upload(client, sup["id"], "表头与单元格单位.xlsx", wb2, shipment_name="表头与单元格单位批次")
    assert wait_task(client, up2["task_id"])["status"] == "done"
    sh2 = client.get(f"/api/shipments/{up2['shipment_id']}").json()
    l2 = {l["item_no"]: l for l in sh2["lines"]}
    assert (l2["B-1"]["length_cm"], l2["B-1"]["width_cm"], l2["B-1"]["height_cm"]) == (120.0, 80.0, 60.0)
    assert (l2["B-2"]["length_cm"], l2["B-2"]["width_cm"], l2["B-2"]["height_cm"]) == (120.0, 80.0, 60.0)
    # L -> CBM and g -> kg
    assert l2["B-1"]["line_volume_cbm"] == 1.152 and l2["B-1"]["line_weight_kg"] == 48.0
    assert l2["B-2"]["gross_weight_kg"] == 24.0 and l2["B-2"]["line_weight_kg"] == 24.0
    assert all("unit_assumed_cm" not in _line_warning_codes(l) for l in sh2["lines"])


def test_combined_dimension_units_and_unqualified_default_warning(client):
    headers = ["产品名称", "货号", "箱数", "单箱尺寸", "单箱毛重(kg)"]
    wb = _workbook([
        ("箱单", [
            headers,
            ["宽体货", "W-1", 2, "1200mm x 80cm x 0.6m", 24],
            ["宽体货2", "W-2", 1, "1.2m*0.8m*0.6m", 24],
            ["宽体货3", "W-3", 1, "120,0 x 80,0 x 60,0 cm", 24],
        ]),
    ])
    sup = create_supplier(client, "多单位供应商-组合尺寸")
    up = upload(client, sup["id"], "组合尺寸混单位.xlsx", wb, shipment_name="组合尺寸批次")
    assert wait_task(client, up["task_id"])["status"] == "done"
    sh = client.get(f"/api/shipments/{up['shipment_id']}").json()
    assert sh["line_count"] == 3
    for line in sh["lines"]:
        assert (line["length_cm"], line["width_cm"], line["height_cm"]) == (120.0, 80.0, 60.0)
        assert line["derived_volume_cbm"] == round(0.576 * line["carton_count"], 4)
        assert "unit_assumed_cm" not in _line_warning_codes(line)
    assert abs(sh["total_volume_cbm"] - (2 + 1 + 1) * 0.576) < 1e-6

    # No unit anywhere -> keep the documented cm default, but never silently: add an explicit warning.
    h2 = ["产品名称", "货号", "箱数", "单箱长", "单箱宽", "单箱高", "单箱毛重"]
    wb2 = _workbook([("箱单", [h2, ["无单位货", "N-1", 1, 120, 80, 60, 10]])])
    up2 = upload(client, sup["id"], "未写单位.xlsx", wb2, shipment_name="无单位批次")
    assert wait_task(client, up2["task_id"])["status"] == "done"
    sh2 = client.get(f"/api/shipments/{up2['shipment_id']}").json()
    line = sh2["lines"][0]
    assert (line["length_cm"], line["width_cm"], line["height_cm"]) == (120.0, 80.0, 60.0)
    assert "unit_assumed_cm" in _line_warning_codes(line)
    assert (line["extra"] or {}).get("unit_info", {}).get("length_unit_known") is False
