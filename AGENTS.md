# Repository Guidelines

## Project Structure & Module Organization

`src/fabric_lakehouse_mcp/` contains the Python gateway: `server.py` exposes MCP tools, `fabric.py` connects to Microsoft's hosted SQL MCP, `sql.py` validates and renders procedure calls, `auth.py` verifies caller JWTs, and `config.py` defines settings.

`tests/` covers authentication, SQL handling, upstream integration, and MCP protocols; shared fixtures live in `tests/conftest.py`. `scripts/` contains configuration checks and deployment helpers. `deploy/` holds Azure Bicep templates; `Dockerfile` packages the gateway. `examples/` provides Codex configuration and Lakehouse demo SQL, CSV data, and a notebook. Read `README.md` for setup and `VALIDATION.md` for integration limitations.

## Build, Test, and Development Commands

Use Python 3.12–3.14 and run commands from the repository root:

```sh
uv sync --frozen --extra dev --no-editable  # Install locked dependencies
uv run --frozen --extra dev --no-editable pytest -q  # Run tests
uv build  # Build wheel and source distribution
uv run --frozen --no-editable python scripts/check.py  # Validate configuration offline
uv run --frozen --no-editable fabric-lakehouse-mcp --env-file .env --transport stdio
```

The final command starts the local MCP server. After configuring credentials, use `scripts/check.py --connect` to inspect upstream connectivity without executing SQL. `--probe` executes diagnostic SQL; `--execute-demo` executes the sample procedure.

## Coding Style & Naming Conventions

Use four-space indentation, `snake_case` functions/modules, `PascalCase` classes, and uppercase environment variables. Follow surrounding code and add type annotations to new interfaces. Keep configuration in Pydantic settings and asynchronous I/O consistent with existing MCP code. No formatter or linter is currently configured.

## Testing Guidelines

Use pytest and pytest-asyncio; automatic asyncio mode is configured in `pyproject.toml`. Name files `test_*.py` and functions `test_*`. Reuse fixtures and mocked upstream responses; local tests must not require live credentials. Cover validation failures, authentication boundaries, and incomplete results when changing those behaviors. No coverage percentage is enforced. Record live verification separately in `VALIDATION.md`; mocked tests do not establish Fabric compatibility.

## Commit & Pull Request Guidelines

This copy lacks Git history, so no existing commit convention can be verified. Use concise imperative subjects, such as `Fix incomplete catalog handling`. PRs should explain behavior changes, link relevant issues, list validation performed, and document configuration changes or unverified integration steps.

## Security & Configuration

Keep credentials in ignored `.env` files or platform secrets; use `.env.example` for placeholders. Preserve exact procedure allowlists, parameter validation, separate inbound/outbound authentication, and redacted logs. Never automatically retry procedure execution after uncertain completion. Validate live compatibility before deployment, which creates billable Azure resources.
