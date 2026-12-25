from __future__ import annotations

import io
import json
from time import time

from openpyxl import load_workbook

from conftest import create_supplier, make_xlsx, sample_xlsx, upload, wait_task


def _sheets(content: bytes) -> dict:
    wb = load_workbook(io.BytesIO(content))
    return {ws.title: ws for ws in wb.worksheets}


def test_defaults_docs_templates_and_validation(client):
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").json()["info"]["title"].startswith("多供应商箱单")
    health = client.get("/api/health").json()
    assert health["status"] == "ok" and health["database"] == "ok"

    types = client.get("/api/container-types").json()
    by_code = {c["code"]: c for c in types}
    assert by_code["20GP"]["inner_length_cm"] == 590 and by_code["20GP"]["inner_width_cm"] == 235 and by_code["20GP"]["inner_height_cm"] == 239
    assert by_code["20GP"]["nominal_volume_cbm"] == 33.2 and by_code["20GP"]["max_payload_kg"] == 28000
    assert by_code["40GP"]["nominal_volume_cbm"] == 67.7 and by_code["40GP"]["max_payload_kg"] == 28800
    assert by_code["40HQ"]["inner_height_cm"] == 269 and by_code["40HQ"]["nominal_volume_cbm"] == 76.4 and by_code["40HQ"]["max_payload_kg"] == 26500
    for code in ("20GP", "40GP", "40HQ"):
        assert 0.78 <= by_code[code]["effective_load_factor"] <= 0.85
        assert abs(by_code[code]["effective_volume_cbm"] - round(by_code[code]["nominal_volume_cbm"] * by_code[code]["effective_load_factor"], 4)) < 1e-6

    # container type editing + effective volume recompute
    r = client.patch(f"/api/container-types/{by_code['20GP']['id']}", json={"effective_load_factor": 0.85, "max_cargo_cbm": 30.0, "max_payload_kg": 27500})
    assert r.status_code == 200, r.text
    ct = r.json()
    assert ct["effective_load_factor"] == 0.85 and ct["max_cargo_cbm"] == 30.0 and ct["max_payload_kg"] == 27500
    assert ct["effective_volume_cbm"] == round(30.0 * 0.85, 4)
    r = client.patch(f"/api/container-types/{by_code['20GP']['id']}", json={"effective_load_factor": 1.2})
    assert r.status_code == 422
    assert client.get("/api/settings").json()["lcl_threshold_cbm"] == 20.0
    assert client.get("/api/settings").json()["stack_max_layers"] == 8
    assert client.patch("/api/settings", json={"lcl_threshold_cbm": 18, "stack_max_layers": 7}).json()["lcl_threshold_cbm"] == 18

    # templates
    wb = load_workbook(io.BytesIO(client.get("/api/templates/sample").content))
    assert "供应商箱单（示例）" in wb.sheetnames and wb["供应商箱单（示例）"].max_row == 7
    assert wb["供应商箱单（示例）"].freeze_panes == "A2"
    wb2 = load_workbook(io.BytesIO(client.get("/api/templates/unified").content))
    assert "统一箱单汇总" in wb2.sheetnames
    headers = [c.value for c in wb2["统一箱单汇总"][1]]
    for must in ("供应商", "产品名称", "货号/型号", "每箱件数", "箱数", "单箱长(cm)", "单箱毛重(kg)", "行总体积(CBM)", "来源文件", "人工修正"):
        assert must in headers

    # validation failures
    sup = create_supplier(client, "校验供应商")
    r = client.post("/api/files/upload", data={"supplier_id": str(sup["id"])}, files=[("files", ("bad.exe", b"MZ", "application/octet-stream"))])
    assert r.status_code == 415
    r = client.post("/api/files/upload", data={"supplier_id": str(sup["id"])}, files=[("files", ("fake.xlsx", b"not a zip", "application/octet-stream"))])
    assert r.status_code == 415
    r = client.post("/api/files/upload", data={"supplier_id": str(sup["id"])}, files=[("files", ("fake.pdf", b"hello", "application/pdf"))])
    assert r.status_code == 415
    r = client.post("/api/files/upload", data={"supplier_name": "无文件供应商"}, files=[("files", ("empty.xlsx", b"", "application/octet-stream"))])
    assert r.status_code == 415
    r = client.post("/api/files/upload", files=[("files", ("sample.xlsx", sample_xlsx(), "application/octet-stream"))])
    assert r.status_code == 400
    # no audit -> errors don't leave files/rows
    assert client.get("/api/shipments").json() == []
    logs = client.get("/api/audit-logs?limit=50").json()
    actions = {x["action"] for x in logs}
    assert "container_type.update" in actions and "settings.update" in actions and "supplier.create" in actions


def test_sample_upload_recommend_pack_excel_and_unified(client):
    sup = create_supplier(client, "明辉家具厂")
    data = client.get("/api/templates/sample").content
    up = upload(client, sup["id"], "示例箱单.xlsx", data, shipment_name="端到端批次")
    assert up["task_id"] and up["task_ids"] and len(up["files"]) == 1 and up["files"][0]["duplicate"] is False
    task = wait_task(client, up["task_id"])
    assert task["status"] == "done", task
    meta = task["result"]
    assert meta["lines_parsed"] == 6 and meta["lines_created"] == 6 and meta["lines_merged"] == 0
    assert meta["template_reused"] is False and meta["template"]["id"] is not None
    # SSE endpoint emits the final done event and closes
    with client.stream("GET", f"/api/tasks/{up['task_id']}/events") as sse:
        body = "".join(sse.iter_text())
    assert "event: progress" in body and '"status": "done"' in body and '"progress": 100' in body
    # original uploaded file is downloadable for traceability
    fid = up["files"][0]["upload_file_id"]
    raw = client.get(f"/api/files/{fid}/download")
    assert raw.status_code == 200 and raw.content == data

    shipment = client.get(f"/api/shipments/{up['shipment_id']}").json()
    assert len(shipment["lines"]) == 6 and shipment["total_cartons"] == 104
    assert abs(shipment["total_volume_cbm"] - 31.762) < 1e-6
    assert abs(shipment["total_weight_kg"] - 2492) < 1e-6
    assert shipment["blocked_count"] == 0 and shipment["issue_count"] == 0
    assert all(l["source_file"] == "示例箱单.xlsx" and l["source_row_no"] for l in shipment["lines"])
    assert all(l["packable"] for l in shipment["lines"])
    # content hash dedupe
    dup = upload(client, sup["id"], "改名重复文件.xlsx", data, shipment_id=up["shipment_id"], shipment_name=None)
    assert dup["duplicates"] and dup["files"][0]["duplicate"] is True and len(dup["duplicates"]) == 1
    dup_task = wait_task(client, dup["task_id"])
    assert dup_task["status"] == "done" and dup_task["result"]["duplicate"] is True
    assert len(client.get(f"/api/shipments/{up['shipment_id']}").json()["files"]) == 1

    # template mapping auto-saved
    mappings = client.get(f"/api/template-mappings?supplier_id={sup['id']}").json()
    assert len(mappings) == 1 and mappings[0]["source"] == "auto"
    assert mappings[0]["aliases"]["product_name"] == ["产品名称"] and "箱数" in mappings[0]["aliases"]["carton_count"]

    # unified Excel (our own format) with overlay summary
    r = client.get(f"/api/shipments/{up['shipment_id']}/unified-excel")
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
    sheets = _sheets(r.content)
    assert list(sheets) == ["统一箱单汇总", "供应商汇总", "来源追溯", "填写说明"]
    ws = sheets["统一箱单汇总"]
    headers = [c.value for c in ws[1]]
    assert headers[:6] == ["序号", "供应商", "产品名称", "货号/型号", "每箱件数", "箱数"]
    assert ws.max_row == 7 and ws.max_column == len(headers)
    assert ws.freeze_panes == "A2" and ws.auto_filter.ref
    assert all(ws.column_dimensions[c].width for c in ("A", "B", "C", "V"))
    summary_ws = sheets["供应商汇总"]
    assert summary_ws.cell(row=2, column=1).value == "明辉家具厂" and summary_ws.cell(row=2, column=3).value == 104
    assert summary_ws.cell(row=3, column=1).value == "合计" and abs(summary_ws.cell(row=3, column=4).value - 31.762) < 1e-6
    trace_ws = sheets["来源追溯"]
    assert trace_ws.cell(row=2, column=5).value == "示例箱单.xlsx"
    assert all(sh.freeze_panes and sh.auto_filter.ref for sh in sheets.values())

    # recommend (no price inputs -> no invented money)
    t0 = time()
    r = client.post("/api/plans/recommend", json={"shipment_id": up["shipment_id"], "selected_strategy": "A", "options": {}})
    assert r.status_code == 201, r.text
    plan = r.json()
    rec = plan["recommendation"]
    A, B = rec["strategies"]["A"], rec["strategies"]["B"]
    assert A["container_count"] == 1 and A["containers"][0]["code"] == "40GP" and A["containers"][0]["loaded_carton_count"] == 104
    assert B["container_count"] == 1 and B["containers"][0]["code"] == "40GP"
    assert A["lcl"] is None and B["lcl"] is None and A["unpackable"]["carton_count"] == 0
    assert A["cost"] is None and B["cost"] is None
    assert any("20GP 不满足容积/载重门限" in x["message"] for x in A["trace"])
    assert any("选择 1×40GP" in x["message"] for x in A["trace"])
    assert A["summary"].startswith("方案A 小柜优先：推荐 1×40GP") and not A["summary"].endswith("。。")
    # every sheet has frozen header and filters, and plan still recommended state
    assert plan["status"] == "recommended" and plan["cost_summary"] is None and time() - t0 < 120

    # pack plan A
    r = client.post(f"/api/plans/{plan['id']}/pack", json={"strategy": "A"})
    assert r.status_code == 200, r.text
    packed = r.json()
    assert packed["status"] == "packed" and packed["selected_strategy"] == "A"
    assert len(packed["containers"]) == 1
    c = packed["containers"][0]
    assert c["code"] == "40GP" and c["loaded_carton_count"] == 104 and c["loaded_volume_cbm"] == 31.762
    assert abs(c["loaded_weight_kg"] - 2492) < 1e-6 and c["weight_utilization"] < 0.1
    assert c["health"] in ("green", "yellow") and len(c["cg"]["warnings"]) >= 1  # tail-heavy CG warning expected
    assert c["volume_utilization"] < 1 and c["effective_utilization"] < 1
    items = packed["packed_items"]
    assert len(items) == 104 and [i["step_no"] for i in items] == list(range(1, 105))
    assert all(i["container_no"] == "C1" for i in items)
    # no overlap, within bounds, coordinates present, rotation labels present
    L, W, H = c["inner_length_cm"], c["inner_width_cm"], c["inner_height_cm"]
    for i, a in enumerate(items):
        assert a["x_cm"] >= 0 and a["y_cm"] >= 0 and a["z_cm"] >= 0
        assert a["x_cm"] + a["length_cm"] <= L + 1e-6 and a["y_cm"] + a["width_cm"] <= W + 1e-6 and a["z_cm"] + a["height_cm"] <= H + 1e-6
        assert a["rotation_label"] and a["notes"] and a["supplier_name"] == "明辉家具厂"
        for b in items[i + 1:]:
            sep = (a["x_cm"] + a["length_cm"] <= b["x_cm"] + 1e-6 or b["x_cm"] + b["length_cm"] <= a["x_cm"] + 1e-6 or
                   a["y_cm"] + a["width_cm"] <= b["y_cm"] + 1e-6 or b["y_cm"] + b["width_cm"] <= a["y_cm"] + 1e-6 or
                   a["z_cm"] + a["height_cm"] <= b["z_cm"] + 1e-6 or b["z_cm"] + b["height_cm"] <= a["z_cm"] + 1e-6)
            assert sep, f"overlap between {a['step_no']} and {b['step_no']}"
    assert packed["unpacked_items"] == []
    assert packed["summary_stats"]["total_unpacked_cartons"] == 0
    assert any(x["action"] == "initial_solve" for x in packed["pack_log"])
    # get plan/detail consistency
    again = client.get(f"/api/plans/{plan['id']}").json()
    assert len(again["packed_items"]) == 104 and again["status"] == "packed"

    # choose plan B and pack again (replaces previous results, still one container)
    r = client.post(f"/api/plans/{plan['id']}/pack", json={"strategy": "B"})
    assert r.status_code == 200 and r.json()["selected_strategy"] == "B" and len(r.json()["packed_items"]) == 104

    # Excel export
    r = client.get(f"/api/plans/{plan['id']}/excel")
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
    assert "%E8%A3%85%E6%9F%9C" in r.headers["content-disposition"] or "filename*=UTF-8" in r.headers["content-disposition"]
    sh = _sheets(r.content)
    expected_sheets = ["装柜总方案", "柜型汇总", "装柜大白话总则", "装柜顺序指令（大白话）", "分层俯视图", "装载明细", "未装入或LCL货物清单",
                       "箱单识别结果与来源追溯", "统一箱单汇总", "推荐推演过程"]
    for name in expected_sheets:
        assert name in sh, name
        assert sh[name].freeze_panes == "A2", name
        assert sh[name].auto_filter.ref, name
        assert sh[name].column_dimensions["A"].width, name
    summary = sh["装柜总方案"]
    summary_text = "\n".join(str(c.value) for row in summary.iter_rows() for c in row if c.value)
    assert "方案A（小柜优先）推荐结论" in summary_text and "方案B（最少箱数/成本优先）推荐结论" in summary_text
    assert "转LCL情况" in summary_text and "1×40GP" in summary_text
    order_headers = [c.value for c in sh["装柜顺序指令（大白话）"][1]]
    for must in ("装柜步骤序号", "集装箱编号", "箱号或货号", "供应商", "产品名称", "单箱尺寸cm", "单箱毛重kg", "本步装入数量",
                 "柜内位置距柜尾/距左侧/距底面cm", "旋转方向", "堆码说明", "备注",
                 "第几层（1=柜底）", "摆法简称（正放/横放/竖放）", "大白话摆放指令",
                 "包装朝向详细说明（照此核对）", "下方支撑（放在谁上面）", "放好后检查"):
        assert must in order_headers, must
    assert sh["装柜顺序指令（大白话）"].max_row == 105
    # every operator-facing row really carries a plain-language posture + instruction and check
    posture_idx = order_headers.index("摆法简称（正放/横放/竖放）") + 1
    action_idx = order_headers.index("大白话摆放指令") + 1
    orientation_idx = order_headers.index("包装朝向详细说明（照此核对）") + 1
    support_idx = order_headers.index("下方支撑（放在谁上面）") + 1
    check_idx = order_headers.index("放好后检查") + 1
    for r in range(2, 106):
        posture = str(sh["装柜顺序指令（大白话）"].cell(row=r, column=posture_idx).value)
        action = str(sh["装柜顺序指令（大白话）"].cell(row=r, column=action_idx).value)
        orientation = str(sh["装柜顺序指令（大白话）"].cell(row=r, column=orientation_idx).value)
        support = str(sh["装柜顺序指令（大白话）"].cell(row=r, column=support_idx).value)
        check = str(sh["装柜顺序指令（大白话）"].cell(row=r, column=check_idx).value)
        assert any(k in posture for k in ("正放", "横着侧放", "竖着放")), posture
        assert f"第{r - 1}步" in action and "进" in action and "柜" in action
        assert "前后" in orientation and "左右" in orientation and "放好后" in orientation
        assert "柜底" in support or "步的箱子上" in support
        assert "不悬空" in check and "不出柜" in check
    guide_text = "\n".join(str(c.value) for row in sh["装柜大白话总则"].iter_rows() for c in row if c.value is not None)
    assert "从最里面往外装" in guide_text and "防跌落靠摆法，不靠绑带" in guide_text
    assert "正放" in guide_text and "横着侧放" in guide_text and "竖着放" in guide_text
    assert sh["装柜大白话总则"].freeze_panes == "A2" and sh["装柜大白话总则"].auto_filter.ref
    # top view sheet contains step numbers
    top_vals = [str(c.value) for row in sh["分层俯视图"].iter_rows() for c in row if c.value is not None]
    assert any(v.isdigit() and int(v) >= 1 for v in top_vals) and sh["分层俯视图"].max_column > 10
    # container summary columns required
    sum_headers = [c.value for c in sh["柜型汇总"][1]]
    for must in ("箱型", "数量", "公称容积(CBM)", "有效容积(CBM)", "实际装入体积(CBM)", "体积利用率", "实际装入重量(kg)",
                 "重量利用率", "装入箱数", "未装入箱数", "健康度"):
        assert must in sum_headers
    detail_headers = [c.value for c in sh["装载明细"][1]]
    for must in ("集装箱编号", "层号", "装柜步骤序号", "距柜尾(cm)", "距左侧(cm)", "距底面(cm)", "供应商", "产品名称"):
        assert must in detail_headers
    trace_headers = [c.value for c in sh["箱单识别结果与来源追溯"][1]]
    for must in ("来源供应商", "来源文件", "原始行号/位置", "置信度", "人工修正标记"):
        assert must in trace_headers
    assert sh["箱单识别结果与来源追溯"].max_row == 7
    # unified sheet in plan workbook
    assert "统一箱单汇总" in sh and sh["统一箱单汇总"].max_row == 7


def test_template_reuse_merge_and_supplier_isolation(client):
    headers = ["产品名称", "货号", "每箱件数", "箱数", "单箱长(cm)", "单箱宽(cm)", "单箱高(cm)", "单箱毛重(kg)"]
    sup_a = create_supplier(client, "甲供应商")
    sup_b = create_supplier(client, "乙供应商")
    f1 = make_xlsx(headers, [["同款椅子", "CHAIR-01", 4, 2, 60, 40, 30, 12]])
    f2 = make_xlsx(headers, [["同款椅子", "CHAIR-01", 4, 3, 60, 40, 30, 12]])
    up1 = upload(client, sup_a["id"], "甲-1.xlsx", f1, shipment_name="合并隔离批次")
    t1 = wait_task(client, up1["task_id"])
    assert t1["status"] == "done" and t1["result"]["template_reused"] is False
    sid = up1["shipment_id"]
    # second file for the same supplier: same headers -> template reused, row merged/summed
    up2 = upload(client, sup_a["id"], "甲-2.xlsx", f2, shipment_id=sid, shipment_name=None)
    t2 = wait_task(client, up2["task_id"])
    assert t2["status"] == "done" and t2["result"]["template_reused"] is True, t2
    assert t2["result"]["lines_merged"] == 1 and t2["result"]["lines_created"] == 0
    # same file bytes for a different supplier: isolated (no merge, no cross-supplier hash collision)
    up3 = upload(client, sup_b["id"], "乙-1.xlsx", f1, shipment_id=sid, shipment_name=None)
    t3 = wait_task(client, up3["task_id"])
    assert t3["status"] == "done" and t3["result"]["lines_created"] == 1 and t3["result"]["lines_merged"] == 0
    sh = client.get(f"/api/shipments/{sid}").json()
    assert len(sh["lines"]) == 2 and sh["supplier_count"] == 2
    by_sup = {l["supplier_name"]: l for l in sh["lines"]}
    a, b = by_sup["甲供应商"], by_sup["乙供应商"]
    assert a["carton_count"] == 5 and b["carton_count"] == 2
    assert a["line_volume_cbm"] == round(5 * 0.072, 4) and b["line_volume_cbm"] == round(2 * 0.072, 4)
    assert a["source_files"] == ["甲-1.xlsx", "甲-2.xlsx"] and set(r["file_name"] for r in a["source_refs"]) == {"甲-1.xlsx", "甲-2.xlsx"}
    assert b["source_files"] == ["乙-1.xlsx"]
    assert any(w["code"] == "merged_sources" for w in a["warnings"])
    # supplier 2 has its own independently learned template mapping
    ma = client.get(f"/api/template-mappings?supplier_id={sup_a['id']}").json()
    mb = client.get(f"/api/template-mappings?supplier_id={sup_b['id']}").json()
    assert len(ma) == 1 and len(mb) == 1 and ma[0]["id"] != mb[0]["id"]
    assert ma[0]["use_count"] >= 1
    # manual template mapping create/update/delete
    r = client.post("/api/template-mappings", json={"supplier_id": sup_a["id"], "name": "手工映射", "aliases": {"product_name": ["品名A", "产品"], "carton_count": ["外箱数"]}})
    assert r.status_code == 201
    mid = r.json()["id"]
    r = client.patch(f"/api/template-mappings/{mid}", json={"aliases": {"product_name": ["名称X"]}})
    assert r.status_code == 200 and r.json()["source"] == "manual" and r.json()["aliases"] == {"product_name": ["名称X"]}
    assert client.post("/api/template-mappings", json={"supplier_id": sup_a["id"], "name": "坏映射", "aliases": {"not_a_field": ["x"]}}).status_code == 422
    assert client.delete(f"/api/template-mappings/{mid}").json()["ok"] is True
    # unified Excel reflects overlay totals per supplier
    wb = load_workbook(io.BytesIO(client.get(f"/api/shipments/{sid}/unified-excel").content))
    s = wb["供应商汇总"]
    rows = {s.cell(row=r, column=1).value: s.cell(row=r, column=3).value for r in range(2, s.max_row + 1)}
    assert rows["甲供应商"] == 5 and rows["乙供应商"] == 2 and rows["合计"] == 7
