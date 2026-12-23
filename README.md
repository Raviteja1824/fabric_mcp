# Fabric Lakehouse procedures through Microsoft's official MCP

Version 0.2 routes all catalog queries and procedure execution through **Microsoft's hosted Fabric Data Warehouse MCP**, which also supports Lakehouse SQL analytics endpoints. There is no ODBC driver, direct database connection, or fallback to the previous backend.

```text
Codex (local stdio) / ChatGPT (authenticated HTTPS)
                        ↓
Our procedure gateway: allowlist, parameter validation, caller authentication
                        ↓ service principal token for the Fabric API
Microsoft's official Fabric SQL MCP → executeSQL
                        ↓
Your Lakehouse SQL analytics endpoint
```

We retain a small gateway because the official server exposes general SQL execution, while this project exposes only `list_procedures`, `describe_procedure`, and `execute_procedure`. Microsoft hosts the upstream SQL MCP; Azure Container Apps hosts only our gateway.

**Live read-only connectivity verified on 23 December 2026.** The configured service principal initialized the official SQL MCP, executed a nonce-tagged constant SELECT, and discovered `dbo.GetMonthlySales`. The live service advertises `execute_query` and returns embedded CSV results; the gateway supports that interface as well as the earlier `executeSQL` interface. Procedure execution and the ChatGPT connection still require verification. Results apply to the configured endpoint and identity.

## 1. Fill in .env

Use Python 3.12–3.14 and [uv](https://docs.astral.sh/uv/getting-started/installation/). From this project directory:

```sh
# Only copy if you do not already have .env.
cp -n .env.example .env
chmod 600 .env
uv sync --frozen --extra dev --no-editable
```

Set:

```dotenv
FABRIC_WORKSPACE_ID=your-workspace-uuid
FABRIC_SQL_ITEM_ID=your-sql-analytics-endpoint-item-uuid
AZURE_TENANT_ID=your-tenant-uuid
AZURE_CLIENT_ID=your-service-principal-application-uuid
AZURE_CLIENT_SECRET=your-client-secret-value
ALLOWED_PROCEDURES=["dbo.GetMonthlySales"]
```

Use the SQL analytics endpoint item ID accepted by the official SQL MCP, not a SQL hostname or database name. For a Lakehouse, inspect its SQL analytics endpoint details; the Lakehouse REST response also exposes `properties.sqlEndpointProperties.id`. Confirm the target is the endpoint belonging to your test lakehouse rather than assuming its item ID equals the parent Lakehouse ID. The upstream URL is constructed from the UUIDs:

```text
https://api.fabric.microsoft.com/v1/mcp/dataPlane/workspaces/<workspace-id>/items/<sql-item-id>/sqlEndpoint
```

The client requests `https://api.fabric.microsoft.com/.default`, not the SQL database token scope used by version 0.1. Tokens are acquired through Azure Identity, retained only in memory, and sent only to the configured Microsoft origin. Redirects are refused. Incoming ChatGPT/Codex tokens are never forwarded to Microsoft.

The service principal needs Fabric access to the target item, appropriate SQL permissions, and the Fabric tenant setting permitting service principals to use Fabric public APIs. These prerequisites do not establish that SQL MCP supports app-only execution; the live probe below checks that separately. All callers use the same configured service principal's permissions.

Keep secrets in `.env` or the hosting platform's secret store. `.env` is ignored by Git, Docker builds and the distribution ZIP. Existing identity settings are preserved by this migration.

## 2. Test in stages

```sh
# Validate local configuration. No network requests.
uv run --frozen --no-editable python scripts/check.py

# Authenticate, initialize the official MCP, and show executeSQL's input schema.
# Does not execute SQL.
uv run --frozen --no-editable python scripts/check.py --connect

# Verify a nonce-tagged constant SELECT, then list up to 10 procedures.
uv run --frozen --no-editable python scripts/check.py --probe

# Also execute the allowlisted sample procedure for November 2026.
uv run --frozen --no-editable python scripts/check.py --execute-demo
```

Create the sample table/procedure first using [the demo guide](examples/lakehouse-demo/README.md). The sample November result should contain Bengaluru 5000.00, Chennai 19000.00, and Hyderabad 17000.00.

The gateway discovers exactly one supported SQL tool (`executeSQL` or `execute_query`) through `tools/list` on each operation. It accepts a single recognized SQL-text field, validates every call against the discovered JSON schema, and fails closed if the schema is ambiguous. Advertised `workspaceId` and `itemId` arguments are filled from the configured target and cannot be overridden. If required, configure other fields/context shown by `--connect`:

```dotenv
# Examples only; use the actual advertised schema.
FABRIC_SQL_ARGUMENT_NAME=query
FABRIC_TOOL_ARGUMENTS={}
```

`FABRIC_TOOL_ARGUMENTS` is static administrator configuration for additional required tool context; it cannot override the SQL field. Keep any target context consistent with the item-scoped URL. Tool schemas using unsupported layouts require an adapter update; the gateway will not guess nested input structure.

Interpret failures carefully:

- Authentication/initialization failure: verify tenant/client/secret, Fabric API access, target IDs, and whether this SQL endpoint accepts app-only tokens.
- A successful handshake alone does not prove SQL access. The constant SELECT must pass.
- If SQL succeeds but catalog decoding fails, the upstream result envelope, truncation or SQL feature support needs inspection before execution is enabled.
- A timeout or missing completion marker does not prove a procedure never ran. There is no automatic procedure retry.

## 3. Connect Codex

Use [examples/codex.toml](examples/codex.toml), replacing its paths, or register:

```sh
codex mcp add fabric_lakehouse -- uv run --directory /absolute/path/to/fabric-lakehouse-mcp --frozen --no-dev --no-editable fabric-lakehouse-mcp --env-file /absolute/path/to/fabric-lakehouse-mcp/.env --transport stdio
```

Use a client tool timeout above `UPSTREAM_TIMEOUT_SECONDS`; the example uses 180 seconds. Restart the MCP process after `.env` changes.

Available tools:

| Tool | What it does through official executeSQL |
|---|---|
| `list_procedures` | Runs a fixed, paginated catalog query and shows execution allowlist status. |
| `describe_procedure` | Reads a procedure's catalog parameters and SQL types. |
| `execute_procedure` | Checks the allowlist, rereads metadata, validates supplied values, and sends a generated procedure batch. |

Example request:

> Describe dbo.GetMonthlySales, then run it for November 2026.

```json
{"schema":"dbo","procedure":"GetMonthlySales","parameters":{"Year":2026,"Month":11}}
```

No general-purpose SQL tool is exposed by our gateway. Allowed names are exact, case-sensitive `schema.procedure` entries without wildcards. Discovery is available with an empty allowlist, but execution is disabled. A name component containing a literal dot is not supported by this allowlist format.

## 4. Parameter and result behavior

The official `executeSQL` interface takes SQL text, rather than ODBC parameter bindings. Values are validated against catalog types, rendered with explicit literal escaping, and assigned to typed T-SQL variables. Identifiers are bracket-quoted, unknown/duplicate parameters are rejected, and no raw SQL is accepted from the caller. Parameter values necessarily appear in the generated SQL sent to Microsoft; our audit logs omit them, while upstream logging is governed by Fabric.

Omitted input parameters are omitted from `EXEC` so SQL defaults apply when defined; explicit null sends SQL NULL. Output parameters can receive initial values, defaulting to NULL if not provided. Common scalar types are supported; table-valued/user-defined types are rejected. Use ISO dates/times, decimal strings for exact values, booleans for bit and base64 strings for binary inputs.

Metadata SQL emits nonce-tagged JSON records and a sentinel. The gateway reads these through JSON/text wrappers and embedded CSV resources, and requires the sentinel before treating metadata as complete. Unsupported/truncated metadata prevents procedure execution. The constant SELECT and procedure listing have passed against the configured live Fabric endpoint.

Procedure results retain the upstream MCP envelope in `upstream_result`. They are not presented as locally fetched ODBC rows. A final nonce-tagged JSON result carries the return code/output parameters. `execution_complete` is true only if that marker is present exactly once. Some upstream tools may omit later result sets; in that case completion stays unconfirmed even if the procedure ran. A nonzero return code is returned as-is. Completion does not establish that upstream row results are untruncated.

Defaults: 90-second gateway operation timeout, four concurrent operations per replica, and a 1 MB serialized upstream-response budget. An oversized procedure response is omitted from the client result, with `result_omitted: true`; it is not silently trimmed. That budget is checked after receipt and is not a streaming memory limit. Upstream SQL execution/row limits remain controlled by Microsoft's server. Cancelling a client request does not guarantee SQL cancellation.

## 5. ChatGPT and Azure Container Apps

ChatGPT connects to the gateway through HTTPS with its own caller OAuth. This remains separate from service principal authentication to Fabric. Configure:

```dotenv
OAUTH_ISSUER=https://your-oauth-provider.example/
OAUTH_AUDIENCE=your-mcp-api-identifier
OAUTH_JWKS_URL=https://your-oauth-provider.example/.well-known/jwks.json
OAUTH_SCOPE=lakehouse.execute
OAUTH_ALLOWED_SUBJECTS=["your-verified-stable-sub-claim"]
```

The gateway validates RS256 JWT signature, exact issuer/audience, expiration, issued-at, scope and allowed subject. Opaque tokens are not supported. The provider must meet ChatGPT's OAuth discovery/PKCE requirements, including advertised S256, and issue an access token for the configured audience. Register the ChatGPT OAuth client and its exact redirect URI as shown in ChatGPT. The caller OAuth client's secret is distinct from the Fabric service principal secret.

Direct Entra-to-ChatGPT OAuth was not validated: the Entra discovery document inspected earlier omitted the advertised PKCE field required by OpenAI's published guidance. Use a compatible provider/gateway if necessary. Switching the outbound SQL backend does not remove ChatGPT's inbound authentication requirements.

Deploy only after the live Fabric probe and provider setup succeed:

```sh
az login
az account set --subscription YOUR_SUBSCRIPTION_ID
uv run --frozen --no-editable python scripts/deploy.py --resource-group rg-fabric-mcp --location eastus --name fabric-lakehouse-mcp
```

The script creates billable Azure resources: ACR, a managed Container Apps environment, Log Analytics, an image-pull managed identity and the gateway app. It builds in ACR, stores the Fabric secret as a Container Apps secret, and runs a non-root container without SQL drivers. Your Azure account needs resource creation and role-assignment permissions; required resource providers must be registered. Private networking is not included in the base templates.

The script computes `PUBLIC_BASE_URL` and prints the gateway `/mcp` URL. It uses HTTPS ingress, one warm replica and up to two replicas. `/healthz` reports process liveness, not upstream Fabric health. An unauthenticated request to `/mcp` must return 401 with protected-resource metadata. Add the HTTPS URL and OAuth settings through ChatGPT's custom MCP/plugin setup. Plan/workspace availability varies.

For local HTTP behind an HTTPS proxy, set `PUBLIC_BASE_URL` to the external origin and run:

```sh
uv run --frozen --no-editable fabric-lakehouse-mcp --env-file .env --transport streamable-http
```

## Migration from 0.1

- Replaced `database.py` with `fabric.py`, an official MCP client.
- Removed pyodbc, Microsoft SQL driver installation, SQL hostname/database settings and SQL database token scope.
- Added workspace/item UUIDs, discovered tool-schema configuration and Fabric API token scope.
- Replaced ODBC bindings with catalog-validated, escaped T-SQL variables.
- Removed local row/result-set caps and changed results to preserve the upstream MCP response.
- Retained procedure-only tools, exact allowlists, local stdio, protected HTTP, audit logs and Container Apps templates.
- Updated `.env`, `.env.example`, dependency lockfile, sample instructions, tests and distribution ZIPs.

## Validation and references

Run `uv run --frozen --extra dev --no-editable pytest -q`. See [VALIDATION.md](VALIDATION.md) for current evidence and unverified integration steps.

- [Official Fabric SQL MCP](https://learn.microsoft.com/en-us/fabric/data-warehouse/data-warehouse-mcp-server)
- [Core MCP authentication and shared Fabric token resource](https://learn.microsoft.com/en-us/rest/api/fabric/articles/mcp-servers/core-remote/permissions-core-mcp-server)
- [Fabric Lakehouse SQL analytics endpoint](https://learn.microsoft.com/en-us/fabric/data-engineering/lakehouse-sql-analytics-endpoint)
- [Codex MCP configuration](https://developers.openai.com/codex/mcp)
- [ChatGPT OAuth requirements](https://developers.openai.com/apps-sdk/build/auth/)
