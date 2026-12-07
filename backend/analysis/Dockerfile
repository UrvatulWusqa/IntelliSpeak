# Analysis pipeline image (spec 7.2 and 7.4). Built by Modal from this file
# (modal_app/analysis_app.py) and usable as a plain Docker image elsewhere.
# Build context: the backend folder.
#
#   docker build -f analysis/Dockerfile --build-arg CRISPER_MODELS="medium" -t intellispeak-analysis .
#
# Layers run from least to most often changed: system packages, Python
# packages, model weights, then the code, so a code change never re-downloads
# or re-converts a model.
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/models/hf \
    CRISPERWHISPER_CACHE=/models/ct2

WORKDIR /app

# CPU-only torch: used once, to convert the weights below; never at run time.
RUN pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu

COPY analysis/requirements.txt analysis/requirements.txt
RUN pip install -r analysis/requirements.txt

# Model sizes to bake in: the run image takes CRISPER_MODEL, the benchmark all three.
ARG CRISPER_MODELS=medium
ARG CRISPER_BACKEND=ct2
COPY analysis/dev/fetch_models.py analysis/dev/fetch_models.py
RUN python analysis/dev/fetch_models.py --backend ${CRISPER_BACKEND} ${CRISPER_MODELS}

# Everything is in the image now; never reach the Hugging Face Hub at run time.
ENV HF_HUB_OFFLINE=1 \
    CRISPER_BACKEND=${CRISPER_BACKEND}

COPY analysis analysis
