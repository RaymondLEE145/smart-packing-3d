from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import settings
from .database import Base, SessionLocal, engine
from .models import AppSetting, ContainerType, Supplier
from .services.plan_service import DEFAULT_SETTING_VALUES


DEFAULT_CONTAINER_TYPES = [
    {
        "code": "20GP", "name": "20GP 普柜", "inner_length_cm": 590.0, "inner_width_cm": 235.0, "inner_height_cm": 239.0,
        "nominal_volume_cbm": 33.2, "max_cargo_cbm": 33.2, "max_payload_kg": 28000.0, "effective_load_factor": 0.78, "sort_order": 1,
    },
    {
        "code": "40GP", "name": "40GP 普柜", "inner_length_cm": 1203.0, "inner_width_cm": 235.0, "inner_height_cm": 239.0,
        "nominal_volume_cbm": 67.7, "max_cargo_cbm": 67.7, "max_payload_kg": 28800.0, "effective_load_factor": 0.80, "sort_order": 2,
    },
    {
        "code": "40HQ", "name": "40HQ 高柜", "inner_length_cm": 1203.0, "inner_width_cm": 235.0, "inner_height_cm": 269.0,
        "nominal_volume_cbm": 76.4, "max_cargo_cbm": 76.4, "max_payload_kg": 26500.0, "effective_load_factor": 0.80, "sort_order": 3,
    },
]

DEFAULT_SUPPLIER_COLORS = ["#A46B2A", "#122A44", "#2E6F5E", "#7A4E8C", "#B24C3D", "#3D6FA3", "#8A7A3B", "#5B6C8F"]


def seed_defaults(db: Session) -> None:
    existing_codes = {c.code for c in db.scalars(select(ContainerType)).all()}
    for data in DEFAULT_CONTAINER_TYPES:
        if data["code"] not in existing_codes:
            db.add(ContainerType(**data))
    existing_keys = {s.key for s in db.scalars(select(AppSetting)).all()}
    for key, value in DEFAULT_SETTING_VALUES.items():
        if key not in existing_keys:
            db.add(AppSetting(key=key, value=value))
    db.commit()


def next_supplier_color(db: Session) -> str:
    count = int(db.scalar(select(func.count(Supplier.id))) or 0)
    return DEFAULT_SUPPLIER_COLORS[count % len(DEFAULT_SUPPLIER_COLORS)]


def init_db() -> None:
    """Create missing tables (safe alongside Alembic) and seed built-in data."""
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_defaults(db)
    finally:
        db.close()
