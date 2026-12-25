from __future__ import annotations

import io
import sys
from pathlib import Path

from openpyxl import load_workbook

from conftest import create_supplier, make_xlsx, upload, wait_task

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.bootstrap import DEFAULT_CONTAINER_TYPES  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.models import ContainerType  # noqa: E402
from app.services.packing import (  # noqa: E402
    ContainerSpec, PackBox, PackConfig, Placement, _support_and_flags, attempt_container, box_fits_any_container,
    box_orientations, build_groups, compute_cg, oversize_message, grouping_note,
)


def _box(uid="b1", l=50, w=50, h=50, wt=10, **kw):
    return PackBox(uid=uid, line_id=kw.get("line_id", 1), supplier_id=kw.get("supplier_id", 1), supplier_name=kw.get("supplier_name", "供应商A"),
                   product_name=kw.get("product_name", "货物"), item_no="IT", carton_no="", carton_index=1, length=l, width=w, height=h,
                   weight=wt, stackable=kw.get("stackable", True), allow_rotate_90=kw.get("allow_rotate_90", True),
                   allow_invert=kw.get("allow_invert", False), unload_port=kw.get("unload_port", ""), source_order=kw.get("source_order", 0))


def _specs() -> dict[str, ContainerSpec]:
    db = SessionLocal()
    try:
        rows = db.query(ContainerType).all()
        if rows:
            return {r.code: ContainerSpec.from_orm(r) for r in rows}
    except Exception:
        pass
    finally:
        db.close()
    return {
        d["code"]: ContainerSpec(id=None, code=d["code"], name=d["name"], length=d["inner_length_cm"], width=d["inner_width_cm"],
                                 height=d["inner_height_cm"], nominal_volume=d["nominal_volume_cbm"], max_cargo_cbm=d["max_cargo_cbm"],
                                 max_payload=d["max_payload_kg"], effective_load_factor=d["effective_load_factor"], sort_order=d["sort_order"])
        for d in DEFAULT_CONTAINER_TYPES
    }


def _line(client, shipment_id, idx=0):
    return client.get(f"/api/shipments/{shipment_id}").json()["lines"][idx]


# ---------------------------------------------------------------------------
# recognition: inference, conflict, low confidence & manual confirmation
# ---------------------------------------------------------------------------
def test_inferred_cartons_need_confirmation_before_packing(client):
    sup = create_supplier(client, "推断测试供应商")
    headers = ["产品名称", "货号", "总件数", "每箱件数", "单箱长(cm)", "单箱宽(cm)", "单箱高(cm)", "单箱毛重(kg)"]
    data = make_xlsx(headers, [["折叠桌", "T-001", 25, 10, 50, 40, 30, 8]])
    up = upload(client, sup["id"], "只有总件数.xlsx", data, shipment_name="推断批次")
    t = wait_task(client, up["task_id"])
    assert t["status"] == "done", t
    line = _line(client, up["shipment_id"])
    assert line["carton_count"] == 3 and line["carton_count_inferred"] is True and line["carton_count_confirmed"] is False
    assert "carton_inferred" in [w["code"] for w in line["warnings"]]
    assert "carton_count" in line["low_confidence_fields"]
    assert line["blocking_reasons"] and line["packable"] is False
    # unconfirmed cartons cannot enter recommendation / 3D packing
    r = client.post("/api/plans/recommend", json={"shipment_id": up["shipment_id"], "options": {}})
    assert r.status_code == 422 and "没有可进入3D装柜的货行" in r.json()["detail"]
    # manual confirmation via PATCH
    r = client.patch(f"/api/lines/{line['id']}", json={"carton_count_confirmed": True})
    assert r.status_code == 200, r.text
    fixed = r.json()
    assert fixed["carton_count_confirmed"] is True and fixed["packable"] is True and fixed["manual_corrected"] is True
    assert "carton_count" not in fixed["low_confidence_fields"]
    assert "carton_count_confirmed" in fixed["manual_fields"]
    r = client.post("/api/plans/recommend", json={"shipment_id": up["shipment_id"], "options": {}})
    assert r.status_code == 201, r.text
    plan = r.json()
    # 3 boxes x 0.06 CBM = 0.18 CBM, below the 20 CBM LCL threshold: pure LCL, no container
    A = plan["recommendation"]["strategies"]["A"]
    assert A["container_count"] == 0 and A["lcl"]["recommended"] is True and abs(A["lcl"]["volume_cbm"] - 0.18) < 1e-9
    assert "建议剩余货物走 LCL" in A["summary"]
    # low confidence grey-field semantics survive manual edit of another field
    r = client.patch(f"/api/lines/{line['id']}", json={"length_cm": 60})
    assert r.status_code == 200 and r.json()["derived_volume_cbm"] == 0.216 and r.json()["manual_corrected"] is True


def test_volume_weight_conflict_requires_explicit_choice(client):
    sup = create_supplier(client, "冲突测试供应商")
    headers = ["产品名称", "货号", "箱数", "单箱长(cm)", "单箱宽(cm)", "单箱高(cm)", "单箱毛重(kg)", "行总体积(CBM)", "行总重量(kg)"]
    # derived: 10 * 0.06 = 0.6 CBM, 10 * 2 = 20 kg; annotated: 1.2 CBM, 40 kg -> both conflict
    data = make_xlsx(headers, [["重型支架", "R-1", 10, 50, 40, 30, 2, 1.2, 40]])
    up = upload(client, sup["id"], "冲突箱单.xlsx", data, shipment_name="冲突批次")
    assert wait_task(client, up["task_id"])["status"] == "done"
    line = _line(client, up["shipment_id"])
    assert line["volume_conflict"] is True and line["weight_conflict"] is True
    assert line["declared_volume_cbm"] == 1.2 and line["derived_volume_cbm"] == 0.6
    assert line["declared_weight_kg"] == 40 and line["derived_weight_kg"] == 20
    codes = {w["code"] for w in line["warnings"]}
    assert {"volume_conflict", "weight_conflict"} <= codes
    assert line["volume_source"] == "conflict" and line["weight_source"] == "conflict"
    assert {b["code"] for b in line["blocking_reasons"]} == {"volume_conflict", "weight_conflict"}
    # cannot guess: recommendation blocked until operator chooses
    r = client.post("/api/plans/recommend", json={"shipment_id": up["shipment_id"], "options": {}})
    assert r.status_code == 422
    # choose annotated volume and derived weight
    r = client.patch(f"/api/lines/{line['id']}", json={"volume_basis": "declared", "weight_basis": "derived"})
    assert r.status_code == 200, r.text
    chosen = r.json()
    assert chosen["volume_conflict"] is False and chosen["weight_conflict"] is False
    assert chosen["volume_source"] == "declared" and chosen["volume_basis"] == "declared"
    assert chosen["line_volume_cbm"] == 1.2 and chosen["line_weight_kg"] == 20
    assert chosen["packable"] is True and chosen["manual_corrected"] is True
    assert "volume_basis" in chosen["manual_fields"] and "weight_basis" in chosen["manual_fields"]
    assert chosen["extra"]["resolutions"]["volume"]["basis"] == "declared"
    r = client.patch(f"/api/lines/{line['id']}", json={"volume_basis": "derived", "weight_basis": "declared"})
    assert r.status_code == 200 and r.json()["line_volume_cbm"] == 0.6 and r.json()["line_weight_kg"] == 40
    # derived choice on a row with no declared value is refused
    headers2 = ["产品名称", "货号", "箱数", "单箱长(cm)", "单箱宽(cm)", "单箱高(cm)", "单箱毛重(kg)"]
    up2 = upload(client, sup["id"], "无标注值.xlsx", make_xlsx(headers2, [["裸装货", "N-1", 2, 50, 40, 30, 5]]), shipment_name="无标注批次")
    assert wait_task(client, up2["task_id"])["status"] == "done"
    line2 = _line(client, up2["shipment_id"])
    assert client.patch(f"/api/lines/{line2['id']}", json={"volume_basis": "declared"}).status_code == 422
    assert client.patch(f"/api/lines/{line2['id']}", json={"weight_basis": "declared"}).status_code == 422


def test_oversize_is_never_dropped_and_written_to_unpacked_and_excel(client):
    sup = create_supplier(client, "超尺寸测试供应商")
    headers = ["产品名称", "货号", "每箱件数", "箱数", "单箱长(cm)", "单箱宽(cm)", "单箱高(cm)", "单箱毛重(kg)"]
    rows = [
        ["普通货", "N-1", 1, 2, 50, 40, 30, 8],
        ["超宽设备", "OS-1", 1, 2, 300, 250, 250, 100],
    ]
    up = upload(client, sup["id"], "含超尺寸.xlsx", make_xlsx(headers, rows), shipment_name="超尺寸批次")
    assert wait_task(client, up["task_id"])["status"] == "done"
    r = client.post("/api/plans/recommend", json={"shipment_id": up["shipment_id"], "selected_strategy": "A", "options": {}})
    assert r.status_code == 201, r.text
    plan = r.json()
    A = plan["recommendation"]["strategies"]["A"]
    assert A["unpackable"]["carton_count"] == 2
    msg = A["unpackable"]["items"][0]["message"]
    assert "单箱尺寸超过内宽235cm无法装入，建议侧装/拆装/特殊柜" in msg
    assert "单箱尺寸超过内宽235cm无法装入，建议侧装/拆装/特殊柜" in A["summary"]
    r = client.post(f"/api/plans/{plan['id']}/pack", json={"strategy": "A"})
    assert r.status_code == 200, r.text
    packed = r.json()
    cats = {(u["category"], u["quantity"], u["product_name"]) for u in packed["unpacked_items"]}
    assert ("unpackable", 2, "超宽设备") in cats
    assert ("lcl", 2, "普通货") in cats
    assert any(u["is_oversize"] and "超过内宽235cm" in u["message"] for u in packed["unpacked_items"])
    assert all(u["category"] != "unpacked" for u in packed["unpacked_items"])
    wb = load_workbook(io.BytesIO(client.get(f"/api/plans/{plan['id']}/excel").content))
    ws = wb["未装入或LCL货物清单"]
    all_text = "\n".join(str(c.value) for row in ws.iter_rows() for c in row if c.value is not None)
    assert "尺寸/重量超限未装入" in all_text and "单箱尺寸超过内宽235cm无法装入，建议侧装/拆装/特殊柜" in all_text
    # order sheet must have no rows for the unpackable cartons
    assert wb["装柜顺序指令（大白话）"].max_row == 1 or "超宽设备" not in "\n".join(
        str(c.value) for row in wb["装柜顺序指令（大白话）"].iter_rows() for c in row if c.value is not None)


def test_pack_auto_appends_container_and_resolves_up_to_5_iterations(client):
    """If a stored target sequence leaves non-LCL cartons unplaced, pack auto-appends and re-solves."""
    from app.database import SessionLocal
    from app.models import Plan

    sup = create_supplier(client, "自动追加测试供应商")
    headers = ["产品名称", "货号", "箱数", "单箱长(cm)", "单箱宽(cm)", "单箱高(cm)", "单箱毛重(kg)"]
    # 40 cartons of 1 CBM each; 20GP holds at most 20 of these 100cm cubes.
    content = make_xlsx(headers, [["方箱货", "BOX-100", 40, 100, 100, 100, 20]])
    up = upload(client, sup["id"], "40方.xlsx", content, shipment_name="自动追加批次")
    assert wait_task(client, up["task_id"])["status"] == "done"
    r = client.post("/api/plans/recommend", json={"shipment_id": up["shipment_id"], "selected_strategy": "A", "options": {}})
    assert r.status_code == 201, r.text
    plan = r.json()
    assert plan["recommendation"]["strategies"]["A"]["containers"][0]["code"] == "40GP"
    # Simulate an under-provisioned / stale target sequence: only 1x20GP is planned.
    db = SessionLocal()
    try:
        row = db.get(Plan, plan["id"])
        import json as _json
        rec = _json.loads(_json.dumps(row.recommendation))
        rec["strategies"]["A"]["sequence"] = [{"sequence": 1, "code": "20GP", "name": "20GP 普柜", "locked": False, "reason": "测试用不足目标"}]
        rec["strategies"]["A"]["lcl"] = None
        row.recommendation = rec
        db.add(row)
        db.commit()
    finally:
        db.close()
    r = client.post(f"/api/plans/{plan['id']}/pack", json={"strategy": "A"})
    assert r.status_code == 200, r.text
    packed = r.json()
    log = packed["pack_log"]
    appended = [e for e in log if e["action"] == "auto_append_and_resolve"]
    assert 1 <= len(appended) <= 5, log
    assert len(packed["containers"]) >= 2
    assert {c["code"] for c in packed["containers"]} == {"20GP"}
    assert packed["summary_stats"]["total_loaded_cartons"] + packed["summary_stats"]["total_unpacked_cartons"] == 40
    assert any("自动追加" in (c.get("notes") or [])[-1] if c.get("notes") else False for c in packed["containers"])
    # either every carton was loaded by appended containers or the <20 CBM residual is LCL — never silently lost
    lcl_qty = sum(u["quantity"] for u in packed["unpacked_items"] if u["category"] == "lcl")
    assert packed["summary_stats"]["total_loaded_cartons"] + lcl_qty == 40
    ws = load_workbook(io.BytesIO(client.get(f"/api/plans/{plan['id']}/excel").content))["装柜总方案"]
    summary = "\n".join(str(c.value) for row in ws.iter_rows() for c in row if c.value is not None)
    assert "自动追加" in summary


def test_weight_branch_and_lcl_vs_20gp_comparison(client):
    sup = create_supplier(client, "重货测试供应商")
    headers = ["产品名称", "货号", "每箱件数", "箱数", "单箱长(cm)", "单箱宽(cm)", "单箱高(cm)", "单箱毛重(kg)", "行总体积(CBM)", "行总重量(kg)"]
    # 50 boxes x 0.125 CBM = 6.25 CBM but 50 x 400 kg = 20,000 kg -> below LCL threshold, heavy & close to 20GP payload
    data = make_xlsx(headers, [["重货电机", "M-400", 1, 50, 50, 50, 50, 400, 6.25, 20000]])
    up = upload(client, sup["id"], "重货.xlsx", data, shipment_name="重货批次")
    assert wait_task(client, up["task_id"])["status"] == "done"
    r = client.post("/api/plans/recommend", json={
        "shipment_id": up["shipment_id"], "selected_strategy": "A",
        "options": {"lcl_price_per_cbm": 80, "container20_price": 1500},
    })
    assert r.status_code == 201, r.text
    plan = r.json()
    A = plan["recommendation"]["strategies"]["A"]
    assert A["container_count"] == 0
    assert A["lcl"]["recommended"] is True and A["lcl"]["volume_cbm"] == 6.25 and A["lcl"]["weight_kg"] == 20000
    assert A["lcl"]["chargeable_cbm"] == 20.0  # weight-equivalent 20 CBM > 6.25 CBM
    assert "重量" in A["lcl"]["chargeable_basis"]
    wb_branch = A["weight_branch"]
    assert wb_branch and wb_branch["triggered"] is True
    assert any("高密度" in r for r in wb_branch["reasons"]) and any("20GP" in r for r in wb_branch["reasons"])
    assert wb_branch["one_20gp"]["feasible"] is True and wb_branch["one_20gp"]["fits_volume"] is True and wb_branch["one_20gp"]["fits_weight"] is True
    assert wb_branch["one_20gp"]["estimated_cost"] == 1500.0 and wb_branch["lcl"]["estimated_cost"] == 1600.0
    comp = A["cost"]["lcl_vs_20gp"]
    assert comp["lcl_estimate"]["estimated_cost"] == 1600.0 and comp["one_20gp_estimate"]["estimated_cost"] == 1500.0
    assert comp["cheaper"] == "20GP"
    assert "不经济" in wb_branch["message"] or "请同时比较" in wb_branch["message"]
    # pack -> everything remains in LCL; no container invented, weight branch preserved in lcl_summary
    r = client.post(f"/api/plans/{plan['id']}/pack", json={"strategy": "A"})
    assert r.status_code == 200, r.text
    packed = r.json()
    assert packed["containers"] == [] and packed["packed_items"] == []
    lcl_items = [u for u in packed["unpacked_items"] if u["category"] == "lcl"]
    assert len(lcl_items) == 1 and lcl_items[0]["quantity"] == 50
    assert packed["lcl_summary"]["recommended"] is True and packed["lcl_summary"]["weight_branch"]["triggered"] is True
    assert packed["cost_summary"]["lcl_vs_20gp"]["cheaper"] == "20GP"
    wb = load_workbook(io.BytesIO(client.get(f"/api/plans/{plan['id']}/excel").content))
    summary = "\n".join(str(c.value) for row in wb["装柜总方案"].iter_rows() for c in row if c.value is not None)
    assert "重量修正分支" in summary and "1×20GP整柜估算" in summary and "1600" in summary and "1500" in summary
    assert "转LCL情况" in summary


def test_what_if_locks_and_carton_override(client):
    sup = create_supplier(client, "whatif供应商")
    headers = ["产品名称", "货号", "每箱件数", "箱数", "单箱长(cm)", "单箱宽(cm)", "单箱高(cm)", "单箱毛重(kg)"]
    # 1.0 CBM below LCL threshold -> default rec is LCL
    content = make_xlsx(headers, [["泡棉板", "FM-1", 1, 10, 100, 50, 20, 10]])
    up = upload(client, sup["id"], "whatif.xlsx", content, shipment_name="what-if批次")
    assert wait_task(client, up["task_id"])["status"] == "done"
    line = _line(client, up["shipment_id"])
    r = client.post("/api/plans/recommend", json={"shipment_id": up["shipment_id"], "options": {}})
    assert r.status_code == 201
    base = r.json()
    assert base["recommendation"]["strategies"]["A"]["container_count"] == 0
    assert base["recommendation"]["strategies"]["A"]["lcl"]["recommended"] is True
    # what-if: lock 1x20GP and override carton quantity to 6 for this line
    r = client.post("/api/plans/recommend", json={
        "shipment_id": up["shipment_id"], "selected_strategy": "A", "options": {},
        "what_if": {"locked_containers": [{"code": "20GP", "count": 1}], "carton_overrides": [{"cargo_line_id": line["id"], "cartons": 6}]},
    })
    assert r.status_code == 201, r.text
    plan = r.json()
    rec = plan["recommendation"]
    for key in ("A", "B"):
        st = rec["strategies"][key]
        assert st["container_count"] == 1 and st["containers"][0]["code"] == "20GP" and st["containers"][0]["locked"] is True
        assert st["containers"][0]["loaded_carton_count"] == 6
        assert st["lcl"] is None
        assert any("手动锁定" in t["message"] for t in st["trace"])
    assert plan["options"]["carton_overrides"] == {str(line["id"]): 6}
    assert rec["overrides_applied"] == [{"cargo_line_id": line["id"], "original_cartons": 10, "cartons": 6}]
    # original line in DB is untouched by what-if
    assert _line(client, up["shipment_id"])["carton_count"] == 10
    # pack uses the what-if quantities
    r = client.post(f"/api/plans/{plan['id']}/pack", json={"strategy": "A"})
    assert r.status_code == 200, r.text
    packed = r.json()
    assert len(packed["packed_items"]) == 6 and packed["containers"][0]["loaded_carton_count"] == 6
    assert packed["unpacked_items"] == []
    # choosing an unknown strategy fails cleanly
    assert client.post(f"/api/plans/{plan['id']}/pack", json={"strategy": "C"}).status_code == 422
    assert client.post("/api/plans/recommend", json={"shipment_id": up["shipment_id"], "options": {}, "what_if": {"locked_containers": [{"code": "45HQ", "count": 1}]}}).status_code == 422


# ---------------------------------------------------------------------------
# 3D engine unit checks (coordinates, orientation, stack strength, CG, groups)
# ---------------------------------------------------------------------------
def test_orientations_and_oversize_messages():
    b = _box(l=80, w=60, h=40, allow_rotate_90=False, allow_invert=False)
    assert len(box_orientations(b)) == 1
    b = _box(l=80, w=60, h=40, allow_rotate_90=True, allow_invert=False)
    assert {(o[0], o[1], o[2]) for o in box_orientations(b)} == {(80, 60, 40), (60, 80, 40)}
    b = _box(l=80, w=60, h=40, allow_rotate_90=True, allow_invert=True)
    oris = {(o[0], o[1], o[2]) for o in box_orientations(b)}
    assert oris == {(80, 60, 40), (60, 80, 40), (80, 40, 60), (40, 80, 60), (60, 40, 80), (40, 60, 80)}
    specs = list(_specs().values())
    assert oversize_message(_box(l=300, w=250, h=250), specs) == "单箱尺寸超过内宽235cm无法装入，建议侧装/拆装/特殊柜"
    assert "超过内宽235cm/内高269cm" in oversize_message(_box(l=100, w=280, h=400), specs)
    assert "超过内长1203cm" in oversize_message(_box(l=1300, w=100, h=100), specs)
    assert box_fits_any_container(_box(l=300, w=250, h=250), specs) is False
    assert box_fits_any_container(_box(l=120, w=80, h=20), specs) is True
    # 40HQ-only cargo: fits 40HQ by 269 cm height, not 20GP/40GP
    assert box_fits_any_container(_box(l=50, w=50, h=250), specs) is True
    hp = _specs()["40HQ"]
    b = _box(l=50, w=50, h=250)
    assert any(dx <= hp.length and dy <= hp.width and dz <= hp.height for dx, dy, dz, *_ in box_orientations(b))


def test_packer_respects_rotation_no_invert_weight_limits_and_stacking(client):
    specs = _specs()
    spec = ContainerSpec(id=None, code="TEST", name="测试柜", length=100, width=100, height=160, nominal_volume=1.6,
                         max_cargo_cbm=1.6, max_payload=1000, effective_load_factor=0.8)
    cols = {"allow_rotate_90": False, "allow_invert": False}
    boxes = [_box(uid=f"b{i}", l=80, w=80, h=50, wt=5, **cols) for i in range(8)]
    att = attempt_container(spec, boxes, {}, PackConfig(min_support_ratio=0.55, stack_max_layers=8))
    assert len(att.placements) >= 1
    # only original upright orientation is permitted when rotation & inversion are off
    assert all((p.dx, p.dy, p.dz) == (80, 80, 50) for p in att.placements)
    assert all(p.x + p.dx <= spec.length + 1e-6 and p.y + p.dy <= spec.width + 1e-6 and p.z + p.dz <= spec.height + 1e-6 for p in att.placements)
    # floor holds one carton, height 160 allows three 50cm layers; effective volume 1.28 also allows 4 boxes
    assert len(att.placements) == 3

    # weight limit blocks packing above payload
    specw = ContainerSpec(id=None, code="TW", name="称重柜", length=500, width=200, height=200, nominal_volume=20,
                          max_cargo_cbm=20, max_payload=100, effective_load_factor=0.8)
    att = attempt_container(specw, [_box(uid=f"w{i}", l=50, w=50, h=50, wt=60) for i in range(4)], {}, PackConfig())
    assert len(att.placements) == 1 and att.loaded_weight == 60

    # PURE LOADING-LOGIC STABILITY: non-stackable cartons never carry another carton (no "place then confirm").
    spec2 = ContainerSpec(id=None, code="TS", name="堆码柜", length=50, width=100, height=160, nominal_volume=0.8,
                          max_cargo_cbm=0.8, max_payload=1000, effective_load_factor=0.9)
    lower = _box(uid="low", l=50, w=100, h=40, wt=10, stackable=False)
    upper = _box(uid="up", l=50, w=100, h=40, wt=10, stackable=True)
    att = attempt_container(spec2, [lower, upper], {}, PackConfig(max_attempt_strategies=1, stack_max_layers=8))
    assert len(att.placements) == 1 and len(att.unplaced) == 1
    assert all(not p.stack_confirm for p in att.placements) and all(p.layer_no == 1 for p in att.placements)
    # layer limit is a hard cap: the 3rd+ layer is never placed (carton stays unplaced instead of being flagged)
    spec3 = ContainerSpec(id=None, code="TL", name="限层柜", length=50, width=100, height=200, nominal_volume=1.0,
                          max_cargo_cbm=1.0, max_payload=1000, effective_load_factor=1.0)
    boxes = [_box(uid=f"l{i}", l=50, w=100, h=40, wt=5) for i in range(5)]
    att = attempt_container(spec3, boxes, {}, PackConfig(max_attempt_strategies=1, stack_max_layers=2))
    assert len(att.placements) == 2 and len(att.unplaced) == 3
    assert all(p.layer_no <= 2 for p in att.placements) and all(not p.stack_confirm for p in att.placements)
    assert att.placements[0].support_ratio == 1.0 and att.placements[1].support_centered is True
    # solver default must never produce "place first, confirm stack strength later" or heavy-on-light pairs
    assert PackConfig().min_support_ratio == 0.80
    assert PackConfig().packing_mode == "balanced"


def test_support_logic_gates_reject_unsafe_placements():
    """Direct checks of the pure-logic anti-fall gates (no straps/external fixing assumed)."""
    cfg = PackConfig(min_support_ratio=0.80, stack_max_layers=2)

    def support_placement(x, y, z, dx, dy, dz, layer=1, wt=10, stackable=True):
        return Placement(box=_box(l=dx, w=dy, h=dz, wt=wt, stackable=stackable), x=x, y=y, z=z, dx=dx, dy=dy, dz=dz,
                         rotation_code="0", rotation_label="不旋转", layer_no=layer, support_ratio=1.0, support_centered=True)

    # full support, center over support, equal/lighter weight -> allowed at layer 2
    placed = [support_placement(0, 0, 0, 100, 100, 40, layer=1, wt=10)]
    ok = _support_and_flags(placed, 0, 0, 40, 50, 100, 20, True, cfg, 10)
    assert ok[0] is True and ok[1] == 2 and ok[4] == 1.0 and ok[5] is True
    # support area 80% but center of gravity falls in the gap between two supports -> rejected (would tip)
    placed_gap = [support_placement(0, 0, 0, 40, 60, 40, wt=20), support_placement(60, 0, 0, 40, 60, 40, wt=20)]
    gap = _support_and_flags(placed_gap, 0, 0, 40, 100, 60, 20, True, cfg, 15)
    assert gap[0] is False and gap[4] == 0.8 and gap[5] is False
    # support ratio below the 80% floor -> rejected
    placed_small = [support_placement(0, 0, 0, 30, 60, 40, wt=20)]
    low = _support_and_flags(placed_small, 0, 0, 40, 100, 60, 20, True, cfg, 15)
    assert low[0] is False and low[4] == 0.3
    # heavier carton on a lighter support -> rejected ("重不压轻", no straps to compensate)
    placed_light = [support_placement(0, 0, 0, 100, 100, 40, wt=5)]
    heavy = _support_and_flags(placed_light, 0, 0, 40, 50, 100, 20, True, cfg, 30)
    assert heavy[0] is False
    # support marked non-stackable -> anything above it is rejected
    placed_no_stack = [support_placement(0, 0, 0, 100, 100, 40, wt=20, stackable=False)]
    on_nonstack = _support_and_flags(placed_no_stack, 0, 0, 40, 50, 100, 20, True, cfg, 10)
    assert on_nonstack[0] is False
    # layer cap: a third layer on a two-layer support column is rejected
    placed_two = [support_placement(0, 0, 0, 100, 100, 40, layer=1, wt=20), support_placement(0, 0, 40, 100, 100, 40, layer=2, wt=10)]
    third = _support_and_flags(placed_two, 0, 0, 80, 50, 100, 20, True, cfg, 5)
    assert third[0] is False
    # no floating boxes: z>0 with no support -> rejected
    empty = _support_and_flags([], 0, 0, 40, 50, 100, 20, True, cfg, 5)
    assert empty[0] is False


def test_cg_warnings_and_grouping_order():
    spec = ContainerSpec(id=None, code="CG", name="重心柜", length=200, width=200, height=100, nominal_volume=4,
                         max_cargo_cbm=4, max_payload=1000, effective_load_factor=1.0)
    # single heavy box in the tail/left corner -> lateral deviation > 10% and longitudinal outside 40-60%
    p = Placement(box=_box(l=20, w=20, h=20, wt=100), x=0, y=0, z=0, dx=20, dy=20, dz=20,
                  rotation_code="0", rotation_label="不旋转", layer_no=1)
    cg = compute_cg(spec, [p])
    assert cg["lateral_deviation_pct"] == 90.0 and cg["longitudinal_position_pct"] == 5.0
    codes = {w["code"] for w in cg["warnings"]}
    assert {"cg_lateral", "cg_longitudinal"} <= codes and cg["within_limits"] is False

    boxes = [
        _box(uid="1", supplier_name="乙供应商", unload_port="悉尼"),
        _box(uid="2", supplier_name="甲供应商", unload_port="墨尔本"),
        _box(uid="3", supplier_name="甲供应商", unload_port="悉尼"),
        _box(uid="4", supplier_name="乙供应商", unload_port=""),
    ]
    opts = {"unload_order": True, "port_order": ["悉尼", "墨尔本"], "supplier_zoning": True, "supplier_zone_order": ["甲供应商", "乙供应商"]}
    groups = build_groups(boxes, opts)
    keys = [g[0] for g in groups]
    # tail -> door: last unloaded port (墨尔本) first; unload-first port (悉尼) later; unspecified closest to door.
    assert keys == ["墨尔本|甲供应商", "悉尼|甲供应商", "悉尼|乙供应商", "未指定卸货港|乙供应商"]
    note = grouping_note(opts, boxes)
    assert "卸货港顺序：悉尼 → 墨尔本" in note and "后卸港靠柜尾" in note and "供应商分区：甲供应商 → 乙供应商" in note


def test_grouped_packing_notes_cover_each_carton(client):
    specs = _specs()
    spec = ContainerSpec(id=None, code="G", name="分区柜", length=300, width=200, height=150, nominal_volume=9,
                         max_cargo_cbm=9, max_payload=10000, effective_load_factor=1.0)
    boxes = [_box(uid="a1", supplier_name="甲", unload_port="悉尼", l=50, w=50, h=50), _box(uid="b1", supplier_name="乙", unload_port="墨尔本", l=50, w=50, h=50)]
    opts = {"unload_order": True, "port_order": ["悉尼", "墨尔本"], "supplier_zoning": True, "supplier_zone_order": ["甲", "乙"]}
    att = attempt_container(spec, boxes, opts, PackConfig(max_attempt_strategies=2))
    assert len(att.placements) == 2
    for p in att.placements:
        assert "分区约束" in p.notes and "后卸港靠柜尾" in p.notes and "供应商分区" in p.notes
    # 墨尔本 (later unloaded) is loaded before 悉尼 -> deeper toward the tail (lower x or earlier step)
    by_port = {p.box.unload_port: p for p in att.placements}
    assert by_port["墨尔本"].x <= by_port["悉尼"].x
