import json
import sys
from fabric_lakehouse_mcp.fabric import FabricError
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session
from starlette.testclient import TestClient
from fabric_lakehouse_mcp.server import create_server


class Backend:
    closed = False
    def close(self):
        self.closed = True
    async def list_procedures(self, limit, offset):
        return {"procedures": [{"schema": "dbo", "name": "Report", "execution_allowed": True}], "next_offset": None}
    async def describe_procedure(self, schema, procedure):
        return {"parameters": []}
    async def execute_procedure(self, schema, procedure, parameters):
        if parameters.get("Fail"):
            raise FabricError("Official executeSQL returned an error; upstream details withheld.")
        return {"execution_complete": True, "return_code": 0, "result_sets": [{"columns": ["Year"], "rows": [[2026]]}]}


async def test_real_sdk_protocol_with_fake_database(settings):
    backend = Backend()
    async with create_connected_server_and_client_session(create_server(settings, backend)) as client:
        listed = await client.list_tools()
        assert {t.name for t in listed.tools} == {"list_procedures", "describe_procedure", "execute_procedure"}
        execution_tool = next(t for t in listed.tools if t.name == "execute_procedure")
        assert execution_tool.annotations.idempotentHint is False
        result = await client.call_tool("execute_procedure", {"schema": "dbo", "procedure": "Report", "parameters": {}})
        assert not result.isError and result.structuredContent["return_code"] == 0
        error = await client.call_tool("execute_procedure", {"schema": "dbo", "procedure": "Report", "parameters": {"Fail": True}})
        assert error.isError and "NEVER_EXPOSE" not in str(error)
        assert "Official executeSQL" in str(error)
    assert backend.closed


def test_http_discovery_and_auth_gate(http_settings):
    server = create_server(http_settings, Backend())
    with TestClient(server.streamable_http_app(), base_url="https://mcp.example.com") as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        unauthorized = client.post("/mcp", json={})
        assert unauthorized.status_code == 401
        challenge = unauthorized.headers["www-authenticate"]
        assert "resource_metadata=" in challenge
        metadata_url = challenge.split('resource_metadata="')[1].split('"')[0]
        response = client.get(metadata_url)
        assert response.status_code == 200
        metadata = response.json()
        assert metadata["resource"] == "https://mcp.example.com/mcp"
        assert metadata["scopes_supported"] == ["lakehouse.execute"]
        assert client.post("/mcp", json={}, headers={"host": "attacker.example"}).status_code in (401, 421)


async def test_real_stdio_process_starts_and_lists_tools(settings, tmp_path):
    env_file = tmp_path / "test.env"
    values = settings.model_dump(mode="json")
    values["azure_client_secret"] = "test-secret"
    env_file.write_text("\n".join(f"{key.upper()}={json.dumps(value) if isinstance(value, (list, dict)) else value}"
                                   for key, value in values.items() if value is not None))
    from pathlib import Path
    params = StdioServerParameters(command=sys.executable, args=["-m", "fabric_lakehouse_mcp.server", "--env-file", str(env_file)],
                                  env={"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as client:
            result = await client.initialize()
            assert result.serverInfo.name == "Fabric Lakehouse Procedures"
            assert len((await client.list_tools()).tools) == 3


def test_authenticated_http_protocol_and_host_validation(http_settings, monkeypatch):
    import time
    import jwt
    from types import SimpleNamespace
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(jwt.PyJWKClient, "get_signing_key_from_jwt", lambda self, token: SimpleNamespace(key=key.public_key()))
    claims = {"sub": "ravi-subject", "iss": http_settings.oauth_issuer, "aud": http_settings.oauth_audience,
              "iat": int(time.time()), "exp": int(time.time()) + 300, "scope": "lakehouse.execute"}
    headers = {"Authorization": "Bearer " + jwt.encode(claims, key, algorithm="RS256"),
               "Accept": "application/json, text/event-stream"}
    server = create_server(http_settings, Backend())
    with TestClient(server.streamable_http_app(), base_url="https://mcp.example.com") as client:
        response = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                             "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "test", "version": "1"}}})
        assert response.status_code == 200
        assert response.json()["result"]["serverInfo"]["name"] == "Fabric Lakehouse Procedures"
        response = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                             "params": {"name": "execute_procedure", "arguments": {"schema": "dbo", "procedure": "Report", "parameters": {}}}})
        assert response.status_code == 200
        assert response.json()["result"]["structuredContent"]["return_code"] == 0
        assert client.post("/mcp", headers={**headers, "host": "attacker.example"}, json={}).status_code == 421
        assert client.post("/mcp", headers={**headers, "origin": "https://attacker.example"}, json={}).status_code == 403
