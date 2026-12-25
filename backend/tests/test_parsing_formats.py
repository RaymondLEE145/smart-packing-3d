from __future__ import annotations

import os
from pathlib import Path

import pytest


def _text_pdf(tmp_path: Path) -> Path:
    pymupdf = pytest.importorskip("pymupdf")
    headers = ["产品名称", "货号", "每箱件数", "箱数", "单箱长(cm)", "单箱宽(cm)", "单箱高(cm)", "单箱毛重(kg)", "行总体积(CBM)", "行总重量(kg)"]
    rows = [
        ["折叠餐椅", "CH-100", "2", "30", "100", "60", "50", "24", "9.0", "720"],
        ["实木餐桌", "TB-200", "1", "12", "150", "90", "25", "38", "4.05", "456"],
    ]
    col_w = [95, 65, 50, 45, 62, 62, 62, 70, 82, 74]
    x0, y0, rh = 30, 60, 24
    W = x0 * 2 + sum(col_w)
    H = y0 + rh * (len(rows) + 1) + 30
    doc = pymupdf.open()
    page = doc.new_page(width=W, height=H)
    page.insert_text((30, 35), "明辉家具厂 装箱单", fontsize=16, fontname="china-s")
    y = y0
    for row in [headers] + rows:
        x = x0
        for ci, val in enumerate(row):
            w = col_w[ci]
            page.draw_rect(pymupdf.Rect(x, y, x + w, y + rh), color=(0, 0, 0), width=0.6)
            page.insert_text((x + 3, y + 16), str(val), fontsize=9, fontname="china-s")
            x += w
        y += rh
    out = tmp_path / "text_packing_list.pdf"
    doc.save(out)
    doc.close()
    return out


def test_text_pdf_table_parsing_uses_pymupdf(tmp_path):
    pdf = _text_pdf(tmp_path)
    from app.services.parsing import parse_pdf

    res = parse_pdf(pdf, 7, "PDF供应商", pdf.name, None, [])
    assert res["meta"]["engine"] == "pymupdf" and res["meta"]["ocr_used"] is False
    assert len(res["lines"]) == 2
    a, b = res["lines"]
    assert (a["product_name"], a["item_no"]) == ("折叠餐椅", "CH-100")
    assert a["carton_count"] == 30 and a["carton_count_confirmed"] is True
    assert (a["length_cm"], a["width_cm"], a["height_cm"], a["gross_weight_kg"]) == (100.0, 60.0, 50.0, 24.0)
    assert a["line_volume_cbm"] == 9.0 and a["line_weight_kg"] == 720.0
    assert b["product_name"] == "实木餐桌" and b["carton_count"] == 12
    assert res["meta"]["sections"][0]["page"] == 1
    assert a["source_refs"][0]["page"] == 1 and a["source_refs"][0]["row_no"] is not None


@pytest.mark.skipif(os.getenv("RUN_OCR_TESTS") != "1", reason="OCR integration test is slow; set RUN_OCR_TESTS=1 to enable")
def test_ocr_image_parsing_with_rapidocr(tmp_path):
    """Generated clean English packing-list image -> RapidOCR -> canonical fields.

    Enable with RUN_OCR_TESTS=1. The test needs onnxruntime + rapidocr-onnxruntime installed
    and a usable DejaVu/Windows font; it is skipped by default to keep the suite quick.
    """
    from PIL import Image, ImageDraw, ImageFont

    font_candidates = [
        "C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/msyh.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    ]
    font_path = next((p for p in font_candidates if Path(p).exists()), None)
    if font_path is None:
        pytest.skip("No suitable font for OCR sample generation")
    headers = ["Product Name", "Item No", "Pcs/Ctn", "Cartons", "Length(cm)", "Width(cm)", "Height(cm)", "Gross Weight(kg)"]
    rows = [["Folding Chair", "CH-100", "2", "30", "100", "60", "50", "24"], ["Dining Table", "TB-200", "1", "12", "150", "90", "25", "38"]]
    col_w = [220, 150, 100, 110, 130, 120, 130, 190]
    font = ImageFont.truetype(font_path, 26)
    head_font = ImageFont.truetype(font_path, 22)
    scale = 2
    W = sum(col_w) * scale + 80
    rh = 60 * scale
    H = rh * (len(rows) + 1) + 80
    img = Image.new("RGB", (W, H), "white")
    draw = ImageDraw.Draw(img)
    y = 40
    for ri, row in enumerate([headers] + rows):
        x = 40
        for ci, val in enumerate(row):
            w = col_w[ci] * scale
            draw.rectangle([x, y, x + w, y + rh], outline=(40, 40, 40), width=2)
            bbox = draw.textbbox((0, 0), val, font=head_font if ri == 0 else font)
            draw.text((x + (w - (bbox[2] - bbox[0])) / 2, y + (rh - (bbox[3] - bbox[1])) / 2 - 6), val, fill=(10, 20, 30), font=head_font if ri == 0 else font)
            x += w
        y += rh
    path = tmp_path / "english_packing_list.png"
    img.save(path)
    from app.services.parsing import parse_image

    res = parse_image(path, 8, "OCR Supplier", path.name, None, [])
    assert res["meta"]["ocr_used"] is True and res["confidence"] > 0.8
    assert len(res["lines"]) == 2
    first = res["lines"][0]
    assert first["carton_count"] == 30 and first["length_cm"] == 100 and first["width_cm"] == 60 and first["height_cm"] == 50
    assert first["gross_weight_kg"] == 24
    assert first["item_no"].upper().replace(" ", "") == "CH100" or first["item_no"].upper() == "CH-100"
