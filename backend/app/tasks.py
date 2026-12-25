from __future__ import annotations

import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

from .celery_app import celery_app
from .config import settings
from .database import SessionLocal
from .models import AuditLog, Task, UploadFile
from .services.ingest import mark_task_failed, run_upload_job, set_task


@celery_app.task(bind=True, name="app.tasks.process_upload", max_retries=2, default_retry_delay=3)
def process_upload(self, task_id: str, upload_file_id: int) -> dict[str, Any]:
    """Parse one upload. Retries twice automatically; stores error detail on final failure."""
    db = SessionLocal()
    try:
        task = db.get(Task, task_id)
        if task is not None:
            task.status = "parsing"
            task.stage = "parsing"
            task.message = "Worker 已接收任务，准备解析箱单…"
            task.error = None
            db.add(task)
            db.commit()
        return run_upload_job(task_id, upload_file_id)
    except Exception as exc:  # noqa: BLE001 - we deliberately persist the real error
        db.rollback()
        task = db.get(Task, task_id)
        upload = db.get(UploadFile, upload_file_id)
        retries_done = int(getattr(self.request, "retries", 0) or 0)
        tb = traceback.format_exc()
        if retries_done < int(self.max_retries or 0):
            will_try = retries_done + 1
            msg = f"第 {will_try} 次尝试失败：{str(exc)[:300]}；{self.default_retry_delay} 秒后自动重试（最多重试 {self.max_retries} 次）"
            if task is not None:
                set_task(db, task, status="parsing", stage="retrying", progress=10, message=msg,
                         error=str(exc), error_detail=tb)
            if upload is not None:
                upload.parse_status = "parsing"
                upload.error = f"重试中：{str(exc)[:1000]}"
                db.add(upload)
            db.commit()
            last_exc = exc
            try:
                raise self.retry(exc=exc, countdown=self.default_retry_delay)
            except Exception:
                # In eager mode self.retry re-raises the original exception; let the eager
                # caller's retry machinery handle it. For safety make sure a final failure is recorded.
                if retries_done + 1 > int(self.max_retries or 0):
                    mark_task_failed(db, task_id, upload_file_id, last_exc)
                    return {"failed": True, "error": str(last_exc)}
                raise
        mark_task_failed(db, task_id, upload_file_id, exc)
        return {"failed": True, "error": str(exc)}
    finally:
        db.close()


@celery_app.task(name="app.tasks.cleanup_temp_files")
def cleanup_temp_files() -> dict[str, Any]:
    """Periodic cleanup of stale temporary files, orphan uploads and old exports."""
    ttl_seconds = max(1, int(settings.temp_ttl_hours)) * 3600
    cutoff = time.time() - ttl_seconds
    removed: list[str] = []
    errors: list[str] = []
    db = SessionLocal()
    try:
        referenced = {Path(p).resolve() for p in db.scalars(select(UploadFile.stored_path)).all() if p}
        for folder, check_db in ((settings.tmp_dir, False), (settings.upload_dir, True), (settings.export_dir, False)):
            folder.mkdir(parents=True, exist_ok=True)
            for p in folder.iterdir():
                try:
                    if not p.is_file():
                        continue
                    if p.stat().st_mtime > cutoff:
                        continue
                    if check_db and p.resolve() in referenced:
                        continue
                    p.unlink()
                    removed.append(str(p))
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{p.name}: {exc}")
        db.add(AuditLog(action="temp.cleanup", entity_type="system", entity_id=None, actor="worker",
                        detail={"removed_count": len(removed), "errors": errors[:10], "ttl_hours": settings.temp_ttl_hours}))
        db.commit()
    finally:
        db.close()
    return {"removed_count": len(removed), "removed": removed[:20], "errors": errors[:10], "ran_at": datetime.now(timezone.utc).isoformat()}
