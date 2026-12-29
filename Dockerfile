FROM python:3.13-slim
WORKDIR /app
RUN pip install --no-cache-dir uv && useradd --create-home app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev
USER app
# The demo database is rebuilt whenever a new container starts.
ENV PATH="/app/.venv/bin:$PATH" CHARGEOPS_DB=/tmp/chargeops.db PORT=8000
CMD ["sh", "-c", "exec uvicorn chargeops.app:app --host 0.0.0.0 --port $PORT"]
