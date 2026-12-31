# Production Dockerfile for LokSuno FastAPI backend (Render / container hosts)
# Build context MUST be STEELIX/01_Source_Code/ so Backend and Other_Files sibling
# runtime assets (contracts, data, HackFusion_Policy_Updates, loksuno-voice) are accessible.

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

# Install runtime dependencies directly from Backend/pyproject.toml (single source of truth).
COPY Backend/pyproject.toml /app/backend/pyproject.toml
RUN python -m pip install --upgrade pip setuptools wheel \
    && python -c "import subprocess, sys, tomllib; deps = tomllib.load(open('/app/backend/pyproject.toml', 'rb'))['project']['dependencies']; subprocess.check_call([sys.executable, '-m', 'pip', 'install', '--no-cache-dir', *deps])"

# Inside the container, keep backend/, contracts/, data/, HackFusion_Policy_Updates/, and
# loksuno-voice/ as direct siblings under /app so app.core.paths.resolve_repo_root() returns /app.
COPY Backend/app /app/backend/app
COPY Other_Files/hackfusion-grievance-platform/contracts /app/contracts
COPY Other_Files/hackfusion-grievance-platform/data /app/data
COPY Other_Files/hackfusion-grievance-platform/HackFusion_Policy_Updates /app/HackFusion_Policy_Updates
COPY Other_Files/hackfusion-grievance-platform/loksuno-voice /app/loksuno-voice

RUN useradd --create-home --home-dir /home/appuser --shell /usr/sbin/nologin appuser \
    && mkdir -p /home/appuser/LokSunoVoice /app/backend/data \
    && chown -R appuser:appuser /home/appuser /app/backend/data

USER appuser
WORKDIR /app/backend

EXPOSE 10000

CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000} --proxy-headers --forwarded-allow-ips=\"${FORWARDED_ALLOW_IPS:-*}\""]
