FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY src ./src
RUN pip install --no-cache-dir uv==0.11.8 && uv sync --frozen --no-dev --no-editable \
    && useradd --uid 10001 --create-home mcp
ENV PATH="/app/.venv/bin:$PATH" HOST=0.0.0.0 PORT=8000 TRANSPORT=streamable-http
USER 10001
EXPOSE 8000
ENTRYPOINT ["fabric-lakehouse-mcp"]

