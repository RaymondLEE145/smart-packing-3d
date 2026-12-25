from __future__ import annotations

import os
import sys
import tempfile
from io import BytesIO
from pathlib import Path

import pytest
from openpyxl import Workbook

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Configure an isolated database/data directory before importing the app.
_TEST_DATA = tempfile.mkdtemp(prefix="packing3d-pytest-")
os.environ["DATA_DIR"] = _TEST_DATA
os.environ["DATABASE_URL"] = ""
os.environ["CELERY_ALWAYS_EAGER"] = "1"
os.environ["SERVE_FRONTEND"] = "0"
os.environ["REQUEST_LOG"] = "0"
os.environ["CORS_ORIGINS"] = "*"

from fastapi.testclient import TestClient  # noqa: E402

from app.bootstrap import seed_defaults  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_defaults(db)
    finally:
        db.close()
    with TestClient(app) as c:
        yield c


def make_xlsx(headers: list[str], rows: list[list], sheet_title: str = "箱单", instructions: bool = False) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title
    ws.append(headers)
    for row in rows:
        ws.append(row)
    if instructions:
        ws2 = wb.create_sheet("填写说明")
        ws2.append(["说明"])
        ws2.append(["这是示例箱单，数据行从第2行开始。"])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def create_supplier(client: TestClient, name: str = "测试供应商") -> dict:
    r = client.post("/api/suppliers", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()


def upload(client: TestClient, supplier_id: int, filename: str, content: bytes, shipment_id: int | None = None,
           shipment_name: str | None = "自动化测试批次", content_type: str = "application/octet-stream") -> dict:
    data = {"supplier_id": str(supplier_id)}
    if shipment_id is not None:
        data["shipment_id"] = str(shipment_id)
    if shipment_name:
        data["shipment_name"] = shipment_name
    r = client.post("/api/files/upload", data=data, files=[("files", (filename, content, content_type))])
    assert r.status_code == 202, r.text
    return r.json()


def wait_task(client: TestClient, task_id: str) -> dict:
    t = client.get(f"/api/tasks/{task_id}").json()
    assert t["status"] in ("done", "failed"), t
    return t


SAMPLE_HEADERS = ["产品名称", "货号", "每箱件数", "箱数", "单箱长(cm)", "单箱宽(cm)", "单箱高(cm)", "单箱毛重(kg)",
                  "行总体积(CBM)", "行总重量(kg)", "卸货港", "箱号", "是否可堆叠", "允许水平旋转90°", "是否可倒置"]
SAMPLE_ROWS = [
    ["折叠餐椅", "CH-100", 2, 30, 100, 60, 50, 24, 9.0, 720, "墨尔本", "1-30", "是", "是", "否"],
    ["实木餐桌", "TB-200", 1, 12, 150, 90, 25, 38, 4.05, 456, "墨尔本", "31-42", "是", "是", "否"],
    ["布艺沙发", "SF-300", 1, 8, 160, 95, 85, 55, 10.336, 440, "悉尼", "43-50", "是", "否", "否"],
    ["金属置物架", "RK-400", 2, 24, 110, 50, 40, 18, 5.28, 432, "悉尼", "51-74", "是", "是", "否"],
    ["陶瓷餐具套装", "CW-500", 4, 12, 60, 45, 40, 22, 1.296, 264, "布里斯班", "75-86", "否", "是", "否"],
    ["户外遮阳伞", "UM-600", 1, 18, 160, 25, 25, 10, 1.8, 180, "布里斯班", "87-104", "是", "是", "是"],
]


def sample_xlsx() -> bytes:
    return make_xlsx(SAMPLE_HEADERS, SAMPLE_ROWS, instructions=True)
