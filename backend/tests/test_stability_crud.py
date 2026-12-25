from __future__ import annotations

import io

from openpyxl import load_workbook

from conftest import create_supplier, make_xlsx, sample_xlsx, upload, wait_task
from app.services.export_excel import _plain_orientation


def test_stability_guarantees_and_packing_modes(client):
    sup = create_supplier(client, "稳定性测试供应商")
    sample = client.get("/api/templates/sample").content
    up = upload(client, sup["id"], "稳定性样例.xlsx", sample, shipment_name="稳定性批次")
    assert wait_task(client, up["task_id"])["status"] == "done"
    # layer-first stable placement mode, explicit 0.80 support floor (pure loading logic, no external fixing)
    r = client.post("/api/plans/recommend", json={
        "shipment_id": up["shipment_id"], "selected_strategy": "A",
        "options": {"packing_mode": "layer_first", "min_support_ratio": 0.80, "stack_max_layers": 8},
    })
    assert r.status_code == 201, r.text
    plan = r.json()
    rec = plan["recommendation"]["strategies"]["A"]
    c = rec["containers"][0]
    st = c["stability"]
    assert st["dimensions_ok"] is True and st["anti_fall_ok"] is True
    assert st["logic_only"] is True and st["external_fixation_assumed"] is False
    assert st["out_of_bounds_count"] == 0 and st["overlap_count"] == 0 and st["floating_count"] == 0
    assert st["heavy_over_light_count"] == 0 and st["center_unsupported_count"] == 0
    assert st["min_support_ratio"] >= 0.80 - 1e-6 and st["min_support_ratio_required"] == 0.80
    assert "层铺" in c["strategy_label"] and "层铺" in c["notes"][0]
    assert plan["options"]["packing_mode"] == "layer_first"
    packed = client.post(f"/api/plans/{plan['id']}/pack", json={"strategy": "A"}).json()
    pc = packed["containers"][0]
    st2 = pc["stability"]
    assert st2["dimensions_ok"] and st2["anti_fall_ok"] and st2["score"] >= 60
    items = packed["packed_items"]
    assert len(items) == 104
    # every carton within bounds; every raised carton has support ratio >= 80%, centred support and no external-fixing field
    L, W, H = pc["inner_length_cm"], pc["inner_width_cm"], pc["inner_height_cm"]
    for it in items:
        assert it["x_cm"] >= 0 and it["y_cm"] >= 0 and it["z_cm"] >= 0
        assert it["x_cm"] + it["length_cm"] <= L + 1e-6 and it["y_cm"] + it["width_cm"] <= W + 1e-6 and it["z_cm"] + it["height_cm"] <= H + 1e-6
        assert it["support_centered"] is True and it["stack_confirm"] is False
        assert "lashing_required" not in it
        if it["layer_no"] > 1:
            assert it["support_ratio"] >= 0.80 - 1e-6 and it["stability_note"]
    # heavy/large products first: all sofas (55kg) and tables (38kg) must be below lighter cartons when stacked
    assert all(it["layer_no"] <= 8 for it in items)
    # layer-first puts heavy/large items on the floor (bottom layer) before stacking
    bottom = [it for it in items if it["layer_no"] == 1]
    assert len(bottom) >= 20
    assert all("绑" not in (it["stability_note"] or "") for it in items)

    # compact column mode is selectable and still passes all hard logic-only anti-fall / dimension checks
    r2 = client.post("/api/plans/recommend", json={
        "shipment_id": up["shipment_id"], "selected_strategy": "B",
        "options": {"packing_mode": "compact", "min_support_ratio": 0.80},
    })
    assert r2.status_code == 201, r2.text
    p2 = client.post(f"/api/plans/{r2.json()['id']}/pack", json={"strategy": "B"}).json()
    st3 = p2["containers"][0]["stability"]
    assert st3["packing_mode"] == "compact" and st3["dimensions_ok"] and st3["anti_fall_ok"]
    assert p2["summary_stats"]["total_loaded_cartons"] == 104

    # Excel: stability columns + plain-language validation rows (no lashing advice)
    wb = load_workbook(io.BytesIO(client.get(f"/api/plans/{packed['id']}/excel").content))
    sh = wb["柜型汇总"]
    headers = [cell.value for cell in sh[1]]
    for must in ("防跌落稳定评分", "尺寸/防跌落/支撑校验"):
        assert must in headers
    summary = "\n".join(str(cell.value) for row in wb["装柜总方案"].iter_rows() for cell in row if cell.value is not None)
    assert "① 尺寸/越界硬校验" in summary and "② 防跌落稳定硬校验（纯装柜逻辑）" in summary and "③ 不依赖外部加固" in summary
    assert "层铺稳定优先" in summary
    assert "不依赖外部加固" in summary and "本方案不靠绑带等外力" in summary
    assert "请确认绑扎" not in summary and "需要绑扎" not in summary
    order_text = "\n".join(str(cell.value) for row in wb["装柜顺序指令（大白话）"].iter_rows() for cell in row if cell.value is not None)
    assert "底部支撑率" in order_text and "纯装柜逻辑" in order_text and "需绑扎" not in order_text
    # supplier rename must propagate to saved plan snapshots (packed items) so UI/Excel labels stay consistent
    renamed = "稳定性测试供应商（改名）"
    rr = client.patch(f"/api/suppliers/{sup['id']}", json={"name": renamed})
    assert rr.status_code == 200 and rr.json()["name"] == renamed, rr.text
    refreshed = client.get(f"/api/plans/{packed['id']}").json()
    assert {i["supplier_name"] for i in refreshed["packed_items"]} == {renamed}
    assert {i["supplier_name"] for i in client.get(f"/api/shipments/{up['shipment_id']}").json()["lines"]} == {renamed}
    assert {i["supplier_name"] for i in refreshed["unpacked_items"]} <= {renamed}


def test_plain_language_orientation_for_loaders():
    base = {"orig_length_cm": 120.0, "orig_width_cm": 80.0, "orig_height_cm": 60.0, "weight_kg": 10.0}
    cases = {
        "0": ((120, 80, 60), "正放"),
        "90": ((80, 120, 60), "正放"),
        "flip_l": ((120, 60, 80), "横着侧放"),
        "flip_hl": ((60, 120, 80), "横着侧放"),
        "flip_w": ((80, 60, 120), "竖着放"),
        "flip_hw": ((60, 80, 120), "竖着放"),
    }
    for code, (dims, expected_short) in cases.items():
        item = {**base, "rotation_code": code, "length_cm": dims[0], "width_cm": dims[1], "height_cm": dims[2]}
        short, detail = _plain_orientation(item)
        assert expected_short in short, (code, short)
        assert "前后" in detail and "左右" in detail and "放好后" in detail and "原箱" in detail
        assert "120×80×60" in detail and f"{dims[0]}×{dims[1]}×{dims[2]}" in detail
        if code.startswith("flip_"):
            assert "允许倒置/侧翻" in detail and "不要硬翻" in detail
    # an unknown rotation never invents an orientation; it tells the loader to measure/ask
    unknown, detail = _plain_orientation({**base, "rotation_code": "other", "length_cm": 1, "width_cm": 2, "height_cm": 3})
    assert "按尺寸放" in unknown and "问负责人" in detail


def test_crud_delete_supplier_file_line_shipment_plan(client):
    headers = ["产品名称", "货号", "每箱件数", "箱数", "单箱长(cm)", "单箱宽(cm)", "单箱高(cm)", "单箱毛重(kg)"]
    sup_a = create_supplier(client, "甲供应商-可删除")
    sup_b = create_supplier(client, "乙供应商-可删除")
    up_a = upload(client, sup_a["id"], "甲.xlsx", make_xlsx(headers, [["甲方货物", "A-1", 1, 2, 50, 40, 30, 8]]), shipment_name="可删除批次")
    sid = up_a["shipment_id"]
    assert wait_task(client, up_a["task_id"])["status"] == "done"
    up_b = upload(client, sup_b["id"], "乙.xlsx", make_xlsx(headers, [["乙方货物", "B-1", 1, 3, 60, 40, 30, 9]]), shipment_id=sid, shipment_name=None)
    assert wait_task(client, up_b["task_id"])["status"] == "done"
    sh = client.get(f"/api/shipments/{sid}").json()
    assert sh["line_count"] == 2 and sh["file_count"] == 2 and sh["supplier_count"] == 2
    # plan (LCL-only cargo still stores a plan) then pack
    plan = client.post("/api/plans/recommend", json={"shipment_id": sid, "options": {}}).json()
    plan = client.post(f"/api/plans/{plan['id']}/pack", json={"strategy": "A"}).json()
    assert plan["status"] == "packed" and plan["summary_stats"]["total_unpacked_cartons"] == 5
    # DELETE plan
    r = client.delete(f"/api/plans/{plan['id']}")
    assert r.status_code == 200 and r.json()["ok"] and r.json()["deleted"]["plans"] == 1
    assert client.get("/api/plans").json() == []
    assert client.get(f"/api/plans/{plan['id']}").status_code == 404
    # re-plan, then DELETE a line -> stale plan is removed automatically
    plan2 = client.post("/api/plans/recommend", json={"shipment_id": sid, "options": {}}).json()
    line_b = [l for l in client.get(f"/api/shipments/{sid}").json()["lines"] if l["supplier_name"] == sup_b["name"]][0]
    r = client.delete(f"/api/lines/{line_b['id']}")
    assert r.status_code == 200 and r.json()["deleted"]["plans"] == 1
    assert client.get("/api/plans").json() == []
    sh = client.get(f"/api/shipments/{sid}").json()
    assert sh["line_count"] == 1 and all(l["supplier_name"] == sup_a["name"] for l in sh["lines"])

    # invalidate with a plan again, then DELETE upload file -> its merged/recognised lines and plans go too
    plan3 = client.post("/api/plans/recommend", json={"shipment_id": sid, "options": {}}).json()
    file_a_id = up_a["files"][0]["upload_file_id"]
    r = client.delete(f"/api/files/{file_a_id}")
    assert r.status_code == 200, r.text
    d = r.json()["deleted"]
    assert d["lines_deleted"] == 1 and d["plans"] == 1 and d["shipment_deleted"] is False
    sh = client.get(f"/api/shipments/{sid}").json()
    assert sh["line_count"] == 0 and sh["file_count"] == 1 and [f["original_filename"] for f in sh["files"]] == ["乙.xlsx"]
    assert client.get("/api/plans").json() == []
    assert client.get(f"/api/files/{file_a_id}/download").status_code == 404

    # DELETE supplier A: its template (and any leftover files/lines) removed, B + shared shipment stay
    ta = client.get(f"/api/template-mappings?supplier_id={sup_a['id']}").json()
    assert len(ta) == 1
    r = client.delete(f"/api/suppliers/{sup_a['id']}")
    assert r.status_code == 200 and r.json()["deleted"]["templates_deleted"] == 1
    assert all(s["id"] != sup_a["id"] for s in client.get("/api/suppliers").json())
    assert len(client.get(f"/api/template-mappings?supplier_id={sup_a['id']}").json()) == 0
    sh = client.get(f"/api/shipments/{sid}").json()
    assert sh["line_count"] == 0 and sh["file_count"] == 1
    assert sh["files"][0]["original_filename"] == "乙.xlsx"
    assert any(s["id"] == sup_b["id"] for s in client.get("/api/suppliers").json())
    # DELETE supplier B: last file of the shared batch is gone -> empty batch auto-removed
    r = client.delete(f"/api/suppliers/{sup_b['id']}")
    assert r.status_code == 200 and r.json()["deleted"]["empty_shipments_deleted"] == 1
    assert client.get(f"/api/shipments/{sid}").status_code == 404
    assert client.get("/api/shipments").json() == []
    assert client.get("/api/suppliers").json() == []

    # DELETE whole shipment path
    sup_c = create_supplier(client, "丙供应商-批次删除")
    up_c = upload(client, sup_c["id"], "丙.xlsx", make_xlsx(headers, [["丙方货物", "C-1", 1, 2, 50, 40, 30, 8]]), shipment_name="整批删除批次")
    assert wait_task(client, up_c["task_id"])["status"] == "done"
    r = client.delete(f"/api/shipments/{up_c['shipment_id']}")
    assert r.status_code == 200, r.text
    assert r.json()["deleted"]["files_deleted"] == 1 and r.json()["deleted"]["lines_deleted"] == 1
    assert client.get(f"/api/shipments/{up_c['shipment_id']}").status_code == 404
    assert client.get(f"/api/files/{up_c['files'][0]['upload_file_id']}/download").status_code == 404
    # supplier itself remains until deleted (user may reuse it for new uploads)
    assert any(s["id"] == sup_c["id"] for s in client.get("/api/suppliers").json())
    assert client.delete(f"/api/suppliers/{sup_c['id']}").status_code == 200
    # deleting an already-deleted supplier is a clean 404
    assert client.delete(f"/api/suppliers/{sup_c['id']}").status_code == 404
