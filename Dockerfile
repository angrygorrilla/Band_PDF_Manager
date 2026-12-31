# The API, as one small container: Flask under gunicorn, Google Cloud Vision for OCR (no PyTorch).
# Plan step G1 in GCP_SERVERLESS_PLAN.md. Build from the repository root:
#   docker build -t band-pdf-manager .
# Run locally (see the plan for mounting secrets and Google credentials):
#   docker run --rm -p 5002:8080 -v bpm-data:/var/bpm band-pdf-manager
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY band_pdf_manager/src/endpoints/ band_pdf_manager/src/endpoints/
# recorded Vision answers for the test scores, used only when BPM_VISION_MODE is recorded or cached
COPY band_pdf_manager/vision_recordings/ band_pdf_manager/vision_recordings/

# Everything the app writes or reads at run time lives under /var/bpm: on Cloud Run, secrets are mounted
# there; locally, mount a volume. The app runs as an ordinary user.
RUN useradd --create-home --uid 10001 bpm \
    && mkdir -p /var/bpm/data /var/bpm/work /var/bpm/secrets \
    && chown -R bpm /var/bpm
USER bpm
ENV BPM_DB_PATH=/var/bpm/data/band_pdf_manager.sqlite3 \
    BPM_WORK_DIR=/var/bpm/work \
    BPM_SECRETS_DIR=/var/bpm/secrets \
    PORT=8080

WORKDIR /app/band_pdf_manager/src/endpoints
EXPOSE 8080
# One process (the job queue is in memory until plan step G4); threads serve requests while the worker
# reads a score. --timeout 0: Cloud Run enforces the request timeout.
CMD exec gunicorn --workers 1 --threads 8 --timeout 0 --bind ":${PORT}" --access-logfile - wsgi:app
