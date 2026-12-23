FROM --platform=$BUILDPLATFORM python:3.12-slim-bookworm AS builder
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY src ./src
RUN pip install --no-cache-dir uv==0.11.8 \
    && uv export --frozen --no-dev --no-emit-project --output-file /requirements.txt \
    && uv build --wheel --out-dir /dist

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY --from=builder /requirements.txt /requirements.txt
COPY --from=builder /dist /dist
RUN python -m venv /app/.venv \
    && /app/.venv/bin/pip install --no-cache-dir --require-hashes -r /requirements.txt \
    && /app/.venv/bin/pip install --no-cache-dir --no-deps /dist/*.whl \
    && useradd --uid 10001 --create-home mcp
ENV PATH="/app/.venv/bin:$PATH" HOST=0.0.0.0 PORT=8000 TRANSPORT=streamable-http
USER 10001
EXPOSE 8000
ENTRYPOINT ["fabric-lakehouse-mcp"]

