import csv
import io
import json
import re
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, EmbeddedResource, TextContent, TextResourceContents, Tool

from fabric_lakehouse_mcp.fabric import FABRIC_SCOPE, FabricError, FabricSQLMCP, marked_records, tool_arguments
from fabric_lakehouse_mcp.sql import ProcedureError


def tool(field="query", extra=None):
    return Tool(name="executeSQL", inputSchema={"type": "object", "properties": {field: {"type": "string"}, **(extra or {})},
                                               "required": [field], "additionalProperties": False})


def result(rows):
    # Mimic nested official SQL result JSON carried in an MCP text block.
    return CallToolResult(content=[TextContent(type="text", text=json.dumps({"rows": [[json.dumps(rows)]]}))])


class Remote:
    def __init__(self):
        self.calls = []
        self.error = False
        self.missing_sentinel = False
        self.missing_completion = False

    async def call_tool(self, name, arguments, **kwargs):
        assert name == "executeSQL"
        sql = arguments["query"]
        self.calls.append(sql)
        if self.error:
            return CallToolResult(isError=True, content=[TextContent(type="text", text="secret NEVER_EXPOSE")])
        marker = re.search(r"N'([a-f0-9]{32})' AS __mcp_marker", sql)[1]
        end = {"__mcp_marker": marker, "row_kind": "end"}
        if "EXEC @__mcp_return" in sql:
            return result([] if self.missing_completion else [{"__mcp_marker": marker, "row_kind": "completion", "return_code": 0, "@Count": 3}])
        if "sys.parameters" in sql:
            rows = [{"__mcp_marker": marker, "row_kind": "parameter", "schema_name": "dbo", "procedure_name": "Report",
                     "parameter_id": 1, "parameter_name": "@Year", "type_name": "int", "max_length": 4,
                     "precision": 10, "scale": 0, "is_output": False, "is_user_defined": False}]
        elif "sys.procedures" in sql:
            rows = [{"__mcp_marker": marker, "row_kind": "procedure", "schema_name": "dbo", "procedure_name": "Report"}]
        else:
            return result([{"__mcp_marker": marker, "row_kind": "probe"}])
        return result(rows if self.missing_sentinel else rows + [end])


@pytest.fixture
def backend(settings):
    remote = Remote()
    backend = FabricSQLMCP(settings)
    @asynccontextmanager
    async def session():
        yield remote, tool()
    backend.session = session
    yield backend, remote
    backend.close()


async def test_discovery_metadata_and_procedure_flow(backend):
    client, remote = backend
    assert (await client.probe())["sql_verified"]
    assert (await client.list_procedures())["procedures"][0]["execution_allowed"]
    assert (await client.describe_procedure("dbo", "Report"))["parameters"][0]["name"] == "@Year"
    response = await client.execute_procedure("dbo", "Report", {"Year": 2026})
    assert response["execution_complete"] and response["return_code"] == 0
    assert response["output_parameters"] == {"@Count": 3}
    assert sum("EXEC @__mcp_return" in sql for sql in remote.calls) == 1


async def test_allowlist_denies_before_network(backend):
    client, remote = backend
    with pytest.raises(ProcedureError):
        await client.execute_procedure("dbo", "Unexpected", {})
    assert remote.calls == []


async def test_unverifiable_metadata_prevents_execution(backend):
    client, remote = backend
    remote.missing_sentinel = True
    with pytest.raises(FabricError, match="sentinel"):
        await client.execute_procedure("dbo", "Report", {"Year": 2026})
    assert len(remote.calls) == 1 and "EXEC @__mcp_return" not in remote.calls[0]


async def test_unknown_parameters_prevent_execution(backend):
    client, remote = backend
    with pytest.raises(ProcedureError):
        await client.execute_procedure("dbo", "Report", {"Password": "NEVER_EXPOSE"})
    assert len(remote.calls) == 1


async def test_upstream_error_is_redacted_and_not_retried(backend):
    client, remote = backend
    remote.error = True
    with pytest.raises(FabricError) as error:
        await client.probe()
    assert "NEVER_EXPOSE" not in str(error.value) and len(remote.calls) == 1


async def test_absent_completion_is_not_success(backend):
    client, remote = backend
    remote.missing_completion = True
    response = await client.execute_procedure("dbo", "Report", {"Year": 2026})
    assert not response["execution_complete"] and response["return_code"] is None


async def test_oversized_result_is_omitted(backend, monkeypatch):
    client, remote = backend
    original = remote.call_tool
    async def big(name, arguments, **kwargs):
        response = await original(name, arguments, **kwargs)
        if "EXEC @__mcp_return" in arguments["query"]:
            response.content.append(TextContent(type="text", text="x" * 1100))
        return response
    monkeypatch.setattr(remote, "call_tool", big)
    client.settings.max_result_bytes = 1024
    response = await client.execute_procedure("dbo", "Report", {"Year": 2026})
    assert response["execution_complete"] and response["result_omitted"] and response["upstream_result"] is None
    assert response["output_parameters"] is None


def test_tool_schema_discovery_and_custom_field(settings):
    assert tool_arguments(tool("sqlText"), "SELECT 1", settings) == {"sqlText": "SELECT 1"}
    with pytest.raises(FabricError):
        tool_arguments(tool("commandText"), "SELECT 1", settings)
    settings.fabric_sql_argument_name = "commandText"
    assert tool_arguments(tool("commandText"), "SELECT 1", settings) == {"commandText": "SELECT 1"}


def test_required_context_and_sql_override_rejected(settings):
    definition = tool(extra={"workspaceId": {"type": "string"}})
    definition.inputSchema["required"].append("workspaceId")
    assert tool_arguments(definition, "SELECT 1", settings)["workspaceId"] == str(settings.fabric_workspace_id)
    settings.fabric_tool_arguments = {"workspaceId": str(settings.fabric_workspace_id)}
    assert tool_arguments(definition, "SELECT 1", settings)["workspaceId"] == str(settings.fabric_workspace_id)
    settings.fabric_tool_arguments["query"] = "DROP TABLE x"
    with pytest.raises(FabricError):
        tool_arguments(definition, "SELECT 1", settings)


def test_marker_parser_rejects_plain_echo_and_deduplicates_structured_content():
    assert marked_records(CallToolResult(content=[TextContent(type="text", text="SELECT N'marker' AS __mcp_marker")]), "marker") == []
    record = {"__mcp_marker": "marker", "row_kind": "end"}
    response = result([record])
    response.structuredContent = {"data": [record]}
    assert marked_records(response, "marker") == [record]


def test_marker_parser_reads_embedded_csv_json_and_requires_matching_marker():
    record = {"__mcp_marker": "marker", "row_kind": "end", "value": 'quoted "text",\nnext line'}
    csv_text = io.StringIO()
    writer = csv.writer(csv_text)
    writer.writerow(["JSON_F52E2B61-18A1-11d1-B105-00805F49916B"])
    writer.writerow([json.dumps([record])])
    response = CallToolResult(content=[EmbeddedResource(type="resource", resource=TextResourceContents(
        uri="fabric://query-results/test.csv", mimeType="text/csv", text=csv_text.getvalue()))])
    assert marked_records(response, "marker") == [record]
    assert marked_records(response, "different-marker") == []


@pytest.mark.parametrize("tool_name", ["executeSQL", "execute_query"])
async def test_real_sdk_http_client_talks_to_mock_official_server(settings, monkeypatch, tool_name):
    """Real initialize/tools-list/tools-call transport, mock identity and remote SQL only."""
    import fabric_lakehouse_mcp.fabric as module
    from urllib.parse import urlparse
    backend = FabricSQLMCP(settings)
    token_requests = []
    monkeypatch.setattr(type(settings), "require_live_credentials", lambda self: None)
    monkeypatch.setattr(backend.credential, "get_token", lambda scope: token_requests.append(scope) or SimpleNamespace(token="test-fabric-token"))
    upstream = FastMCP("Mock official SQL MCP", stateless_http=True, json_response=True,
                       transport_security=TransportSecuritySettings(allowed_hosts=["api.fabric.microsoft.com"]),
                       streamable_http_path=urlparse(settings.fabric_mcp_url).path)
    remote = Remote()
    if tool_name == "execute_query":
        @upstream.tool(name=tool_name)
        async def execute_query(workspaceId: str, itemId: str, query: str) -> CallToolResult:
            assert workspaceId == str(settings.fabric_workspace_id)
            assert itemId == str(settings.fabric_sql_item_id)
            return await remote.call_tool("executeSQL", {"query": query})
    else:
        @upstream.tool(name=tool_name)
        async def execute_sql(query: str) -> CallToolResult:
            return await remote.call_tool("executeSQL", {"query": query})
    app = upstream.streamable_http_app()
    real_client = httpx.AsyncClient
    def client_factory(**kwargs):
        assert kwargs["headers"]["Authorization"] == "Bearer test-fabric-token"
        assert kwargs["follow_redirects"] is False
        return real_client(**kwargs, transport=httpx.ASGITransport(app=app))
    monkeypatch.setattr(module.httpx, "AsyncClient", client_factory)
    async with upstream.session_manager.run():
        assert (await backend.probe())["sql_verified"]
        assert (await backend.execute_procedure("dbo", "Report", {"Year": 2026}))["execution_complete"]
    backend.close()
    assert token_requests == [FABRIC_SCOPE, FABRIC_SCOPE]


@pytest.mark.parametrize("target", ["workspaceId", "itemId"])
def test_tool_target_override_rejected(settings, target):
    definition = tool(extra={target: {"type": "string"}})
    settings.fabric_tool_arguments[target] = "different-target"
    with pytest.raises(FabricError, match="target context"):
        tool_arguments(definition, "SELECT 1", settings)
