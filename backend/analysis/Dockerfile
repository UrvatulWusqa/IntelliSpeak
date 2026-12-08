# Analysis pipeline image (spec 7.2 and 7.4). Built by Modal from this file
# (modal_app/analysis_app.py) and usable as a plain Docker image elsewhere.
# Build context: the backend folder.
#
#   docker build -f analysis/Dockerfile --build-arg CRISPER_MODELS="turbo" -t intellispeak-analysis .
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
ARG CRISPER_MODELS=turbo
ARG CRISPER_BACKEND=ct2
COPY analysis/dev/fetch_models.py analysis/dev/fetch_models.py
RUN python analysis/dev/fetch_models.py --backend ${CRISPER_BACKEND} ${CRISPER_MODELS}

# Packages added after the model layers (VAD, pYIN), so with plain Docker
# adding one doesn't re-convert the models; then the Silero VAD model, and one
# pYIN call so numba's compiled code is cached in the image (the first call
# otherwise compiles for about 30 s). The generic CPU target keeps that cache
# valid on whichever machine runs the container.
# (Modal rebuilds the whole file when it changes: a few minutes of build CPU.)
ENV NUMBA_CACHE_DIR=/models/numba \
    NUMBA_CPU_NAME=generic
COPY analysis/requirements-late.txt analysis/requirements-late.txt
RUN pip install -r analysis/requirements-late.txt \
    && python analysis/dev/fetch_models.py --vad /models/vad/silero_vad.onnx \
    && python -c "import numpy as np, librosa; librosa.pyin(np.zeros(4800, np.float32), fmin=65, fmax=400, sr=16000, frame_length=1024, hop_length=320)"

# Everything is in the image now; never reach the Hugging Face Hub at run time.
ENV HF_HUB_OFFLINE=1 \
    CRISPER_BACKEND=${CRISPER_BACKEND} \
    SILERO_VAD_PATH=/models/vad/silero_vad.onnx

COPY analysis analysis
