# Production Dockerfile for LokSuno FastAPI backend (Render / container hosts)
# Build context MUST be hackfusion-grievance-platform/ because the backend reads
# ../contracts, ../data, ../HackFusion_Policy_Updates, and ../loksuno-voice at runtime.

FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/backend:/app \
    HOME=/home/appuser \
    PORT=10000 \
    FORWARDED_ALLOW_IPS=*

WORKDIR /app

# Install runtime dependencies directly from backend/pyproject.toml (single source of truth).
# We intentionally do NOT run a non-editable `pip install /app/backend` because backend code
# resolves ../contracts, ../data, ../HackFusion_Policy_Updates, and ../loksuno-voice relative
# to backend/app/__file__.
COPY backend/pyproject.toml /app/backend/pyproject.toml
RUN python -m pip install --upgrade pip setuptools wheel \
    && python -c "import subprocess, sys, tomllib; deps = tomllib.load(open('/app/backend/pyproject.toml', 'rb'))['project']['dependencies']; subprocess.check_call([sys.executable, '-m', 'pip', 'install', '--no-cache-dir', *deps])"

# Copy backend source and required sibling runtime directories (read-only reference data + contracts).
COPY backend/app /app/backend/app
COPY contracts /app/contracts
COPY data /app/data
COPY HackFusion_Policy_Updates /app/HackFusion_Policy_Updates
COPY loksuno-voice /app/loksuno-voice

# Create non-root user and writable local dir for SQLite voice-bridge fallback if Postgres backend is not enabled.
RUN useradd --create-home --home-dir /home/appuser --shell /usr/sbin/nologin appuser \
    && mkdir -p /home/appuser/LokSunoVoice /app/backend/data \
    && chown -R appuser:appuser /home/appuser /app/backend/data

USER appuser
WORKDIR /app/backend

EXPOSE 10000

CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000} --proxy-headers --forwarded-allow-ips=\"${FORWARDED_ALLOW_IPS:-*}\""]
