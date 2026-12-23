import argparse
import json
import logging
import os
import sys
import time
from contextlib import asynccontextmanager
from urllib.parse import urlparse
from uuid import uuid4
from typing import Any

import anyio
from azure.core.exceptions import AzureError
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import ValidationError
from starlette.responses import JSONResponse

from .auth import JWTVerifier
from .config import Settings
from .fabric import FabricSQLMCP, FabricError
from .sql import ProcedureError

log = logging.getLogger("fabric_lakehouse_mcp.audit")


def create_server(settings: Settings, backend=None) -> FastMCP:
    backend = backend or FabricSQLMCP(settings)
    limiter = anyio.CapacityLimiter(settings.max_concurrent_queries)

    @asynccontextmanager
    async def lifespan(server):
        try:
            yield {}
        finally:
            backend.close()

    options = {}
    if settings.transport == "streamable-http":
        base = settings.public_base_url.rstrip("/")
        options = dict(
            auth=AuthSettings(issuer_url=settings.oauth_issuer, resource_server_url=base + "/mcp",
                              required_scopes=[settings.oauth_scope], validate_token_resource=False),
            token_verifier=JWTVerifier(settings),
            transport_security=TransportSecuritySettings(
                allowed_hosts=[urlparse(base).netloc, "127.0.0.1:*", "localhost:*"],
                allowed_origins=[base, "https://chatgpt.com"],
            ),
        )
    server = FastMCP(
        "Fabric Lakehouse Procedures", host=settings.host, port=settings.port,
        stateless_http=True, json_response=True, lifespan=lifespan,
        instructions="Use list_procedures then describe_procedure before execution. Only configured procedures on one Fabric Lakehouse SQL analytics endpoint can execute via Microsoft's official Fabric SQL MCP. No arbitrary SQL. Omit optional inputs to use SQL defaults. A timeout or truncated result does not establish completion; never automatically retry. All callers share the configured Fabric service principal.",
        **options,
    )

    async def run(operation, **kwargs):
        request_id, started = uuid4().hex, time.monotonic()
        token = get_access_token()
        outcome = "error"
        try:
            async with limiter:
                with anyio.fail_after(settings.upstream_timeout_seconds):
                    result = await getattr(backend, operation)(**kwargs)
            outcome = "incomplete" if result.get("execution_complete") is False else "ok"
            return {"request_id": request_id, **result}
        except ProcedureError as error:
            raise ToolError(str(error)) from None
        except FabricError as error:
            raise ToolError(f"{error} (request {request_id})") from None
        except TimeoutError:
            raise ToolError(f"Official Fabric MCP timed out (request {request_id}). Completion is unknown; do not automatically retry.") from None
        except AzureError:
            raise ToolError(f"Service principal authentication failed (request {request_id}). Check the local configuration and Fabric access.") from None
        except Exception:
            raise ToolError(f"Operation failed (request {request_id}). Check server setup. Execution status is unknown; do not automatically retry.") from None
        finally:
            log.info(json.dumps({"request_id": request_id, "operation": operation,
                                 "subject": token.subject if token else "local-stdio",
                                 "schema": kwargs.get("schema"), "procedure": kwargs.get("procedure"),
                                 "outcome": outcome, "elapsed_ms": round((time.monotonic()-started)*1000)}))

    security = {"securitySchemes": [{"type": "oauth2", "scopes": [settings.oauth_scope]}]} if settings.transport == "streamable-http" else None

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False), meta=security)
    async def list_procedures(limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """List visible SQL stored procedures, including whether execution is allowed. Paginated."""
        return await run("list_procedures", limit=limit, offset=offset)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False), meta=security)
    async def describe_procedure(schema: str, procedure: str) -> dict[str, Any]:
        """Read a stored procedure's parameter names, SQL types, lengths, and output flags."""
        return await run("describe_procedure", schema=schema, procedure=procedure)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False), meta=security)
    async def execute_procedure(schema: str, procedure: str, parameters: dict[str, Any]) -> dict[str, Any]:
        """Execute an explicitly allowed stored procedure. Parameters use catalog names (with or without @). Returns the official MCP response, plus output parameters and return code when its completion marker is visible. Missing inputs use SQL defaults when defined. SQL endpoint tables are read-only, but a stored procedure's complete behavior is not inferred. Never automatically retry."""
        return await run("execute_procedure", schema=schema, procedure=procedure, parameters=parameters)

    @server.custom_route("/healthz", methods=["GET"])
    async def health(request):
        # Liveness only: deliberately does not contact Fabric or reveal configuration.
        return JSONResponse({"status": "ok"})

    return server


def main():
    parser = argparse.ArgumentParser(description="Fabric Lakehouse stored procedure MCP")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"])
    args = parser.parse_args()
    overrides = {"transport": args.transport} if args.transport else {}
    try:
        settings = Settings(_env_file=os.path.abspath(args.env_file), **overrides)
    except ValidationError as error:
        # Do not render ValidationError's input_value (it could contain secrets).
        for item in error.errors():
            print(f"Configuration: {'.'.join(map(str, item['loc']))}: {item['msg']}", file=sys.stderr)
        raise SystemExit(2) from None
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(message)s")
    log.setLevel(logging.INFO)
    create_server(settings).run(transport=settings.transport)


if __name__ == "__main__":
    main()
