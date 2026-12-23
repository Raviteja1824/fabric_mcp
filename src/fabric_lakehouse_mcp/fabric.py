"""Client of Microsoft's hosted Fabric SQL MCP. No direct database connection."""
import csv
import io
import json
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import timedelta
from uuid import uuid4

import anyio
import httpx
import jsonschema
from azure.identity import ClientSecretCredential
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .config import Settings
from .sql import Parameter, ProcedureError, build_execution, quote_identifier, sql_literal

FABRIC_SCOPE = "https://api.fabric.microsoft.com/.default"
SQL_TOOL_NAMES = {"executeSQL", "execute_query"}


class FabricError(Exception):
    """Fixed diagnostic text; never an upstream exception/body containing SQL values."""


def marked_records(result, marker: str) -> list[dict]:
    """Read our nonce-tagged FOR JSON rows inside common MCP/SQL JSON wrappers.

    No assumptions about a vendor row-envelope name. Unknown/truncated metadata
    fails closed; text is never executed and never used as a tool instruction.
    """
    payload = result.model_dump(mode="json", exclude_none=True)
    # structuredContent and text often duplicate each other; prefer structured when usable.
    def collect(value, depth=0):
        if depth > 16:
            return []
        if isinstance(value, str):
            try:
                return collect(json.loads(value), depth + 1)
            except (ValueError, RecursionError):
                return []
        if isinstance(value, dict):
            if value.get("__mcp_marker") == marker:
                return [value]
            if value.get("mimeType") == "text/csv" and isinstance(value.get("text"), str):
                try:
                    return [record for row in csv.reader(io.StringIO(value["text"]), strict=True)
                            for cell in row for record in collect(cell, depth + 1)]
                except csv.Error:
                    return []
            return [record for child in value.values() for record in collect(child, depth + 1)]
        if isinstance(value, list):
            return [record for child in value for record in collect(child, depth + 1)]
        return []
    for value in (payload.get("structuredContent"), payload.get("content")):
        found = collect(value)
        if found:
            return found
    return []


def tool_arguments(tool, sql: str, settings: Settings) -> dict:
    """Validate against tools/list, rather than hard-coding an undocumented tool schema."""
    schema = tool.inputSchema
    props = schema.get("properties", {})
    field = settings.fabric_sql_argument_name
    if not field:
        candidates = [key for key in ("sql", "query", "sqlQuery", "sqlText", "statement", "queryText")
                      if props.get(key, {}).get("type") == "string"]
        if len(candidates) != 1:
            raise FabricError("Cannot identify executeSQL's SQL argument. Inspect --connect output and set FABRIC_SQL_ARGUMENT_NAME.")
        field = candidates[0]
    if field not in props:
        raise FabricError("FABRIC_SQL_ARGUMENT_NAME is absent from the discovered executeSQL schema.")
    arguments = dict(settings.fabric_tool_arguments)
    if field in arguments:
        raise FabricError("FABRIC_TOOL_ARGUMENTS must not override the SQL argument.")
    for key, value in (("workspaceId", str(settings.fabric_workspace_id)),
                       ("itemId", str(settings.fabric_sql_item_id))):
        if key in props:
            if field == key or (key in arguments and arguments[key] != value):
                raise FabricError("SQL tool target context must match the configured workspace and item.")
            arguments[key] = value
    arguments[field] = sql
    try:
        jsonschema.validate(arguments, schema)
    except (jsonschema.ValidationError, jsonschema.SchemaError):
        raise FabricError("executeSQL arguments do not match the discovered schema. Configure any required static context with FABRIC_TOOL_ARGUMENTS.") from None
    return arguments


class FabricSQLMCP:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.credential = ClientSecretCredential(
            tenant_id=str(settings.azure_tenant_id), client_id=str(settings.azure_client_id),
            client_secret=settings.azure_client_secret.get_secret_value(),
        )

    def close(self):
        self.credential.close()

    @asynccontextmanager
    async def session(self):
        try:
            self.settings.require_live_credentials()
        except ValueError as error:
            raise FabricError(str(error)) from None
        try:
            token = await anyio.to_thread.run_sync(self.credential.get_token, FABRIC_SCOPE)
            timeout = self.settings.upstream_timeout_seconds
            async with httpx.AsyncClient(headers={"Authorization": "Bearer " + token.token},
                                         timeout=httpx.Timeout(timeout), follow_redirects=False) as client:
                # SDK transport refuses redirects. Tokens stay on the configured Microsoft origin.
                async with streamable_http_client(self.settings.fabric_mcp_url, http_client=client) as streams:
                    async with ClientSession(streams[0], streams[1], read_timeout_seconds=timedelta(seconds=timeout)) as session:
                        await session.initialize()
                        tools, cursor = [], None
                        for _ in range(20):
                            page = await session.list_tools(cursor=cursor)
                            tools.extend(page.tools)
                            cursor = page.nextCursor
                            if not cursor:
                                break
                        else:
                            raise FabricError("Upstream tool discovery exceeded its page limit.")
                        matches = [tool for tool in tools if tool.name in SQL_TOOL_NAMES]
                        if len(matches) != 1:
                            raise FabricError("Official SQL MCP must advertise exactly one supported SQL tool (executeSQL or execute_query).")
                        yield session, matches[0]
        except BaseExceptionGroup as group:
            # anyio wraps transport errors in groups. Preserve only our own safe diagnostics.
            def leaves(error):
                if isinstance(error, BaseExceptionGroup):
                    return [leaf for item in error.exceptions for leaf in leaves(item)]
                return [error]
            errors = leaves(group)
            if all(isinstance(error, anyio.get_cancelled_exc_class()) for error in errors):
                raise
            safe = next((error for error in errors if isinstance(error, (FabricError, ProcedureError))), None)
            raise safe or FabricError("Official Fabric MCP connection/call failed. Check app-only support, permissions, item IDs and network access; execution status may be unknown.") from None
        except (FabricError, ProcedureError):
            raise
        except Exception:
            raise FabricError("Official Fabric MCP authentication/connection failed. Check credentials, tenant settings, item IDs and app-only support. No automatic retry was made.") from None

    async def _sql(self, session, tool, sql):
        result = await session.call_tool(tool.name, tool_arguments(tool, sql, self.settings),
                                         read_timeout_seconds=timedelta(seconds=self.settings.upstream_timeout_seconds))
        if result.isError:
            raise FabricError("Official executeSQL returned an error. Check SQL permissions and procedure inputs; execution status may be unknown. Upstream details were withheld because they may include parameter values.")
        return result

    async def probe(self):
        async with self.session() as (session, tool):
            marker = uuid4().hex
            result = await self._sql(session, tool, f"SELECT {sql_literal(marker)} AS __mcp_marker, N'probe' AS row_kind FOR JSON PATH;")
            if not any(row.get("row_kind") == "probe" for row in marked_records(result, marker)):
                raise FabricError("executeSQL responded, but the nonce-tagged SQL result could not be verified.")
            return {"connected": True, "sql_verified": True, "tool": tool.name, "input_schema": tool.inputSchema}

    async def inspect(self):
        async with self.session() as (_, tool):
            return {"connected": True, "sql_verified": False, "tool": tool.name, "input_schema": tool.inputSchema}

    async def _metadata(self, session, tool, query, marker):
        result = await self._sql(session, tool, query)
        if len(result.model_dump_json().encode()) > self.settings.max_result_bytes:
            raise FabricError("Metadata response exceeds MAX_RESULT_BYTES; execution was not attempted.")
        records = marked_records(result, marker)
        if sum(row.get("row_kind") == "end" for row in records) != 1:
            raise FabricError("Metadata result is missing its completion sentinel or has an unsupported envelope. Execution was not attempted.")
        return [row for row in records if row.get("row_kind") != "end"]

    async def list_procedures(self, limit=100, offset=0):
        if not 1 <= limit <= 500 or not 0 <= offset <= 100000:
            raise ProcedureError("limit must be 1–500 and offset must be 0–100000")
        marker = uuid4().hex
        sql = f"""SELECT {sql_literal(marker)} AS __mcp_marker, N'procedure' AS row_kind, page.schema_name, page.procedure_name
FROM (SELECT s.name AS schema_name, p.name AS procedure_name FROM sys.procedures p
JOIN sys.schemas s ON s.schema_id=p.schema_id WHERE p.is_ms_shipped=0 AND p.type='P'
ORDER BY s.name,p.name OFFSET {offset} ROWS FETCH NEXT {limit+1} ROWS ONLY) page
UNION ALL SELECT {sql_literal(marker)}, N'end', NULL, NULL
FOR JSON PATH, INCLUDE_NULL_VALUES;"""
        async with self.session() as (session, tool):
            rows = await self._metadata(session, tool, sql, marker)
        rows.sort(key=lambda row: (row["schema_name"], row["procedure_name"]))
        return {"procedures": [{"schema": row["schema_name"], "name": row["procedure_name"],
                                "execution_allowed": f"{row['schema_name']}.{row['procedure_name']}" in self.settings.allowed_procedures}
                               for row in rows[:limit]], "next_offset": offset+limit if len(rows)>limit else None}

    async def _describe(self, session, tool, schema, procedure):
        quote_identifier(schema)
        quote_identifier(procedure)
        marker = uuid4().hex
        sql = f"""SELECT {sql_literal(marker)} AS __mcp_marker, N'parameter' AS row_kind,
s.name AS schema_name,p.name AS procedure_name,a.parameter_id,a.name AS parameter_name,
t.name AS type_name,a.max_length,a.precision,a.scale,a.is_output,t.is_user_defined
FROM sys.procedures p JOIN sys.schemas s ON s.schema_id=p.schema_id
LEFT JOIN sys.parameters a ON a.object_id=p.object_id AND a.parameter_id>0
LEFT JOIN sys.types t ON t.user_type_id=a.user_type_id
WHERE s.name={sql_literal(schema)} AND p.name={sql_literal(procedure)} AND p.is_ms_shipped=0 AND p.type='P'
UNION ALL SELECT {sql_literal(marker)},N'end',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL
FOR JSON PATH, INCLUDE_NULL_VALUES;"""
        rows = await self._metadata(session, tool, sql, marker)
        if not rows:
            raise ProcedureError("Procedure not found or not visible to the Fabric identity")
        names = {(row["schema_name"], row["procedure_name"]) for row in rows}
        if len(names) != 1:
            raise FabricError("Ambiguous catalog response; execution was not attempted.")
        actual_schema, actual_name = names.pop()
        rows.sort(key=lambda row: row.get("parameter_id") or 0)
        params = [Parameter(row["parameter_name"], row["type_name"], row["max_length"], row["precision"], row["scale"],
                            bool(row["is_output"]), bool(row["is_user_defined"])) for row in rows if row["parameter_id"] is not None]
        return actual_schema, actual_name, params

    async def describe_procedure(self, schema, procedure):
        async with self.session() as (session, tool):
            schema, procedure, params = await self._describe(session, tool, schema, procedure)
        return {"schema": schema, "name": procedure, "parameters": [asdict(param) for param in params],
                "execution_allowed": f"{schema}.{procedure}" in self.settings.allowed_procedures,
                "defaults": "Omit input parameters to use SQL defaults where defined; catalog defaults are not reliable."}

    async def execute_procedure(self, schema, procedure, parameters):
        if f"{schema}.{procedure}" not in self.settings.allowed_procedures:
            raise ProcedureError("Procedure is not in ALLOWED_PROCEDURES")
        async with self.session() as (session, tool):
            schema, procedure, specs = await self._describe(session, tool, schema, procedure)
            if f"{schema}.{procedure}" not in self.settings.allowed_procedures:
                raise ProcedureError("Canonical procedure name is not in ALLOWED_PROCEDURES")
            marker = uuid4().hex
            result = await self._sql(session, tool, build_execution(schema, procedure, specs, parameters, marker))
        records = [row for row in marked_records(result, marker) if row.get("row_kind") == "completion"]
        completion = records[0] if len(records) == 1 else None
        payload = result.model_dump(mode="json", exclude_none=True)
        too_large = len(json.dumps(payload).encode()) > self.settings.max_result_bytes
        return {"backend": "official-fabric-sql-mcp", "execution_complete": bool(completion),
                "return_code": completion.get("return_code") if completion else None,
                "output_parameters": ({key: value for key, value in completion.items() if key.startswith("@")} if completion else {}) if not too_large else None,
                "result_omitted": too_large, "upstream_result": None if too_large else payload,
                "note": ("Response omitted because it exceeds MAX_RESULT_BYTES. " if too_large else "") +
                ("Completion marker verified. Upstream row limits/truncation still apply." if completion else
                 "Completion is unconfirmed: the official tool did not expose our final marker. Do not automatically retry.")}
