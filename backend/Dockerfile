FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=UTC
WORKDIR /app
RUN pip install --no-cache-dir uv==0.11.15
COPY pyproject.toml ./
RUN uv pip install --system --no-cache -r pyproject.toml
COPY . .
RUN uv pip install --system --no-cache --no-deps -e . \
    && useradd --create-home --uid 1000 app && mkdir -p /data && chown app /data

# Test image: adds pytest/ruff/fakeredis (docker compose --profile test run --rm backend-test)
FROM base AS dev
ENV PYTEST_ADDOPTS="-p no:cacheprovider"
RUN uv pip install --system --no-cache -r pyproject.toml --group dev
USER app
CMD ["pytest", "-q"]

FROM base AS runtime
USER app
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
