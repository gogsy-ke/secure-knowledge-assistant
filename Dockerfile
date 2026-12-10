# One image for both services: the /ask API and the MCP server (see docker-compose.yml).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/opt/hf-cache

RUN useradd --create-home --uid 10001 app
WORKDIR /app

# CPU-only torch first, so requirements.txt finds torch already installed and does not
# pull the CUDA build (about 2 GB more).
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu
COPY requirements.txt .
RUN pip install -r requirements.txt

# Bake the embedding and cross-encoder models into the image, so no request waits for a
# download. Only loader.py and store.py are copied first: the model names live in store.py,
# and this layer stays cached when other code changes.
COPY loader.py store.py ./
RUN python -c "import store; store.get_model(); store.get_reranker()" \
    && chmod -R a+rX /opt/hf-cache
# From here on the models load from the image; nothing calls the Hugging Face Hub.
ENV HF_HUB_OFFLINE=1

# Code and documents. .dockerignore keeps out .env, keys, logs, the vector index and results.
COPY --chown=app:app . .
# Mount points, owned by the app user so named volumes inherit that ownership.
RUN mkdir -p data logs chroma_db && chown app:app data logs chroma_db

USER app
EXPOSE 8000 8001
CMD ["python", "api.py"]
