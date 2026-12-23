# Twiggy backend: FastAPI commerce API + /api/eval/token + remote MCP server at /mcp
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY data ./data

# Render/Fly/Railway inject PORT; locally it defaults to 8000.
ENV PORT=8000
EXPOSE 8000

# One worker: the MCP session manager runs in-process, and the catalogue seed is idempotent + advisory-locked
# so even multiple workers/replicas are safe.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
