# Two stages: Node builds the web UI, then a slim Python image runs the app. Node is not in the final image.

# --- Stage 1: build the frontend ---------------------------------------------
FROM node:20-alpine AS frontend
WORKDIR /frontend
# Dependencies first: this layer is reused until package.json or the lock file changes.
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# --- Stage 2: the application -------------------------------------------------
FROM python:3.11-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

# Python dependencies first, against an empty package, so that editing the code does not reinstall them.
# The install is editable (-e) on purpose: the app finds configs/, data/ and frontend/dist relative to src/.
COPY pyproject.toml ./
RUN mkdir -p src/mrc && touch src/mrc/__init__.py && pip install --no-cache-dir --default-timeout 60 --retries 3 -e .

COPY src/ src/
COPY configs/ configs/
COPY tasks.py ./
# Generate the synthetic company inside the image (seeded, so every build gets the same data) and embed the texts.
RUN python tasks.py data

COPY --from=frontend /frontend/dist frontend/dist

# Do not run as root. The app only needs to write traces, sessions and drafts.
RUN useradd --create-home app && mkdir -p results/traces results/sessions data/drafts && chown -R app results data
USER app

# Inside a container the server must listen on all interfaces, or the published port reaches nothing.
ENV MRC_HOST=0.0.0.0 MRC_PORT=8000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/config')"
# API keys are never baked in: pass them at run time (--env-file .env).
CMD ["python", "-m", "mrc.api"]
