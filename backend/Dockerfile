# The IntelliSpeak API (FastAPI). Build context: the backend folder.
#
#   docker build -t intellispeak-api .
#   docker run --env-file ../.env -p 8000:8000 intellispeak-api
#
# Configuration comes only from the environment (the same names as .env);
# no key is ever baked into the image. Analysis does not run here: Modal does
# it (modal_app/analysis_app.py, its own image), or the local worker
# (python -m app.worker) on a machine with a GPU.
FROM python:3.12-slim

# LibreOffice Impress converts imported and exported decks (Module 2); the
# fonts keep slide text measured the same as in the editor.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libreoffice-impress-nogui fonts-dejavu-core fonts-liberation2 fonts-crosextra-carlito \
    && rm -rf /var/lib/apt/lists/*

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SOFFICE_PATH=/usr/bin/soffice \
    PORT=8000

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app

# Not root; LibreOffice keeps its profile under $HOME.
RUN useradd --create-home --uid 10001 api
USER api

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/api/health', timeout=4)"

# --proxy-headers: behind a host's HTTPS proxy, request URLs keep the right scheme.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
