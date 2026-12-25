# Backend image: FastAPI + Celery worker + parsing/3D/Excel services.
# Build from the repository root:  docker build -f backend/Dockerfile -t packing3d-api .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

# libGL/libglib are required by opencv-python (RapidOCR). Optional tesseract fallback is included.
RUN apt-get update && apt-get install -y --no-install-recommends \
      libgl1 libglib2.0-0 libgomp1 tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng \
      curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app/backend
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./
COPY README.md /app/README.md
RUN mkdir -p /app/data/uploads /app/data/tmp /app/data/exports

# API process (default). Worker overrides this command in docker-compose.
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1"]
