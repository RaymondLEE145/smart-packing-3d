from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(BACKEND_DIR / ".env"), env_file_encoding="utf-8", extra="ignore")

    app_name: str = "多供应商箱单智能识别与3D装柜规划系统"
    app_version: str = "1.0.0"
    environment: str = "development"
    database_url: str = ""
    redis_url: str = "redis://127.0.0.1:6379/0"
    celery_always_eager: bool = False
    data_dir: str = ""
    max_upload_mb: int = 25
    max_files_per_upload: int = 20
    bbox_default_limit: int = 1500
    ocr_min_confidence: float = 0.85
    temp_ttl_hours: int = 24
    cors_origins: str = "*"
    serve_frontend: bool = True
    frontend_dist: str = ""
    lcl_threshold_cbm: float = 20.0
    stack_max_layers: int = 8
    min_support_ratio: float = 0.55
    lcl_weight_ratio_kg_per_cbm: float = 1000.0
    heavy_density_kg_per_cbm: float = 500.0
    weight_close_ratio: float = 0.60
    max_containers_per_plan: int = 20
    request_log: bool = True

    @property
    def data_path(self) -> Path:
        p = Path(self.data_dir) if self.data_dir else BACKEND_DIR / "data"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def upload_dir(self) -> Path:
        p = self.data_path / "uploads"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def tmp_dir(self) -> Path:
        p = self.data_path / "tmp"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def export_dir(self) -> Path:
        p = self.data_path / "exports"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def sqlalchemy_url(self) -> str:
        url = self.database_url or f"sqlite:///{(self.data_path / 'app.db').as_posix()}"
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql+psycopg2://", 1)
        elif url.startswith("postgresql://") and "+psycopg2" not in url:
            url = url.replace("postgresql://", "postgresql+psycopg2://", 1)
        return url

    @property
    def cors_list(self) -> list[str]:
        if self.cors_origins.strip() == "*":
            return ["*"]
        return [x.strip() for x in self.cors_origins.split(",") if x.strip()]

    @property
    def frontend_path(self) -> Path:
        if self.frontend_dist:
            return Path(self.frontend_dist)
        return PROJECT_DIR / "frontend" / "dist"

    @property
    def allow_origins_regex(self) -> str | None:
        return None


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    # keep environment-driven test switches working after Settings construction
    if os.getenv("CELERY_ALWAYS_EAGER", "").lower() in {"1", "true", "yes"}:
        s.celery_always_eager = True
    return s


settings = get_settings()
